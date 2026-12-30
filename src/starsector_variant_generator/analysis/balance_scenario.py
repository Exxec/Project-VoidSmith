"""Write the battles a balance proposal asks for as a scenario file BridgeForge plays (BridgeForge ROADMAP-3 110.9 e).

A person writes the template: an ordinary `battle-scenario` (version 1) in which one or more settings carry `{NAME}`, the varied number, in
their values and wherever else it belongs. Settings without it stay as they are: the first is what the others are compared with. This
fills in the values the proposal wants played, keeps the fleets it asks for, and sets the rounds. BridgeForge checks the file against
its rig and plays it; nothing is started here.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from starsector_variant_generator.analysis.balance_fit import BalanceInputError

MAX_BATTLES = 60


def read_template(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise BalanceInputError(f"{path}: cannot be read: {error}") from None
    if not isinstance(data, dict) or data.get("kind") != "battle-scenario" or data.get("schema_version") != 1:
        raise BalanceInputError(f"{path}: not a battle-scenario of version 1")
    for key in ("fleets", "settings"):
        if not isinstance(data.get(key), list) or not data[key] or not all(isinstance(row, dict) for row in data[key]):
            raise BalanceInputError(f"{path}: needs {key}")
    if not all(isinstance(setting.get("values"), dict) for setting in data["settings"]) or not all(isinstance(fleet.get("name"), str) for fleet in data["fleets"]):
        raise BalanceInputError(f"{path}: each setting needs values and each fleet a name")
    return data


def _filled(value: Any, mark: str, text: str) -> Any:
    if isinstance(value, str):
        return value.replace(mark, text)
    if isinstance(value, list):
        return [_filled(part, mark, text) for part in value]
    if isinstance(value, dict):
        return {key: _filled(part, mark, text) for key, part in value.items()}
    return value


def _belongs(setting: dict[str, Any], group: dict[str, Any], vary: str) -> bool:
    """The setting of the template that stands for this group: its other values are the group's."""
    return {name: value for name, value in setting["values"].items() if name != vary} == {name: str(value) for name, value in group["settings"].items()}


def _wanted(proposal: dict[str, Any], template: dict[str, Any], mark: str) -> tuple[list[dict[str, Any]], set[str], int]:
    """The settings to play, the fleets to play them in, and how many rounds."""
    vary, settings, fleets, rounds = proposal["varied"], [], set(), 0
    for group in proposal["groups"]:
        if not group["next"]:
            continue
        patterns = [setting for setting in template["settings"] if mark in json.dumps(setting) and _belongs(setting, group, vary)]
        if len(patterns) != 1:
            raise BalanceInputError(f"the template needs exactly one setting with {mark} for {json.dumps(group['settings'])}, it has {len(patterns)}")
        for row in group["next"]:
            if set(row["when"]) - {"fleet"}:
                raise BalanceInputError(f"a scenario tells its battles apart by fleet only, and the targets use {', '.join(sorted(row['when']))}")
            fleets |= {str(row["when"]["fleet"])} if row["when"] else {fleet["name"] for fleet in template["fleets"]}
            rounds = max(rounds, row["battles"])
            filled = _filled(patterns[0], mark, str(row[vary]))
            if filled not in settings:
                settings.append(filled)
    return settings, fleets, rounds


def make_scenario(proposal: dict[str, Any], template: dict[str, Any], max_battles: int = MAX_BATTLES) -> dict[str, Any]:
    """The template with the proposal's next battles in it. Refused when there is nothing to play or it would be more than `max_battles`."""
    vary = proposal["varied"]
    mark = "{" + vary + "}"
    if mark in json.dumps(template["settings"][0]):
        raise BalanceInputError(f"the template's first setting must be the one the others are compared with, without {mark}")
    settings, names, rounds = _wanted(proposal, template, mark)
    if not settings:
        raise BalanceInputError("the proposal asks for no further battle")
    fleets = [fleet for fleet in template["fleets"] if fleet["name"] in names]
    if len(fleets) != len(names):
        raise BalanceInputError(f"the template has no fleet named {', '.join(sorted(names - {fleet['name'] for fleet in fleets}))}")
    fixed = [setting for setting in template["settings"] if mark not in json.dumps(setting)]
    battles = len(fleets) * (len(fixed) + len(settings)) * rounds
    if battles > max_battles:
        raise BalanceInputError(f"that is {battles} battles, more than the {max_battles} allowed: allow more with --max-battles, or keep fewer groups in the record")
    # A round that was played before would be the same battle again: go on after as many rounds as any kind of battle already has.
    played = max((share["battles"] for group in proposal["groups"] for row in group["played"] for share in row["shares"]), default=0)
    values = sorted({str(row[vary]) for group in proposal["groups"] for row in group["next"]})
    return {**template, "fleets": fleets, "settings": [*fixed, *settings], "first_round": max(played, template.get("first_round", 0)), "rounds": rounds,
            "why": f"VoidSmith asks which {vary} is {proposal['goal']}: {', '.join(values)} still need {rounds} battle(s) each, after {', '.join(map(str, proposal['runs'])) or 'the record'}"}
