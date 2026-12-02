"""OpenRouter, offline. A scripted stand-in for the network answers like OpenRouter does, so you can see what the adapter sends
and keeps without a key: the host is pinned, the model's reasoning is kept, and in the second turn it goes back unchanged.

With a real key (``OPENROUTER_API_KEY``), delete the ``transport=`` line and run it for real; the numbers will be live ones.

Run it:  python examples/openrouter.py
"""
import json

from aisdk import InMemorySessionStore
from aisdk.adapters.anthropic import HttpResponse
from aisdk.adapters.openai_compat import OpenAICompatProvider
from aisdk.core.agent import Agent

MODEL = "openrouter/deepseek/deepseek-v4.1-flash-1017"
DETAILS = [{"type": "reasoning.text", "text": "s t r a w b e r r y: r at 3, 8, 9", "format": "unknown", "index": 0}]


class FakeOpenRouter:
    """Answers twice, the way OpenRouter does, and keeps the bodies it was sent."""

    def __init__(self):
        self.bodies = []
        self._answers = ["3", "Yes, I am sure: three."]

    async def post(self, url, headers, body, timeout):
        self.bodies.append(json.loads(body))
        message = {"role": "assistant", "content": self._answers.pop(0), "reasoning_details": DETAILS}
        answer = {"id": f"gen-{len(self.bodies)}", "provider": "Sail Research",
                  "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                  "usage": {"prompt_tokens": 40, "completion_tokens": 20, "cost": 0.00002,
                            "prompt_tokens_details": {"cached_tokens": 0}}}
        return HttpResponse(status=200, headers={}, body=json.dumps(answer).encode())


def main():
    network = FakeOpenRouter()
    options = {"only": ["sail-research/fp4/us"], "allow_fallbacks": False, "reasoning": True}  # pin the host, keep reasoning
    provider = OpenAICompatProvider("openrouter", base_url="https://openrouter.ai/api/v1", api_key="demo-key",
                                    options=options, transport=network)
    agent = Agent(model=MODEL, providers=[provider], session_store=InMemorySessionStore())

    first = agent.run_sync("How many r's are in the word 'strawberry'?", session="demo")
    second = agent.run_sync("Are you sure? Think carefully.", session="demo")

    sent = network.bodies[0]
    print(f"pinned:   provider={sent['provider']}, reasoning={sent['reasoning']}")
    print(f"served:   {first.messages[-1].extra['served_by']} answered (cost ${first.usage.cost_usd})")
    print(f"turn 1:   {first.text}")
    back = [m for m in network.bodies[1]["messages"] if m["role"] == "assistant"][0]["reasoning_details"]
    print(f"turn 2:   {second.text}")
    print(f"reasoning sent back unchanged: {back == DETAILS}")
    return second


if __name__ == "__main__":
    main()
