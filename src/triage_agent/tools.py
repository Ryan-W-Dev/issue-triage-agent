"""The tools the model can call, and the guardrails around them.

The write tools take no issue number. The Toolbox is bound to one issue when it is
created, so nothing the model reads in an issue body can redirect a label or a
comment to a different issue.
"""

import json
from dataclasses import dataclass, field

from triage_agent.config import Settings
from triage_agent.github import GitHubError

CATEGORIES = ["bug", "feature", "question", "docs", "invalid"]
PRIORITIES = ["low", "medium", "high"]


def _tool(name: str, description: str, properties: dict) -> dict:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


TOOL_SCHEMAS = [
    _tool(
        "list_labels",
        "List the labels that exist in this repository. Call this before apply_labels: "
        "only labels from this list can be applied.",
        {},
    ),
    _tool(
        "search_issues",
        "Search the repository's issues by keyword to find possible duplicates. "
        "Returns up to five issues with number, title, state and a short excerpt. "
        "An issue is returned only if it contains every word in the query, and the "
        "search knows nothing about synonyms, so a long query usually returns nothing. "
        "Use one or two words per query and run several queries that name the same "
        "problem in different words (for example 'timeout', then 'hangs', then "
        "'stuck upload'). An empty result for one wording does not mean there is no "
        "duplicate.",
        {"query": {"type": "string", "description": "One or two keywords."}},
    ),
    _tool(
        "get_issue",
        "Fetch the full text of another issue, for example to confirm a duplicate.",
        {"number": {"type": "integer"}},
    ),
    _tool(
        "apply_labels",
        "Add labels to the issue being triaged. Every label must already exist in the repo.",
        {"labels": {"type": "array", "items": {"type": "string"}}},
    ),
    _tool(
        "post_comment",
        "Post one reply on the issue being triaged. Can only be called once per run.",
        {"body": {"type": "string", "description": "Markdown. Keep it short and polite."}},
    ),
    _tool(
        "record_decision",
        "Record the final triage decision. Call this exactly once, after any labels and comment.",
        {
            "category": {"type": "string", "enum": CATEGORIES},
            "priority": {"type": "string", "enum": PRIORITIES},
            "duplicate_of": {
                "type": ["integer", "null"],
                "description": "Number of the issue this duplicates, or null.",
            },
            "summary": {"type": "string", "description": "One sentence explaining the decision."},
        },
    ),
]


class ToolError(Exception):
    """Raised for a bad tool call. The message is sent back to the model as an error result."""


@dataclass
class Toolbox:
    github: object
    issue_number: int
    settings: Settings
    dry_run: bool = True
    decision: dict | None = None
    actions: list[dict] = field(default_factory=list)
    _repo_labels: list[str] | None = None
    _commented: bool = False

    def run(self, name: str, args: dict) -> str:
        handler = getattr(self, f"_{name}", None)
        if handler is None:
            raise ToolError(f"unknown tool: {name}")
        try:
            return handler(**args)
        except GitHubError as exc:
            raise ToolError(str(exc)) from exc
        except TypeError as exc:
            raise ToolError(f"bad arguments for {name}: {exc}") from exc

    def _labels(self) -> list[str]:
        if self._repo_labels is None:
            self._repo_labels = self.github.list_labels()
        return self._repo_labels

    def _list_labels(self) -> str:
        return json.dumps(self._labels())

    def _search_issues(self, query: str) -> str:
        if not query.strip():
            raise ToolError("query is empty")
        found = [
            {
                "number": issue.number,
                "title": issue.title,
                "state": issue.state,
                "excerpt": issue.body[:200],
            }
            for issue in self.github.search_issues(query)
            if issue.number != self.issue_number
        ]
        return json.dumps(found)

    def _get_issue(self, number: int) -> str:
        return json.dumps(self.github.get_issue(number).to_dict())

    def _apply_labels(self, labels: list[str]) -> str:
        if not labels:
            raise ToolError("no labels given")
        if len(labels) > self.settings.max_labels:
            raise ToolError(f"at most {self.settings.max_labels} labels per issue")
        unknown = [label for label in labels if label not in self._labels()]
        if unknown:
            raise ToolError(
                f"these labels do not exist in the repo: {unknown}. "
                f"Available labels: {self._labels()}"
            )
        # Write first, record second, so a failed write never shows up as done.
        if not self.dry_run:
            self.github.add_labels(self.issue_number, labels)
        self.actions.append({"type": "labels", "labels": labels})
        if self.dry_run:
            return "dry run: labels recorded, nothing was changed on GitHub"
        return "labels applied"

    def _post_comment(self, body: str) -> str:
        if self._commented:
            raise ToolError("a comment was already posted in this run")
        if not body.strip():
            raise ToolError("comment body is empty")
        if len(body) > self.settings.max_comment_chars:
            raise ToolError(
                f"comment is {len(body)} characters, the limit is "
                f"{self.settings.max_comment_chars}. Shorten it."
            )
        # The one-comment flag is only set once the post succeeds, so the model
        # can retry after a GitHub error.
        if not self.dry_run:
            self.github.add_comment(self.issue_number, body)
        self._commented = True
        self.actions.append({"type": "comment", "body": body})
        if self.dry_run:
            return "dry run: comment recorded, nothing was posted on GitHub"
        return "comment posted"

    def _record_decision(
        self, category: str, priority: str, duplicate_of: int | None, summary: str
    ) -> str:
        if category not in CATEGORIES:
            raise ToolError(f"category must be one of {CATEGORIES}")
        if priority not in PRIORITIES:
            raise ToolError(f"priority must be one of {PRIORITIES}")
        if duplicate_of == self.issue_number:
            raise ToolError("an issue cannot be a duplicate of itself")
        self.decision = {
            "category": category,
            "priority": priority,
            "duplicate_of": duplicate_of,
            "summary": summary,
        }
        return "decision recorded"
