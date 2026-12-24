import os
import py_compile
import sys
import tempfile
import unittest
from pathlib import Path

from engine.catalog import OFFICIAL_CATALOG

try:
    from bootforge_ui.theme import esc, format_bytes, format_speed, load_prefs, save_prefs
    HAS_GTK4 = True
except (ImportError, ModuleNotFoundError):
    HAS_GTK4 = False


class BootForgeUIHelpersTests(unittest.TestCase):
    def test_markup_escape_and_formatting(self):
        if not HAS_GTK4:
            self.skipTest("GTK4 / PyGObject non disponible sur cet environnement")
        self.assertEqual(esc("Windows 11 & Linux <x86_64>"), "Windows 11 &amp; Linux &lt;x86_64&gt;")
        self.assertEqual(format_bytes(0), "0 o")
        self.assertEqual(format_bytes(512), "512 o")
        self.assertEqual(format_bytes(5 * 1024**3), "5.00 Go")
        self.assertEqual(format_speed(25.5 * 1024**2), "25.5 Mo/s")
        self.assertEqual(format_speed(None), "")

    def test_prefs_persistence_defaults_to_simple(self):
        if not HAS_GTK4:
            self.skipTest("GTK4 / PyGObject non disponible sur cet environnement")
        with tempfile.TemporaryDirectory() as tmp:
            old_cfg = os.environ.get("XDG_CONFIG_HOME")
            os.environ["XDG_CONFIG_HOME"] = tmp
            try:
                self.assertEqual(load_prefs(), {"mode": "simple"})
                save_prefs({"mode": "advanced"})
                self.assertEqual(load_prefs().get("mode"), "advanced")
            finally:
                if old_cfg is None:
                    os.environ.pop("XDG_CONFIG_HOME", None)
                else:
                    os.environ["XDG_CONFIG_HOME"] = old_cfg

    def test_catalog_entries_valid_https_and_simple_fields(self):
        self.assertGreaterEqual(len(OFFICIAL_CATALOG), 5)
        for item in OFFICIAL_CATALOG:
            self.assertTrue(item["url"].startswith("https://"))
            self.assertTrue(item["checksum_page"].startswith("https://"))
            self.assertTrue(item.get("simple_category"))
            self.assertTrue(item.get("simple_description"))

    def test_python_sources_compile_cleanly(self):
        root = Path(__file__).resolve().parents[2]
        for folder in ("bootforge_ui", "bootforge_win", "engine", "packaging"):
            for py_file in (root / folder).rglob("*.py"):
                py_compile.compile(str(py_file), doraise=True)

    def test_catalog_no_duplicate_version_and_local_detection(self):
        from engine.catalog import catalog_item_filename, find_downloaded_catalog_path, get_localized_catalog

        for item in get_localized_catalog("en"):
            self.assertNotIn(item["version"], item["name"])
            self.assertTrue(item.get("icon_key"))
            self.assertTrue(str(item.get("accent", "")).startswith("#"))
            self.assertNotIn(" Go", item["size_hint"])
            self.assertNotIn(" Mo", item["size_hint"])
            self.assertTrue("GB" in item["size_hint"] or "MB" in item["size_hint"])

        sample = OFFICIAL_CATALOG[0]
        fname = catalog_item_filename(sample)
        self.assertTrue(fname.endswith(".iso"))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(find_downloaded_catalog_path(sample, tmp), "")
            fake_iso = Path(tmp) / fname
            fake_iso.write_bytes(b"\x00" * 2048)
            self.assertEqual(find_downloaded_catalog_path(sample, tmp), str(fake_iso))

    def test_compute_hashes_cancel_check(self):
        from engine.iso_inspector import compute_hashes

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sample.bin"
            p.write_bytes(b"A" * 4096)
            with self.assertRaises(InterruptedError):
                compute_hashes(str(p), algorithms=["sha256"], cancel_check=lambda: True)

    def test_copy_tree_exclude_and_skip_symlink(self):
        from engine.bootforge_engine import copy_tree_with_progress

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            src.mkdir()
            (src / "keep.txt").write_text("ok", encoding="utf-8")
            (src / "install.wim").write_text("skip-me", encoding="utf-8")
            secret = Path(tmp) / "secret.txt"
            secret.write_text("do-not-copy", encoding="utf-8")
            from engine.tests._guards import symlink_or_skip

            symlink_or_skip(self, secret, src / "link.txt")

            copy_tree_with_progress(src, dst, 0.0, 100.0, exclude_path=(src / "install.wim"))
            self.assertTrue((dst / "keep.txt").is_file())
            self.assertFalse((dst / "install.wim").exists())
            self.assertFalse((dst / "link.txt").exists())

    def test_new_ui_i18n_keys_complete(self):
        from engine.i18n import STRINGS

        required = (
            "update_badge_ready",
            "status_badge_running",
            "status_badge_sim",
            "status_badge_done",
            "status_badge_error",
            "status_badge_cancelled",
            "close_guard_title",
            "close_guard_body",
            "direct_s_step3_title",
            "catalog_search_ph",
            "catalog_downloaded_badge",
            "ventoy_drop_hint",
        )
        for key in required:
            self.assertIn(key, STRINGS)
            self.assertTrue(STRINGS[key].get("fr"))
            self.assertTrue(STRINGS[key].get("en"))

    def test_settings_path_case_unified_between_i18n_and_win(self):
        from engine.i18n import _get_settings_path

        win_theme = Path(__file__).resolve().parents[2] / "bootforge_win" / "theme.py"
        txt = win_theme.read_text(encoding="utf-8")
        self.assertIn('base / "bootforge" / "settings.json"', txt)
        self.assertEqual(_get_settings_path().parent.name, "bootforge")

    def test_download_https_atomic_rejects_truncated_content_length(self):
        from io import BytesIO
        from unittest.mock import patch

        from engine import net_security

        class _TruncatedResp:
            headers = {"Content-Length": "100"}

            def __init__(self):
                self._buf = BytesIO(b"short")

            def geturl(self):
                return "https://releases.ubuntu.com/test.iso"

            def read(self, n=-1):
                return self._buf.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class _Opener:
            def open(self, _req, timeout=45):
                return _TruncatedResp()

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "test.iso"
            with patch.object(net_security, "build_https_opener", return_value=_Opener()):
                with self.assertRaises(OSError):
                    net_security.download_https_atomic(
                        "https://releases.ubuntu.com/test.iso",
                        dest,
                        allowed_hosts=net_security.CATALOG_INITIAL_HOSTS,
                    )
            self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main()
