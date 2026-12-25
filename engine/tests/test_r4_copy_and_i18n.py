"""Round 4 behavioral regression tests for R4-6 (driver case collision, os.walk onerror warning, widened i18n AST detector)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, proc_control, win_backend
from engine.tests._guards import is_posix


class R4DriverCollisionAndWalkOnerrorTests(unittest.TestCase):
    @unittest.skipUnless(is_posix(), "FS sensible à la casse requis pour tester les collisions de casse")
    def test_linux_and_windows_driver_copy_reject_case_collision_before_writing(self) -> None:
        """Counterexample R4-6: driver copy (Linux & Windows) must reject FAT/exFAT case collisions before copying."""
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "drivers"
            src.mkdir()
            (src / "NetDrv.inf").write_text("A", encoding="utf-8")
            (src / "netdrv.inf").write_text("B", encoding="utf-8")

            dst_lin = Path(td) / "dst_lin"
            dst_win = Path(td) / "dst_win"
            proc_control.get_global_registry().reset(force=True)

            with self.assertRaises(ValueError):
                bootforge_engine._copy_dir_no_symlinks(str(src), dst_lin)
            self.assertFalse(any(dst_lin.rglob("*")) if dst_lin.exists() else False, "Driver files written despite collision!")

            with self.assertRaises(ValueError):
                win_backend._copy_drivers_dir_win(str(src), dst_win)
            self.assertFalse(any(dst_win.rglob("*")) if dst_win.exists() else False, "Win driver files written despite collision!")

    def test_copy_tree_os_walk_onerror_logs_and_emits_copy_warning(self) -> None:
        """Counterexample R4-6: os.walk OSError in copy_tree_with_progress must log warning and emit copy_warning (never silent)."""
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            dst = Path(td) / "dst"
            src.mkdir()
            (src / "ok.txt").write_bytes(b"hello")
            unreadable = src / "locked_dir"
            unreadable.mkdir()

            orig_walk = os.walk

            def fake_walk(top, topdown=True, onerror=None, followlinks=False):
                if onerror is not None:
                    err = PermissionError(13, "Permission denied", str(unreadable))
                    onerror(err)
                yield from orig_walk(top, topdown=topdown, onerror=onerror, followlinks=followlinks)

            logs: list[tuple[str, str]] = []
            with (
                mock.patch.object(bootforge_engine.os, "walk", side_effect=fake_walk),
                mock.patch.object(bootforge_engine, "emit_log", side_effect=lambda lvl, msg: logs.append((lvl, msg))),
                mock.patch.object(bootforge_engine, "emit_progress"),
            ):
                skipped = bootforge_engine.copy_tree_with_progress(src, dst, 0.0, 100.0)

            self.assertTrue(any("locked_dir" in s for s in skipped), f"Unreadable dir missing from skipped: {skipped}")
            self.assertTrue(any(lvl == "warn" and "locked_dir" in m for lvl, m in logs), f"No warn log for walk error: {logs}")
            self.assertTrue(any(lvl == "warn" and "1 " in m for lvl, m in logs), f"Missing skipped-count warning log: {logs}")

    def test_driver_copy_os_walk_onerror_logs_and_reports_skipped(self) -> None:
        """Counterexample R4-6: os.walk OSError in copy_drivers_dir_cancelable must log warning and record skipped (never silent)."""
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "drv"
            dst = Path(td) / "dst"
            src.mkdir()
            (src / "ok.sys").write_bytes(b"drv")
            unreadable = src / "secret_sub"
            unreadable.mkdir()

            orig_walk = os.walk

            def fake_walk(top, topdown=True, onerror=None, followlinks=False):
                if onerror is not None:
                    onerror(PermissionError(13, "Permission denied", str(unreadable)))
                yield from orig_walk(top, topdown=topdown, onerror=onerror, followlinks=followlinks)

            logs: list[tuple[str, str]] = []
            with mock.patch.object(proc_control.os, "walk", side_effect=fake_walk):
                skipped = proc_control.copy_drivers_dir_cancelable(
                    str(src),
                    dst,
                    cancel_check=lambda: False,
                    emit_log_fn=lambda lvl, msg: logs.append((lvl, msg)),
                )
            self.assertTrue(any("secret_sub" in s for s in skipped), f"Walk error missing from skipped: {skipped}")
            self.assertTrue(any(lvl == "warn" and "secret_sub" in m for lvl, m in logs), f"No warn log emitted: {logs}")


class R4WidenedI18nDetectorTests(unittest.TestCase):
    def test_detector_catches_uppercase_accents_and_broad_unaccented_french(self) -> None:
        """Counterexample R4-6: AST detector must catch uppercase accents ('Échec montage') and broad unaccented French."""
        from engine.tests.test_i18n import BootForgeI18nTests

        samples = [
            'msg = "Échec montage"',
            'msg = "Étapes de préparation"',
            'msg = "À propos de BootForge"',
            'msg = "Montage partition impossible"',
            'msg = "Acces refuse sur le volume"',
            'msg = "Demarrage du moteur en cours"',
            'msg = "Signature numerique invalide"',
            'msg = "Calcul empreinte en attente"',
            'msg = "Repertoire destination inconnu"',
            'msg = "Veuillez patienter pendant la copie"',
            'msg = "Aucune reponse du serveur distant"',
            'msg = "Cle USB non branchee"',
        ]
        missed = [s for s in samples if not BootForgeI18nTests._extract_hardcoded_french(s)]
        self.assertEqual(missed, [], f"Widened i18n detector missed samples: {missed}")


if __name__ == "__main__":
    unittest.main()
