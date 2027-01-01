"""Tests for openai-compatible thinking headroom (output_budget)."""

from src.freefall.providers.openai_compatible import (
    _is_thinking_model,
    output_budget,
    THINKING_HEADROOM,
    MAX_OUTPUT_CAP,
)


class TestIsThinkingModel:
    """Detection of thinking/reasoning models."""

    def test_qwen3_variants(self):
        assert _is_thinking_model("qwen3-vl:8b")
        assert _is_thinking_model("qwen3:14b")
        assert _is_thinking_model("qwen3-vl")
        assert _is_thinking_model("qwen3.5:7b")

    def test_glm_models(self):
        assert _is_thinking_model("glm-5.3-flash")
        assert _is_thinking_model("zai-org/glm-5.3-flash")

    def test_deepseek_reasoning(self):
        assert _is_thinking_model("deepseek-r1")
        assert _is_thinking_model("deepseek-reasoner")
        assert _is_thinking_model("deepseek-r1:7b")

    def test_explicit_tags(self):
        assert _is_thinking_model("my-reasoning-model")
        assert _is_thinking_model("thinking-model-v2")
        assert _is_thinking_model("opus-4")

    def test_non_thinking_models(self):
        assert not _is_thinking_model("gpt-4o")
        assert not _is_thinking_model("gpt-4o-mini")
        assert not _is_thinking_model("claude-3.5-sonnet")
        assert not _is_thinking_model("gemini-1.5-pro")
        assert not _is_thinking_model("llama3.1:8b")
        assert not _is_thinking_model("mistral:7b")
        assert not _is_thinking_model("phi3:mini")


class TestOutputBudget:
    """output_budget adds headroom only for thinking models."""

    def test_thinking_model_gets_headroom(self):
        # qwen3-vl:8b is a thinking model
        budget = output_budget("qwen3-vl:8b", 600)
        assert budget == 600 + THINKING_HEADROOM  # 2648

    def test_thinking_model_at_cap(self):
        # Very large max_tokens should not exceed MAX_OUTPUT_CAP
        budget = output_budget("qwen3-vl:8b", MAX_OUTPUT_CAP)
        assert budget == MAX_OUTPUT_CAP

    def test_thinking_model_close_to_cap(self):
        # 32000 + 2048 > 32768, should cap at MAX_OUTPUT_CAP
        budget = output_budget("qwen3-vl:8b", 32000)
        assert budget == MAX_OUTPUT_CAP

    def test_non_thinking_model_no_headroom(self):
        budget = output_budget("gpt-4o", 600)
        assert budget == 600

    def test_non_thinking_model_at_cap(self):
        budget = output_budget("gpt-4o", MAX_OUTPUT_CAP)
        assert budget == MAX_OUTPUT_CAP

    def test_case_insensitive_detection(self):
        # Model names with different casing
        assert output_budget("QWEN3-VL:8B", 600) == 600 + THINKING_HEADROOM
        assert output_budget("Glm-5.3-Flash", 600) == 600 + THINKING_HEADROOM

    def test_path_style_model_names(self):
        # Models with org prefix like "zai-org/glm-5.3-flash"
        assert output_budget("zai-org/glm-5.3-flash", 600) == 600 + THINKING_HEADROOM
        assert output_budget("qwen/qwen3-vl-7b", 600) == 600 + THINKING_HEADROOM

    def test_tag_in_middle_of_name(self):
        # Models with reasoning/thinking tag anywhere
        assert output_budget("my-reasoning-model", 600) == 600 + THINKING_HEADROOM
        assert output_budget("thinking-variant", 600) == 600 + THINKING_HEADROOM