# HB Continuum interchange

HB Briefing acquires, classifies and monitors; HB Continuum preserves, indexes and retrieves.
They stay independently useful, and this document is the contract between them. Nothing in HB
Briefing opens Continuum's private database, and nothing here requires Continuum to be running.

## The package

`hbnscan.py dossier package <name> --export research.json` writes one self-describing JSON
object — the portable research package — built entirely from Briefing's own database:

```json
{
  "schema_version": 1,
  "origin": {"application": "HB Briefing", "version": "1.1.0"},
  "generated_at": "2026-11-28T15:00:00",
  "dossier": {
    "id": 1, "name": "Acme fiber", "summary": "Are they building?",
    "kind": "subject", "status": "open", "created_at": "...", "updated_at": "...",
    "signal_ids": ["hash:...", ...]
  },
  "notes": [{"body": "check the permit terms", "created_at": "..."}],
  "report": "<the latest generated dossier report, Markdown>",
  "records": [
    {
      "kind": "signal", "contract": 1, "id": "sig:...",
      "record": { ...canonical fields... },
      "sha256": "…64 hex characters…"
    }
  ],
  "record_count": 12
}
```

### Records

Every record is wrapped with the same four keys:

- `kind` — one of `source`, `source_occurrence`, `article`, `story`, `claim`, `signal`,
  `assessment`, `alert`, `dossier`, `action` (the `hbrecords` vocabulary).
- `contract` — the `hbrecords` contract version the record was written under. A reader must
  refuse a contract newer than the one it understands rather than guess.
- `id` — the stable, convention-based identifier (`source:`, `article:`, `signal:`, `dossier:`
  …). The same development exported twice has the same id.
- `record` — the canonical fields.
- `sha256` — SHA-256 of `json.dumps(record, sort_keys=True, ensure_ascii=False,
  separators=(",", ":"))`. The canonical ordering makes the hash independent of how a writer
  serialised it, so a receiver can verify integrity and skip duplicates.

A package contains the dossier record, and for every signal in it: the `article`, the
`source_occurrence`, the `signal`, and one `assessment` per entry of the append-only assessment
history. Actions become `action` records. Notes travel in the top-level `notes` list.

## Guarantees

- **Duplicate-safe.** Stable ids plus the content hash let an importer re-run the same package
  without creating copies.
- **Deterministic.** Re-exporting unchanged data produces byte-identical ids and hashes; the
  test suite pins this.
- **Local-first.** Building a package reads only Briefing's database. There is no network call
  and no dependency on Continuum.
- **No private access.** Continuum ingests this package through its own import interfaces; the
  existing report-import subprocess in `write_report` remains an explicit, opt-in convenience
  and is the only place Briefing invokes Continuum.

## The existing report import

When `HB_CONTINUUM_ARCHIVE` and `HB_CONTINUUM_CODE` are both set, `write_report` hands the
finished `latest_report.md` to the Continuum importer in a bounded subprocess. The hand-off is
best-effort and never rolls back a completed briefing. The package above is the richer,
structured path; the report import stays for operators who only want the daily digest archived.

## Proposed Continuum-side contract (documented here, not implemented in Briefing)

If Continuum gains a `briefing_import` for this package, it should:

1. Verify `schema_version == 1` and refuse anything newer.
2. For each record, verify `sha256` against `record`; skip records whose id already exists
   (duplicate-safe) and report how many were new.
3. Import in this order: `source`, `source_occurrence`, `article`, `story`, `signal`,
   `assessment`, `dossier`, `action`.
4. Keep `origin`, `generated_at` and the raw package so an import can be replayed and audited.
