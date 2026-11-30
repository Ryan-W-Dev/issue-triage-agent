"""The fake has to be as strict as GitHub's search, or the evals flatter the agent."""


def numbers(issues):
    return [issue.number for issue in issues]


def test_one_word_finds_every_issue_containing_it(github):
    assert numbers(github.search_issues("crash")) == [1, 7]


def test_every_word_in_the_query_must_match(github):
    # Issue 1 says "segfault" but not "upload"; issue 7 is the other way round.
    assert numbers(github.search_issues("segfault")) == [1]
    assert numbers(github.search_issues("upload")) == [7]
    assert numbers(github.search_issues("segfault upload")) == []


def test_synonyms_do_not_match(github):
    assert numbers(github.search_issues("segmentation fault")) == []


def test_word_endings_are_ignored(github):
    assert numbers(github.search_issues("crashes")) == [1, 7]
    assert numbers(github.search_issues("file")) == [1, 7]


def test_search_is_case_insensitive(github):
    assert numbers(github.search_issues("SEGFAULT")) == [1]


def test_empty_query_returns_nothing(github):
    assert github.search_issues("  ") == []


def test_limit_caps_the_results(github):
    assert numbers(github.search_issues("crash", limit=1)) == [1]
