"""Regression tests for P2-6 (AsyncHelper GUI thread) and P2-7 (hotplug, refresh generation, no silent re-selection)."""

from __future__ import annotations

import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


from engine.tests._guards import has_pyqt6_gui


class P2AsyncHelperThreadTests(unittest.TestCase):
    """P2-6: AsyncHelper callbacks must execute strictly on the GUI (helper) thread."""

    @unittest.skipUnless(
        has_pyqt6_gui(),
        "PyQt6 GUI (QtCore/QtGui/QtWidgets) non disponible dans cet environnement",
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


class P2HotplugAndRefreshTests(unittest.TestCase):
    """P2-7: Behavioral tests for deferred hotplug flush and refresh generation tokens."""

    def test_win_handles_wm_devicechange_and_refresh_gen_and_no_silent_reselect(self) -> None:
        from engine.tests.test_r2_hotplug_and_update import _HAS_PYQT6, R2HotplugAndUpdateBehavioralTests

        if not _HAS_PYQT6:
            self.skipTest("PyQt6 non disponible")
        R2HotplugAndUpdateBehavioralTests("test_win_deferred_hotplug_flushes_on_busy_false").test_win_deferred_hotplug_flushes_on_busy_false()

    def test_gtk_handles_deferred_hotplug_refresh_gen_and_no_silent_reselect(self) -> None:
        from engine.tests.test_r2_hotplug_and_update import _HAS_GTK, R2HotplugAndUpdateBehavioralTests

        if not _HAS_GTK:
            self.skipTest("GTK4/gi non disponible")
        R2HotplugAndUpdateBehavioralTests("test_gtk_deferred_hotplug_flushes_on_busy_false").test_gtk_deferred_hotplug_flushes_on_busy_false()


if __name__ == "__main__":
    unittest.main()
