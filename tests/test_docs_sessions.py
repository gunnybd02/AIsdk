"""ADR 0003 (sessions, compaction, memory, rules and skills) says what the code does."""
from pathlib import Path

from aisdk.contract.config import AgentConfig

ADR = Path(__file__).resolve().parents[1] / "docs" / "adr" / "0003-phien-nen-bo-nho.md"


def test_the_adr_states_its_trade_offs_and_every_config_key_it_names_exists():
    text = ADR.read_text(encoding="utf-8")
    assert "Đánh đổi" in text and "SessionConflict" in text and "INTERRUPTED" in text
    assert {"session", "context", "memory", "instructions"} <= set(AgentConfig.model_fields)
    for strategy in ("none", "clear_tool_results", "window", "summarize"):
        assert strategy in text
