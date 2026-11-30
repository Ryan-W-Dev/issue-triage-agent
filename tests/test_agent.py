from conftest import FakeModel, reply, text, tool_use
from triage_agent.agent import triage_issue
from triage_agent.config import Settings

DECISION = {
    "category": "bug",
    "priority": "high",
    "duplicate_of": 1,
    "summary": "Same crash as #1.",
}


def full_run():
    return [
        reply(tool_use("a", "search_issues", query="crash large files")),
        reply(tool_use("b", "list_labels")),
        reply(tool_use("c", "apply_labels", labels=["bug", "duplicate"])),
        reply(tool_use("d", "post_comment", body="Thanks, this looks like #1.")),
        reply(tool_use("e", "record_decision", **DECISION)),
        reply(text("Done."), stop="end_turn"),
    ]


def test_dry_run_records_actions_without_touching_github(github):
    result = triage_issue(FakeModel(full_run()), github, 7)

    assert result.ok
    assert result.decision == DECISION
    assert result.stopped == "end_turn"
    assert result.steps == 6
    assert [action["type"] for action in result.actions] == ["labels", "comment"]
    assert github.issues[7].labels == []
    assert github.comments == {}


def test_apply_writes_to_the_triaged_issue_only(github):
    triage_issue(FakeModel(full_run()), github, 7, dry_run=False)

    assert github.issues[7].labels == ["bug", "duplicate"]
    assert github.comments == {7: ["Thanks, this looks like #1."]}
    assert github.issues[1].labels == []


def test_issue_text_is_sent_inside_issue_tags(github):
    model = FakeModel([reply(text("ok"), stop="end_turn")])
    triage_issue(model, github, 7)

    first = model.requests[0]["messages"][0]["content"]
    assert '<issue number="7"' in first
    assert "Crash syncing a 4GB video file." in first


def test_unknown_label_is_returned_to_the_model_as_an_error(github):
    model = FakeModel(
        [
            reply(tool_use("a", "apply_labels", labels=["security"])),
            reply(tool_use("b", "apply_labels", labels=["bug"])),
            reply(tool_use("c", "record_decision", **DECISION)),
            reply(text("Done."), stop="end_turn"),
        ]
    )
    result = triage_issue(model, github, 7, dry_run=False)

    error = model.requests[1]["messages"][-1]["content"][0]
    assert error["is_error"] is True
    assert "security" in error["content"]
    assert github.issues[7].labels == ["bug"]
    assert len(result.tool_errors) == 1
    assert result.ok


def test_parallel_tool_calls_come_back_in_one_message(github):
    model = FakeModel(
        [
            reply(
                tool_use("a", "list_labels"),
                tool_use("b", "search_issues", query="crash"),
            ),
            reply(text("Done."), stop="end_turn"),
        ]
    )
    triage_issue(model, github, 7)

    messages = model.requests[1]["messages"]
    assert len(messages) == 3
    assert [r["tool_use_id"] for r in messages[-1]["content"]] == ["a", "b"]


def test_step_limit_stops_a_model_that_never_finishes(github):
    model = FakeModel([reply(tool_use(str(i), "list_labels")) for i in range(20)])
    result = triage_issue(model, github, 7, Settings(max_steps=3))

    assert result.steps == 3
    assert result.stopped == "max_steps"
    assert not result.ok


def test_refusal_ends_the_run_without_a_decision(github):
    result = triage_issue(FakeModel([reply(stop="refusal")]), github, 7)

    assert result.stopped == "refusal"
    assert not result.ok


def test_token_usage_and_cost_are_summed(github):
    result = triage_issue(FakeModel(full_run()), github, 7)

    assert result.input_tokens == 600
    assert result.output_tokens == 120
    assert result.cost_usd == (600 * 4.0 + 120 * 20.0) / 1_000_000


def test_trace_lists_every_tool_call_in_order(github):
    result = triage_issue(FakeModel(full_run()), github, 7)

    assert [entry["tool"] for entry in result.trace] == [
        "search_issues",
        "list_labels",
        "apply_labels",
        "post_comment",
        "record_decision",
    ]
    first = result.trace[0]
    assert first["step"] == 1
    assert first["input"] == {"query": "crash large files"}
    assert '"number": 1' in first["output"]
    assert result.to_dict()["trace"] == result.trace


def test_trace_records_a_failed_call_as_an_error(github):
    model = FakeModel(
        [
            reply(tool_use("a", "apply_labels", labels=["security"])),
            reply(text("Done."), stop="end_turn"),
        ]
    )
    result = triage_issue(model, github, 7)

    assert "do not exist" in result.trace[0]["error"]
    assert "output" not in result.trace[0]
