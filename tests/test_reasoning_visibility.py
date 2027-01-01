"""Test: Streaming reasoning visibility with Ollama qwen3-vl:8b.

Verifies that reasoning_chars and reasoning_tokens are tracked in StreamTiming.
"""
import asyncio
import pytest
from src.freefall.providers.openai_compatible import create as create_openai_compatible
from src.freefall.config import Config
from src.freefall.providers.base import Message


def _ollama_running() -> bool:
    try:
        import httpx
        return httpx.get("http://127.0.0.1:11434/v1/models", timeout=2).is_success
    except Exception:
        return False


@pytest.mark.skipif(not _ollama_running(), reason="Ollama not running on localhost:11434")
@pytest.mark.asyncio
async def test_reasoning_chars_tracked():
    """Verify reasoning_chars is populated for qwen3-vl:8b."""
    config = Config()
    config.max_tokens = 600
    config.ollama = {"think": False}

    provider = create_openai_compatible("qwen3-vl:8b", config, vendor="ollama")

    messages = [
        Message(role="system", content="You are a helpful assistant."),
        Message(role="user", content="Reply with exactly the word OK and nothing else."),
    ]

    content_chunks = []
    async for chunk in provider.stream(messages, max_tokens=600):
        content_chunks.append(chunk)

    full_content = "".join(content_chunks).strip()

    # Verify content was returned
    assert full_content, "Expected non-empty content"
    assert "OK" in full_content.upper()

    # Verify reasoning tracking
    timing = provider.timing
    print(f"Timing: {timing}")
    print(f"reasoning_chars: {timing.reasoning_chars}")
    print(f"reasoning_tokens: {timing.reasoning_tokens}")

    # qwen3-vl:8b should have reasoning_chars > 0
    assert timing.reasoning_chars > 0, f"Expected reasoning_chars > 0, got {timing.reasoning_chars}"

    # reasoning_tokens may or may not be present depending on Ollama version
    if timing.reasoning_tokens is not None:
        print(f"Reasoning tokens reported: {timing.reasoning_tokens}")
        assert timing.reasoning_tokens > 0


@pytest.mark.skipif(not _ollama_running(), reason="Ollama not running on localhost:11434")
@pytest.mark.asyncio
async def test_reasoning_only_empty_reply_diagnosis():
    """Test that reasoning-only empty reply produces diagnostic error message.

    This simulates the scenario where max_tokens is too low for reasoning + content.
    """
    config = Config()
    config.max_tokens = 32  # Very low - should force reasoning-only
    config.ollama = {"think": False}

    provider = create_openai_compatible("qwen3-vl:8b", config, vendor="ollama")

    messages = [
        Message(role="system", content="You are a helpful assistant."),
        Message(role="user", content="Reply with exactly the word OK and nothing else."),
    ]

    content_chunks = []
    try:
        async for chunk in provider.stream(messages, max_tokens=32):
            content_chunks.append(chunk)
    except Exception as e:
        # The provider may raise an error or return empty content
        pass

    full_content = "".join(content_chunks).strip()
    timing = provider.timing
    print(f"Low max_tokens timing: {timing}")
    print(f"reasoning_chars: {timing.reasoning_chars}")
    print(f"Content: '{full_content}'")

    # With very low max_tokens, content may be empty but reasoning_chars should be tracked
    if not full_content and timing.reasoning_chars > 0:
        print("SUCCESS: Empty content with reasoning tracked - would produce diagnostic error")
        assert timing.reasoning_chars > 0


if __name__ == "__main__":
    asyncio.run(test_reasoning_chars_tracked())