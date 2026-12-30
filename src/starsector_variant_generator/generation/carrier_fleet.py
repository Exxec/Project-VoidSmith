"""Does a composed carrier's ship reach the fleets of its factions, and what does it add to them (phase 58; BridgeForge 94.G7).

What the game does, from BridgeForge's recorded runs: a faction fields a hull only when it knows it and a fleet role gives one of the
hull's variants (RC8-54: `default_ship_roles.json`, merged over the mods, or the faction's own `shipRoles`), and a role that names a variant
nothing defines stops the game from loading (RC8-46). Coverage compares the faction's capabilities with and without the carrier's hulls.
Static evidence only: PREDICTED, never played. Nothing is changed.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from starsector_variant_generator.analysis.composite_hulls import module_mappings
from starsector_variant_generator.analysis.faction_capability import FactionCapabilityProfile, analyze_faction_capability
from starsector_variant_generator.core.models import Faction, Hull, ScanResult
from starsector_variant_generator.core.registry import Registry
from starsector_variant_generator.generation.gene_variants import FAIL, NOT_RUN, PASS, UNKNOWN, _sources, _under, genes_of, host_errors, host_factions, known_ids
from starsector_variant_generator.parsers.common import json_file
from starsector_variant_generator.validation.legality import LegalityResult, validate_variant

FIELDED, NOT_KNOWN, NO_ROLE = "FIELDED", "NOT_KNOWN", "NO_ROLE"
ROLES_FILE = Path("data") / "world" / "factions" / "default_ship_roles.json"
Roles = dict[str, dict[str, float]]


def _roles_of(value: object) -> Roles:
    """{role: {variant or wing id: weight}}; `fallback` and `includeDefault` name no variant."""
    if not isinstance(value, dict):
        return {}
    return {str(role): {str(name): float(weight) for name, weight in block.items() if isinstance(weight, int | float) and not isinstance(weight, bool)}
            for role, block in value.items() if isinstance(block, dict) and role != "fallback"}


def read_roles(root: Path) -> Roles:
    path = root / ROLES_FILE
    return _roles_of(json_file(path)) if path.is_file() else {}


def _undefined(roles: Roles, registry: Registry) -> list[str]:
    """Role entries nothing defines. An id defined more than once is defined."""
    known = {*registry.variants.by_id, *registry.variants.duplicates, *registry.fighters.by_id, *registry.fighters.duplicates}
    return sorted(f"{role}: {name}" for role, block in roles.items() for name in block if name not in known)


def _sizes(core_roles: Roles, registry: Registry) -> dict[str, set[str]]:
    """The hull sizes the game's own file puts in each role."""
    sizes: dict[str, set[str]] = {}
    for role, block in core_roles.items():
        for name in block:
            variant = registry.variants.by_id.get(name)
            hull = registry.hulls.by_id.get(variant.hull_id or "") if variant else None
            if hull and hull.hull_size:
                sizes.setdefault(role, set()).add(hull.hull_size.upper())
    return sizes


def _entries(hull: Hull, layers: list[Roles], registry: Registry) -> list[tuple[str, str]]:
    """The (role, variant) pairs with a weight that give this hull."""
    found = set()
    for roles in layers:
        for role, block in roles.items():
            for name, weight in block.items():
                variant = registry.variants.by_id.get(name)
                if variant is not None and variant.hull_id == hull.id and weight > 0:
                    found.add((role, name))
    return sorted(found)


def _module_hulls(registry: Registry) -> set[str]:
    """Hulls that are parts of another ship: no fleet role names one."""
    variants = registry.variants.by_id
    named = {module.child_variant_id for variant in variants.values() for module in module_mappings(variant)}
    return {variants[name].hull_id or "" for name in named if name in variants}


def _hull_row(hull: Hull, known: set[str], layers: list[Roles], sizes: dict[str, set[str]], registry: Registry) -> dict[str, Any]:
    entries = _entries(hull, layers, registry)
    notes = []
    for role, name in entries:
        verdict = validate_variant(registry.variants.by_id[name], registry)
        if verdict.result is not LegalityResult.LEGAL:
            notes.append(f"{name} is {verdict.result.value}: " + "; ".join(sorted({finding.code for finding in (*verdict.failures, *verdict.uncertainties)})))
        if role not in sizes:
            notes.append(f"the game's own file has no ships in the role {role}")
        elif (hull.hull_size or "").upper() not in sizes[role]:
            notes.append(f"{role} holds {', '.join(sorted(sizes[role]))} in the game's own file; {hull.id} is {hull.hull_size or 'of unknown size'}")
    state = NOT_KNOWN if hull.id not in known else FIELDED if entries else NO_ROLE
    return {"hull": hull.id, "state": state, "roles": [{"role": role, "variant": name} for role, name in entries], "notes": sorted(set(notes))}


def _capability(faction: Faction, hull_ids: set[str], registry: Registry, heuristic_set: str) -> FactionCapabilityProfile:
    return analyze_faction_capability(replace(faction, known_hulls=tuple(sorted(hull_ids))), registry, heuristic_set)


def _coverage(faction: Faction, known: set[str], fielded: set[str], own: set[str], registry: Registry, heuristic_set: str) -> dict[str, Any]:
    """What the carrier's fielded hulls add: gaps closed, and roles where one of them is now the faction's best."""
    before = _capability(faction, known - own, registry, heuristic_set)
    after = _capability(faction, (known - own) | fielded, registry, heuristic_set)
    scores = {role.role: role.best_score for role in before.role_capabilities}
    better = [{"role": role.role, "hull": role.best_hull_id, "score": round(role.best_score, 3), "before": round(scores.get(role.role, 0.0), 3)}
              for role in after.role_capabilities if role.best_hull_id in fielded and role.best_score > scores.get(role.role, 0.0)]
    return {"hulls_before": before.known_hulls_examined, "hulls_after": after.known_hulls_examined,
            "gaps_before": list(before.capability_gaps), "gaps_closed": sorted(set(before.capability_gaps) - set(after.capability_gaps)),
            "best_in_role": better}


def check(manifest: dict[str, Any], scan: ScanResult, registry: Registry, host: Path, core: Path, *, heuristic_set: str) -> dict[str, Any]:
    own_roles, core_roles = read_roles(host), read_roles(core)
    parts = _module_hulls(registry)
    hulls = sorted((hull for hull in registry.hulls.by_id.values() if _under(hull, host) and (hull.hull_size or "").upper() != "FIGHTER" and hull.id not in parts), key=lambda hull: hull.id)
    factions = host_factions(scan, host)
    undefined = _undefined(own_roles, registry)
    sizes = _sizes(core_roles, registry)
    rows: list[dict[str, Any]] = []
    for faction_id in factions:
        faction = registry.resolve_faction(faction_id)
        if faction is None:
            continue
        faction_roles = [_roles_of(source.raw.get("shipRoles")) for source in _sources(registry, faction_id)]
        for source, roles in zip(_sources(registry, faction_id), faction_roles, strict=True):
            undefined += _undefined(roles, registry) if _under(source, host) else []
        known = known_ids(registry, faction_id, "hull")
        ships = [_hull_row(hull, known, [core_roles, own_roles, *faction_roles], sizes, registry) for hull in hulls]
        fielded = {row["hull"] for row in ships if row["state"] == FIELDED}
        rows.append({"faction": faction_id, "hulls": ships, "coverage": _coverage(faction, known, fielded, {hull.id for hull in hulls}, registry, heuristic_set)})
    nowhere = [hull.id for hull in hulls if not any(row["hull"] == hull.id and row["state"] == FIELDED for faction_row in rows for row in faction_row["hulls"])]
    left = [*genes_of(manifest, registry, host)[1], *host_errors(scan, host)]
    notes = [note for row in rows for ship in row["hulls"] if ship["state"] == FIELDED for note in ship["notes"]]
    verdict = NOT_RUN if not hulls or not rows else FAIL if undefined or nowhere else UNKNOWN if notes or left else PASS
    return {"verdict": verdict, "claim": "PREDICTED", "factions": rows, "undefined_role_entries": sorted(set(undefined)), "hulls_no_faction_fields": nowhere, "left_out": left}


def render(result: dict[str, Any]) -> str:
    lines: list[str] = [f"carrier-check {result['verdict']} (predicted from the files, not played)"]
    for row in result["factions"]:
        for ship in row["hulls"]:
            where = ", ".join(sorted({entry["role"] for entry in ship["roles"]})) or "no fleet role"
            lines.append(f"  {ship['hull']} for {row['faction']}: {ship['state']} ({where})")
            lines += [f"    {note}" for note in ship["notes"]]
        cover = row["coverage"]
        lines.append(f"  {row['faction']}: {cover['hulls_before']} hull(s) without the carrier, {cover['hulls_after']} with it; gaps closed: {', '.join(cover['gaps_closed']) or 'none'}")
        lines += [f"    best in {best['role']}: {best['hull']} ({best['before']} -> {best['score']})" for best in cover["best_in_role"]]
    lines += [f"  a fleet role names something nothing defines, which stops the game from loading: {entry}" for entry in result["undefined_role_entries"]]
    lines += [f"  no faction of the carrier fields {hull}" for hull in result["hulls_no_faction_fields"]]
    lines += [f"  left out: {text}" for text in result["left_out"]]
    if not result["factions"]:
        lines.append("  nothing to check: the carrier has no ship or no faction file")
    return "\n".join(lines)
