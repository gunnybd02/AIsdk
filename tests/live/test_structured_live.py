"""Structured output on real models through OpenRouter: four invoices with traps (a dotted thousands separator, a currency
symbol, a discount, no note), three modes, two models. Each run must give an object that fits the schema; the report says how
many fit, how many had the right values, how many answers went back to be fixed, the cost and the time. Runs only with
AISDK_LIVE=1."""
import asyncio
import time
from typing import Literal, Optional

import pytest
from pydantic import BaseModel, Field, field_validator

from aisdk.config_loader import build_agent, config_from_dict
from aisdk.contract.errors import AisdkError
from aisdk.core.output import OutputSpec

pytestmark = pytest.mark.live

MODELS = {"deepseek": "openrouter/deepseek/deepseek-v4.1-flash-1017", "claude": "openrouter/anthropic/claude-haiku-5.5"}


class Line(BaseModel):
    item: str
    quantity: int = Field(ge=1)
    price: float = Field(gt=0)


class Invoice(BaseModel):
    number: str
    currency: Literal["USD", "EUR", "VND"]
    total: float = Field(gt=0)
    lines: list[Line] = Field(min_length=1)
    note: Optional[str] = None


DOCS = [
    ("Hoá đơn số HD-0042, Trà Hà Nội. 2 gói trà xanh, đơn giá 120.000 đồng; 1 ấm trà 350.000 đồng. Tổng cộng: 590.000 đồng.",
     {"number": "HD-0042", "currency": "VND", "total": 590000}),
    ("INVOICE #A-17 from Blue Mug Co. 3 mugs at $12.50 each, 1 shipping fee $5. Discount -$2.50. Amount due: $40.00. "
     "Note: thank you!", {"number": "A-17", "currency": "USD", "total": 40.0}),
    ("Rechnung R-2026-9. 1x Kaffeemaschine 249,00 €, 2x Filter 4,50 €. Gesamt: 258,00 €.",
     {"number": "R-2026-9", "currency": "EUR", "total": 258.0}),
    ("Receipt 7781 — 4 notebooks @ 2.25 USD, 2 pens @ 1.10 USD. Total 11.20 USD. No notes.",
     {"number": "7781", "currency": "USD", "total": 11.2}),
]


def right(output, expected):
    return (output["number"].lstrip("#") == expected["number"] and output["currency"] == expected["currency"]
            and abs(output["total"] - expected["total"]) < 0.01)


async def one(model, mode, text):
    options = {"openrouter": {"require_parameters": True}} if mode == "native" else {}
    agent = build_agent(config_from_dict({"model": model, "max_tokens": 1500, "provider_options": options,
                                          "system": "You extract invoices exactly as written. Amounts are plain numbers."}))
    started = time.monotonic()
    result = await agent.run(f"Extract this invoice:\n{text}", output=OutputSpec.from_model(Invoice, mode=mode, max_retries=2))
    return result, time.monotonic() - started


@pytest.mark.parametrize("name", list(MODELS))
@pytest.mark.parametrize("mode", ["tool", "native", "prompted"])
def test_each_mode_gives_invoices_that_fit_the_schema(name, mode, report):
    rows, unsupported = [], None
    for text, expected in DOCS:
        try:
            result, seconds = asyncio.run(one(MODELS[name], mode, text))
        except AisdkError as e:  # a provider with no host for the JSON schema mode refuses the request
            unsupported = str(e)[:160]
            break
        rejected = sum(1 for e in result.events if e.type == "output_rejected")
        rows.append({"fit": result.output is not None, "right": result.output is not None and right(result.output, expected),
                     "fixes": rejected, "stop": result.stop, "cost": result.usage.cost_usd or 0.0, "seconds": round(seconds, 1),
                     "steps": result.steps})
    if unsupported is not None:
        report(model=name, mode=mode, unsupported=unsupported)
        assert mode == "native", f"only the native mode may be missing a host: {unsupported}"
        pytest.skip(f"{name} has no host for the JSON schema mode through OpenRouter")
    report(model=name, mode=mode, fit=f"{sum(r['fit'] for r in rows)}/{len(rows)}", right=f"{sum(r['right'] for r in rows)}/{len(rows)}",
           fixes=[r["fixes"] for r in rows], steps=[r["steps"] for r in rows], cost=round(sum(r["cost"] for r in rows), 6),
           seconds=round(sum(r["seconds"] for r in rows), 1), stops=[r["stop"] for r in rows])
    assert sum(r["fit"] for r in rows) >= (len(rows) if mode == "tool" else len(rows) - 1)
    assert sum(r["right"] for r in rows) >= len(rows) - 1


class StrictInvoice(Invoice):
    """A business rule the schema does not show: the model only learns it from the error, so the answer must be fixed."""

    @field_validator("number")
    @classmethod
    def _house_style(cls, number: str) -> str:
        import re
        if not re.fullmatch(r"[A-Z]{2,}-\d+", number):
            raise ValueError("our invoice numbers look like ABC-123: two or more capital letters, a dash, digits "
                             "(for a number with no letters, put REC- before it)")
        return number


@pytest.mark.parametrize("name", list(MODELS))
def test_a_rule_the_model_cannot_see_is_learned_from_the_errors_and_fixed(name, report):
    async def go():
        agent = build_agent(config_from_dict({"model": MODELS[name], "max_tokens": 1500}))
        return await agent.run(f"Extract this invoice:\n{DOCS[3][0]}", output=OutputSpec.from_model(StrictInvoice, max_retries=2))

    result = asyncio.run(go())
    rejected = [e for e in result.events if e.type == "output_rejected"]
    report(model=name, stop=result.stop, number=(result.output or {}).get("number"), fixes=len(rejected), steps=result.steps,
           first_error=rejected[0].errors[0][:120] if rejected else None, cost=round(result.usage.cost_usd or 0, 6))
    assert result.stop == "completed" and result.output["number"] == "REC-7781"
    assert len(rejected) >= 1, "the first answer broke the hidden rule and was sent back"
