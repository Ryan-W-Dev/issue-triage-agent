from types import SimpleNamespace

import pytest

from triage_agent.github import FakeGitHub, Issue

LABELS = ["bug", "enhancement", "question", "duplicate", "needs-info", "priority: high"]


def tool_use(call_id, name, **args):
    return SimpleNamespace(type="tool_use", id=call_id, name=name, input=args)


def text(value):
    return SimpleNamespace(type="text", text=value)


def reply(*blocks, stop="tool_use"):
    return SimpleNamespace(
        content=list(blocks),
        stop_reason=stop,
        usage=SimpleNamespace(input_tokens=100, output_tokens=20),
    )


class FakeModel:
    """Returns scripted replies and remembers what it was sent."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.replies.pop(0)


@pytest.fixture
def github():
    return FakeGitHub(
        issues=[
            Issue(1, "Crash when syncing large files", "Segfault on files over 2GB."),
            Issue(7, "App crashes on large file upload", "Crash syncing a 4GB video file."),
        ],
        labels=LABELS,
    )
