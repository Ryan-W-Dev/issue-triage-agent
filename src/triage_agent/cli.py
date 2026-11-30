import argparse
import json
import os
import sys

import anthropic
from dotenv import find_dotenv, load_dotenv

from triage_agent.agent import TriageResult, triage_issue
from triage_agent.config import Settings
from triage_agent.github import GitHubClient, GitHubError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="triage",
        description="Triage a GitHub issue: label it, check for duplicates, draft a reply.",
    )
    parser.add_argument("repo", help="repository as owner/name")
    parser.add_argument("issue", type=int, help="issue number")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="actually add the labels and post the comment (default is a dry run)",
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument(
        "--verbose", action="store_true", help="also print every tool call the agent made"
    )
    return parser


def print_trace(result: TriageResult) -> None:
    print("  trace:")
    for number, entry in enumerate(result.trace, start=1):
        args = json.dumps(entry["input"])
        if "error" in entry:
            outcome = f"ERROR {entry['error']}"
        else:
            outcome = entry["output"].replace("\n", " ")
        print(f"    {number}. {entry['tool']} {args}")
        print(f"       -> {outcome[:160]}")


def print_result(result: TriageResult, dry_run: bool, verbose: bool = False) -> None:
    print(f"Issue #{result.issue_number}" + (" (dry run)" if dry_run else ""))
    if result.decision:
        decision = result.decision
        print(f"  category:  {decision['category']}")
        print(f"  priority:  {decision['priority']}")
        if decision["duplicate_of"]:
            print(f"  duplicate: #{decision['duplicate_of']}")
        print(f"  summary:   {decision['summary']}")
    else:
        print(f"  no decision recorded (stopped: {result.stopped})")
    for action in result.actions:
        if action["type"] == "labels":
            print(f"  labels:    {', '.join(action['labels'])}")
        else:
            print("  comment:")
            for line in action["body"].splitlines():
                print(f"    {line}")
    if verbose:
        print_trace(result)
    cost = f"${result.cost_usd:.4f}" if result.cost_usd is not None else "unknown"
    print(
        f"  {result.steps} steps, {result.input_tokens} in / "
        f"{result.output_tokens} out tokens, about {cost}"
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    # Pick up keys from a .env file in the current directory, if there is one.
    # Variables already set in the shell win over the file.
    load_dotenv(find_dotenv(usecwd=True))

    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("GITHUB_TOKEN is not set", file=sys.stderr)
        return 2

    try:
        github = GitHubClient(args.repo, token)
        result = triage_issue(
            anthropic.Anthropic(),
            github,
            args.issue,
            Settings.from_env(),
            dry_run=not args.apply,
        )
    except (GitHubError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except TypeError as exc:
        # The SDK raises a plain TypeError when it finds no credentials at all.
        if "authentication" not in str(exc):
            raise
        print(
            "error: no Anthropic credentials found. Set ANTHROPIC_API_KEY in your "
            "shell or in a .env file",
            file=sys.stderr,
        )
        return 1
    except anthropic.AuthenticationError:
        print("error: the Anthropic API key was rejected", file=sys.stderr)
        return 1
    except anthropic.RateLimitError:
        print("error: rate limited by the model API, try again shortly", file=sys.stderr)
        return 1
    except anthropic.APIStatusError as exc:
        print(f"error: model API returned {exc.status_code}: {exc.message}", file=sys.stderr)
        return 1
    except anthropic.APIConnectionError:
        print("error: could not reach the model API", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print_result(result, dry_run=not args.apply, verbose=args.verbose)
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
