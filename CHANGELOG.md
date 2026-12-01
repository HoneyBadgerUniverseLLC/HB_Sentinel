# Changelog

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
