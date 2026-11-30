import json

import httpx
import pytest

from triage_agent.github import GitHubClient, GitHubError

ISSUE_JSON = {
    "number": 12,
    "title": "Crash on start",
    "body": "It crashes.",
    "state": "open",
    "user": {"login": "alice"},
    "labels": [{"name": "bug"}, {"name": "needs-info"}],
}


def make_client(handler):
    """A real GitHubClient whose requests are answered by handler instead of GitHub."""
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)

    client = GitHubClient("octo/repo", "test-token", transport=httpx.MockTransport(record))
    return client, seen


def test_rejects_a_repo_that_is_not_owner_slash_name():
    with pytest.raises(ValueError, match="owner/name"):
        GitHubClient("not a repo", "test-token")


def test_get_issue_parses_the_response_and_sends_auth():
    client, seen = make_client(lambda request: httpx.Response(200, json=ISSUE_JSON))

    issue = client.get_issue(12)

    assert issue.number == 12
    assert issue.title == "Crash on start"
    assert issue.author == "alice"
    assert issue.labels == ["bug", "needs-info"]
    assert seen[0].url.path == "/repos/octo/repo/issues/12"
    assert seen[0].headers["Authorization"] == "Bearer test-token"


def test_get_issue_copes_with_null_body_and_deleted_author():
    data = {**ISSUE_JSON, "body": None, "user": None}
    client, _ = make_client(lambda request: httpx.Response(200, json=data))

    issue = client.get_issue(12)

    assert issue.body == ""
    assert issue.author == "unknown"


def test_list_labels_reads_every_page():
    names = [f"label-{i}" for i in range(150)]

    def handler(request):
        page = int(request.url.params["page"])
        batch = names[(page - 1) * 100 : page * 100]
        return httpx.Response(200, json=[{"name": name} for name in batch])

    client, seen = make_client(handler)

    assert client.list_labels() == names
    assert len(seen) == 2


def test_list_labels_stops_after_one_short_page():
    client, seen = make_client(lambda request: httpx.Response(200, json=[{"name": "bug"}]))

    assert client.list_labels() == ["bug"]
    assert len(seen) == 1


def test_search_is_limited_to_this_repo_and_to_issues():
    client, seen = make_client(lambda request: httpx.Response(200, json={"items": [ISSUE_JSON]}))

    found = client.search_issues("crash start")

    assert [issue.number for issue in found] == [12]
    assert seen[0].url.path == "/search/issues"
    assert seen[0].url.params["q"] == "crash start repo:octo/repo is:issue"
    assert seen[0].url.params["per_page"] == "5"


def test_add_labels_posts_to_the_issue():
    client, seen = make_client(lambda request: httpx.Response(200, json=[]))

    client.add_labels(12, ["bug", "duplicate"])

    assert seen[0].method == "POST"
    assert seen[0].url.path == "/repos/octo/repo/issues/12/labels"
    assert json.loads(seen[0].content) == {"labels": ["bug", "duplicate"]}


def test_add_comment_posts_to_the_issue():
    client, seen = make_client(lambda request: httpx.Response(201, json={"id": 1}))

    client.add_comment(12, "Thanks for the report.")

    assert seen[0].method == "POST"
    assert seen[0].url.path == "/repos/octo/repo/issues/12/comments"
    assert json.loads(seen[0].content) == {"body": "Thanks for the report."}


def test_http_error_carries_githubs_message():
    client, _ = make_client(lambda request: httpx.Response(404, json={"message": "Not Found"}))

    with pytest.raises(GitHubError, match="404: Not Found"):
        client.get_issue(999)


def test_http_error_with_a_non_json_body():
    client, _ = make_client(lambda request: httpx.Response(502, text="Bad Gateway"))

    with pytest.raises(GitHubError, match="502: Bad Gateway"):
        client.list_labels()


def test_network_failure_becomes_a_github_error():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    client, _ = make_client(handler)

    with pytest.raises(GitHubError, match="network error"):
        client.get_issue(12)
