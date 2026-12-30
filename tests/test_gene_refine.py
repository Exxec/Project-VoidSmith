"""Refining a fit made for a gene: what may change, what never does, and that the vents a gun needs are counted."""
from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from starsector_variant_generator.core.models import Hull, Hullmod, ScanResult, Variant, Weapon
from starsector_variant_generator.core.registry import Registry
from starsector_variant_generator.generation.gene_refine import Refined, refine
from starsector_variant_generator.generation.refit import improve_quality
from starsector_variant_generator.parsers.entities import variant_from_file
from starsector_variant_generator.scoring.candidate_score import score_candidate
from starsector_variant_generator.validation.legality import LegalityResult, validate_variant
from tests.test_gene_variants import HULLS, HostCase, manifest

SOURCE = Path("fixture")
VENTS_COUNT, BARE_HULL = "baseline_0.15", "baseline_0.14"


def gun(name: str, points: int, flux: float = 0.0, reach: float = 500) -> Weapon:
    return Weapon(name, name, "core", SOURCE, size="SMALL", mount_type="BALLISTIC", ordnance_points=points, range=reach, flux_per_second=flux)


class RefineTests(unittest.TestCase):
    def setUp(self) -> None:
        mounts = tuple({"id": name, "type": "BALLISTIC", "size": "SMALL"} for name in "ABCD")
        self.hull = Hull("h", "Hull", "core", SOURCE, hull_size="FRIGATE", ordnance_points=40, flux_dissipation=100.0, raw={"armor rating": 300}, weapon_mounts=mounts)
        weapons = [gun("cheap", 1), gun("fair", 6, 20), gun("hungry", 6, 900), gun("secret", 9), gun("far", 9, reach=1500)]
        armor = Hullmod("heavyarmor", "Heavy Armor", "core", SOURCE, op_cost_by_hull_size={"FRIGATE": 1})
        self.registry = Registry.from_scan(ScanResult(hulls=[self.hull], weapons=weapons, hullmods=[armor]))

    def fit(self, vents: int | None = None, **weapons: str) -> Variant:
        return Variant("v", "V", "generated", SOURCE, hull_id="h", weapons_by_mount=weapons, flux_vents=vents)

    def refined(self, variant: Variant, known: set[str], *, hullmods: tuple[str, ...] = (), gene: str | None = None, changes: int = 10, heuristics: str = VENTS_COUNT) -> Refined:
        found = refine(variant, self.registry, "LINE_BRAWLER", weapons=known, hullmods=set(hullmods), gene_weapon=gene, heuristic_set=heuristics, faction=None, max_changes=changes)
        self.assertIs(LegalityResult.LEGAL, validate_variant(found.variant, self.registry).result)
        return found

    def test_only_known_equipment_is_used_and_the_gene_stays(self) -> None:
        found = self.refined(self.fit(A="cheap", B="cheap"), {"cheap", "fair"}, gene=None)
        self.assertEqual({"fair"}, set(found.variant.weapons_by_mount.values()))
        self.assertEqual((), found.variant.hullmods)
        self.assertEqual(("heavyarmor",), self.refined(self.fit(A="cheap"), {"cheap"}, hullmods=("heavyarmor",)).variant.hullmods)
        kept = self.refined(self.fit(A="cheap", B="fair"), {"cheap", "fair"}, gene="cheap").variant.weapons_by_mount
        self.assertEqual("cheap", kept["A"])
        self.assertGreater(found.score or 0.0, found.start_score or 0.0)

    def test_empty_slots_are_filled_and_the_points_left_are_spent_again(self) -> None:
        found = self.refined(self.fit(vents=2, A="fair"), {"fair"})
        self.assertEqual(set("ABCD"), set(found.variant.weapons_by_mount))
        self.assertEqual(10, found.variant.flux_capacitors)  # 16 points left, and a frigate takes 10
        self.assertIn("B: empty -> fair", found.changes)

    def test_the_same_gun_is_swapped_in_all_its_slots_at_once(self) -> None:
        four = self.fit(A="cheap", B="cheap", C="cheap", D="cheap")  # one far gun among near ones scores lower, four together higher
        self.assertEqual(("A+B+C+D: cheap -> far",), self.refined(four, {"far"}).changes)
        without = improve_quality(self.fit(A="cheap", B="cheap"), self.registry, "BALANCED_IMPROVEMENT", "LINE_BRAWLER", "baseline_0.7")
        self.assertTrue(without.changes)
        self.assertFalse([change for change in without.changes if "+" in change.target_id or change.kind == "WEAPON_ADDED"])  # as before

    def test_a_gun_that_floods_the_ship_loses_to_one_it_can_feed(self) -> None:
        self.assertEqual({"fair"}, set(self.refined(self.fit(A="cheap"), {"fair", "hungry"}).variant.weapons_by_mount.values()))

    def test_the_budget_holds_and_says_so(self) -> None:
        fit = self.fit(A="cheap")
        none = self.refined(fit, {"fair"}, changes=0)
        self.assertEqual((fit, (), none.start_score), (none.variant, none.changes, none.score))
        one = self.refined(fit, {"fair"}, changes=1)
        self.assertEqual((1, True), (len(one.changes), one.stopped_at_limit))
        self.assertFalse(self.refined(fit, {"fair"}).stopped_at_limit)

    def test_a_budget_that_is_just_enough_did_not_stop_the_search(self) -> None:
        fit = self.fit(A="fair", B="fair", C="fair", D="cheap")
        found = self.refined(fit, {"fair"}, changes=1)
        self.assertEqual((("D: cheap -> fair",), False), (found.changes, found.stopped_at_limit))

    def test_a_gun_of_unknown_flux_does_not_win_by_leaving_flux_out(self) -> None:
        unknown = Weapon("unknown", "unknown", "core", SOURCE, size="SMALL", mount_type="BALLISTIC", ordnance_points=20, range=500)
        registry = Registry.from_scan(ScanResult(hulls=[self.hull], weapons=[*self.registry.weapons.by_id.values(), unknown]))
        found = refine(self.fit(A="hungry"), registry, "LINE_BRAWLER", weapons={"unknown"}, hullmods=set(), heuristic_set=VENTS_COUNT, faction=None, max_changes=5)
        self.assertEqual({"hungry"}, set(found.variant.weapons_by_mount.values()))

    def test_a_built_in_hull_mod_is_not_added_again(self) -> None:
        hull = replace(self.hull, built_in_hullmods=("heavyarmor",))
        registry = Registry.from_scan(ScanResult(hulls=[hull], weapons=list(self.registry.weapons.by_id.values()), hullmods=list(self.registry.hullmods.by_id.values())))
        found = refine(self.fit(A="cheap"), registry, "LINE_BRAWLER", weapons={"cheap"}, hullmods={"heavyarmor"}, heuristic_set=VENTS_COUNT, faction=None, max_changes=5)
        self.assertEqual((), found.variant.hullmods)

    def test_a_variant_whose_hull_mods_are_null_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "v.variant"
            path.write_text('{"variantId": "v", "hullId": "h", "hullMods": null, "wings": null}', encoding="utf-8")
            read = variant_from_file(path, "core")
        self.assertEqual(((), ()), (read.hullmods, read.fighter_wings))

    def test_a_fit_nothing_improves_is_returned_as_it_was(self) -> None:
        fit = self.fit(A="fair", B="fair", C="fair", D="fair")
        found = self.refined(fit, {"fair", "cheap"})
        self.assertEqual((fit, (), found.start_score), (found.variant, found.changes, found.score))

    def test_vents_count_only_under_the_new_set(self) -> None:
        scores = {(name, vents): score_candidate(self.fit(vents=vents, A="hungry"), self.registry, "LINE_BRAWLER", name).components["flux_sustainability"]
                  for name in (BARE_HULL, VENTS_COUNT) for vents in (None, 10)}
        self.assertEqual(scores[BARE_HULL, None], scores[BARE_HULL, 10])
        self.assertEqual(scores[BARE_HULL, None], scores[VENTS_COUNT, None])
        self.assertAlmostEqual(2 * scores[VENTS_COUNT, None], scores[VENTS_COUNT, 10], delta=0.1)  # 100 from the hull, 100 from ten vents


class RankingTests(HostCase):
    def test_the_report_ranks_the_fits_and_keeps_the_score_before(self) -> None:
        self.write("data/hulls/ship_data.csv", HULLS.replace("FRIGATE,2,", "FRIGATE,90,"))  # two hulls, so scores that differ
        self.faction(knownWeapons={"weapons": ["fixture_gun", "graft_gun"]})
        self.assertEqual(0, self.run_command("gene-variants", manifest("weapon:graft_gun")))

        result = json.loads((self.folder / "legal-variants.json").read_text(encoding="utf-8"))
        self.assertEqual(VENTS_COUNT, result["heuristic_set"])
        rows = result["rows"][0]["variants"]
        self.assertEqual(list(range(1, len(rows) + 1)), [row["rank"] for row in rows])
        self.assertGreater(len({row["predicted_score"] for row in rows}), 1)
        self.assertEqual(sorted((row["predicted_score"] for row in rows), reverse=True), [row["predicted_score"] for row in rows])
        self.assertTrue(all(row["predicted_score"] >= row["refined"]["score_before"] for row in rows))
        self.assertIn(f"1. {rows[0]['variant']}: predicted", self.said.getvalue())
        self.assertEqual(0, self.run_command("gene-variants", manifest("hull:graft_ship"), "--max-changes", "0"))
        rows = json.loads((self.folder / "legal-variants.json").read_text(encoding="utf-8"))["rows"][0]["variants"]
        self.assertEqual({0}, {len(row["refined"]["changes"]) for row in rows})
        with self.assertRaises(SystemExit):
            self.run_command("gene-variants", manifest("hull:graft_ship"), "--max-changes", "21")
