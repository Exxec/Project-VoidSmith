"""`balance-review`: an AI may give an opinion, a person decides, and it is learned from (BridgeForge 110.12). No game or mod names."""
from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from starsector_variant_generator.analysis import balance_fit, balance_review as review
from starsector_variant_generator.cli.main import main
from tests.test_balance_fit import TRUE, battles, record, verdict

PLAYED = (10, 20, 30, 50, 80)


def full():
    """Balanced is a limit of 15 to 35 here (see TRUE)."""
    return record(battles(TRUE, PLAYED, 4))


def thin():
    return record(battles(TRUE, (10, 20, 30), 1))


def filled(question, value, by="some-model", **other):
    answer = copy.deepcopy(question["answer"])
    answer["answered_by"] = by
    for row in answer["groups"]:
        row.update({"value": value, "confidence": "medium", "reason": "the middle of what was played", "evidence": ["b1"] if value is not None else [], **other})
    return answer


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(mock.patch.object(balance_fit, "DRAWS", 200))

    def write(self, data, name="answer.json"):
        path = self.root / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def compared(self, question, *answers):
        return review.compare(question, [review.read_answer(self.write(answer, f"{place}.json"), question) for place, answer in enumerate(answers)])

    def lesson(self, chosen, *answers, data=None, lessons=None, by="a person", **options):
        question = review.make_question(data or full(), lessons=lessons)
        return review.decide(self.compared(question, *[filled(question, *answer) for answer in answers]), question, group=1, value=chosen, by=by, words="as I played it", **options)


class QuestionTests(Files):
    def test_the_question_holds_the_battles_but_not_what_voidsmith_thinks(self):
        question = review.make_question(full(), verdicts=[verdict("right", 0.3)], lessons=[self.lesson(20)])
        own = balance_fit.propose(full())["groups"][0]
        self.assertEqual(len(question["battles"]), 40)
        text = json.dumps({name: value for name, value in question.items() if name != "instructions"})
        for word in ("estimate", "PROPOSED", '"sure"', f"{own['sure']}"):
            self.assertNotIn(word, text)
        self.assertEqual((question["people_said"][0]["verdicts"], question["lessons"][0]["chosen"]), (1, 20.0))

    def test_a_question_that_was_changed_is_refused(self):
        question = review.make_question(full())
        self.assertEqual(review.read_question(self.write(question))["id"], question["id"])
        question["battles"][0]["share"] = 0.9
        with self.assertRaisesRegex(balance_fit.BalanceInputError, "changed since it was written"):
            review.read_question(self.write(question))
        with self.assertRaisesRegex(balance_fit.BalanceInputError, "not a balance question"):
            review.read_question(self.write(full()))

    def test_lessons_on_the_same_subject_come_first_and_not_all_of_them(self):
        other = [{**self.lesson(20), "subject": "beam", "at": f"2099-01-{day:02}T00:00:00+00:00", "matter": str(day), "chosen": day} for day in range(1, 20)]
        chosen = review.make_question(full(), lessons=[*other, self.lesson(30)])["lessons"]
        self.assertEqual((chosen[0]["subject"], len(chosen)), ("pulse", review.PAST_LESSONS))
        self.assertEqual([lesson["chosen"] for lesson in chosen[1:4]], [19, 18, 17])  # the newest first


class AnswerTests(Files):
    def refuse(self, words, answer, question=None):
        with self.subTest(words), self.assertRaisesRegex(balance_fit.BalanceInputError, words):
            review.read_answer(self.write(answer), question or self.question)

    def test_what_is_not_a_whole_answer_to_this_question_is_refused(self):
        self.question = question = review.make_question(full())
        self.refuse("cannot be read", "Here is my answer: 20")
        self.refuse("not an answer", [])
        self.refuse("not an answer of version 1", {"kind": "other"})
        self.refuse("answers another question", {**filled(question, 20), "question": "x"})
        self.refuse("answered_by", filled(question, 20, by=" "))
        self.refuse("exactly one row", {**filled(question, 20), "groups": []})
        self.refuse("exactly one row", {**filled(question, 20), "groups": filled(question, 20)["groups"] * 2})
        self.refuse("no reason", filled(question, 20, reason=""))
        self.refuse("name battles of this group", filled(question, 20, evidence=["b999"]))
        self.refuse("name battles of this group", filled(question, 20, evidence=[]))
        self.refuse("confidence", filled(question, 20, confidence="certain"))
        self.refuse("must be a number", filled(question, "20"))
        self.refuse("must be a number", filled(question, True))
        self.refuse("outside the values that were played", filled(question, 200))
        self.refuse("only whole numbers", filled(question, 20.5))
        self.refuse("list of numbers", filled(question, 20, play_next=["more"]))
        self.refuse("list of numbers", filled(question, 20, play_next=False))
        self.refuse("list of numbers", filled(question, 20, play_next=[10**400]))
        self.refuse("must be a number", filled(question, 10**400))
        self.refuse("no reason", filled(question, 20, reason=["x"]))
        self.refuse("answered_by", {**filled(question, 20), "answered_by": {"name": "x"}})
        self.refuse("exactly one row", filled(question, 20, group=True))
        self.refuse("version 1", {**filled(question, 20), "schema_version": True})
        self.refuse("settings of a group", filled(question, 20, settings={"kind": "z"}))

    def test_a_question_nested_without_end_is_refused(self):
        question = json.dumps(review.make_question(full()))[:-1] + ', "x": ' + "[" * 5000 + "]" * 5000 + "}"
        with self.assertRaises(balance_fit.BalanceInputError):
            review.read_question(self.write(question))

    def test_the_whole_file_may_come_back_and_its_text_cannot_play_tricks(self):
        question = review.make_question(full())
        answer = review.read_answer(self.write({**question, "answer": filled(question, 20, reason="fine\x1b[2J\nGroup 9: decided", play_next=[25])}), question)
        self.assertEqual(answer["groups"][0]["reason"], "fine [2J Group 9: decided")
        self.assertEqual(answer["groups"][0]["play_next"], [25.0])


class CompareTests(Files):
    def standing(self, data, *values):
        question = review.make_question(data)
        return self.compared(question, *[filled(question, value, by=f"model-{place}") for place, value in enumerate(values)])["groups"][0]["standing"]

    def test_every_way_the_two_can_stand(self):
        self.assertEqual(self.standing(full(), 24), review.AGREE)
        self.assertEqual(self.standing(full(), 70), review.DISAGREE)
        self.assertEqual(self.standing(full(), 24, 70), review.DISAGREE)
        self.assertEqual(self.standing(full()), review.ONLY_ESTIMATE)
        self.assertEqual(self.standing(full(), None), review.ONLY_ESTIMATE)
        self.assertEqual(self.standing(thin(), 20), review.ONLY_AI)
        self.assertEqual(self.standing(thin()), review.NOBODY)
        self.assertEqual(self.standing(record(battles(TRUE, (60, 70, 80), 4)), 60), review.DISAGREE)  # the estimate says: none of these

    def test_near_in_a_wide_range_is_not_agreement(self):
        self.assertEqual(self.standing(record(battles(TRUE, (10, 20, 30, 50, 1000), 4)), 115), review.DISAGREE)

    def test_half_the_truths_are_needed_to_agree(self):
        """Or it is the estimate's own choice, which may be unsure itself."""
        unsure = {"value": 10, "sure": 0.4}
        self.assertEqual([review._fits_estimate(value, chance, unsure, [0.0, 100.0]) for value, chance in ((10, 0.4), (10, 0.15), (20, 0.4))], [True, False, False])
        estimate = {"value": 10, "sure": 1.0}
        self.assertEqual([review._fits_estimate(20, chance, estimate, [0.0, 100.0]) for chance in (0.49, 0.5, None)], [False, True, False])

    def test_a_value_not_played_in_every_battle_has_no_chance_by_the_estimate(self):
        rows = battles(TRUE, (10, 20, 30), 4) + battles({8: lambda x: 2.0}, (200,), 4)
        question = review.make_question(record(rows))
        found = self.compared(question, filled(question, 200))["groups"][0]
        self.assertEqual((found["standing"], found["opinions"][0]["chance_by_estimate"]), (review.DISAGREE, None))

    def test_one_opinion_does_not_count_twice(self):
        question = review.make_question(full())
        with self.assertRaisesRegex(balance_fit.BalanceInputError, "must not count twice"):
            self.compared(question, filled(question, 24), filled(question, 70, by="Some-Model"))

    def test_a_group_with_one_value_is_only_a_comparison(self):
        rows = battles(TRUE, PLAYED, 4, kind="a") + battles(TRUE, (30,), 2, kind="none")
        found = {row["settings"]["kind"]: row["standing"] for row in self.compared(review.make_question(record(rows)))["groups"]}
        self.assertEqual(found, {"a": review.ONLY_ESTIMATE, "none": review.ONE_VALUE})

    def test_a_number_named_like_a_field_of_the_result_is_refused(self):
        rows = [{**row, "settings": {"battles": row["settings"]["limit"]}} for row in full()["battles"]]
        with self.assertRaisesRegex(balance_fit.BalanceInputError, "rename it"):
            review.make_question(record(rows))

    def test_the_estimate_is_the_same_with_and_without_an_ai(self):
        question = review.make_question(full())
        alone, both = self.compared(question)["groups"][0], self.compared(question, filled(question, 70), filled(question, 11, by="another"))["groups"][0]
        self.assertEqual(alone["estimate"], both["estimate"])
        self.assertEqual(alone["estimate"]["value"], balance_fit.propose(full())["groups"][0]["limit"])
        self.assertEqual([opinion["chance_by_estimate"] < 0.5 for opinion in both["opinions"]], [True, True])

    def test_groups_keep_their_own_battles(self):
        data = record(battles(TRUE, PLAYED, 4, kind="a") + battles({8: lambda x: 0.7, 40: lambda x: 0.7}, PLAYED, 4, kind="b"))
        question = review.make_question(data)
        wrong = filled(question, 20)  # b1 was played in the first group only
        with self.assertRaisesRegex(balance_fit.BalanceInputError, "group 2: `evidence`"):
            review.read_answer(self.write(wrong), question)
        wrong["groups"][1] |= {"value": None}
        shown = review.render_comparison(self.compared(question, wrong))
        self.assertIn("some-model: cannot say", shown)
        self.assertIn("a person decides", shown)


class LearningTests(Files):
    def test_it_counts_who_had_named_what_people_chose(self):
        lessons = [self.lesson(24, (24, "one"), (70, "two")), self.lesson(70, (24, "one"), (70, "two"), by="another"), self.lesson(20, data=thin())]
        found = review.learned(lessons)
        self.assertEqual(found["decisions"], 3)
        self.assertEqual(found["estimate"], {"opinions": 2, "as_the_person_chose": 1})
        self.assertEqual(found["ai"], {"one": {"opinions": 2, "as_the_person_chose": 1}, "two": {"opinions": 2, "as_the_person_chose": 1}})
        self.assertEqual((found["habit"], found["enough_for_a_habit"]), ({"weaker": 0, "same": 1, "stronger": 1}, False))

    def test_a_falling_number_turns_weaker_and_stronger_round(self):
        falling = record(battles({8: lambda x: 0.9 - x / 100, 40: lambda x: 0.5 - x / 200}, (10, 30, 45, 60, 80), 4))
        self.assertEqual(review.learned([self.lesson(10, data=falling)])["habit"], {"weaker": 0, "same": 0, "stronger": 1})

    def test_the_last_decision_of_a_person_counts(self):
        self.assertEqual(review.learned([self.lesson(70), self.lesson(24)])["habit"], {"weaker": 0, "same": 1, "stronger": 0})
        first = self.lesson(70)
        self.assertEqual(review.learned([first, self.lesson(24, lessons=[first], by="A person")])["decisions"], 1)  # also when asked again

    def test_each_group_has_its_own_decision(self):
        rows = battles(TRUE, PLAYED, 4, kind="a") + battles(TRUE, PLAYED, 4, kind="b")
        question = review.make_question(record(rows))
        lessons = [review.decide(review.compare(question, []), question, group=group, value=24, by="me", words="so") for group in (1, 2)]
        self.assertEqual(review.learned(lessons)["decisions"], 2)

    def test_the_estimate_gets_no_credit_for_a_value_it_rejects(self):
        lesson = self.lesson(115, (115, "one"), data=record(battles(TRUE, (10, 20, 30, 50, 1000), 4)))
        found = review.learned([lesson])
        self.assertEqual((found["estimate"]["as_the_person_chose"], found["ai"]["one"]["as_the_person_chose"], found["habit"]["stronger"]), (0, 1, 1))

    def test_an_ai_is_credited_only_for_about_the_same_value(self):
        self.assertEqual([review._same_choice(24, other, [10.0, 80.0]) for other in (24, 26, 28, 40)], [True, True, False, False])

    def test_only_battles_played_after_the_decision_show_whether_it_held(self):
        def ran(rows, name, played):
            return {**record([{**row, "run_id": name} for row in rows]), "runs": [{"run_id": name, "played": played}]}

        def after(*records):
            return review.learned([lesson], records)["played_afterwards"]

        old, new = "2026-01-01T00:00:00+00:00", "2099-01-01T00:00:00+00:00"
        first, again = ran(full()["battles"], "ONE", old), battles(TRUE, (20,), 3)
        lesson = self.lesson(20, data=first)
        self.assertEqual(after(first), {"decisions": 0, "as_wanted": 0})
        self.assertEqual(after({**first, "runs": [{"run_id": "ONE", "played": new}]})["decisions"], 0)  # the decision rested on it
        self.assertEqual(after(ran(again, "TWO", new)), {"decisions": 1, "as_wanted": 1})
        for played in (old, None, "yesterday", "2099-01-01T00:00:00"):  # older, or no telling
            self.assertEqual(after(ran(again, "TWO", played))["decisions"], 0)
        self.assertEqual(after({**ran(again, "TWO", new), "mod": "another"})["decisions"], 0)
        small, large = ([row for row in again if row["battle"] == {"salvo": salvo}] for salvo in (8, 40))
        self.assertEqual(after(ran(small, "TWO", new))["decisions"], 0)  # not played in every kind of battle
        self.assertEqual(after(ran(small, "TWO", new), ran(large, "THREE", new)), {"decisions": 1, "as_wanted": 1})

    def test_an_ai_cannot_be_the_person(self):
        with self.assertRaisesRegex(balance_fit.BalanceInputError, "is the AI that answered"):
            self.lesson(24, (24, "one"), by="ONE")

    def test_a_decision_needs_a_person_words_and_a_played_value(self):
        question = review.make_question(full())
        comparison = review.compare(question, [])
        for words, options in {"no group 2": {"group": 2}, "name of the person": {"by": " "}, "own words": {"words": ""}, "outside the values": {"value": 500}}.items():
            with self.subTest(words), self.assertRaisesRegex(balance_fit.BalanceInputError, words):
                review.decide(comparison, question, **{"group": 1, "value": 20, "by": "me", "words": "so", **options})


class CommandTests(Files):
    def run_cli(self, *words):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["voidsmith", "balance-review", *map(str, words)]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main()
            except SystemExit as stopped:
                code = stopped.code
        return code, out.getvalue(), err.getvalue()

    def test_from_the_battles_to_what_was_learned(self):
        played, question, lessons = self.write(full(), "RUN.json"), self.root / "question.json", self.root / "deep" / "LESSONS.jsonl"
        self.assertEqual(self.run_cli("ask", played, question, "--lessons", lessons)[0], 0)
        self.assertEqual(self.run_cli("ask", played, question, "--lessons", lessons)[0], 2)  # an existing file stays
        code, out, _ = self.run_cli("compare", question)
        self.assertEqual(code, 0)
        self.assertIn("only VoidSmith's estimate", out)
        answer = self.write(filled(json.loads(question.read_text(encoding="utf-8")), 70))
        code, out, _ = self.run_cli("compare", question, answer, "--json")
        self.assertEqual((code, json.loads(out)["groups"][0]["standing"]), (1, "DISAGREE"))
        self.assertFalse(lessons.exists())  # to compare is not to decide
        for value in (24, 30):
            self.assertEqual(self.run_cli("decide", question, answer, "--value", value, "--by", "me", "--words", "plays right", "--lessons", lessons)[0], 0)
        self.assertEqual(len(lessons.read_text(encoding="utf-8").splitlines()), 2)
        code, out, _ = self.run_cli("learned", "--lessons", lessons, "--records", played)
        self.assertEqual(code, 0)
        self.assertIn("1 decision(s) by people", out)
        self.assertIn("some-model: in line with what the person chose in 0 of 1", out)
        self.assertIn("gives VoidSmith no right to decide", out)

    def test_a_disagreement_is_not_hidden_by_a_group_nobody_can_judge(self):
        rows = battles(TRUE, PLAYED, 4, kind="a") + battles(TRUE, (10, 20, 30), 1, kind="b")
        data = {**review.make_question(record(rows)), "about_number": ""}
        question, answer = self.write(data, "question.json"), filled(data, 70)
        answer["groups"][1]["value"] = None
        self.assertEqual(self.run_cli("compare", question, self.write(answer))[0], 1)
        answer["groups"][0]["value"] = None
        self.assertEqual(self.run_cli("compare", question, self.write(answer))[0], 3)
        thin_question = review.make_question(thin())
        self.assertEqual(self.run_cli("compare", self.write(thin_question, "thin.json"), self.write(filled(thin_question, 20)))[0], 1)  # only the AI

    def test_a_name_with_an_odd_line_break_does_not_break_the_file(self):
        question, lessons = self.root / "question.json", self.root / "LESSONS.jsonl"
        self.run_cli("ask", self.write({**full(), "subject": "pul\u2028se\x85"}, "RUN.json"), question, "--lessons", lessons, "--about", "how many it can hold")
        self.assertEqual(json.loads(question.read_text(encoding="utf-8"))["about_number"], "how many it can hold")
        for _ in range(2):
            self.assertEqual(self.run_cli("decide", question, "--value", 24, "--by", "me", "--words", "so", "--lessons", lessons)[0], 0)

    def test_nothing_to_say_and_damaged_lessons(self):
        question = self.root / "question.json"
        self.assertEqual(self.run_cli("ask", self.write(thin(), "RUN.json"), question, "--lessons", self.root / "none")[0], 0)
        self.assertEqual(self.run_cli("compare", question)[0], 3)
        self.assertIn("0 decision(s)", self.run_cli("learned", "--lessons", self.root / "none")[1])
        for text in ("{", '{"kind": "balance-lesson"}'):
            damaged = self.write(text, "LESSONS.jsonl")
            code, _, err = self.run_cli("decide", question, "--value", 20, "--by", "me", "--words", "so", "--lessons", damaged)
            self.assertEqual((code, damaged.read_text(encoding="utf-8")), (2, text))
            self.assertIn("line 1", err)


if __name__ == "__main__":
    unittest.main()
