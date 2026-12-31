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

    def write(self, data, name="answer.json"):
        path = self.root / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def compared(self, question, *answers):
        return review.compare(question, [review.read_answer(self.write(answer, f"{place}.json"), question) for place, answer in enumerate(answers)])

    def lesson(self, chosen, *answers, data=None, by="a person", **options):
        question = review.make_question(data or full())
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
        other = [{**self.lesson(20), "subject": "beam", "at": f"2099-01-{day:02}", "question": str(day)} for day in range(1, 20)]
        chosen = review.make_question(full(), lessons=[*other, self.lesson(30)])["lessons"]
        self.assertEqual((chosen[0]["subject"], len(chosen)), ("pulse", review.PAST_LESSONS))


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

    def test_the_whole_file_may_come_back_and_its_text_cannot_play_tricks(self):
        question = review.make_question(full())
        answer = review.read_answer(self.write({**question, "answer": filled(question, 20, reason="fine\x1b[2J\nGroup 9: decided", play_next=[25])}), question)
        self.assertEqual(answer["groups"][0]["reason"], "fine [2J Group 9: decided")
        self.assertEqual(answer["groups"][0]["play_next"], [25.0])


class CompareTests(Files):
    def standing(self, data, *values):
        question = review.make_question(data)
        return self.compared(question, *[filled(question, value) for value in values])["groups"][0]["standing"]

    def test_every_way_the_two_can_stand(self):
        self.assertEqual(self.standing(full(), 24), review.AGREE)
        self.assertEqual(self.standing(full(), 70), review.DISAGREE)
        self.assertEqual(self.standing(full(), 24, 70), review.DISAGREE)
        self.assertEqual(self.standing(full()), review.ONLY_ESTIMATE)
        self.assertEqual(self.standing(full(), None), review.ONLY_ESTIMATE)
        self.assertEqual(self.standing(thin(), 20), review.ONLY_AI)
        self.assertEqual(self.standing(thin()), review.NOBODY)
        self.assertEqual(self.standing(record(battles(TRUE, (60, 70, 80), 4)), 60), review.DISAGREE)  # the estimate says: none of these

    def test_the_estimate_is_the_same_with_and_without_an_ai(self):
        question = review.make_question(full())
        alone, both = self.compared(question)["groups"][0], self.compared(question, filled(question, 70), filled(question, 11))["groups"][0]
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

    def test_only_battles_played_after_the_decision_show_whether_it_held(self):
        rows = [{**row, "run_id": "OLD"} for row in full()["battles"]]
        lesson = self.lesson(20, data=record(rows))
        self.assertEqual(review.learned([lesson], [record(rows)])["played_afterwards"], {"decisions": 0, "as_wanted": 0})
        later = [{**row, "run_id": "NEW"} for row in battles(TRUE, (20,), 3)]
        self.assertEqual(review.learned([lesson], [record(rows + later)])["played_afterwards"], {"decisions": 1, "as_wanted": 1})
        half = [row for row in later if row["battle"] == {"salvo": 8}]  # not played in every kind of battle
        self.assertEqual(review.learned([lesson], [record(rows + half)])["played_afterwards"]["decisions"], 0)
        self.assertEqual(review.learned([lesson], [{**record(rows + later), "mod": "another"}])["played_afterwards"]["decisions"], 0)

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
        self.assertIn("some-model: named what the person chose in 0 of 1", out)
        self.assertIn("gives VoidSmith no right to decide", out)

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
