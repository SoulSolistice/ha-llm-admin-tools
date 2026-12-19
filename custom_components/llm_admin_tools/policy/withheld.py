"""Keep a withheld value where a client sends back what it was shown instead.

Only where the owner allows it: a client never sees the value, but what it writes next
to it, such as a template, could pass it on.
"""

from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from typing import Any

from ..errors import invalid_input
from ..serialization import to_json_safe
from .redaction import REDACTED, Redactor

_QUOTED_CHARACTERS = 60
# What stands for a place where nothing was withheld, unlike a value of None.
_NOTHING: Any = object()


def _describe(path: list[Any]) -> str:
    """Return a path as a client could write it."""
    return "/".join(map(str, path)) or "/"


class _Restorer:
    """Put back each withheld value, walking what was sent beside what is stored."""

    def __init__(self) -> None:
        """Initialize, having kept nothing yet."""
        self.kept = 0

    def walk(self, sent: Any, stored: Any, shown: Any, path: list[Any]) -> Any:
        """Return what was sent, with the stored value where it was shown withheld.

        shown is what the client was shown of stored, or the marker for nothing: a
        value sent where nothing was withheld cannot stand for one.
        """
        if isinstance(sent, str) and REDACTED in sent:
            if sent != shown:
                raise invalid_input("withheld_not_matched", where=_describe(path))
            self.kept += 1
            return stored
        if isinstance(sent, Mapping):
            result = {}
            for key, item in sent.items():
                if REDACTED in str(key):
                    raise invalid_input(
                        "withheld_not_matched", where=_describe([*path, key])
                    )
                there = (
                    isinstance(stored, Mapping)
                    and isinstance(shown, Mapping)
                    and key in stored
                    and key in shown
                )
                result[key] = self.walk(
                    item,
                    stored[key] if there else None,
                    shown[key] if there else _NOTHING,
                    [*path, key],
                )
            return result
        if isinstance(sent, list):
            items = []
            for index, item in enumerate(sent):
                there = (
                    isinstance(stored, list)
                    and isinstance(shown, list)
                    and index < len(stored)
                    and index < len(shown)
                )
                items.append(
                    self.walk(
                        item,
                        stored[index] if there else None,
                        shown[index] if there else _NOTHING,
                        [*path, index],
                    )
                )
            return items
        return sent


def restore_withheld(sent: Any, stored: Any, redactor: Redactor) -> tuple[Any, int]:
    """Return what was sent with each withheld value kept, and how many were.

    A marker counts only in the place the client was shown it, with the same text
    around it, and there it stands for what is stored there now.
    """
    restorer = _Restorer()
    shown = redactor.redact(to_json_safe(stored))
    return restorer.walk(sent, stored, shown, []), restorer.kept


def restore_withheld_text(
    sent: str, stored: str, scrub: Callable[[str], str]
) -> tuple[str, int]:
    """Return text with each line shown withheld put back as it is stored.

    Each line sent that holds the marker must be one the client was shown, and the
    lines shown alike are put back in the order they were in.
    """
    lines = stored.split("\n")
    shown = [scrub(line) for line in lines]
    if "\n".join(shown) != scrub(stored):
        raise invalid_input("edit_withheld_unclear")
    waiting: defaultdict[str, deque[str]] = defaultdict(deque)
    for shown_line, line in zip(shown, lines, strict=True):
        if shown_line != line:
            waiting[shown_line].append(line)
    kept = 0
    result = []
    for line in sent.split("\n"):
        if REDACTED not in line:
            result.append(line)
            continue
        if not waiting[line]:
            where = line.strip()[:_QUOTED_CHARACTERS]
            raise invalid_input("withheld_not_matched", where=where)
        result.append(waiting[line].popleft())
        kept += 1
    return "\n".join(result), kept
