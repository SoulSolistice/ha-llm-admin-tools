"""Which YAML files a client may edit, and what it may write in them.

A YAML file can set up anything Home Assistant can do, so a file is only open to a
client when the owner lists it, and what is written in it is held to the same limits
as what the other tools write. What the owner wrote and the client leaves unchanged
stays as it is, even when a client could not have written it.
"""

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import yaml

from ..errors import invalid_input
from .definition_guard import check_definition
from .writes import NEVER_DOMAINS, WritePolicy

# What a client may set up in a YAML file, and what the owner must allow for it.
YAML_DOMAIN_SUBJECTS = {
    "automation": "automations",
    "script": "scripts",
    "scene": "scenes",
    "template": "helpers",
    "group": "helpers",
    "counter": "helpers",
    "input_boolean": "helpers",
    "input_button": "helpers",
    "input_datetime": "helpers",
    "input_number": "helpers",
    "input_select": "helpers",
    "input_text": "helpers",
    "schedule": "helpers",
    "timer": "helpers",
    "utility_meter": "helpers",
}
# Entity domains that are set up as a list of platforms, such as sensor: with
# - platform: template. Only these platforms may be written there: others reach
# outside, run commands or hold credentials.
PLATFORM_DOMAINS = frozenset(
    {"binary_sensor", "cover", "fan", "light", "lock", "sensor", "switch"}
)
ALLOWED_PLATFORMS = frozenset(
    {
        "derivative",
        "filter",
        "group",
        "history_stats",
        "integration",
        "min_max",
        "statistics",
        "template",
        "threshold",
        "trend",
    }
)
# What a blueprint can be for, and what the owner must allow to write one.
BLUEPRINT_SUBJECTS = {
    "automation": "automations",
    "script": "scripts",
    "template": "helpers",
}
# The only tag a client may place: a blueprint fills it in from its inputs.
_INPUT_TAG = "!input"
_PLATFORM_KEY = "platform"


@dataclass(slots=True, frozen=True)
class Tagged:
    """A value with a tag such as !secret or !include, kept as it is written.

    Loading would replace it with what it points at, which no check here has seen.
    """

    tag: str
    value: Any

    def __repr__(self) -> str:
        """Return the value as it is written."""
        return f"{self.tag} {self.value}"


class _TagKeepingLoader(yaml.SafeLoader):  # type: ignore[misc]
    """Load YAML, keeping each tag instead of following it."""


def _construct_tagged(
    loader: _TagKeepingLoader, tag_suffix: str, node: yaml.Node
) -> Tagged:
    """Return a tagged value as written; tag_suffix is what follows the !."""
    value: Any
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = tuple(loader.construct_sequence(node, deep=True))
    else:
        value = tuple(loader.construct_mapping(node, deep=True).items())
    return Tagged(f"!{tag_suffix}", value)


_TagKeepingLoader.add_multi_constructor("!", _construct_tagged)


def load_tagged(text: str) -> Any:
    """Return the content of YAML text, raising for text that is not YAML."""
    try:
        return yaml.load(text, Loader=_TagKeepingLoader)
    except yaml.YAMLError as err:
        problem = getattr(err, "problem", None) or "not YAML"
        mark = getattr(err, "problem_mark", None)
        where = f" on line {mark.line + 1}" if mark is not None else ""
        raise invalid_input("yaml_invalid", problem=f"{problem}{where}") from None


def _tags_by_place(node: Any, place: tuple[Any, ...] = ()) -> Iterator[Any]:
    """Yield where each tag is, and the tag."""
    if isinstance(node, Tagged):
        yield place, node
    elif isinstance(node, Mapping):
        for key, value in node.items():
            yield from _tags_by_place(value, (*place, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _tags_by_place(value, (*place, index))


def check_tags(before: Any, after: Any, *, blueprint: bool) -> None:
    """Raise unless each tag written was in the file already, at the same place.

    A tag pulls in what no check here sees, such as a secret, an environment variable
    or another file, which an entity could then show.
    """
    kept = dict(_tags_by_place(before))
    for place, tagged in _tags_by_place(after):
        if blueprint and tagged.tag == _INPUT_TAG:
            continue
        if kept.get(place) != tagged:
            raise invalid_input("yaml_tag_refused", tag=repr(tagged))


@dataclass(slots=True, frozen=True)
class YamlRole:
    """What Home Assistant loads a file as, according to configuration.yaml.

    domain names the domain the whole file is part of. Otherwise the keys of the
    file are domains: that of configuration.yaml or a package. Packages merged into
    one file are a mapping of packages instead.
    """

    kind: str
    domain: str | None = None

    @property
    def description(self) -> str:
        """Return the role in words, for a client."""
        return {
            "configuration": "configuration.yaml: each key is a domain",
            "package": "a package: each key is a domain",
            "packages": "packages: each key is a package, each of its keys a domain",
            "domain": f"part of the {self.domain} configuration",
            "blueprint": "a blueprint",
        }[self.kind]


def domains_of(role: YamlRole, content: Any) -> dict[str, Any]:
    """Return what a file holds for each domain."""
    if role.kind == "domain" and role.domain is not None:
        return {role.domain: content}
    if not isinstance(content, Mapping):
        return {}
    if role.kind == "packages":
        merged: dict[str, list[Any]] = {}
        for package in content.values():
            if isinstance(package, Mapping):
                for domain, value in package.items():
                    items = merged.setdefault(str(domain), [])
                    items.extend(value if isinstance(value, list) else [value])
        return merged
    return {str(domain): value for domain, value in content.items()}


def base_domain(key: str) -> str:
    """Return the domain of a key; core also reads automation old as automation."""
    return key.strip().partition(" ")[0]


def platforms_in(value: Any) -> set[str]:
    """Return the platforms an entity domain such as sensor sets up."""
    items = value if isinstance(value, list) else [value]
    return {
        platform
        for item in items
        if isinstance(item, Mapping)
        and isinstance(platform := item.get(_PLATFORM_KEY), str)
    }


def _subject_of(domain: str, value: Any) -> str:
    """Return what the owner must allow to write a domain, raising if nothing can."""
    if domain in NEVER_DOMAINS:
        raise invalid_input("yaml_domain_refused", domain=domain)
    if subject := YAML_DOMAIN_SUBJECTS.get(domain):
        return subject
    if domain in PLATFORM_DOMAINS:
        items = value if isinstance(value, list) else [value]
        for item in items:
            platform = item.get(_PLATFORM_KEY) if isinstance(item, Mapping) else None
            if (
                not isinstance(platform, str)
                or platform not in ALLOWED_PLATFORMS
                or platform in NEVER_DOMAINS
            ):
                raise invalid_input(
                    "yaml_platform_refused", domain=domain, platform=str(platform)
                )
        return "helpers"
    raise invalid_input("yaml_domain_refused", domain=domain)


def check_yaml_change(
    policy: WritePolicy, role: YamlRole, before: Any, after: Any
) -> tuple[list[str], list[str]]:
    """Raise unless a change to a file stays within what is allowed.

    Return the domains it changes, and the entities it names that do not exist.
    """
    if role.kind == "blueprint":
        return _check_blueprint(policy, before, after)
    check_tags(before, after, blueprint=False)
    if role.kind != "domain" and after is not None and not isinstance(after, Mapping):
        raise invalid_input("yaml_shape", role=role.description)
    old = domains_of(role, before)
    new = domains_of(role, after)
    changed = sorted(
        domain
        for domain in old.keys() | new.keys()
        if old.get(domain) != new.get(domain)
    )
    unknown: set[str] = set()
    for key in changed:
        domain = base_domain(key)
        # What is taken out is checked as it was: it must be allowed to go.
        for value in (old.get(key), new.get(key)):
            if value is not None:
                policy.require_subject(_subject_of(domain, value))
        policy.require_domain(domain)
        if key in new:
            unknown.update(check_definition(policy, {domain: new[key]}))
    return sorted({base_domain(key) for key in changed}), sorted(unknown)


def reload_domains_of(
    role: YamlRole, before: Any, after: Any, changed: Iterable[str]
) -> set[str]:
    """Return the domains to reload for a change; a platform reloads itself."""
    if role.kind == "blueprint":
        return set(changed)
    contents = [domains_of(role, content) for content in (before, after)]
    domains: set[str] = set()
    for domain in changed:
        if domain not in PLATFORM_DOMAINS:
            domains.add(domain)
            continue
        for content in contents:
            for key, value in content.items():
                if base_domain(key) == domain:
                    domains.update(platforms_in(value))
    return domains


def _check_blueprint(
    policy: WritePolicy, before: Any, after: Any
) -> tuple[list[str], list[str]]:
    """Raise unless a blueprint stays within what is allowed; return its domain."""
    check_tags(before, after, blueprint=True)
    domains = {
        domain
        for content in (before, after)
        if content is not None and (domain := blueprint_domain(content)) is not None
    }
    if after is not None and blueprint_domain(after) is None:
        raise invalid_input("yaml_shape", role="a blueprint")
    for domain in sorted(domains):
        policy.require_subject(BLUEPRINT_SUBJECTS[domain])
    unknown: list[str] = []
    if after is not None:
        body = {key: value for key, value in after.items() if key != "blueprint"}
        unknown = check_definition(policy, body)
    return sorted(domains), unknown


def blueprint_domain(content: Any) -> str | None:
    """Return what a blueprint is for, if it is one this can write."""
    if not isinstance(content, Mapping):
        return None
    meta = content.get("blueprint")
    domain = meta.get("domain") if isinstance(meta, Mapping) else None
    return domain if domain in BLUEPRINT_SUBJECTS else None
