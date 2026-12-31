"""Learn from played battles how a number of a mod moves its strength, and propose a value (BridgeForge ROADMAP-3 110.9).

BridgeForge plays the battles and writes them down (`balance-record`, schema 1): the settings under test, the battle, and the share that
was measured, with a person's targets, which say up to where a share is weak, balanced, strong or overtuned. This reads such a record. It
simulates no combat and changes nothing: it proposes, a person decides (AGENTS.md section 8).

What it assumes, and no more: along the number that is varied the share only rises, or only falls. Between two values that were played
it can therefore lie anywhere between their two results, and outside the values that were played nothing is said. How far equal battles
differ is taken from the battles that were repeated, the same for all. From that, `DRAWS` possible truths are drawn (a fixed seed: the
same record always gives the same answer); how often a value gets the wanted rating in them is how sure the proposal is.

A record in which too little was repeated gives no proposal but the battles that are missing.
"""
from __future__ import annotations

import json
import math
import random
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RATINGS = ("weak", "balanced", "strong", "overtuned")
BEYOND = "beyond overtuned"
ORDER = (*RATINGS, BEYOND)
PROPOSED, LIKELY, NOT_ENOUGH, NOT_REACHED, NO_CURVE, NOT_VARIED = "PROPOSED", "LIKELY", "NOT_ENOUGH_BATTLES", "GOAL_NOT_REACHED", "NO_CURVE", "NOT_VARIED"
MIN_VALUES = 3  # values of the varied number that were played in every battle of the target file
MIN_REPEATS = 6  # battles beyond the first of their kind, over all kinds: what the spread is known from
REPEATS = 3  # how often a next battle should be played
SURE = 0.95
HOPELESS = 0.05
DRAWS = 2000
GRID = 200  # values looked at, at most, between the lowest and the highest that were played
BENT = 4.0  # mean squared distance from any rising or falling curve, in squared standard errors, from which it is called neither
RESERVED = frozenset({"battles", "when", "why", "outcome", "sure", "next", "played", "repeats", "spread_of_equal_battles", "direction", "ratings", "also_sure", "asked", "share"})
VERDICTS = ("too-weak", "right", "too-strong")


class BalanceInputError(ValueError):
    """The record or the verdicts cannot be read as what they should be."""


@dataclass(frozen=True)
class Cell:
    """Every battle at one value of the varied number, in one kind of battle."""

    x: float
    shares: tuple[float, ...]

    @property
    def mean(self) -> float:
        return sum(self.shares) / len(self.shares)


def is_number(value: object) -> bool:
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False  # a whole number too large for a float


def read_record(path: Path) -> dict[str, Any]:
    try:
        record = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise BalanceInputError(f"{path}: cannot be read: {error}") from None
    if not isinstance(record, dict) or record.get("kind") != "balance-record" or record.get("schema_version") != 1:
        raise BalanceInputError(f"{path}: not a balance record of version 1 (BridgeForge's `balance-record` writes them)")
    check_record(record, path)
    return record


def check_record(record: dict[str, Any], path: Path) -> None:
    """The targets and battles of a record, or of a question made from one, are whole."""
    targets = record.get("targets", {}).get("targets") if isinstance(record.get("targets"), dict) else None
    if not isinstance(targets, list) or not targets or not isinstance(record.get("battles"), list) or not record["battles"]:
        raise BalanceInputError(f"{path}: needs targets and battles")
    for target in targets:
        bounds = [target.get("below", {}).get(name) for name in RATINGS] if isinstance(target, dict) else []
        if not bounds or not isinstance(target.get("when"), dict) or not all(map(is_number, bounds)) or bounds != sorted(set(bounds)):
            raise BalanceInputError(f"{path}: a target needs `when` and rising bounds for {', '.join(RATINGS)}")
    for battle in record["battles"]:
        if not isinstance(battle, dict) or not isinstance(battle.get("settings"), dict) or not isinstance(battle.get("battle"), dict) or not is_number(battle.get("share")):
            raise BalanceInputError(f"{path}: a battle needs settings, a battle and a share")


def rate(share: float, below: dict[str, float]) -> str:
    return next((name for name in RATINGS if share < below[name]), BEYOND)


def _strongest(ratings: Sequence[str]) -> str:
    """BridgeForge's rule: the battle in which a setting is strongest decides."""
    return max(ratings, key=ORDER.index)


def rate_battles(record: dict[str, Any], battles: list[dict[str, Any]]) -> str | None:
    """The rating of the mean share in the battle in which it is strongest; None unless every kind of battle was played."""
    ratings = []
    for target in record["targets"]["targets"]:
        shares = [float(battle["share"]) for battle in battles if _fits(battle, target["when"])]
        if not shares:
            return None
        ratings.append(rate(sum(shares) / len(shares), target["below"]))
    return _strongest(ratings)


def numbers_of(record: dict[str, Any]) -> list[str]:
    """The settings that are numbers in every battle and were played at more than one value."""
    names = sorted({name for battle in record["battles"] for name in battle["settings"]})
    values = {name: [battle["settings"].get(name) for battle in record["battles"]] for name in names}
    return [name for name in names if all(map(is_number, values[name])) and len(set(values[name])) > 1]


def _fits(battle: dict[str, Any], when: dict[str, Any]) -> bool:
    return all(battle["battle"].get(name) == value for name, value in when.items())


def groups_of(record: dict[str, Any], vary: str) -> dict[str, list[dict[str, Any]]]:
    """The battles by everything but the varied number: a curve is only ever drawn within one of these."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for battle in record["battles"]:
        rest = {name: value for name, value in battle["settings"].items() if name != vary}
        groups.setdefault(json.dumps(rest, sort_keys=True), []).append(battle)
    return groups


def _cells(battles: list[dict[str, Any]], vary: str, when: dict[str, Any]) -> list[Cell]:
    shares: dict[float, list[float]] = {}
    for battle in battles:
        if _fits(battle, when):
            shares.setdefault(battle["settings"][vary], []).append(float(battle["share"]))
    return [Cell(x, tuple(shares[x])) for x in sorted(shares)]


def _spread(cells: list[Cell]) -> tuple[float, int]:
    """The variance of equal battles, pooled over every kind of battle, and how many repeats it is known from."""
    repeats = sum(len(cell.shares) - 1 for cell in cells)
    squares = sum((share - cell.mean) ** 2 for cell in cells for share in cell.shares)
    return (squares / repeats if repeats else 0.0), repeats


def monotone(values: Sequence[float], weights: Sequence[int], rising: bool) -> list[float]:
    """The nearest sequence that only rises (or only falls): neighbours that break the order are averaged (pool adjacent violators)."""
    sign = 1.0 if rising else -1.0
    blocks: list[list[float]] = []  # mean, weight, length
    for value, weight in zip(values, weights, strict=True):
        blocks.append([sign * value, float(weight), 1.0])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            mean, heavy, length = blocks.pop()
            last = blocks[-1]
            last[0] = (last[0] * last[1] + mean * heavy) / (last[1] + heavy)
            last[1] += heavy
            last[2] += length
    return [sign * mean for mean, _weight, length in blocks for _ in range(int(length))]


def _bend(cells: list[Cell], rising: bool) -> float:
    means, weights = [cell.mean for cell in cells], [len(cell.shares) for cell in cells]
    return sum(weight * (mean - near) ** 2 for mean, near, weight in zip(means, monotone(means, weights, rising), weights, strict=True))


def _candidates(xs: list[float]) -> list[float]:
    low, high = xs[0], xs[-1]
    if all(float(x).is_integer() for x in xs) and high - low <= GRID:
        return [float(x) for x in range(int(low), int(high) + 1)]
    return sorted({*map(float, xs), *(low + (high - low) * step / GRID for step in range(GRID + 1))})


def _at(place: int, played: bool, curve: list[float], dice: random.Random) -> float:
    """The share in one possible truth at the played value `place`, or anywhere between it and the one before."""
    return curve[place] if played else curve[place - 1] + dice.random() * (curve[place] - curve[place - 1])


def _draw(cells: list[Cell], sigma: float, rising: bool, dice: random.Random) -> list[float]:
    means = [max(0.0, cell.mean + dice.gauss(0.0, sigma) / math.sqrt(len(cell.shares))) for cell in cells]
    return monotone(means, [len(cell.shares) for cell in cells], rising)


def _tried(targets: list[dict[str, Any]], curves: list[list[Cell]], rising: bool, spread: float, repeats: int) -> dict[float, dict[str, Any]]:
    """{value: how often it had each rating, and in each battle}, over the possible truths."""
    dice = random.Random(20261228)
    values = _candidates([cell.x for cell in curves[0]])
    seen: dict[float, dict[str, Any]] = {x: {"ratings": dict.fromkeys(ORDER, 0), "each": [dict.fromkeys(ORDER, 0) for _ in targets]} for x in values}
    xs = [cell.x for cell in curves[0]]  # the same in every battle: only values played in all of them are kept
    places = [(x, bisect_left(xs, x), x in xs) for x in values]
    for _ in range(DRAWS):
        # The spread is itself only known from `repeats` battles: with few, some truths have a much wider one.
        sigma = math.sqrt(spread * repeats / dice.gammavariate(repeats / 2, 2)) if spread else 0.0
        drawn = [_draw(cells, sigma, rising, dice) for cells in curves]
        for x, place, played in places:
            ratings = [rate(_at(place, played, curve, dice), target["below"]) for curve, target in zip(drawn, targets, strict=True)]
            seen[x]["ratings"][_strongest(ratings)] += 1
            for counts, rating in zip(seen[x]["each"], ratings, strict=True):
                counts[rating] += 1
    return seen


def _doubt(counts: dict[str, int]) -> float:
    return -sum(count / DRAWS * math.log(count / DRAWS) for count in counts.values() if count)


def _plain(x: float) -> int | float:
    return int(x) if float(x).is_integer() else round(x, 6)


def _missing_battles(targets: list[dict[str, Any]], curves: list[list[Cell]], vary: str) -> list[dict[str, Any]]:
    """What to play before anything can be proposed: every value that was tried, in every battle, up to `REPEATS` times."""
    values = sorted({cell.x for cells in curves for cell in cells})
    played = [{cell.x: len(cell.shares) for cell in cells} for cells in curves]
    return [{vary: _plain(x), "when": target["when"], "battles": REPEATS - counts.get(x, 0)}
            for x in values for target, counts in zip(targets, played, strict=True) if counts.get(x, 0) < REPEATS]


def _usual(counts: dict[str, int]) -> str:
    return max(ORDER, key=lambda name: counts[name])


def _chance_near(sure: dict[float, float], value: float) -> float | None:
    """The chance at the value that was looked at nearest to this one; None beyond them, where nothing is known."""
    return round(sure[min(sure, key=lambda x: abs(x - value))], 3) if min(sure) <= value <= max(sure) else None


def _outside(seen: dict[float, dict[str, Any]], goal: str, rising: bool, vary: str) -> tuple[str, list[float]]:
    """No value that was looked at reaches the goal: which way to go on."""
    xs = sorted(seen)
    place = ORDER.index(goal)
    typical = [ORDER.index(_usual(seen[x]["ratings"])) for x in (xs[0], xs[-1])]
    if all(rank > place for rank in typical) or all(rank < place for rank in typical):
        above = typical[0] > place
        step = xs[0] / 2 if above == rising else xs[-1] * 2
        if all(float(x).is_integer() for x in xs):
            step = float(round(step))
        why = f"every value from {_plain(xs[0])} to {_plain(xs[-1])} is {'above' if above else 'below'} {goal}; try {'lower' if above == rising else 'higher'} ones"
        return why, [step] if step not in seen and xs[0] >= 0 else []
    return f"the share passes {goal} between two values, but none of them meets it in every battle: {vary} alone may not be enough", []


def fit_group(record: dict[str, Any], battles: list[dict[str, Any]], vary: str, goal: str, ask: Sequence[float] = ()) -> dict[str, Any]:
    """`ask`: values somebody else named. `asked` then says, in the same order, how often each gets the goal; None for one beyond the values played in every battle."""
    targets = record["targets"]["targets"]
    curves = [_cells(battles, vary, target["when"]) for target in targets]
    everything = [cell for cells in curves for cell in cells]
    spread, repeats = _spread(everything)
    result: dict[str, Any] = {"battles": sum(len(cell.shares) for cell in everything), "spread_of_equal_battles": round(math.sqrt(spread), 4) if repeats else None, "repeats": repeats,
                              "played": [{"when": target["when"], "shares": [{vary: _plain(cell.x), "battles": len(cell.shares), "share": round(cell.mean, 4)} for cell in cells]}
                                         for target, cells in zip(targets, curves, strict=True)]}
    if len({cell.x for cell in everything}) == 1:
        return {**result, "outcome": NOT_VARIED, "why": f"played at one {vary} only: something to compare with", "next": []}
    shared = set.intersection(*({cell.x for cell in cells} for cells in curves))
    if len(shared) < MIN_VALUES or repeats < MIN_REPEATS:
        why = f"{vary} was played at {len(shared)} value(s) in every battle of the targets, {MIN_VALUES} are needed" if len(shared) < MIN_VALUES \
            else f"{repeats} battle(s) were repeats, {MIN_REPEATS} are needed to know how far equal battles differ"
        return {**result, "outcome": NOT_ENOUGH, "why": why, "next": _missing_battles(targets, curves, vary)}
    curves = [[cell for cell in cells if cell.x in shared] for cells in curves]
    rising = sum(_bend(cells, True) for cells in curves) <= sum(_bend(cells, False) for cells in curves)
    bend, corners = sum(_bend(cells, rising) for cells in curves), sum(len(cells) - 1 for cells in curves)
    result["direction"] = "rises" if rising else "falls"
    if bend > 1e-12 and (not spread or bend / spread / corners > BENT):
        return {**result, "outcome": NO_CURVE, "why": f"the share neither only rises nor only falls with {vary}, so nothing between the played values can be said", "next": []}
    seen = _tried(targets, curves, rising, spread, repeats)
    sure = {x: seen[x]["ratings"][goal] / DRAWS for x in seen}
    best = max(sure.values())
    if ask:
        result["asked"] = [_chance_near(sure, value) for value in ask]
    if best < HOPELESS:
        why, further = _outside(seen, goal, rising, vary)
        return {**result, "outcome": NOT_REACHED, "why": why, "next": [{vary: _plain(x), "when": target["when"], "battles": REPEATS} for x in further for target in targets]}
    equals = [x for x in sorted(sure) if sure[x] == best]
    value = equals[len(equals) // 2]
    certain = [x for x in sorted(sure) if sure[x] >= SURE]
    played = next((len(cell.shares) for cell in curves[0] if cell.x == value), 0)
    doubts = [_doubt(counts) for counts in seen[value]["each"]]
    unsure = targets[doubts.index(max(doubts))]["when"]
    asked = [{"when": unsure, "why": "its rating is the least certain there"}] if best < SURE else [] if played else [{"when": target["when"], "why": "never played at this value"} for target in targets]
    return {**result, "outcome": PROPOSED if best >= SURE else LIKELY, vary: _plain(value), "sure": round(best, 3),
            "ratings": {name: round(count / DRAWS, 3) for name, count in seen[value]["ratings"].items() if count},
            "also_sure": [_plain(certain[0]), _plain(certain[-1])] if certain else None,
            "next": [{vary: _plain(value), "battles": REPEATS, **row} for row in asked]}


def _same(first: dict[str, Any], second: dict[str, Any]) -> bool:
    return json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def read_verdicts(path: Path) -> list[dict[str, Any]]:
    """BridgeForge's VERDICTS.jsonl: what people who played said, one line each."""
    rows = []
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as error:
        raise BalanceInputError(f"{path}: cannot be read: {error}") from None
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as error:
            raise BalanceInputError(f"{path}, line {number}: {error}") from None
        if not isinstance(row, dict) or row.get("verdict") not in VERDICTS or not isinstance(row.get("shares"), list) or not isinstance(row.get("subject"), str):
            raise BalanceInputError(f"{path}, line {number}: not a verdict")
        rows.append(row)
    return rows


def _newest(verdicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A person who thought again gave a new verdict on the same setting: the last one counts."""
    last = {json.dumps([row["subject"], row.get("settings"), row.get("when"), row.get("by")], sort_keys=True): row for row in verdicts}
    return list(last.values())


def _share_of(row: dict[str, Any]) -> tuple[dict[str, Any], float] | None:
    """The battle and the share a verdict is about. One given over several battles does not say which of them it means."""
    shares = [share for share in row["shares"] if isinstance(share, dict) and is_number(share.get("share"))]
    return (shares[0].get("when") or {}, float(shares[0]["share"])) if len(shares) == 1 else None


def _said(verdicts: list[dict[str, Any]], when: dict[str, Any]) -> dict[str, list[float]]:
    said: dict[str, list[float]] = {name: [] for name in VERDICTS}
    for row in verdicts:
        about = _share_of(row)
        if about and _same(about[0], when):
            said[row["verdict"]].append(about[1])
    return said


def learn_targets(record: dict[str, Any], verdicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For each battle, the shares people called too weak, right and too strong, beside the target file's own bounds: `right` is balanced
    or strong there (BridgeForge's rule). Verdicts on this subject count; with none, those on other subjects are carried over as a
    first guess, and it says so."""
    rows = []
    newest = _newest(verdicts)
    for target in record["targets"]["targets"]:
        source, said = "this subject", _said([row for row in newest if row["subject"] == record.get("subject")], target["when"])
        if not any(said.values()):
            source, said = "carried over from other subjects", _said([row for row in newest if row["subject"] != record.get("subject")], target["when"])
        if not any(said.values()):
            continue
        low, high = target["below"]["weak"], target["below"]["strong"]
        belongs = {share: "too-weak" if share < low else "right" if share < high else "too-strong" for shares in said.values() for share in shares}
        weak, right, strong = (said[name] for name in VERDICTS)
        crossed = bool((weak and (right or strong) and max(weak) >= min(right + strong)) or (right and strong and max(right) >= min(strong)))
        rows.append({"when": target["when"], "from": source, "verdicts": sum(map(len, said.values())), "right_now": [low, high],
                     "disagree": [f"{share:g} was called {name}" for name in VERDICTS for share in sorted(said[name]) if belongs[share] != name], "contradict_each_other": crossed,
                     "right_as_people_said": None if crossed else {"above": max(weak, default=None), "certainly": [min(right), max(right)] if right else None, "below": min(strong, default=None)}})
    return rows


def varied_number(record: dict[str, Any], vary: str | None, goal: str) -> str:
    """The number to look at, when the wanted rating exists and it is clear which number is meant."""
    if goal not in RATINGS:
        raise BalanceInputError(f"the goal must be one of {', '.join(RATINGS)}")
    numbers = numbers_of(record)
    if vary is not None and vary not in numbers:
        raise BalanceInputError(f"{vary} was not played at more than one value; there is {', '.join(numbers) or 'no such number'}")
    if vary is None and len(numbers) != 1:
        raise BalanceInputError(f"say which number to vary: {', '.join(numbers)}" if numbers else "no setting is a number that was played at more than one value")
    name = vary or numbers[0]
    if name in RESERVED:
        raise BalanceInputError(f"a number called {name} cannot be told from the result's own fields; rename it in the record")
    return name


def propose(record: dict[str, Any], *, vary: str | None = None, goal: str = "balanced", verdicts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    name = varied_number(record, vary, goal)
    return {"schema_version": 1, "kind": "balance-proposal", "subject": record.get("subject"), "mod": record.get("mod"), "mod_sha256": record.get("mod_sha256"), "game": record.get("game"),
            "runs": [run.get("run_id") for run in record.get("runs") or []], "goal": goal, "varied": name,
            "groups": [{"settings": json.loads(rest), **fit_group(record, battles, name, goal)} for rest, battles in groups_of(record, name).items()],
            "targets": learn_targets(record, verdicts or []), "verdicts_without_one_share": sum(_share_of(row) is None for row in _newest(verdicts or [])), "note": "An estimate from played battles (OBSERVED shares, PREDICTED ratings between them), not a judgement. Nothing was changed; a person decides, with an AI's opinion beside it if wanted (`balance-review`)."}


def in_words(values: dict[str, Any]) -> str:
    return ", ".join(f"{name} {value}" for name, value in values.items()) or "all battles"


def render(proposal: dict[str, Any]) -> str:
    vary = proposal["varied"]
    lines = [f"{proposal['subject']}: which {vary} is {proposal['goal']}?"]
    for group in proposal["groups"]:
        head = f"{in_words(group['settings'])}: "
        if group["outcome"] in (PROPOSED, LIKELY):
            head += f"{vary} {group[vary]}, {group['sure']:.0%} sure" + ("" if group["outcome"] == PROPOSED else " (not enough to rely on)")
        else:
            head += f"no proposal ({group['outcome']}): {group['why']}"
        lines += ["", head]
        if group.get("also_sure") and group["also_sure"][0] != group["also_sure"][1]:
            lines.append(f"  as sure: from {group['also_sure'][0]} to {group['also_sure'][1]}")
        lines += [f"  played, {in_words(row['when'])}: " + ", ".join(f"{share[vary]} -> {share['share']:.0%} ({share['battles']}x)" for share in row["shares"]) for row in group["played"]]
        lines += [f"  next: {vary} {row[vary]}, {in_words(row['when'])}, {row['battles']}x" + (f" ({row['why']})" if row.get("why") else "") for row in group["next"]]
    for row in proposal["targets"]:
        lines += ["", f"What people said about {in_words(row['when'])} ({row['from']}, {row['verdicts']} verdict(s)); a share from {row['right_now'][0]:g} to {row['right_now'][1]:g} counts as right now:"]
        lines += [f"  the bounds look wrong: {text}" for text in row["disagree"]] or ["  the bounds agree with them"]
        if row["contradict_each_other"]:
            lines.append("  the verdicts contradict each other, so no other bounds follow from them")
    if proposal["verdicts_without_one_share"]:
        lines += ["", f"{proposal['verdicts_without_one_share']} verdict(s) name no single measured share and were not used."]
    return "\n".join([*lines, "", proposal["note"]]) + "\n"
