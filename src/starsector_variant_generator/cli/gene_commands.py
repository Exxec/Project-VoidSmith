"""`gene-variants GENE --host MOD`: legal variants and a faction-knowledge proposal for an inserted gene (phase 58; BridgeForge 94.G5)."""
from __future__ import annotations

import argparse
import hashlib
import json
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
from starsector_variant_generator.core.safeio import atomic_write_json
from starsector_variant_generator.core.scanner import Scanner
from starsector_variant_generator.generation import gene_variants

COMMAND = "gene-variants"
EXIT_CODES = {gene_variants.PASS: 0, gene_variants.FAIL: 1, gene_variants.UNKNOWN: 3, gene_variants.NOT_RUN: 3}
LARGEST_MANIFEST = 32 * 1024 * 1024


def add_parsers(subparsers: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    made = subparsers.add_parser(COMMAND, help="For a gene BridgeForge inserted in a mod: legal variants for the mod's factions, checked again as written, and a faction-knowledge proposal; never edits the mod")
    made.add_argument("gene", type=Path, help="The gene's manifest (BridgeForge's gene.json, schema 4)")
    made.add_argument("--host", type=Path, required=True, help="The mod folder that holds the gene; read-only")
    made.add_argument("--faction-id", action="append", default=None, help="Make variants for this faction; repeatable (default: every faction the host has a file for)")
    made.add_argument("--context", choices=CONTEXTS, default="core", help="Choose equipment from the core data and the host only (default) or also from every enabled mod")
    made.add_argument("--max-candidates", type=int, default=3, help="Fits per hull and faction, 1 to 20 (default: 3)")
    made.add_argument("--max-hulls", type=int, default=5, help="For a weapon, wing or hull mod: hulls to try per faction, the host's own first (default: 5)")
    made.add_argument("--heuristic-set", default=DEFAULT_HEURISTIC_SET)
    made.add_argument("--game-version", help="The build at --starsector-path, for the evidence header")
    made.add_argument("--starsector-path", type=Path, required=True)
    made.add_argument("--output-dir", type=Path, default=Path("generated"), help="Results go to genes/<host>-<gene> below this folder (keep it local: they name mods)")


def _manifest(path: Path) -> tuple[dict[str, Any], bytes]:
    if path.stat().st_size > LARGEST_MANIFEST:
        raise ValueError(f"{path} is too large for a gene manifest")
    data = path.read_bytes()
    gene = json.loads(data.decode("utf-8"))
    problems = gene_manifest.validate(gene)
    if problems:
        raise ValueError(f"{path} is not a gene manifest VoidSmith reads: " + "; ".join(problems[:5]))
    return gene, data


def _drop_previous(folder: Path) -> None:
    """Remove the variants an earlier run wrote here, so a changed host can be judged again; one a person edited since stays."""
    report = folder / "legal-variants.json"
    if not report.is_file():
        return
    for row in json.loads(report.read_text(encoding="utf-8"))["rows"]:
        for variant in row["variants"]:
            path = (folder / variant["file"]).resolve()
            if path.is_relative_to(folder.resolve() / "data" / "variants") and path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == variant["sha256"]:
                path.unlink()


def _inputs(name: str, data: bytes, host: Path, registry: Registry, rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The manifest and each file of the host that defines a gene or a faction in the rows."""
    paths = set()
    for row in rows:
        gene = gene_variants.Gene(*row["gene"].split(":", 1))
        paths.add(getattr(registry, gene_variants.KINDS[gene.kind].entities).by_id[gene.id].source_path.resolve())
        paths |= {source.source_path.resolve() for source in (registry.factions.duplicates.get(row["faction"]) or [registry.factions.by_id[row["faction"]]])}
    own = sorted(path for path in paths if path.is_relative_to(host))
    return [{"role": "gene", "path": name, "sha256": hashlib.sha256(data).hexdigest()},
            *({"role": "host", "path": path.relative_to(host).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for path in own)]


def render(result: dict[str, Any], folder: Path) -> str:
    lines = [f"gene-variants {result['verdict']} (predicted from the files, not played)"]
    for row in result["rows"]:
        more = f"; {row['hulls_not_tried']} more hull(s) not tried" if row["hulls_not_tried"] else ""
        lines.append(f"  {row['gene']} for {row['faction']}: {row['outcome']}, {len(row['variants'])} legal variant(s) on {len(row['hulls_with_a_legal_fit'])} of {len(row['hulls_tried'])} hull(s){more}")
        lines += [f"    {reason}" for reason in row["reasons"][:5]]
    lines += [f"  left out: {text}" for text in result["left_out"]]
    return "\n".join([*lines, f"Results: {folder}"])


def run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """0 every faction has a legal variant; 1 one has none; 3 not decided or nothing to do; 2 unusable input."""
    if not 1 <= args.max_candidates <= 20 or args.max_hulls < 1:
        parser.error("--max-candidates is 1 to 20 and --max-hulls at least 1")
    info = resolve_dropped_mod(args.host, args.output_dir / "unused")
    host = (info.mod_root or args.host).resolve()
    if not host.is_dir() or not info.mod_id:
        parser.error(f"{args.host} is not a mod folder")
    if args.output_dir.resolve().is_relative_to(host):
        parser.error("--output-dir must not be inside the host mod; gene-variants never writes there")
    try:
        gene, data = _manifest(args.gene)
        config = AppConfig(args.starsector_path, args.output_dir, args.output_dir / "logs")
        scanner = Scanner(config.starsector_path, configure_logging(config.log_dir), cache_dir=config.output_dir / "cache", extra_mod_paths=(host,))
        scan = restrict_to_mod(scanner.scan(), host, args.context)
        registry = Registry.from_scan(scan)
        name = "".join(char if char.isalnum() or char in "-_" else "_" for char in info.mod_id)
        folder = args.output_dir / "genes" / f"{name}-{gene['identity'][:12]}"
        _drop_previous(folder)
        result = gene_variants.generate(gene, scan, registry, host, folder, factions=args.faction_id, heuristic_set=args.heuristic_set,
                                        limits=gene_variants.Limits(args.max_candidates, args.max_hulls))
        version = next((mod.version for mod in scan.mods if mod.path.resolve() == host), None)
        proposals = gene_variants.propose_knowledge(result, registry, host_id=info.mod_id, host_version=version, heuristic_set=args.heuristic_set,
                                                    today=datetime.now(UTC).date().isoformat())
        header = {"inputs": _inputs(args.gene.name, data, host, registry, result["rows"]), "verdict": result["verdict"], "version": __version__,
                  "game_version": args.game_version}
        about = {"host": {"mod_id": info.mod_id, "mod_version": version}, "context": args.context, "heuristic_set": args.heuristic_set}
        atomic_write_json(folder / "legal-variants.json", {**gene_manifest.evidence_header("legal-variants", gene, **header), **about, **result})
        atomic_write_json(folder / "faction-knowledge.json", {**gene_manifest.evidence_header("faction-knowledge-proposal", gene, **header), **about,
                                                              "approved": False, "proposals": proposals})
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
    print(render(result, folder))
    return EXIT_CODES[result["verdict"]]
