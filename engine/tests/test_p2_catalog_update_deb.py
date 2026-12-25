"""Regression tests for P2-9 (catalog badge/filename), P2-10 (update pill & _busy_net), and P2-11 (.deb versions)."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import catalog

ROOT = Path(__file__).resolve().parents[2]


class P2CatalogHonestyTests(unittest.TestCase):
    """P2-9: Sanitized id fallback and honest local catalog integrity status."""

    def test_catalog_item_filename_sanitizes_malicious_id(self) -> None:
        item = {"id": "../../evil/name", "url": "https://example.org/"}
        fn = catalog.catalog_item_filename(item)
        self.assertNotIn("..", fn)
        self.assertNotIn("/", fn)
        self.assertNotIn("\\", fn)

    def test_corrupted_file_with_reference_sha_not_reported_downloaded(self) -> None:
        good_data = b"GOOD_ISO_CONTENT" * 100
        good_sha = hashlib.sha256(good_data).hexdigest()
        item = {
            "id": "test-iso",
            "url": "https://example.org/test.iso",
            "sha256": good_sha,
        }
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "test.iso"
            p.write_bytes(b"CORRUPTED_TRUNCATED" * 100)  # > 1 KiB, wrong SHA!

            self.assertEqual(
                catalog.find_downloaded_catalog_path(item, td),
                "",
                "Truncated/corrupted file matching filename MUST NOT be reported as downloaded!",
            )
            p.write_bytes(good_data)
            self.assertEqual(catalog.find_downloaded_catalog_path(item, td), str(p))

    def test_file_without_reference_sha_marked_unverified(self) -> None:
        self.assertTrue(
            hasattr(catalog, "inspect_local_catalog_file"),
            "engine.catalog must expose inspect_local_catalog_file() distinguishing verified vs present_unverified",
        )
        item = {"id": "no-sha", "url": "https://example.org/nosha.iso"}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "nosha.iso"
            p.write_bytes(b"X" * 2048)
            path, status = catalog.inspect_local_catalog_file(item, td)
            self.assertEqual(path, str(p))
            self.assertEqual(status, "present_unverified")


class P2UpdatePillAndBusyNetTests(unittest.TestCase):
    """P2-10: Update pill hides on skip/up_to_date and _busy_net always resets on exception."""

    def test_gtk_and_win_update_dialogs_catch_check_exceptions_and_sync_pill(self) -> None:
        gtk_src = (ROOT / "bootforge_ui" / "widgets.py").read_text(encoding="utf-8")
        win_src = (ROOT / "bootforge_win" / "dialogs.py").read_text(encoding="utf-8")
        win_main = (ROOT / "bootforge_win" / "window.py").read_text(encoding="utf-8")

        self.assertIn("except Exception", gtk_src.split("def _start_check", 1)[1].split("def _on_check_done", 1)[0])
        self.assertIn("except Exception", win_src.split("def _start_check", 1)[1].split("def _on_check_done", 1)[0])
        self.assertIn("on_result_changed", gtk_src.split("def _on_skip_clicked", 1)[1].split("def _open_release_page", 1)[0])
        self.assertIn("on_result_changed", win_src.split("def _skip_version", 1)[1].split("def _on_progress_val", 1)[0])
        self.assertIn("_sync_update_pill", win_main)


class P2DebVersionBoundsTests(unittest.TestCase):
    """P2-11: packaging/build_deb.sh must declare versioned GTK4 >= 4.10 and Libadwaita >= 1.5."""

    def test_deb_control_has_versioned_gtk_and_adw_bounds(self) -> None:
        src = (ROOT / "packaging" / "build_deb.sh").read_text(encoding="utf-8")
        self.assertIn("gir1.2-gtk-4.0 (>= 4.10)", src)
        self.assertIn("gir1.2-adw-1 (>= 1.5)", src)
        self.assertIn("adwaita-icon-theme (>=", src)
        self.assertIn("librsvg2-common (>=", src)


if __name__ == "__main__":
    unittest.main()
