"""A second pass over a fit made for a gene: single changes that raise its predicted score, within a budget (BridgeForge 110.1).

The search is `refit.improve_quality`'s: one change at a time (a gun in one slot, or in every slot that holds the same gun), each
candidate validated LEGAL before it is scored. Added here: only equipment the faction knows (or the gene itself), the gene never leaves
the fit, an empty slot may be filled, and after every change the points left go to vents and capacitors again, so a dearer gun is judged
with the vents it costs. A PREDICTED score, never a battle.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from starsector_variant_generator.core.models import Faction, Variant
from starsector_variant_generator.core.registry import Registry
from starsector_variant_generator.generation.refit import QualityLimits, improve_quality, total_op
from starsector_variant_generator.generation.vent_cap import allocate_vents_and_capacitors
from starsector_variant_generator.scoring.candidate_score import score_candidate

FLUX_MODE = "BALANCED"


@dataclass(frozen=True)
class Refined:
    variant: Variant
    start_score: float | None
    score: float | None
    changes: tuple[str, ...]
    stopped_at_limit: bool


def with_flux_units(registry: Registry, heuristic_set: str) -> Callable[[Variant], Variant]:
    """A function that spends what a fit leaves of its hull's ordnance points on vents and capacitors, in place of those it has."""
    def finish(variant: Variant) -> Variant:
        bare = replace(variant, flux_vents=None, flux_capacitors=None)
        hull = registry.hulls.by_id.get(variant.hull_id or "")
        spent = total_op(bare, hull, registry) if hull else None
        if hull is None or hull.ordnance_points is None or spent is None:
            return bare
        weapons = [registry.weapons.by_id[weapon_id] for weapon_id in bare.weapons_by_mount.values()]
        units = allocate_vents_and_capacitors(hull, weapons, hull.ordnance_points - spent, FLUX_MODE, heuristic_set, hullmod_ids=bare.hullmods, registry=registry)
        return replace(bare, flux_vents=units.vents or None, flux_capacitors=units.capacitors or None)
    return finish


def refine(variant: Variant, registry: Registry, profile_id: str, *, weapons: set[str], hullmods: set[str], gene_weapon: str | None = None,
           heuristic_set: str, faction: Faction | None, max_changes: int) -> Refined:
    """The fit after at most `max_changes` changes, or the fit as it was when none raises its score."""
    start = score_candidate(variant, registry, profile_id, heuristic_set, FLUX_MODE, faction).final_score
    if not max_changes:
        return Refined(variant, start, start, (), False)
    limits = QualityLimits(frozenset(weapons), frozenset(hullmods), max_changes, fill_empty_mounts=True, swap_alike_mounts=True, keep_components=True, finish=with_flux_units(registry, heuristic_set))
    locked = frozenset(mount for mount, weapon in variant.weapons_by_mount.items() if weapon == gene_weapon)
    found = improve_quality(variant, registry, "BALANCED_IMPROVEMENT", profile_id, heuristic_set, locked_mount_ids=locked, flux_mode=FLUX_MODE, faction=faction, limits=limits)
    if not found.changes:
        return Refined(variant, start, start, (), False)
    changes = tuple(f"{change.target_id}: {change.old_value or 'empty'} -> {change.new_value}" if change.kind.startswith("WEAPON") else f"hull mod added: {change.new_value}"
                    for change in found.changes)
    return Refined(found.refitted_variant, start, found.after_score, changes, found.rebuild_recommended)
