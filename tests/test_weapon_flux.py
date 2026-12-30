"""Flux per second of a weapon, worked out as the game does. The rows are made up; the rule is the game's (core/weapon_flux.py)."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from starsector_variant_generator.core.scanner import Scanner
from starsector_variant_generator.core.weapon_flux import derived_flux_per_second
from starsector_variant_generator.parsers.entities import weapon_spec_fields

FIXTURES = Path(__file__).parent / "fixtures"


def flux(spec: dict[str, str], **cells: str) -> float | None:
    names = {"shot": "energy/shot", "second": "energy/second", "up": "chargeup", "down": "chargedown", "burst": "burst size", "delay": "burst delay", "ammo": "ammo", "regrown": "ammo/sec"}
    return derived_flux_per_second({names[key]: value for key, value in cells.items()}, spec)


SHOTS, BEAM = {"specClass": "projectile", "barrelMode": "ALTERNATING", "barrels": "4"}, {"specClass": "beam"}


class FluxTests(unittest.TestCase):
    def test_a_weapon_that_fires_shots(self) -> None:
        self.assertEqual(80.0, flux(SHOTS, shot="40", down="0.5"))
        self.assertEqual(100.0, flux(SHOTS, shot="50", burst="4", delay="0.5", up="0.25", down="0.25"))
        self.assertEqual(150.0, flux(SHOTS, shot="100", second="100", up="1", down="1", burst="2", delay="0"))

    def test_barrels_count_when_they_fire_together(self) -> None:
        self.assertEqual((160.0, 80.0, 40.0), tuple(flux({**SHOTS, "barrelMode": mode}, shot="40", down="1") for mode in ("LINKED", "DUAL", "ALTERNATING_BURST")))

    def test_a_blank_cost_is_none_at_all_as_for_missiles(self) -> None:
        self.assertEqual(0.0, flux(SHOTS, down="5"))
        self.assertEqual(0.0, flux(SHOTS, shot="0"))

    def test_beams(self) -> None:
        self.assertEqual(75.0, flux(BEAM, second="75", up="0.5", down="0.5"))
        self.assertEqual(50.0, flux(BEAM, second="100", up="1", burst="2", down="1", delay="2"))

    def test_ammunition_that_grows_back_slower_than_it_is_fired_sets_the_rate(self) -> None:
        self.assertEqual(100.0, flux(SHOTS, shot="50", down="0.1", ammo="30", regrown="2"))
        self.assertEqual(500.0, flux(SHOTS, shot="50", down="0.1", ammo="30", regrown="99"))
        self.assertEqual(500.0, flux(SHOTS, shot="50", down="0.1", ammo="30"))  # never grows back: the rate until it is gone
        self.assertEqual(500.0, flux(SHOTS, shot="50", down="0.1", regrown="2"))  # no ammunition at all
        self.assertEqual(75.0, flux(BEAM, second="100", up="1", burst="2", down="1", ammo="3", regrown="0.25"))

    def test_what_the_files_do_not_settle_is_not_guessed(self) -> None:
        self.assertIsNone(flux({}, shot="40", down="1"))  # no .wpn: not known what it is
        self.assertIsNone(flux(SHOTS, shot="40"))  # no time between shots
        self.assertIsNone(flux(SHOTS, shot="forty", down="1"))
        self.assertIsNone(flux(SHOTS, shot="nan", down="1"))
        self.assertIsNone(flux({**SHOTS, "barrelMode": "LINKED", "barrels": "x"}, shot="40", down="1"))

    def test_the_scanner_joins_the_two_files(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            game, mod = Path(tmp) / "game", Path(tmp) / "mod"
            shutil.copytree(FIXTURES / "vanilla_mod", game)
            (mod / "data" / "weapons").mkdir(parents=True)
            (mod / "mod_info.json").write_text(json.dumps({"id": "m", "name": "M", "version": "1"}), encoding="utf-8")
            (mod / "data" / "weapons" / "weapon_data.csv").write_text(
                "id,name,OPs,energy/shot,energy/second,chargedown,burst size\ntwin,T,5,40,,1,\nodd,O,5,40,7,1,\n", encoding="utf-8")
            twin = mod / "data" / "weapons" / "twin.wpn"
            twin.write_text('{"id":"twin","specClass":"projectile","type":"BALLISTIC","size":"SMALL",\n#"barrelMode":"DUAL",\n"barrelMode":"LINKED","turretOffsets":[1, 2,\n 3, 4],"x":SOME_CONSTANT}', encoding="utf-8")
            self.assertEqual("2", weapon_spec_fields(twin)["barrels"])
            found = {weapon.id: weapon.flux_per_second for weapon in Scanner(game, extra_mod_paths=(mod,)).scan().weapons}
        self.assertEqual((80.0, 7.0), (found["twin"], found["odd"]))  # without a .wpn the file's own figure stays


if __name__ == "__main__":
    unittest.main()
