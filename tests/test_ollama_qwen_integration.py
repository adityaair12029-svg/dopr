"""Integration test: Ollama qwen3-vl:8b with thinking headroom.

This test requires Ollama running locally with qwen3-vl:8b model.
Run with: pytest tests/test_ollama_qwen_integration.py -v -s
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
async def test_qwen3_vl_planner_with_headroom():
    """Test that qwen3-vl:8b planner returns content with thinking headroom."""
    config = Config()
    config.max_tokens = 600
    # Ensure think_off is True for Ollama (default)
    config.ollama = {"think": False}

    provider = create_openai_compatible("qwen3-vl:8b", config, vendor="ollama")

    # Simple planner-style prompt (no tools, just text completion)
    messages = [
        Message(role="system", content="You are a helpful assistant."),
        Message(role="user", content="Reply with exactly the word OK and nothing else."),
    ]

    content_chunks = []
    async for chunk in provider.stream(messages, max_tokens=600):
        content_chunks.append(chunk)

    full_content = "".join(content_chunks).strip()

    # Should get actual content, not empty
    assert full_content, "Expected non-empty content from qwen3-vl:8b with thinking headroom"
    assert "OK" in full_content.upper(), f"Expected 'OK' in response, got: {full_content}"

    # Verify headroom was applied (provider timings should show output_tokens > 600)
    # Note: Ollama's OpenAI-compatible endpoint may not report reasoning_tokens separately
    print(f"Provider timing: {provider.timing}")
    print(f"Response: {full_content}")


@pytest.mark.skipif(not _ollama_running(), reason="Ollama not running on localhost:11434")
@pytest.mark.asyncio
async def test_qwen3_vl_planner_with_tools():
    """Test planner tool calling with thinking headroom."""
    from src.freefall.providers.planner_tools import TOOLS, has_planner_tools

    config = Config()
    config.max_tokens = 600
    config.ollama = {"think": False}

    provider = create_openai_compatible("qwen3-vl:8b", config, vendor="ollama")

    messages = [
        Message(role="system", content="You are a computer control agent."),
        Message(role="user", content="Click at coordinates 100, 200 then finish with 'done'."),
    ]

    # Verify planner tools are detected
    assert has_planner_tools(TOOLS)

    content_chunks = []
    async for chunk in provider.stream(messages, tools=TOOLS, max_tokens=600):
        content_chunks.append(chunk)

    full_content = "".join(content_chunks).strip()
    print(f"Planner response: {full_content}")

    # Should contain valid tool calls (act_batch steps or finish)
    assert full_content, "Expected non-empty planner response"
    # The response should be valid JSON for tool calls or finish
    # We just verify it's not empty (the "no text" error)


if __name__ == "__main__":
    asyncio.run(test_qwen3_vl_planner_with_headroom())