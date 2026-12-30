"""Fleet roles as the game builds them: which variants a faction can draw for a role.

`data/world/factions/default_ship_roles.json` holds the general roles, merged over the mods key by key. A faction's own `shipRoles` block
for a role replaces the general one, unless it has no entry and no fallback; `includeDefault: true` adds the general entries to its own.
`doctrine` is no role, and `fallback` and `fallback2` name roles, not variants. (javap of 0.98.5a-RC10 `com.fs.starfarer.loading.V`, its
constructor from a JSONObject, and `campaign.Faction.getNumAvailableForRole`, 2026-12-30; RC8-46 in BridgeForge's record.)
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from starsector_variant_generator.parsers.common import json_file

ROLES_FILE = Path("data") / "world" / "factions" / "default_ship_roles.json"
_FALLBACKS = ("fallback", "fallback2")


@dataclass(frozen=True)
class Role:
    weights: Mapping[str, float]  # variant or wing id: weight
    include_default: bool = False
    has_fallback: bool = False


def merged_roles(blocks: Iterable[object]) -> dict[str, Role]:
    """The roles of several files of one path, later ones over earlier ones, key by key."""
    merged: dict[str, dict[str, Any]] = {}
    for block in blocks:
        for name, role in (block.items() if isinstance(block, dict) else ()):
            if name != "doctrine" and isinstance(role, dict):
                merged[str(name)] = {**merged.get(str(name), {}), **role}
    return {name: Role({str(key): float(value) for key, value in role.items() if isinstance(value, int | float) and not isinstance(value, bool)},
                       role.get("includeDefault") is True or str(role.get("includeDefault")).casefold() == "true", any(key in role for key in _FALLBACKS))
            for name, role in merged.items()}


def faction_roles(general: Mapping[str, Role], own: Mapping[str, Role]) -> dict[str, dict[str, float]]:
    """{role: {id: weight}} a faction draws from. An id in both keeps its higher weight: the game has it twice then."""
    drawn = {name: dict(role.weights) for name, role in general.items()}
    for name, role in own.items():
        if role.weights or role.has_fallback or role.include_default:
            base = drawn.get(name, {}) if role.include_default else {}
            drawn[name] = {key: max(role.weights.get(key, 0.0), base.get(key, 0.0)) for key in {**base, **role.weights}}
    return drawn


def read_roles(root: Path) -> object:
    path = root / ROLES_FILE
    return json_file(path) if path.is_file() else {}
