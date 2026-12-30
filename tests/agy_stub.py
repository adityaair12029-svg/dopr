"""Offline fake Antigravity CLI (`agy acp`) for tests. Never hits the network."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

LOG_PATH = Path(os.environ["AGY_STUB_LOG"])
MODE = os.environ.get("AGY_STUB_MODE", "lines")
AVAILABLE_MODELS = [
    {"modelId": "gemini-4-hydrogen-low", "name": "Gemini Hydrogen (Low)"},
    {"modelId": "gemini-4-hydrogen-medium", "name": "Gemini Hydrogen (Medium)"},
    {"modelId": "gemini-4-neon-high", "name": "Gemini Neon (High)"},
    {"modelId": "claude-sonnet-5-5-low", "name": "Claude Sonnet 5.5 (Low)"},
]


def _log(entry: dict) -> None:
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def main() -> None:
    _log(
        {
            "event": "start",
            "argv": sys.argv[1:],
            "cwd": os.getcwd(),
            "env_keys": sorted(k for k in os.environ if k.upper().endswith("_API_KEY") or k == "FREEFALL_OWNER_TOKEN"),
        }
    )

    if MODE == "crash_on_start":
        sys.stderr.write("not authenticated: run agy login\n")
        sys.stderr.flush()
        sys.exit(1)

    sess_count = 0
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line)
        _log({"event": "recv", "msg": msg})

        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        # Response to a server->client request we sent
        if method is None and req_id is not None:
            _log({"event": "client_reply", "msg": msg})
            continue

        if method == "initialize":
            if MODE == "init_error":
                _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "unauthenticated"}})
            else:
                _send({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": 1}})
        elif method == "session/new":
            if MODE == "new_error":
                _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "login required"}})
            elif MODE == "no_sid":
                _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
            else:
                sess_count += 1
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "sessionId": f"s-{sess_count}",
                            "models": {
                                "currentModelId": "gemini-4-neon-high",
                                "availableModels": AVAILABLE_MODELS,
                            },
                        },
                    }
                )
        elif method == "session/set_model":
            if MODE == "model_error":
                _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "model_not_found"}})
            else:
                _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "session/prompt":
            sid = params.get("sessionId")
            if MODE == "lines":
                _send(
                    {
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": sid,
                            "update": {
                                "sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": "click 500 250\n"},
                            },
                        },
                    }
                )
                _send(
                    {
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": sid,
                            "update": {
                                "sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": 'done "clicked"\n'},
                            },
                        },
                    }
                )
                _send(
                    {
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": sid,
                            "update": {
                                "sessionUpdate": "usage_update",
                                "_meta": {"antigravity": {"turnUsage": {"inputTokens": 42, "outputTokens": 11}}},
                            },
                        },
                    }
                )
                _send({"jsonrpc": "2.0", "id": req_id, "result": {"usage": {"inputTokens": 42, "outputTokens": 11}}})
            elif MODE == "permission_request":
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": 9001,
                        "method": "session/request_permission",
                        "params": {"sessionId": sid, "tool": "run_command"},
                    }
                )
                # Wait briefly so client's cancellation reply can be logged before exit
                time.sleep(0.3)
                _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
            elif MODE == "client_method":
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": 9002,
                        "method": "fs/write_text_file",
                        "params": {"sessionId": sid, "path": "/tmp/nope", "content": "x"},
                    }
                )
                time.sleep(0.3)
                _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
            elif MODE == "tool_call_update":
                _send(
                    {
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": sid,
                            "update": {"sessionUpdate": "tool_call", "name": "run_shell"},
                        },
                    }
                )
                time.sleep(0.3)
                _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
            elif MODE == "prompt_error":
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32000, "message": "authentication required sk-secret1234567890abcdef"},
                    }
                )
            elif MODE == "eof_mid_turn":
                sys.stderr.write("fatal: connection dropped\n")
                sys.stderr.flush()
                sys.exit(2)
            elif MODE == "hang":
                # Leave the prompt open and keep reading stdin so session/cancel is logged.
                pass
        elif method == "session/cancel":
            _log({"event": "cancelled", "sessionId": params.get("sessionId")})
        elif method == "session/close":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {}})


if __name__ == "__main__":
    main()
