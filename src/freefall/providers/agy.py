"""Antigravity ACP provider: plans through the user's own `agy` CLI.

`agy:` (or `antigravity:`) runs the Antigravity CLI the user already installed
and signed in with (`agy login`), in Agent Client Protocol (ACP) stdio mode
(`agy acp --stdio`). People signed in to Antigravity can then run Freefall
without an API key.

What Freefall does and does not do here:

- It finds `agy` in the usual install folders, then absolute PATH folders
  (never empty, relative or current-folder entries), or takes an absolute
  `agy_bin` / FREEFALL_AGY_BIN. The file and its folder must be owned by root
  or the user and not writable by others. It never installs or downloads it,
  and every `agy` command runs with that one path, a trimmed environment (no
  API keys) and an empty working folder.
- It never reads, copies or forwards the user's Antigravity credentials. It
  only runs the CLI, which signs in by itself; sign-in state comes from
  `agy login --status`, whose output is never printed.
- `agy acp` runs locked down: `--sandbox`, `--include-default-customizations=false`,
  `mcpServers: []`, empty `clientCapabilities: {}`, and an empty working
  directory. Approvals (`session/request_permission`) are never granted, and
  if the server starts any tool call (`tool_call` / `tool_call_update`), the
  turn is cancelled and the step fails closed.
- Text deltas from `agent_message_chunk` are yielded directly as plain text,
  so they go through the same LineParser, safety gate and mode (dry-run,
  background, drive) as every other provider.

Each `stream()` call creates one ephemeral ACP session (`session/new`), runs
one prompt (`session/prompt`), and closes it (`session/close`). One ACP server
process is shared per event loop, launch command and working directory.
"""

from __future__ import annotations

import asyncio
import os
import shlex
import sys
import weakref
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Sequence

from .. import __version__
from ..commands import NORM1000, model_space
from . import chatgpt
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

ACP_PROTOCOL_VERSION = 1

SYSTEM_PREAMBLE = (
    "You are running inside Freefall through the Antigravity ACP server. "
    "Reply ONLY with Freefall command lines in the grammar from your instructions, "
    "one command per line. Do not call any tools, do not read or edit files, "
    "do not run shell commands, and do not wrap commands in markdown code fences.\n\n"
)

SIGN_IN_HINT = "Run `agy login` in Terminal to sign in to Antigravity."
INSTALL_HINT = (
    "Freefall could not find a trusted Antigravity CLI (`agy`). Install it yourself, "
    "run `agy login`, or set agy_bin / FREEFALL_AGY_BIN to its absolute path."
)

_AUTH_MARKERS = ("not logged in", "not authenticated", "unauthenticated", "login required", "auth required")
_NOT_LOGGED_IN_CODES = {-32000, -32001}


def _agy_names(env: dict[str, str]) -> list[str]:
    if sys.platform != "win32":
        return ["agy"]
    pathext = [e.strip().lower() for e in env.get("PATHEXT", ".EXE;.CMD;.BAT").split(";") if e.strip()]
    return [f"agy{e}" for e in dict.fromkeys(pathext) if e in chatgpt._WIN_EXTS]


def find_agy(
    config: Any = None,
    env: dict[str, str] | None = None,
    home: Path | None = None,
) -> str | None:
    """Absolute path to the user's `agy` CLI, or None. Never installs.

    An explicit `agy_bin` / FREEFALL_AGY_BIN must be an absolute path to a
    trusted executable, and nothing else is tried. Otherwise the usual install
    folders come first, then absolute PATH folders (empty, relative and
    current-folder entries are skipped). Every candidate must pass
    `chatgpt.trusted_executable`.
    """
    if chatgpt.ownership_issue():
        return None
    env = os.environ if env is None else env
    explicit = (getattr(config, "agy_bin", "") or env.get("FREEFALL_AGY_BIN") or "").strip()
    if explicit:
        p = os.path.expanduser(explicit)
        return chatgpt.trusted_executable(p) if os.path.isabs(p) else None
    seen: set[str] = set()
    names = _agy_names(env)
    for folder in [*chatgpt._candidate_dirs(home or Path.home()), *chatgpt._path_dirs(env)]:
        if folder in seen or not chatgpt._safe_owner(Path(folder)):
            continue
        seen.add(folder)
        for name in names:
            exe = chatgpt.trusted_executable(os.path.join(folder, name))
            if exe:
                return exe
    return None


def agy_refusals(
    config: Any = None,
    env: dict[str, str] | None = None,
    home: Path | None = None,
) -> list[str]:
    """For `freefall doctor`, when `find_agy` finds nothing: each `agy` file
    the search saw and refused, with the reason."""
    if chatgpt.ownership_issue():
        return []
    env = os.environ if env is None else env
    explicit = (getattr(config, "agy_bin", "") or env.get("FREEFALL_AGY_BIN") or "").strip()
    if explicit:
        p = os.path.expanduser(explicit)
        if not os.path.isabs(p):
            return [f"agy_bin / FREEFALL_AGY_BIN is {explicit!r}, which is not an absolute path"]
        if not os.path.lexists(p):
            return [f"agy_bin / FREEFALL_AGY_BIN names {p}, which does not exist"]
        why = chatgpt.executable_refusal(p)
        return [f"{p} is not used: {why}"] if why else []
    out: list[str] = []
    seen: set[str] = set()
    names = _agy_names(env)
    for folder in [*chatgpt._candidate_dirs(home or Path.home()), *chatgpt._path_dirs(env)]:
        if folder in seen:
            continue
        seen.add(folder)
        here = [os.path.join(folder, n) for n in names if os.path.lexists(os.path.join(folder, n))]
        if not here:
            continue
        why = chatgpt._owner_refusal(Path(folder))
        if why:
            out.append(f"{here[0]} is not used: {why}")
            continue
        for exe in here:
            why = chatgpt.executable_refusal(exe)
            if why:
                out.append(f"{exe} is not used: {why}")
    return out


def sign_in_hint(agy_bin: str, env: dict[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    if chatgpt._on_path(agy_bin, env):
        return SIGN_IN_HINT
    folder = os.path.dirname(agy_bin)
    if sys.platform == "win32":
        how = f'& "{agy_bin}" login in PowerShell (or "{agy_bin}" login in Command Prompt)'
    else:
        how = f"{shlex.quote(agy_bin)} login in Terminal"
    return f"Run {how} to sign in to Antigravity: {folder} is not on your PATH, so `agy` alone is not found."


def login_status(agy_bin: str, run: Callable[..., Any] = chatgpt._run) -> str:
    """ "signed-in", "signed-out" or "unknown". Runs `agy login --status` and
    classifies its exit code; the output itself is never returned or printed."""
    r = run([agy_bin, "login", "--status"])
    if r is None:
        return "unknown"
    return "signed-in" if r.returncode == 0 else "signed-out"


def launch_argv(agy_bin: str) -> list[str]:
    """The locked-down ACP stdio launch command for `agy`."""
    return [agy_bin, "acp", "--stdio", "--sandbox", "--include-default-customizations=false"]


def agy_error(prefix: str, err: Any) -> str:
    """Format an ACP JSON-RPC error cleanly, adding a sign-in hint if needed."""
    if isinstance(err, dict):
        msg = str(err.get("message") or "unknown")
        code = err.get("code")
    else:
        msg = str(err or "unknown")
        code = None
    out = f"{prefix}: {msg[:300]}"
    low = msg.lower()
    if code in _NOT_LOGGED_IN_CODES or any(m in low for m in _AUTH_MARKERS):
        out += f" {SIGN_IN_HINT}"
    return out


class AgyClient:
    """JSON-RPC 2.0 client over one `agy acp --stdio` process.

    Handles request/response correlation and routes `session/update`
    notifications (plus any unexpected server-to-client requests) by
    `sessionId` to the active `stream()` turn.
    """

    def __init__(self, transport: chatgpt.Transport):
        self.t = transport
        self._next_id = 0
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._sessions: dict[str, asyncio.Queue[dict[str, Any] | None]] = {}
        self._reader: asyncio.Task[None] | None = None
        self.closed = False
        self.supports_system_prompt_append = False
        self.supports_image = True

    async def start(self) -> None:
        await self.t.start()
        self._reader = asyncio.create_task(self._read_loop())
        try:
            init = await self.request(
                "initialize",
                {
                    "protocolVersion": ACP_PROTOCOL_VERSION,
                    "clientCapabilities": {},
                    "clientInfo": {"name": "freefall", "version": __version__},
                },
                timeout=30.0,
            )
            caps = (init or {}).get("agentCapabilities") or {}
            prompt_caps = caps.get("promptCapabilities") or {}
            if "image" in prompt_caps:
                self.supports_image = bool(prompt_caps.get("image"))
            meta = (caps.get("_meta") or {}).get("antigravity") or {}
            sp = meta.get("systemPrompt") or {}
            self.supports_system_prompt_append = bool(sp.get("append"))
        except Exception:
            await self.close()
            raise

    async def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> Any:
        if self.closed:
            raise ProviderError("the Antigravity ACP server is closed")
        self._next_id += 1
        req_id = self._next_id
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        try:
            await self.t.send(payload)
            async with asyncio.timeout(timeout):
                return await fut
        except TimeoutError as exc:
            raise ProviderError(f"Antigravity ACP {method} timed out after {timeout:.0f} s") from exc
        finally:
            self._pending.pop(req_id, None)

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if self.closed:
            return
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        await self.t.send(payload)

    async def reply(
        self,
        req: dict[str, Any],
        result: Any = None,
        *,
        error: dict[str, Any] | None = None,
    ) -> None:
        if self.closed:
            return
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req["id"]}
        if error is not None:
            msg["error"] = error
        else:
            msg["result"] = result
        await self.t.send(msg)

    def subscribe(self, session_id: str) -> asyncio.Queue[dict[str, Any] | None]:
        q: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._sessions[session_id] = q
        return q

    def unsubscribe(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    async def _deny_unrouted(self, msg: dict[str, Any]) -> None:
        if msg.get("method") == "session/request_permission":
            await self.reply(msg, {"outcome": {"outcome": "cancelled"}})
        else:
            await self.reply(msg, error={"code": -32601, "message": "not supported by Freefall"})

    async def _read_loop(self) -> None:
        try:
            while True:
                msg = await self.t.recv()
                if msg is None:
                    break
                if "method" in msg:
                    params = msg.get("params") or {}
                    sid = str(params.get("sessionId") or "")
                    q = self._sessions.get(sid)
                    if q is not None:
                        q.put_nowait(msg)
                    elif "id" in msg:
                        await self._deny_unrouted(msg)
                elif "id" in msg:
                    fut = self._pending.pop(msg["id"], None)
                    if fut is not None and not fut.done():
                        if "error" in msg and msg["error"] is not None:
                            fut.set_exception(ProviderError(agy_error("Antigravity ACP error", msg["error"])))
                        else:
                            fut.set_result(msg.get("result"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._fail_all(ProviderError(f"Antigravity ACP reader failed: {exc}"))
        finally:
            self.closed = True
            tail = self.t.stderr_tail()
            err = ProviderError("the Antigravity ACP server stopped unexpectedly" + (f": {tail}" if tail else ""))
            self._fail_all(err)

    def _fail_all(self, exc: ProviderError) -> None:
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()
        for q in list(self._sessions.values()):
            q.put_nowait(None)

    async def close(self) -> None:
        self.closed = True
        if self._reader and not self._reader.done():
            self._reader.cancel()
            try:
                await self._reader
            except asyncio.CancelledError:
                pass
        await self.t.close()


# Shared ACP server per (event loop, argv, workdir), matching chatgpt.py.
_SHARED: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[tuple[str, ...], str | None], tuple[AgyClient, asyncio.Lock]]
] = weakref.WeakKeyDictionary()


def _loop_bucket() -> dict[tuple[tuple[str, ...], str | None], tuple[AgyClient, asyncio.Lock]]:
    loop = asyncio.get_running_loop()
    bucket = _SHARED.get(loop)
    if bucket is None:
        bucket = {}
        _SHARED[loop] = bucket
    return bucket


async def shared_client(
    argv: list[str],
    workdir: str | None,
    factory: Callable[[list[str], str | None], chatgpt.Transport] | None = None,
) -> AgyClient:
    if factory is not None:
        client = AgyClient(factory(argv, workdir))
        await client.start()
        return client
    bucket = _loop_bucket()
    key = (tuple(argv), workdir)
    entry = bucket.get(key)
    if entry is not None:
        client, lock = entry
        if not client.closed:
            return client
    else:
        lock = asyncio.Lock()
    async with lock:
        entry = bucket.get(key)
        if entry is not None and not entry[0].closed:
            return entry[0]
        client = AgyClient(chatgpt.ProcessTransport(argv, workdir))
        await client.start()
        bucket[key] = (client, lock)
        return client


async def close_shared() -> None:
    """Close every shared ACP client on the running event loop."""
    loop = asyncio.get_running_loop()
    bucket = _SHARED.pop(loop, None)
    if not bucket:
        return
    for client, _ in list(bucket.values()):
        await client.close()


def build_input(
    messages: list[Message],
    images: Sequence[Frame],
    *,
    inline_system: bool = False,
) -> tuple[str, list[dict[str, Any]]]:
    """Build (system_prompt, ACP prompt content blocks) from Freefall messages and frames."""
    system_parts = [m.content for m in messages if m.role == "system" and m.content]
    system = SYSTEM_PREAMBLE + "\n\n".join(system_parts)
    convo = [m for m in messages if m.role != "system"]
    if len(convo) == 1 and convo[0].role == "user":
        text = convo[0].content
    else:
        text = "\n\n".join(f"[{m.role}]\n{m.content}" for m in convo)
    body = text or "Look at the screen and choose the next commands."
    if inline_system:
        body = f"{system}\n\n{body}"
    blocks: list[dict[str, Any]] = [{"type": "text", "text": body}]
    for frame in images:
        blocks.append({"type": "image", "mimeType": frame.mime, "data": frame.b64()})
    return system, blocks


def _consume_bg_result(task: asyncio.Future[Any]) -> None:
    if not task.cancelled():
        try:
            task.exception()
        except Exception:
            pass


def _record_usage(timing: StreamTiming, usage: Any) -> None:
    if not isinstance(usage, dict):
        return
    if isinstance(usage.get("inputTokens"), int):
        timing.input_tokens = usage["inputTokens"]
    if isinstance(usage.get("outputTokens"), int):
        timing.output_tokens = usage["outputTokens"]
    if isinstance(usage.get("cachedReadTokens"), int):
        timing.cached_tokens = usage["cachedReadTokens"]
    if isinstance(usage.get("cachedWriteTokens"), int):
        timing.cache_creation_tokens = usage["cachedWriteTokens"]


class AgyProvider:
    """Plans with the user's Antigravity account through their own `agy` CLI (ACP)."""

    supports_images = True
    supports_audio_in = False

    def __init__(
        self,
        model: str = "",
        *,
        agy_bin: str | None = None,
        workdir: str | None = None,
        argv: list[str] | None = None,
        transport_factory: Callable[[list[str], str | None], chatgpt.Transport] | None = None,
        turn_timeout_s: float = 90.0,
    ):
        self.model = "" if model in ("", "default") else model
        self.name = f"agy:{self.model or 'default'}"
        self.agy_bin = agy_bin
        self.workdir = workdir
        self._argv = argv
        self._factory = transport_factory
        self.turn_timeout_s = turn_timeout_s
        self.timing = StreamTiming()
        # Antigravity defaults to Gemini models (norm1000); Claude models use pixels.
        self.coordinate_space = model_space(self.model) if self.model else NORM1000

    def _launch(self) -> list[str]:
        if self._argv is None:
            if not self.agy_bin:
                raise ProviderError(chatgpt.ownership_issue() or INSTALL_HINT)
            self._argv = launch_argv(self.agy_bin)
        return self._argv

    async def _client(self) -> AgyClient:
        argv = await asyncio.to_thread(self._launch) if self._argv is None else self._argv
        if self.workdir:
            Path(self.workdir).mkdir(mode=0o700, parents=True, exist_ok=True)
        return await shared_client(argv, self.workdir, self._factory)

    async def warm(self) -> None:
        """Start the shared ACP server now (initialize only, no session or prompt)."""
        await self._client()

    @staticmethod
    async def _deny(client: AgyClient, msg: dict[str, Any]) -> None:
        if msg.get("method") == "session/request_permission":
            await client.reply(msg, {"outcome": {"outcome": "cancelled"}})
        else:
            await client.reply(msg, error={"code": -32601, "message": "not supported by Freefall"})

    async def _handle_event(self, client: AgyClient, msg: dict[str, Any]) -> str | None:
        """Process one session message; return text delta to yield, or None."""
        method = msg.get("method")
        params = msg.get("params") or {}
        if "id" in msg:
            await self._deny(client, msg)
            raise ProviderError(
                f"Antigravity asked for {method or 'a permission'}, which Freefall does not allow; the step was stopped"
            )
        if method != "session/update":
            return None
        update = params.get("update") or {}
        kind = update.get("sessionUpdate")
        if kind in ("tool_call", "tool_call_update"):
            raise ProviderError("Antigravity started a tool call, which Freefall does not allow; the step was stopped")
        if kind == "agent_message_chunk":
            content = update.get("content") or {}
            if content.get("type") == "text":
                text = str(content.get("text") or "")
                if text:
                    self.timing.mark_headers()
                    self.timing.mark_token()
                    return text
        elif kind == "usage_update":
            turn_usage = ((update.get("_meta") or {}).get("antigravity") or {}).get("turnUsage")
            _record_usage(self.timing, turn_usage)
        return None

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
        owns_client = self._factory is not None
        inline_system = not client.supports_system_prompt_append
        system, blocks = build_input(messages, images, inline_system=inline_system)
        session_params: dict[str, Any] = {
            "cwd": self.workdir or os.getcwd(),
            "mcpServers": [],
        }
        if not inline_system:
            session_params["_meta"] = {"antigravity": {"systemPrompt": {"append": system}}}

        session_id = ""
        finished = False
        prompt_task: asyncio.Task[Any] | None = None
        try:
            started = await client.request("session/new", session_params, timeout=30.0)
            session_id = str((started or {}).get("sessionId") or "")
            if not session_id:
                raise ProviderError("Antigravity ACP session/new returned no sessionId")
            if self.model:
                await client.request(
                    "session/set_model",
                    {"sessionId": session_id, "modelId": self.model},
                    timeout=15.0,
                )

            queue = client.subscribe(session_id)
            prompt_task = asyncio.create_task(
                client.request(
                    "session/prompt",
                    {"sessionId": session_id, "prompt": blocks},
                    timeout=self.turn_timeout_s,
                )
            )
            self.timing.mark_headers()
            deadline = asyncio.get_running_loop().time() + self.turn_timeout_s

            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError
                get_task = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait(
                    {get_task, prompt_task},
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not done:
                    get_task.cancel()
                    raise TimeoutError

                if get_task in done:
                    msg = get_task.result()
                    if msg is None:
                        if prompt_task.done():
                            break
                        tail = client.t.stderr_tail()
                        raise ProviderError(
                            "the Antigravity ACP server stopped mid-turn" + (f": {tail}" if tail else "")
                        )
                    delta = await self._handle_event(client, msg)
                    if delta:
                        yield delta
                else:
                    get_task.cancel()

                if prompt_task in done:
                    # Drain any updates already queued before reading the final result.
                    while not queue.empty():
                        queued = queue.get_nowait()
                        if queued is None:
                            break
                        delta = await self._handle_event(client, queued)
                        if delta:
                            yield delta
                    result = prompt_task.result()
                    finished = True
                    if isinstance(result, dict):
                        _record_usage(self.timing, result.get("usage"))
                        if result.get("stopReason") == "max_tokens":
                            self.timing.truncated = True
                    break
        except TimeoutError as exc:
            raise ProviderError(f"the Antigravity turn took longer than {self.turn_timeout_s:.0f} s") from exc
        finally:
            if prompt_task is not None and not prompt_task.done():
                prompt_task.cancel()
                prompt_task.add_done_callback(_consume_bg_result)
            if session_id:
                client.unsubscribe(session_id)
                if not client.closed:
                    try:
                        if not finished:
                            t_cancel = asyncio.ensure_future(client.notify("session/cancel", {"sessionId": session_id}))
                            t_cancel.add_done_callback(_consume_bg_result)
                        t_close = asyncio.ensure_future(
                            client.request("session/close", {"sessionId": session_id}, timeout=5.0)
                        )
                        t_close.add_done_callback(_consume_bg_result)
                    except RuntimeError:
                        pass
            if owns_client:
                await client.close()
            self.timing.mark_done()


def create(model: str, config: Any) -> AgyProvider:
    data_dir = Path(getattr(config, "data_dir", "") or Path.home() / ".freefall").expanduser()
    return AgyProvider(
        model,
        agy_bin=find_agy(config),
        workdir=str(data_dir / "agy-workdir"),
    )
