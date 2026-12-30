"""DeepSeek speech takes only its documented WAV sample rates.

A recording at any other rate is resampled before upload. A recording at a
supported rate keeps its samples exactly. Offline: a mock transport reads
the WAV that would be sent.
"""

import asyncio
import io
import struct
import wave

import httpx
import pytest

from freefall.audio import stt as stt_mod


def sent_wav(monkeypatch, rate):
    seen = {}

    def handler(request):
        body = request.content
        wav = body[body.index(b"RIFF") :]
        size = int.from_bytes(wav[4:8], "little") + 8
        with wave.open(io.BytesIO(wav[:size])) as w:
            seen["rate"] = w.getframerate()
            seen["frames"] = w.readframes(w.getnframes())
        return httpx.Response(200, json={"text": "ouvrir les notes"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(stt_mod, "client", lambda base_url="": client)
    pcm = b"".join(struct.pack("<h", i % 2000 - 1000) for i in range(rate // 5))
    backend = stt_mod.DeepSeekTranscription(api_key="test", base_url="https://asr.invalid")
    try:
        assert asyncio.run(backend.transcribe(pcm, rate)) == "ouvrir les notes"
    finally:
        asyncio.run(client.aclose())
    return pcm, seen


@pytest.mark.parametrize("rate", [11025, 96000])
def test_unsupported_rate_is_resampled_before_upload(monkeypatch, rate):
    _, seen = sent_wav(monkeypatch, rate)
    assert seen["rate"] == 16000
    assert len(seen["frames"]) == 2 * 3200


def test_supported_rate_keeps_its_samples(monkeypatch):
    pcm, seen = sent_wav(monkeypatch, 44100)
    assert seen["rate"] == 44100
    assert seen["frames"] == pcm
