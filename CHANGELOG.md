# Changelog

## Unreleased

- **Canonical state directory for fresh installs.** A new installation uses
  `${XDG_DATA_HOME:-~/.local/share}/hb-sentinel` (Linux), `%LOCALAPPDATA%\HB Sentinel`
  (Windows) or `~/Library/Application Support/HB Sentinel` (macOS); an existing `hb-briefing`
  or `HB Briefing` directory keeps working untouched. `HB_SENTINEL_HOME` is the canonical
  override and wins over the retained `HB_BRIEFING_HOME` and `WATCHDOG_HOME` aliases.
- **Safer backups.** `backup_database` now stages into a restrictive temporary file in the
  destination directory, validates the copy, fsyncs (best effort, where the platform supports
  it) and atomically replaces the destination, so a failed staged copy does not replace a previous good backup.
- **Branding and packaging metadata.** The terminal and web headers, bundled example files,
  Dockerfile comment, Windows installer publisher, PyInstaller metadata and the stale
  `HB_Briefing` repository URLs in the PKGBUILD and Homebrew formula now all say HB Sentinel /
  Honey Badger Universe LLC. Package and upgrade identities (`hb-briefing`, desktop file names,
  Windows AppId, macOS bundle identifier) are unchanged.

## 1.3.2 — 2026-12-13

Maintenance and security hardening.

- Strengthen redirect handling, including cross-origin requests and HTTP 303 responses.
- Harden XML parsing and bound PDF extraction output and execution time.
- Improve web session cookie and remote binding defaults.
- Add regression coverage and make webhook test cleanup deterministic.

[Full comparison](https://github.com/HoneyBadgerUniverseLLC/HB_Sentinel/compare/v1.3.1...v1.3.2)

## 1.3.1 — 2026-12-05

Preserve nested documentation in packaged runtimes, including the recovery evidence.
Repository guidance was also updated. No data format or runtime behavior change.

[Full comparison](https://github.com/James-HoneyBadger/HB_Sentinel/compare/v1.3.0...v1.3.1)

## 1.3.0 — 2026-12-03

Runtime recovery for scans and local inference. No schema or data-format change; existing
databases, `.env`, feeds, topics and profiles are untouched.

- **Stop is a real cancellation.** A scan owns a `CancelToken` shared by the feed, article,
  triage, deep-read, briefing and retry layers. Cancelling shuts down in-flight sockets, kills an
  external fetch-command child, interrupts backoff, and raises through every wait. Items already
  judged stay committed; the interrupted item rolls back; the run is recorded `cancelled`; a new
  scan starts without restarting the GUI. Measured: 0.7 ms to acknowledge, 0.03 s to settle.
- **Lifecycle states and a live panel.** `STARTING`, `FETCHING`, `TRIAGING`, `DEEP_READING`,
  `GENERATING_BRIEFING`, `CANCELLING`, `CANCELLED`, `COMPLETED`, `FAILED` drive both the status
  badge and a three-line panel (feed position, items/new/flagged, AI and deep-read attempts,
  inference time, last successful operation, current headline).
- **Scans and connection tests are exclusive.** A process lock plus `ai.lock` refuses a second
  operation immediately (`[BUSY]`) instead of letting a test compete with a scan. A test is
  cancellable and no longer writes `.env` before it succeeds.
- **Local Ollama is spoken to natively.** `/v1/chat/completions` ignores `think:false`; on the
  reference `qwen3.5:9b` that produced empty content and a retry loop to the 180 s deadline.
  Loopback port 11434 now uses `/api/chat` with `think:false` and JSON mode: 3–4 s per triage.
  Installed models are listed by a **Models…** picker.
- **Bounded inference.** Total deadlines (180 s local, 60 s remote), attempt-counted deep-read
  budgets, a three-failure circuit that scores the rest offline, and Quick/Balanced/Thorough/
  Offline profiles visible in the status strip. Balanced (10/3) is now the shipped default;
  Quick and Thorough remain one pick away.
- **HB Classic accessibility.** Font scaling now works on macOS (Tk ignored `tk scaling` for
  point fonts), tested at 100/125/140/150%; the settings dialog scrolls at 150% instead of
  clipping; the signal table has a horizontal scrollbar; the toolbar keeps Run/Stop visible with
  secondary actions under **More ▾**. Classic text roles were darkened to meet 4.5:1 contrast:
  the decorative brand gold is kept for fills, not for body-sized text.
- **Documentation and evidence.** README, technical reference, user manual and instructions
  describe the new contract; the measured results and limitations are recorded in
  `docs/engineering-prompts/13-runtime-recovery-evidence.md`.

[Full comparison](https://github.com/James-HoneyBadger/HB_Sentinel/compare/v1.2.0...v1.3.0)

## 1.2.0 — 2026-12-01

Story grouping now catches a republished wire story even when each outlet writes its own summary,
and the repository takes its final HB Sentinel identity.

- **Story grouping recall.** Two outlets carrying the same story with a qualifier on the headline
  ("… deceptive billing" / "… deceptive billing practices") and their own summaries used to stay
  separate: the summary comparison scored 0.14, below the 0.7 threshold, and the candidate index
  was built over the same combined text. Grouping now tests the headline on its own with an exact
  qualifier rule, and the headline has its own band index so a rewritten summary cannot hide it.
  A substituted fact, an inserted word, or a headline under five words still stays separate.
- **Grouping stays explainable and reversible.** Every merge records the evidence that decided it
  (`headline` or `content`) next to the relation in `story_links`, and `story split` / `story undo`
  reverse any merge. Several publisher hosts are still reported as hosts, not as corroboration.
- **Schema 12.** First start re-indexes stored rows for the headline rule, after the usual
  timestamped backup. No user data is rewritten or discarded.
- **Repository identity.** Links, packaging metadata, desktop entries, workflows and the bundled
  asset references all point at HB_Sentinel; the analyst QA prompt set is recorded under
  `docs/engineering-prompts/`.
- **Documentation.** The story-clustering reference now describes the near-duplicate pass, its
  two evidences and its limits; the manual lists all four membership tests; the technical
  reference table of contents and cross-references are repaired.

Not in this release: the remaining independent-QA work packages — advisory urgency scoring,
AI/silicon relevance, source-health reporting states and the end-to-end research/export drill —
are still open, and the release artefacts are built by CI on Linux, macOS and Windows.

[Full comparison](https://github.com/James-HoneyBadger/HB_Sentinel/compare/v1.1.0...v1.2.0)

## 1.1.0 — 2026-11-28

A substantial expansion of the local-first RSS/Atom research workstation.

- Intelligence records and append-only assessment history; explainable priority axes and review watermarks for changed developments.
- Story grouping with reasons, manual correction, chronological timelines and conflicting-account separation; evidence-linked entity co-mentions.
- Deterministic daily briefings without a model, research activity logs, story-aware dossier reports, and dossier assignment in the web interface.
- Preservation-aware retention, indexed retention lookups, report export and portable research packages for HB Continuum interchange (not a claim of automatic import by every Continuum version).
- OPML subscription import/export, first-run starter feeds and grading-mode disclosure, local inference timeout, webhook improvements.
- Docker deployment with health check, GitHub Pages WebAssembly demo, Contemporary Classic branding and visible keyboard focus.
- Purpose-aware network boundaries, prompt/CSV injection fixes, privacy/connectivity documentation and expanded tests.
- Source and bundled assets reorganized into dedicated directories; compatibility launchers retained.

[Full comparison](https://github.com/James-HoneyBadger/HB_Sentinel/compare/v1.0.0...v1.1.0)

## 1.0.0 — 2026-11-15

Initial published release. [Release notes](https://github.com/James-HoneyBadger/HB_Sentinel/releases/tag/v1.0.0).
