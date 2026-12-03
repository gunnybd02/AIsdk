"""The groundwork of slice 8: the license, the pydantic cap, the CI job that tries the newest pydantic, and the stop reason of each
step in the cost report and the experiment harness."""
import hashlib
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APACHE_2_SHA256 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"  # the canonical LICENSE-2.0.txt


def test_the_license_is_the_apache_2_text_word_for_word():
    data = (REPO / "LICENSE.txt").read_bytes()
    assert hashlib.sha256(data).hexdigest() == APACHE_2_SHA256
    text = data.decode("utf-8")
    assert "Apache License" in text and "Version 2.0, January 2004" in text and "END OF TERMS AND CONDITIONS" in text


def test_pyproject_names_the_license_and_caps_pydantic_below_3():
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["license"] == {"text": "Apache-2.0"}
    assert project["tool"]["setuptools"]["license-files"] == ["LICENSE.txt"]
    assert project["project"]["dependencies"] == ["pydantic>=2.5,<3"]


def test_ci_has_a_job_with_the_newest_pydantic_that_never_blocks_a_merge():
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = ci.split("pydantic-latest:")[1]
    assert "continue-on-error: true" in job and "pip install --upgrade --pre pydantic" in job and "pytest -q" in job
    assert ci.split("pydantic-latest:")[0].count("continue-on-error") == 0, "the main test job still blocks"


def test_the_cost_report_shows_why_each_answer_ended():
    sys.path.insert(0, str(REPO / "tests" / "live"))
    from costreport import summarize

    from aisdk.contract import ModelResponse, TextPart, Usage
    from aisdk.core.agent import Agent
    from aisdk.testkit import FakeModel, text_response

    cut = ModelResponse(model="", content=(TextPart(text="half"),), stop_reason="max_tokens", usage=Usage(input_tokens=5, output_tokens=9))
    result = Agent(model="fake/x", providers=[FakeModel([cut, text_response("rest")])], on_max_tokens="continue").run_sync("go")
    report = summarize(result, REPO)
    assert [s.stop_reason for s in report.steps] == ["max_tokens", "end_turn"]
    table = report.render("t")
    assert "stop" in table.splitlines()[1] and "max_tokens" in table and "end_turn" in table


def test_the_experiment_harness_records_the_stop_reasons_of_an_attempt():
    sys.path.insert(0, str(REPO / "tests" / "experiments"))
    import implementer as im

    fields = im.Result.__dataclass_fields__
    assert "stop_reasons" in fields and "last_stop_reason" in fields
