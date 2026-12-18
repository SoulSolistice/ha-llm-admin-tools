"""Which YAML files may be edited at all, and how a path is named.

This knows nothing of what is in a file, so that the settings can use it.
"""

from collections.abc import Iterable
import os
from pathlib import PurePosixPath
import re

from ..errors import invalid_input

YAML_SUFFIXES = (".yaml", ".yml")
# What a regular installation keeps its YAML in. The owner removes what they do not
# want a client to edit, and it does nothing until YAML files are allowed at all.
DEFAULT_YAML_PATHS = (
    "configuration.yaml",
    "automations.yaml",
    "scripts.yaml",
    "scenes.yaml",
    "templates.yaml",
    "template.yaml",
    "sensors.yaml",
    "binary_sensors.yaml",
    "groups.yaml",
    "packages/",
    "blueprints/",
)
CONFIGURATION_FILE = "configuration.yaml"
BLUEPRINTS_FOLDER = "blueprints"
# Whatever the owner lists: credentials, what Home Assistant keeps for itself, code,
# and what other tools look after with their own limits.
NEVER_YAML_FOLDERS = frozenset(
    {
        "backups",
        "custom_components",
        "deps",
        "esphome",
        "image",
        "media",
        "python_scripts",
        "tts",
        "www",
    }
)
NEVER_YAML_FILES = frozenset({"secrets.yaml", "secrets.yml"})


def normalize_yaml_path(path: str) -> str:
    """Return a path as the settings and the tools compare it: relative, with /."""
    path = re.sub(r"/{2,}", "/", path.strip().replace("\\", "/"))
    while path.startswith("./"):
        path = path[2:]
    return path


def yaml_path_entry_possible(entry: str) -> bool:
    """Return if an entry of the listed YAML paths can ever take effect."""
    entry = normalize_yaml_path(entry)
    if entry.endswith("/"):
        return _relative_path_allowed(entry.rstrip("/"), folder=True)
    return _relative_path_allowed(entry, folder=False)


def _relative_path_allowed(path: str, *, folder: bool) -> bool:
    """Return if a relative path stays out of what is never edited.

    Names are compared without case: some file systems do not tell them apart.
    """
    parts = PurePosixPath(path).parts
    if (
        not parts
        or path.startswith("/")
        or ":" in path
        or any(part in ("", ".", "..") or part.startswith(".") for part in parts)
        or parts[0].casefold() in NEVER_YAML_FOLDERS
    ):
        return False
    if folder:
        return True
    name = parts[-1].casefold()
    return name not in NEVER_YAML_FILES and name.endswith(YAML_SUFFIXES)


def path_listed(path: str, listed: Iterable[str]) -> bool:
    """Return if the owner listed this file, or a folder it is in."""
    for entry in map(normalize_yaml_path, listed):
        if entry.endswith("/") and path.startswith(entry):
            return True
        if path == entry:
            return True
    return False


def real_path_allowed(config_dir: str, relative: str) -> str | None:
    """Return where a relative path really leads, or None if that is not allowed.

    A link must not lead out of the configuration, or into what is never edited.
    """
    root = os.path.realpath(config_dir)
    full = os.path.realpath(os.path.join(root, *PurePosixPath(relative).parts))
    inside = os.path.relpath(full, root).replace(os.sep, "/")
    return full if _relative_path_allowed(inside, folder=False) else None


def resolve_yaml_path(config_dir: str, listed: Iterable[str], path: str) -> str:
    """Return the file a client means, raising unless it may be edited.

    The client gets the same answer for a path that is never edited as for one the
    owner did not list, and is told which paths are listed elsewhere.
    """
    relative = normalize_yaml_path(path)
    if (
        not _relative_path_allowed(relative, folder=False)
        or not path_listed(relative, listed)
        or (full := real_path_allowed(config_dir, relative)) is None
    ):
        raise invalid_input("yaml_path_not_listed", path=relative)
    return full
