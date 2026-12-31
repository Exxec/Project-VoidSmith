"""`balance-review ask | compare | decide | learned`: an AI's opinion beside VoidSmith's estimate, and a person's decision (BridgeForge ROADMAP-3 110.12)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from starsector_variant_generator.analysis import balance_fit, balance_review
from starsector_variant_generator.core.safeio import atomic_write_json, atomic_write_text

COMMAND = "balance-review"
LESSONS = Path("generated/balance/LESSONS.jsonl")
EXIT_CODES = {balance_review.AGREE: 0, balance_review.ONLY_ESTIMATE: 0, balance_review.ONE_VALUE: 0, balance_review.ONLY_AI: 1, balance_review.DISAGREE: 1, balance_review.NOBODY: 3}


def add_parsers(subparsers: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    review = subparsers.add_parser(COMMAND, help="Judge balance with a person deciding: write a question any AI can answer (optional, nothing is sent), set its answer beside VoidSmith's estimate, record the decision and learn from it")
    actions = review.add_subparsers(dest="action", required=True)
    ask = actions.add_parser("ask", help="Write the played battles as a question to hand to an AI of your choice")
    ask.add_argument("record", type=Path, help="The record BridgeForge's `balance-record` wrote")
    ask.add_argument("question", type=Path, help="The new file to write (an existing one is not replaced)")
    ask.add_argument("--vary", metavar="NAME", help="The number to judge (needed when the battles vary more than one)")
    ask.add_argument("--goal", choices=balance_fit.RATINGS, default="balanced", help="The rating wanted (default: balanced)")
    ask.add_argument("--verdicts", type=Path, help="BridgeForge's VERDICTS.jsonl: what people who played said")
    ask.add_argument("--about", default="", metavar="TEXT", help="What the number and the groups are, in your words: what it limits, its usual value, which groups should be balanced at all")
    compare = actions.add_parser("compare", help="Set the answers, if any, beside VoidSmith's own estimate")
    decide = actions.add_parser("decide", help="Record a person's decision and what both had said before it")
    for action in (compare, decide):
        action.add_argument("question", type=Path, help="The file `ask` wrote")
        action.add_argument("answers", type=Path, nargs="*", help="What came back, one file for each AI; none is fine")
    compare.add_argument("--json", action="store_true", help="Print it as JSON")
    decide.add_argument("--group", type=int, default=1, help="The group of battles it is about, as `compare` numbers them (default: 1)")
    decide.add_argument("--value", type=float, required=True, help="The value the person chose")
    decide.add_argument("--by", required=True, help="Who decided")
    decide.add_argument("--words", required=True, help="Their own words")
    learned = actions.add_parser("learned", help="How often the estimate and each AI named what people then chose")
    learned.add_argument("--records", type=Path, nargs="*", default=[], help="Records of battles played since: shows whether the decisions held")
    learned.add_argument("--json", action="store_true", help="Print it as JSON")
    for action in (ask, decide, learned):
        action.add_argument("--lessons", type=Path, default=LESSONS, help=f"The decisions so far (default: {LESSONS.as_posix()}, which git ignores: it names mods)")


def _ask(args: argparse.Namespace) -> int:
    if args.question.exists():
        raise ValueError(f"{args.question} exists; name a new file")
    record = balance_fit.read_record(args.record)
    verdicts = balance_fit.read_verdicts(args.verdicts) if args.verdicts else []
    question = balance_review.make_question(record, vary=args.vary, goal=args.goal, verdicts=verdicts, lessons=balance_review.read_lessons(args.lessons), about=args.about)
    atomic_write_json(args.question, question)
    print(f"Written: {args.question}\nHand it to any AI and save the JSON it returns; then `balance-review compare {args.question} ANSWER`. Nothing was sent, and without an answer `compare` shows VoidSmith's estimate alone.")
    return 0


def _comparison(args: argparse.Namespace) -> tuple[dict[str, object], dict[str, object]]:
    question = balance_review.read_question(args.question)
    return question, balance_review.compare(question, [balance_review.read_answer(path, question) for path in args.answers])


def _compare(args: argparse.Namespace) -> int:
    _, comparison = _comparison(args)
    print(json.dumps(comparison, indent=2) if args.json else balance_review.render_comparison(comparison), end="\n" if args.json else "")
    codes = {EXIT_CODES[row["standing"]] for row in comparison["groups"]}  # type: ignore[attr-defined]
    return next((code for code in (1, 3) if code in codes), 0)


def _decide(args: argparse.Namespace) -> int:
    question, comparison = _comparison(args)
    lesson = balance_review.decide(comparison, question, group=args.group, value=args.value, by=args.by, words=args.words)
    balance_review.read_lessons(args.lessons)  # a damaged file is not added to
    held = args.lessons.read_text(encoding="utf-8-sig") if args.lessons.exists() else ""
    atomic_write_text(args.lessons, held + ("\n" if held and not held.endswith("\n") else "") + json.dumps(lesson) + "\n", newline="\n")
    print(f"Recorded in {args.lessons}: {lesson['varied']} {lesson['chosen']:g}, by {lesson['by']}. No mod was changed.")
    return 0


def _learned(args: argparse.Namespace) -> int:
    result = balance_review.learned(balance_review.read_lessons(args.lessons), [balance_fit.read_record(path) for path in args.records])
    print(json.dumps(result, indent=2) if args.json else balance_review.render_learned(result), end="\n" if args.json else "")
    return 0


def run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """`compare`: 0 nothing speaks against the estimate; 1 the opinions differ, or only an AI has one; 3 nobody can say yet. 2 unusable input."""
    try:
        return {"ask": _ask, "compare": _compare, "decide": _decide, "learned": _learned}[args.action](args)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
