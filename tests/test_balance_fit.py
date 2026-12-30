"""`balance-propose` against invented battles whose true answer is known. No game or mod names."""
from __future__ import annotations

import contextlib
import io
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from starsector_variant_generator.analysis import balance_fit
from starsector_variant_generator.cli.main import main

BELOW = {"weak": 0.15, "balanced": 0.35, "strong": 0.55, "overtuned": 0.8}
SMALL, LARGE = {"salvo": 8}, {"salvo": 40}


def battles(curves, values, repeats, noise=0.02, seed=1, **other):
    """`curves` gives the true share for each battle size; every battle differs from it by chance."""
    dice = random.Random(seed)
    return [{"settings": {"limit": value, **other}, "battle": {"salvo": salvo}, "share": max(0.0, curve(value) + dice.gauss(0, noise))}
            for salvo, curve in curves.items() for value in values for _ in range(repeats)]


def record(rows, whens=(SMALL, LARGE)):
    return {"schema_version": 1, "kind": "balance-record", "subject": "pulse", "mod": "invented", "runs": [{"run_id": "RUN-1"}],
            "targets": {"targets": [{"when": when, "below": BELOW} for when in whens]}, "battles": rows}


def verdict(said, share, subject="pulse", when=SMALL, by="someone", settings=None):
    return {"subject": subject, "settings": settings or {"limit": share}, "when": when, "verdict": said, "by": by, "shares": [{"when": when, "share": share, "battles": 3}]}


# In the small battle the share is limit/100 and in the large one half of that, so the small one decides: balanced is 15 to 35.
TRUE = {8: lambda limit: limit / 100, 40: lambda limit: limit / 200}


class FitTests(unittest.TestCase):
    def only(self, data, **options):
        return balance_fit.propose(data, **options)["groups"][0]

    def test_finds_the_value_that_is_truly_balanced(self):
        found = self.only(record(battles(TRUE, (10, 20, 30, 50, 80), 4)))
        self.assertEqual((found["outcome"], found["direction"]), ("PROPOSED", "rises"))
        self.assertTrue(18 <= found["limit"] <= 32, found["limit"])
        self.assertGreaterEqual(found["sure"], 0.95)
        low, high = found["also_sure"]
        self.assertTrue(15 <= low <= found["limit"] <= high <= 35, (low, high))

    def test_the_battle_in_which_it_is_strongest_decides(self):
        alone = self.only(record(battles(TRUE, (10, 20, 30, 50, 80), 4), whens=(LARGE,)))
        self.assertTrue(35 <= alone["limit"] <= 65, alone["limit"])

    def test_a_falling_number_and_another_goal(self):
        falling = {8: lambda limit: 0.9 - limit / 100}
        found = self.only(record(battles(falling, (10, 30, 45, 60, 80), 4), whens=(SMALL,)), goal="strong")
        self.assertEqual((found["outcome"], found["direction"]), ("PROPOSED", "falls"))
        self.assertTrue(35 <= found["limit"] <= 55, found["limit"])

    def test_one_battle_of_each_kind_gives_the_missing_battles_and_no_value(self):
        found = self.only(record(battles(TRUE, (10, 50, 100), 1)))
        self.assertEqual(found["outcome"], "NOT_ENOUGH_BATTLES")
        self.assertNotIn("limit", found)
        self.assertEqual([(row["limit"], row["when"], row["battles"]) for row in found["next"]], [(x, when, 2) for x in (10, 50, 100) for when in (SMALL, LARGE)])

    def test_two_values_are_no_curve_however_often_they_were_played(self):
        found = self.only(record(battles(TRUE, (10, 50), 9)))
        self.assertEqual(found["outcome"], "NOT_ENOUGH_BATTLES")
        self.assertIn("2 value(s)", found["why"])

    def test_wide_chance_is_never_reported_as_sure(self):
        found = self.only(record(battles(TRUE, (10, 20, 30, 50, 80), 2, noise=0.25)))
        self.assertIn(found["outcome"], ("LIKELY", "NO_CURVE"))
        self.assertLess(found.get("sure", 0), 0.95)

    def test_sure_is_right_about_as_often_as_it_says(self):
        """Fifty invented records: a value called 95% sure may miss the truth only rarely."""
        claimed = missed = 0
        self.enterContext(mock.patch.object(balance_fit, "DRAWS", 400))
        for seed in range(50):
            found = self.only(record(battles(TRUE, (10, 20, 30, 50, 80), 3, noise=0.05, seed=seed)))
            if found["outcome"] == "PROPOSED":
                claimed += 1
                missed += not 15 <= found["limit"] < 35
        self.assertGreater(claimed, 10)
        self.assertLessEqual(missed, claimed * 0.1)

    def test_too_strong_everywhere_says_to_go_lower_and_nothing_is_extrapolated(self):
        found = self.only(record(battles(TRUE, (60, 70, 80), 4)))
        self.assertEqual(found["outcome"], "GOAL_NOT_REACHED")
        self.assertIn("above balanced; try lower", found["why"])
        self.assertEqual({row["limit"] for row in found["next"]}, {30})

    def test_too_weak_everywhere_says_to_go_higher(self):
        found = self.only(record(battles(TRUE, (2, 4, 6), 4)))
        self.assertIn("below balanced; try higher", found["why"])
        self.assertEqual({row["limit"] for row in found["next"]}, {12})

    def test_up_and_down_is_no_curve(self):
        hill = {8: lambda limit: 0.7 if limit == 30 else 0.1}
        found = self.only(record(battles(hill, (10, 30, 50), 4), whens=(SMALL,)))
        self.assertEqual((found["outcome"], found["next"]), ("NO_CURVE", []))

    def test_each_kind_of_the_other_settings_has_its_own_answer(self):
        rows = battles(TRUE, (10, 20, 30, 50, 80), 4, kind="a") + battles({8: lambda x: 0.7, 40: lambda x: 0.7}, (10, 20, 30, 50, 80), 4, kind="b")
        groups = {group["settings"]["kind"]: group["outcome"] for group in balance_fit.propose(record(rows))["groups"]}
        self.assertEqual(groups, {"a": "PROPOSED", "b": "GOAL_NOT_REACHED"})

    def test_same_record_same_answer_and_the_record_is_left_alone(self):
        data = record(battles(TRUE, (10, 20, 30, 50, 80), 3))
        before = json.dumps(data)
        self.assertEqual(balance_fit.propose(data), balance_fit.propose(data))
        self.assertEqual(json.dumps(data), before)

    def test_the_number_to_vary_must_be_named_when_there_are_two(self):
        rows = [{**row, "settings": {**row["settings"], "range": place}} for place, row in enumerate(battles(TRUE, (10, 20, 30), 2))]
        with self.assertRaisesRegex(balance_fit.BalanceInputError, "say which number"):
            balance_fit.propose(record(rows))
        with self.assertRaisesRegex(balance_fit.BalanceInputError, "was not played at more than one value"):
            balance_fit.propose(record(rows), vary="colour")

    def test_monotone_averages_neighbours_that_break_the_order(self):
        self.assertEqual(balance_fit.monotone([1, 3, 2, 5], [1, 1, 1, 1], True), [1, 2.5, 2.5, 5])
        self.assertEqual(balance_fit.monotone([5, 1, 4], [1, 1, 3], False), [5, 3.25, 3.25])


class VerdictTests(unittest.TestCase):
    def learn(self, *rows):
        return balance_fit.learn_targets(record(battles(TRUE, (10, 20, 30), 1)), list(rows))

    def test_a_person_who_disagrees_moves_the_bounds_not_the_rating(self):
        [row] = self.learn(verdict("too-weak", 0.2), verdict("right", 0.5), verdict("too-strong", 0.7))
        self.assertEqual(row["disagree"], ["0.2 was called too-weak"])
        self.assertEqual(row["right_as_people_said"], {"above": 0.2, "certainly": [0.5, 0.5], "below": 0.7})
        self.assertEqual(row["from"], "this subject")

    def test_only_the_last_word_of_a_person_counts(self):
        [row] = self.learn(verdict("too-strong", 0.3), verdict("right", 0.3))
        self.assertEqual((row["verdicts"], row["disagree"]), (1, []))

    def test_verdicts_that_contradict_each_other_give_no_bounds(self):
        [row] = self.learn(verdict("too-weak", 0.5), verdict("too-strong", 0.3))
        self.assertTrue(row["contradict_each_other"])
        self.assertIsNone(row["right_as_people_said"])

    def test_other_subjects_are_only_a_first_guess(self):
        other = verdict("right", 0.9, subject="beam")
        self.assertEqual(self.learn(other)[0]["from"], "carried over from other subjects")
        self.assertEqual([row["verdicts"] for row in self.learn(other, verdict("right", 0.3))], [1])

    def test_a_verdict_over_several_battles_is_counted_as_unused(self):
        vague = {**verdict("too-strong", 0.3), "shares": [{"when": SMALL, "share": 0.3}, {"when": LARGE, "share": 0.9}]}
        proposal = balance_fit.propose(record(battles(TRUE, (10, 20, 30), 1)), verdicts=[vague])
        self.assertEqual((proposal["targets"], proposal["verdicts_without_one_share"]), ([], 1))
        self.assertIn("1 verdict(s) name no single measured share", balance_fit.render(proposal))


class CommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def run_cli(self, *words):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["voidsmith", "balance-propose", *map(str, words)]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main()
            except SystemExit as stopped:
                code = stopped.code
        return code, out.getvalue(), err.getvalue()

    def write(self, data, name="RUN-1.json"):
        path = self.root / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def test_proposal_is_printed_and_written(self):
        path = self.write(record(battles(TRUE, (10, 20, 30, 50, 80), 4)))
        said = self.write(json.dumps(verdict("too-weak", 0.2)) + "\n\n", "VERDICTS.jsonl")
        code, out, _ = self.run_cli(path, "--output-dir", self.root / "generated", "--verdicts", said)
        self.assertEqual(code, 0)
        self.assertRegex(out, r"limit \d+, \d+% sure")
        self.assertIn("the bounds look wrong: 0.2 was called too-weak", out)
        written = json.loads((self.root / "generated" / "balance" / "RUN-1.proposal.json").read_text(encoding="utf-8"))
        self.assertEqual(written["groups"][0]["outcome"], "PROPOSED")

    def test_exit_codes_tell_more_battles_from_out_of_reach(self):
        code, out, _ = self.run_cli(self.write(record(battles(TRUE, (10, 20, 30), 1))))
        self.assertEqual(code, 3)
        self.assertIn("next: limit 10, salvo 8, 2x", out)
        code, out, _ = self.run_cli(self.write(record(battles(TRUE, (60, 70, 80), 4))), "--json")
        self.assertEqual((code, json.loads(out)["groups"][0]["outcome"]), (1, "GOAL_NOT_REACHED"))

    def test_input_that_is_no_record_is_refused(self):
        good = record(battles(TRUE, (10, 20, 30), 1))
        cases = {"not json": "{", "another file": {"kind": "other"}, "no battles": {**good, "battles": []}, "no share": {**good, "battles": [{"settings": {}, "battle": {}}]},
                 "bounds not rising": {**good, "targets": {"targets": [{"when": SMALL, "below": {**BELOW, "balanced": 0.1}}]}}}
        for name, data in cases.items():
            with self.subTest(name):
                code, out, err = self.run_cli(self.write(data))
                self.assertEqual((code, out), (2, ""))
                self.assertIn("RUN-1.json", err)
        code, _, err = self.run_cli(self.write(good), "--verdicts", self.write('{"verdict": "fine"}', "V.jsonl"))
        self.assertEqual(code, 2)
        self.assertIn("line 1: not a verdict", err)


if __name__ == "__main__":
    unittest.main()
