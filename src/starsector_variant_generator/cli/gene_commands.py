"""Commands about a gene BridgeForge put into another mod (phase 58).

`gene-variants GENE --host MOD`: legal variants and a faction-knowledge proposal (BridgeForge 94.G5).
`carrier-check GENE --host CARRIER`: whether the carrier's ships reach its factions' fleets, and what they add (94.G7).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from starsector_variant_generator import __version__
from starsector_variant_generator.analysis.check_mod import CONTEXTS, restrict_to_mod
from starsector_variant_generator.core import gene_manifest
from starsector_variant_generator.core.config import DEFAULT_HEURISTIC_SET, AppConfig
from starsector_variant_generator.core.logging import configure_logging
from starsector_variant_generator.core.mod_import import resolve_dropped_mod
from starsector_variant_generator.core.registry import Registry
from starsector_variant_generator.core.safeio import atomic_write_bytes, atomic_write_json
from starsector_variant_generator.core.scanner import Scanner
from starsector_variant_generator.core.models import ScanResult
from starsector_variant_generator.generation import carrier_fleet, gene_variants

VARIANTS, CARRIER = "gene-variants", "carrier-check"
COMMANDS = (VARIANTS, CARRIER)
REFINING_HEURISTIC_SET = "baseline_0.15"  # the first that counts installed vents, without which more vents never look better
EXIT_CODES = {gene_variants.PASS: 0, gene_variants.FAIL: 1, gene_variants.UNKNOWN: 3, gene_variants.NOT_RUN: 3}
LARGEST_MANIFEST = 32 * 1024 * 1024
READ_SUFFIXES = frozenset({".csv", ".ship", ".skin", ".variant", ".wpn", ".faction", ".json"})


def add_parsers(subparsers: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    made = subparsers.add_parser(VARIANTS, help="For a gene BridgeForge inserted in a mod: legal variants for the mod's factions, checked again as written, and a faction-knowledge proposal; never edits the mod")
    _shared(made)
    made.add_argument("--faction-id", action="append", default=None, help="Make variants for this faction; repeatable (default: every faction the host has a file for)")
    made.add_argument("--max-candidates", type=int, default=3, help="Fits per hull and faction, 1 to 20 (default: 3)")
    made.add_argument("--max-hulls", type=int, default=5, help="For a weapon, wing or hull mod: hulls to try per faction, the host's own first (default: 5)")
    made.add_argument("--max-changes", type=int, default=10, help="Changes that may be made to a fit to raise its predicted score, 0 to 20, where the same gun swapped in every slot that holds it is one change; 0 keeps the fits as first made (default: 10)")
    made.set_defaults(heuristic_set=REFINING_HEURISTIC_SET)
    _shared(subparsers.add_parser(CARRIER, help="For a mod BridgeForge composed: whether each of its ships reaches its factions' fleets, and which roles and gaps they fill; read-only"))


def _shared(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("gene", type=Path, help="The gene's manifest (BridgeForge's gene.json, schema 4)")
    parser.add_argument("--host", type=Path, required=True, help="The mod folder that holds the gene; read-only")
    parser.add_argument("--context", choices=CONTEXTS, default="core", help="Judge against the core data and the host only (default) or also every enabled mod")
    parser.add_argument("--heuristic-set", default=DEFAULT_HEURISTIC_SET)
    parser.add_argument("--game-version", help="The build at --starsector-path, for the evidence header")
    parser.add_argument("--starsector-path", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("generated"), help="Results go to genes/<host>-<gene> below this folder (keep it local: they name mods)")


def _manifest(path: Path) -> tuple[dict[str, Any], bytes]:
    if path.stat().st_size > LARGEST_MANIFEST:
        raise ValueError(f"{path} is too large for a gene manifest")
    data = path.read_bytes()
    gene = json.loads(data.decode("utf-8"))
    problems = gene_manifest.validate(gene)
    if problems:
        raise ValueError(f"{path} is not a gene manifest VoidSmith reads: " + "; ".join(problems[:5]))
    return gene, data


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _own_files(folder: Path) -> list[Path]:
    """The variants an earlier run wrote here and nobody has edited since."""
    report = folder / "legal-variants.json"
    if not report.is_file():
        return []
    named = {(folder / variant["file"]).resolve(): variant["sha256"] for row in json.loads(report.read_text(encoding="utf-8"))["rows"] for variant in row["variants"]}
    return [path for path, digest in named.items()
            if path.is_relative_to(folder.resolve() / "data" / "variants") and path.is_file() and _sha256(path) == digest]


def _install(staged: Path, folder: Path) -> None:
    """Put a finished run's variants in place of the last run's. A file a person edited stops it before anything is changed."""
    own = _own_files(folder)
    new = {path: (folder / path.relative_to(staged)).resolve() for path in sorted(staged.rglob("*.variant"))}
    for path, target in new.items():
        if target.exists() and target not in own and _sha256(target) != _sha256(path):
            raise ValueError(f"{target} was changed since it was written; move it away and run again")
    for path in own:
        path.unlink()
    for path, target in new.items():
        atomic_write_bytes(target, path.read_bytes())


def _inputs(name: str, data: bytes, host: Path) -> list[dict[str, str]]:
    """The manifest and every file of the host a fit, its legality or a fleet role can depend on."""
    below = host / "data"
    found = [host / "mod_info.json", *(path for part in ("hulls", "variants", "weapons", "fighters", "hullmods", "world/factions") for path in (below / part).rglob("*"))]
    own = sorted(path for path in found if path.is_file() and path.suffix.casefold() in READ_SUFFIXES)
    return [{"role": "gene", "path": name, "sha256": hashlib.sha256(data).hexdigest()},
            *({"role": "host", "path": path.relative_to(host).as_posix(), "sha256": _sha256(path)} for path in own)]


def render(result: dict[str, Any], folder: Path) -> str:
    lines = [f"gene-variants {result['verdict']} (predicted from the files, not played)"]
    for row in result["rows"]:
        more = f"; {row['hulls_not_tried']} more hull(s) not tried" if row["hulls_not_tried"] else ""
        lines.append(f"  {row['gene']} for {row['faction']}: {row['outcome']}, {len(row['variants'])} legal variant(s) on {len(row['hulls_with_a_legal_fit'])} of {len(row['hulls_tried'])} hull(s){more}")
        lines += [f"    {best['rank']}. {best['variant']}: predicted {best['predicted_score']} (before refining {best['refined']['score_before']}, {len(best['refined']['changes'])} change(s))"
                  for best in row["variants"][:3]]
        lines += [f"    {reason}" for reason in row["reasons"][:5]]
    lines += [f"  left out: {text}" for text in result["left_out"]]
    return "\n".join([*lines, f"Results: {folder}"])


@dataclass(frozen=True)
class _Loaded:
    """The manifest, the host and the scan both commands work on, and where their results go."""

    gene: dict[str, Any]
    data: bytes
    host: Path
    mod_id: str
    version: str | None
    core: Path
    scan: ScanResult
    registry: Registry
    folder: Path


def _load(args: argparse.Namespace) -> _Loaded:
    if not args.host.is_dir():  # an archive would be unpacked, and this command writes only its results
        raise ValueError(f"{args.host} is not a mod folder")
    info = resolve_dropped_mod(args.host, args.output_dir)
    host = (info.mod_root or args.host).resolve()
    if not info.mod_id:
        raise ValueError(f"{args.host} is not a mod folder")
    if args.output_dir.resolve().is_relative_to(host):
        raise ValueError(f"--output-dir must not be inside the host mod; {args.command} never writes there")
    if args.output_dir.resolve().is_relative_to(args.starsector_path.resolve()):
        raise ValueError(f"--output-dir must not be inside the game's folder; {args.command} never writes there")
    gene, data = _manifest(args.gene)
    config = AppConfig(args.starsector_path, args.output_dir, args.output_dir / "logs")
    scanner = Scanner(config.starsector_path, configure_logging(config.log_dir), cache_dir=config.output_dir / "cache", extra_mod_paths=(host,))
    scan = restrict_to_mod(scanner.scan(), host, args.context)
    name = "".join(char if char.isalnum() or char in "-_" else "_" for char in info.mod_id)
    folder = args.output_dir / "genes" / f"{name}-{gene['identity'][:12]}"
    if not (folder / "data" / "variants").resolve().is_relative_to(args.output_dir.resolve()):
        raise ValueError(f"{folder} leads out of --output-dir; {args.command} writes nowhere else")
    version = next((mod.version for mod in scan.mods if mod.path.resolve() == host), None)
    core = next(mod.path for mod in scan.mods if mod.mod_id == "core")
    return _Loaded(gene, data, host, info.mod_id, version, core, scan, Registry.from_scan(scan), folder)


def _evidence(kind: str, args: argparse.Namespace, loaded: _Loaded, inputs: list[dict[str, str]], verdict: str) -> dict[str, Any]:
    header = gene_manifest.evidence_header(kind, loaded.gene, inputs=inputs, verdict=verdict, version=__version__, game_version=args.game_version)
    return {**header, "host": {"mod_id": loaded.mod_id, "mod_version": loaded.version}, "context": args.context, "heuristic_set": args.heuristic_set}


def _gene_variants(args: argparse.Namespace) -> tuple[str, str]:
    if not 1 <= args.max_candidates <= 20 or args.max_hulls < 1 or not 0 <= args.max_changes <= 20:
        raise ValueError("--max-candidates is 1 to 20, --max-hulls at least 1 and --max-changes 0 to 20")
    loaded = _load(args)
    with tempfile.TemporaryDirectory(dir=args.output_dir) as made:  # nothing in the results folder changes unless the whole run succeeds
        staged = Path(made)
        result = gene_variants.generate(loaded.gene, loaded.scan, loaded.registry, loaded.host, staged, factions=args.faction_id, heuristic_set=args.heuristic_set,
                                        limits=gene_variants.Limits(args.max_candidates, args.max_hulls, args.max_changes))
        proposals = gene_variants.propose_knowledge(result, loaded.registry, host_id=loaded.mod_id, host_version=loaded.version, heuristic_set=args.heuristic_set,
                                                    today=datetime.now(UTC).date().isoformat())
        inputs = _inputs(args.gene.name, loaded.data, loaded.host)
        _install(staged, loaded.folder)
    atomic_write_json(loaded.folder / "legal-variants.json", {**_evidence("legal-variants", args, loaded, inputs, result["verdict"]), **result})
    atomic_write_json(loaded.folder / "faction-knowledge.json", {**_evidence("faction-knowledge-proposal", args, loaded, inputs, result["verdict"]),
                                                                 "approved": False, "proposals": proposals})
    return result["verdict"], render(result, loaded.folder)


def _carrier_check(args: argparse.Namespace) -> tuple[str, str]:
    loaded = _load(args)
    result = carrier_fleet.check(loaded.gene, loaded.scan, loaded.registry, loaded.host, loaded.core, heuristic_set=args.heuristic_set, context=args.context)
    inputs = _inputs(args.gene.name, loaded.data, loaded.host)
    report = loaded.folder / "carrier-fleet.json"
    atomic_write_json(report, {**_evidence("carrier-fleet", args, loaded, inputs, result["verdict"]), **result})
    return result["verdict"], carrier_fleet.render(result) + f"\nResult: {report}"


def run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """0 PASS; 1 FAIL; 3 not decided or nothing to do; 2 unusable input."""
    try:
        verdict, text = (_gene_variants if args.command == VARIANTS else _carrier_check)(args)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
    print(text)
    return EXIT_CODES[verdict]
