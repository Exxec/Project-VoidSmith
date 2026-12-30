"""`gene-variants` on a synthetic host mod: legal variants for its factions, checked as written, and a proposal nobody applied."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from starsector_variant_generator.cli import main as cli_main
from starsector_variant_generator.core import gene_manifest
from starsector_variant_generator.core.knowledge_packs import load_knowledge_pack, resolve_knowledge_pack
from starsector_variant_generator.core.models import Faction, Hull, ScanResult
from starsector_variant_generator.core.registry import Registry
from starsector_variant_generator.core.scanner import name_faction_patches

FIXTURES = Path(__file__).parent / "fixtures"
HULLS = ("id,name,hullSize,ordnancePoints,max flux,flux dissipation,fighter bays,tags\n"
         "graft_ship,Graft Ship,FRIGATE,40,3000,100,1,\n"
         "dear_ship,Dear Ship,FRIGATE,2,3000,100,1,graft_bp\n")
SHIP = {"weaponSlots": [{"id": "WS 001", "type": "BALLISTIC", "size": "MEDIUM", "mount": "TURRET"}, {"id": "WS 002", "type": "ENERGY", "size": "SMALL", "mount": "TURRET"}]}


def manifest(*anchors: str) -> dict:
    kind = anchors[0].partition(":")[0]
    members = [{"what": "file", "path": "data/any.txt", "sha256": "a" * 64}]
    base = json.loads((FIXTURES / "gene-contract" / "fixtures" / "valid-hullmod.json").read_text(encoding="utf-8"))
    return {**base, "kind": kind, "anchors": list(anchors), "members": members, "identity": gene_manifest.identity(kind, members)}


class GeneVariantsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.game, self.host, self.out = self.base / "game", self.base / "host", self.base / "out"
        shutil.copytree(FIXTURES / "vanilla_mod", self.game)
        (self.game / "mods").mkdir()
        self.write("mod_info.json", json.dumps({"id": "host_mod", "name": "Host", "version": "2.0"}))
        self.write("data/hulls/ship_data.csv", HULLS)
        for name in ("graft_ship", "dear_ship"):
            self.write(f"data/hulls/{name}.ship", json.dumps({"hullId": name, **SHIP}))
        self.write("data/weapons/weapon_data.csv", "id,name,size,type,OPs,range,tags\ngraft_gun,Graft Gun,SMALL,ENERGY,6,500,graft_bp\n")
        self.write("data/weapons/graft_gun.wpn", json.dumps({"id": "graft_gun", "type": "ENERGY", "size": "SMALL"}))
        self.write("data/hulls/wing_data.csv", "id,name,role,opCost\ngraft_wing,Graft Wing,INTERCEPTOR,5\n")
        self.write("data/hullmods/hull_mods.csv", "id,name,hidden,builtInOnly,cost_frigate\ngraft_mod,Graft Mod,false,false,3\n")
        self.faction()

    def write(self, relative: str, text: str) -> None:
        path = self.host / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def faction(self, **changes: object) -> None:
        self.write("data/world/factions/grafters.faction", json.dumps({
            "id": "grafters", "displayName": "Grafters", "knownShips": {"tags": ["graft_bp"], "hulls": ["graft_ship"]},
            "knownWeapons": {"weapons": ["fixture_gun"]}, **changes}))

    def run_cli(self, gene: dict, *extra: str) -> tuple[int, dict, dict]:
        path = self.base / "gene.json"
        path.write_text(json.dumps(gene), encoding="utf-8")
        argv = ["voidsmith", "gene-variants", str(path), "--host", str(self.host), "--starsector-path", str(self.game), "--output-dir", str(self.out), *extra]
        self.said = io.StringIO()
        with mock.patch("sys.argv", argv), contextlib.redirect_stdout(self.said), contextlib.redirect_stderr(self.said):
            code = cli_main.main()
        self.folder = self.out / "genes" / f"host_mod-{gene['identity'][:12]}"
        return code, *(json.loads((self.folder / name).read_text(encoding="utf-8")) for name in ("legal-variants.json", "faction-knowledge.json"))

    def written(self, result: dict) -> list[dict]:
        return [json.loads((self.folder / row["file"]).read_text(encoding="utf-8")) for rows in result["rows"] for row in rows["variants"]]

    def test_a_hull_gets_legal_variants_from_what_the_faction_knows_and_the_host_is_untouched(self) -> None:
        before = {path: path.read_bytes() for path in self.host.rglob("*") if path.is_file()}
        code, result, knowledge = self.run_cli(manifest("hull:graft_ship"), "--game-version", "1.0")
        self.assertEqual((0, "PASS", "PREDICTED"), (code, result["verdict"], result["claim"]))
        made = self.written(result)
        self.assertTrue(made)
        for variant in made:
            weapons = {weapon for group in variant["weaponGroups"] for weapon in group["weapons"].values()}
            self.assertEqual({"fixture_gun"}, weapons)  # never the gun this faction does not know
            self.assertTrue(variant["variantId"].endswith("_grafters"))
        for document in (result, knowledge):
            self.assertEqual([], gene_manifest.evidence_problems(document))
            self.assertIn("data/hulls/ship_data.csv", [row["path"] for row in document["inputs"]])
        self.assertEqual(before, {path: path.read_bytes() for path in self.host.rglob("*") if path.is_file()})

    def test_a_weapon_a_wing_and_a_hull_mod_are_in_every_variant_that_counts(self) -> None:
        for anchor, held in (("weapon:graft_gun", lambda v: [w for g in v["weaponGroups"] for w in g["weapons"].values()]),
                             ("wing:graft_wing", lambda v: v["wings"]), ("hullmod:graft_mod", lambda v: v["hullMods"])):
            with self.subTest(anchor):
                code, result, _knowledge = self.run_cli(manifest(anchor))
                self.assertEqual((0, "LEGAL"), (code, result["rows"][0]["outcome"]))
                self.assertEqual(["dear_ship", "graft_ship"], result["rows"][0]["hulls_tried"])
                self.assertEqual(["graft_ship"], result["rows"][0]["hulls_with_a_legal_fit"])  # the other has 2 ordnance points
                self.assertTrue(all(anchor.split(":")[1] in held(variant) for variant in self.written(result)))
                shutil.rmtree(self.folder)  # the three share an identity here, as their made-up members are the same

    def test_a_gene_too_dear_for_its_only_hull_fails_with_the_reason(self) -> None:
        self.faction(knownShips={"hulls": ["dear_ship"]})
        code, result, knowledge = self.run_cli(manifest("weapon:graft_gun"))
        self.assertEqual((1, "FAIL", "NONE_LEGAL"), (code, result["verdict"], result["rows"][0]["outcome"]))
        self.assertIn("within its ordnance points and slots", result["rows"][0]["reasons"][0])
        self.assertEqual([], knowledge["proposals"])

    def test_an_unarmed_fit_and_a_faction_without_a_hull_are_not_a_pass(self) -> None:
        self.faction(knownWeapons={})
        code, result, _knowledge = self.run_cli(manifest("hull:graft_ship"))
        self.assertEqual((3, "UNKNOWN", "UNARMED", []), (code, result["verdict"], result["rows"][0]["outcome"], result["rows"][0]["variants"]))
        self.faction(knownShips={})
        code, result, _knowledge = self.run_cli(manifest("weapon:graft_gun"))
        self.assertEqual((3, "NO_CARRIER"), (code, result["rows"][0]["outcome"]))

    def test_an_absent_or_unsupported_gene_is_not_run(self) -> None:
        for anchor, why in (("hull:nobody", "not found"), ("ability:jump", "no variants for a gene of this kind"), ("variant:nobody", "not found")):
            with self.subTest(anchor):
                code, result, _knowledge = self.run_cli(manifest(anchor))
                self.assertEqual((3, "NOT_RUN"), (code, result["verdict"]))
                self.assertIn(why, result["left_out"][0])
                self.assertIn(why, self.said.getvalue())

    def test_a_gene_partly_left_out_is_not_a_pass(self) -> None:
        code, result, _knowledge = self.run_cli(manifest("hull:graft_ship", "hull:nobody"))
        self.assertEqual((3, "UNKNOWN", "LEGAL"), (code, result["verdict"], result["rows"][0]["outcome"]))

    def test_a_variant_gene_stands_for_its_hull(self) -> None:
        self.write("data/variants/graft.variant", json.dumps({"variantId": "graft_std", "displayName": "Std", "hullId": "graft_ship", "weaponGroups": []}))
        _code, result, _knowledge = self.run_cli(manifest("variant:graft_std"))
        self.assertEqual("hull:graft_ship", result["rows"][0]["gene"])

    def test_the_proposal_says_what_is_missing_and_its_pack_loads_only_once_copied_out(self) -> None:
        _code, _result, knowledge = self.run_cli(manifest("weapon:graft_gun"))
        proposal = knowledge["proposals"][0]
        self.assertEqual((False, "PROPOSED"), (knowledge["approved"], proposal["status"]))
        self.assertEqual({"list": "knownWeapons", "key": "weapons", "id": "graft_gun", "state": "PROPOSED"}, proposal["known_list"])
        self.assertEqual("NOT_PROPOSED", proposal["priority_list"]["state"])
        self.assertEqual(0.5, proposal["pack"]["approved_equipment"][0]["confidence"])
        self.assertIsNone(load_knowledge_pack(self.folder / "faction-knowledge.json"))  # cannot be used unread
        copied = self.base / "pack.json"
        copied.write_text(json.dumps(proposal["pack"]), encoding="utf-8")
        pack = load_knowledge_pack(copied)
        assert pack is not None
        self.assertEqual("TOOL_PROPOSED", pack.manifest.authorship_method)
        self.assertEqual("INCOMPATIBLE", resolve_knowledge_pack(pack, Registry()).freshness.status)
        self.faction(knownWeapons={"weapons": ["fixture_gun"], "tags": ["graft_bp"]}, priorityWeapons={"weapons": ["graft_gun"]})
        listed = self.run_cli(manifest("weapon:graft_gun"))[2]["proposals"][0]
        self.assertEqual(("ALREADY_LISTED", "ALREADY_LISTED"), (listed["known_list"]["state"], listed["priority_list"]["state"]))

    def test_a_second_run_replaces_its_own_variants_but_not_one_a_person_edited(self) -> None:
        _code, first, _knowledge = self.run_cli(manifest("hull:graft_ship"))
        files = [self.folder / row["file"] for row in first["rows"][0]["variants"]]
        self.faction(knownWeapons={"weapons": ["fixture_gun", "graft_gun"]})
        code, second, _knowledge = self.run_cli(manifest("hull:graft_ship"))
        self.assertEqual(0, code)
        self.assertNotEqual([row["sha256"] for row in first["rows"][0]["variants"]], [row["sha256"] for row in second["rows"][0]["variants"]])
        files[0].write_text("mine", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_cli(manifest("hull:graft_ship"))
        self.assertEqual("mine", files[0].read_text(encoding="utf-8"))

    def test_unusable_input_is_refused(self) -> None:
        good = manifest("hull:graft_ship")
        for gene, extra in (({**good, "identity": "0" * 64}, ()), (good, ("--faction-id", "nobody")), (good, ("--max-hulls", "0")),
                            (good, ("--host", str(self.base / "none"))), (good, ("--output-dir", str(self.host / "out")))):
            with self.subTest(extra), self.assertRaises(SystemExit) as stop:
                self.run_cli(gene, *extra)
            self.assertEqual(2, stop.exception.code)


class FactionPatchTests(unittest.TestCase):
    def test_a_patch_without_an_id_takes_the_id_of_the_file_it_patches(self) -> None:
        def faction(source: str, file: str, raw: dict) -> Faction:
            return Faction(raw.get("id", Path(file).stem), raw.get("id", Path(file).stem), source, Path(source) / file, raw=raw, known_hulls=(source,))

        scan = ScanResult(factions=[faction("core", "long_name.faction", {"id": "short"}), faction("patch", "Long_Name.faction", {}),
                                    faction("other", "alone.faction", {}), faction("a", "two.faction", {"id": "one"}),
                                    faction("b", "two.faction", {"id": "another"}), faction("c", "two.faction", {})], hulls=[Hull("h", "H", "core", Path("h"))])
        name_faction_patches(scan)
        self.assertEqual(["short", "short", "alone", "one", "another", "two"], [item.id for item in scan.factions])
        merged = Registry.from_scan(scan).resolve_faction("short")
        assert merged is not None
        self.assertEqual(("core", "patch"), merged.known_hulls)


if __name__ == "__main__":
    unittest.main()
