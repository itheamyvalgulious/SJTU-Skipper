from __future__ import annotations

import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from typing import TYPE_CHECKING

import yaml

from core.permissions import (
    Decision,
    RoleConflict,
    default_roles,
    validate_permission_name,
)

if TYPE_CHECKING:
    from config import AppConfig


def validate_role_name(name: str) -> None:
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise ValueError(f"Invalid role name: {name!r}")


def _roles(raw: object) -> dict[str, dict[str, Decision]]:
    if not isinstance(raw, dict) or not default_roles().keys() <= raw.keys():
        raise ValueError("roles must include user, root and disable")
    result = {}
    for name, overrides in raw.items():
        validate_role_name(name)
        if not isinstance(overrides, dict):
            raise TypeError(f"Expected a mapping for roles.{name}")
        row = {}
        for permission, value in overrides.items():
            validate_permission_name(permission)
            row[permission] = Decision(value)
        result[name] = row
    return result


class _Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        keys = set()
        for key, _ in node.value:
            if key.tag == "tag:yaml.org,2002:merge":
                name = "<<"
            else:
                name = self.construct_object(key)
            if name in keys:
                raise ValueError(
                    f"Duplicate YAML key at line {key.start_mark.line + 1}"
                )
            keys.add(name)
        return super().construct_mapping(node, deep)


def _parse(source: str):
    loader = _Loader(source)
    try:
        root = loader.get_single_node()
        if root is None or (
            isinstance(root, yaml.ScalarNode)
            and not root.value
            and root.tag == "tag:yaml.org,2002:null"
        ):
            return {}, None
        if not isinstance(root, yaml.MappingNode):
            raise TypeError("Expected a YAML mapping")
        return loader.construct_document(root), root
    except (yaml.YAMLError, TypeError) as exc:
        raise ValueError("Invalid configuration YAML") from exc
    finally:
        loader.dispose()


def _read(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return None


def load_document(config: AppConfig) -> dict:
    assert config.config_file is not None
    config.config_source = _read(config.config_file)
    document, _ = _parse(config.config_source or "")
    if "roles" in document:
        try:
            config.roles = _roles(document["roles"])
        except TypeError as exc:
            raise ValueError("Invalid roles") from exc
    else:
        save_roles(config, config.roles)
    return document


def _render(source: str, key: str, data: dict) -> str:
    document, root = _parse(source)
    flow = bool(root and root.flow_style)
    section = yaml.safe_dump(
        {key: data},
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=flow,
        width=10**9,
    ).rstrip("\n")
    if flow:
        section = section[1:-1]
    for field, value in root.value if root else ():
        if field.value != key:
            continue
        start = field.start_mark.index
        # Block mappings end at the next key, after any intervening comments.
        while (
            isinstance(value, (yaml.MappingNode, yaml.SequenceNode))
            and not value.flow_style
            and value.value
        ):
            value = (
                value.value[-1][1]
                if isinstance(value, yaml.MappingNode)
                else value.value[-1]
            )
        end = value.end_mark.index
        if end < start:
            raise ValueError("Cannot replace an aliased section")
        result = source[:start] + section + source[end:]
        break
    else:
        if flow:
            pos = root.end_mark.index - 1
            result = source[:pos] + (", " if document else "") + section + source[pos:]
        else:
            pos = root.end_mark.index if root else len(source)
            prefix = source[:pos]
            if prefix and not prefix.endswith("\n"):
                prefix += "\n"
            result = prefix + section + "\n" + source[pos:]
    document[key] = data
    if _parse(result)[0] != document:
        raise ValueError("Section replacement changed configuration data")
    return result


_WRITE_LOCK = RLock()


def save_section(config: AppConfig, key: str, data: dict) -> None:
    with _WRITE_LOCK:
        _write_section(config, key, data)


def _write_section(config: AppConfig, key: str, data: dict) -> None:
    path = config.config_file
    if path is None:
        return
    original = config.config_source
    result = _render(original or "", key, data)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(result.encode("utf-8"))
            stream.close()
            if _read(path) != original:
                raise RoleConflict("Configuration changed on disk")
            if original is not None:
                temporary.chmod(path.stat().st_mode & 0o777)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    config.config_source = result


def save_roles(config: AppConfig, roles: dict[str, dict[str, Decision]]) -> None:
    save_section(
        config,
        "roles",
        {
            role: {name: decision.value for name, decision in row.items()}
            for role, row in _roles(roles).items()
        },
    )
