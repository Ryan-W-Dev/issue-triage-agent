import json

import pytest

from triage_agent import cli
from triage_agent.agent import TriageResult
from triage_agent.github import GitHubError

DECISION = {
    "category": "bug",
    "priority": "high",
    "duplicate_of": 1,
    "summary": "Same crash as #1.",
}


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    """Keep a real .env file or real keys on this machine out of the tests."""
    monkeypatch.setattr(cli, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")


@pytest.fixture
def fake_triage(monkeypatch):
    """Replace the agent with a stub and capture how the CLI called it."""
    calls = []

    def stub(client, github, issue_number, settings, dry_run):
        calls.append({"repo": github.repo, "issue": issue_number, "dry_run": dry_run})
        actions = [{"type": "labels", "labels": ["bug", "duplicate"]}]
        return TriageResult(issue_number, DECISION, actions, steps=4, stopped="end_turn")

    monkeypatch.setattr(cli, "triage_issue", stub)
    return calls


def test_dry_run_is_the_default(fake_triage, capsys):
    assert cli.main(["octo/repo", "7"]) == 0

    assert fake_triage == [{"repo": "octo/repo", "issue": 7, "dry_run": True}]
    out = capsys.readouterr().out
    assert "Issue #7 (dry run)" in out
    assert "duplicate: #1" in out
    assert "labels:    bug, duplicate" in out


def test_apply_flag_turns_off_dry_run(fake_triage, capsys):
    assert cli.main(["octo/repo", "7", "--apply"]) == 0

    assert fake_triage[0]["dry_run"] is False
    assert "(dry run)" not in capsys.readouterr().out


def test_json_output_is_valid_json(fake_triage, capsys):
    assert cli.main(["octo/repo", "7", "--json"]) == 0

    data = json.loads(capsys.readouterr().out)
    assert data["decision"] == DECISION
    assert data["issue_number"] == 7


def test_missing_github_token_exits_2(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_TOKEN")

    assert cli.main(["octo/repo", "7"]) == 2
    assert "GITHUB_TOKEN" in capsys.readouterr().err


def test_bad_repo_name_exits_1(capsys):
    assert cli.main(["not-a-repo", "7"]) == 1
    assert "owner/name" in capsys.readouterr().err


def test_missing_anthropic_credentials_give_a_clear_message(monkeypatch, capsys):
    def no_credentials(*args, **kwargs):
        raise TypeError("Could not resolve authentication method.")

    monkeypatch.setattr(cli, "triage_issue", no_credentials)

    assert cli.main(["octo/repo", "7"]) == 1
    assert "no Anthropic credentials" in capsys.readouterr().err


def test_unrelated_type_error_is_not_swallowed(monkeypatch):
    def broken(*args, **kwargs):
        raise TypeError("unsupported operand")

    monkeypatch.setattr(cli, "triage_issue", broken)

    with pytest.raises(TypeError, match="unsupported operand"):
        cli.main(["octo/repo", "7"])


def test_github_error_exits_1(monkeypatch, capsys):
    def not_found(*args, **kwargs):
        raise GitHubError("GitHub returned 404: Not Found")

    monkeypatch.setattr(cli, "triage_issue", not_found)

    assert cli.main(["octo/repo", "999"]) == 1
    assert "404" in capsys.readouterr().err


def test_run_without_a_decision_exits_1(monkeypatch, capsys):
    def undecided(client, github, issue_number, settings, dry_run):
        return TriageResult(issue_number, None, [], steps=12, stopped="max_steps")

    monkeypatch.setattr(cli, "triage_issue", undecided)

    assert cli.main(["octo/repo", "7"]) == 1
    assert "no decision recorded (stopped: max_steps)" in capsys.readouterr().out


def test_verbose_prints_the_tool_calls(monkeypatch, capsys):
    trace = [
        {"step": 1, "tool": "search_issues", "input": {"query": "crash"}, "output": "[]"},
        {"step": 2, "tool": "apply_labels", "input": {"labels": ["x"]}, "error": "no such label"},
    ]

    def traced(client, github, issue_number, settings, dry_run):
        return TriageResult(issue_number, DECISION, [], steps=2, stopped="end_turn", trace=trace)

    monkeypatch.setattr(cli, "triage_issue", traced)

    assert cli.main(["octo/repo", "7", "--verbose"]) == 0
    out = capsys.readouterr().out
    assert '1. search_issues {"query": "crash"}' in out
    assert "-> ERROR no such label" in out


def test_trace_is_hidden_without_verbose(fake_triage, capsys):
    cli.main(["octo/repo", "7"])
    assert "trace:" not in capsys.readouterr().out
