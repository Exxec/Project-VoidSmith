# VoidSmith Developer Guide

## Scope and authority

Read `AGENTS.md` first, then the formal/schema/engine documents named there.
The core is offline, deterministic, explainable, and source-read-only. Do not
commit Starsector/mod data, extracted reports, entity lists, or real benchmarks.

Implementation and tests are authoritative for implemented behavior. The root
`ROADMAP.md` is authoritative for the current plan; remove or update older
historical status notes when they no longer add useful context.

## Architecture and data flow

```text
installed core + mods (read-only)
  -> Scanner/parsers -> ScanResult + provenance/warnings
  -> Registry (duplicate/reference/dependency resolution)
  -> classifiers / analyzers / validation
  -> generation, refit, faction recommendations, reports, GUI/API
  -> configured output only (reports, cache, logs, exports)
```

Key boundaries:

- `parsers/`: untrusted CSV/JSON/HJSON/ship/skin/variant input normalization.
- `core/models.py`: normalized entities and scan results.
- `core/registry.py`: deterministic entity indexes, dependency checks, duplicate
  identity, and declared-reference trace resolution.
- `validation/`: only owner of `LEGAL`, `ILLEGAL`, and `NOT_DETERMINABLE`.
- `analysis/`: classifiers and evidence-bound derived analysis.
- `generation/`, `scoring/`, `profiles/`: candidate construction and quality.
- `output/`: reports, manifests, staleness, and compatibility-mod writer.
- `gui/`: PySide6 presentation calling API/backend services; never a rules
  engine.

## Normalization, evidence, and provenance

Parsers preserve raw evidence alongside typed fields. Use
`parsers.common.parse_int`/`parse_float` for parsed numeric data; malformed
values produce structured parse warnings instead of raising. Unknown data must
stay absent/unknown, never become a favorable zero.

Use `EvidenceClass`/`EvidenceRecord` where a producer makes a claim. The
important distinction is direct parsed data, local static source, adapter model,
curated guidance, reviewer evidence, inference, and unknown/conflict. Manual
overrides supplement non-legality metadata only and cannot bypass validation.

## Registry identity and references

`EntityIndex` retains duplicate IDs. Hullmod duplicate identity is separately
reported as `DUPLICATE_IDENTICAL` or `DUPLICATE_DIVERGENT` with semantic hashes.
Identical definitions are canonicalized (core preferred) while retaining
provenance. Divergent definitions remain global conflicts.

For a variant hullmod reference, `Registry.trace_reference()` applies declared
provenance scope: same mod, one declared dependency, then unique core fallback.
Unrelated definitions are recorded as shadowed `NOT_CONTEXT_RELEVANT` entries.
Multiple relevant divergent definitions are `AMBIGUOUS_CONFLICT`. This is
declared-reference resolution, not a model of Starsector's runtime-effective
load order.

## Heuristics, caches, and invalidation

All tunable shipped heuristics live in `core/heuristics.py` as named versioned
sets. Propagate `heuristic_set` through generation, scoring, recommendation,
cache fingerprints, reports, and output metadata. New released tuning requires
rationale, documentation, regression coverage, and a new set identifier.

The scanner stores per-source normalized snapshots only under the configured
output cache. Result caching uses exact context fingerprints: consumed entities,
heuristic set, constraints, packs, adapters, and overrides. Report fragments
fail closed on version/fingerprint mismatches. `analysis_reports.py` has its own
report schema version and local-Java source fingerprinting.

## Static mechanics and structural analysis

`analysis/hullmod_static_analysis.py` reads local Java source only. It records
recognized API effects, unsupported resolvable-accessor expressions, unknown
script portions, source association, and availability state. It never executes
scripts or decompiles JARs. A declared class with JARs but no readable matching
source is `COMPILED_ONLY_SCRIPT`.

Composite records in `analysis/composite_hulls.py` preserve parent/module
relationships as `STRUCTURAL_ONLY`. Never aggregate module weapons, shields,
systems, durability, or legality into a parent without a dedicated evidence
contract.

`analysis/combat_entity.py` separates structural entity kind from deployment;
`analysis/combat_doctrine.py` is an experimental, advisory six-axis profile:
battlefield function, engagement position, tactical style, tempo, commitment,
and fleet dependence. The axes are multi-valued and evidence-bound rather than
a replacement for one large role enum.

Neither classification system changes legality. Hull size describes geometry;
entity kind describes what an entity is; deployment records what is actually
known about how it enters combat; doctrine describes supported warfare posture.
Do not promote custom AI, fighter geometry, names, flavor text, or unsupported
script behavior into runtime behavior.

## Recommendations, confidence, and calibration

Gap recommendations have separate Native, Retrofit, and Acquisition legs.
Legality filters candidates before scoring. Recommendation score and confidence
are distinct. `RecommendationAudit` is shared by rank and Why-Not paths to
prevent drift. Structural eligibility is separate from legality.

Calibration modules consume local hash-bound fixtures/observations and compare
registered heuristics. They do not automatically modify heuristic values. Real
mod/local benchmark manifests remain ignored user data.

For unfamiliar mods, begin with generic qualification before proposing an
adapter. Record what is understood, partial, compiled-only, structurally
unsupported, or runtime-dependent. Fix recurring generic weaknesses in the core
when evidence supports it; add a mod-specific adapter only for genuinely
mod-specific semantics. A lower interpretation percentage is acceptable when
unknown behavior is preserved honestly.

## API, CLI, GUI, and tests

`api.py` is the service boundary used by the CLI and GUI. Keep CLI orchestration
thin and serialize dataclasses through explicit API/result payload helpers where
caches need round trips. CLI commands are implemented in `cli/main.py`, with
`validate-all`, `acceptance`, `check-mod` and `vanilla-diff` in `cli/automation_commands.py`,
`calibration` in `cli/calibration_commands.py`, `balance-propose` in `cli/balance_commands.py`,
`balance-review` in `cli/balance_review_commands.py`, and `gene-variants` and `carrier-check` in
`cli/gene_commands.py`; run `voidsmith --help` and
per-command `--help` before documenting or changing options (a grammar change
also changes `tests/cli_golden.json`, see below).

The GUI entry point is `voidsmith-gui`. Keep scan/generation work off the UI
thread. `gui/resources.py` resolves art only beneath a scanned source root;
the canvas maps sprite texture dimensions into `.ship` geometry coordinates.

Run the portable suite (the GUI tests need the `gui` extra and skip without
PySide6; set `QT_QPA_PLATFORM=offscreen` on a headless host):

```powershell
uv run --no-project --with-editable ".[gui]" python -m unittest discover -s tests -v
```

Use synthetic fixtures in `tests/fixtures/` for portable coverage. Local real
qualification/audit outputs belong below ignored `generated/`. Add focused
parser, registry, validator, adapter/analyzer, scoring, and GUI tests when a
change crosses those boundaries.

## Automation commands, safe I/O and CI gates

Built from `docs/AUTOMATION_PLAN.md` (V0 to V4); `ROADMAP.md` records limits and the steps that need a real install.

- **`validate-all`** (`cli/automation_commands.py`, `api.run_validate_all`, `analysis/validate_all.py`): every `.variant`
  goes through `validation/legality.py`; the module only groups results by finding code and by source (`core`, `mod:<id>`).
  Runtime severity comes from the `RUNTIME_SEVERITY` table (missing weapon: fatal at New Game; missing hull mod: dropped
  silently, BridgeForge RC8 evidence dated 2026-09-27); every other code is `NOT_RECORDED`. Add a severity only with a dated
  evidence row. Writes `reports/validate_all.json` and `.md` through `safeio`; exit 1 if any variant is `ILLEGAL`.
- **`acceptance`** (`analysis/acceptance_baseline.py` wrapping `analysis/mod_acceptance.py`, whose classification rules are
  unchanged): chunked audit with a progress line per mod and a resumable `*.partial.jsonl` checkpoint whose header names the
  inputs. A baseline file is written only by `--write-baseline`. Exit 1 on a regression; the informational codes
  `UNKNOWN_HULLMOD_EFFECTS` and `ADAPTER_MODELED_HULLMODS_USED` never count as one.
- **`check-mod MOD_PATH`** (`analysis/check_mod.py`): scans the one folder as an extra source, restricts entities to it (context
  `core` by default, or `enabled`), runs the `validate-all` logic and the parse-failure locator, and returns a
  `check-mod-0.1` JSON verdict: `FAIL` (exit 2), `REVIEW` (exit 1), `PASS` (exit 0). It identifies the mod by folder, refuses an
  `--output` inside the mod folder, and never writes to the mod.
- **`vanilla-diff --old A --new B`** (`analysis/vanilla_diff.py`): scans each build's `starsector-core` alone (no `mods/`) with the existing
  `Scanner`, diffs the raw CSV row plus parsed built-ins and mounts per entity id, reads ship systems from `ship_systems.csv` and `.system`
  files, compares `settings.json` against `adapters/vanilla` constants, and searches `--affects-path` folders for whole-token ids
  of removed or changed entities. Read-only; `--output` inside an install is refused.
- **Scan diagnostics**: `scan` adds `parse_failures` (`analysis/parse_diagnostics.py`: the parser's own line and column, the last
  good token, and a string- and comment-aware pass over the raw file for the first bracket-depth error) and `stale_enabled_mods`
  (`analysis/stale_enabled_mods.py`: deterministic closest-folder hint, never edits `enabled_mods.json`) to the scan report. Both
  CLI and GUI render them through `api.scan_diagnostic_lines`; the GUI shows them in the read-only **Data / Analysis > Diagnostics**
  tab. Keep any new rendering in `api.py`, not in the GUI.
- **`calibration resolve | triage | alias add | approve | propose`** (`cli/calibration_commands.py`, `analysis/calibration_review.py`,
  `analysis/calibration_propose.py`): every sheet path must be under the generated folder (calibration data names real entities and
  is never tracked). `resolve` writes a new sheet with `equipment_ok`, `legality`, `ready_for_review`; `triage` groups the rows that are not
  ready by reason; `alias add` records a name's id for the next `resolve`; `approve` needs
  `--reviewer`, accepts only ready rows and appends to an `.approvals.jsonl` log; `propose` measures registered heuristic sets
  against APPROVED rows only and writes an unregistered candidate stub. Nothing here registers or tunes a heuristic set
  (`AGENTS.md` section 8).
- **`balance-propose`, `balance-review`** (`analysis/balance_fit.py`, `analysis/balance_scenario.py`, `analysis/balance_review.py`):
  learn from battles BridgeForge played and keep what a person decided; no mod is changed.
- **`gene-variants`, `carrier-check`** (`core/gene_manifest.py`, `generation/gene_variants.py`, `generation/gene_refine.py`,
  `generation/carrier_fleet.py`): read BridgeForge's `gene.json`, whose contract hash is pinned in
  `bridgeforge-pins/gene-contract.sha256`; the host mod is never written.
- **Save Workshop** (`campaign/`, `gui/save_workshop.py`): `campaign/overage.py` builds `EditPlan.overage_preview` from the recorded
  rows RC8-34 and RC8-35 (cost per unit over, cap, worst ratio and burn formula; RC8-36 is cited for the saved figures). It is
  presentation only: it never changes an outcome, and an over-capacity change stays `NOT_DETERMINABLE` and unwritten. The GUI
  **Write edited copy** button is enabled only for a current plan whose changes are all `ACCEPTED`, with a safe output directory;
  it calls `api.run_save_edit_write`, then `api.run_save_verify_copy`, on a `SaveWorker` thread. The capacity opt-in never
  enables a write. Settings / Export keeps the whole workspace off by default.
- **`core/safeio.py`**: `atomic_write_text/bytes/json` (temp file in the same folder, `os.replace`) and `safe_rmtree` /
  `safe_unlink`, which refuse paths outside the roots you pass, the roots themselves, symlinks and Windows junctions. Use them for
  every file write and delete in `src/`. `tests/test_safeio_ratchet.py` counts bare `.write_text(`, `.write_bytes(` and `rmtree(`
  per file against `tests/safeio_baseline.json` (currently empty); the baseline may only shrink.
- **Bounded archive import** (`core/mod_import.py`): before extracting, a zip entry over 200 MB uncompressed, a total over 2 GB, a
  compression ratio over 100 (entries over 1 MB), a symlink entry, or a link or junction target is refused; real bytes are counted
  while extracting.
- **CI gates** (`.github/workflows/tests.yml`): the `unittest` job (Ubuntu, Python 3.15, plus `python -m build`), a
  Windows job (suite and GUI smoke test), and a `static-analysis` job running `ruff check src tests tools` and `mypy src`. Ruff
  selects `E9`, `F` and `B` with `B008` ignored (`[tool.ruff.lint]` in `pyproject.toml`); mypy is run over the whole source tree and
  must stay at zero errors. `tests/test_cli_golden.py` hashes each command's argparse grammar into `tests/cli_golden.json`; a
  deliberate CLI change is regenerated with `python -m tests.test_cli_golden --write` and explained in the commit. The hash is over
  the parser structure, not the rendered help, because argparse renders usage differently across Python versions.
  `.gitattributes` keeps LF line endings (batch files CRLF).

Before a commit, run the same checks CI runs:

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
uv run --no-project --with-editable ".[gui]" python -m unittest discover -s tests
uv run --no-project --with ruff ruff check src tests tools
uv run --no-project --with mypy mypy src
```

## Build and release

`tools/build_gui_exe.ps1` makes a local
one-file GUI build. `tools/build_portable_release.ps1` produces the portable
PyInstaller onedir/zip release. Both use locked/offline dependencies by default
and package no game/mod data. The one-file script bumps the patch version and
matching local lock metadata by default (`-NoVersionBump` opts out); the
portable-release script uses an explicit `-Version` or the version already in
`pyproject.toml`.

The one-file build is safe to run while the previous `dist/VoidSmith.exe` is
open. It first stages PyInstaller output under `build/onefile-dist`, then
publishes a new `dist/VoidSmith-<version>.exe` (adding `-rebuildN` if that
versioned artifact already exists). Updating the legacy `VoidSmith.exe` path
is best-effort: a Windows file lock leaves the running copy untouched and does
not fail the newly published build.

Before release, run tests, build through the appropriate script, and inspect
the generated manifest/artifact. Do not add source data, logs, cache databases,
or generated reports to distribution.

## Documentation consistency audit (2026-08-26; refreshed 2026-10-18)

The 2026-10-18 refresh re-checked every command, option, GUI label and status in the tracked guides against `voidsmith --help`, the
per-command `--help` output and the code, after the automation plan was implemented. The list below is the 2026-08-26 audit, kept as is.

Verified from code/tests: CLI command names/options in `cli/main.py`, entry
points in `pyproject.toml`, GUI workspace/button labels in `gui/main_window.py`,
`AppConfig` TOML fields, output-root report/cache/log behavior, and build
scripts named above.

Items requiring follow-up rather than a claim of support:

- GUI availability depends on the optional PySide6 dependency and local display
  environment; this guide does not assert a packaged binary is present.
- Historical notes that retain older test counts or planned language should be
  treated as non-authoritative and removed when no longer useful.
- Exact report filenames vary by command/entity and are intentionally not all
  enumerated here; CLI output reports the actual path.
- Runtime mod load-order override semantics, system-spawn deployment, and
  custom AI behavior cannot be verified statically and remain unsupported.


## Structural refactor V1

Recommendation implementations live under `analysis/gap/`; `analysis/gap_recommendation.py` remains the established
import facade. Keep models and shared ranking below the three search legs; orchestration, explanations, cache conversion
and scenario options remain separate responsibilities. Preserve the current ranking and evidence contracts.

`gui/main_window.py` owns the Qt window, initialization and background-worker lifetime. Its `window_layout`, `window_scan`,
`window_fitting`, `window_retrofits`, `window_faction` and `window_advisors` helpers operate on that same window and call
backend/API services. Catalog query implementations live in `api_queries.py` and are re-exported from `api.py`.
Validation and review status: [REFACTOR_V1_AUDIT.md](REFACTOR_V1_AUDIT.md).
