"""Generic logical-domain map parser.

The map is deliberately independent of Python package layout: a domain owns a
set of exact module names or trailing-``*`` prefix rules.  Every module must be
owned by exactly one domain before architecture direction can be enforced.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class DomainMapError(ValueError):
    """Raised when a domain map is structurally invalid."""


@dataclass(frozen=True)
class Domain:
    name: str
    description: str
    patterns: tuple[str, ...]


@dataclass(frozen=True)
class ModuleAssignments:
    by_module: dict[str, str]
    unassigned: tuple[str, ...]
    conflicts: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class DomainMap:
    layers: tuple[str, ...]  # ordered from higher to lower layers
    domains: dict[str, Domain]

    def rank(self, domain: str) -> int:
        return self.layers.index(domain)

    def matching_domains(self, module: str) -> tuple[str, ...]:
        matches: list[str] = []
        for name in self.layers:
            domain = self.domains[name]
            if any(pattern_matches(pattern, module) for pattern in domain.patterns):
                matches.append(name)
        return tuple(matches)

    def assign_modules(self, modules: list[str] | tuple[str, ...] | set[str]) -> ModuleAssignments:
        by_module: dict[str, str] = {}
        unassigned: list[str] = []
        conflicts: dict[str, tuple[str, ...]] = {}
        for module in sorted(modules):
            matches = self.matching_domains(module)
            if len(matches) == 1:
                by_module[module] = matches[0]
            elif not matches:
                unassigned.append(module)
            else:
                conflicts[module] = matches
        return ModuleAssignments(
            by_module=by_module,
            unassigned=tuple(unassigned),
            conflicts=conflicts,
        )


def pattern_matches(pattern: str, module: str) -> bool:
    if pattern.endswith("*"):
        return module.startswith(pattern[:-1])
    return module == pattern


def _expect_string_list(value: Any, *, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item for item in value):
        raise DomainMapError(f"{label} 必须是非空字符串数组")
    return tuple(value)


def _validate_pattern(pattern: str, *, domain: str) -> None:
    if "*" in pattern[:-1]:
        raise DomainMapError(f"领域 {domain} 的模式 {pattern!r} 非法：只支持 trailing '*'")
    if pattern == "*":
        raise DomainMapError(f"领域 {domain} 的模式不得是裸 '*'")


def load_domain_map(path: Path) -> DomainMap:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise DomainMapError(f"无法读取领域地图 {path}: {exc}") from exc

    layers = _expect_string_list(raw.get("layers"), label="layers")
    if len(set(layers)) != len(layers):
        raise DomainMapError("layers 中存在重复领域")
    raw_domains = raw.get("domains")
    if not isinstance(raw_domains, dict) or not raw_domains:
        raise DomainMapError("缺少 [domains.<name>] 定义")

    unknown = sorted(set(raw_domains) - set(layers))
    if unknown:
        raise DomainMapError(f"领域 {', '.join(unknown)} 未列入 layers")
    missing = sorted(set(layers) - set(raw_domains))
    if missing:
        raise DomainMapError(f"layers 中的领域缺少定义：{', '.join(missing)}")

    domains: dict[str, Domain] = {}
    for name in layers:
        body = raw_domains[name]
        if not isinstance(body, dict):
            raise DomainMapError(f"领域 {name} 的定义必须是表")
        patterns = _expect_string_list(body.get("patterns"), label=f"domains.{name}.patterns")
        for pattern in patterns:
            _validate_pattern(pattern, domain=name)
        description = body.get("description", "")
        if description is not None and not isinstance(description, str):
            raise DomainMapError(f"domains.{name}.description 必须是字符串")
        domains[name] = Domain(name=name, description=description or "", patterns=patterns)
    return DomainMap(layers=tuple(layers), domains=domains)
