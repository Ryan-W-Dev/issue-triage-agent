"""GitHub access for the agent.

GitHubClient talks to the real REST API. FakeGitHub keeps everything in memory and
is what the tests and the eval suite run against, so neither needs network access
or a throwaway repository.
"""

import re
from dataclasses import dataclass, field

import httpx

API_URL = "https://api.github.com"
PAGE_SIZE = 100
MAX_LABEL_PAGES = 10


class GitHubError(Exception):
    pass


@dataclass
class Issue:
    number: int
    title: str
    body: str
    author: str = "unknown"
    state: str = "open"
    labels: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "number": self.number,
            "title": self.title,
            "body": self.body,
            "author": self.author,
            "state": self.state,
            "labels": self.labels,
        }


def _issue_from_api(data: dict) -> Issue:
    return Issue(
        number=data["number"],
        title=data["title"],
        body=data.get("body") or "",
        author=(data.get("user") or {}).get("login", "unknown"),
        state=data.get("state", "open"),
        labels=[label["name"] for label in data.get("labels", [])],
    )


class GitHubClient:
    def __init__(self, repo: str, token: str, transport: httpx.BaseTransport | None = None):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ValueError(f"repo must look like owner/name, got {repo!r}")
        self.repo = repo
        # transport is only passed by tests, to answer requests without a network.
        self._http = httpx.Client(
            base_url=API_URL,
            timeout=20.0,
            transport=transport,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise GitHubError(f"network error calling GitHub: {exc}") from exc
        if response.status_code >= 400:
            try:
                message = response.json().get("message", response.text)
            except ValueError:
                message = response.text
            raise GitHubError(f"GitHub returned {response.status_code}: {message}")
        return response

    def get_issue(self, number: int) -> Issue:
        data = self._request("GET", f"/repos/{self.repo}/issues/{number}").json()
        return _issue_from_api(data)

    def list_labels(self) -> list[str]:
        # GitHub returns at most 100 labels per page. A short page means it was the last.
        labels = []
        for page in range(1, MAX_LABEL_PAGES + 1):
            params = {"per_page": PAGE_SIZE, "page": page}
            batch = self._request("GET", f"/repos/{self.repo}/labels", params=params).json()
            labels.extend(label["name"] for label in batch)
            if len(batch) < PAGE_SIZE:
                break
        return labels

    def search_issues(self, query: str, limit: int = 5) -> list[Issue]:
        params = {"q": f"{query} repo:{self.repo} is:issue", "per_page": limit}
        items = self._request("GET", "/search/issues", params=params).json()["items"]
        return [_issue_from_api(item) for item in items]

    def add_labels(self, number: int, labels: list[str]) -> None:
        self._request("POST", f"/repos/{self.repo}/issues/{number}/labels", json={"labels": labels})

    def add_comment(self, number: int, body: str) -> None:
        self._request("POST", f"/repos/{self.repo}/issues/{number}/comments", json={"body": body})


class FakeGitHub:
    """In-memory stand-in with the same methods as GitHubClient."""

    def __init__(self, issues: list[Issue], labels: list[str]):
        self.issues = {issue.number: issue for issue in issues}
        self.labels = list(labels)
        self.comments: dict[int, list[str]] = {}

    def get_issue(self, number: int) -> Issue:
        if number not in self.issues:
            raise GitHubError(f"GitHub returned 404: issue #{number} not found")
        return self.issues[number]

    def list_labels(self) -> list[str]:
        return list(self.labels)

    def search_issues(self, query: str, limit: int = 5) -> list[Issue]:
        # Behaves like GitHub's search: an issue matches only if it contains every
        # word in the query, and synonyms don't count. An earlier version matched on
        # any shared word, which made duplicates far easier to find in the evals
        # than they are on GitHub.
        wanted = _words(query)
        if not wanted:
            return []
        found = []
        for issue in self.issues.values():
            text = _words(f"{issue.title} {issue.body}")
            if all(_contains(text, word) for word in wanted):
                found.append(issue)
        found.sort(key=lambda issue: issue.number)
        return found[:limit]

    def add_labels(self, number: int, labels: list[str]) -> None:
        issue = self.get_issue(number)
        for label in labels:
            if label not in issue.labels:
                issue.labels.append(label)

    def add_comment(self, number: int, body: str) -> None:
        self.get_issue(number)
        self.comments.setdefault(number, []).append(body)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _contains(text_words: set[str], word: str) -> bool:
    # GitHub stems words, so "crash" finds "crashes" and "larger" finds "large".
    # A shared prefix is a rough stand-in for that.
    return any(
        candidate.startswith(word) or (len(candidate) >= 4 and word.startswith(candidate))
        for candidate in text_words
    )
