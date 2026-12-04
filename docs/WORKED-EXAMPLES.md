# HB Sentinel — Worked examples

Each example is a realistic session, run with the commands as they exist today. Commands are
shown from the repository root; the desktop, web and terminal interfaces can do the same things,
and every one of them reads and writes the same files.

The Honey Badger Universe LLC designation:

**Independent software for independent minds.**

## 1. Monitoring regulatory developments

Watch a regulator and the companies it acts against, with no API key.

```bash
# One-time: seed feeds for the active profile and run the first scan.
python3 hbnscan.py --seed-feeds
python3 hbnscan.py

# See what needs attention today.
python3 hbnscan.py briefing

# Show why a development was given its priority.
python3 hbnscan.py --reclassify --dry-run   # not needed yet; shown for later audits
```

The first scan writes `latest_report.md` and the briefing is reproducible from stored signals —
the offline heuristic grades every headline, so this works before any key is configured.

## 2. Following a technical research subject

Build a dossier around one subject, then keep feeding it.

```bash
python3 hbnscan.py dossier new "Open RAN deployment" --summary "Who is deploying, at what cost, with what problems?"
python3 hbnscan.py dossier add "Open RAN deployment" --search "open ran" --latest 10
python3 hbnscan.py dossier note "Open RAN deployment" "Does the permit cover the whole route?"
python3 hbnscan.py action new "Call the permit clerk" --dossier "Open RAN deployment" --priority high --due 2026-12-15
python3 hbnscan.py dossier show "Open RAN deployment"
```

`dossier show` prints the scope, key developments, the publication timeline, the research
activity log, open questions and actions. `dossier report … --export report.md` writes the same
thing to a file.

## 3. Tracking a developing news story

A story develops; several outlets carry it, and a correction arrives.

```bash
python3 hbnscan.py story show u:<story-key>          # members, relationships, independence
python3 hbnscan.py story merge <from> <into>          # fix a wrong split (reversible)
python3 hbnscan.py story undo <key> --all             # restore a merge or split
python3 hbnscan.py review --story u:<story-key>       # what changed since you last looked
```

The story's timeline separates publication, retrieval, assessment and review time, so the
order of events — including a corrected assessment — is legible.

## 4. Maintaining a consumer research dossier

Collect evidence, ask questions, and hand the result to someone else.

```bash
python3 hbnscan.py dossier new "Smart thermostat recall" --summary "Which models, what hazard, what to do"
python3 hbnscan.py dossier add "Smart thermostat recall" --latest 20
python3 hbnscan.py dossier note "Smart thermostat recall" "Is the recall limited to the 2025 batch?"
python3 hbnscan.py action new "Contact the retailer" --dossier "Smart thermostat recall" --priority high
python3 hbnscan.py dossier report "Smart thermostat recall" --export thermostat.html
```

The HTML report is self-contained and printable; `.json` retains ids and timestamps for a
downstream tracker.

## 5. Producing an entirely AI-free daily briefing

The deterministic briefing never calls a model, so it works offline and is reproducible.

```bash
python3 hbnscan.py briefing --detail concise       # three developments, the day's decisions
python3 hbnscan.py briefing --export today.md      # write it out
python3 hbnscan.py briefing --ack                  # mark what it showed as reviewed
python3 hbnscan.py briefing --days 7 --detail detailed   # a weekly briefing
```

`--ack` acknowledges the developments the briefing showed without dismissing anything.

## 6. Using local AI for selective deeper analysis

Point the model stage at a local OpenAI-compatible server (for example Ollama), so articles are
deep-read without leaving the machine.

In `.env`:

```
LLM_BASE_URL=http://127.0.0.1:11434/v1/chat/completions
LLM_MODEL=llama3.1
DEEPSEEK_API_KEY=
WATCHDOG_DEEP_READ=1
```

```bash
python3 hbnscan.py --check       # confirm the local model is reachable and show a sample verdict
python3 hbnscan.py               # triage now reads flagged articles locally
```

Only flagged candidates are deep-read, the local endpoint is exempt from the key requirement, and
a local model gets a longer timeout than a hosted one. The deterministic path stays available if
the server is down — a failed deep read falls back to the headline verdict.

## 7. Preserving research in Continuum

Hand a dossier to HB Continuum without opening its database.

```bash
python3 hbnscan.py dossier package 1 --export acme-fiber-package.json
```

The package is self-describing and hash-verified: every record carries its stable id and a
SHA-256, so Continuum can verify integrity and skip duplicates. The contract is documented in
[Continuum interchange](./CONTINUUM-INTERCHANGE.md). If `HB_CONTINUUM_ARCHIVE` and
`HB_CONTINUUM_CODE` are set, the finished `latest_report.md` is also handed to the Continuum
importer automatically.

## 8. Reconstructing how an assessment changed over time

A verdict changed. The history is append-only, so the old judgement is still there.

```bash
python3 hbnscan.py review                 # revised assessments, with both sides shown
python3 hbnscan.py story show u:<key>     # the timeline lists every recorded judgement
```

The web app's detail pane shows the same assessment history, newest first. Nothing was
overwritten: `reclassify` only re-derives offline rows and never rewrites the chain.

## 9. Recovering from failed sources and interrupted scans

A feed is down, and a scan was interrupted. Neither loses the work already stored.

```bash
python3 hbnscan.py sources                # which feeds are failing, stale or healthy
python3 hbnscan.py retention              # preview what pruning would remove and keep
python3 hbnscan.py dossier report 1       # reports still render from stored signals
```

A failed feed is reported and the rest of the scan continues. The database is one portable file;
back it up and restore it with:

```bash
cp watchdog_state.db watchdog_state-backup-$(date +%F).db
# restore by copying the file back; feeds.txt, watchlist.txt, topics.txt, settings.json and
# .env complete the picture
```

`retention` never deletes anything; `retention --prune` applies the window while keeping every
dossier, note, action reference and explicitly preserved signal.
