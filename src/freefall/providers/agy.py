"""Antigravity plan provider: plans through the user's own Antigravity CLI (`agy`).

`agy:` (or `antigravity:`) runs the Antigravity CLI the user already installed
and signed in with (`agy login`), in Agent Client Protocol (ACP) mode over
stdio JSON-RPC. Users with an Antigravity / Google AI plan can then run
Freefall without a separate Gemini API key.

What Freefall does and does not do here:

- It finds `agy` in the usual install folders, then absolute PATH folders
  (never empty, relative or current-folder entries), or takes an absolute
  `agy_bin` / FREEFALL_AGY_BIN. The file and its folder must pass the same
  ownership and permission checks as the Codex CLI (`chatgpt.trusted_executable`).
  Freefall never installs or downloads it, and runs it with a trimmed
  environment (no API keys) and a private empty folder as working directory.
- It never reads, copies or forwards the user's Antigravity credentials; `agy`
  manages its own sign-in state.
- `agy acp` runs locked down with `--sandbox`,
  `--include-default-customizations=false`, `--disable-telemetry`, and
  `mcpServers: []`. If `agy` attempts a tool call or sends a permission or
  client callback request, Freefall rejects it, cancels the turn and fails
  closed.
- Replies are yielded as plain Freefall command lines, so they pass through the
  same LineParser, safety gate and mode (dry-run, background, drive) as every
  other provider.

Each `stream()` call opens one ephemeral session and closes it in `finally`.
One warm `agy acp` process is shared per event loop, binary and workdir.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import re
import weakref
from pathlib import Path
from typing import Any, AsyncIterator, Mapping, Sequence

from .. import __version__
from ..commands import NORM1000, model_space
from ..config import Config
from ..redact import redact as scrub_text
from . import chatgpt
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

DEFAULT_MODEL = "default"
EFFORT_LEVELS = frozenset({"low", "medium", "high", "xhigh"})
INIT_TIMEOUT_S = 30.0
RPC_TIMEOUT_S = 30.0
TURN_TIMEOUT_S = 180.0
CLOSE_TIMEOUT_S = 5.0

SIGN_IN_HINT = "Run `agy login` in Terminal."
INSTALL_HINT = (
    "Freefall could not find a trusted Antigravity CLI (`agy`). Install it yourself, "
    "run `agy login`, or set agy_bin / FREEFALL_AGY_BIN to its absolute path."
)

_AUTH_RE = re.compile(
    r"not\s+logged\s+in|not\s+authenticated|unauthenticated|authentication\s+required|"
    r"sign\s+in|login\s+required|unauthorized|invalid\s+credentials",
    re.I,
)
_MODEL_RE = re.compile(
    r"model_not_found|unknown\s+model|model\s+is\s+not\s+supported|model[^.]{0,80}not\s+found|"
    r"model[^.]{0,80}does\s+not\s+exist|invalid\s+model",
    re.I,
)
_TOOL_UPDATES = frozenset({"tool_call", "tool_call_update"})

_PLANNER_PREAMBLE = (
    "You are acting strictly as Freefall's desktop command planner.\n"
    "RULES:\n"
    "- Do NOT call any tools, run shell commands, read/write files, or search the web.\n"
    "- Do NOT wrap output in markdown code fences.\n"
    "- Reply ONLY with raw Freefall command lines as specified in the instructions below, "
    "one command per line.\n\n"
)


def _agy_names(env: Mapping[str, str]) -> list[str]:
    """Executable file names for `agy`: `agy` on POSIX, PATHEXT executables on Windows."""
    if not chatgpt._windows():
        return ["agy"]
    pathext = [e.strip().lower() for e in (env.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";")]
    return [f"agy{e}" for e in dict.fromkeys(pathext) if e in chatgpt._WIN_EXTS]


def find_agy(
    config: Any = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> str | None:
    """Absolute path to a trusted `agy` executable, or None. Never installs.

    An explicit `agy_bin` / FREEFALL_AGY_BIN must be an absolute path passing
    `chatgpt.trusted_executable`, and nothing else is tried. Otherwise the
    usual install folders come before absolute PATH folders (empty, relative
    and current-folder entries are skipped).
    """
    if chatgpt.ownership_issue():
        return None
    env_map: dict[str, str] = dict(os.environ) if env is None else dict(env)
    explicit = (getattr(config, "agy_bin", "") or env_map.get("FREEFALL_AGY_BIN") or "").strip()
    if explicit:
        p = os.path.expanduser(explicit)
        return chatgpt.trusted_executable(p) if os.path.isabs(p) else None
    seen: set[str] = set()
    names = _agy_names(env_map)
    for folder in [*chatgpt._candidate_dirs(home or Path.home()), *chatgpt._path_dirs(env_map)]:
        if folder in seen or not chatgpt._safe_owner(Path(folder)):
            continue
        seen.add(folder)
        for name in names:
            exe = chatgpt.trusted_executable(os.path.join(folder, name))
            if exe:
                return exe
    return None


def child_env(agy: str, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, str]:
    """Trimmed child environment with trusted PATH and no model API keys."""
    return chatgpt.child_env(agy, env=env, home=home)


def _ensure_workdir(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return str(path)


def agy_error(prefix: str, err: Any, model: str | None = None) -> str:
    """Scrubbed, user-facing error from an ACP error payload with next-step hints."""
    if isinstance(err, dict):
        raw = str(err.get("message") or err)
    else:
        raw = str(err or "unknown")
    clean = scrub_text(raw).strip()[:300]
    out = f"{prefix}: {clean}" if clean else prefix
    if _AUTH_RE.search(raw):
        out += f" {SIGN_IN_HINT}"
    elif _MODEL_RE.search(raw):
        target = f' "{model[:80]}"' if model else ""
        out += f' Set the model to "default" or run `agy models` to pick a supported model{target}.'
    return out


class _AgyACPClient:
    """Persistent `agy acp` JSON-RPC stdio subprocess shared across turns."""

    def __init__(self, binary: str, workdir: str) -> None:
        self.binary = binary
        self.workdir = workdir
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._seq = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._sessions: dict[str, asyncio.Queue[dict[str, Any]]] = {}
        self._write_lock = asyncio.Lock()
        self._start_lock = asyncio.Lock()
        self._stderr_tail: list[str] = []

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def ensure_started(self) -> None:
        if self.alive:
            return
        async with self._start_lock:
            if self.alive:
                return
            await self._start()

    async def _start(self) -> None:
        self._pending.clear()
        self._stderr_tail.clear()
        try:
            self._proc = await asyncio.create_subprocess_exec(
                self.binary,
                "acp",
                "--sandbox",
                "--include-default-customizations=false",
                "--disable-telemetry",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.workdir,
                env=child_env(self.binary),
                limit=32 * 1024 * 1024,
                start_new_session=not chatgpt._windows(),
            )
        except OSError as exc:
            raise ProviderError(f"could not start agy acp: {scrub_text(str(exc))}") from exc

        self._reader_task = asyncio.create_task(self._read_stdout())
        self._stderr_task = asyncio.create_task(self._read_stderr())

        try:
            resp = await self.request(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {},
                    "clientInfo": {"name": "freefall", "version": __version__},
                },
                timeout=INIT_TIMEOUT_S,
            )
        except Exception as exc:
            await self.close()
            if isinstance(exc, ProviderError):
                raise
            raise ProviderError(agy_error("agy acp initialize failed", exc)) from exc

        if "error" in resp:
            await self.close()
            raise ProviderError(agy_error("agy acp initialize failed", resp["error"]))

    async def _write(self, obj: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.returncode is not None:
            raise ProviderError("agy acp process is not running")
        raw = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
        async with self._write_lock:
            proc.stdin.write(raw)
            await proc.stdin.drain()

    def _spawn_reply(self, obj: dict[str, Any]) -> None:
        async def _send() -> None:
            try:
                await self._write(obj)
            except Exception:
                pass

        task = asyncio.create_task(_send())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def request(self, method: str, params: dict[str, Any], timeout: float = RPC_TIMEOUT_S) -> dict[str, Any]:
        self._seq += 1
        req_id = self._seq
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = fut
        try:
            await self._write({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            async with asyncio.timeout(timeout):
                return await fut
        except TimeoutError as exc:
            self._pending.pop(req_id, None)
            raise ProviderError(f"agy acp timed out waiting for {method}") from exc
        except BaseException:
            self._pending.pop(req_id, None)
            raise

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        try:
            await self._write({"jsonrpc": "2.0", "method": method, "params": params})
        except Exception:
            pass

    async def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
                text = scrub_text(line.decode("utf-8", errors="replace").strip())
                if text:
                    self._stderr_tail.append(text[:300])
                    if len(self._stderr_tail) > 20:
                        self._stderr_tail.pop(0)
        except asyncio.CancelledError:
            return
        except Exception:
            return

    def _abort_session(self, sid: str | None, reason: str) -> None:
        payload = {"sessionUpdate": "__abort__", "error": reason}
        if isinstance(sid, str) and sid in self._sessions:
            self._sessions[sid].put_nowait(payload)
            return
        for q in list(self._sessions.values()):
            q.put_nowait(payload)

    async def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                s = line.decode("utf-8", errors="replace").strip()
                if not s:
                    continue
                try:
                    msg = json.loads(s)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue

                # Response to one of our JSON-RPC requests
                if "id" in msg and "method" not in msg:
                    fut = self._pending.pop(msg["id"], None)
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                    continue

                method = msg.get("method")
                raw_params = msg.get("params")
                params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
                # Server->client request (permission or tool callback): reject & fail closed
                if "id" in msg and method:
                    req_id = msg["id"]
                    sid = params.get("sessionId")
                    if method == "session/request_permission":
                        self._spawn_reply(
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "result": {"outcome": {"outcome": "cancelled"}},
                            }
                        )
                        self._abort_session(sid, "agy requested tool permission in planner mode")
                    else:
                        self._spawn_reply(
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "error": {
                                    "code": -32601,
                                    "message": "Tools are disabled in Freefall planner mode",
                                },
                            }
                        )
                        self._abort_session(sid, f"agy invoked disallowed client method {method!r} in planner mode")
                    continue

                # Notification: route session/update to active session queue
                if method == "session/update":
                    sid = params.get("sessionId")
                    q = self._sessions.get(sid) if isinstance(sid, str) else None
                    if q is not None:
                        update = params.get("update")
                        if isinstance(update, dict):
                            q.put_nowait(update)
        except asyncio.CancelledError:
            return
        finally:
            stderr_task = self._stderr_task
            if stderr_task is not None and not stderr_task.done():
                try:
                    async with asyncio.timeout(0.2):
                        await asyncio.shield(stderr_task)
                except BaseException:
                    pass
            tail = " | ".join(self._stderr_tail[-3:])
            err = ProviderError(
                agy_error("agy acp exited unexpectedly", tail) if tail else "agy acp exited unexpectedly"
            )
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(err)
            self._pending.clear()
            for q in list(self._sessions.values()):
                q.put_nowait({"sessionUpdate": "__eof__", "error": str(err)})

    def register_session(self, session_id: str) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._sessions[session_id] = q
        return q

    def unregister_session(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    async def close(self) -> None:
        proc = self._proc
        self._proc = None
        for task in (self._reader_task, self._stderr_task, *list(self._bg_tasks)):
            if task is not None and not task.done():
                task.cancel()
        self._reader_task = None
        self._stderr_task = None
        self._bg_tasks.clear()
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                async with asyncio.timeout(2.0):
                    await proc.wait()
            except Exception:
                chatgpt.kill_tree(proc)

    def close_sync(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.returncode is None:
            chatgpt.kill_tree(proc)


_SHARED: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[tuple[str, str], _AgyACPClient]] = (
    weakref.WeakKeyDictionary()
)
_ALL_CLIENTS: list[_AgyACPClient] = []


def _cleanup_all() -> None:
    for client in list(_ALL_CLIENTS):
        client.close_sync()
    _ALL_CLIENTS.clear()


atexit.register(_cleanup_all)


async def close_shared() -> None:
    """Close shared ACP clients belonging to the running event loop."""
    loop = asyncio.get_running_loop()
    bucket = _SHARED.pop(loop, None) or {}
    for client in list(bucket.values()):
        await client.close()
        if client in _ALL_CLIENTS:
            _ALL_CLIENTS.remove(client)


async def _shared_client(binary: str, workdir: str) -> _AgyACPClient:
    loop = asyncio.get_running_loop()
    bucket = _SHARED.setdefault(loop, {})
    key = (binary, workdir)
    client = bucket.get(key)
    if client is None:
        client = _AgyACPClient(binary, workdir)
        bucket[key] = client
        _ALL_CLIENTS.append(client)
    await client.ensure_started()
    return client


def _build_prompt_blocks(messages: list[Message], images: Sequence[Frame]) -> list[dict[str, Any]]:
    """Flatten Freefall messages + frames into ACP ContentBlock list."""
    parts: list[str] = [_PLANNER_PREAMBLE]
    for m in messages:
        parts.append(f"### {m.role.upper()}\n{m.content}\n")
    text_blob = "\n".join(parts)

    blocks: list[dict[str, Any]] = []
    for idx, frame in enumerate(images, 1):
        label = frame.label or f"screen {idx}"
        blocks.append({"type": "text", "text": f"[Screenshot {idx}: {label}, {frame.width}x{frame.height}]"})
        blocks.append({"type": "image", "mimeType": frame.mime, "data": frame.b64()})
    blocks.append({"type": "text", "text": text_blob})
    return blocks


def _pick_gemini_for_effort(effort: str, ids: list[str], current_model_id: str | None) -> str | None:
    """Pick a Gemini model matching `effort` (low/medium/high/xhigh), preferring the current family."""
    suffix = f"-{effort}"
    if current_model_id and "gemini" in current_model_id.lower():
        if current_model_id.lower().endswith(suffix):
            return current_model_id
        stem = current_model_id.rsplit("-", 1)[0].lower()
        for mid in ids:
            if mid.lower() == f"{stem}{suffix}":
                return mid
    for preferred in (f"gemini-4-hydrogen{suffix}", f"gemini-4-neon{suffix}"):
        for mid in ids:
            if mid.lower() == preferred:
                return mid
    for mid in ids:
        low = mid.lower()
        if "gemini" in low and low.endswith(suffix):
            return mid
    return None


def _resolve_model(
    requested: str,
    available: list[dict[str, Any]],
    current_model_id: str | None = None,
) -> str | None:
    """Resolve user model slug, effort level, or 'default' against ACP availableModels.

    Returns None when no `session/set_model` call is needed (server default already matches).
    """
    req = (requested or "").strip()
    ids = [str(m.get("modelId", "")) for m in available if isinstance(m, dict) and m.get("modelId")]
    low = req.lower()

    if not req or low == DEFAULT_MODEL:
        chosen = _pick_gemini_for_effort("low", ids, current_model_id)
        if chosen and chosen != current_model_id:
            return chosen
        return None

    if low in EFFORT_LEVELS:
        chosen = _pick_gemini_for_effort(low, ids, current_model_id)
        if chosen:
            return None if chosen == current_model_id else chosen
        return None if not ids else req

    if not ids:
        return None if req == current_model_id else req
    if req in ids:
        return None if req == current_model_id else req
    for m in available:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("modelId") or "")
        name = str(m.get("name") or "")
        if mid and (mid.lower() == low or name.lower() == low):
            return None if mid == current_model_id else mid
    for mid in ids:
        if mid.lower().startswith(low + "-") or low in mid.lower():
            return None if mid == current_model_id else mid
    return req


class AgyProvider:
    """Freefall planner backed by the local Antigravity CLI (`agy acp`)."""

    supports_images = True
    supports_audio_in = False

    def __init__(
        self,
        model: str = "",
        *,
        binary: str | None = None,
        workdir: str | None = None,
        config: Config | None = None,
    ) -> None:
        self.model = (model or "").strip() or DEFAULT_MODEL
        self.name = f"agy:{self.model}"
        low = self.model.lower()
        self.coordinate_space = NORM1000 if (low == DEFAULT_MODEL or low in EFFORT_LEVELS) else model_space(self.model)
        self._binary = binary
        self._config = config
        self._workdir = workdir or _ensure_workdir(Path.home() / ".freefall" / "agy-workdir")
        self.timing = StreamTiming()

    def _resolve_binary(self) -> str:
        if self._binary:
            return self._binary
        if issue := chatgpt.ownership_issue():
            raise ProviderError(issue.replace("Codex", "Antigravity"))
        exe = find_agy(self._config)
        if not exe:
            raise ProviderError(INSTALL_HINT)
        return exe

    async def _client(self) -> _AgyACPClient:
        return await _shared_client(self._resolve_binary(), self._workdir)

    async def warm(self) -> None:
        """Start `agy acp` before the first request so the language server is ready."""
        await self._client()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        client = await self._client()

        sess_resp = await client.request("session/new", {"cwd": self._workdir, "mcpServers": []})
        if "error" in sess_resp:
            raise ProviderError(agy_error("agy session/new failed", sess_resp["error"], self.model))

        result = sess_resp.get("result") or {}
        sid = result.get("sessionId")
        if not isinstance(sid, str) or not sid:
            raise ProviderError("agy session/new did not return a sessionId")

        raw_models = result.get("models")
        models_info: dict[str, Any] = raw_models if isinstance(raw_models, dict) else {}
        raw_avail = models_info.get("availableModels")
        available: list[dict[str, Any]] = (
            [m for m in raw_avail if isinstance(m, dict)] if isinstance(raw_avail, list) else []
        )
        raw_cur = models_info.get("currentModelId")
        current_id: str | None = raw_cur if isinstance(raw_cur, str) else None
        target_model = _resolve_model(self.model, available, current_id)

        queue = client.register_session(sid)
        prompt_task: asyncio.Task[dict[str, Any]] | None = None
        abort_cancel = False
        try:
            if target_model:
                sm = await client.request("session/set_model", {"sessionId": sid, "modelId": target_model})
                if "error" in sm:
                    raise ProviderError(
                        agy_error(f"agy could not select model {target_model!r}", sm["error"], target_model)
                    )

            blocks = _build_prompt_blocks(messages, images)
            prompt_task = asyncio.create_task(
                client.request(
                    "session/prompt",
                    {"sessionId": sid, "prompt": blocks},
                    timeout=TURN_TIMEOUT_S,
                )
            )
            self.timing.mark_headers()

            while True:
                get_task = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait(
                    {prompt_task, get_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )

                if get_task in done:
                    upd = get_task.result()
                    kind = upd.get("sessionUpdate")
                    if kind in ("__eof__", "__abort__"):
                        abort_cancel = True
                        raise ProviderError(upd.get("error") or "agy acp disconnected")
                    if kind in _TOOL_UPDATES:
                        abort_cancel = True
                        raise ProviderError("agy attempted to call a tool in planner mode")
                    if kind == "agent_message_chunk":
                        content = upd.get("content") or {}
                        if isinstance(content, dict) and content.get("type") == "text":
                            text = content.get("text") or ""
                            if text:
                                self.timing.mark_token()
                                yield text
                    elif kind == "usage_update":
                        meta = ((upd.get("_meta") or {}).get("antigravity") or {}).get("turnUsage") or {}
                        if isinstance(meta.get("inputTokens"), int):
                            self.timing.input_tokens = meta["inputTokens"]
                        if isinstance(meta.get("outputTokens"), int):
                            self.timing.output_tokens = meta["outputTokens"]
                else:
                    get_task.cancel()
                    try:
                        await get_task
                    except asyncio.CancelledError:
                        pass

                if prompt_task in done:
                    while not queue.empty():
                        upd = queue.get_nowait()
                        kind = upd.get("sessionUpdate")
                        if kind in ("__eof__", "__abort__"):
                            abort_cancel = True
                            raise ProviderError(upd.get("error") or "agy acp disconnected")
                        if kind in _TOOL_UPDATES:
                            abort_cancel = True
                            raise ProviderError("agy attempted to call a tool in planner mode")
                        if kind == "agent_message_chunk":
                            content = upd.get("content") or {}
                            if isinstance(content, dict) and content.get("type") == "text":
                                text = content.get("text") or ""
                                if text:
                                    self.timing.mark_token()
                                    yield text
                    resp = prompt_task.result()
                    if "error" in resp:
                        raise ProviderError(agy_error("agy prompt failed", resp["error"], target_model or self.model))
                    usage = (resp.get("result") or {}).get("usage") or {}
                    if isinstance(usage.get("inputTokens"), int):
                        self.timing.input_tokens = usage["inputTokens"]
                    if isinstance(usage.get("outputTokens"), int):
                        self.timing.output_tokens = usage["outputTokens"]
                    break
        except asyncio.CancelledError:
            abort_cancel = True
            raise
        finally:
            self.timing.mark_done()
            client.unregister_session(sid)
            if prompt_task is not None:
                if not prompt_task.done():
                    prompt_task.cancel()
                    if abort_cancel:
                        await client.notify("session/cancel", {"sessionId": sid})
                try:
                    await prompt_task
                except BaseException:
                    pass
            if client.alive:
                try:
                    await client.request("session/close", {"sessionId": sid}, timeout=CLOSE_TIMEOUT_S)
                except Exception:
                    pass


def create(model: str, config: Config) -> AgyProvider:
    data_dir = Path(getattr(config, "data_dir", "") or Path.home() / ".freefall").expanduser()
    workdir = _ensure_workdir(data_dir / "agy-workdir")
    return AgyProvider(model, workdir=workdir, config=config)
