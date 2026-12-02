"""Test helpers: a scripted model, a clock that does not wait, and the shared check of the model port.

This package sees only ``aisdk.contract`` and ``aisdk.ports``.
"""
from aisdk.testkit.fake_model import FakeClock, FakeModel, ScriptItem, text_response, tool_call_response
from aisdk.testkit.model_suite import check_model_provider

__all__ = ["FakeClock", "FakeModel", "ScriptItem", "text_response", "tool_call_response", "check_model_provider"]
