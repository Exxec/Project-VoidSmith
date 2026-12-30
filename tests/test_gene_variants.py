"""`gene-variants` and `carrier-check` on a synthetic host mod: legal variants for its factions, checked as written, a proposal nobody
applied, and whether the host's ships reach its factions' fleets."""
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
from starsector_variant_generator.core.models import Faction, Hull, ScanResult, Variant
from starsector_variant_generator.core.registry import Registry
from starsector_variant_generator.core.scanner import Scanner, name_faction_patches
from starsector_variant_generator.generation.gene_variants import host_errors, known_ids
from starsector_variant_generator.output.writer import write_variant
from starsector_variant_generator.validation.legality import validate_variant
from tests.link_support import make_link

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


class HostCase(unittest.TestCase):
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

    def run_command(self, command: str, gene: dict, *extra: str) -> int:
        path = self.base / "gene.json"
        path.write_text(json.dumps(gene), encoding="utf-8")
        argv = ["voidsmith", command, str(path), "--host", str(self.host), "--starsector-path", str(self.game), "--output-dir", str(self.out), *extra]
        self.said = io.StringIO()
        with mock.patch("sys.argv", argv), contextlib.redirect_stdout(self.said), contextlib.redirect_stderr(self.said):
            code = cli_main.main()
        self.folder = self.out / "genes" / f"host_mod-{gene['identity'][:12]}"
        return code


class GeneVariantsTests(HostCase):
    def run_cli(self, gene: dict, *extra: str) -> tuple[int, dict, dict]:
        code = self.run_command("gene-variants", gene, *extra)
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
            self.assertIn("_grafters_", variant["variantId"])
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
        self.assertFalse([path for path in files if path.exists()])
        files = [self.folder / row["file"] for row in second["rows"][0]["variants"]]
        files[0].write_text("mine", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_cli(manifest("hull:graft_ship"))
        self.assertEqual("mine", files[0].read_text(encoding="utf-8"))

    def test_a_run_that_fails_leaves_the_last_results_as_they_were(self) -> None:
        _code, first, _knowledge = self.run_cli(manifest("hull:graft_ship"))
        before = {path: path.read_bytes() for path in self.folder.rglob("*") if path.is_file()}
        self.assertGreater(len(before), len(first["rows"][0]["variants"]))
        with self.assertRaises(SystemExit):
            self.run_cli(manifest("hull:graft_ship"), "--faction-id", "nobody")
        self.assertEqual(before, {path: path.read_bytes() for path in self.folder.rglob("*") if path.is_file()})
        self.assertEqual([], [path for path in self.out.iterdir() if path.name.startswith("tmp")])

    def test_ids_never_lead_out_of_the_results_folder(self) -> None:
        escape = "../../../../../host/data/variants/pwn"
        self.write("data/hulls/ship_data.csv", HULLS.replace("graft_ship", escape))
        self.write("data/hulls/graft_ship.ship", json.dumps({"hullId": escape, **SHIP}))
        self.faction(knownShips={"hulls": [escape]})
        self.run_cli(manifest("hull:" + escape))
        self.assertFalse((self.host / "data" / "variants").exists())
        with self.assertRaisesRegex(ValueError, "not usable as a file name"):
            write_variant(Variant("../out", "X", "generated", Path("x"), hull_id="graft_ship"), self.registry(), self.base / "w")

    def registry(self) -> Registry:
        self.write("data/hulls/ship_data.csv", HULLS)
        self.write("data/hulls/graft_ship.ship", json.dumps({"hullId": "graft_ship", **SHIP}))
        return Registry.from_scan(Scanner(self.game, extra_mod_paths=(self.host,)).scan())

    def test_a_results_folder_that_is_a_link_elsewhere_or_lies_in_the_game_is_refused(self) -> None:
        self.out.mkdir()
        make_link(self.out / "genes", self.host)
        with self.assertRaises(SystemExit):
            self.run_cli(manifest("hull:graft_ship"))
        self.assertIn("leads out of --output-dir", self.said.getvalue())
        with self.assertRaises(SystemExit):
            self.run_cli(manifest("hull:graft_ship"), "--output-dir", str(self.game / "mods" / "other"))
        self.assertIn("inside the game's folder", self.said.getvalue())

    def test_what_the_scan_could_not_judge_is_not_a_pass(self) -> None:
        self.write("data/world/factions/broken.faction", "{not json")
        code, result, _knowledge = self.run_cli(manifest("hull:graft_ship"))
        self.assertEqual((3, "LEGAL"), (code, result["rows"][0]["outcome"]))
        self.assertIn("broken.faction", result["left_out"][0])
        (self.host / "data" / "world" / "factions" / "broken.faction").unlink()
        self.write("data/hullmods/hull_mods.csv", "id,name,hidden,builtInOnly,cost_frigate\ngraft_mod,Graft Mod,true,false,3\n")
        (self.host / "data" / "hulls" / "graft_ship.ship").unlink()
        for anchor, why in (("hull:fixture_frigate", "the host does not hold it"), ("hull:graft_ship", "no .ship file"), ("hullmod:graft_mod", "hidden or built-in-only")):
            with self.subTest(anchor):
                code, result, _knowledge = self.run_cli(manifest(anchor))
                self.assertEqual((3, "NOT_RUN"), (code, result["verdict"]))
                self.assertIn(why, result["left_out"][0])

    def test_one_faction_with_no_carrier_beside_one_with_fits_is_not_a_pass(self) -> None:
        self.write("data/world/factions/empty.faction", json.dumps({"id": "empty", "displayName": "Empty"}))
        code, result, _knowledge = self.run_cli(manifest("weapon:graft_gun"))
        self.assertEqual((3, "UNKNOWN", {"NO_CARRIER", "LEGAL"}), (code, result["verdict"], {row["outcome"] for row in result["rows"]}))

    def test_two_genes_and_two_factions_with_alike_ids_get_their_own_files(self) -> None:
        self.write("data/weapons/weapon_data.csv", "id,name,size,type,OPs,range\ngraft_gun,G,SMALL,ENERGY,6,500\ngraft_gun2,G2,SMALL,ENERGY,6,500\n")
        self.write("data/weapons/graft_gun2.wpn", json.dumps({"id": "graft_gun2", "type": "ENERGY", "size": "SMALL"}))
        self.write("data/world/factions/upper.faction", json.dumps({"id": "GRAFTERS", "displayName": "G", "knownShips": {"hulls": ["graft_ship"]}, "knownWeapons": {"weapons": ["fixture_gun"]}}))
        code, result, _knowledge = self.run_cli(manifest("weapon:graft_gun", "weapon:graft_gun2"))
        files = [row["file"].casefold() for rows in result["rows"] for row in rows["variants"]]
        self.assertEqual((0, 4), (code, len(result["rows"])))
        self.assertEqual(len(files), len(set(files)))

    def test_a_gene_that_fits_only_without_the_dear_weapon_is_not_called_unfitting(self) -> None:
        self.write("data/hulls/ship_data.csv", HULLS.replace("FRIGATE,40", "FRIGATE,14"))
        self.write("data/weapons/weapon_data.csv", "id,name,size,type,OPs,range\ngraft_gun,G,SMALL,ENERGY,6,500\ndear_gun,D,MEDIUM,BALLISTIC,12,500\n")
        self.write("data/weapons/dear_gun.wpn", json.dumps({"id": "dear_gun", "type": "BALLISTIC", "size": "MEDIUM"}))
        self.faction(knownShips={"hulls": ["graft_ship"]}, knownWeapons={"weapons": ["dear_gun"]})
        self.assertEqual("LEGAL", self.run_cli(manifest("weapon:graft_gun"))[1]["rows"][0]["outcome"])
        for anchor in ("wing:graft_wing", "hullmod:graft_mod"):
            with self.subTest(anchor):  # it fits, but leaves no points for the only gun the faction knows
                self.assertEqual("UNARMED", self.run_cli(manifest(anchor))[1]["rows"][0]["outcome"])
        self.write("data/weapons/weapon_data.csv", "id,name,size,type,OPs,range\ndear_gun,D,MEDIUM,BALLISTIC,12,500\nfair_gun,F,MEDIUM,BALLISTIC,9,500\n")
        self.write("data/weapons/fair_gun.wpn", json.dumps({"id": "fair_gun", "type": "BALLISTIC", "size": "MEDIUM"}))
        self.faction(knownShips={"hulls": ["graft_ship"]}, knownWeapons={"weapons": ["dear_gun", "fair_gun"]})
        self.assertEqual("LEGAL", self.run_cli(manifest("wing:graft_wing"))[1]["rows"][0]["outcome"])
        self.write("data/weapons/weapon_data.csv", "id,name,size,type,OPs,range\nfair_gun,F,MEDIUM,BALLISTIC,6,500\nodd_gun,O,SMALL,ENERGY,6,500\n")
        self.write("data/weapons/odd_gun.wpn", json.dumps({"id": "odd_gun", "type": "ENERGY", "size": "SMALL"}))
        self.faction(knownShips={"hulls": ["graft_ship"]}, knownWeapons={"weapons": ["fair_gun", "odd_gun"]})
        code, result, _knowledge = self.run_cli(manifest("wing:graft_wing"))  # both guns leave 2 points; one gun leaves room for the wing
        self.assertEqual((0, "LEGAL"), (code, result["rows"][0]["outcome"]))

    def test_a_hull_without_ordnance_points_is_not_a_pass(self) -> None:
        self.write("data/hulls/ship_data.csv", HULLS.replace("FRIGATE,40", "FRIGATE,"))
        self.assertEqual(3, self.run_cli(manifest("hull:graft_ship"))[0])
        registry = Registry.from_scan(Scanner(self.game, extra_mod_paths=(self.host,)).scan())
        for vents, findings in ((3, ["HULL_OP_UNKNOWN"]), (0, [])):  # what costs nothing needs no limit
            verdict = validate_variant(Variant("v", "V", "x", Path("v"), hull_id="graft_ship", flux_vents=vents), registry)
            self.assertEqual(findings, [finding.code for finding in verdict.uncertainties])

    def test_only_a_folder_is_taken_and_nothing_is_unpacked(self) -> None:
        kept = self.game / "mods" / "other" / "unused" / "h" / "precious.txt"
        kept.parent.mkdir(parents=True)
        kept.write_text("x", encoding="utf-8")
        archive = shutil.make_archive(str(self.base / "h"), "zip", self.host)
        with self.assertRaises(SystemExit):
            self.run_command("gene-variants", manifest("hull:graft_ship"), "--host", archive, "--output-dir", str(self.game / "mods" / "other"))
        self.assertTrue(kept.is_file())

    def test_an_error_in_a_folder_with_a_longer_name_is_not_the_hosts(self) -> None:
        scan = ScanResult(errors=[f"{self.base / 'host2' / 'a.faction'}: bad", f"{self.host / 'b.faction'}: bad"])
        self.assertEqual([f"not read: {self.host / 'b.faction'}: bad"], host_errors(scan, self.host))

    def test_the_inputs_name_every_host_file_a_fit_depends_on(self) -> None:
        paths = {row["path"] for row in self.run_cli(manifest("weapon:graft_gun"))[1]["inputs"]}
        self.assertLessEqual({"mod_info.json", "data/hulls/graft_ship.ship", "data/weapons/graft_gun.wpn", "data/weapons/weapon_data.csv", "data/hullmods/hull_mods.csv",
                              "data/world/factions/grafters.faction"}, paths)

    def test_unusable_input_is_refused(self) -> None:
        good = manifest("hull:graft_ship")
        for gene, extra in (({**good, "identity": "0" * 64}, ()), (good, ("--faction-id", "nobody")), (good, ("--max-hulls", "0")),
                            (good, ("--host", str(self.base / "none"))), (good, ("--output-dir", str(self.host / "out")))):
            with self.subTest(extra), self.assertRaises(SystemExit) as stop:
                self.run_cli(gene, *extra)
            self.assertEqual(2, stop.exception.code)


class CarrierCheckTests(HostCase):
    def setUp(self) -> None:
        super().setUp()
        roles = self.game / "data" / "world" / "factions" / "default_ship_roles.json"
        standard = json.loads((self.game / "data" / "variants" / "fixture_frigate.variant").read_text(encoding="utf-8"))["variantId"]
        roles.write_text(json.dumps({"combatSmall": {standard: 10, "fallback": {"combatMedium": 1}}}), encoding="utf-8")
        self.write("data/variants/graft.variant", json.dumps({
            "variantId": "graft_std", "displayName": "Std", "hullId": "graft_ship", "fluxVents": 3, "fluxCapacitors": 0, "hullMods": [], "wings": [],
            "weaponGroups": [{"mode": "LINKED", "weapons": {"WS 001": "fixture_gun"}}]}))
        self.faction(knownShips={"hulls": ["graft_ship"]})
        (self.host / "data" / "hulls" / "ship_data.csv").write_text(HULLS.rpartition("dear_ship")[0], encoding="utf-8")
        (self.host / "data" / "hulls" / "dear_ship.ship").unlink()
        self.roles({"combatSmall": {"includeDefault": True, "graft_std": 5}})

    def roles(self, roles: dict) -> None:
        self.write("data/world/factions/default_ship_roles.json", json.dumps(roles))

    def check(self) -> tuple[int, dict]:
        code = self.run_command("carrier-check", manifest("hull:graft_ship"))
        return code, json.loads((self.folder / "carrier-fleet.json").read_text(encoding="utf-8"))

    def test_a_known_ship_with_a_role_is_fielded_and_its_coverage_is_compared(self) -> None:
        code, result = self.check()
        self.assertEqual((0, "PASS", []), (code, result["verdict"], gene_manifest.evidence_problems(result)))
        row = result["factions"][0]
        self.assertEqual({"hull": "graft_ship", "state": "FIELDED", "roles": [{"role": "combatSmall", "variant": "graft_std"}], "notes": []}, row["hulls"][0])
        self.assertEqual((0, 1), (row["coverage"]["hulls_before"], row["coverage"]["hulls_after"]))
        self.assertEqual({"graft_ship"}, {best["hull"] for best in row["coverage"]["best_in_role"]})
        self.assertIn("data/world/factions/default_ship_roles.json", [item["path"] for item in result["inputs"]])
        self.assertIn("graft_ship for grafters: FIELDED (combatSmall)", self.said.getvalue())

    def test_a_ship_without_a_role_or_unknown_to_every_faction_fails(self) -> None:
        self.roles({"combatSmall": {"graft_std": 0}})  # a weight of nothing never picks it
        code, result = self.check()
        self.assertEqual((1, "NO_ROLE", ["graft_ship"]), (code, result["factions"][0]["hulls"][0]["state"], result["hulls_no_faction_fields"]))
        self.assertEqual(0, result["factions"][0]["coverage"]["hulls_after"])
        self.roles({"combatSmall": {"graft_std": 5}})
        self.faction(knownShips={"hulls": ["fixture_frigate"]})
        code, result = self.check()
        self.assertEqual((1, "NOT_KNOWN"), (code, result["factions"][0]["hulls"][0]["state"]))

    def test_a_factions_own_roles_count(self) -> None:
        self.roles({})
        self.faction(knownShips={"hulls": ["graft_ship"]}, shipRoles={"combatSmall": {"graft_std": 5}})
        self.assertEqual(0, self.check()[0])

    def test_a_role_entry_nothing_defines_fails_as_the_game_would_not_load(self) -> None:
        self.roles({"combatSmall": {"graft_std": 5, "graft_gone": 5, "graft_wing": 1}})  # a wing is a legal entry
        code, result = self.check()
        self.assertEqual((1, ["combatSmall: graft_gone"]), (code, result["undefined_role_entries"]))
        self.assertIn("stops the game from loading: combatSmall: graft_gone", self.said.getvalue())

    def test_a_role_of_other_sizes_and_an_illegal_variant_are_not_a_pass(self) -> None:
        self.write("data/hulls/ship_data.csv", HULLS.rpartition("dear_ship")[0].replace("FRIGATE", "CRUISER"))
        code, result = self.check()
        self.assertEqual((3, "UNKNOWN"), (code, result["verdict"]))
        self.assertIn("combatSmall holds FRIGATE in the game's own file; graft_ship is CRUISER", result["factions"][0]["hulls"][0]["notes"])
        self.write("data/hulls/ship_data.csv", HULLS.rpartition("dear_ship")[0].replace("FRIGATE,40", "FRIGATE,9"))
        self.assertIn("graft_std is ILLEGAL: OP_EXCEEDED", self.check()[1]["factions"][0]["hulls"][0]["notes"])

    def left_out(self) -> str:
        """The carrier's one ship is still fielded, but something beside it was not judged."""
        code, result = self.check()
        self.assertEqual((3, "FIELDED"), (code, {row["hull"]: row["state"] for row in result["factions"][0]["hulls"]}["graft_ship"]))
        self.assertEqual(1, len(result["left_out"]), result["left_out"])
        return result["left_out"][0]

    def test_a_ship_no_row_can_show_is_named_and_is_not_a_pass(self) -> None:
        ships = self.host / "data" / "hulls"
        row = HULLS.splitlines()[2]
        for name, files, said in (
                ("twice", {"data/hulls/ship_data.csv": (ships / "ship_data.csv").read_text(encoding="utf-8") + row + "\n" + row + "\n"}, "defined more than once"),
                ("no row", {"data/hulls/lone.ship": json.dumps({"hullId": "lone_ship"})}, "hull:lone_ship: a .ship file without a row"),
                ("no .ship", {"data/hulls/ship_data.csv": (ships / "ship_data.csv").read_text(encoding="utf-8") + row.replace("dear_ship", "bare_ship") + "\n"}, "no .ship file"),
                ("no base", {"data/hulls/skins/x.skin": json.dumps({"baseHullId": "nobody", "skinHullId": "x"})}, "baseHullId")):
            with self.subTest(name):
                before = {path: (self.host / path).read_text(encoding="utf-8") if (self.host / path).is_file() else None for path in files}
                for path, text in files.items():
                    self.write(path, text)
                self.assertIn(said, self.left_out())
                for path, old in before.items():
                    if old is None:
                        (self.host / path).unlink()
                    else:
                        self.write(path, old)

    def test_a_role_naming_a_variant_of_a_missing_hull_or_an_illegal_one_is_not_a_pass(self) -> None:
        for hull, weapon, said in (("gone_ship", {}, "its hull gone_ship is not defined"), ("fixture_frigate", {"WS 404": "graft_gun"}, "not known to be legal")):
            with self.subTest(hull):
                self.write("data/variants/other.variant", json.dumps({"variantId": "other", "displayName": "O", "hullId": hull, "weaponGroups": [{"mode": "LINKED", "weapons": weapon}]}))
                self.roles({"combatSmall": {"graft_std": 5, "other": 1}})
                self.assertIn(said, self.left_out())

    def test_a_factions_own_block_replaces_the_general_one(self) -> None:
        standard = "fixture_frigate_standard"
        for block, state in (({standard: 1}, "NO_ROLE"), ({"includeDefault": False, standard: 1}, "NO_ROLE"), ({"includeDefault": True, standard: 1}, "FIELDED"),
                             ({}, "FIELDED"), ({"fallback": {"combatMedium": 1}}, "NO_ROLE")):
            with self.subTest(block):
                self.write("data/variants/std.variant", json.dumps({"variantId": standard, "displayName": "S", "hullId": "fixture_frigate", "weaponGroups": []}))
                self.faction(knownShips={"hulls": ["graft_ship"]}, shipRoles={"combatSmall": block, "doctrine": {"warships": 3}})
                self.assertEqual(state, self.check()[1]["factions"][0]["hulls"][0]["state"])

    def test_a_weight_of_nothing_in_the_host_takes_a_general_entry_out(self) -> None:
        general = self.game / "data" / "world" / "factions" / "default_ship_roles.json"
        roles = json.loads(general.read_text(encoding="utf-8"))
        roles["combatSmall"]["graft_std"] = 4
        general.write_text(json.dumps(roles), encoding="utf-8")
        self.roles({"combatSmall": {"graft_std": 0}})
        self.assertEqual("NO_ROLE", self.check()[1]["factions"][0]["hulls"][0]["state"])

    def test_a_variant_defined_twice_is_a_remark_not_a_failure(self) -> None:
        self.write("data/variants/again.variant", (self.host / "data" / "variants" / "graft.variant").read_text(encoding="utf-8"))
        code, result = self.check()
        self.assertEqual((3, "FIELDED"), (code, result["factions"][0]["hulls"][0]["state"]))
        self.assertIn("graft_std is defined more than once", result["factions"][0]["hulls"][0]["notes"])

    def test_a_station_and_a_damaged_form_are_set_aside_with_the_reason(self) -> None:
        self.write("data/hulls/dear_ship.ship", json.dumps({"hullId": "dear_ship", **SHIP}))
        self.write("data/hulls/ship_data.csv", "id,name,hullSize,ordnancePoints,max flux,flux dissipation,fighter bays,hints\n"
                   "graft_ship,G,FRIGATE,40,3000,100,1,\ndear_ship,D,FRIGATE,2,3000,100,1,STATION\n")
        self.write("data/hulls/skins/d.skin", json.dumps({"baseHullId": "graft_ship", "skinHullId": "graft_ship_default_D"}))
        code, result = self.check()
        self.assertEqual((0, {"dear_ship": "a station", "graft_ship_default_D": "the damaged form of another hull"}), (code, {ship["hull"]: ship["why"] for ship in result["set_aside"]}))
        self.assertIn("set aside: dear_ship, a station", self.said.getvalue())

    def test_an_entry_another_needed_mod_may_define_is_not_called_undefined(self) -> None:
        self.roles({"combatSmall": {"graft_std": 5, "lib_std": 1}})
        self.assertEqual(1, self.check()[0])
        self.write("mod_info.json", json.dumps({"id": "host_mod", "name": "Host", "version": "2.0", "dependencies": [{"id": "lib"}]}))
        self.assertIn("role combatSmall: lib_std: not found, but the host needs other mods", self.left_out())

    def test_a_carrier_that_does_not_hold_the_gene_is_not_a_pass(self) -> None:
        self.assertEqual(3, self.run_command("carrier-check", manifest("hull:fixture_frigate")))
        self.assertIn("the host does not hold it", self.said.getvalue())

    def test_a_part_of_another_ship_needs_no_role_and_a_host_without_a_faction_is_not_run(self) -> None:
        self.write("data/hulls/ship_data.csv", HULLS)
        self.write("data/hulls/dear_ship.ship", json.dumps({"hullId": "dear_ship", **SHIP}))
        self.write("data/variants/dear.variant", json.dumps({"variantId": "dear_std", "displayName": "D", "hullId": "dear_ship", "weaponGroups": []}))
        self.assertEqual(["dear_ship"], self.check()[1]["hulls_no_faction_fields"])
        whole = json.loads((self.host / "data" / "variants" / "graft.variant").read_text(encoding="utf-8"))
        self.write("data/variants/graft.variant", json.dumps({**whole, "modules": [{"WS 009": "dear_std"}]}))
        result = self.check()[1]
        self.assertEqual(([], [{"hull": "dear_ship", "why": "a part of another ship"}]), (result["hulls_no_faction_fields"], result["set_aside"]))
        self.write("data/variants/graft.variant", json.dumps(whole))
        self.write("data/variants/ghost.variant", json.dumps({**whole, "variantId": "ghost", "hullId": "gone_ship", "modules": [{"WS 009": "dear_std"}]}))
        self.assertEqual(["dear_ship"], self.check()[1]["hulls_no_faction_fields"])  # no ship that exists carries it
        self.write("data/variants/graft.variant", json.dumps({**whole, "modules": [{"WS 009": "dear_std"}]}))
        (self.host / "data" / "world" / "factions" / "grafters.faction").unlink()
        code, result = self.check()
        self.assertEqual((3, "NOT_RUN"), (code, result["verdict"]))
        self.assertIn("nothing to check", self.said.getvalue())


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
        scan.factions = [item for item in scan.factions if item.source_mod != "core"]
        name_faction_patches(scan)  # with the source that named it gone, the patch goes back to its file's name
        self.assertEqual("Long_Name", scan.factions[0].id)

    def test_a_file_of_the_same_name_in_another_folder_is_another_file(self) -> None:
        def faction(path: str, raw: dict) -> Faction:
            return Faction(raw.get("id", "long"), "x", "m", Path("m/data/world/factions") / path, raw=raw)

        scan = ScanResult(factions=[faction("long.faction", {"id": "short"}), faction("old/long.faction", {}), faction("Long.faction", {})])
        name_faction_patches(scan)
        self.assertEqual(["short", "long", "short"], [item.id for item in scan.factions])

    def test_a_list_that_starts_with_the_games_clear_marker_empties_what_came_before(self) -> None:
        def faction(source: str, hulls: list[str]) -> Faction:
            return Faction("f", "F", source, Path(source), raw={"knownShips": {"hulls": hulls}}, known_hulls=tuple(hulls))

        hulls = [Hull(name, name, "core", Path(name)) for name in ("old", "new", "last")]
        registry = Registry.from_scan(ScanResult(factions=[faction("core", ["old"]), faction("a", ["core_clearArray", "new"]), faction("b", ["last"])], hulls=hulls))
        merged = registry.resolve_faction("f")
        assert merged is not None
        self.assertEqual((("last", "new"), {"last", "new"}), (merged.known_hulls, known_ids(registry, "f", "hull")))


if __name__ == "__main__":
    unittest.main()
