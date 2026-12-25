from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, proc_control, win_backend
from engine.disk_utils import BlockDeviceInfo, build_device_identity
from engine.i18n import t


def _has_pyqt6_gui() -> bool:
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets  # noqa: F401
        return True
    except Exception:
        return False


def _has_gtk4_adw() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk  # noqa: F401
        return True
    except Exception:
        return False


class R3CopyTreeAndSplitWimTests(unittest.TestCase):
    """R3-5: File-vs-directory case collisions, dir metadata logging, split-WIM unification, Win driver symlink logging."""

    @unittest.skipUnless(os.name == "posix", "Système de fichiers sensible à la casse requis")
    def test_copy_tree_rejects_file_vs_dir_case_collision(self) -> None:
        """Counterexample R3-5: file 'EFI' colliding with directory 'efi/boot.txt' must raise ValueError."""
        proc_control.get_global_registry().reset(force=True)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            src.mkdir()
            dst.mkdir()
            # On POSIX case-sensitive FS, create file 'EFI' and directory 'efi/boot.txt'
            (src / "EFI").write_bytes(b"file-content")
            (src / "efi").mkdir()
            (src / "efi" / "boot.txt").write_bytes(b"dir-child")

            with self.assertRaises(ValueError, msg="File 'EFI' vs dir 'efi' case collision must be rejected"):
                bootforge_engine.copy_tree_with_progress(src, dst, 0.0, 100.0, check_case_collisions=True)

    def test_copy_tree_logs_directory_metadata_loss(self) -> None:
        """Counterexample R3-5: when directory copystat fails (e.g. FAT), loss must be logged explicitly."""
        proc_control.get_global_registry().reset(force=True)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            (src / "subdir").mkdir(parents=True)
            (src / "subdir" / "a.txt").write_bytes(b"hello")
            dst.mkdir()

            logs: list[tuple[str, str]] = []
            real_copystat = bootforge_engine.shutil.copystat

            def _fail_dir_stat(s, d, *a, **kw):
                if Path(s).is_dir():
                    raise OSError("FAT dir chmod/utime unsupported")
                return real_copystat(s, d, *a, **kw)

            with (
                mock.patch.object(bootforge_engine, "emit_log", side_effect=lambda lvl, m: logs.append((lvl, m))),
                mock.patch.object(bootforge_engine, "emit_progress"),
                mock.patch.object(bootforge_engine.shutil, "copystat", side_effect=_fail_dir_stat),
            ):
                bootforge_engine.copy_tree_with_progress(src, dst, 0.0, 100.0)

            self.assertTrue(
                any(lvl == "warn" and ("dossier" in m.lower() or "dir" in m.lower()) for lvl, m in logs),
                f"Expected warning log for directory metadata loss, got: {logs}",
            )

    @unittest.skipUnless(os.name == "posix", "POSIX symlink test")
    def test_win_split_wim_uses_copy_tree_and_emits_copy_warning_for_skipped_and_rejects_file_dir_collision(self) -> None:
        """Counterexample R3-5: Windows split-WIM path must share copy_tree_with_progress (warnings + file-vs-dir collision)."""
        proc_control.get_global_registry().reset(force=True)
        dev = BlockDeviceInfo(
            name="PhysicalDrive2",
            path=r"\\.\PhysicalDrive2",
            size_bytes=32 * 1024**3,
            model="USB",
            vendor="Gen",
            serial="SN-WIM",
            transport="usb",
            removable=True,
            read_only=False,
            hotplug=True,
            pttype="gpt",
            usb_speed_mbps=480,
            vid_pid="1234:5678",
            is_system_disk=False,
            system_reasons=[],
            ventoy_detected=False,
            partitions=[],
        )
        with tempfile.TemporaryDirectory() as tmp:
            iso_root = Path(tmp) / "iso"
            usb_root = Path(tmp) / "usb"
            (iso_root / "sources").mkdir(parents=True)
            usb_root.mkdir()
            fake_iso = Path(tmp) / "win11.iso"
            fake_iso.write_bytes(b"ISO" * 100)
            wim = iso_root / "sources" / "install.wim"
            wim.write_bytes(b"WIMDATA")
            (iso_root / "readme.txt").write_bytes(b"ok")
            os.symlink("/etc/hosts", iso_root / "bad_link.txt")

            events: list[tuple[str, dict]] = []
            logs: list[tuple[str, str]] = []
            copy_calls = []

            def _tracking_copy_tree(src, dst, bp, sp, **kw):
                copy_calls.append((src, dst, kw))
                return bootforge_engine.copy_tree_with_progress(src, dst, bp, sp, **kw)

            real_stat = Path.stat

            def _big_wim_stat(self_p, *a, **kw):
                st = real_stat(self_p, *a, **kw)
                if self_p == wim:
                    # Pretend install.wim > 4 GiB to trigger split_wim branch
                    fake_st = mock.MagicMock(wraps=st)
                    fake_st.st_size = 5 * 1024**3
                    fake_st.st_mode = st.st_mode
                    return fake_st
                return st

            job = {
                "action": "flash_direct",
                "device": r"\\.\PhysicalDrive2",
                "image_path": str(fake_iso),
                "filesystem": "fat32",
                "scheme": "gpt",
                "write_mode": "iso",
                "expected_device_identity": build_device_identity(dev),
                "windows_tweaks": {"enabled": False},
            }

            with (
                mock.patch.object(win_backend, "is_windows_admin", return_value=True),
                mock.patch.object(win_backend, "validate_windows_target", return_value=(dev, 2)),
                mock.patch.object(win_backend, "inspect_image", return_value={"os_family": "windows", "size_bytes": 100, "has_file_over_4gb": True}),
                mock.patch.object(win_backend, "_run_diskpart", return_value=""),
                mock.patch.object(win_backend, "_get_disk_partitions_win", return_value=[{"PartitionNumber": 1, "DriveLetter": "U"}]),
                mock.patch.object(win_backend, "_mount_iso_get_drive", return_value=str(iso_root)),
                mock.patch.object(win_backend, "_dismount_iso"),
                mock.patch.object(win_backend.shutil, "which", side_effect=lambda x: "/usr/bin/dism" if x == "dism" else None),
                mock.patch.object(proc_control.get_global_registry(), "run_managed", return_value=subprocess.CompletedProcess(["dism"], 0, "", "")),
                mock.patch.object(Path, "stat", _big_wim_stat),
                mock.patch.object(win_backend, "Path", side_effect=lambda p: usb_root if str(p) == "U:\\" else Path(p)),
            ):
                win_backend.execute_win_flash_direct(
                    job,
                    False,
                    lambda et, **kw: events.append((et, kw)),
                    lambda *a, **k: None,
                    lambda lvl, m: logs.append((lvl, m)),
                    lambda: Path("/tmp/unused.img"),
                    _tracking_copy_tree,
                )

            self.assertEqual(len(copy_calls), 1, "Windows split-WIM must delegate file copy to copy_tree_with_progress")
            self.assertEqual(copy_calls[0][2].get("exclude_path"), wim, "split-WIM must pass exclude_path=install_wim")
            self.assertTrue(
                any(et == "copy_warning" and kw.get("count", 0) >= 1 for et, kw in events),
                f"Windows split-WIM must emit copy_warning when symlinks are skipped; events={events}",
            )

    @unittest.skipUnless(os.name == "posix", "POSIX symlink test")
    def test_win_driver_copy_logs_skipped_symlinks(self) -> None:
        """Counterexample R3-5: Windows driver copy must log skipped symlinks (never silent)."""
        proc_control.get_global_registry().reset(force=True)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "drv"
            dst = Path(tmp) / "usb_drv"
            src.mkdir()
            (src / "real.inf").write_bytes(b"INF")
            os.symlink("/etc/passwd", src / "evil.sys")
            logs: list[tuple[str, str]] = []
            skipped = win_backend._copy_drivers_dir_win(str(src), dst, lambda lvl, m: logs.append((lvl, m)))
            self.assertIn("evil.sys", skipped)
            self.assertTrue(any(lvl == "warn" and "evil.sys" in m for lvl, m in logs))
            self.assertTrue((dst / "real.inf").is_file())
            self.assertFalse((dst / "evil.sys").exists())


@unittest.skipUnless(_has_gtk4_adw(), "GTK4/Adw unavailable")
class R3GtkCopyWarningUiTests(unittest.TestCase):
    def test_gtk_window_consumes_copy_warning_and_avoids_green_success_badge(self) -> None:
        """Counterexample R3-5: GTK handle_telemetry + _done must consume copy_warning and NOT show green success badge."""
        from bootforge_ui.window import BootForgeWindow

        win = mock.MagicMock()
        win._simple_mode = False
        win._deferred_hotplug_refresh = False
        win._job_copy_warnings = 0
        win._proc = mock.MagicMock()
        win._proc.is_busy.return_value = False
        captured_done = []
        captured_tel = []

        def _fake_run(job, dry_run, on_tel, on_done):
            captured_tel.append(on_tel)
            captured_done.append(on_done)
            return True

        win._proc.run_engine_job.side_effect = _fake_run
        win.handle_telemetry = lambda ev: BootForgeWindow.handle_telemetry(win, ev)
        badge_calls = []
        win._set_status_badge = lambda txt, cls, **kw: badge_calls.append((txt, cls))
        toasts = []
        win.show_toast = lambda m: toasts.append(m)
        logs = []
        win.append_log = lambda lvl, m: logs.append((lvl, m))

        BootForgeWindow.start_engine_job(win, {"action": "flash_direct", "device": "/dev/sdz"}, False)
        self.assertEqual(len(captured_done), 1)

        # Engine emits copy_warning, then 100% done progress, then exits rc=0
        captured_tel[0]({"type": "copy_warning", "count": 2, "skipped": ["a.lnk", "b.lnk"]})
        captured_tel[0]({"type": "progress", "percent": 100.0, "stage": "done", "message": "Terminé"})
        captured_done[0](True, 0)

        self.assertTrue(any(lvl == "warn" for lvl, _ in logs), "GTK must log copy_warning")
        self.assertTrue(badge_calls, "GTK must update status badge on completion")
        final_txt, final_cls = badge_calls[-1]
        self.assertEqual(final_cls, "bf-pill-warn", f"Expected warning badge class bf-pill-warn, got {final_cls} ({final_txt})")
        self.assertNotEqual(final_txt, t("status_badge_done"), "Must NOT show plain green done badge when files were skipped")


@unittest.skipUnless(_has_pyqt6_gui(), "PyQt6 GUI unavailable")
class R3WinCopyWarningUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_win_window_consumes_copy_warning_and_avoids_green_success_badge(self) -> None:
        """Counterexample R3-5: Windows _handle_telemetry + _handle_job_done must consume copy_warning and NOT show success toast/badge."""
        from bootforge_win.window import BootForgeMainWindow

        with (
            mock.patch.object(BootForgeMainWindow, "refresh_devices"),
            mock.patch.object(BootForgeMainWindow, "_schedule_startup_update_check"),
        ):
            win = BootForgeMainWindow()
            toasts: list[tuple[str, str]] = []
            win.show_toast = lambda msg, level="info", **kw: toasts.append((msg, level))
            logs: list[tuple[str, str]] = []
            win.append_log = lambda lvl, m: logs.append((lvl, m))

            with (
                mock.patch.object(win._task_ctrl, "is_busy", return_value=False),
                mock.patch.object(win._task_ctrl, "run_engine_job", return_value=True),
            ):
                win.start_engine_job({"action": "flash_direct", "device": r"\\.\PhysicalDrive2"}, False)

            win._handle_telemetry({"type": "copy_warning", "count": 3, "skipped": ["x", "y", "z"]})
            win._handle_job_done(True, 0, "")

            self.assertTrue(any(lvl == "warn" for lvl, _ in logs), "Windows UI must log copy_warning")
            self.assertNotEqual(
                win._lbl_status_badge.text(),
                t("status_badge_done"),
                "Windows UI must NOT display plain DONE badge when copy_warning was received",
            )
            self.assertTrue(toasts, "Windows UI must show completion toast")
            self.assertNotEqual(
                toasts[-1][1],
                "success",
                f"Windows UI must NOT show green success toast when files were skipped; got {toasts[-1]}",
            )


if __name__ == "__main__":
    unittest.main()
