"""The next battles of a balance proposal as a scenario file. Invented names only."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from starsector_variant_generator.analysis import balance_fit, balance_scenario
from tests.test_balance_fit import BELOW, CommandTests as _Command, battles

RUN_CLI = _Command.run_cli
del _Command
WHEN = [{"fleet": "MIXED"}, {"fleet": "SMALL"}]
TEMPLATE = {"schema_version": 1, "kind": "battle-scenario", "subject": "pulse", "why": "template", "mods": ["invented"], "battle_seconds": 200,
            "fleets": [{"name": "MIXED", "ships": ["a_Test"]}, {"name": "SMALL", "ships": ["b_Test"]}, {"name": "UNUSED", "ships": ["c_Test"]}],
            "settings": [{"values": {"kind": "NONE", "limit": "0"}}, {"values": {"kind": "a", "limit": "{limit}"}, "adapter": "x.Y", "adapter_value": "a:{limit}"}]}


def record(repeats, values=(10, 20, 30)):
    rows = [{**row, "battle": {"fleet": {8: "MIXED", 40: "SMALL"}[row["battle"]["salvo"]]}}
            for row in battles({8: lambda x: x / 100, 40: lambda x: x / 200}, values, repeats, kind="a")]
    return {"schema_version": 1, "kind": "balance-record", "subject": "pulse", "runs": [{"run_id": "RUN-1"}], "targets": {"targets": [{"when": when, "below": BELOW} for when in WHEN]}, "battles": rows}


class ScenarioTests(unittest.TestCase):
    def make(self, data, template=TEMPLATE, **options):
        return balance_scenario.make_scenario(balance_fit.propose(data), template, **options)

    def test_missing_battles_become_settings_rounds_and_fleets(self):
        made = self.make(record(1))
        self.assertEqual([setting["values"]["limit"] for setting in made["settings"]], ["0", "10", "20", "30"])
        self.assertEqual([setting.get("adapter_value") for setting in made["settings"]], [None, "a:10", "a:20", "a:30"])
        self.assertEqual([fleet["name"] for fleet in made["fleets"]], ["MIXED", "SMALL"])
        self.assertEqual((made["first_round"], made["rounds"], made["battle_seconds"]), (1, 2, 200))
        self.assertIn("RUN-1", made["why"])

    def test_the_setting_compared_with_asks_for_no_battles_of_its_own(self):
        """It comes back in the record of the round that was played."""
        data = record(1)
        data["battles"] += [{"settings": {"kind": "NONE", "limit": 0}, "battle": when, "share": 0.1} for when in WHEN]
        proposal = balance_fit.propose(data)
        self.assertEqual([group["outcome"] for group in proposal["groups"]], ["NOT_ENOUGH_BATTLES", "NOT_VARIED"])
        self.assertEqual(len(balance_scenario.make_scenario(proposal, TEMPLATE)["settings"]), 4)

    def test_the_template_is_left_alone(self):
        before = copy.deepcopy(TEMPLATE)
        self.make(record(1))
        self.assertEqual(TEMPLATE, before)

    def test_more_battles_than_allowed_are_refused(self):
        with self.assertRaisesRegex(balance_fit.BalanceInputError, "that is 16 battles"):
            self.make(record(1), max_battles=15)
        self.make(record(1), max_battles=16)

    def test_what_cannot_be_staged_is_refused(self):
        other = record(1)
        for target, battle in zip(other["targets"]["targets"], (8, 40), strict=True):
            target["when"] = {"salvo": battle}
        for place, row in enumerate(other["battles"]):
            row["battle"] = {"salvo": 8 if place < 3 else 40}
        cases = {"by fleet only": (other, TEMPLATE), "no fleet named SMALL": (record(1), {**TEMPLATE, "fleets": TEMPLATE["fleets"][:1]}),
                 "exactly one setting": (record(1), {**TEMPLATE, "settings": TEMPLATE["settings"][:1]}),
                 "first setting must be": (record(1), {**TEMPLATE, "settings": TEMPLATE["settings"][1:]})}
        for words, (data, template) in cases.items():
            with self.subTest(words), self.assertRaisesRegex(balance_fit.BalanceInputError, words):
                self.make(data, template)

    def test_nothing_left_to_play_is_said(self):
        proposal = balance_fit.propose(record(1))
        done = {**proposal, "groups": [{**group, "next": []} for group in proposal["groups"]]}
        with self.assertRaisesRegex(balance_fit.BalanceInputError, "no further battle"):
            balance_scenario.make_scenario(done, TEMPLATE)


class CommandTests(unittest.TestCase):
    run_cli = RUN_CLI

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name, data in (("record.json", record(1)), ("template.json", TEMPLATE)):
            (self.root / name).write_text(json.dumps(data), encoding="utf-8")

    def test_the_scenario_is_written_once_and_never_replaced(self):
        words = (self.root / "record.json", "--scenario", self.root / "template.json", "--scenario-output", self.root / "next.json")
        self.assertEqual(self.run_cli(*words)[0], 3)
        self.assertEqual(json.loads((self.root / "next.json").read_text(encoding="utf-8"))["rounds"], 2)
        code, _, err = self.run_cli(*words)
        self.assertEqual(code, 2)
        self.assertIn("exists; name a new file", err)

    def test_unusable_templates_are_refused(self):
        self.assertEqual(self.run_cli(self.root / "record.json", "--scenario", self.root / "template.json")[0], 2)
        for name, data in {"kind": {"kind": "other"}, "fleets": {**TEMPLATE, "fleets": []}, "values": {**TEMPLATE, "settings": [{}]}}.items():
            with self.subTest(name):
                (self.root / "bad.json").write_text(json.dumps(data), encoding="utf-8")
                self.assertEqual(self.run_cli(self.root / "record.json", "--scenario", self.root / "bad.json", "--scenario-output", self.root / "next.json")[0], 2)
                self.assertFalse((self.root / "next.json").exists())


if __name__ == "__main__":
    unittest.main()
