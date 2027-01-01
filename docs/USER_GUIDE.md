# VoidSmith User Guide

## What VoidSmith does

VoidSmith analyzes locally installed Starsector core/mod data and produces
explainable ship fits, refit suggestions, and faction capability reports. It is
an offline, deterministic assistant, not a combat simulator. It reads source
data only; generated output is written below your selected output folder.

### How to think about a VoidSmith result

VoidSmith intentionally keeps three questions separate:

1. **Is the fit legal?** This is answered only by supported hard validation.
2. **How well does the fit match the requested role or scenario?** This is the
   recommendation score.
3. **How complete is the evidence behind that judgment?** This is confidence.

That separation matters most with modded content. A ship can receive a useful,
legal recommendation even when one scripted hullmod remains unknown; the
unknown is reported instead of being treated as a favorable zero.

### Support status

| Area | Status | What that means now |
| --- | --- | --- |
| Scanning and normalized data | Supported | Core/enabled mods, plus optional extra mods, are scanned without changing sources. |
| Normal ship legality and fitting | Supported | Mounts, OP, bays, built-ins, vents/caps, and documented references are checked. |
| Build generation/export | Supported | Bounded deterministic legal candidates and compatibility-mod export. |
| Refit | Supported/partial | Minimal legality repair and several quality modes; unsupported quality modes are rejected. |
| Faction capability and Why-Not | Supported | Native, retrofit, and acquisition legs, score/confidence, and explanation paths. |
| Scripts and custom mechanics | Partial | Static metadata and local readable Java can be analyzed; unknown remainder stays unknown. |
| Modules, stations, fighter-like hulls | Partial | Structure is recognized; aggregate combat behavior is not modeled. |
| AI/player behavior | Partial | Static suitability signals/evidence can be shown; runtime AI is never guessed. |
| Warfare posture and entity labels | Experimental | Advisory scored profiles; they do not yet change recommendation ranking. |

### What happens with an unfamiliar mod

VoidSmith does not require a mod-specific guide or adapter before it can attempt
analysis. Conventional hulls are handled from parsed mechanics and structure.
When a mod introduces unusual entities or scripts, the program degrades
conservatively: ordinary supported mechanics remain usable, known portions of
partially understood scripts are preserved, and opaque or compiled-only behavior
remains unknown. Fighter-like, module, composite, or otherwise structurally
unsupported entities can be excluded from ordinary recommendation pools without
being declared illegal. Custom combat AI can be detected as evidence without
inventing its runtime behavior.

"Partial support" is therefore usually a documented confidence boundary, not a
parser failure.

## Scanning your installation

In the GUI choose **Settings / Export**, select the installation and output
folder, then use **Scan Installed Data**. The scan is read-only. Reports,
caches, and logs remain under the output folder. The GUI can also receive a mod
folder or archive by drag-and-drop; it is treated as an extra source and is not
installed or modified.

Console equivalent:

```powershell
voidsmith scan --starsector-path C:\Starsector --output-dir D:\VoidSmithOutput
```

Use `--all-installed-mods` for a read-only diagnostic that includes disabled
installed mods. Use `--summary-only` when you want scan/cache/impact summaries
without optional per-entity analysis reports.

The scanner records parser warnings rather than crashing on malformed optional
numbers. A malformed mod file can still appear in errors; it is not silently
rewritten. See Automated checks below for the located parse-failure and
missing-mod lines that `scan` prints.

## Ships, variants, and legality

The **Ships** workspace displays scanned hulls and a fitting canvas. Selecting
a mount uses backend legality filtering; built-in mounts are shown but are not
editable. If art is unavailable, the canvas uses a geometry outline. Mount
markers are based on parsed `.ship` geometry, not hardcoded locations.

`voidsmith validate VARIANT_ID --starsector-path C:\Starsector` validates an
existing variant. `analyze-variant` adds quality and available derived stats:

```powershell
voidsmith analyze-variant VARIANT_ID --profile LINE_BRAWLER `
  --flux-mode BALANCED --starsector-path C:\Starsector
```

Legality is deliberately separate from quality:

- `LEGAL`: all supported hard checks pass.
- `ILLEGAL`: a supported hard check fails.
- `NOT_DETERMINABLE`: required legality depends on unavailable evidence.

Warnings such as weak flux, incomplete script coverage, or a role mismatch do
not make a legal build illegal.

## Generating a build

Generation fills normal supported mounts conservatively, can select supported
hullmods/fighter wings, allocates vents/capacitors, validates the result, and
scores legal candidates. It produces a bounded shortlist rather than an
exhaustive combinatorial search.

```powershell
voidsmith generate HULL_ID --profile LINE_ARTILLERY --mode guided `
  --faction-id hegemony --faction-mode FACTION_PLUS `
  --flux-mode SAFE --max-candidates 5 --search-depth 2 `
  --starsector-path C:\Starsector --output-dir generated
```

Available modes are `beginner`, `guided`, and `advanced`. Flux targets are
`SAFE`, `BALANCED`, and `AGGRESSIVE`. `STRICT_FACTION`, `FACTION_PLUS`, and
`UNRESTRICTED` control access policy; they never override legality.

Without `--profile`, generation may explore a bounded number of inferred build
paths (`--build-alternatives`). `voidsmith list-profiles` lists the current
quality profiles.

### Confidence, unknown effects, and omissions

Every recommendation keeps confidence separate from its recommendation score.
Confidence is reduced by incomplete data/evidence; it is not a hidden score
penalty pretending a build is illegal.

`UNKNOWN_SCRIPTED_EFFECT` means a hullmod/system/other mechanic could not be
reliably modeled from static data or readable local Java. `COMPILED_ONLY_SCRIPT`
means a declared script has JAR artifacts but no readable matching source; no
JAR is executed or decompiled.

Complex hull slots may produce `STRUCTURAL_SLOT_OMITTED` for a station module,
launch bay, or fixed built-in slot. This is distinct from
`UNSUPPORTED_MOUNT_SEMANTICS`. The generator leaves these alone rather than
inventing a fit.

## Refit / Repair Assistant

The **Retrofits** workspace can suggest a legality repair or a limited quality
improvement. Source variants remain read-only; the result is a suggested new
variant.

```powershell
voidsmith refit VARIANT_ID --mode FIX_LEGALITY --lock-mount "WS 001" `
  --substitution-mode adaptive --faction-id hegemony `
  --starsector-path C:\Starsector
```

Quality modes are `REDUCE_FLUX`, `IMPROVE_ROLE_MATCH`, `IMPROVE_LOGISTICS`, and
`BALANCED_IMPROVEMENT`; they require `--profile`. Locks are repeatable:
`--lock-mount`, `--lock-hullmod`, and `--lock-wing`. For legality repair,
substitution can be `cheapest`, `exact`, `starsector_style`, or `adaptive`.
`exact` never substitutes.

## Factions, gaps, and Why-Not

The **Faction** workspace reports a faction's parsed known hull capability,
doctrine evidence from existing variants, and detected gaps. Recommendation
results distinguish:

- `NATIVE`: a hull already known by the faction;
- `RETROFIT`: an existing variant improved with bounded changes;
- `ACQUISITION`: a non-native candidate with access/affinity context.

```powershell
voidsmith recommend faction_id --no-foreign-hulls `
  --exclude-experimental-builds --campaign-stage MID `
  --starsector-path C:\Starsector

voidsmith why-not faction_id LINE_BRAWLER HULL_ID `
  --build-archetype TANK --starsector-path C:\Starsector
```

Why-Not uses the same ranking/audit context as recommendation generation. It
can tell you whether a hull was ineligible, below cutoff, displaced by
diversity, or not considered for a supported reason.

Knowledge packs are optional advisory files (`--knowledge-pack`). They may
affect guidance, access affinity, and confidence, never hard legality.

### Fleet Support and Scenario Advisor

Fleet Support holds the ships you select fixed and ranks individual additions
that complement their visible mechanical gaps. It does not choose fleet size,
replace ships, inspect inventory, or simulate battles.

The Scenario Advisor can assess a generic objective template or a user-declared
capability target against that locked selection. Its alignment is static and
evidence-bound: it can identify useful complementary needs and hand them to
Fleet Support, but it does not predict a battle outcome.

## Entity type, composite ships, and warfare posture

The Data/Analysis surfaces distinguish ordinary ships from composite parents,
modules, fighter-like hulls, unboardable entities, and explicit mech/drone/
strikecraft hints. `CombatEntityKind` says what an entity is; `DeploymentModel`
says how much deployment evidence is known. Fighter-sized geometry alone does
not prove wing membership.

Ordinary recommendation pools exclude fighter-like and module/composite
entities because their independent or aggregate fitting semantics are not fully
modeled. This is an eligibility boundary, not a legality verdict.

The experimental six-axis warfare profile reports six independent scored axes:
battlefield function, engagement position, tactical style, tempo, commitment,
and fleet dependence. The profile is multi-valued rather than a single hard
class. It only uses parsed defenses, flux, mobility, mounts/arcs, bays, and observed
variant weapon mix. It does **not** infer ramming, reserve/sweeper use, custom
AI behavior, ammo/rearm cycles, or fleet doctrine from flavor text.

## AI/player suitability and calibration evidence

Static control-suitability signals can describe range coherence, flux stability,
burst/missile proxies, mobility versus engagement range, system complexity,
weapon-group complexity, and defensive posture when parseable. They are not a
combat outcome prediction. A custom combat AI source can be detected, but its
behavior remains unknown unless supported by static evidence.

Calibration uses local, hash-bound reviewer/observation evidence. It is
advisory evaluation of registered heuristics, not automatic self-training or a
network service. The repository does not include real game/mod benchmark data.

## Export and checking exports

`export` generates a legal conservative candidate and writes a compatibility
mod under the output location. It does not modify the original variant.

```powershell
voidsmith export HULL_ID --profile LINE_BRAWLER `
  --starsector-path C:\Starsector --output-dir generated
voidsmith check-export generated/path/to/manifest.json `
  --starsector-path C:\Starsector --output-dir generated
```

`check-export` rescans read-only and compares the export manifest's source
hashes with current input data so you can see whether an export is stale.

## Useful queries

`query` creates JSON reports below `<output-dir>/reports`:

```powershell
voidsmith query hulls --hull-size CRUISER --starsector-path C:\Starsector
voidsmith query fighters --role bomber --starsector-path C:\Starsector
voidsmith query faction-equipment --faction-id faction_id --starsector-path C:\Starsector
```

Hull records include civilian tags, structural recommendation eligibility, and
the experimental warfare profile. Fighter records include source-role and
entity/deployment profiles.

## Campaign saves: inspect, plan, write a copy

Run `voidsmith save inspect "PATH_TO_SELECTED_SAVE_FOLDER"` on a folder you explicitly choose. The inspector accepts only uncompressed game 0.98a-RC8 / save 0.6 XML, reports descriptor facts and SHA-256 hashes, and writes no files. Unsupported versions, unsafe paths/XML and malformed data are refused. Add `--resources` to inspect qualified credits, story points and existing commodity stacks. `voidsmith save plan SAVE_DIR --set credits=200000 --set story_points=10` produces a reviewable plan without writing. Commodity plans also require installed membership via `--starsector-path`; changed quantities stay NOT_DETERMINABLE unless explicitly opted into planning with `--allow-unknown-capacity`. Saved capacities may be stale. When a commodity edit would exceed the saved capacity, the plan keeps it NOT_DETERMINABLE and adds an `overage_preview` (also shown in the GUI plan view): the recorded cost of 0.1 supplies per day per unit over (capped at 50 per resource) and the worst used/capacity ratio with the burn-level formula, each labelled with its BridgeForge row id (RC8-34, RC8-35) and build 0.98a-RC8. Every other overage effect stays unknown, and the preview never enables a write. `voidsmith save write SAVE_DIR --set ... --output-dir DIR` writes one verified new copy below `DIR/save_workshop/` when every change is within the saved capacity; it refuses over-capacity changes, never overwrites, never touches the original, and the copy has not been loaded in the game, so try it on a throwaway first, and back up the original, because the game saves a loaded copy back to the original save's folder. `voidsmith save verify-ingame COPY_DIR PROBE_LOG` compares a copy you loaded in the game with a BridgeForge probe log (exit 0 match, 1 review, 2 fail). See [resource and plan contracts](CAMPAIGN_SAVE_RESOURCES.md). READABLE means accepted XML structure, not proof the game can load the save. Settings / Export has a default-off **Enable Save Workshop (inspect, plan, write verified copies)** checkbox. Its workspace inspects explicitly selected saves and reviews plans on a worker thread. **Write edited copy** is enabled only for a current plan in which every change is ACCEPTED within the saved capacity and with an output folder set in Settings / Export; it writes the same verified new copy as `save write`, re-verifies it and shows VERIFIED or FAILED_VERIFICATION. Inspecting and planning create no files, and the original save is never changed. Portable builds have all of this since 0.2.0. See [the format contract](CAMPAIGN_SAVE_FORMAT.md).

## Automated checks

`vanilla-diff`, `balance-propose`, `balance-review`, `gene-variants` and `carrier-check` need a source build until 0.3.0 is released.

These commands only read the installation and mods. They write reports below the output folder (and, for `check-mod --output`
and the calibration commands, to the file or folder you name). None of them edits a game or mod file, and none changes a
heuristic set by itself.

**Scan diagnostics.** `scan` prints, after the report path, one `Parse failure:` line for each mod data file that needs hand repair
(file, the parser's line and column, the last good token, and where bracket depth first goes wrong in the raw file) and one
`Enabled but not installed:` line for each id in `enabled_mods.json` with no folder, with the closest installed folder as a hint.
The same lines appear in the GUI under **Data / Analysis > Diagnostics** after a scan. They are information; VoidSmith does not
repair mod files or edit `enabled_mods.json`. Parser line numbers refer to the text after comment removal, so they can sit a few
lines from the raw file; the raw-file structure line is the better guide.

**`validate-all`** validates every shipped variant through the legality engine and writes `reports/validate_all.json` and
`reports/validate_all.md`, a table by finding code and by mod. Options: `--source all` (default), `core`, or `mod:<id>`;
`--all-installed-mods`; `--quiet`. It prints one progress line per source and exits 1 when any variant is `ILLEGAL`. The runtime
severity column states only what has recorded evidence (a variant naming a missing weapon is fatal at New Game; a missing hull mod
is dropped silently); every other code is `NOT_RECORDED`.

```powershell
voidsmith validate-all --source core --starsector-path C:\Starsector --output-dir generated
```

**`acceptance`** gives each mod an acceptance verdict (`PASS`, `PASS_WITH_UNKNOWNS`, `PARTIAL`, `FAIL`) and compares it with a
baseline file, printing only changes. Without a baseline it says so and prints the summary. `--write-baseline` is a deliberate step
that replaces the baseline with this run; an interrupted run resumes from a checkpoint. It exits 1 when a mod got worse.
Default baseline: `generated/reports/acceptance_baseline.json`. Verdicts describe how well VoidSmith understands a mod; they are not legality.

**`check-mod MOD_FOLDER`** prints (or, with `--output FILE`, writes) a JSON verdict on one mod folder, for example a working copy
from the sister reviver project. `--context core` (default) judges it against the core data only; `--context enabled` adds every
enabled mod. The verdict is `FAIL` for a located parse failure, an unreadable `mod_info.json` or a variant naming a missing weapon,
`REVIEW` for other `ILLEGAL` or `NOT_DETERMINABLE` variants or a missing hull mod, otherwise `PASS`. Exit code: PASS 0, REVIEW 1, FAIL 2. `PASS` is not proof the mod works in game. `--output` may not point inside the mod folder.

**`vanilla-diff --old OLD_INSTALL --new NEW_INSTALL`** compares the core data of two game builds (nothing in `mods/`) and prints Markdown, or
JSON with `--json`, or writes either to `--output FILE` (not inside an install). For hulls, weapons, hull mods, ship systems and fighter
wings it lists what was added, removed and changed, field by field (old -> new), the largest numeric changes, the settings VoidSmith
hard-codes (`dissipationPerVent`, `fluxPerCapacitor`, `maxLogisticsHullmods`) with a flag where the new build differs, and an "Affects
VoidSmith" section: files under `--affects-path` (repeatable; default `knowledge_packs`, `generated`, `cache`, `tests/fixtures` in the
current folder) that name an id which was removed or changed, so stale cached results can be regenerated. A match is a whole-token id
match, so review each row. The report quotes game values: keep it local, never commit it. Java hull-mod and ship-system code is not
read, and the engine-hardcoded vent and capacitor limits are in no parseable file, so they are listed as unverifiable.

**`calibration`** helps a person finish a review sheet kept under the `generated/` folder (calibration data names real ships and
never belongs in the repository):

- `calibration resolve SHEET` writes a new sheet with display names resolved to scanned hull ids (rules `EXACT_NAME`,
  `NORMALISED_NAME`, `QUALIFIER_STRIPPED`; ambiguous rows list candidates, misses stay blank) and the columns `equipment_ok`,
  `legality` and `ready_for_review`, ready rows first. Equipment is matched item by item against scanned names, so free text
  fails that check; legality is checked only for rows that name an existing variant.
- `calibration triage SHEET...` groups a resolved sheet's rows that are not ready by reason, with a count, examples and one fix each.
- `calibration alias add SHEET_DIR TOKEN ID (--equipment)` records which id a name means, in a file beside the sheets; the next
  `resolve` uses it.
- `calibration approve SHEET --reviewer "Your Name" (--rows 3,5-7 | --all-ready)` marks rows APPROVED with your name and the
  date, only if they passed every pre-check, and appends to an `.approvals.jsonl` log. Nothing runs it automatically.
- `calibration propose SHEET` measures registered heuristic sets against APPROVED rows only and writes a report and an unregistered
  candidate stub under `generated/calibration-proposals` (or `--output-dir`). Registering a set stays a manual, documented step.

**`balance-propose RECORD`** learns from battles that were really played. BridgeForge plays them and writes the record (`balance-record`);
VoidSmith simulates no combat. For the number named with `--vary` it says which value most likely gets the wanted rating (`--goal`,
default `balanced`), how sure that is, the range that is as sure, and the battle to play next. The battle in which a setting is
strongest decides its rating, as in BridgeForge.

- It assumes only that the share rises, or falls, all along the number. Between two played values the result may lie anywhere
  between theirs; outside the played values nothing is claimed.
- It needs at least three played values and six repeated battles. With fewer it lists the battles that are missing and names no value.
- `--verdicts VERDICTS.jsonl` compares what people said (too weak, right, too strong) with the bounds in the target file and names the
  ones that look wrong. With no verdict on this subject, those on other subjects serve as a first guess, and the output says so.
- `--json` prints it all; `--output-dir generated` also writes `balance/<record>.proposal.json` there (it names mods: keep it local).

- `--scenario TEMPLATE --scenario-output FILE` writes the next battles as a `battle-scenario` BridgeForge can check and play. The template is
  such a scenario with `{NAME}` (for `--vary limit`: `{limit}`) where the number belongs, in the setting's values and for example its
  `adapter_value`; its first setting stays the one the others are compared with. The targets must tell battles apart by `fleet`. More than
  `--max-battles` (default 60) is refused. Nothing is started: a person plays it and approves any change of numbers.

Exit code: 0 every group has a proposal of at least 95%; 3 more battles are needed; 1 the goal is out of reach of the played values, or the
share goes up and down; 2 unusable input. It changes no mod, no target file and no heuristic.

```powershell
voidsmith balance-propose bridgeforge-state/balance/RUN.json --vary limit --verdicts bridgeforge-state/balance/VERDICTS.jsonl
```

**`balance-review`** is for judging that number. VoidSmith does not judge by itself: it gives its estimate, any AI you like may give a second
opinion, and you decide. It works without an AI, and it never sends anything.

1. `balance-review ask RECORD QUESTION` (with `--vary` and `--verdicts` as above) writes the battles, the targets and earlier decisions to one file, with the
   instructions for the AI in it. VoidSmith's own estimate is left out, so that the answer is not a copy of it. The file names mods: you choose whom to give it to.
   Say with `--about` what the number is and which groups should be balanced at all; the battles do not tell an AI that.
2. Save the JSON the AI returns. `balance-review compare QUESTION ANSWER` sets it beside the estimate and says where they agree. You can give several answers, or
   none. An answer is refused when it is incomplete, belongs to another question, names a value outside those that were played or rests on battles that do not exist.
3. `balance-review decide QUESTION ANSWER --value 25 --by "Your Name" --words "why"` records your decision and what both had said. No mod is changed.
4. `balance-review learned` counts how often the estimate and each AI were in line with what you then chose, and whether you tend to choose weaker or stronger values. With
   `--records` it also says whether the chosen values were rated as wanted in battles played later. These figures change no estimate; the next question shows the earlier decisions to the AI.

Decisions are kept in `generated/balance/LESSONS.jsonl` (`--lessons` for another file). Exit code of `compare`: 0 nothing speaks against the estimate; 1 the
opinions differ, or only an AI names a value; 3 nobody can say yet; 2 unusable input.

**`gene-variants GENE --host MOD`** makes variants for a ship, weapon, fighter wing or hull mod BridgeForge put into another mod. GENE is
BridgeForge's `gene.json`. For each faction the mod has a file for (or each `--faction-id`), it builds fits from what that faction knows plus
the new piece, and keeps those that carry it and are legal when read back from the file.

- Results go to `genes/<mod>-<gene>` below `--output-dir`: the variants, `legal-variants.json`, and `faction-knowledge.json`, which says
  what each faction's lists would need. Nothing is added to the mod. To use a proposal, read it and copy its `pack` to a file of its own.
- Not proposed: a place on a faction's priority list, which is a design choice.
- Each fit is then improved by at most `--max-changes` changes (default 10; 0 for none) and the fits are ranked by predicted score. A
  change swaps one gun, swaps the same gun in every slot that holds it, fills an empty slot or, on the game's own hulls, adds a protective hull
  mod, from what the faction knows. (What a hull mod does on a mod's hull is not looked up yet.) The points left go to vents and capacitors again after each. The new piece always stays. The file lists every change and
  the score before it. A higher score is an estimate from the figures, not a fight won.
- A fit without weapons on a ship that has weapon slots does not count; the reason is listed.
- Not judged: whether a hull mod's own script accepts the ship. The game decides that by running the script.
- A run that fails changes nothing in the results folder. A variant you edited there is never replaced: move it away and run again.
- Everything here is predicted from the files. No battle was played.

Exit code: 0 every faction has a legal variant; 1 one has none that fits; 3 not decided (also when a
file of the mod could not be read, a faction knows no ship for the piece, or the mod does not hold it); 2 unusable input.

```powershell
voidsmith gene-variants gene.json --host "C:/work/host-mod" --starsector-path "C:/Games/Starsector"
```

**`carrier-check GENE --host MOD`** asks whether each ship of a mod BridgeForge composed reaches the fleets of the mod's factions. It takes
the same options.

- A ship is FIELDED when the faction knows it and a fleet role gives one of its variants, NO_ROLE or NOT_KNOWN otherwise.
- It names role entries nothing defines (the game does not load with one), illegal variants, and roles that hold other ship sizes in the
  game's own file. It then compares what the faction can do with and without the mod's ships.
- Parts of another ship, stations and damaged forms are listed as set aside. A ship file it could not judge is listed as left out, and then
  the result is not a pass.
- The result is `carrier-fleet.json` in the same folder. Nothing is changed.

Exit code: 0 every ship is fielded without a remark; 1 a ship no faction fields, or a role entry nothing defines; 3 not decided or nothing
to check; 2 unusable input.

## Unsupported / future work

VoidSmith does not yet simulate combat, run scripts, model all runtime
load-order overrides, optimize a whole fleet, write over-capacity save edits or change an original save,
verify market availability, or claim full support for every mod. Treat
unknown/partial findings as useful boundaries, not hidden assumptions.
