# Runtime recovery — implementation evidence (2026-12-03)

This record answers the final-report requirements in
[12-runtime-recovery-kickoff.md](12-runtime-recovery-kickoff.md): changed files, architecture
decisions, measured cancellation and restart behaviour, live inference results, full test
results, visual verification and unresolved limitations. Nothing here is a release approval or
a security certification.

## Environment

- macOS, Python 3.13.6 (project still targets Python 3.8 syntax and dependencies).
- Local provider: Ollama at `http://127.0.0.1:11434/v1/chat/completions`, model `qwen3.5:9b`,
  no API key. Remote auth path unchanged.
- GUI: Tk 8.6, HB Classic palette, text scale 140% for the live screenshots.
- Test data was synthetic and temporary: feeds and HTTP fixtures on loopback, temporary
  databases, reports, settings, `.env` and profiles. The maintainer's database, `.env`, feeds,
  topics, watchlist and profile were not modified.

## Changed files

| File | Change |
| --- | --- |
| `src/hbnet.py` | `CancelToken`, `Cancelled`, `ensure_cancel`; socket registration and shutdown; cancellable `open_url` and `read_capped`; tracked response detaches its socket; HTTP error bodies closed |
| `src/hbnscan.py` | Cancellation through feed/article/aggregator/fetch-hook/AI/briefing; lifecycle states and `ScanProgress`; `ai_exclusive` gate; per-item commits and cancellation recovery; native Ollama `/api/chat`; total AI deadlines; attempt-counted budgets; circuit breaker; performance profiles; model discovery; cancellable keyless connection test |
| `src/hbntui.py`, `src/hbnweb.py` | TUI and web scans use a real `CancelToken`, so their Stop also closes in-flight sockets; the TUI reports a cancelled scan as cancelled |
| `src/hbnscan_gui.py` | Live three-line lifecycle panel and determinate progress; real Stop/cancel semantics; cancellable Test/Cancel test; status strip with provider, performance profile, Auto-Scan and interval; model picker; working cross-platform font scaling; scrollable settings; horizontal table scrollbar; compact toolbar; HB Sentinel/Honey Badger Universe branding |
| `tests/test_cancellation.py` | New deterministic loopback fixtures for stalled headers/bodies, feed/article cancellation, inference cancellation, retry backoff, total deadline, connection-test cancellation and exclusivity, lifecycle, commit preservation, attempt counting, circuit breaker, native payload/usage, model discovery |
| `src/hbtheme.py`, `assets/.env.example` | Text-safe accent/success/error roles for Classic; Balanced 10/3 as the shipped default |
| `tests/test_theme.py` | Enforces 4.5:1 for the text roles on panel, toolbar, workspace and selection |
| `tests/test_first_run.py` | Local provider test now asserts the native Ollama route and `think:false` |
| `tests/gui_smoke.py` | Asserts provider/performance controls, Stop acknowledgement, settle under two seconds and the `CANCELLED` outcome |
| `README.md`, `CHANGELOG.md`, `docs/TECHNICAL-REFERENCE.md`, `docs/USER-MANUAL.md`, `docs/INSTRUCTIONS.md`, `docs/engineering-prompts/00-START-HERE.md` | Updated contract, profiles, native provider, cancellation and evidence links |

No dependency was added. No schema migration was needed; the existing `scan_runs.cancelled`
column is now populated on cancellation.

## Architecture decisions

1. **Cooperative token plus forced socket shutdown.** A flag alone cannot interrupt a blocking
   read. `CancelToken.cancel()` shuts down every registered socket (which unblocks the reader
   at once) and runs registered callbacks (the external fetch-command child is killed). Retry
   backoff waits on the token's event. DNS resolution and TCP connect remain bounded by the
   request timeout; that is the one phase not interruptible.
2. **Explicit propagation.** `fetch_feed`, `fetch_article`, `resolve_aggregator_link`,
   `analyze_item`, `deep_read_item`, `build_briefing`, `_run_fetch_command`, `_call_deepseek`,
   `check_api` and `_scan_feed` take an optional `cancel`; `ensure_cancel` accepts a plain
   `threading.Event` so existing callers keep working. `hbnet.Cancelled` is re-raised before any
   broad fallback; it is never converted into an "AI unavailable" heuristic result.
3. **Per-item commit.** Each judged item is committed before the next is judged. A stop keeps
   every completed item and rolls back only the interrupted one, instead of discarding a whole
   feed. The cancelled run's counts are recovered from the scan's time window so `scan_runs` and
   the panel agree with the database.
4. **States, not log parsing.** `ScanProgress` is a thread-safe snapshot; the GUI polls it every
   250 ms. Both the log and the panel read the same `[STATE]` vocabulary.
5. **One inference gate.** `ai_exclusive(owner)` combines a process lock with `ai.lock` (fcntl)
   and covers a whole scan or one connection test. Refusal is immediate and names the holder.
6. **Native Ollama selection, not a cloud fallback.** A loopback/private endpoint on port 11434
   is sent to `/api/chat` with `think:false`, `format:"json"`, `stream:false` and
   `options.num_predict`; every other endpoint keeps the OpenAI-compatible body. Remote
   authentication and `hbnet` purpose policy are untouched.
7. **Bounded inference.** Attempt-counted budgets, total deadlines (180 s local, 60 s remote,
   retries included), a three-failure circuit, and interruptible backoff. Balanced (10/3) is now
   the shipped default in the code fallbacks and `.env.example`; Quick and Thorough remain one
   menu pick away.

## Measured cancellation and restart behaviour

Live GUI run against a loopback feed and the real local Ollama model
(`files/runtime-recovery/live-gui-evidence.json`):

| Measurement | Result |
| --- | --- |
| Stop acknowledged in the UI | 0.7 ms (`● CANCELLING…`); 0.5–0.8 ms across runs |
| Scan settled after Stop | 0.03 s (`● IDLE | STOPPED`, `[STATE] CANCELLED`); 0.02–0.03 s across runs |
| Cancelled run row | `cancelled=1`, `new_items=0`, `duration_ms=715` |
| Immediate restart | completed in 3.6 s, `1 new · 1 flagged · AI 1/1 · deep 0/1` |
| Completed run row | `cancelled=0`, `new_items=1`, `duration_ms=3581` |
| Work preserved | no partial item written; completed items kept |

Deterministic loopback tests (all pass, each target <2 s):

- stalled response headers and a stalled body read, cancelled in <2 s with the worker thread
  already exited (`tests/test_cancellation.py`);
- `fetch_feed` and `fetch_article` cancellation through the engine;
- cancellation during a stalled chat completion and during retry backoff (`Retry-After: 10`);
- a connection test cancelled from another thread, with the inference gate released;
- total deadline of 1 s stopping a 503 retry loop before the attempt cap;
- lifecycle states `STARTING → CANCELLING → CANCELLED` and `STARTING → GENERATING_BRIEFING →
  COMPLETED`;
- refused scan/test while the other owns the gate.

## Live inference results

Same prompt (`TRIAGE_SYSTEM`, sample enforcement story), 320-token cap, `qwen3.5:9b`:

| Route | Result |
| --- | --- |
| Native `/api/chat`, `think:false` | 4.03 s, 3.62 s, 3.03 s; valid JSON; 130–153 completion tokens |
| OpenAI-compatible `/v1`, as used before | empty content with `finish_reason=length`; retries doubled the budget until the 180 s deadline |
| Native, `think` left on | 7.6 s and `done_reason=length` with no content at the same cap |

End-to-end local scan, five items, live AI, synthetic feed:

- 15.84 s wall time, 5/5 AI calls completed, 15.81 s of inference.
- 2 320 prompt tokens / 688 completion tokens.
- 43.9 MB peak resident memory for the engine process (`/usr/bin/time -l`).
- Deep reads were skipped in that run because the synthetic article returned no text; the
  attempt still counted (`deep 0/1`), which is the intended attempt semantics.

The GUI live run used the same model through the native route; a real scrape of publishers was
not performed for this evidence record.

## Test and static-analysis results

Commands and exact results on the reference machine:

```
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -q
Ran 492 tests in 44.888s
OK

.venv/bin/python -m ruff check .
All checks passed!

.venv/bin/python -m py_compile src/hbnscan.py src/hbnet.py src/hbnscan_gui.py
(no output, exit 0)

PYTHONPATH=src .venv/bin/python tests/gui_smoke.py
SMOKE OK
```

Baseline before this increment was 466 tests passing; 26 regression tests were added (cancellation,
lifecycle, exclusivity, failure modes, attempt counting, profiles, native payload, model
discovery, palette contrast).
`tests/gui_smoke.py` is also run under `xvfb-run` by `.github/workflows/tests.yml`.

## Visual verification

Real Tk window on macOS, HB Classic, screenshots captured from the window region:

- `files/runtime-recovery/01-scanning-live.png` — header badge `TRIAGING`, live panel with feed
  1/1, items/new/flagged,
  AI and deep counters, inference time, current headline; provider and performance in the
  status strip; Stop enabled.
- `files/runtime-recovery/02-cancelled.png` — amber `IDLE | STOPPED`, `CANCELLED`, retained
  counts, `[STATE] CANCELLING`/`CANCELLED` in the log.
- `files/runtime-recovery/03-restarted.png` — a second scan starts immediately.
- `files/runtime-recovery/04-completed.png` — green `IDLE | UPDATED`, completed counters, the new
  signal in the grid and the full stage log.
- `files/runtime-recovery/scale-125.png`, `scale-150.png` — layout at 125% and 150%.
- `files/runtime-recovery/settings-150.png` — scrollable settings dialog at 150%; Save and Clear
  dates stay visible.

Layout measurements at the 880 px minimum width:

| Text scale | Toolbar requested/extent | Status strip requested | Detail height |
| --- | --- | --- | --- |
| 100% | 562 / 540 px | 559 px | 50 px |
| 125% | 619 / 597 px | 631 px | 59 px |
| 140% | 638 / 616 px | 702 px | 65 px |
| 150% | 657 / 635 px | 736 px | 68 px |

The status strip and three-line panel fit the 880 px minimum at every scale. The settings form
needed about 1 078 px at 150%, above the 960 px viewport; it is a scrollable canvas with a fixed
Save/Clear row. The Classic palette gained explicit `accent_text`, `green_text` and `red_text`
roles (5.6:1, 5.3:1 and 5.5:1 on the toolbar; the accent is 4.9:1 on the selection fill)
because the decorative brand gold is only 2.5:1;
a regression test enforces 4.5:1 on every surface the roles use.

## Limitations and unresolved items

- **Client-side cancellation only.** The request is abandoned and the local panel stops at once;
  whether Ollama aborts the abandoned generation server-side was not measured, and HB Sentinel
  does not claim it.
- **DNS and TCP connect are not interruptible.** They are bounded by the per-request timeout; a
  black-holed connect can take longer than the two-second target that holds for established
  reads.
- **Font scaling was platform-specific.** On macOS, Tk changes layout arithmetic for
  `tk scaling` but not the metrics of point fonts, so the stored 140% had no visible effect.
  Widget fonts are now converted to scaled pixel sizes (`_scaled_font`/`_rescale_widgets`), and
  100/125/140/150% were measured on macOS. Other platforms use the same pixel path; only macOS
  was exercised visually here.
- **Platform coverage.** The live GUI evidence is macOS/Tk 8.6. Windows and Linux were validated
  only by the headless smoke test and the CI matrix configuration; this environment did not run
  those operating systems. The `ai.lock` cross-process gate degrades to the process lock on
  platforms without `fcntl`, as `scan.lock` already does.
- **Live deep read against a publisher was not exercised.** The article pipeline is covered by
  loopback fixtures; public article fetching in the live demo was replaced by a stub so the run
  stayed local and fast. The AI stage of the deep read shares the same tested transport.
- **Model-server stop behaviour, swap pressure and long-run memory** were not measured; the
  memory figure is one five-item scan.
- **Automatic scanning remains off** in the live `settings.json`, as the maintainer requested.
  The demo used a temporary settings file with `auto_scan=False`.
- **No release, push or publish** was performed; maintainer approval is still required.
