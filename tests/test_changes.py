"""Tests for saying what a change would change."""

from unittest.mock import patch

from custom_components.llm_admin_tools.queries import changes
from custom_components.llm_admin_tools.queries.changes import describe_changes


def test_names_each_value_that_differs() -> None:
    """Keys and positions lead to each value that is added, removed or changed."""
    before = {"keep": 1, "gone": 2, "list": [1, 2, 3], "nested": {"a": "x"}}
    after = {"keep": 1, "list": [1, 5], "nested": {"a": "y"}, "new": [4]}
    assert describe_changes(before, after) == {
        "changes": [
            {"path": ["gone"], "before": 2},
            {"path": ["list", 1], "before": 2, "after": 5},
            {"path": ["list", 2], "before": 3},
            {"path": ["nested", "a"], "before": "x", "after": "y"},
            {"path": ["new"], "after": [4]},
        ]
    }
    assert describe_changes([1], [1, 2]) == {"changes": [{"path": [1], "after": 2}]}
    assert describe_changes(None, {"a": 1}) == {
        "changes": [{"path": [], "before": None, "after": {"a": 1}}]
    }


def test_text_is_compared_by_line() -> None:
    """A file shows each changed line with one line around it."""
    assert describe_changes("a\nb\nc\n", "a\nB\nc\n") == {
        "changes": ["@@ -1,3 +1,3 @@", " a", "-b", "+B", " c"]
    }


def test_says_how_many_are_left_out() -> None:
    """Beyond what fits, the rest are counted."""
    with patch.object(changes, "MAX_REPORTED_CHANGES", 1):
        assert describe_changes({"a": 1, "b": 2}, {"a": 3, "b": 4}) == {
            "changes": [{"path": ["a"], "before": 1, "after": 3}],
            "changes_left_out": 1,
        }
