# HB Sentinel — Development Roadmap

**Independent software for independent minds.**

HB Sentinel is a local-first personal intelligence and research workstation. This roadmap is the
practical, single-developer plan for evolving it from a feed scanner into a dependable instrument
for evidence-based research and longitudinal analysis. It follows the Honey Badger operating
standards and the Honey Badger Universe LLC Contemporary Classic design standard.

Work proceeds in five independently reviewable increments. Each increment must leave the
application usable, and no major change begins while regressions from the current increment
remain.

## Increment A — Foundation and preservation (in progress)

Make the database a trustworthy place to keep research.

- [x] Verified baseline: repository, schema, retention, tests, CI and packaging inspected; full
      suite green (`PYTHONPATH=src python3 -m unittest discover -s tests`).
- [x] Retention is a preservation boundary: `prune_old_items` now keeps anything deliberately
      kept — signals in dossiers, signals referenced by notes or actions, and explicitly
      preserved signals — and deletes the derived rows (story bands, links, overrides, alerts,
      assessment history) only for rows that actually go.
- [x] Explicit preservation: `seen_items.preserved` column, `preserve_item()`, the
      `hbnscan.py preserve HASH [--undo]` command, and a **Keep** button in the web detail pane.
- [x] Retention preview: `retention_preview()` and `hbnscan.py retention` report exactly what a
      prune would remove and keep, and why, without deleting.
- [x] Regression tests: `tests/test_retention.py` and web-preserve coverage.
- [x] Documentation: retention semantics reconciled in the manual, technical reference and
      command tables.
- [ ] Backup/restore procedure verification and recovery diagnostics (documented; needs an
      end-to-end drill).
- [ ] Migration drill against a synthetic older-schema database (partially covered by the
      existing migration tests).

## Increment B — Analyst experience

- [x] Refine the daily briefing: `briefing --days 7` gives a weekly briefing over the same
      composition, and the dossier report now carries a research activity log.
- [x] Add chronological story views that separate publication, retrieval, assessment and review
      times (`hbnscan.py story show` now prints a `story_timeline`).
- Improve search, navigation and review workflows across the desktop, web and terminal fronts.
- [x] Start the Contemporary Classic interface pass: visible `:focus-visible` ring in the web
      app; the palette stays centralised in `hbtheme`.
- [x] Subscription management: `hbnscan.py feeds list|import|export` with OPML import/export,
      deduplicated against feeds already present or muted.

## Increment C — Continuum interoperability

- [x] Document the interchange contract (`docs/CONTINUUM-INTERCHANGE.md`) and add a
      duplicate-safe, hash-verified, deterministic research package
      (`hbnscan.py dossier package NAME --export research.json`).
- [ ] Provide import diagnostics, retry, and a local fallback when Continuum is unavailable
      (the existing report-import subprocess stays; the package is the fallback path).
- [x] Keep the existing report-import subprocess working; never manipulate Continuum's private
      database directly.

## Increment D — Intelligence and inference

- Refine deterministic analysis (relevance, novelty, duplicates, source diversity, chronology).
- Strengthen story correlation and change detection.
- Improve optional AI handling: per-provider timeouts, cancellation, budgets, input limits,
  structured response validation and graceful fallback.
- Validate with representative synthetic fixtures (wire repeats, corrections, contradictions,
  missing dates, misleading headlines, unavailable articles).

## Increment E — Product consolidation

- [x] Targeted security review conducted (`docs/SECURITY-REVIEW.md`): two medium findings fixed
      (briefing prompt injection, CSV formula injection), two low findings fixed (`.env` seed
      permissions, deprecated transition-address classification), two low findings documented
      with dispositions.
- [x] Retention queries indexed on `notes(item_hash)` and `actions(item_hash)`.
- [x] Web-app accessibility: visible `:focus-visible` indicators.
- [x] Privacy and connectivity overview: `hbnscan.py privacy` states, from stored settings, which
      network-dependent features are active — feeds, deep reads, inference mode and host,
      briefing, notifications and Continuum export.
- [x] Contrast measured for the default palette: body text on the workspace `8.82:1`, muted
      text `5.41:1`, header text on steel `5.09:1` — all AA. The brass accent (`#A88B55`) is
      `2.91:1` on the workspace and is reserved for the brand wordmark (logotypes are exempt
      from the text-contrast rule); it is not used for body copy.
- Performance measurement with synthetic data at representative scale.
- Documentation reconciliation, packaging verification, accessibility review, removal of
  obsolete code.
- Release-readiness assessment (no formal release without owner authorisation).

## Definition of done for each increment

- Relevant unit, integration and regression tests pass.
- Deterministic operation without AI is verified; graceful-failure behaviour is exercised.
- Lint and syntax checks pass (`ruff check .`, `py_compile`).
- The Git diff contains no unrelated modifications.
- Documentation reflects verified behaviour; limitations are stated honestly.
- A concise summary, affected files, test commands and results, known limitations, remaining
  risks and the recommended next increment are recorded in the commit history and session notes.

## Working conventions

- Local-first; no telemetry, advertising, mandatory accounts, AI, subscriptions or cloud.
- Small, meaningful commits on `main`; separate branches for risky changes; never force-push.
- No new heavyweight dependencies without a demonstrated need.
- Preserve user data, history and existing public interfaces.
