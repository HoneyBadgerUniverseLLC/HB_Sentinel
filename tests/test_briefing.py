"""The Daily Briefing Centre: a deterministic answer to "what needs me today"."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import hbbriefing
import hbnscan
import hbworkspace


class BriefingCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        for name, value in (("DB_PATH", self.root / "state.db"),
                            ("SETTINGS_PATH", self.root / "s.json")):
            patch = mock.patch.object(hbnscan, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(hbnscan, "load_settings",
                                  return_value=dict(hbnscan.DEFAULT_SETTINGS))
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(hbnscan, "load_feeds", return_value=[])
        patch.start()
        self.addCleanup(patch.stop)
        self.conn = hbnscan.init_db()
        self.addCleanup(self.conn.close)

    def add(self, item_hash, title, *, severity="high", story="", layer="heuristic",
            reason="", seen_at=None, published=None, deep_read=0, facts="[]",
            excerpt="", flagged=1, dismissed=0, feed="https://feed.test/rss"):
        seen_at = seen_at or (datetime.now() - timedelta(hours=1)).isoformat(
            timespec="seconds")
        published = published if published is not None else (
            datetime.now() - timedelta(hours=2)).date().isoformat()
        self.conn.execute(
            "INSERT INTO seen_items (item_hash, title, link, feed_url, flagged, summary, "
            "seen_at, category, severity, entities, action, facts, confidence, deep_read, "
            "dismissed, published, source_layer, verdict_reason, cluster_key, title_key) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'policy', ?, '{}', '', ?, 0.4, ?, ?, ?, ?, ?, ?, '')",
            (item_hash, title, f"https://e.test/{item_hash}", feed, flagged, "", seen_at,
             severity, facts, deep_read, dismissed, published, layer, reason, story))
        self.conn.commit()
        return item_hash


class CompositionTest(BriefingCase):
    def test_the_briefing_answers_the_questions_it_promises(self):
        self.add("h1", "FTC sues ISP over hidden fees", severity="high", story="u:isp",
                 layer="watchlist", reason="rule: isp")
        briefing = hbbriefing.build(self.conn)
        for key in ("overview", "attention", "watchlist_activity", "story_updates",
                    "revised_assessments", "dossier_updates", "deadlines", "actions",
                    "source_failures", "lower_priority", "uncertainty"):
            self.assertIn(key, briefing)

    def test_a_development_is_listed_once_even_when_several_outlets_carry_it(self):
        self.add("h1", "Acme fined again", story="u:acme")
        self.add("h2", "Acme fined again - wire", story="u:acme", severity="low")
        self.add("h3", "Acme fined again | other", story="u:acme", severity="low")
        briefing = hbbriefing.build(self.conn)
        self.assertEqual([entry["hash"] for entry in briefing["attention"]], ["h1"])
        self.assertEqual(briefing["counts"]["duplicate_copies"], 2)
        self.assertTrue(any("repetition is not corroboration" in line
                            for line in briefing["uncertainty"]))

    def test_declared_interest_leads_the_priority_list(self):
        self.add("low", "Minor notice", severity="low", story="u:1")
        self.add("watch", "Acme fined", severity="medium", story="u:2", layer="watchlist",
                 reason="rule: acme")
        briefing = hbbriefing.build(self.conn)
        self.assertEqual(briefing["attention"][0]["hash"], "watch")
        self.assertEqual(briefing["attention"][0]["precedence"], "declared intent")

    def test_an_acknowledged_signal_drops_out_of_the_list_but_stays_stored(self):
        item = self.add("h1", "Acme fined", story="u:acme")
        self.assertTrue(hbbriefing.build(self.conn)["attention"])
        hbnscan.acknowledge(self.conn, "signal", item)
        briefing = hbbriefing.build(self.conn)
        self.assertEqual(briefing["attention"], [])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM seen_items WHERE item_hash = ?", (item,)).fetchone()[0], 1)

    def test_acknowledging_one_report_reviews_the_whole_story(self):
        lead = self.add("h1", "Acme fined again", story="u:acme")
        self.add("h2", "Acme fined again - wire", story="u:acme", severity="low")
        hbnscan.acknowledge(self.conn, "signal", lead)
        briefing = hbbriefing.build(self.conn)
        self.assertEqual(briefing["attention"], [],
                         "a copy must not resurrect a story that was already reviewed")

    def test_dismissed_and_unflagged_rows_are_not_briefed(self):
        self.add("gone", "Dismissed thing", dismissed=1)
        self.add("quiet", "Not a signal", flagged=0)
        self.assertEqual(hbbriefing.build(self.conn)["attention"], [])

    def test_the_window_states_which_watermark_it_used(self):
        self.add("h1", "Acme fined")
        plain = hbbriefing.build(self.conn, days=2)
        self.assertEqual(plain["window"]["basis"], "last 2 day(s)")
        hbnscan.acknowledge(self.conn, "briefing", "all")
        acknowledged = hbbriefing.build(self.conn)
        self.assertEqual(acknowledged["window"]["basis"], "last acknowledgment")
        self.assertTrue(acknowledged["window"]["acknowledged_at"])


class DetailLevelTest(BriefingCase):
    def test_concise_caps_the_priority_list_and_detailed_does_not(self):
        for index in range(12):
            self.add(f"h{index}", f"Development {index}", story=f"u:{index}")
        concise = hbbriefing.build(self.conn, detail="concise")
        detailed = hbbriefing.build(self.conn, detail="detailed")
        self.assertEqual(len(concise["attention"]), hbbriefing.CAPS["concise"]["attention"])
        self.assertEqual(len(detailed["attention"]), 12)
        self.assertGreater(concise["counts"]["lower_priority"], 0,
                           "a concise briefing must push the rest below")
        self.assertEqual(detailed["counts"]["lower_priority"], 0)

    def test_an_unknown_detail_level_falls_back_rather_than_failing(self):
        self.add("h1", "Acme fined")
        self.assertEqual(hbbriefing.build(self.conn, detail="novel")["detail"], "standard")

    def test_a_quiet_day_is_short_rather_than_empty_sections(self):
        rendered = hbbriefing.render_markdown(hbbriefing.build(self.conn))
        self.assertIn("Nothing in the priority list is awaiting you.", rendered)
        self.assertNotIn("## Priority developments", rendered)
        self.assertNotIn("## Sources that could not be read", rendered)


class SectionsTest(BriefingCase):
    def test_deadlines_split_overdue_from_approaching_and_ignore_completed_work(self):
        today = datetime.now().date()
        hbworkspace.create_action(self.conn, "Late filing",
                                  due_date=(today - timedelta(days=3)).isoformat())
        hbworkspace.create_action(self.conn, "Soon filing",
                                  due_date=(today + timedelta(days=2)).isoformat())
        hbworkspace.create_action(self.conn, "Far filing",
                                  due_date=(today + timedelta(days=40)).isoformat())
        done = hbworkspace.create_action(
            self.conn, "Finished", due_date=(today - timedelta(days=9)).isoformat())
        hbworkspace.update_action(self.conn, done, status="done")
        deadlines = hbbriefing.build(self.conn)["deadlines"]
        self.assertEqual([entry["title"] for entry in deadlines["overdue"]], ["Late filing"])
        self.assertEqual([entry["title"] for entry in deadlines["upcoming"]], ["Soon filing"])

    def test_a_failing_source_is_reported(self):
        with mock.patch.object(hbnscan, "load_feeds",
                               return_value=["https://broken.test/rss"]):
            self.conn.execute(
                "INSERT INTO feed_state (feed_url, last_error, failures) "
                "VALUES ('https://broken.test/rss', 'timed out', 4)")
            self.conn.commit()
            failures = hbbriefing.build(self.conn)["source_failures"]
        self.assertEqual(failures[0]["source"], "broken.test")
        self.assertEqual(failures[0]["status"], "failing")

    def test_a_dossier_that_moved_is_listed(self):
        self.add("h1", "Acme fined")
        dossier = hbworkspace.create_dossier(self.conn, "Acme")
        hbworkspace.add_item(self.conn, dossier, "h1")
        self.conn.commit()
        updates = hbbriefing.build(self.conn, days=1)["dossier_updates"]
        self.assertEqual(updates[0]["name"], "Acme")
        self.assertEqual(updates[0]["items"], 1)

    def test_a_screened_item_is_flagged_as_thin_evidence(self):
        self.add("h1", "Acme fined", deep_read=0, facts="[]", excerpt="")
        briefing = hbbriefing.build(self.conn)
        self.assertEqual(briefing["attention"][0]["evidence"], 0.2)
        self.assertTrue(any("feed entry only" in line for line in briefing["uncertainty"]))

    def test_a_deep_read_with_facts_is_not_flagged_as_thin(self):
        self.add("h1", "Acme fined", deep_read=1, facts='["a quoted fact"]', excerpt="s")
        briefing = hbbriefing.build(self.conn)
        self.assertFalse(any("feed entry only" in line for line in briefing["uncertainty"]))

    def test_a_revised_assessment_appears_with_both_sides(self):
        item = self.add("h1", "Acme fined", story="u:acme")
        hbnscan.record_assessment(self.conn, item, link="https://e.test/h1",
                                  method="heuristic", layer="heuristic", category="policy",
                                  severity="medium", analysis="first")
        hbnscan.record_assessment(self.conn, item, link="https://e.test/h1",
                                  method="watchlist", layer="watchlist", category="policy",
                                  severity="high", analysis="second")
        self.conn.commit()
        revised = hbbriefing.build(self.conn)["revised_assessments"]
        self.assertEqual(revised[0]["from"]["severity"], "medium")
        self.assertEqual(revised[0]["to"]["severity"], "high")


class RenderingTest(BriefingCase):
    def test_the_markdown_says_what_it_is_and_carries_the_reasons(self):
        self.add("h1", "FTC sues ISP", severity="high", story="u:isp", layer="watchlist",
                 reason="rule: isp")
        rendered = hbbriefing.render_markdown(hbbriefing.build(self.conn))
        self.assertTrue(rendered.startswith("# Daily briefing"))
        self.assertIn("## Priority developments", rendered)
        self.assertIn("relevance: isp", rendered, "the rule that matched must be named")
        self.assertIn("declared intent", rendered)
        self.assertIn("not independent publishers", rendered)

    def test_rendering_is_deterministic_for_the_same_data(self):
        self.add("h1", "Acme fined", story="u:acme")
        first = hbbriefing.build(self.conn, now=datetime(2026, 11, 27, 9, 0, 0), save=False)
        second = hbbriefing.build(self.conn, now=datetime(2026, 11, 27, 9, 0, 0), save=False)
        self.assertEqual(hbbriefing.render_markdown(first), hbbriefing.render_markdown(second))


class CommandTest(BriefingCase):
    def run_cli(self, *argv):
        import contextlib
        import io
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = hbworkspace.main(list(argv))
        return code, output.getvalue()

    def test_the_command_prints_a_briefing(self):
        self.add("h1", "FTC sues ISP", story="u:isp", layer="watchlist", reason="rule: isp")
        code, text = self.run_cli("briefing", "--detail", "concise")
        self.assertEqual(code, 0, text)
        self.assertIn("# Daily briefing", text)
        self.assertIn("FTC sues ISP", text)

    def test_json_output_is_machine_readable(self):
        self.add("h1", "FTC sues ISP", story="u:isp")
        code, text = self.run_cli("briefing", "--json")
        self.assertEqual(code, 0)
        briefing = json.loads(text)
        self.assertEqual(briefing["counts"]["attention"], 1)

    def test_ack_after_reading_clears_the_next_briefing(self):
        self.add("h1", "FTC sues ISP", story="u:isp")
        code, text = self.run_cli("briefing", "--ack")
        self.assertEqual(code, 0, text)
        code, text = self.run_cli("briefing")
        self.assertEqual(code, 0)
        self.assertIn("Nothing in the priority list is awaiting you.", text)

    def test_export_writes_the_briefing_to_a_file(self):
        self.add("h1", "FTC sues ISP", story="u:isp")
        target = self.root / "briefing.md"
        code, text = self.run_cli("briefing", "--export", str(target))
        self.assertEqual(code, 0, text)
        self.assertIn("# Daily briefing", target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
