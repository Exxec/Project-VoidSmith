"""`balance-propose RECORD`: what the played battles say about a number, and which battle to play next (BridgeForge ROADMAP-3 110.9)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from starsector_variant_generator.analysis import balance_fit, balance_scenario
from starsector_variant_generator.core.safeio import atomic_write_json

COMMAND = "balance-propose"
EXIT_CODES = {balance_fit.NOT_VARIED: 0, balance_fit.PROPOSED: 0, balance_fit.LIKELY: 3, balance_fit.NOT_ENOUGH: 3, balance_fit.NOT_REACHED: 1, balance_fit.NO_CURVE: 1}


def add_parsers(subparsers: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    propose = subparsers.add_parser(COMMAND, help="From battles BridgeForge played and recorded, propose the value of one number for a wanted rating, how sure that is, and the battle to play next; changes nothing")
    propose.add_argument("record", type=Path, help="The record BridgeForge's `balance-record` wrote")
    propose.add_argument("--vary", metavar="NAME", help="The number to move (needed when the battles vary more than one)")
    propose.add_argument("--goal", choices=balance_fit.RATINGS, default="balanced", help="The rating wanted (default: balanced)")
    propose.add_argument("--verdicts", type=Path, help="BridgeForge's VERDICTS.jsonl: compares what people said with the target file's bounds")
    propose.add_argument("--json", action="store_true", help="Print the proposal as JSON")
    propose.add_argument("--output-dir", type=Path, help="Also write it to balance/<record>.proposal.json below this folder (use the ignored `generated`: it names mods)")
    propose.add_argument("--scenario", type=Path, metavar="TEMPLATE", help="A battle-scenario of BridgeForge's with {NAME} where the varied number belongs: write the next battles as a scenario it can play")
    propose.add_argument("--scenario-output", type=Path, metavar="FILE", help="Where that scenario goes (needed with --scenario; an existing file is not replaced)")
    propose.add_argument("--max-battles", type=int, default=balance_scenario.MAX_BATTLES, help=f"Refuse a scenario of more battles than this (default: {balance_scenario.MAX_BATTLES})")


def run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """0 every group has a proposal; 1 the goal is out of reach or there is no curve; 3 more battles are needed; 2 unusable input."""
    if bool(args.scenario) != bool(args.scenario_output):
        parser.error("--scenario and --scenario-output belong together")
    try:
        record = balance_fit.read_record(args.record)
        verdicts = balance_fit.read_verdicts(args.verdicts) if args.verdicts else []
        proposal = balance_fit.propose(record, vary=args.vary, goal=args.goal, verdicts=verdicts)
        if args.output_dir:
            atomic_write_json(args.output_dir / "balance" / f"{args.record.stem}.proposal.json", proposal)
        if args.scenario:
            if args.scenario_output.exists():
                raise ValueError(f"{args.scenario_output} exists; name a new file")
            atomic_write_json(args.scenario_output, balance_scenario.make_scenario(proposal, balance_scenario.read_template(args.scenario), args.max_battles))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(proposal, indent=2) if args.json else balance_fit.render(proposal), end="\n" if args.json else "")
    codes = {EXIT_CODES[group["outcome"]] for group in proposal["groups"]}
    return next((code for code in (1, 3) if code in codes), 0)
