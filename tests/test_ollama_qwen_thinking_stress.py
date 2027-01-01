"""Stress test: Ollama qwen3-vl:8b with thinking headroom under reasoning pressure.

This test forces the model to do more reasoning to verify headroom prevents
"planner returned no text" errors.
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
async def test_qwen3_vl_complex_reasoning():
    """Test complex reasoning task that would exhaust 600 tokens without headroom."""
    config = Config()
    config.max_tokens = 600
    config.ollama = {"think": False}

    provider = create_openai_compatible("qwen3-vl:8b", config, vendor="ollama")

    # A prompt that forces extensive reasoning before the answer
    messages = [
        Message(role="system", content="You are a helpful assistant. Think step by step."),
        Message(role="user", content=(
            "Think through this carefully: What is 17 * 23 * 19? "
            "Show your reasoning step by step, then give the final answer."
        )),
    ]

    content_chunks = []
    async for chunk in provider.stream(messages, max_tokens=600):
        content_chunks.append(chunk)

    full_content = "".join(content_chunks).strip()
    # Avoid print encoding issues on Windows cp1254
    print(f"Response length: {len(full_content)}")
    print(f"Timing: {provider.timing}")

    # Should get actual content with reasoning + answer
    assert full_content, "Expected non-empty content"
    assert len(full_content) > 10, f"Expected substantial response, got: {full_content}"

    # With headroom (2648 max), output_tokens should be > 600 if reasoning is extensive
    # At minimum, should not be empty (the "no text" error)
    assert provider.timing.output_tokens > 0, "No tokens generated"


@pytest.mark.skipif(not _ollama_running(), reason="Ollama not running on localhost:11434")
@pytest.mark.asyncio
async def test_qwen3_vl_empty_frame_simulation():
    """Simulate an empty screen scenario (minimal visual content).

    In Freefall, an empty Notepad window gives the model little to reason about,
    but thinking models may still spend tokens reasoning about what to do.
    """
    config = Config()
    config.max_tokens = 600
    config.ollama = {"think": False}

    provider = create_openai_compatible("qwen3-vl:8b", config, vendor="ollama")

    # Minimal prompt - like an empty screen
    messages = [
        Message(role="system", content="You are a computer control agent."),
        Message(role="user", content="The screen shows an empty text editor. What should I do?"),
    ]

    content_chunks = []
    async for chunk in provider.stream(messages, max_tokens=600):
        content_chunks.append(chunk)

    full_content = "".join(content_chunks).strip()
    print(f"Empty screen response length: {len(full_content)}")
    print(f"Timing: {provider.timing}")

    # Should not return empty (the "planner returned no text" failure)
    assert full_content, "Expected non-empty content for empty screen scenario"
    assert provider.timing.output_tokens > 0, "No tokens generated"


if __name__ == "__main__":
    asyncio.run(test_qwen3_vl_complex_reasoning())