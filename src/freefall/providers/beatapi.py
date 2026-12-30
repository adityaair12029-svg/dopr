"""BeatAPI: one key for vision and text models through an OpenAI-compatible API,
e.g. beatapi:gpt-6.1-terra, beatapi:gpt-6-luna, or beatapi:claude-haiku-5-5.

Any id from https://api.beatapi.io/v1/models with Vision capability on the
OpenAI-compatible endpoint works; docs: https://beatapi.io/docs

The key is sent only to https://api.beatapi.io. A [base_urls] beatapi (or
FREEFALL_BEATAPI_BASE_URL) override that points elsewhere fails before any
request, so the key and the screen never reach another host.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from .base import ProviderError
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = "https://api.beatapi.io/v1"
KEY_HOST = "api.beatapi.io"


def is_beatapi_host(url: str) -> bool:
    """True only for https on exactly api.beatapi.io (default port, no userinfo)."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and (parts.hostname or "") == KEY_HOST
        and parts.username is None
        and parts.password is None
        and "@" not in parts.netloc
        and port in (None, 443)
    )


class BeatAPIProvider(OpenAICompatibleProvider):
    vendor = "beatapi"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no BeatAPI key (set BEATAPI_API_KEY)")
        if not is_beatapi_host(self.base_url):
            # Never hand the key to a host that is not BeatAPI.
            raise ProviderError(
                f"the BeatAPI key is sent only to {BASE_URL} (use openai-compatible:<model> for another server)"
            )
        return super().headers()


def create(model: str, config) -> BeatAPIProvider:
    return BeatAPIProvider(model, config.api_key("beatapi"), config.base_url("beatapi") or BASE_URL)
