"""Legal variants and a faction-knowledge proposal for a gene BridgeForge inserted in a host mod (phase 58; BridgeForge 94.G5).

Input: the gene's manifest (`core/gene_manifest.py`) and a scan of the game plus the host mod. For each faction the host has a file for,
fits are generated from what that faction knows (ids and tags, over every source of the faction) plus the gene itself. A fit counts only
when it carries the gene and validation, run again on the file as written, calls it LEGAL. Each fit is refined within a budget
(`gene_refine`) and the fits are ranked by their predicted score. Static evidence only: PREDICTED, never played.
Nothing here changes the host, a faction file or a knowledge pack; the proposal is a document for a person.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from starsector_variant_generator.analysis.build_archetypes import infer_build_archetypes, profile_id_for_build
from starsector_variant_generator.core.models import Entity, Faction, Hull, Hullmod, ScanResult, Variant
from starsector_variant_generator.core.mount_compatibility import MOUNT_TYPE_COMPATIBILITY
from starsector_variant_generator.core.registry import EntityIndex, Registry, merged_list
from starsector_variant_generator.generation.candidate import (
    CandidateResult,
    generate_build_archetype_candidates,
    generate_candidate_alternatives,
)
from starsector_variant_generator.generation.gene_refine import refine
from starsector_variant_generator.output.writer import write_variant
from starsector_variant_generator.parsers.entities import variant_from_file
from starsector_variant_generator.validation.legality import LegalityResult, validate_variant

LEGAL, NONE_LEGAL, NOT_DETERMINABLE, NO_CARRIER, UNARMED = "LEGAL", "NONE_LEGAL", "NOT_DETERMINABLE", "NO_CARRIER", "UNARMED"
PASS, FAIL, UNKNOWN, NOT_RUN = "PASS", "FAIL", "UNKNOWN", "NOT_RUN"
HULL_MOD_LIMIT = "whether a hull mod's own script accepts the ship: the game decides that by running the script"
_SIZES = {"SMALL": 1, "MEDIUM": 2, "LARGE": 3}


@dataclass(frozen=True)
class _Kind:
    """Where a kind of gene is found in a scan, in a faction file and in a knowledge pack."""

    entities: str
    known: str
    priority: str
    key: str
    pack_kind: str
    hash_kind: str


KINDS = {
    "hull": _Kind("hulls", "knownShips", "priorityShips", "hulls", "hulls", "hull"),
    "weapon": _Kind("weapons", "knownWeapons", "priorityWeapons", "weapons", "weapons", "weapon"),
    "wing": _Kind("fighters", "knownFighters", "priorityFighters", "fighters", "fighters", "fighter"),
    "hullmod": _Kind("hullmods", "knownHullMods", "priorityHullMods", "hullMods", "hullmods", "hullmod"),
}


@dataclass(frozen=True)
class Gene:
    kind: str
    id: str


@dataclass(frozen=True)
class Limits:
    per_hull: int = 3
    hulls: int = 5
    changes: int = 10


def _under(entity: Entity, root: Path) -> bool:
    try:
        return entity.source_path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def _items(value: object) -> list[str]:
    items: Iterable[object] = value.split(",") if isinstance(value, str) else value if isinstance(value, list) else ()
    return [str(item).strip() for item in items if str(item).strip()]


def _tags(value: object) -> set[str]:
    return set(_items(value))


def _entity_tags(entity: Entity) -> set[str]:
    """The CSV column `tags`, or a skin file's own list (its base hull's tags are not taken over)."""
    skin = entity.raw.get("skin_data")
    return _tags(entity.raw.get("tags")) | (_tags(skin.get("tags")) if isinstance(skin, dict) else set())


def _sources(registry: Registry, faction_id: str) -> list[Faction]:
    known = registry.factions
    return [known.by_id[faction_id]] if faction_id in known.by_id else list(known.duplicates.get(faction_id, []))


def _listed(sources: list[Faction], field: str, key: str) -> tuple[set[str], set[str]]:
    """The ids and the tags a list of the faction names, over all its files, merged as the game merges them."""
    values = [source.raw.get(field) for source in sources]
    ids = [_items(value.get(key) if isinstance(value, dict) else value) for value in values]
    return set(merged_list(ids)), set(merged_list([_items(value.get("tags")) for value in values if isinstance(value, dict)]))


def known_ids(registry: Registry, faction_id: str, kind: str) -> set[str]:
    """What the faction knows of a kind: by id, or by a tag the entity has."""
    spec = KINDS[kind]
    ids, tags = _listed(_sources(registry, faction_id), spec.known, spec.key)
    index: EntityIndex[Any] = getattr(registry, spec.entities)
    return {entity.id for entity in index.by_id.values() if entity.id in ids or tags & _entity_tags(entity)}


def host_errors(scan: ScanResult, host: Path) -> list[str]:
    """The host's files that gave nothing (unreadable, or a skin without its hull): no row shows them, so the rest is no pass."""
    roots = [root + os.sep for root in {str(host), *(str(mod.path) for mod in scan.mods if mod.path.resolve() == host)}]
    return sorted(f"not read: {message}" for message in {*scan.errors, *scan.warnings} if any(root in message for root in roots))


def host_factions(scan: ScanResult, host: Path) -> list[str]:
    return sorted({faction.id for faction in scan.factions if _under(faction, host)})


def _fitting_mounts(hull: Hull, registry: Registry, weapon_id: str) -> list[str]:
    """The mounts the weapon fits, those of its own size first."""
    weapon = registry.weapons.by_id[weapon_id]
    size = _SIZES.get((weapon.size or "").upper(), 0)
    found = []
    for mount in hull.weapon_mounts:
        mount_id, mount_size = str(mount.get("id") or ""), _SIZES.get(str(mount.get("size", "")).upper(), 0)
        takes = MOUNT_TYPE_COMPATIBILITY.get(str(mount.get("type", "")).upper(), frozenset())
        if mount_id and mount_id not in hull.built_in_weapons and 0 < size <= mount_size and (weapon.mount_type or "").upper() in takes:
            found.append((mount_size, mount_id))
    return [mount_id for _size, mount_id in sorted(found)]


def _hulls_for(gene: Gene, registry: Registry, faction_id: str, host: Path) -> list[Hull]:
    """The hulls that can carry the gene: its own hull, or those the faction knows, the host's own first."""
    if gene.kind == "hull":
        return [registry.hulls.by_id[gene.id]]
    # A hull without a .ship file has no known slots, so nothing can be said about a fit on it.
    can: dict[str, Callable[[Hull], bool]] = {
        "weapon": lambda hull: bool(_fitting_mounts(hull, registry, gene.id)),
        "wing": lambda hull: bool(hull.fighter_bays),
        "hullmod": lambda hull: (hull.hull_size or "") in registry.hullmods.by_id[gene.id].op_cost_by_hull_size and gene.id not in hull.built_in_hullmods,
    }
    known = known_ids(registry, faction_id, "hull")
    hulls = [hull for hull in registry.hulls.by_id.values() if hull.id in known and hull.raw.get("ship_data") and can[gene.kind](hull)]
    return sorted(hulls, key=lambda hull: (not _under(hull, host), hull.id))


def carries(gene: Gene, variant: Variant) -> bool:
    held = {"hull": (variant.hull_id,), "weapon": variant.weapons_by_mount.values(), "wing": variant.fighter_wings, "hullmod": variant.hullmods}
    return gene.id in held[gene.kind]


def _gene_cost(gene: Gene, hull: Hull, registry: Registry) -> int:
    if gene.kind == "weapon":
        return registry.weapons.by_id[gene.id].ordnance_points or 0
    if gene.kind == "wing":
        return registry.fighters.by_id[gene.id].op_cost or 0
    return registry.hullmods.by_id[gene.id].op_cost_by_hull_size.get(hull.hull_size or "", 0)


def _allowances(gene: Gene, hull: Hull, registry: Registry, faction_id: str) -> Iterator[dict[str, set[str]]]:
    """What a fit may use: all the faction knows plus the gene; then weapons that leave points for it, in fewer and fewer mounts; then
    the gene alone.

    The generator arms the hull first, so with everything allowed a dear weapon can leave no points for the gene. "No fit" may be said
    only when the gene does not fit even by itself.
    """
    alone: dict[str, set[str]] = {kind: ({gene.id} if gene.kind == kind else set()) for kind in ("weapon", "wing", "hullmod")}
    yield {kind: known_ids(registry, faction_id, kind) | own for kind, own in alone.items()}
    if gene.kind == "hull":
        return
    room = (hull.ordnance_points or 0) - _gene_cost(gene, hull, registry)
    lean = {**alone, "weapon": alone["weapon"] | {weapon for weapon in known_ids(registry, faction_id, "weapon")
                                                  if (registry.weapons.by_id[weapon].ordnance_points or 0) <= room}}
    mounts = [str(mount["id"]) for mount in hull.weapon_mounts if mount.get("id") and mount["id"] not in hull.built_in_weapons]
    fits = [mount for mount in mounts if any(mount in _fitting_mounts(hull, registry, weapon) for weapon in sorted(lean["weapon"]))]
    keep = len(fits)
    while keep:
        yield {**lean, "empty_mounts": set(fits[keep:])}
        keep //= 2
    yield alone


def _fits(gene: Gene, hull: Hull, registry: Registry, faction_id: str, heuristic_set: str, limits: Limits) -> list[tuple[str, CandidateResult]]:
    """(profile, fit) pairs that carry the gene, built from what the faction knows plus the gene."""
    for allowed in _allowances(gene, hull, registry, faction_id):
        found = _fits_within(allowed, gene, hull, registry, heuristic_set, limits)
        if found:
            return found
    return []


def _fits_within(allowed: dict[str, set[str]], gene: Gene, hull: Hull, registry: Registry, heuristic_set: str, limits: Limits) -> list[tuple[str, CandidateResult]]:
    options: dict[str, Any] = {f"allowed_{kind}_ids": allowed[kind] for kind in ("weapon", "wing", "hullmod")}
    empty = allowed.get("empty_mounts", set())
    if gene.kind in ("wing", "hullmod"):
        options[f"preferred_{gene.kind}_ids"] = {gene.id}
    locks: list[dict[str, str] | None] = [{mount: gene.id} for mount in _fitting_mounts(hull, registry, gene.id)] if gene.kind == "weapon" else [None]
    for lock in locks:
        options["empty_mount_ids"] = empty - set(lock or ())
        made = [(item.profile_id, item.candidate) for item in generate_build_archetype_candidates(
            hull.id, registry, heuristic_set, max_candidates=limits.per_hull, locked_weapons_by_mount=lock, **options)]
        if not made:  # no build path is supported by this hull's data: the plain profile still gives a fit to judge
            made = [("LINE_BRAWLER", fit) for fit in generate_candidate_alternatives(
                hull.id, "LINE_BRAWLER", registry, max_candidates=limits.per_hull, heuristic_set=heuristic_set, locked_weapons_by_mount=lock, **options)]
        carrying = [(profile, fit) for profile, fit in made if carries(gene, fit.variant)]
        if carrying:
            return carrying
    return []


def _unarmed(hull: Hull, variant: Variant) -> bool:
    """A hull with slots for weapons and a fit with none: legal, but the faction's lists gave it nothing to fight with."""
    slots = [mount for mount in hull.weapon_mounts if str(mount.get("type", "")).upper() in MOUNT_TYPE_COMPATIBILITY and mount.get("id") not in hull.built_in_weapons]
    return bool(slots) and not variant.weapons_by_mount


def _variant_id(gene: Gene, faction_id: str, variant: Variant) -> str:
    """An id that is safe as a file name and different for every gene, faction and fit, however alike their ids are."""
    what = [gene.kind, gene.id, faction_id, variant.id, sorted(variant.weapons_by_mount.items()), variant.hullmods, variant.fighter_wings,
            variant.flux_vents, variant.flux_capacitors]
    plain = re.sub(r"[^A-Za-z0-9_-]", "_", f"{variant.id}_{faction_id}")
    return f"{plain[:100]}_{hashlib.sha256(json.dumps(what).encode()).hexdigest()[:8]}"


def _write_checked(variant: Variant, registry: Registry, folder: Path) -> Path:
    """Write the fit, read it back and validate what the file says."""
    path = write_variant(variant, registry, folder)
    read = variant_from_file(path, "generated")
    same = (read.hull_id, read.weapons_by_mount, read.hullmods, read.fighter_wings) == (
        variant.hull_id, variant.weapons_by_mount, variant.hullmods, variant.fighter_wings)
    if not same or validate_variant(read, registry).result is not LegalityResult.LEGAL:
        raise ValueError(f"{path} does not read back as the legal fit that was written")
    return path


def _faction_row(gene: Gene, faction_id: str, registry: Registry, host: Path, folder: Path, heuristic_set: str, limits: Limits) -> dict[str, Any]:
    hulls = _hulls_for(gene, registry, faction_id, host)
    tried = hulls[:limits.hulls]
    faction = registry.resolve_faction(faction_id)
    known = {kind: known_ids(registry, faction_id, kind) | ({gene.id} if gene.kind == kind else set()) for kind in ("weapon", "hullmod")}
    made: dict[tuple[Any, ...], tuple[Variant, dict[str, Any]]] = {}  # two builds, or two fits refined, can end as the same fit
    with_legal: list[str] = []
    reasons: list[str] = []
    unclear = unarmed = False
    for hull in tried:
        fits = _fits(gene, hull, registry, faction_id, heuristic_set, limits)
        if not fits:
            reasons.append(f"{hull.id}: no fit with {gene.kind}:{gene.id} within its ordnance points and slots")
        for profile, fit in fits:
            variant = fit.variant
            verdict = validate_variant(variant, registry)
            if verdict.result is not LegalityResult.LEGAL:
                unclear |= verdict.result is LegalityResult.NOT_DETERMINABLE
                reasons += [f"{variant.id}: {finding.code} {finding.message}" for finding in (*verdict.failures, *verdict.uncertainties)]
                continue
            if _unarmed(hull, variant):
                unarmed = True
                reasons.append(f"{hull.id}: no fit was found with a weapon the faction knows, only an unarmed one")
                continue
            better = refine(variant, registry, profile, weapons=known["weapon"], hullmods=known["hullmod"], gene_weapon=gene.id if gene.kind == "weapon" else None,
                            heuristic_set=heuristic_set, faction=faction, max_changes=limits.changes)
            variant = replace(better.variant, id=_variant_id(gene, faction_id, better.variant))
            row = {"variant": variant.id, "hull": hull.id, "profile": profile, "legality": LEGAL, "predicted_score": better.score,
                   "refined": {"score_before": better.start_score, "changes": list(better.changes), "stopped_at_limit": better.stopped_at_limit}}
            fitted = (hull.id, *sorted(variant.weapons_by_mount.items()), tuple(sorted(variant.hullmods)), variant.fighter_wings, variant.flux_vents, variant.flux_capacitors)
            if fitted not in made or (better.score or 0.0) > (made[fitted][1]["predicted_score"] or 0.0):
                made[fitted] = variant, row
            if hull.id not in with_legal:
                with_legal.append(hull.id)
    variants = []
    for rank, (variant, row) in enumerate(sorted(made.values(), key=lambda pair: (-(pair[1]["predicted_score"] or 0.0), pair[0].id)), 1):
        path = _write_checked(variant, registry, folder)
        variants.append({"rank": rank, **row, "file": path.relative_to(folder.parents[1]).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    outcome = LEGAL if variants else NO_CARRIER if not tried else NOT_DETERMINABLE if unclear else UNARMED if unarmed else NONE_LEGAL
    if not tried:
        reasons.append(f"the faction knows no hull that can carry {gene.kind}:{gene.id}")
    return {"faction": faction_id, "outcome": outcome, "hulls_tried": [hull.id for hull in tried], "hulls_with_a_legal_fit": with_legal,
            "hulls_not_tried": len(hulls) - len(tried), "variants": variants, "reasons": sorted(set(reasons))}


def verdict_of(rows: list[dict[str, Any]]) -> str:
    outcomes = {row["outcome"] for row in rows}
    if not outcomes:
        return NOT_RUN
    if NONE_LEGAL in outcomes:
        return FAIL
    return PASS if LEGAL in outcomes and not outcomes & {NOT_DETERMINABLE, UNARMED, NO_CARRIER} else UNKNOWN


def why_not(kind: str, entity: Entity, registry: Registry, host: Path) -> str:
    """Why no fit can be judged for an entity that was found, or nothing."""
    if not _under(entity, host):
        return "the host does not hold it; the one found is another source's"
    if isinstance(entity, Variant):
        entity = registry.hulls.by_id.get(entity.hull_id or "") or entity
    if isinstance(entity, Hull) and not entity.raw.get("ship_data"):
        return "its hull has no .ship file that was read, so its slots are not known"
    if isinstance(entity, Hullmod) and (entity.hidden or entity.built_in_only):
        return "a hidden or built-in-only hull mod is never fitted to a variant by a player"
    return ""


def genes_of(manifest: dict[str, Any], registry: Registry, host: Path) -> tuple[list[Gene], list[str]]:
    """The genes a fit can be made for, and why any other anchor is left out. A variant stands for the hull it is of."""
    genes: list[Gene] = []
    left: list[str] = []
    for anchor in manifest["anchors"]:
        kind, _colon, entity_id = str(anchor).partition(":")
        index = registry.variants if kind == "variant" else getattr(registry, KINDS[kind].entities) if kind in KINDS else None
        entity = index.by_id.get(entity_id) if index else None
        why = why_not(kind, entity, registry, host) if entity else ""
        if why:
            left.append(f"{anchor}: {why}")
            continue
        if kind == "variant" and entity_id in registry.variants.by_id:
            kind, entity_id = "hull", registry.variants.by_id[entity_id].hull_id or ""
        if kind not in KINDS and kind != "variant":
            left.append(f"{anchor}: VoidSmith makes no variants for a gene of this kind")
        elif kind == "variant" or entity_id not in getattr(registry, KINDS[kind].entities).by_id:
            left.append(f"{anchor}: not found, or defined more than once, in the game and the host")
        elif Gene(kind, entity_id) not in genes:
            genes.append(Gene(kind, entity_id))
    return genes, left


def generate(manifest: dict[str, Any], scan: ScanResult, registry: Registry, host: Path, folder: Path, *, factions: list[str] | None = None,
             heuristic_set: str, limits: Limits | None = None) -> dict[str, Any]:
    """The rows of every (gene, faction) pair and the verdict over them; writes the legal variants to `folder`/data/variants."""
    genes, left = genes_of(manifest, registry, host)
    left += host_errors(scan, host)
    wanted = factions if factions else host_factions(scan, host)
    missing = [faction for faction in wanted if not _sources(registry, faction)]
    if missing:
        raise ValueError(f"no such faction in the game or the host: {', '.join(missing)}")
    if not wanted:
        left.append("the host has no faction file; name a faction with --faction-id")
    rows = [{"gene": f"{gene.kind}:{gene.id}", **_faction_row(gene, faction, registry, host, folder / "data" / "variants", heuristic_set, limits or Limits())}
            for gene in genes for faction in wanted]
    verdict = verdict_of(rows)
    return {"verdict": UNKNOWN if left and verdict == PASS else verdict, "claim": "PREDICTED", "not_checked": [HULL_MOD_LIMIT], "rows": rows, "left_out": left}


def _list_state(registry: Registry, gene: Gene, faction_id: str, field: str) -> bool:
    spec = KINDS[gene.kind]
    ids, tags = _listed(_sources(registry, faction_id), field, spec.key)
    return gene.id in ids or bool(tags & _entity_tags(getattr(registry, spec.entities).by_id[gene.id]))


def _pack(gene: Gene, row: dict[str, Any], registry: Registry, host_id: str, host_version: str | None, heuristic_set: str, today: str) -> dict[str, Any]:
    spec = KINDS[gene.kind]
    share = round(len(row["hulls_with_a_legal_fit"]) / len(row["hulls_tried"]), 3)
    entities = {f"{spec.hash_kind}:{gene.id}": getattr(registry, spec.entities).by_id[gene.id], f"faction:{row['faction']}": registry.factions.by_id.get(row["faction"])}
    pack: dict[str, Any] = {
        "manifest": {"schema_version": "1.0", "pack_version": "0.1.0", "target_faction_id": row["faction"], "target_mod_id": host_id,
                     "target_mod_version": host_version, "source_hashes": {key: entity.source_hash for key, entity in entities.items() if entity and entity.source_hash},
                     "authored_date": today, "authorship_method": "TOOL_PROPOSED"},
        "faction": {"traits": []},
        "approved_equipment": [{"id": gene.id, "kind": spec.pack_kind, "basis": ["MECHANICAL_ANALYSIS"], "confidence": share,
                                "notes": f"confidence is the share of tried hulls with a legal fit: {len(row['hulls_with_a_legal_fit'])} of {len(row['hulls_tried'])}"}],
    }
    if gene.kind == "hull":
        builds = [build for build in infer_build_archetypes(registry.hulls.by_id[gene.id], registry, heuristic_set) if build.maturity == "VIABLE"]
        if builds:
            pack["hull_archetypes"] = [{"hull_id": gene.id, "preferred_roles": list(dict.fromkeys(profile_id_for_build(build.build_id) for build in builds)),
                                        "basis": ["MECHANICAL_ANALYSIS"], "confidence": round(builds[0].compatibility, 3)}]
    return pack


def propose_knowledge(result: dict[str, Any], registry: Registry, *, host_id: str, host_version: str | None, heuristic_set: str, today: str) -> list[dict[str, Any]]:
    """For each faction with a legal fit: what its lists would need, and a knowledge pack a person may copy out and approve."""
    proposals = []
    for row in result["rows"]:
        if row["outcome"] != LEGAL:
            continue
        gene = Gene(*row["gene"].split(":", 1))
        spec = KINDS[gene.kind]
        known, priority = _list_state(registry, gene, row["faction"], spec.known), _list_state(registry, gene, row["faction"], spec.priority)
        proposals.append({
            "status": "PROPOSED", "gene": row["gene"], "faction": row["faction"],
            "known_list": {"list": spec.known, "key": spec.key, "id": gene.id, "state": "ALREADY_LISTED" if known else "PROPOSED"},
            "priority_list": {"list": spec.priority, "key": spec.key, "id": gene.id, "state": "ALREADY_LISTED" if priority else "NOT_PROPOSED",
                              "why": "" if priority else "it makes the faction field this before its other equipment: a design choice for a person"},
            "pack": _pack(gene, row, registry, host_id, host_version, heuristic_set, today),
        })
    return proposals
