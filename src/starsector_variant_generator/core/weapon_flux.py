"""The flux a weapon makes per second of sustained fire, worked out as the game works it out.

`weapon_data.csv` leaves "energy/second" blank for every weapon that fires shots; only beams state it. The game reads a blank cell as 0 and
computes the figure (javap of 0.98.5a-RC10 `com.fs.starfarer.loading.WeaponSpreadsheetLoader`, 2026-12-30):

- shots: (chargeup x energy/second + energy/shot x burst size x barrels) / (chargeup + chargedown + burst delay x (burst size - 1)),
  where barrels is the number of fire offsets for `barrelMode` LINKED, 2 for DUAL and 1 otherwise;
- burst beams (a burst size above 0 is the beam's duration): energy/second x (chargeup + duration) / (chargeup + chargedown + duration +
  burst delay);
- other beams: energy/second.

A weapon whose ammunition grows back ("ammo" and "ammo/sec") cannot keep that rate: over a long fight it makes its cost per shot, or per
burst of a beam, times "ammo/sec" (the game's getSustainedFluxPerSecond). The lower of the two is given. Ammunition that never grows back
changes nothing here. (For a weapon whose burst does less than 1 damage the game's tooltip shows another number, as it goes through flux
per damage; the flux it really makes is this one.)
"""
from __future__ import annotations

import math
from collections.abc import Mapping


def _number(row: Mapping[str, str], column: str, default: float = 0.0) -> float:
    """The cell as a number; blank is the default, as in the game. Raises ValueError on text."""
    text = (row.get(column) or "").strip()
    value = float(text) if text else default
    if not math.isfinite(value):
        raise ValueError(column)
    return value


def derived_flux_per_second(row: Mapping[str, str], spec: Mapping[str, str]) -> float | None:
    """The figure for a weapon's CSV row and the fields of its .wpn file, or None when they do not settle it."""
    try:
        per_second, per_shot = _number(row, "energy/second"), _number(row, "energy/shot")
        up, down, delay = _number(row, "chargeup"), _number(row, "chargedown"), _number(row, "burst delay")
        regrown = _number(row, "ammo/sec") if (row.get("ammo") or "").strip() else 0.0
        kind = spec.get("specClass", "").casefold()
        if kind == "beam":
            duration = _number(row, "burst size")
            cycle = up + down + duration + delay
            if duration <= 0 or cycle <= 0:
                return per_second
            return _sustained(per_second * (up + duration), cycle, regrown)
        if kind != "projectile":
            return None
        burst = int(_number(row, "burst size", 1.0))
        mode = spec.get("barrelMode", "").upper()
        barrels = int(spec.get("barrels", "1")) if mode == "LINKED" else 2 if mode == "DUAL" else 1
    except ValueError:
        return None
    cycle = up + down + delay * (burst - 1)
    cost = up * per_second + per_shot * burst * barrels
    if cost == 0:
        return 0.0
    return _sustained(cost, cycle, regrown / (burst * barrels)) if cycle > 0 and burst > 0 and barrels > 0 else None


def _sustained(cost: float, cycle: float, cycles_regrown: float) -> float:
    """Cost per second at the rate of fire, or at the rate the ammunition for a cycle grows back when that is slower."""
    return cost * min(1 / cycle, cycles_regrown) if cycles_regrown > 0 else cost / cycle
