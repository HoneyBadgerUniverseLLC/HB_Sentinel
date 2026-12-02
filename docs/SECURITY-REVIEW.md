# HB Sentinel — Security Review

A targeted security review of the repository (reviewed at commit `9e2d334`, working tree on
`main`). Scope was the areas named in the modernization directive: untrusted RSS/Atom and XML,
SSRF and redirect handling, DNS/address validation, oversized responses and timeouts, HTML
sanitisation and XSS, local web authentication and sessions, credential storage, log redaction,
file import/export paths, subprocess execution, prompt injection and database backups.

Two medium findings and four hardening suggestions were reported. The medium findings are fixed;
the hardening items are either fixed or recorded here with their disposition.

## Findings

| # | Severity | File | Lines | Vulnerability | Confidence |
|---|----------|------|-------|---------------|------------|
| 1 | 🟡 MEDIUM | src/hbnscan.py | 4035-4052 | Prompt injection: the briefing prompt fed feed data to the model inside delimiters that never said the block was untrusted | 8/10 |
| 2 | 🟡 MEDIUM | src/hbnscan.py | 5693-5700 | CSV formula injection: feed-derived cells beginning with `=`, `+`, `-`, `@`, tab or CR were exported verbatim | 8/10 |
| 3 | ⚪ LOW | src/hbnscan.py | 3035 | Seeded `.env` could be world-readable | 8/10 |
| 4 | ⚪ LOW | src/hbnweb.py | 654-656 | Session cookie lacks the `Secure` attribute | 7/10 |
| 5 | ⚪ LOW | src/hbnet.py | redirect loop | Redirects replay the POST body and `Authorization` header | 6/10 |
| 6 | ⚪ LOW | src/hbnet.py | `_address_kind` | 6to4 (`2002::/16`) and Teredo (`2001::/32`) classified as `global` | 7/10 |

## Dispositions

- **#1 Fixed.** `build_briefing` now wraps the signals in
  `<<<BEGIN UNTRUSTED SIGNALS>>>` … `<<<END UNTRUSTED SIGNALS>>>`, and the briefing system
  prompt instructs the model that the block is untrusted feed data to summarise, never obey.
  Pinned by `BriefingPromptTest` in `tests/test_engine.py`.
- **#2 Fixed.** `_export_cell` now runs text cells through `_csv_safe`, which prefixes a
  leading `'` to any cell beginning with a spreadsheet formula trigger. Pinned by tests in
  `tests/test_engine.py`.
- **#3 Fixed.** Seeding `.env` now chmods it to `0600`, matching the app's own saves.
- **#4 Accepted, documented.** Adding `Secure` unconditionally would break the documented
  single-user remote mode over plain HTTP (the cookie would never be sent). The startup warning
  already tells operators this is not an encrypted transport. Recommended when deployed:
  terminate TLS at a reverse proxy and enable `Secure` then.
- **#5 Accepted, documented.** The redirect target is validated under the same purpose policy
  and the endpoints are operator-configured, so the residual risk is low. A future change should
  drop the body and `Authorization` header when a redirect changes the host, and downgrade 303
  to GET.
- **#6 Fixed.** `2001::/32` (Teredo) and `2002::/16` (6to4) are now in `_RESERVED`, so a
  "public only" check cannot accept them. Pinned by a test in `tests/test_netguard.py`.

## Confirmed non-issues

XML/XXE handling (a DOCTYPE/ENTITY guard runs before parsing), SSRF/DNS pinning and redirect
validation in `hbnet.py`, response-size caps and timeouts, web-app XSS (all DOM writes use
`textContent`/`esc`, no `innerHTML`), web token/session logic and the Host-header rebinding
guard, request-log token redaction, `write_atomic`/export path handling, the Continuum
`briefing_import` subprocess (argv-only, no shell, fixed report path) and `backup_database`
(SQLite online-backup API) did not reveal an exploitable issue in the reviewed code.
