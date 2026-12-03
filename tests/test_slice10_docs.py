"""The slice 10 docs are true: links exist, the README's Python runs (with a scripted model in place of the network) and its
[output] block loads, the ADR's table adds up and names the subset the checker supports, and nothing looks like a key."""
import re
import tomllib
from pathlib import Path

from aisdk.config_loader import config_from_dict
from aisdk.core.output import ANNOTATIONS, CHECKED
from aisdk.testkit import FakeModel, tool_call_response

REPO = Path(__file__).resolve().parents[1]
README = REPO / "README.md"
ADR = REPO / "docs" / "adr" / "0010-dau-ra-co-cau-truc.md"
TEXT = ADR.read_text(encoding="utf-8")


def test_links_in_the_readme_and_the_adr_point_at_files_that_exist():
    for doc in (README, ADR):
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


def test_the_readme_python_runs_with_a_scripted_model():
    block = next(b for b in re.findall(r"```python\n(.*?)```", README.read_text(encoding="utf-8"), re.S) if "output=Invoice" in b)
    network = 'build_agent(config_from_dict({"model": "openrouter/deepseek/deepseek-v4.1-flash-1017"}))'
    assert network in block
    model = FakeModel([tool_call_response(("final_result", {"number": "HD-0042", "currency": "VND", "total": 590000}))])
    space = {"FAKE": model}
    exec(block.replace(network, 'build_agent(config_from_dict({"model": "fake/x"}), providers=[FAKE])'), space)
    assert space["invoice"].number == "HD-0042" and space["invoice"].total == 590000 and space["result"].stop == "completed"


def test_the_readme_output_block_loads():
    block = next(b for b in re.findall(r"```toml\n(.*?)```", README.read_text(encoding="utf-8"), re.S) if "[output]" in b)
    config = config_from_dict({"model": "echo/demo", **tomllib.loads(block)})
    assert config.output.model == "shop.models:Invoice" and config.output.mode == "tool" and config.output.max_retries == 2


def test_the_adr_table_adds_up_to_the_total_it_states():
    rows = [line for line in TEXT.splitlines() if re.match(r"^\| (DeepSeek|Claude Haiku) \| (tool|native|prompted) \|", line)]
    assert len(rows) == 6 and all("| 4/4 | 4/4 | 0 |" in row for row in rows)
    costs = [float(re.search(r"\$(0,\d+)", row).group(1).replace(",", ".")) for row in rows]
    assert abs(sum(costs) - 0.004813) < 1e-9 and "$0,004813" in TEXT and "24/24" in TEXT


def test_the_adr_gives_the_hidden_rule_result_the_design_and_its_limits():
    for needle in ("REC-7781", "$0,00071", "$0,000397", "Value error", "`tool_choice`", "`response_format`", "invalid_output",
                   "thoát mã **5**", "`final_result`", "`OutputRejected`", "`OutputAccepted`", "Đánh đổi", "partial JSON",
                   "require_parameters"):
        assert needle in TEXT, needle


def test_the_adr_lists_exactly_the_keywords_the_checker_supports():
    listed = set(re.findall(r"`([$A-Za-z]+)`", TEXT.split("**Tập con JSON Schema được kiểm:**")[1].split("\n\n")[0]))
    assert CHECKED <= listed and "format" in listed and "format" in ANNOTATIONS


def test_the_readme_names_slice_10_problem_3_and_the_example():
    text = README.read_text(encoding="utf-8")
    for needle in ("Lát 1 đến 10", "Lát 10, đầu ra có cấu trúc", "Phủ các bài toán 1, 2, 3, 5", "examples/structured.py",
                   "0010-dau-ra-co-cau-truc.md", "--output-schema"):
        assert needle in text, needle


def test_nothing_in_the_new_docs_or_files_looks_like_a_key():
    pattern = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}")
    for path in (README, ADR, REPO / "examples" / "structured.py", REPO / "tests" / "live" / "test_structured_live.py"):
        assert not pattern.search(path.read_text(encoding="utf-8")), path
