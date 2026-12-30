"""doctor must not say "All good" when the selected local provider cannot serve a model (#113)."""

import httpx
import pytest

from freefall import cli
from freefall.cli import doctor_fixes, main
from freefall.config import Config

ALL_OK = [
    ("Screen Recording", "ok", ""),
    ("Input Monitoring", "ok", ""),
    ("Post events", "ok", ""),
    ("Accessibility", "ok", ""),
    ("Microphone", "ok", ""),
]
PORTS = {"ollama": 11434, "lmstudio": 1234, "vllm": 8000}
MODELS = {"object": "list", "data": [{"id": "fixture"}]}


def _clear_keys(monkeypatch):
    for name in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "CLAUDE_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENROUTER_API_KEY",
        "TYPESAFE_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def _doctor(monkeypatch, capsys, tmp_path, provider: str, handler, *args) -> str:
    """Run `freefall doctor` end to end with the OS checks stubbed and the local servers mocked."""
    _clear_keys(monkeypatch)
    # Voice is set up (its default needs this key), so only the planner is checked.
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.chdir(tmp_path)
    toml = tmp_path / "freefall.toml"
    toml.write_text(f'provider = "{provider}"\ndecider = "local"\n')
    real = cli._local_servers
    monkeypatch.setattr(cli, "_local_servers", lambda cfg: real(cfg, transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(cli, "_perm_checks", lambda: ALL_OK)
    monkeypatch.setattr(cli, "app_selection", lambda: (None, None))
    monkeypatch.setattr(cli, "_port_open", lambda host, port: True)
    monkeypatch.setattr(cli, "pointer_check", lambda cfg: ("ok", None))
    monkeypatch.setattr(cli, "chatgpt_plan_check", lambda cfg: ("not used", None))
    monkeypatch.setattr(cli, "agent_accounts_check", lambda: [])  # no real CLI runs
    assert main(["doctor", "--config", str(toml), *args]) == 0
    return capsys.readouterr().out


def _only(vendor: str, response):
    """A handler where only `vendor`'s port gives `response`; the others answer with a model list."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.port != PORTS[vendor]:
            return httpx.Response(200, json=MODELS)
        if isinstance(response, Exception):
            raise response
        return response

    return handler


BROKEN = {
    "invalid model rows": httpx.Response(200, json={"data": [None, {}, {"id": 42}, {"id": "   "}]}),
    "refused": httpx.ConnectError("connection refused"),
    "http 503": httpx.Response(503, text="Service Unavailable"),
    "no models": httpx.Response(200, json={"object": "list", "data": []}),
    "null models": httpx.Response(200, json={"object": "list", "data": None}),
    "not json": httpx.Response(200, text="<html>not a model server</html>"),
}


@pytest.mark.parametrize("vendor", sorted(PORTS))
@pytest.mark.parametrize("case", sorted(BROKEN))
def test_doctor_flags_selected_local_provider_that_cannot_serve(monkeypatch, capsys, tmp_path, vendor, case):
    out = _doctor(monkeypatch, capsys, tmp_path, f"{vendor}:fixture", _only(vendor, BROKEN[case]))
    assert "All good" not in out
    assert "To fix (1):" in out
    assert f"The configured model {vendor}:fixture" in out


@pytest.mark.parametrize("vendor", sorted(PORTS))
def test_doctor_all_good_when_selected_local_provider_lists_models(monkeypatch, capsys, tmp_path, vendor):
    out = _doctor(monkeypatch, capsys, tmp_path, f"{vendor}:fixture", lambda request: httpx.Response(200, json=MODELS))
    assert "All good" in out


def test_doctor_counts_only_usable_models_in_a_mixed_list(monkeypatch, capsys, tmp_path):
    rows = [None, {"id": " "}, {"id": "fixture"}, {"id": False}]
    out = _doctor(monkeypatch, capsys, tmp_path, "lmstudio:fixture", lambda _: httpx.Response(200, json={"data": rows}))
    assert "(1 models)" in out
    assert "All good" in out


@pytest.mark.parametrize(
    ("model", "listed", "missing"),
    [
        ("fixture", "other:latest", True),
        ("fixture:8b", "fixture:latest", True),
        ("fixture", "fixture:latest", False),
        ("Team/Fixture", "team/fixture:latest", False),
        ("registry.ollama.ai/library/fixture", "fixture:latest", False),
        ("fixture:8b", "fixture:8b", False),
        ("fixture:cloud", "other:latest", False),
        ("fixture:8b-cloud", "other:latest", False),
    ],
)
def test_doctor_checks_the_configured_ollama_model(monkeypatch, capsys, tmp_path, model, listed, missing):
    response = httpx.Response(200, json={"data": [{"id": listed}]})
    out = _doctor(monkeypatch, capsys, tmp_path, f"ollama:{model}", _only("ollama", response))
    if missing:
        assert "All good" not in out
        assert f"Ollama did not list the configured model ollama:{model}" in out
        assert "ollama list" in out
    else:
        assert "All good" in out


@pytest.mark.parametrize("vendor", ["lmstudio", "vllm"])
@pytest.mark.parametrize(
    ("model", "listed", "missing"),
    [
        ("vision:4b", "vision:8b", True),
        ("vision:4b", "vision:4b", False),
        ("Team/Model", "team/model", True),
        ("vision", "vision:latest", True),
    ],
)
def test_doctor_checks_exact_local_model_ids(monkeypatch, capsys, tmp_path, vendor, model, listed, missing):
    calls = []

    def respond(request):
        calls.append(request.method)
        name = listed if request.url.port == PORTS[vendor] else model
        return httpx.Response(200, json={"data": [None, {"id": " "}, {"id": name}]})

    spec = f"{vendor}:{model}"
    out = _doctor(monkeypatch, capsys, tmp_path, spec, respond)
    assert calls == ["GET"] * 3
    assert ("All good" in out) == (not missing)
    if missing:
        assert f"did not list the configured model {spec}" in " ".join(out.split())
        assert "--ping-spec" in out


@pytest.mark.parametrize("vendor", ["lmstudio", "vllm"])
@pytest.mark.parametrize("pinged, ok", [("alias", True), ("other", True), ("alias", False)])
def test_only_a_successful_ping_of_the_selected_alias_clears_the_warning(
    monkeypatch, capsys, tmp_path, vendor, pinged, ok
):
    async def ping(spec, cfg):
        assert spec == f"{vendor}:{pinged}"
        return ok, "ok" if ok else "HTTP 404"

    monkeypatch.setattr(cli, "_ping", ping)
    response = httpx.Response(200, json=MODELS)
    out = _doctor(
        monkeypatch,
        capsys,
        tmp_path,
        f"{vendor}:alias",
        _only(vendor, response),
        "--ping",
        "--ping-spec",
        f"{vendor}:{pinged}",
    )
    confirmed = ok and pinged == "alias"
    assert ("All good" in out) == confirmed
    assert ("answered the text ping" in " ".join(out.split())) == confirmed
    if not ok:
        assert "HTTP 404" in out
        assert "Its text ping failed" in " ".join(out.split())
        assert "--ping-spec" not in out


@pytest.mark.parametrize("vendor", ["lmstudio", "vllm"])
def test_doctor_skips_id_advice_for_remote_gateways(monkeypatch, capsys, tmp_path, vendor):
    monkeypatch.setenv(f"FREEFALL_{vendor.upper()}_BASE_URL", "https://gateway.example.org/v1")
    out = _doctor(monkeypatch, capsys, tmp_path, f"{vendor}:alias", lambda _: httpx.Response(200, json=MODELS))
    assert "All good" in out
    assert "not listed" not in out


def test_doctor_fix_names_the_server_and_another_local_one(monkeypatch):
    _clear_keys(monkeypatch)
    fixes = doctor_fixes(ALL_OK, set(), {"lmstudio"}, Config(provider="ollama:llama3", decider="local"))
    assert len(fixes) == 1
    assert "Ollama" in fixes[0] and "ollama serve" in fixes[0] and "--provider lmstudio:" in fixes[0]


def test_doctor_flags_selected_local_server_even_with_another_local_up_and_a_key(monkeypatch):
    # Another local server lists models and a cloud key is set: neither runs the selected model.
    _clear_keys(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    fixes = doctor_fixes(ALL_OK, {"openrouter"}, {"ollama", "vllm"}, Config(provider="lmstudio:qwen", decider="local"))
    assert len(fixes) == 1 and "LM Studio" in fixes[0] and "--provider ollama:" in fixes[0]


def test_doctor_fix_for_unreachable_local_provider_with_a_key_for_another(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    fixes = doctor_fixes(ALL_OK, {"openrouter"}, set(), Config(provider="vllm:qwen", decider="local"))
    assert len(fixes) == 1 and "vLLM" in fixes[0] and "--provider openrouter:" in fixes[0]


def test_local_servers_with_no_models_are_not_up():
    local = [
        ("ollama", "reachable at http://127.0.0.1:11434/v1 (0 models)"),
        ("lmstudio", "reachable at http://127.0.0.1:1234/v1 (2 models)"),
        ("vllm", "not running (http://127.0.0.1:8000/v1)"),
    ]
    assert cli._local_up(local) == {"lmstudio"}
