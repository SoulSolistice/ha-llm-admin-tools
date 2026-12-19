"""Change part of a file or a configuration, leaving the rest as it is.

What is left as it is keeps the values that a client was shown withheld, which it could
not write back whole. Every edit is found in what the client was shown, and never in
what it was not, so whether an edit applies says nothing about a withheld value.
"""

from collections.abc import Callable, Mapping, Sequence
import copy
from typing import Any

import probatio

from ..errors import invalid_input
from .limits import MAX_EDITS
from .redaction import Redactor

TEXT_EDITS = probatio.All(
    [
        {
            probatio.Required(
                "old_text", description="Text that occurs exactly once."
            ): probatio.All(str, probatio.Length(min=1)),
            probatio.Required("new_text", description="What replaces it."): str,
        }
    ],
    probatio.Length(min=1, max=MAX_EDITS),
)
CONFIG_PATCH = probatio.All(
    [
        {
            probatio.Required(
                "path",
                description=(
                    "The keys and list positions that lead to the value, as the "
                    "changes in a dry run name them."
                ),
            ): probatio.All([probatio.Any(str, int)], probatio.Length(min=1)),
            probatio.Optional("value", description="Its new value."): object,
            probatio.Optional(
                "remove", description="Take the value out instead.", default=False
            ): bool,
        }
    ],
    probatio.Length(min=1, max=MAX_EDITS),
)


# Enough of a text a client gave for it to know which one an error is about.
_QUOTED_CHARACTERS = 60


def _short(text: str) -> str:
    """Return the start of a text, enough for a client to know which it gave."""
    if len(text) <= _QUOTED_CHARACTERS:
        return text
    return f"{text[: _QUOTED_CHARACTERS - 3]}..."


def apply_text_edits(
    text: str, edits: Sequence[Mapping[str, str]], scrub: Callable[[str], str]
) -> str:
    """Return text with each edit made in turn, in the lines a client was shown.

    An edit may only change lines shown as they are, so a withheld value is never
    touched, read or guessed at. Each line is withheld on its own, which must give
    what the whole text gives, or the lines could not be told apart.
    """
    lines = text.split("\n")
    shown = [scrub(line) for line in lines]
    if "\n".join(shown) != scrub(text):
        raise invalid_input("edit_withheld_unclear")
    for edit in edits:
        old: str = edit["old_text"]
        view = "\n".join(shown)
        found = view.count(old)
        if found != 1:
            raise invalid_input(
                "edit_not_found" if not found else "edit_not_unique", text=_short(old)
            )
        start = view.index(old)
        end = start + len(old)
        first = view.count("\n", 0, start)
        last = view.count("\n", 0, end)
        if any(shown[index] != lines[index] for index in range(first, last + 1)):
            raise invalid_input("edit_touches_withheld", text=_short(old))
        line_start = sum(len(line) + 1 for line in shown[:first])
        segment = "\n".join(shown[first : last + 1])
        changed = (
            segment[: start - line_start]
            + edit["new_text"]
            + segment[end - line_start :]
        ).split("\n")
        lines[first : last + 1] = changed
        shown[first : last + 1] = [scrub(line) for line in changed]
    return "\n".join(lines)


def _describe(path: list[Any]) -> str:
    """Return a path as a client wrote it."""
    return "/".join(map(str, path))


def _check_key(container: Mapping[str, Any], key: Any, redactor: Redactor) -> None:
    """Raise unless a key is one a client could see, in a mapping it could see whole.

    A key that holds withheld text would be found only by guessing that text.
    """
    if not isinstance(key, str) or any(
        redactor.scrub_text(name) != name for name in container
    ):
        raise invalid_input("patch_path_invalid", path=str(key))


def _child(container: Any, step: Any, path: list[Any], redactor: Redactor) -> Any:
    """Return what a step leads to, raising unless a client could see it."""
    if isinstance(container, Mapping):
        _check_key(container, step, redactor)
        # What is under a withheld key was shown as one marker, with nothing in it.
        if step not in container or redactor.is_sensitive_key(step):
            raise invalid_input("patch_path_invalid", path=_describe(path))
        return container[step]
    if (
        isinstance(container, list)
        and isinstance(step, int)
        and 0 <= step < len(container)
    ):
        return container[step]
    raise invalid_input("patch_path_invalid", path=_describe(path))


def apply_patch(
    config: Any, changes: Sequence[Mapping[str, Any]], redactor: Redactor
) -> Any:
    """Return a copy of a configuration with each change made in turn.

    A change sets the value at a path, or removes it. A position one past the end of
    a list adds to it.
    """
    result = copy.deepcopy(config)
    for change in changes:
        path: list[Any] = change["path"]
        parent = result
        for index, step in enumerate(path[:-1]):
            parent = _child(parent, step, path[: index + 1], redactor)
        last = path[-1]
        remove = change["remove"]
        if not remove and "value" not in change:
            raise invalid_input("patch_value_required", path=_describe(path))
        if isinstance(parent, dict):
            _check_key(parent, last, redactor)
            if remove:
                if last not in parent:
                    raise invalid_input("patch_path_invalid", path=_describe(path))
                del parent[last]
            else:
                parent[last] = change["value"]
        elif (
            isinstance(parent, list)
            and isinstance(last, int)
            and 0 <= last <= len(parent) - remove
        ):
            if remove:
                del parent[last]
            elif last == len(parent):
                parent.append(change["value"])
            else:
                parent[last] = change["value"]
        else:
            raise invalid_input("patch_path_invalid", path=_describe(path))
    return result
