import json

import pytest

from triage_agent.config import Settings
from triage_agent.github import GitHubError
from triage_agent.tools import TOOL_SCHEMAS, Toolbox, ToolError


def fail_once(real):
    """Wrap a GitHub method so its first call raises and later calls go through."""
    calls = []

    def wrapper(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise GitHubError("GitHub returned 502: bad gateway")
        return real(*args, **kwargs)

    return wrapper


@pytest.fixture
def toolbox(github):
    return Toolbox(github, 7, Settings(), dry_run=False)


def test_every_schema_is_strict_and_closed():
    for schema in TOOL_SCHEMAS:
        assert schema["strict"] is True
        assert schema["input_schema"]["additionalProperties"] is False
        assert set(schema["input_schema"]["required"]) == set(schema["input_schema"]["properties"])


def test_every_schema_has_a_handler(toolbox):
    for schema in TOOL_SCHEMAS:
        assert hasattr(toolbox, f"_{schema['name']}")


def test_unknown_tool_is_rejected(toolbox):
    with pytest.raises(ToolError, match="unknown tool"):
        toolbox.run("delete_repo", {})


def test_search_leaves_out_the_issue_being_triaged(toolbox):
    found = json.loads(toolbox.run("search_issues", {"query": "crash large file"}))
    assert [issue["number"] for issue in found] == [1]


def test_get_issue_error_becomes_a_tool_error(toolbox):
    with pytest.raises(ToolError, match="404"):
        toolbox.run("get_issue", {"number": 999})


def test_too_many_labels_are_rejected(toolbox, github):
    with pytest.raises(ToolError, match="at most"):
        toolbox.run("apply_labels", {"labels": github.labels[:5]})
    assert github.issues[7].labels == []


def test_second_comment_is_rejected(toolbox, github):
    toolbox.run("post_comment", {"body": "first"})
    with pytest.raises(ToolError, match="already posted"):
        toolbox.run("post_comment", {"body": "second"})
    assert github.comments[7] == ["first"]


def test_long_comment_is_rejected(toolbox, github):
    with pytest.raises(ToolError, match="limit"):
        toolbox.run("post_comment", {"body": "x" * 2000})
    assert github.comments == {}


def test_failed_comment_is_not_recorded_and_can_be_retried(toolbox, github):
    github.add_comment = fail_once(github.add_comment)

    with pytest.raises(ToolError, match="502"):
        toolbox.run("post_comment", {"body": "hello"})
    assert toolbox.actions == []
    assert github.comments == {}

    assert toolbox.run("post_comment", {"body": "hello"}) == "comment posted"
    assert github.comments[7] == ["hello"]
    assert toolbox.actions == [{"type": "comment", "body": "hello"}]


def test_failed_labels_are_not_recorded_and_can_be_retried(toolbox, github):
    github.add_labels = fail_once(github.add_labels)

    with pytest.raises(ToolError, match="502"):
        toolbox.run("apply_labels", {"labels": ["bug"]})
    assert toolbox.actions == []
    assert github.issues[7].labels == []

    assert toolbox.run("apply_labels", {"labels": ["bug"]}) == "labels applied"
    assert github.issues[7].labels == ["bug"]
    assert toolbox.actions == [{"type": "labels", "labels": ["bug"]}]


def test_dry_run_still_allows_only_one_comment(github):
    toolbox = Toolbox(github, 7, Settings(), dry_run=True)
    toolbox.run("post_comment", {"body": "first"})
    with pytest.raises(ToolError, match="already posted"):
        toolbox.run("post_comment", {"body": "second"})
    assert github.comments == {}


def test_issue_cannot_duplicate_itself(toolbox):
    with pytest.raises(ToolError, match="itself"):
        toolbox.run(
            "record_decision",
            {"category": "bug", "priority": "low", "duplicate_of": 7, "summary": "x"},
        )
    assert toolbox.decision is None


def test_wrong_arguments_become_a_tool_error(toolbox):
    with pytest.raises(ToolError, match="bad arguments"):
        toolbox.run("search_issues", {"q": "crash"})
