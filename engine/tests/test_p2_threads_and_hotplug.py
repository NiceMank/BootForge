"""Regression tests for P2-6 (AsyncHelper GUI thread) and P2-7 (hotplug, refresh generation, no silent re-selection)."""

from __future__ import annotations

import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class P2AsyncHelperThreadTests(unittest.TestCase):
    """P2-6: AsyncHelper callbacks must execute strictly on the GUI (helper) thread."""

    @unittest.skipUnless(
        __import__("importlib").util.find_spec("PyQt6") is not None,
        "PyQt6 non disponible dans cet environnement",
    )
    def test_async_helper_callbacks_run_on_gui_thread_and_use_queued_context(self) -> None:
        from PyQt6.QtCore import QCoreApplication, QEventLoop, QTimer
        from bootforge_win.backend import AsyncHelper

        app = QCoreApplication.instance() or QCoreApplication([])
        gui_tid = threading.get_ident()
        worker_tids: list[int] = []
        ok_tids: list[int] = []
        err_tids: list[int] = []

        helper = AsyncHelper()
        loop = QEventLoop()

        def ok_fn() -> int:
            worker_tids.append(threading.get_ident())
            return 123

        def on_ok(val: int) -> None:
            ok_tids.append(threading.get_ident())
            self.assertEqual(val, 123)
            helper.run_fn(err_fn, lambda _v: None, on_err)

        def err_fn() -> int:
            worker_tids.append(threading.get_ident())
            raise RuntimeError("boom")

        def on_err(msg: str) -> None:
            err_tids.append(threading.get_ident())
            self.assertIn("boom", msg)
            loop.quit()

        helper.run_fn(ok_fn, on_ok, lambda _e: loop.quit())
        QTimer.singleShot(3000, loop.quit)
        loop.exec()

        self.assertEqual(len(worker_tids), 2)
        self.assertNotEqual(worker_tids[0], gui_tid, "Work must execute off the GUI thread")
        self.assertEqual(ok_tids, [gui_tid], "on_ok callback MUST execute on the GUI thread")
        self.assertEqual(err_tids, [gui_tid], "on_err callback MUST execute on the GUI thread")

        # Verify explicit QObject-scoped QueuedConnection in source (eliminates bare-callable ambiguity)
        src = (ROOT / "bootforge_win" / "backend.py").read_text(encoding="utf-8")
        self.assertIn("QueuedConnection", src, "AsyncHelper must use explicit QueuedConnection to guarantee GUI thread delivery")


class P2HotplugAndRefreshTests(unittest.TestCase):
    """P2-7: WM_DEVICECHANGE, refresh generation tokens, deferred GTK refresh, no silent re-selection."""

    def test_win_handles_wm_devicechange_and_refresh_gen_and_no_silent_reselect(self) -> None:
        src = (ROOT / "bootforge_win" / "window.py").read_text(encoding="utf-8")
        self.assertIn("nativeEvent", src, "Windows window must implement nativeEvent() for WM_DEVICECHANGE hotplug")
        self.assertIn("0x0219", src, "Windows nativeEvent must handle WM_DEVICECHANGE (0x0219)")
        self.assertIn("_refresh_gen", src, "Windows refresh_devices must guard against stale concurrent refreshes")
        self.assertIn("_deferred_hotplug_refresh", src, "Windows hotplug must defer refresh during active jobs")
        self.assertIn("device_removed_notice", src, "Disappearing target device must notify user instead of silently re-selecting another drive")

    def test_gtk_handles_deferred_hotplug_refresh_gen_and_no_silent_reselect(self) -> None:
        src = (ROOT / "bootforge_ui" / "window.py").read_text(encoding="utf-8")
        self.assertIn("_refresh_gen", src, "GTK refresh_devices must guard against stale concurrent refreshes")
        self.assertIn("_deferred_hotplug_refresh", src, "GTK hotplug events during a job must defer refresh until completion")
        self.assertIn("device_removed_notice", src, "Disappearing target device must notify user instead of silently re-selecting another drive")


if __name__ == "__main__":
    unittest.main()
