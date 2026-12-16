"""An installed copy runs from a read-only code directory and writes to a state directory.

These tests cover the split between bundled assets (read-only) and user state (writable), which
is what a .deb, an AppImage or a frozen Windows build relies on.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path, PosixPath
from unittest import mock

import hbnscan


class InstalledLayoutTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.assets = root / "assets"
        self.home = root / "state"
        (self.assets / "profiles").mkdir(parents=True)
        for name in ("feeds.txt.example", "watchlist.txt.example", "topics.txt.example"):
            (self.assets / name).write_text("# example\n", encoding="utf-8")
        (self.assets / ".env.example").write_text("LLM_API_KEY=\n", encoding="utf-8")
        (self.assets / "profiles" / "bundled.json").write_text(
            json.dumps({"name": "Bundled"}), encoding="utf-8")
        for name, value in (("ASSET_DIR", self.assets),
                            ("HOME_DIR", self.home),
                            ("PROFILES_DIR", self.home / "profiles"),
                            ("FEEDS_PATH", self.home / "feeds.txt"),
                            ("WATCHLIST_PATH", self.home / "watchlist.txt"),
                            ("TOPICS_PATH", self.home / "topics.txt"),
                            ("SETTINGS_PATH", self.home / "settings.json"),
                            ("ENV_PATH", self.home / ".env"),
                            ("REPORT_PATH", self.home / "report.md"),
                            ("DB_PATH", self.home / "state.db")):
            patch = mock.patch.object(hbnscan, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_bootstrap_seeds_the_state_directory_from_the_bundle(self):
        self.assertFalse(self.home.exists())
        created = hbnscan.bootstrap_home()
        self.assertEqual(sorted(created),
                         [".env", "feeds.txt", "profiles/", "topics.txt", "watchlist.txt"])
        self.assertTrue((self.home / "feeds.txt").is_file())
        self.assertTrue((self.home / ".env").is_file(), "the .env template must be seeded too")
        self.assertTrue((self.home / "profiles" / "bundled.json").is_file())

    def test_bootstrap_never_overwrites_user_edits(self):
        hbnscan.bootstrap_home()
        (self.home / "feeds.txt").write_text("https://mine.test/rss\n", encoding="utf-8")
        self.assertEqual(hbnscan.bootstrap_home(), [])
        self.assertEqual((self.home / "feeds.txt").read_text(encoding="utf-8"),
                         "https://mine.test/rss\n")

    def test_user_profiles_shadow_bundled_ones(self):
        hbnscan.bootstrap_home()
        (self.home / "profiles" / "bundled.json").write_text(
            json.dumps({"name": "Mine"}), encoding="utf-8")
        (self.home / "profiles" / "extra.json").write_text(
            json.dumps({"name": "Extra"}), encoding="utf-8")
        names = [name for name, _path in hbnscan.available_profiles()]
        self.assertEqual(names, ["built-in default", "bundled", "extra"])
        resolved = hbnscan.resolve_profile_path("bundled")
        self.assertEqual(resolved, self.home / "profiles" / "bundled.json",
                         "a user profile must win over the bundled copy of the same name")

    def test_profile_names_still_resolve_from_the_bundle_before_first_save(self):
        resolved = hbnscan.resolve_profile_path("bundled")
        self.assertEqual(resolved, self.assets / "profiles" / "bundled.json")

    def test_connecting_creates_a_missing_state_directory(self):
        conn = hbnscan.connect(self.home / "nested" / "state.db")
        self.addCleanup(conn.close)
        self.assertTrue((self.home / "nested" / "state.db").is_file())
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],
                         hbnscan.SCHEMA_VERSION)

    def test_acquire_lock_creates_a_missing_parent_directory(self):
        target = self.home / "nested" / "ai.lock"
        handle = hbnscan.acquire_lock(target)
        self.addCleanup(handle.close)
        self.assertIsNotNone(handle)
        self.assertTrue(target.is_file(), "a lock under a fresh state directory must open")

    def test_connections_are_configured_for_concurrent_readers(self):
        conn = hbnscan.connect(self.home / "state.db")
        self.addCleanup(conn.close)
        settings = hbnscan.connection_settings(conn)
        self.assertEqual(settings["journal_mode"], "wal")
        self.assertGreaterEqual(settings["busy_timeout"], 5000)

    def test_a_writer_and_a_reader_can_share_the_database(self):
        writer = hbnscan.connect(self.home / "state.db")
        self.addCleanup(writer.close)
        reader = hbnscan.connect(self.home / "state.db")
        self.addCleanup(reader.close)
        writer.execute(
            "INSERT INTO seen_items (item_hash, title, link, flagged, summary, seen_at, "
            "category, severity, dismissed) VALUES ('h1', 't', 'https://x.test/1', 0, '', "
            "'2026-01-01T00:00:00', 'policy', 'low', 0)")
        writer.commit()
        self.assertEqual(reader.execute("SELECT COUNT(*) FROM seen_items").fetchone()[0], 1)

    def test_the_home_override_wins_over_the_checkout(self):
        with mock.patch.dict("os.environ", {"HB_BRIEFING_HOME": str(self.home)}, clear=True):
            self.assertEqual(hbnscan.default_home(), self.home)
        # The legacy name must work on its own, so the newer variable is cleared here: a host
        # shell that exports HB_BRIEFING_HOME must not decide what this assertion proves.
        with mock.patch.dict("os.environ", {"WATCHDOG_HOME": str(self.home)}, clear=True):
            self.assertEqual(hbnscan.default_home(), self.home)

    def test_the_current_name_outranks_the_legacy_one(self):
        with mock.patch.dict("os.environ", {"HB_BRIEFING_HOME": str(self.home),
                                            "WATCHDOG_HOME": str(self.home / "legacy")},
                             clear=True):
            self.assertEqual(hbnscan.default_home(), self.home)

    def test_the_canonical_name_outranks_every_legacy_alias(self):
        canonical = self.home / "canonical"
        with mock.patch.dict("os.environ", {"HB_SENTINEL_HOME": str(canonical),
                                            "HB_BRIEFING_HOME": str(self.home),
                                            "WATCHDOG_HOME": str(self.home / "legacy")},
                             clear=True):
            self.assertEqual(hbnscan.default_home(), canonical)

    def test_a_whitespace_only_override_falls_through_to_the_legacy_name(self):
        with mock.patch.dict("os.environ", {"HB_SENTINEL_HOME": "   ",
                                            "HB_BRIEFING_HOME": str(self.home)},
                             clear=True):
            self.assertEqual(hbnscan.default_home(), self.home)

    def test_a_source_checkout_keeps_state_beside_the_code(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(hbnscan.default_home(), hbnscan.SOURCE_ROOT)


class PlatformDataDirTest(unittest.TestCase):
    """An installed (frozen) build keeps legacy state and canonicalises fresh installs."""

    @staticmethod
    def _posix(path):
        # Build every path as a POSIX path regardless of the host, so the simulated
        # os.name == "nt" case yields paths that compare cleanly on any platform.
        return PosixPath(Path(path).as_posix())

    def _resolve(self, platform, osname, home, env, legacy=None, canonical=None):
        home = self._posix(home)
        if legacy is not None:
            legacy = self._posix(legacy)
            legacy.mkdir(parents=True, exist_ok=True)
        if canonical is not None:
            canonical = self._posix(canonical)
            canonical.mkdir(parents=True, exist_ok=True)
        # Pin hbnscan to a POSIX Path so simulating os.name == "nt" does not make pathlib try
        # to build WindowsPath objects on a POSIX host.
        with mock.patch.object(sys, "platform", platform), \
                mock.patch.object(os, "name", osname), \
                mock.patch.object(hbnscan, "Path", PosixPath), \
                mock.patch.object(Path, "home", lambda: home), \
                mock.patch.dict("os.environ", env, clear=True):
            return hbnscan._platform_data_dir()

    def test_fresh_linux_install_uses_canonical(self):
        with tempfile.TemporaryDirectory() as directory:
            base = self._posix(directory)
            canonical = base / "hb-sentinel"
            self.assertEqual(
                self._resolve("linux", "posix", base / "home", {"XDG_DATA_HOME": str(base)}),
                canonical)

    def test_existing_linux_install_keeps_legacy(self):
        with tempfile.TemporaryDirectory() as directory:
            base = self._posix(directory)
            legacy = base / "hb-briefing"
            self.assertEqual(
                self._resolve("linux", "posix", base / "home", {"XDG_DATA_HOME": str(base)},
                              legacy=legacy),
                legacy)

    def test_both_legacy_and_canonical_keep_legacy(self):
        with tempfile.TemporaryDirectory() as directory:
            base = self._posix(directory)
            legacy = base / "hb-briefing"
            canonical = base / "hb-sentinel"
            self.assertEqual(
                self._resolve("linux", "posix", base / "home", {"XDG_DATA_HOME": str(base)},
                              legacy=legacy, canonical=canonical),
                legacy)

    def test_fresh_macos_install_uses_canonical(self):
        with tempfile.TemporaryDirectory() as directory:
            home = self._posix(directory) / "home"
            canonical = home / "Library" / "Application Support" / "HB Sentinel"
            self.assertEqual(self._resolve("darwin", "posix", home, {}), canonical)

    def test_existing_macos_install_keeps_legacy(self):
        with tempfile.TemporaryDirectory() as directory:
            home = self._posix(directory) / "home"
            legacy = home / "Library" / "Application Support" / "HB Briefing"
            self.assertEqual(self._resolve("darwin", "posix", home, {}, legacy=legacy),
                             legacy)

    def test_fresh_windows_install_uses_canonical(self):
        with tempfile.TemporaryDirectory() as directory:
            base = self._posix(directory) / "localappdata"
            canonical = base / "HB Sentinel"
            self.assertEqual(
                self._resolve("win32", "nt", base / "home", {"LOCALAPPDATA": str(base)}),
                canonical)

    def test_existing_windows_install_keeps_legacy(self):
        with tempfile.TemporaryDirectory() as directory:
            base = self._posix(directory) / "localappdata"
            legacy = base / "HB Briefing"
            self.assertEqual(
                self._resolve("win32", "nt", base / "home", {"LOCALAPPDATA": str(base)},
                              legacy=legacy),
                legacy)


if __name__ == "__main__":
    unittest.main()
