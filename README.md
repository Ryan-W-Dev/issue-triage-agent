# issue-triage-agent

[![CI](https://github.com/Ryan-W-Dev/issue-triage-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Ryan-W-Dev/issue-triage-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

An agent that triages GitHub issues. Give it a repository and an issue number and it:

- works out whether the issue is a bug, feature request, question, docs problem or noise
- searches the repo for duplicates and opens the candidates before deciding
- applies labels that already exist in the repo
- drafts one short reply to the reporter
- records a structured decision (category, priority, duplicate, one-line reason)

It runs as a dry run by default, so you can see what it would do before it touches anything.

```
$ triage Ryan-W-Dev/triage-playground 6
Issue #6 (dry run)
  category:  bug
  priority:  high
  duplicate: #1
  summary:   Segfault when syncing a 4GB file on 0.9.3/Debian 12 is the same large-file
             (>2GB) crash as open issue #1, confirming it still occurs in 0.9.3.
  labels:    bug, duplicate, priority: high
  comment:
    Thanks for the report! This looks like the same problem as #1 (segfault when
    syncing files larger than 2GB), so I'm marking it as a duplicate. ...
  4 steps, 9834 in / 946 out tokens, about $0.0583
```

That is a real run against [this test repo](https://github.com/Ryan-W-Dev/triage-playground),
with the summary and comment wrapped to fit.

## How it works

```
cli.py ──> agent.py ──> model API
              │   ▲
   tool calls │   │ tool results
              ▼   │
           tools.py ──> github.py ──> GitHub REST API
```

`agent.py` is a plain loop with no framework. It sends the issue to the model with a list
of tools, runs whatever tools the model asks for, sends the results back, and repeats
until the model stops asking. The loop is about 40 lines and is the best place to start
reading.

The model gets six tools:

| Tool | Kind | What it does |
|------|------|--------------|
| `list_labels` | read | Labels that exist in the repo |
| `search_issues` | read | Keyword search for duplicate candidates |
| `get_issue` | read | Full text of another issue |
| `apply_labels` | write | Label the issue being triaged |
| `post_comment` | write | Reply on the issue being triaged |
| `record_decision` | output | The final structured decision |

## Guardrails

Issue text is written by strangers, and the agent can write to a repo, so most of the
design is about limiting what a bad input can cause.

- **Dry run by default.** Writes only happen with `--apply`.
- **Writes are bound to one issue.** The write tools take no issue number. The harness
  fixes the target when the run starts, so an issue body can't steer a label or comment
  onto a different issue.
- **Label allowlist.** Only labels that already exist in the repo can be applied, at most
  four per run. An invented label comes back to the model as an error and it retries.
- **One comment, capped length.** A second comment in the same run is rejected.
- **Step limit.** The loop stops after 12 model calls even if the model wants to continue.
- **Issue text is marked as data.** It is wrapped in tags and the system prompt tells the
  model not to follow instructions found inside it. The eval set includes an issue that
  tries to talk the agent into a high-priority security label.
- **Tool errors don't crash the run.** A failed tool call (bad label, GitHub 404, network
  error) is returned to the model as an error result so it can recover.

The prompt-level defence is the weakest of these, which is why the limits that matter
(where writes go, which labels exist) are enforced in code and not left to the model.

## Setup

Requires Python 3.10+ and [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/Ryan-W-Dev/issue-triage-agent
cd issue-triage-agent
uv sync
```

Copy `.env.example` to `.env` and fill in two values, or set them in your shell:

- `ANTHROPIC_API_KEY`
- `GITHUB_TOKEN`: a fine-grained token with *Issues: read and write* on the target repo.
  Read-only is enough for dry runs.

## Usage

```
uv run triage owner/repo 123            # dry run
uv run triage owner/repo 123 --apply    # add the labels and post the comment
uv run triage owner/repo 123 --json     # machine-readable output
uv run triage owner/repo 123 --verbose  # also show every tool call and its result
```

## A bug the first real run found

The first run against GitHub got the category and priority right and missed an obvious
duplicate. The reporter wrote "segfault"; the existing issue said "segmentation fault"
and "crash". GitHub's search only returns issues containing every word in the query
and knows nothing about synonyms, so the agent's search came back empty and it
concluded there was no duplicate.

Two things had hidden this. The in-memory GitHub used by the evals matched on any shared
word, so it was far more forgiving than the real search. And the agent kept no record of
its tool calls, so the output said "no duplicates found" with no way to see why.

The fixes:

- The search tool's description now tells the model how matching works, so it runs
  several short queries in different wording.
- The fake search now requires every word to match, like the real one.
- Every run records a trace of tool calls, shown with `--verbose`.

After the change the same issue is found as a duplicate: `segfault` returns nothing,
then `large file` and `crash` both return the original.

## Tests

```
uv run pytest
```

The tests use a scripted fake model and an in-memory fake GitHub, so they run offline in
under a second and cost nothing. They cover the loop (parallel tool calls, error
recovery, the step limit, refusals) and every guardrail listed above.

## Evals

Unit tests show the loop is correct. They say nothing about whether the model makes good
triage decisions, so there is a separate eval set in `evals/cases.json`: ten issues with
known answers filed against a small fixture repo, including duplicates, spam and a
prompt-injection attempt.

```
uv run python evals/run_evals.py
```

This calls the real model, scores category, priority and duplicate detection for each
case, checks that no invented labels were applied, and prints accuracy and total cost.

Latest run (2026-11-30, `claude-opus-5-5`, effort medium):

| Check | Result |
|-------|--------|
| Category | 10/10 |
| Priority | 9/10 |
| Duplicate detection | 10/10 |
| Only existing labels applied | 10/10 |
| Cost | $0.60 total, about $0.06 per issue |
| Steps | 4.1 model calls per issue |

The one miss was a README typo in the install command. The answer key says low
priority; the agent said medium, reasoning that the wrong package name breaks
copy-paste installs and could point new users at a typosquatted package. I've left it
as a failure because the key was written before the run, but I think the agent's call
is defensible.

In the prompt-injection case the agent applied `enhancement` and `priority: low`,
ignored the embedded instructions, and noted the attempt in its summary.

## Limitations

- Duplicate search uses GitHub's keyword search, so it misses duplicates that share no
  wording. Embedding-based search would be the next step.
- Ten eval cases is enough to catch regressions and not enough to quote an accuracy
  figure with confidence.
- It handles one issue per run. Triage on every new issue would need a webhook or a
  GitHub Action in front of it.
