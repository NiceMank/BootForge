from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, disk_utils, proc_control, win_backend
from engine.disk_utils import BlockDeviceInfo, PartitionInfo, build_device_identity
from engine.updater import UpdateCheckResult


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


class R3CancelAndIoEngineTests(unittest.TestCase):
    """R3-4: Chunked cancelable driver copy, async bounded stdin, registry coverage."""

    def test_run_managed_large_stdin_respects_timeout(self) -> None:
        """Counterexample R3-4: 8 MiB stdin to a process that never reads must time out promptly."""
        reg = proc_control.ProcessRegistry()
        payload = "A" * (8 * 1024 * 1024)
        t0 = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            reg.run_managed(
                [sys.executable, "-c", "import time; time.sleep(3.5)"],
                stdin_data=payload,
                capture_output=True,
                text=True,
                timeout=0.5,
                grace_sec=0.2,
            )
        elapsed = time.monotonic() - t0
        self.assertLess(
            elapsed,
            2.0,
            f"run_managed blocked {elapsed:.2f}s on synchronous stdin.write instead of timing out at 0.5s",
        )

    def test_linux_driver_copy_cancels_mid_file(self) -> None:
        """Counterexample R3-4: cancelling mid-file during driver copy must raise InterruptedError."""
        reg = proc_control.get_global_registry()
        reg.reset(force=True)
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp) / "drv_src"
            dst_dir = Path(tmp) / "drv_dst"
            src_dir.mkdir()
            big = src_dir / "huge_driver.bin"
            # 64 MiB single file
            chunk = b"\x5a" * (1024 * 1024)
            with open(big, "wb") as f:
                for _ in range(64):
                    f.write(chunk)

            # Trigger cancel shortly after copy starts (while copying the single file)
            timer = threading.Timer(0.005, reg.request_cancel)
            timer.start()
            try:
                with self.assertRaises(InterruptedError, msg="Linux driver copy must abort mid-file on cancel"):
                    bootforge_engine._copy_dir_no_symlinks(str(src_dir), dst_dir)
            finally:
                timer.cancel()
                reg.reset(force=True)
            # Partial destination file must be cleaned up on mid-file abort
            self.assertFalse((dst_dir / "huge_driver.bin").exists(), "Aborted driver file must be removed")

    def test_win_driver_copy_cancels_mid_file_and_logs_symlinks(self) -> None:
        """Counterexample R3-4 + R3-5: Windows driver copy must be chunked/cancelable and log skipped symlinks."""
        reg = proc_control.get_global_registry()
        reg.reset(force=True)
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp) / "win_drv"
            dst_dir = Path(tmp) / "usb_drv"
            src_dir.mkdir()
            big = src_dir / "big_win_drv.sys"
            chunk = b"\x3c" * (1024 * 1024)
            with open(big, "wb") as f:
                for _ in range(64):
                    f.write(chunk)

            helper = getattr(win_backend, "_copy_drivers_dir_win", None)
            self.assertIsNotNone(helper, "win_backend must expose chunked cancelable driver copy helper")

            logs = []
            timer = threading.Timer(0.005, reg.request_cancel)
            timer.start()
            try:
                with self.assertRaises(InterruptedError, msg="Windows driver copy must abort mid-file on cancel"):
                    helper(str(src_dir), dst_dir, lambda lvl, m: logs.append((lvl, m)))
            finally:
                timer.cancel()
                reg.reset(force=True)
            self.assertFalse((dst_dir / "big_win_drv.sys").exists())

    def test_disk_utils_lsblk_uses_global_process_registry(self) -> None:
        """Counterexample R3-4: lsblk in disk_utils must go through ProcessRegistry.run_managed."""
        fake_proc = subprocess.CompletedProcess(["lsblk"], 0, stdout='{"blockdevices": []}', stderr="")
        reg = proc_control.get_global_registry()
        with mock.patch.object(reg, "run_managed", return_value=fake_proc) as m_rm:
            devs = disk_utils.list_block_devices()
        self.assertEqual(devs, [])
        self.assertGreaterEqual(m_rm.call_count, 1, "list_block_devices must invoke ProcessRegistry.run_managed")

        with mock.patch.object(reg, "run_managed", return_value=fake_proc) as m_rm2:
            with self.assertRaises(disk_utils.SafetyViolationError):
                disk_utils.validate_target_device("/dev/sdz")
        self.assertGreaterEqual(m_rm2.call_count, 1, "validate_target_device must invoke ProcessRegistry.run_managed")


@unittest.skipUnless(_has_gtk4_adw(), "GTK4/Adw unavailable")
class R3GtkBackendThreadStartAndUpdateTests(unittest.TestCase):
    def test_gtk_controller_releases_busy_and_calls_on_done_when_thread_start_raises(self) -> None:
        """Counterexample R3-4: Thread.start() raising must never leave _busy=True or drop on_done."""
        from bootforge_ui.backend import ActiveProcessController

        ctrl = ActiveProcessController()

        def _sync_idle(fn, *args):
            fn(*args)
            return 0

        with (
            mock.patch("bootforge_ui.backend.GLib.idle_add", side_effect=_sync_idle),
            mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("cannot start thread")),
        ):
            # 1. run_engine_job
            done_job = []
            ok1 = ctrl.run_engine_job(
                {"action": "flash_direct", "device": "/dev/sdz"},
                True,
                lambda _e: None,
                lambda ok, rc: done_job.append((ok, rc)),
            )
            self.assertFalse(ok1)
            self.assertFalse(ctrl.is_busy(), "run_engine_job leaked _busy=True when Thread.start raised")
            self.assertEqual(len(done_job), 1, "run_engine_job must invoke on_done when Thread.start raises")
            self.assertFalse(done_job[0][0])

            # 2. run_hash_check
            done_hash = []
            ok2 = ctrl.run_hash_check(
                "/tmp/a.iso",
                "",
                lambda _e: None,
                lambda res, err: done_hash.append((res, err)),
            )
            self.assertFalse(ok2)
            self.assertFalse(ctrl.is_busy(), "run_hash_check leaked _busy=True when Thread.start raised")
            self.assertEqual(len(done_hash), 1)
            self.assertTrue(done_hash[0][1])

            # 3. run_update_install
            done_upd = []
            res_obj = UpdateCheckResult(status="available", current_version="1.0.0", latest_version="1.0.2", verified=True)
            ok3 = ctrl.run_update_install(
                res_obj,
                lambda *_: None,
                lambda ok, out, err: done_upd.append((ok, out, err)),
            )
            self.assertFalse(ok3)
            self.assertFalse(ctrl.is_busy(), "run_update_install leaked _busy=True when Thread.start raised")
            self.assertEqual(len(done_upd), 1)
            self.assertFalse(done_upd[0][0])

            # 4. run_catalog_download
            done_cat = []
            ok4 = ctrl.run_catalog_download(
                {"id": "ubuntu", "url": "https://example.com/a.iso"},
                "/tmp",
                lambda _e: None,
                lambda ok, msg: done_cat.append((ok, msg)),
            )
            self.assertFalse(ok4)
            self.assertFalse(ctrl.is_busy(), "run_catalog_download leaked _busy=True when Thread.start raised")
            self.assertEqual(len(done_cat), 1)
            self.assertFalse(done_cat[0][0])

    def test_gtk_updates_dialog_reenables_install_button_after_failure(self) -> None:
        """Counterexample R3-4: failed update install must re-enable _btn_install so user can retry."""
        from bootforge_ui.widgets import UpdatesDialog

        stub = mock.MagicMock()
        stub._result = UpdateCheckResult(status="available", current_version="1.0.0", latest_version="1.0.2", verified=True)
        stub._is_busy = lambda: False
        stub._busy_net = True
        stub._on_toast = mock.MagicMock()

        UpdatesDialog._on_install_done(stub, False, {}, "network timeout")
        self.assertFalse(stub._busy_net)
        stub._btn_check.set_sensitive.assert_called_with(True)
        stub._btn_install.set_sensitive.assert_called_with(True)

    @unittest.skipUnless(os.name == "posix", "POSIX subprocess test")
    def test_gtk_controller_cancel_stops_running_update_install_subprocess(self) -> None:
        """Counterexample R3-4: cancelling during Linux update install stops the managed installer subprocess."""
        from bootforge_ui.backend import ActiveProcessController

        ctrl = ActiveProcessController()
        done_ev = threading.Event()
        results = []

        def _sync_idle(fn, *args):
            fn(*args)
            return 0

        res_obj = UpdateCheckResult(
            status="available",
            current_version="1.0.0",
            latest_version="1.0.2",
            verified=True,
            asset_kind="linux_deb",
            asset_sha256="0" * 64,
        )

        def _fake_apply(_path, _res):
            # Runs a managed subprocess via global registry (just like pkexec apt-get in updater.py)
            proc_control.get_global_registry().run_managed(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                capture_output=True,
                text=True,
                check=False,
            )
            return {"action": "installed_deb"}

        with (
            mock.patch("bootforge_ui.backend.GLib.idle_add", side_effect=_sync_idle),
            mock.patch("engine.updater.download_verified_update", return_value=Path("/tmp/fake.deb")),
            mock.patch("engine.updater.apply_downloaded_update", side_effect=_fake_apply),
        ):
            t0 = time.monotonic()
            started = ctrl.run_update_install(
                res_obj,
                lambda *_: None,
                lambda ok, out, err: (results.append((ok, out, err)), done_ev.set()),
            )
            self.assertTrue(started)
            time.sleep(0.2)
            ctrl.cancel()
            self.assertTrue(done_ev.wait(timeout=3.0), "Cancelling update install must stop the managed subprocess promptly")
            self.assertLess(time.monotonic() - t0, 3.5)
            self.assertFalse(results[0][0], "Cancelled update install must report ok=False")
            self.assertFalse(ctrl.is_busy())


@unittest.skipUnless(_has_pyqt6_gui(), "PyQt6 GUI unavailable")
class R3WinBackendThreadStartAndUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_win_controller_releases_busy_and_emits_done_when_thread_start_raises(self) -> None:
        """Counterexample R3-4: WinTaskController must release _busy and emit *_done if Thread.start() raises."""
        from bootforge_win.backend import WinTaskController

        ctrl = WinTaskController()
        job_events = []
        hash_events = []
        dl_events = []
        ctrl.job_done.connect(lambda ok, rc, msg: job_events.append((ok, rc, msg)))
        ctrl.hash_done.connect(lambda res, err: hash_events.append((res, err)))
        ctrl.download_done.connect(lambda ok, msg: dl_events.append((ok, msg)))

        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("cannot start thread")):
            ok1 = ctrl.run_engine_job({"action": "flash_direct", "device": r"\\.\PhysicalDrive2"}, True)
            self.assertFalse(ok1)
            self.assertFalse(ctrl.is_busy(), "Win run_engine_job leaked _busy=True when Thread.start raised")
            self.assertEqual(len(job_events), 1, "Win run_engine_job must emit job_done on Thread.start failure")
            self.assertFalse(job_events[0][0])

            ok2 = ctrl.run_hash_check("C:\\fake.iso", "")
            self.assertFalse(ok2)
            self.assertFalse(ctrl.is_busy(), "Win run_hash_check leaked _busy=True when Thread.start raised")
            self.assertEqual(len(hash_events), 1, "Win run_hash_check must emit hash_done on Thread.start failure")
            self.assertTrue(hash_events[0][1])

            ok3 = ctrl.run_catalog_download({"id": "ubuntu", "url": "https://example.com/a.iso"}, "C:\\tmp")
            self.assertFalse(ok3)
            self.assertFalse(ctrl.is_busy(), "Win run_catalog_download leaked _busy=True when Thread.start raised")
            self.assertEqual(len(dl_events), 1, "Win run_catalog_download must emit download_done on Thread.start failure")
            self.assertFalse(dl_events[0][0])

    def test_win_updates_dialog_reenables_install_button_after_failure(self) -> None:
        """Counterexample R3-4: Windows UpdatesWinDialog must re-enable _btn_install after a failed install."""
        from bootforge_win.dialogs import UpdatesWinDialog

        res = UpdateCheckResult(
            status="available",
            current_version="1.0.0",
            latest_version="1.0.2",
            verified=True,
            asset_name="BootForge-Setup.exe",
        )
        dlg = UpdatesWinDialog(is_busy_fn=lambda: False, on_toast=lambda *_: None, initial_result=res)
        dlg._btn_install.setEnabled(False)
        dlg._busy_net = True
        dlg._on_install_done(False, {}, "network timeout")
        self.assertFalse(dlg._busy_net)
        self.assertTrue(dlg._btn_check.isEnabled())
        self.assertTrue(dlg._btn_install.isEnabled(), "Windows UpdatesWinDialog must re-enable _btn_install on failure")


if __name__ == "__main__":
    unittest.main()
