"""ADR 0004 (durable runs, resume, pausing for approval) names the real classes and configuration keys, and states its limits."""
from pathlib import Path

from aisdk.contract.config import DurableConfig

ADR = Path(__file__).resolve().parents[1] / "docs" / "adr" / "0004-chay-ben.md"


def test_the_adr_names_the_real_pieces_and_states_its_limits():
    text = ADR.read_text(encoding="utf-8")
    for needle in ("Đánh đổi", "RunConflict", "PauseRequested", "plan_resume", "RunFinished", "unfinished"):
        assert needle in text, needle
    assert set(DurableConfig.model_fields) == {"dir", "unfinished"}
