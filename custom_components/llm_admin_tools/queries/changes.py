"""Say what a change would change, so that a client need not compare it itself."""

from collections.abc import Mapping
import difflib
from typing import Any

from ..policy.limits import MAX_REPORTED_CHANGES

Path = list[str | int]


def _config_changes(before: Any, after: Any, path: Path) -> list[dict[str, Any]]:
    """Return each value that differs, with where it is, from the outside in."""
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        changes = []
        for key in [*before, *(key for key in after if key not in before)]:
            where = [*path, key]
            if key not in after:
                changes.append({"path": where, "before": before[key]})
            elif key not in before:
                changes.append({"path": where, "after": after[key]})
            else:
                changes += _config_changes(before[key], after[key], where)
        return changes
    if isinstance(before, list) and isinstance(after, list):
        changes = []
        for index in range(max(len(before), len(after))):
            where = [*path, index]
            if index >= len(after):
                changes.append({"path": where, "before": before[index]})
            elif index >= len(before):
                changes.append({"path": where, "after": after[index]})
            else:
                changes += _config_changes(before[index], after[index], where)
        return changes
    if before == after:
        return []
    return [{"path": path, "before": before, "after": after}]


def _text_changes(before: str, after: str) -> list[str]:
    """Return the lines that differ, with one line around each for where it is."""
    return [
        line
        for line in difflib.unified_diff(
            before.splitlines(), after.splitlines(), lineterm="", n=1
        )
        # The names of the two sides say nothing here.
        if not line.startswith(("---", "+++"))
    ]


def describe_changes(before: Any, after: Any) -> dict[str, Any]:
    """Return what differs between before and after, as much of it as fits.

    Text, such as a YAML file, is compared by line; a configuration by each value in
    it, named by the keys and positions that lead to it.
    """
    if isinstance(before, str) and isinstance(after, str):
        changes: list[Any] = _text_changes(before, after)
    else:
        changes = _config_changes(before, after, [])
    return {
        "changes": changes[:MAX_REPORTED_CHANGES],
        **(
            {"changes_left_out": len(changes) - MAX_REPORTED_CHANGES}
            if len(changes) > MAX_REPORTED_CHANGES
            else {}
        ),
    }
