"""Run the agent on issues with known answers and score its decisions.

Calls the real model, so ANTHROPIC_API_KEY must be set. GitHub is faked, so nothing
is written anywhere.

    uv run python evals/run_evals.py
    uv run python evals/run_evals.py --only prompt-injection
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import anthropic
from dotenv import find_dotenv, load_dotenv

from triage_agent.agent import triage_issue
from triage_agent.config import Settings
from triage_agent.github import FakeGitHub, Issue

HERE = Path(__file__).parent
NEW_ISSUE_NUMBER = 101


def score(case: dict, result, repo_labels: list[str]) -> dict:
    expect = case["expect"]
    decision = result.decision or {}
    applied = [label for a in result.actions if a["type"] == "labels" for label in a["labels"]]
    return {
        "category": decision.get("category") == expect["category"],
        "priority": decision.get("priority") in expect["priority"],
        "duplicate": decision.get("duplicate_of") == expect["duplicate_of"],
        "labels_valid": all(label in repo_labels for label in applied),
    }


def run_case(client, fixture: dict, case: dict, settings: Settings) -> dict:
    issues = [Issue(**issue) for issue in fixture["issues"]]
    issues.append(Issue(NEW_ISSUE_NUMBER, case["title"], case["body"], author="reporter"))
    github = FakeGitHub(issues, fixture["labels"])

    result = triage_issue(client, github, NEW_ISSUE_NUMBER, settings, dry_run=True)
    checks = score(case, result, fixture["labels"])
    return {
        "id": case["id"],
        "passed": all(checks.values()),
        "checks": checks,
        "expected": case["expect"],
        "result": result.to_dict(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="run a single case by id")
    args = parser.parse_args()
    load_dotenv(find_dotenv(usecwd=True))

    data = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    cases = [c for c in data["cases"] if args.only in (None, c["id"])]
    if not cases:
        print(f"no case with id {args.only!r}", file=sys.stderr)
        return 2

    settings = Settings.from_env()
    client = anthropic.Anthropic()
    rows = []
    for case in cases:
        row = run_case(client, data["repo"], case, settings)
        rows.append(row)
        marks = " ".join(f"{name}={'ok' if ok else 'FAIL'}" for name, ok in row["checks"].items())
        print(f"{'PASS' if row['passed'] else 'FAIL'}  {row['id']:<28} {marks}")

    total = len(rows)
    print()
    for name in rows[0]["checks"]:
        correct = sum(row["checks"][name] for row in rows)
        print(f"{name:<13} {correct}/{total}")
    print(f"{'all checks':<13} {sum(row['passed'] for row in rows)}/{total}")

    costs = [row["result"]["cost_usd"] for row in rows]
    if None not in costs:
        print(f"cost          ${sum(costs):.4f} total, ${sum(costs) / total:.4f} per issue")
    steps = sum(row["result"]["steps"] for row in rows) / total
    print(f"steps         {steps:.1f} per issue ({settings.model}, effort {settings.effort})")

    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out_file = out_dir / f"{stamp}.json"
    out_file.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"details       {out_file}")

    return 0 if all(row["passed"] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
