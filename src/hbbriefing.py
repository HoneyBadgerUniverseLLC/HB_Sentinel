#!/usr/bin/env python3
"""
HB Briefing - the Daily Briefing Centre

The answer to "what needs my attention today", assembled deterministically from what is already
stored: signals and their explanation axes, the change summary against the last acknowledgment,
story coverage, source health, dossiers and actions.

Nothing here calls a model. The briefing is a composition, so it is reproducible from the same
database, works on a plane, and can be trusted when a network or a provider is unavailable. An
AI-enhanced briefing may be *added* later as a separate field; it must never replace this one
or quietly overwrite a user's notes.

Shape of the answer, in the order a reader wants it:

    overview          the few facts that frame the day
    attention         the small, ordered set that actually needs a decision
    watchlist         declared-interest hits in this window
    story updates     existing stories that gained a report
    revised           judgements that changed, with both sides
    dossiers          research collections that moved
    deadlines         overdue and approaching
    actions           what is open
    source failures   feeds that could not be read
    lower priority    what is new but not important
    uncertainty       what this briefing cannot tell you

Detail levels cap the lists rather than the sections: a section with nothing in it is omitted,
never padded.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import hbnscan

DETAIL_LEVELS = ("concise", "standard", "detailed")

# Caps per detail level. Sections are omitted when empty, so a quiet day is short at every level.
CAPS = {
    "concise": {"attention": 3, "watchlist": 2, "updates": 2, "revised": 2, "dossiers": 2,
                "actions": 3, "deadlines": 3, "failures": 3, "lower": 0},
    "standard": {"attention": 8, "watchlist": 4, "updates": 4, "revised": 4, "dossiers": 4,
                 "actions": 5, "deadlines": 6, "failures": 5, "lower": 5},
    "detailed": {"attention": 20, "watchlist": 10, "updates": 10, "revised": 10,
                 "dossiers": 10, "actions": 10, "deadlines": 12, "failures": 10, "lower": 20},
}

# How far ahead "approaching" reaches. Short at concise so the list stays a decision, not a log.
DEADLINE_DAYS = {"concise": 3, "standard": 7, "detailed": 14}

# An explanation axis below this means the judgement rests on thin evidence.
EVIDENCE_FLOOR = 0.5


def _caps(detail):
    return CAPS.get(detail, CAPS["standard"])


def _signal_entry(conn, row, *, independence=None):
    """One signal as the briefing shows it: the facts, then why it is here."""
    cluster_key = row["cluster_key"] if "cluster_key" in row.keys() else ""
    cluster = (independence or {}).get(cluster_key) or hbnscan.cluster_coverage(conn, cluster_key)
    explanation = hbnscan.explain_assessment(row, cluster)
    story = hbnscan.cluster_summary(conn, cluster_key) if cluster_key else None
    return {
        "hash": row["item_hash"],
        "title": row["title"] or "",
        "link": hbnscan.safe_link(row["link"]),
        "severity": (row["severity"] or "none").lower(),
        "category": row["category"] or "",
        "priority": explanation["priority"],
        "layer": explanation["layer"],
        "precedence": explanation["precedence"],
        "source": (hbnscan.urlparse(row["feed_url"] or "").hostname or ""),
        "published": row["published"] or "",
        "seen_at": row["seen_at"] or "",
        "evidence": explanation["dimensions"]["evidence"],
        "novelty": explanation["dimensions"]["novelty"],
        "coverage": explanation["dimensions"]["coverage"],
        "confidence": explanation["dimensions"]["confidence"],
        "why": _why(explanation["because"]),
        "independence": (story or {}).get("independence", ""),
        "occurrences": (story or {}).get("count", 1),
    }


_SPECIFIC_RELEVANCE = ("watchlist_rule", "topic", "keywords")


def _why(because):
    """The reasons worth printing: one relevance line, one per other axis.

    A watchlist match already says which layer decided the verdict, so the generic layer line
    is dropped when a specific match explains the same axis. Printing both reads like a stutter.
    """
    specific = any(entry["kind"] in _SPECIFIC_RELEVANCE for entry in because)
    lines = []
    for entry in because:
        if entry["kind"] == "layer" and specific:
            continue
        if entry["kind"] not in _SPECIFIC_RELEVANCE + (
                "layer", "publication_age", "severity", "retrieval", "story"):
            continue
        lines.append(f"{entry['axis']}: {entry['detail']}")
    return lines


def _acknowledged_hashes(conn):
    return {row[0] for row in conn.execute(
        "SELECT subject_id FROM acknowledgments WHERE subject_type = 'signal'")}


def _acknowledged_stories(conn):
    """Stories with at least one acknowledged member.

    Acknowledging one outlet's report reviews the development. Leaving the other copies
    eligible would resurrect the same story under a different headline the next morning.
    """
    return {row[0] for row in conn.execute(
        "SELECT DISTINCT s.cluster_key FROM seen_items s "
        "JOIN acknowledgments a ON a.subject_id = s.item_hash "
        "AND a.subject_type = 'signal' "
        "WHERE s.cluster_key IS NOT NULL AND s.cluster_key != ''")}


def _attention(conn, limit):
    """Visible, flagged, not yet acknowledged, in the engine's own priority order.

    Returns ``(entries, folded)``; ``folded`` counts further reports of a development that is
    already represented, so the caller can say why the list is shorter than the batch.
    """
    wanted = max(0, limit)
    if not wanted:
        return [], 0
    rows, _total = hbnscan.select_signals(conn, order="priority", limit=wanted * 4 + 20)
    seen = _acknowledged_hashes(conn)
    reviewed_stories = _acknowledged_stories(conn)
    keys = [row["cluster_key"] or "" for row in rows]
    coverage = hbnscan.cluster_coverage_map(conn, keys)
    entries, stories, folded = [], set(), 0
    for row in rows:
        if row["item_hash"] in seen:
            continue
        story = row["cluster_key"] or ""
        if story and story in reviewed_stories:
            continue
        if story and story in stories:
            # The same development from another outlet: already represented above.
            folded += 1
            continue
        entries.append(_signal_entry(conn, row, independence=coverage))
        if story:
            stories.add(story)
        if len(entries) >= wanted:
            break
    return entries, folded


def _watchlist_activity(conn, since, limit):
    """Declared-interest hits in the window, whether or not they lead the priority list."""
    if not limit:
        return []
    rows = conn.execute(
        "SELECT " + ", ".join(hbnscan.SIGNAL_COLUMNS) + " FROM seen_items "
        f"WHERE {hbnscan.VISIBLE_SQL} AND seen_at >= ? "
        "AND (source_layer = 'watchlist' OR verdict_reason LIKE 'rule:%') "
        "ORDER BY seen_at DESC LIMIT ?", (since, limit)).fetchall()
    keys = [row["cluster_key"] or "" for row in rows]
    coverage = hbnscan.cluster_coverage_map(conn, keys)
    return [_signal_entry(conn, row, independence=coverage) for row in rows]


def _dossier_updates(conn, since, limit):
    if not limit:
        return []
    rows = conn.execute(
        "SELECT d.id, d.name, d.status, d.updated_at, "
        "(SELECT COUNT(*) FROM dossier_items i WHERE i.dossier_id = d.id) AS items, "
        "(SELECT COUNT(*) FROM actions a WHERE a.dossier_id = d.id AND a.status = 'open') "
        "AS open_actions FROM dossiers d WHERE COALESCE(d.updated_at, '') >= ? "
        "ORDER BY d.updated_at DESC LIMIT ?", (since, limit)).fetchall()
    return [dict(row) for row in rows]


def _action_rows(conn):
    """Open actions only; completed work belongs in the action list, not the briefing."""
    rows = conn.execute(
        "SELECT id, title, detail, status, priority, due_date, dossier_id, item_hash "
        "FROM actions WHERE status IN ('open', 'in_progress') "
        "ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, "
        "CASE WHEN due_date IS NULL OR due_date = '' THEN 1 ELSE 0 END, due_date, id"
    ).fetchall()
    return [dict(row) for row in rows]


def _deadlines(actions, today, horizon_days):
    overdue, upcoming = [], []
    for action in actions:
        due = (action.get("due_date") or "").strip()
        if len(due) != 10:
            continue
        if due < today:
            overdue.append({**action, "days": (datetime.fromisoformat(today)
                                               - datetime.fromisoformat(due)).days})
        elif due <= (datetime.fromisoformat(today)
                     + timedelta(days=horizon_days)).date().isoformat():
            upcoming.append({**action, "days": (datetime.fromisoformat(due)
                                                - datetime.fromisoformat(today)).days})
    overdue.sort(key=lambda entry: entry["due_date"])
    upcoming.sort(key=lambda entry: entry["due_date"])
    return {"overdue": overdue, "upcoming": upcoming}


def _source_failures(conn, limit):
    """Feeds that could not be read, or have not been read. Health has one definition."""
    import hbworkspace
    if not limit:
        return []
    health = hbworkspace.source_health(conn)
    broken = [entry for entry in health if entry["status"] in ("failing", "never", "stale")]
    order = {"failing": 0, "never": 1, "stale": 2}
    broken.sort(key=lambda entry: (order[entry["status"]], entry["source"]))
    return broken[:limit]


def build(conn, *, detail="standard", days=None, since="", now=None, save=True):
    """Assemble the briefing. Deterministic: no model call, no network, no mutation of signals."""
    detail = detail if detail in DETAIL_LEVELS else "standard"
    caps = _caps(detail)
    now = now or datetime.now()
    today = now.date().isoformat()

    changes = hbnscan.review_subject(conn, since=since, days=days, save=save)
    window_since = changes["since"]

    attention, folded = _attention(conn, caps["attention"])
    watchlist = _watchlist_activity(conn, window_since, caps["watchlist"])
    updates = changes["story_updates"][:caps["updates"]]
    revised = changes["revised_assessments"][:caps["revised"]]
    dossiers = _dossier_updates(conn, window_since, caps["dossiers"])
    actions = _action_rows(conn)
    deadlines = _deadlines(actions, today, DEADLINE_DAYS.get(detail, 7))
    failures = _source_failures(conn, caps["failures"])

    new_signals = changes["new_signals"]
    shown = {entry["hash"] for entry in attention}
    lower = [entry for entry in new_signals if entry["item_hash"] not in shown]
    lower_priority = {
        "count": len(lower),
        "titles": [entry["title"] for entry in lower[:caps["lower"]]],
    }

    uncertainty = []
    screened = [entry for entry in attention if entry["evidence"] < EVIDENCE_FLOOR]
    if screened:
        uncertainty.append(
            f"{len(screened)} development(s) rest on the feed entry only; their articles were "
            "not read, so the verdict is about the headline, not the reporting")
    unresolved = [entry for entry in attention if entry["independence"] == "unknown"]
    if unresolved:
        uncertainty.append(
            f"{len(unresolved)} development(s) have an unresolved publisher link, so whether "
            "several outlets carried them cannot be determined")
    multiple = [entry for entry in attention if entry["independence"] == "multiple_hosts"]
    if multiple:
        uncertainty.append(
            f"{len(multiple)} development(s) appear on more than one publisher host; that is "
            "not the same as independent corroboration")
    if lower_priority["count"]:
        uncertainty.append(
            f"{lower_priority['count']} further new signal(s) are listed below; they are new "
            "but did not earn a place in the priority list")

    if folded:
        uncertainty.append(
            f"{folded} further report(s) repeated a development already listed above; they are "
            "counted once here, because repetition is not corroboration")

    counts = {
        "attention": len(attention),
        "new_signals": len(new_signals),
        "watchlist": len(watchlist),
        "story_updates": len(updates),
        "revised": len(revised),
        "dossiers": len(dossiers),
        "actions": len(actions),
        "overdue": len(deadlines["overdue"]),
        "upcoming": len(deadlines["upcoming"]),
        "source_failures": len(failures),
        "lower_priority": lower_priority["count"],
        "duplicate_copies": folded,
    }

    overview = _overview(counts, changes)

    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "detail": detail,
        "window": {"since": window_since, "until": changes["until"],
                   "basis": changes.get("basis") or "", "acknowledged_at":
                   changes.get("acknowledged_at") or ""},
        "overview": overview,
        "counts": counts,
        "attention": attention,
        "watchlist_activity": watchlist,
        "story_updates": updates,
        "revised_assessments": revised,
        "dossier_updates": dossiers,
        "deadlines": deadlines,
        "actions": actions[:caps["actions"]],
        "source_failures": failures,
        "lower_priority": lower_priority,
        "uncertainty": uncertainty,
        "notes": [
            "deterministic: composed from stored signals, no model call",
            "priority is the engine's four-value ordering; the reasons are in the explanation",
            "coverage counts delivery and publisher hosts, not independent publishers",
        ],
    }


def acknowledge(conn, briefing, note=""):
    """Record that the briefing was read — and that its developments were seen.

    Acknowledging the briefing alone would move the window while leaving every listed signal
    unacknowledged, so the next briefing would repeat exactly what was just read. The signals
    a briefing showed are acknowledged with it; nothing is dismissed or deleted.
    """
    hbnscan.acknowledge(conn, "briefing", "all", note)
    showing = 0
    for entry in briefing.get("attention") or []:
        hbnscan.acknowledge(conn, "signal", entry["hash"], note or "shown in the briefing")
        showing += 1
    return {"briefing": True, "signals": showing}


def _overview(counts, changes):
    """A few sentences of framing fact, never a summary of things the reader can see."""
    lines = []
    basis = changes.get("basis") or "the selected window"
    lines.append(f"Compared with {basis} ({changes['since']}).")
    if counts["attention"]:
        lines.append(f"{counts['attention']} development(s) need a look; they are listed in "
                     "priority order below.")
    else:
        lines.append("Nothing in the priority list is awaiting you.")
    if counts["new_signals"] or counts["story_updates"]:
        lines.append(
            f"{counts['new_signals']} new signal(s) and {counts['story_updates']} update(s) to "
            "stories you were already following.")
    if counts["revised"]:
        lines.append(f"{counts['revised']} earlier judgement(s) were revised.")
    if counts["overdue"]:
        lines.append(f"{counts['overdue']} action(s) are overdue.")
    if counts["source_failures"]:
        lines.append(f"{counts['source_failures']} source(s) could not be read.")
    return lines


def render_markdown(briefing, title="Daily briefing"):
    """The briefing as Markdown. Sections with nothing in them are omitted, not emptied."""
    lines = [f"# {title}", "",
             f"_{briefing['generated_at']} · {briefing['detail']} · compared with "
             f"{briefing['window']['basis'] or 'the selected window'}_", ""]

    lines.extend(briefing["overview"])
    lines.append("")

    def section(heading, entries, render):
        if not entries:
            return
        lines.append(f"## {heading}")
        lines.append("")
        for entry in entries:
            lines.append(render(entry))
        lines.append("")

    def signal_line(entry):
        why = "; ".join(entry["why"][:3])
        return (f"- **[{entry['severity']}] {entry['title']}** — {entry['category']}"
                f" · {entry['priority']} ({entry['precedence']})"
                f" · {entry['source'] or 'unknown source'}"
                + (f"\n  - {why}" if why else "")
                + (f"\n  - evidence {entry['evidence']:.1f}; "
                   f"{entry['occurrences']} stored occurrence(s); "
                   f"{entry['independence'] or 'independence unknown'}"))

    section("Priority developments", briefing["attention"], signal_line)
    section("Watchlist activity", briefing["watchlist_activity"], signal_line)
    section("New developments in existing stories", briefing["story_updates"],
            lambda entry: f"- **[{entry['severity']}] {entry['title']}** — {entry['source']}"
                          f" (story first seen {entry.get('story_first_seen', '')[:10]})")
    section("Revised assessments", briefing["revised_assessments"],
            lambda entry: f"- {entry['title']}: {entry['from']['severity'] or 'none'}"
                          f"/{entry['from']['category'] or 'other'} → "
                          f"{entry['to']['severity'] or 'none'}/"
                          f"{entry['to']['category'] or 'other'} ({entry['method']})")
    section("Research dossiers", briefing["dossier_updates"],
            lambda entry: f"- {entry['name']} — {entry['items']} signal(s), "
                          f"{entry['open_actions']} open action(s), {entry['status']}")
    section("Overdue", briefing["deadlines"]["overdue"],
            lambda entry: f"- {entry['title']} — due {entry['due_date']} "
                          f"({entry['days']} day(s) late)")
    section("Approaching", briefing["deadlines"]["upcoming"],
            lambda entry: f"- {entry['title']} — due {entry['due_date']}")
    section("Open actions", briefing["actions"],
            lambda entry: f"- [{entry['priority']}] {entry['title']}"
                          + (f" — due {entry['due_date']}" if entry.get("due_date") else ""))
    section("Sources that could not be read", briefing["source_failures"],
            lambda entry: f"- {entry['source']}: {entry['status']}"
                          + (f" (HTTP {entry['http_status']})" if entry["http_status"] else "")
                          + (f" — {entry['error'][:120]}" if entry["error"] else ""))
    if briefing["lower_priority"]["count"]:
        lines.append("## Lower priority")
        lines.append("")
        lines.append(f"{briefing['lower_priority']['count']} further new signal(s) that did "
                     "not earn a place above.")
        for line in briefing["lower_priority"]["titles"]:
            lines.append(f"- {line}")
        lines.append("")
    section("What this briefing cannot tell you", briefing["uncertainty"],
            lambda entry: f"- {entry}")
    lines.extend(f"_{note}_" for note in briefing["notes"])
    return "\n".join(lines).rstrip()
