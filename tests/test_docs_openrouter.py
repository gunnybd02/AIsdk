"""ADR 0005 (the OpenRouter adapter and the first live run) states its results and limits, and holds no key."""
from pathlib import Path

ADR = Path(__file__).resolve().parents[1] / "docs" / "adr" / "0005-openrouter-chay-that.md"


def test_the_adr_states_its_results_and_limits():
    text = ADR.read_text(encoding="utf-8")
    for needle in ("Đánh đổi", "served_by", "reasoning_details", "InferenceNet", "5120", "5248", "allow_fallbacks", "api_key"):
        assert needle in text, needle
    assert "KEY" not in text.replace("OPENROUTER_API_KEY", "").replace("OPENROUTERKEY1", "").replace("api_key", ""), "no key in the docs"
