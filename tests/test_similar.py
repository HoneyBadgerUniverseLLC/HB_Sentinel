import tempfile
import unittest
from pathlib import Path
from unittest import mock

import hbnscan
import hbsimilar

BODY = ("The regulator said on Thursday that Acme Fiber must open its poles to competitors "
        "within ninety days, ending a two-year dispute over access rates in rural counties. "
        "Acme said it would review the order and did not rule out an appeal.")


class SimilarityModuleTest(unittest.TestCase):
    def test_shingles_normalise_case_and_punctuation(self):
        left = hbsimilar.shingles("Acme, WINS the Permit today!")
        right = hbsimilar.shingles("acme wins the permit today")
        self.assertEqual(left, right)
        self.assertEqual(left, {"acme wins the permit", "wins the permit today"})

    def test_short_text_becomes_one_shingle(self):
        self.assertEqual(hbsimilar.shingles("two words"), {"two words"})
        self.assertEqual(hbsimilar.shingles(""), set())

    def test_rewritten_wire_copy_scores_above_the_default_threshold(self):
        original = f"Acme must open its poles, regulator says. {BODY}"
        rewrite = f"Regulator orders Acme Fiber to share poles. {BODY}"
        self.assertEqual(hbsimilar.similarity(original, original), 1.0)
        self.assertGreaterEqual(hbsimilar.similarity(original, rewrite), 0.7)

    def test_unrelated_stories_score_low(self):
        other = ("A bank agreed to pay a penalty over mortgage servicing failures in three "
                 "states, the consumer bureau said, without admitting the findings.")
        self.assertLess(hbsimilar.similarity(BODY, other), 0.2)

    def test_signatures_and_bands_are_deterministic(self):
        shingles = hbsimilar.shingles(BODY)
        first = hbsimilar.signature(shingles)
        second = hbsimilar.signature(hbsimilar.shingles(BODY))
        self.assertEqual(first, second)
        self.assertEqual(len(first), hbsimilar.SIGNATURE_SIZE)
        bands = hbsimilar.bands(first)
        self.assertEqual(len(bands), hbsimilar.BAND_COUNT)
        self.assertEqual(bands, hbsimilar.bands(first))

    def test_bands_differ_for_different_text(self):
        left = dict(hbsimilar.bands(hbsimilar.signature(hbsimilar.shingles(BODY))))
        right = dict(hbsimilar.bands(hbsimilar.signature(
            hbsimilar.shingles("Completely different subject: a recall of children's toys."))))
        self.assertNotEqual(left, right)

    def test_jaccard_edges(self):
        self.assertEqual(hbsimilar.jaccard(set(), {"a"}), 0.0)
        self.assertEqual(hbsimilar.jaccard({"a", "b"}, {"a", "b"}), 1.0)
        self.assertEqual(hbsimilar.jaccard({"a"}, {"b"}), 0.0)

    def test_containment_ignores_an_added_qualifier(self):
        short = hbsimilar.headline_shingles("FTC sues Acme Fiber over deceptive billing")
        longer = hbsimilar.headline_shingles(
            "FTC sues Acme Fiber over deceptive billing practices")
        self.assertEqual(hbsimilar.containment(short, longer), 1.0)
        self.assertLess(hbsimilar.jaccard(short, longer), 1.0,
                        "Jaccard is diluted by the extra words; containment is not")

    def test_containment_edges(self):
        self.assertEqual(hbsimilar.containment(set(), {"a"}), 0.0)
        self.assertEqual(hbsimilar.containment({"a"}, {"a"}), 1.0)


class HeadlineExtensionTest(unittest.TestCase):
    """The exact headline rule: one headline plus a qualifier at either end."""

    def test_qualifier_at_the_end_is_the_same_headline(self):
        self.assertTrue(hbsimilar.headline_extension(
            "FTC sues Acme Fiber over deceptive billing",
            "FTC sues Acme Fiber over deceptive billing practices"))

    def test_qualifier_at_the_start_is_the_same_headline(self):
        self.assertTrue(hbsimilar.headline_extension(
            "FTC sues Acme Fiber over deceptive billing",
            "Breaking: FTC sues Acme Fiber over deceptive billing"))

    def test_case_and_punctuation_do_not_matter(self):
        self.assertTrue(hbsimilar.headline_extension(
            "FTC sues Acme Fiber over deceptive billing",
            "FTC SUES ACME FIBER OVER DECEPTIVE BILLING!"))

    def test_substituted_fact_is_a_different_headline(self):
        self.assertFalse(hbsimilar.headline_extension(
            "Acme Fiber outage hits Ohio customers",
            "Acme Fiber outage hits Indiana customers"))
        self.assertFalse(hbsimilar.headline_extension(
            "Regulator fines Acme Fiber twenty million dollars over billing",
            "Regulator fines Acme Fiber thirty million dollars over billing"))

    def test_inserted_word_is_a_different_headline(self):
        self.assertFalse(hbsimilar.headline_extension(
            "FTC sues Acme Fiber over deceptive billing",
            "FTC sues Acme Fiber in court over deceptive billing"))

    def test_a_short_stub_does_not_absorb_a_longer_headline(self):
        self.assertFalse(hbsimilar.headline_extension(
            "Acme Fiber raises", "Acme Fiber raises prices for business customers"))


class GroupEvidenceTest(unittest.TestCase):
    """The decision rule on its own, before any storage is involved."""

    def test_appended_qualifier_with_a_rewritten_summary_groups(self):
        # The QA case: same headline plus a qualifier, and two outlets write their own summary.
        evidence = hbsimilar.group_evidence(
            "FTC sues Acme Fiber over deceptive billing",
            "The Federal Trade Commission filed suit against Acme Fiber.",
            "FTC sues Acme Fiber over deceptive billing practices",
            "Regulators accuse the provider of charging for unordered services.")
        self.assertIsNotNone(evidence)
        self.assertEqual(evidence["method"], "headline")
        self.assertLess(evidence["body"] or 0.0, hbsimilar.DEFAULT_THRESHOLD,
                        "the summary alone would not have grouped these")

    def test_substituted_fact_does_not_group(self):
        self.assertIsNone(hbsimilar.group_evidence(
            "Acme Fiber outage hits Ohio customers",
            "Service was restored after four hours, the carrier said.",
            "Acme Fiber outage hits Indiana customers",
            "Crews worked overnight after a damaged conduit cut service."))

    def test_rewritten_headline_still_groups_on_shared_content(self):
        evidence = hbsimilar.group_evidence(
            "Acme must open its poles, regulator says", BODY,
            "Regulator orders Acme Fiber to share poles", BODY)
        self.assertIsNotNone(evidence)
        self.assertEqual(evidence["method"], "content")

    def test_a_headline_too_short_to_judge_is_not_matched(self):
        self.assertIsNone(hbsimilar.group_evidence(
            "Comet spotted", "", "Comet spotted", ""))

    def test_zero_threshold_disables_grouping(self):
        pair = ("FTC sues Acme Fiber over deceptive billing", "",
                "FTC sues Acme Fiber over deceptive billing practices", "")
        self.assertIsNone(hbsimilar.group_evidence(*pair, threshold=0))

    def test_threshold_gates_the_content_comparison(self):
        pair = ("Acme must open its poles, regulator says", BODY,
                "Regulator orders Acme Fiber to share poles", BODY)
        self.assertIsNotNone(hbsimilar.group_evidence(*pair))
        self.assertIsNone(hbsimilar.group_evidence(*pair, threshold=1.01))


class SimilarityIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        for name, value in (("DB_PATH", root / "state.db"),
                            ("SETTINGS_PATH", root / "s.json"),
                            ("REPORT_PATH", root / "r.md")):
            patch = mock.patch.object(hbnscan, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.conn = hbnscan.init_db()
        self.addCleanup(self.conn.close)

    def scan(self, items, feed_url="https://feed.test/rss"):
        def fetch(_url, _etag, _modified):
            return items, "e", "l"

        budget = hbnscan._ScanBudget(0, 0, False)
        lines = []
        with mock.patch.object(hbnscan, "fetch_feed", side_effect=fetch), \
             mock.patch.object(hbnscan, "deepseek_configured", return_value=False), \
             mock.patch.object(hbnscan, "_is_trusted_source", return_value=False):
            hbnscan._scan_feed(self.conn, feed_url, None, None, budget, None,
                               lines.append)
        return lines

    def clusters(self):
        return self.conn.execute(
            "SELECT COUNT(DISTINCT cluster_key) FROM seen_items").fetchone()[0]

    def test_rewritten_wire_story_is_grouped(self):
        lines = self.scan([
            {"title": "Acme must open its poles, regulator says",
             "link": "https://a.test/1", "description": BODY, "published": ""},
            {"title": "Regulator orders Acme Fiber to share poles",
             "link": "https://b.test/2", "description": BODY, "published": ""},
        ])
        keys = {row[0] for row in self.conn.execute(
            "SELECT DISTINCT cluster_key FROM seen_items")}
        self.assertEqual(len(keys), 1, "the rewrite should join the original story")
        self.assertTrue(any("[SIMILAR]" in line for line in lines), lines)

    def test_republished_headline_on_another_host_joins_the_story(self):
        # The QA case: two synthetic publishers carry the same wire story, one with a
        # qualifier appended, and each writes its own summary. The summary comparison scores
        # 0.14 on its own, so the headline has to be measured separately to group them.
        self.scan([{"title": "FTC sues Acme Fiber over deceptive billing",
                    "link": "https://alpha-news.test/ftc-acme",
                    "description": "The Federal Trade Commission filed suit against Acme Fiber.",
                    "published": ""}])
        lines = self.scan([{"title": "FTC sues Acme Fiber over deceptive billing practices",
                            "link": "https://beta-wire.test/story/9911",
                            "description": "Regulators accuse the provider of charging for "
                                           "unordered services.",
                            "published": ""}], "https://beta-wire.test/feed")
        self.assertEqual(self.clusters(), 1, "the republished headline is one story")
        self.assertTrue(any("[SIMILAR]" in line for line in lines), lines)
        link = self.conn.execute(
            "SELECT relation, method, score FROM story_links").fetchone()
        self.assertEqual(link["relation"], "near_duplicate")
        self.assertEqual(link["method"], "headline", "the merge names its evidence")
        self.assertEqual(link["score"], 1.0, "a qualifier-only difference is an exact match")

    def test_grouped_story_reports_hosts_without_claiming_corroboration(self):
        # Two publisher hosts is a fact about links; it is not two independent confirmations.
        self.scan([{"title": "FTC sues Acme Fiber over deceptive billing",
                    "link": "https://alpha-news.test/ftc-acme",
                    "description": "The Federal Trade Commission filed suit against Acme Fiber.",
                    "published": ""}])
        self.scan([{"title": "FTC sues Acme Fiber over deceptive billing practices",
                    "link": "https://beta-wire.test/story/9911",
                    "description": "Regulators accuse the provider of charging for unordered "
                                   "services.",
                    "published": ""}], "https://beta-wire.test/feed")
        key = self.conn.execute("SELECT cluster_key FROM seen_items LIMIT 1").fetchone()[0]
        summary = hbnscan.cluster_summary(self.conn, key)
        self.assertEqual(summary["count"], 2)
        self.assertEqual(summary["independence"], "multiple_hosts")
        self.assertIn("not the same as independent reporting",
                      summary["independence_note"])
        self.assertEqual(summary["publisher_hosts"],
                         ["alpha-news.test", "beta-wire.test"])

    def test_a_substituted_fact_stays_a_separate_event(self):
        self.scan([{"title": "Acme Fiber outage hits Ohio customers",
                    "link": "https://a.test/1",
                    "description": "Service was restored after four hours, the carrier said.",
                    "published": ""}])
        self.scan([{"title": "Acme Fiber outage hits Indiana customers",
                    "link": "https://b.test/2",
                    "description": "Crews worked overnight after a damaged conduit cut "
                                   "service.",
                    "published": ""}], "https://b.test/feed")
        self.assertEqual(self.clusters(), 2, "a different state is a different event")
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM story_links").fetchone()[0], 0,
            "nothing is recorded as a relationship")

    def test_a_near_duplicate_merge_can_be_split_and_undone(self):
        self.scan([{"title": "FTC sues Acme Fiber over deceptive billing",
                    "link": "https://alpha-news.test/ftc-acme",
                    "description": "The Federal Trade Commission filed suit against Acme Fiber.",
                    "published": ""}])
        self.scan([{"title": "FTC sues Acme Fiber over deceptive billing practices",
                    "link": "https://beta-wire.test/story/9911",
                    "description": "Regulators accuse the provider of charging for unordered "
                                   "services.",
                    "published": ""}], "https://beta-wire.test/feed")
        merged = self.conn.execute("SELECT cluster_key FROM seen_items LIMIT 1").fetchone()[0]
        self.assertEqual(self.clusters(), 1)
        row = self.conn.execute(
            "SELECT item_hash FROM seen_items WHERE title LIKE '%practices'").fetchone()
        new_key = hbnscan.split_from_story(self.conn, row["item_hash"], "QA detach check")
        self.assertNotEqual(new_key, merged)
        self.assertEqual(self.clusters(), 2, "detaching is a real separation")
        self.assertEqual(len(hbnscan.story_overrides(self.conn)), 1,
                         "the previous key is kept so the edit can be undone")
        self.assertEqual(hbnscan.undo_story_change(self.conn, row["item_hash"]), 1)
        self.assertEqual(self.clusters(), 1, "undo restores the original grouping")

    def test_unrelated_items_stay_separate(self):
        self.scan([
            {"title": "Acme must open its poles, regulator says",
             "link": "https://a.test/1", "description": BODY, "published": ""},
            {"title": "Toy recall expanded after choking reports",
             "link": "https://c.test/3",
             "description": "A retailer expanded a recall of magnetic toys after three "
                            "reported injuries, the safety commission said.",
             "published": ""},
        ])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(DISTINCT cluster_key) FROM seen_items").fetchone()[0], 2)

    def test_conflicting_accounts_of_the_same_event_stay_separate(self):
        # Two outlets contradict each other about the same order. Different text must not be
        # folded into one story, or a dispute would read as a single agreed fact.
        self.scan([
            {"title": "Regulator orders Acme to open its poles within ninety days",
             "link": "https://a.test/1",
             "description": "The regulator ordered Acme to open its poles within ninety days.",
             "published": ""},
            {"title": "Regulator grants Acme a two-year delay on pole access",
             "link": "https://b.test/2",
             "description": "Acme said the regulator had granted a two-year delay before any "
                            "pole access requirement takes effect.",
             "published": ""},
        ])
        rows = self.conn.execute(
            "SELECT title, cluster_key, flagged FROM seen_items ORDER BY title").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({row["cluster_key"] for row in rows}), 2,
                         "contradictory accounts are two developments, not one")
        self.assertTrue(all(row["flagged"] for row in rows),
                        "both accounts stay visible; neither is swallowed")

    def test_threshold_zero_disables_the_pass(self):
        with mock.patch.object(hbnscan, "SIMILARITY_THRESHOLD", 0):
            self.scan([
                {"title": "Acme must open its poles, regulator says",
                 "link": "https://a.test/1", "description": BODY, "published": ""},
                {"title": "Regulator orders Acme Fiber to share poles",
                 "link": "https://b.test/2", "description": BODY, "published": ""},
            ])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(DISTINCT cluster_key) FROM seen_items").fetchone()[0], 2)

    def test_bands_are_indexed_and_pruned_with_the_row(self):
        self.scan([{"title": "Acme must open its poles, regulator says",
                    "link": "https://a.test/1", "description": BODY, "published": ""}])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM story_bands").fetchone()[0], hbsimilar.BAND_COUNT)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM story_headline_bands").fetchone()[0], hbsimilar.BAND_COUNT,
            "the headline is indexed on its own so a rewritten summary cannot hide it")
        # An unflagged, old row is pruned together with its bands.
        self.conn.execute(
            "UPDATE seen_items SET flagged = 0, seen_at = '2000-01-01T00:00:00'")
        self.conn.commit()
        hbnscan.prune_old_items(self.conn, days=1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM story_bands").fetchone()[0], 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM story_headline_bands").fetchone()[0], 0)

    def test_existing_rows_are_indexed_by_migration(self):
        self.conn.execute(
            "INSERT INTO seen_items (item_hash, title, link, flagged, summary, seen_at, "
            "category, severity, dismissed) VALUES ('old', ?, 'https://old.test/1', 1, "
            "'[Local Heuristic] x', '2026-01-01T00:00:00', 'policy', 'low', 0)",
            ("Acme must open its poles, regulator says",))
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM story_bands").fetchone()[0], 0)
        hbnscan._backfill_story_bands(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM story_bands").fetchone()[0], hbsimilar.BAND_COUNT)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM story_headline_bands").fetchone()[0],
            hbsimilar.BAND_COUNT)

    def test_a_version_eleven_database_gains_the_headline_index(self):
        # The upgrade is a data step, not just a table: rows already stored need their
        # headline bands written before the new rule can find them.
        self.scan([{"title": "Acme must open its poles, regulator says",
                    "link": "https://a.test/1", "description": BODY, "published": ""}])
        self.conn.execute("DROP TABLE story_headline_bands")
        self.conn.execute("PRAGMA user_version = 11")
        self.conn.commit()
        self.assertEqual(hbnscan.migrate(self.conn), hbnscan.SCHEMA_VERSION)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM story_headline_bands").fetchone()[0], hbsimilar.BAND_COUNT,
            "the stored row is indexed for the headline rule during the upgrade")


if __name__ == "__main__":
    unittest.main()
