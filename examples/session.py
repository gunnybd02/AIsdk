"""Sessions, memory and skills, offline. Two runs share one saved conversation; in the first the model saves a note, in the
second that note is found again; a long conversation is shortened for the model but stored whole.

Run it:  python examples/session.py
"""
import tempfile
from pathlib import Path

from aisdk import build_agent
from aisdk.contract import AgentConfig, ContextConfig, InstructionsConfig, MemoryConfig, SessionConfig
from aisdk.testkit import FakeModel, text_response, tool_call_response


def main():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        skill = root / "skills" / "release"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: release\ndescription: how we cut a release\n---\n"
                                        "Tag the commit, then publish.\n", encoding="utf-8")
        config = AgentConfig(
            model="fake/demo", system="You are the release assistant.",
            session=SessionConfig(dir=str(root / "sessions")),
            memory=MemoryConfig(dir=str(root / "memory"), recall=2),
            context=ContextConfig(strategy="window", max_tokens=2000),
            instructions=InstructionsConfig(skills=(str(root / "skills"),)),
        )
        first = FakeModel([tool_call_response(("memory_save", {"text": "Releases are cut on Thursdays", "tags": ["ops"]})),
                           text_response("Noted: releases are on Thursdays.")])
        one = build_agent(config, providers=[first]).run_sync("Remember that releases are cut on Thursdays.", session="demo")
        print(f"run 1: {one.text}  (session {one.session_id}, version {one.session_version})")

        second = FakeModel([text_response("Thursday.")])
        two = build_agent(config, providers=[second]).run_sync("Which day are releases cut?", session="demo")
        request = second.requests[0]
        print(f"run 2: {two.text}  (session version {two.session_version})")
        print(f"       the model saw {len(request.messages)} messages, from the saved session")
        print(f"       system text: {[part.text.splitlines()[0] for part in request.system]}")
        print(f"       tools shown: {[tool.name for tool in request.tools]}")
        return two


if __name__ == "__main__":
    main()
