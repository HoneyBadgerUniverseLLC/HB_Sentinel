"""Guard current installation documentation against stale release versions."""
import re
import unittest
from pathlib import Path

from hbversion import VERSION


class DocumentationVersionTests(unittest.TestCase):
    def test_current_documentation_versions(self):
        root = Path(__file__).resolve().parents[1]
        paths = (
            "README.md", "docs/INSTALL.md", "docs/USER-MANUAL.md",
            "docs/TECHNICAL-REFERENCE.md", "packaging/README.md", "wasm/README.md",
            "docs/CONTINUUM-INTERCHANGE.md",
        )
        for path in paths:
            with self.subTest(path=path):
                versions = re.findall(r"(?<![\\d.])v?(\\d+\\.\\d+\\.\\d+)(?![\\d.])",
                                      (root / path).read_text(encoding="utf-8"))
                self.assertEqual(set(versions) - {VERSION}, set())

    def test_runtime_version_identifiers(self):
        import hbnscan
        self.assertEqual(hbnscan.USER_AGENT, f"HB-Briefing/{VERSION}")
        root = Path(__file__).resolve().parents[1]
        for path in ("src/hbnscan_gui.py", "src/hbnweb.py"):
            with self.subTest(path=path):
                self.assertNotRegex((root / path).read_text(encoding="utf-8"),
                                    r"v[0-9]+\.[0-9]+\.[0-9]+")
