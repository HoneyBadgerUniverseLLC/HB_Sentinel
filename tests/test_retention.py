"""Retention is a preservation boundary, not a trash collector.

Pruning exists to stop old unflagged monitoring data from growing forever. It must never
delete something the user deliberately kept: a signal in a dossier, one a note or an action
points at, or one explicitly preserved. These tests pin that boundary and the preview that
explains it.
"""
import contextlib
import io
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import hbnscan
import hbworkspace


class RetentionCase(unittest.TestCase):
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
        self.conn = hbnscan.init_db()
        self.addCleanup(self.conn.close)

    def add(self, item_hash, title, *, flagged=0, seen_at=None, preserved=0):
        seen_at = seen_at or (datetime.now() - timedelta(days=200)).isoformat(
            timespec="seconds")
        self.conn.execute(
            "INSERT INTO seen_items (item_hash, title, link, feed_url, flagged, summary, "
            "seen_at, category, severity, dismissed, preserved) "
            "VALUES (?, ?, ?, 'https://feed.test/rss', ?, '', ?, 'policy', 'low', 0, ?)",
            (item_hash, title, f"https://e.test/{item_hash}", flagged, seen_at, preserved))
        self.conn.commit()
        return item_hash

    def add_dossier_item(self, item_hash):
        cursor = self.conn.execute(
            "INSERT INTO dossiers (name) VALUES ('Dossier')")
        dossier_id = cursor.lastrowid
        self.conn.execute(
            "INSERT INTO dossier_items (dossier_id, item_hash, added_at) VALUES (?, ?, ?)",
            (dossier_id, item_hash, datetime.now().isoformat(timespec="seconds")))
        self.conn.commit()

    def add_note(self, item_hash):
        self.conn.execute(
            "INSERT INTO notes (dossier_id, item_hash, body, created_at) VALUES (NULL, ?, "
            "'worth keeping', ?)", (item_hash, datetime.now().isoformat(timespec="seconds")))
        self.conn.commit()

    def add_action(self, item_hash):
        self.conn.execute(
            "INSERT INTO actions (title, item_hash, status) VALUES ('Act on this', ?, 'open')",
            (item_hash,))
        self.conn.commit()

    def record_assessment(self, item_hash):
        hbnscan.record_assessment(self.conn, item_hash, link=f"https://e.test/{item_hash}",
                                  method="heuristic", layer="heuristic", category="policy",
                                  severity="low")
        self.conn.commit()

    def count(self, table, item_hash=None):
        if item_hash is None:
            return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        return self.conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE item_hash = ?", (item_hash,)).fetchone()[0]


class PreservationBoundaryTest(RetentionCase):
    def test_an_old_unflagged_row_in_a_dossier_survives(self):
        self.add("kept", "In a dossier")
        self.add_dossier_item("kept")
        self.record_assessment("kept")
        hbnscan.prune_old_items(self.conn, days=90)
        self.conn.commit()
        self.assertEqual(self.count("seen_items", "kept"), 1)
        self.assertEqual(len(hbnscan.assessment_history(self.conn, "kept")), 1,
                         "assessment history for preserved research must stay")

    def test_an_old_unflagged_row_referenced_by_a_note_survives(self):
        self.add("kept", "Noted")
        self.add_note("kept")
        hbnscan.prune_old_items(self.conn, days=90)
        self.conn.commit()
        self.assertEqual(self.count("seen_items", "kept"), 1)

    def test_an_old_unflagged_row_that_is_evidence_for_an_action_survives(self):
        self.add("kept", "Action evidence")
        self.add_action("kept")
        hbnscan.prune_old_items(self.conn, days=90)
        self.conn.commit()
        self.assertEqual(self.count("seen_items", "kept"), 1)

    def test_an_explicitly_preserved_row_survives_without_any_reference(self):
        self.add("kept", "Pinned", preserved=1)
        hbnscan.prune_old_items(self.conn, days=90)
        self.conn.commit()
        self.assertEqual(self.count("seen_items", "kept"), 1)

    def test_an_unreferenced_old_unflagged_row_is_removed_with_its_derived_rows(self):
        self.add("drop", "Transient noise")
        self.record_assessment("drop")
        self.conn.execute(
            "INSERT INTO story_bands (item_hash, band, sig) VALUES ('drop', 1, 's')")
        self.conn.execute(
            "INSERT INTO story_links (item_hash, other_hash, relation) "
            "VALUES ('drop', 'other', 'duplicate')")
        self.conn.execute(
            "INSERT INTO sent_alerts (item_hash, sent_at) VALUES ('drop', '2020-01-01')")
        self.conn.commit()
        result = hbnscan.prune_old_items(self.conn, days=90)
        self.conn.commit()
        self.assertEqual(result["removed"], 1)
        self.assertEqual(self.count("seen_items", "drop"), 0)
        self.assertEqual(self.count("assessment_history", "drop"), 0)
        self.assertEqual(self.count("story_bands", "drop"), 0)
        self.assertEqual(self.count("story_links", "drop"), 0)
        self.assertEqual(self.count("sent_alerts", "drop"), 0)

    def test_flagged_rows_are_not_candidates(self):
        self.add("keep", "Flagged", flagged=1)
        result = hbnscan.prune_old_items(self.conn, days=90)
        self.conn.commit()
        self.assertEqual(result["candidates"], 0)
        self.assertEqual(self.count("seen_items", "keep"), 1)


class RetentionPreviewTest(RetentionCase):
    def test_preview_reports_what_would_happen_without_deleting(self):
        self.add("drop", "Transient")
        self.add("kept", "Dossed")
        self.add_dossier_item("kept")
        preview = hbnscan.retention_preview(self.conn, days=90)
        self.assertEqual(preview["removable"], 1)
        self.assertEqual(preview["kept"], 1)
        self.assertEqual(preview["protected"][0]["reason"], "in a dossier")
        self.assertEqual(self.count("seen_items", "drop"), 1, "a preview must not delete")
        self.assertEqual(self.count("seen_items", "kept"), 1)

    def test_a_quiet_database_previews_to_nothing(self):
        preview = hbnscan.retention_preview(self.conn, days=90)
        self.assertEqual(preview["candidates"], 0)
        self.assertEqual(preview["removable"], 0)


class PreserveItemTest(RetentionCase):
    def test_preserve_marks_and_unmarks(self):
        self.add("h1", "Pinnable")
        self.assertEqual(hbnscan.preserve_item(self.conn, "h1"), "preserved")
        self.assertEqual(hbnscan.preserve_item(self.conn, "h1", preserve=False),
                         "unpreserved")
        self.assertEqual(hbnscan.preserve_item(self.conn, "missing"), None)

    def test_preserve_is_independent_of_flagging(self):
        self.add("h1", "Unflagged but kept", flagged=0)
        hbnscan.preserve_item(self.conn, "h1")
        hbnscan.prune_old_items(self.conn, days=90)
        self.conn.commit()
        self.assertEqual(self.count("seen_items", "h1"), 1)


class RetentionCommandTest(RetentionCase):
    def run_cli(self, *argv):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = hbworkspace.main(list(argv))
        return code, output.getvalue()

    def test_the_retention_command_previews_by_default(self):
        self.add("drop", "Transient")
        code, text = self.run_cli("retention", "--days", "90")
        self.assertEqual(code, 0, text)
        self.assertIn("would be removed", text)
        self.assertEqual(self.count("seen_items", "drop"), 1, "preview must not delete")

    def test_the_retention_command_prunes_when_asked(self):
        self.add("drop", "Transient")
        code, text = self.run_cli("retention", "--days", "90", "--prune")
        self.assertEqual(code, 0, text)
        self.assertIn("removed 1", text)
        self.assertEqual(self.count("seen_items", "drop"), 0)

    def test_the_preserve_command_marks_a_signal(self):
        self.add("h1", "Pinnable")
        code, text = self.run_cli("preserve", "h1")
        self.assertEqual(code, 0, text)
        self.assertEqual(
            self.conn.execute("SELECT preserved FROM seen_items WHERE item_hash = 'h1'")
            .fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
