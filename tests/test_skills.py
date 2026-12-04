"""Rules files and skills: rules go into the system text, skills are listed by name and read on demand, paths cannot escape."""
import asyncio
import os

import pytest

from aisdk.contract.errors import ConfigError, ToolError
from aisdk.adapters.skills import (MAX_RULES_BYTES, MAX_SKILL_BYTES, discover_skills, load_rules, parse_skill, skill_tools,
                               skills_system)


def run(coro):
    return asyncio.run(coro)


def make_skill(root, folder, name, description, body="Do the thing.", extra=None):
    path = root / folder
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n{body}\n", encoding="utf-8")
    for rel, text in (extra or {}).items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text, encoding="utf-8")
    return path


# --- rules ------------------------------------------------------------------------------------------------------------
def test_rules_files_become_system_blocks_in_the_order_given(tmp_path):
    (tmp_path / "a.md").write_text("Always answer in French.\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("  \n", encoding="utf-8")
    (tmp_path / "c.md").write_text("Never guess.", encoding="utf-8")
    blocks = load_rules(["a.md", "b.md", "c.md"], base=tmp_path)
    assert [b.text for b in blocks] == ["Rules from a.md:\nAlways answer in French.", "Rules from c.md:\nNever guess."]
    assert load_rules([]) == ()


def test_a_missing_or_huge_rules_file_is_a_clear_error(tmp_path):
    with pytest.raises(ConfigError, match=r"cannot read the rules file .*nope\.md"):
        load_rules(["nope.md"], base=tmp_path)
    (tmp_path / "big.md").write_text("x" * (MAX_RULES_BYTES + 1), encoding="utf-8")
    with pytest.raises(ConfigError, match="limit"):
        load_rules(["big.md"], base=tmp_path)


# --- parsing ----------------------------------------------------------------------------------------------------------
def test_a_skill_file_gives_name_description_and_instructions(tmp_path):
    folder = make_skill(tmp_path, "x", "pdf-tools", '"Fill and merge PDF files"', body="Step 1.\n\nStep 2.")
    assert parse_skill(folder / "SKILL.md") == ("pdf-tools", "Fill and merge PDF files", "Step 1.\n\nStep 2.")


@pytest.mark.parametrize("text, message", [
    ("no front matter", "must start with"),
    ("---\nname: a\ndescription: b\n", "no closing"),
    ("---\ndescription: b\n---\nx", "name ''"),
    ("---\nname: Bad Name\ndescription: b\n---\nx", "name 'Bad Name'"),
    ("---\nname: ok\n---\nx", "no description"),
    ("", "must start with"),
])
def test_a_badly_formed_skill_file_is_an_error_naming_the_file(tmp_path, text, message):
    (tmp_path / "SKILL.md").write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        parse_skill(tmp_path / "SKILL.md")


# --- discovery and the system text ------------------------------------------------------------------------------------
def test_discovery_finds_each_subfolder_with_a_skill_file_sorted_by_name(tmp_path):
    make_skill(tmp_path, "z-folder", "alpha", "first skill")
    make_skill(tmp_path, "a-folder", "zulu", "last skill")
    (tmp_path / "not-a-skill").mkdir()
    skills = discover_skills([tmp_path])
    assert [s.name for s in skills] == ["alpha", "zulu"]


def test_a_folder_that_is_itself_a_skill_works_and_a_relative_folder_uses_the_base(tmp_path):
    make_skill(tmp_path, "mine", "solo", "a single skill")
    assert [s.name for s in discover_skills(["mine"], base=tmp_path)] == ["solo"]


def test_a_missing_folder_and_two_skills_with_one_name_are_errors(tmp_path):
    with pytest.raises(ConfigError, match="does not exist"):
        discover_skills([tmp_path / "nope"])
    make_skill(tmp_path / "one", "a", "same", "x")
    make_skill(tmp_path / "two", "b", "same", "y")
    with pytest.raises(ConfigError, match="two skills are named 'same'"):
        discover_skills([tmp_path / "one", tmp_path / "two"])


def test_the_system_text_lists_name_and_description_only_never_the_instructions(tmp_path):
    make_skill(tmp_path, "a", "alpha", "does alpha things", body="SECRET-BODY-MARKER")
    block = skills_system(discover_skills([tmp_path]))
    assert "- alpha: does alpha things" in block.text and "load_skill" in block.text and "SECRET-BODY-MARKER" not in block.text
    assert skills_system(()) is None


# --- the tools --------------------------------------------------------------------------------------------------------
def tools(tmp_path, **kw):
    make_skill(tmp_path, "alpha", "alpha", "alpha skill", body="Use the template.", extra={"ref/guide.md": "the guide",
                                                                                          "data.bin": "a\x00b"})
    return {t.spec.name: t for t in skill_tools(discover_skills([tmp_path]))}


def test_no_skills_means_no_tools():
    assert skill_tools([]) == []


def test_load_skill_returns_the_instructions_and_lists_other_files(tmp_path):
    out = run(tools(tmp_path)["load_skill"].call({"name": "alpha"}))
    assert out.startswith("Skill alpha:\nUse the template.") and "ref/guide.md" in out and "SKILL.md" not in out.split("files")[-1]


def test_an_unknown_skill_is_an_error_that_lists_the_real_names(tmp_path):
    with pytest.raises(ToolError, match=r"no skill named 'beta'.*alpha"):
        run(tools(tmp_path)["load_skill"].call({"name": "beta"}))


def test_read_skill_file_reads_files_inside_the_folder(tmp_path):
    assert run(tools(tmp_path)["read_skill_file"].call({"name": "alpha", "path": "ref/guide.md"})) == "the guide"


@pytest.mark.parametrize("path", ["../outside.txt", "ref/../../outside.txt", "/etc/passwd", "", "..", "a\x00b"])
def test_a_path_that_could_leave_the_skill_folder_is_refused(tmp_path, path):
    (tmp_path / "outside.txt").write_text("private", encoding="utf-8")
    with pytest.raises(ToolError, match="not allowed"):
        run(tools(tmp_path)["read_skill_file"].call({"name": "alpha", "path": path}))


def test_a_symlink_inside_the_skill_that_points_outside_is_refused(tmp_path):
    t = tools(tmp_path)
    (tmp_path / "outside.txt").write_text("private", encoding="utf-8")
    os.symlink(tmp_path / "outside.txt", tmp_path / "alpha" / "link.txt")
    os.symlink(tmp_path, tmp_path / "alpha" / "linkdir")
    for path in ("link.txt", "linkdir/outside.txt"):
        with pytest.raises(ToolError, match="not allowed"):
            run(t["read_skill_file"].call({"name": "alpha", "path": path}))


def test_missing_binary_and_huge_files_are_clear_tool_errors(tmp_path):
    t = tools(tmp_path)
    with pytest.raises(ToolError, match="no file"):
        run(t["read_skill_file"].call({"name": "alpha", "path": "nothing.md"}))
    with pytest.raises(ToolError, match="not a text file"):
        run(t["read_skill_file"].call({"name": "alpha", "path": "data.bin"}))
    (tmp_path / "alpha" / "big.txt").write_text("x" * (MAX_SKILL_BYTES + 1), encoding="utf-8")
    with pytest.raises(ToolError, match="limit"):
        run(t["read_skill_file"].call({"name": "alpha", "path": "big.txt"}))
