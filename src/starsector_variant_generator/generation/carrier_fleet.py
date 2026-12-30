"""Does a composed carrier's ship reach the fleets of its factions, and what does it add to them (phase 58; BridgeForge 94.G7).

What the game does, from BridgeForge's recorded runs: a faction fields a hull only when it knows it and a fleet role gives one of the
hull's variants (RC8-54; how roles combine is in core/ship_roles.py), and a role that names a variant nothing defines stops the game from
loading (RC8-46). Coverage compares the faction's capabilities with and without the carrier's hulls.
Every ship file of the carrier ends in a row, in `set_aside` with a reason, or in `left_out`, which keeps the verdict from PASS.
Static evidence only: PREDICTED, never played. Nothing is changed.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from starsector_variant_generator.analysis.composite_hulls import classify_hull_definition, module_mappings
from starsector_variant_generator.analysis.faction_capability import FactionCapabilityProfile, analyze_faction_capability
from starsector_variant_generator.core.models import Faction, Hull, ScanResult, Variant
from starsector_variant_generator.core.registry import Registry
from starsector_variant_generator.core.ship_roles import faction_roles, merged_roles, read_roles
from starsector_variant_generator.generation.gene_variants import FAIL, NOT_RUN, PASS, UNKNOWN, _sources, _under, genes_of, host_errors, host_factions, known_ids, why_not
from starsector_variant_generator.parsers.common import json_file
from starsector_variant_generator.validation.legality import LegalityResult, validate_variant

FIELDED, NOT_KNOWN, NO_ROLE = "FIELDED", "NOT_KNOWN", "NO_ROLE"
Roles = Mapping[str, Mapping[str, float]]


def _variants(registry: Registry, name: str) -> list[Variant]:
    """Every definition of a variant id; more than one when files clash."""
    known = registry.variants
    return [known.by_id[name]] if name in known.by_id else list(known.duplicates.get(name, []))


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


def _entries(hull: Hull, roles: Roles, registry: Registry) -> list[tuple[str, str]]:
    """The (role, variant) pairs with a weight that give this hull."""
    return sorted((role, name) for role, block in roles.items() for name, weight in block.items()
                  if weight > 0 and any(variant.hull_id == hull.id for variant in _variants(registry, name)))


def _set_aside(hull: Hull, parts: set[str]) -> str:
    """Why no fleet role is expected to name a ship, or nothing."""
    declared = classify_hull_definition(hull)
    if hull.id in parts or declared.is_module:
        return "a part of another ship"
    if declared.is_station:
        return "a station"
    return "the damaged form of another hull" if hull.id.endswith("_default_D") else ""


def _parts(registry: Registry) -> set[str]:
    """Hulls that a ship which exists carries as a part."""
    variants = registry.variants.by_id
    named = {module.child_variant_id for variant in variants.values() if variant.hull_id in registry.hulls.by_id for module in module_mappings(variant)}
    return {variants[name].hull_id or "" for name in named if name in variants}


def _unread_ships(host: Path, registry: Registry) -> list[str]:
    """Ships of the host that no row can show: an id defined twice, or a .ship file nothing lists."""
    twice = sorted(name for name, found in registry.hulls.duplicates.items() if any(_under(hull, host) for hull in found))
    known, alone = {*registry.hulls.by_id, *registry.hulls.duplicates}, []
    for path in sorted((host / "data" / "hulls").rglob("*.ship")):
        try:
            name = str(json_file(path).get("hullId") or path.stem)
        except (OSError, ValueError) as problem:
            name = f"{path.name} ({problem})"
        if name not in known:
            alone.append(name)
    return [*(f"hull:{name}: defined more than once" for name in twice), *(f"hull:{name}: a .ship file without a row in ship_data.csv" for name in alone)]


def _role_problems(roles: Roles, host: Path, rows: set[str], registry: Registry) -> list[str]:
    """What a fleet role of the host names besides the ships in the rows, when it is not a legal variant."""
    problems = []
    for name in sorted({name for block in roles.values() for name in block}):
        for variant in _variants(registry, name):
            if variant.hull_id not in registry.hulls.by_id and variant.hull_id not in registry.hulls.duplicates:
                problems.append(f"variant:{name}: its hull {variant.hull_id} is not defined")
            elif _under(variant, host) and variant.hull_id not in rows and validate_variant(variant, registry).result is not LegalityResult.LEGAL:
                problems.append(f"variant:{name}: a role names it, and it is not known to be legal")
    return problems


def _hull_row(hull: Hull, known: set[str], roles: Roles, sizes: dict[str, set[str]], registry: Registry) -> dict[str, Any]:
    entries = _entries(hull, roles, registry)
    notes = []
    for role, name in entries:
        found = _variants(registry, name)
        if len(found) > 1:
            notes.append(f"{name} is defined more than once")
        verdict = validate_variant(found[0], registry)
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


def _ships(host: Path, registry: Registry) -> tuple[list[Hull], list[dict[str, str]], list[str]]:
    """The host's hulls a fleet could hold, those set aside, and those that cannot be judged."""
    parts, judged, aside, left = _parts(registry), [], [], _unread_ships(host, registry)
    for hull in sorted((hull for hull in registry.hulls.by_id.values() if _under(hull, host)), key=lambda hull: hull.id):
        if (hull.hull_size or "").upper() == "FIGHTER":
            continue
        if why := _set_aside(hull, parts):
            aside.append({"hull": hull.id, "why": why})
        elif why := why_not("hull", hull, registry, host):
            left.append(f"hull:{hull.id}: {why}")
        else:
            judged.append(hull)
    return judged, aside, left


def check(manifest: dict[str, Any], scan: ScanResult, registry: Registry, host: Path, core: Path, *, heuristic_set: str, context: str = "core") -> dict[str, Any]:
    hulls, aside, left = _ships(host, registry)
    left += [*genes_of(manifest, registry, host)[1], *host_errors(scan, host)]
    ids = {hull.id for hull in hulls}
    general, own = merged_roles([read_roles(core), read_roles(host)]), faction_roles(merged_roles([read_roles(host)]), {})
    sizes = _sizes(faction_roles(merged_roles([read_roles(core)]), {}), registry)
    undefined, left_roles = _undefined(own, registry), _role_problems(own, host, ids, registry)
    rows: list[dict[str, Any]] = []
    for faction_id in host_factions(scan, host):
        faction, sources = registry.resolve_faction(faction_id), _sources(registry, faction_id)
        if faction is None:
            continue
        for source in sources:
            if _under(source, host):
                named = faction_roles(merged_roles([source.raw.get("shipRoles")]), {})
                undefined += _undefined(named, registry)
                left_roles += _role_problems(named, host, ids, registry)
        roles = faction_roles(general, merged_roles([source.raw.get("shipRoles") for source in sources]))
        known = known_ids(registry, faction_id, "hull")
        ships = [_hull_row(hull, known, roles, sizes, registry) for hull in hulls]
        fielded = {row["hull"] for row in ships if row["state"] == FIELDED}
        rows.append({"faction": faction_id, "hulls": ships, "coverage": _coverage(faction, known, fielded, ids, registry, heuristic_set)})
    needs = json_file(host / "mod_info.json").get("dependencies")
    if undefined and needs and context == "core":  # another mod may define them, and it was not looked at
        left += [f"role {entry}: not found, but the host needs other mods; try --context enabled" for entry in sorted(set(undefined))]
        undefined = []
    left += sorted(set(left_roles))
    nowhere = [hull.id for hull in hulls if not any(row["hull"] == hull.id and row["state"] == FIELDED for faction_row in rows for row in faction_row["hulls"])]
    notes = [note for row in rows for ship in row["hulls"] if ship["state"] == FIELDED for note in ship["notes"]]
    verdict = NOT_RUN if not hulls or not rows else FAIL if undefined or nowhere else UNKNOWN if notes or left else PASS
    return {"verdict": verdict, "claim": "PREDICTED", "factions": rows, "undefined_role_entries": sorted(set(undefined)), "hulls_no_faction_fields": nowhere,
            "set_aside": aside, "left_out": left}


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
    lines += [f"  set aside: {ship['hull']}, {ship['why']}" for ship in result["set_aside"]]
    lines += [f"  left out: {text}" for text in result["left_out"]]
    if not result["factions"]:
        lines.append("  nothing to check: the carrier has no ship or no faction file")
    return "\n".join(lines)
