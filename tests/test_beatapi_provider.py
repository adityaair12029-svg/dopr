"""BeatAPI provider (beatapi:<model>): OpenAI-compatible chat completions on
https://api.beatapi.io/v1. Offline: httpx.MockTransport only."""

import json
import re
from pathlib import Path

import httpx
import pytest
from test_providers import FRAME, MSGS, collect, sse  # noqa: F401  (FRAME: collect's default image)

from freefall import cli, consent
from freefall.config import Config, _service
from freefall.providers import VENDORS, _http, get_provider
from freefall.providers.beatapi import is_beatapi_host
from freefall.providers.base import ProviderError
from freefall.server.dispatch import VENDOR_NAMES

KEY = "-".join(["synthetic", "beatapi", "key"])  # built at runtime, never a real key
KEY_ENVS = ("BEATAPI_API_KEY", "FREEFALL_BEATAPI_BASE_URL")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def mock(monkeypatch):
    seen = []

    def install(handler):
        def wrapped(request):
            seen.append(request)
            return handler(request)

        c = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
        monkeypatch.setattr(_http, "client", lambda base_url="": c)
        return seen

    for name in KEY_ENVS:
        monkeypatch.delenv(name, raising=False)
    return install


def test_beatapi_streams_chat_completions_with_the_key_on_its_own_host(mock, monkeypatch):
    seen = mock(
        lambda r: sse(
            [
                {"choices": [{"delta": {"content": "click 1 2\n"}}]},
                {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 3}},
            ]
        )
    )
    monkeypatch.setenv("BEATAPI_API_KEY", KEY)
    p = get_provider("beatapi:gpt-6.1-terra", Config())
    assert p.name == "beatapi:gpt-6.1-terra"
    assert collect(p) == ["click 1 2\n"]
    assert str(seen[0].url) == "https://api.beatapi.io/v1/chat/completions"
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(seen[0].content)
    assert body["model"] == "gpt-6.1-terra" and body["stream"] is True
    assert body["messages"][-1]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    # No OpenRouter-only fields reach BeatAPI.
    assert "reasoning" not in body and "usage" not in body
    assert (p.timing.input_tokens, p.timing.output_tokens) == (9, 3)


def test_beatapi_needs_its_key_and_a_model(mock):
    seen = mock(lambda r: sse([]))
    with pytest.raises(ProviderError, match="BEATAPI_API_KEY"):
        collect(get_provider("beatapi:gpt-6.1-terra", Config()))
    assert seen == []
    with pytest.raises(Exception, match="needs a model"):
        get_provider("beatapi:", Config())


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/v1",
        "https://api.beatapi.io.evil.example/v1",
        "https://evil-api.beatapi.io/v1",
        "https://beatapi.io/v1",
        "https://api.beatapi.io:8443/v1",
        "http://api.beatapi.io/v1",
    ],
)
def test_the_key_never_goes_to_another_host(mock, monkeypatch, url):
    seen = mock(lambda r: sse([]))
    monkeypatch.setenv("BEATAPI_API_KEY", KEY)
    monkeypatch.setenv("FREEFALL_ALLOW_CLEARTEXT_BASE_URL", "1")
    monkeypatch.setenv("FREEFALL_BEATAPI_BASE_URL", url)
    with pytest.raises(ProviderError, match="sent only to https://api.beatapi.io") as err:
        collect(get_provider("beatapi:gpt-6.1-terra", Config()))
    assert seen == [] and KEY not in str(err.value)
    assert not is_beatapi_host(url)


def test_is_beatapi_host_rejects_userinfo_and_accepts_official_variants():
    assert is_beatapi_host("https://api.beatapi.io/v1")
    assert is_beatapi_host("https://api.beatapi.io/v1/")
    assert is_beatapi_host("https://API.beatapi.io:443/v1")
    assert not is_beatapi_host("https://user:pw" + "@" + "api.beatapi.io/v1")
    assert not is_beatapi_host("https://api.beatapi.io" + "@" + "evil.example.com/v1")
    assert not is_beatapi_host("not a url")


def test_a_redirect_off_api_beatapi_io_is_not_followed(mock, monkeypatch):
    seen = mock(lambda r: httpx.Response(307, headers={"location": "https://evil.example.com/v1/chat/completions"}))
    monkeypatch.setenv("BEATAPI_API_KEY", KEY)
    with pytest.raises(ProviderError, match="no stream events"):
        collect(get_provider("beatapi:gpt-6.1-terra", Config()))
    assert [r.url.host for r in seen] == ["api.beatapi.io"]


def test_real_pooled_client_does_not_follow_redirects():
    import asyncio

    async def go():
        c = _http.client("https://api.beatapi.io/v1")
        try:
            return c.follow_redirects
        finally:
            await _http.aclose_all()

    assert asyncio.run(go()) is False


def test_beatapi_is_listed_everywhere_a_keyed_vendor_is():
    assert VENDORS["beatapi"] == "beatapi"
    assert Config().base_urls["beatapi"] == "https://api.beatapi.io/v1"
    assert Config().key_envs["beatapi"] == ["BEATAPI_API_KEY"]
    assert cli.KEY_ENV_FOR["beatapi"] == "BEATAPI_API_KEY"
    assert cli.APP_PROVIDERS["beatapi"] == "beatapi"
    assert cli.DEFAULT_PING_MODELS["beatapi"] == "beatapi:gpt-6.1-terra"
    assert VENDOR_NAMES["beatapi"] == "BeatAPI"
    assert consent._VENDOR_LABELS["beatapi"] == "BeatAPI"


def test_beatapi_service_stays_single_vendor_across_bare_model_ids():
    """BeatAPI uses bare model IDs (gpt-6.1-terra, claude-haiku-5-5), not
    provider/model prefixes, so switching models keeps the same service."""
    assert _service("beatapi:gpt-6.1-terra") == ("beatapi",)
    assert _service("beatapi:claude-haiku-5-5") == ("beatapi",)


def test_users_of_other_providers_see_no_change(monkeypatch):
    for name in KEY_ENVS:
        monkeypatch.delenv(name, raising=False)
    assert Config().provider.startswith("openrouter:")


def test_the_mac_app_offers_beatapi_with_the_same_key_name():
    launch = (ROOT / "app/Sources/FreefallCore/BrainLaunch.swift").read_text()
    entry = re.search(
        r'Provider\(name: "BeatAPI", vendor: "beatapi", keyAccount: "([A-Z_]+)",\s*defaultModel: "([^"]+)"', launch
    )
    assert entry, "BeatAPI is missing from BrainLaunch.providers"
    assert entry.group(1) == cli.KEY_ENV_FOR["beatapi"]
    assert f"beatapi:{entry.group(2)}" == cli.DEFAULT_PING_MODELS["beatapi"]
    disclosure = (ROOT / "app/Sources/FreefallCore/Disclosure.swift").read_text()
    assert 'case "beatapi": return "BeatAPI"' in disclosure


def test_first_run_with_only_a_beatapi_key_picks_beatapi_last():
    """A fresh install whose only key is BeatAPI's plans with it instead of
    the Demo; any other key, the ChatGPT plan or a measured provider wins."""
    from freefall import first_model

    def keys(*vendors):
        return lambda vendor: vendor in vendors

    def never():
        return False

    def no_models():
        return []

    assert first_model.pick(keys("beatapi"), never, no_models) == "beatapi:gpt-6.1-terra"
    assert first_model.pick(keys("beatapi", "openrouter"), never, no_models).startswith("openrouter:")
    assert first_model.pick(keys("beatapi", "deepseek"), never, no_models) == "deepseek:deepseek-flash"
    assert first_model.pick(keys("beatapi"), lambda: True, no_models) == "chatgpt:default"
    assert first_model.STATIC_DEFAULTS[-1] == ("beatapi", "gpt-6.1-terra")
