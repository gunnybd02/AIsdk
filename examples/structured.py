"""Structured output, offline. The agent must give its final answer as an ``Invoice``; a scripted model first answers with a
currency that is not allowed and a negative total, gets the errors back, and fixes them. The run returns typed data.

With a real model, drop ``providers=[model]`` and use a model string you have a key for, such as
``openrouter/deepseek/deepseek-v4.1-flash-1017`` (``OPENROUTER_API_KEY``): the code stays the same.

Run it:  python examples/structured.py
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field

from aisdk.core import Agent
from aisdk.testkit import FakeModel, tool_call_response


class Line(BaseModel):
    item: str
    quantity: int = Field(ge=1)
    price: float = Field(gt=0)


class Invoice(BaseModel):
    number: str
    currency: Literal["USD", "EUR", "VND"]
    total: float = Field(gt=0)
    lines: list[Line]
    note: Optional[str] = None


TEXT = "Invoice INV-7 from Hanoi Tea: 2 x green tea at 120000 dong, 1 x teapot at 350000 dong. Total 590000 dong."

model = FakeModel([
    tool_call_response(("final_result", {"number": "INV-7", "currency": "DONG", "total": -590000,
                                         "lines": [{"item": "green tea", "quantity": 2, "price": 120000}]})),
    tool_call_response(("final_result", {"number": "INV-7", "currency": "VND", "total": 590000,
                                         "lines": [{"item": "green tea", "quantity": 2, "price": 120000},
                                                   {"item": "teapot", "quantity": 1, "price": 350000}]})),
])
agent = Agent(model="fake/invoices", providers=[model], system="You read invoices.")


def main() -> Invoice:
    result = agent.run_sync(f"Extract the invoice: {TEXT}", output=Invoice)
    for event in result.events:
        if event.type == "output_rejected":
            print(f"answer {event.attempt} sent back:", *event.errors, sep="\n  ")
        elif event.type == "output_accepted":
            print(f"accepted after {event.rejected} fix(es)")
    invoice = result.output_as(Invoice)
    print(f"{invoice.number}: {invoice.total:,.0f} {invoice.currency}, {len(invoice.lines)} lines (stop={result.stop})")
    return invoice


if __name__ == "__main__":
    main()
