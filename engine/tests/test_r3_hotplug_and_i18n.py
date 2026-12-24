from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest import mock

from engine.tests._guards import has_gtk4_adw, has_pyqt6_gui


@unittest.skipUnless(has_gtk4_adw(), "GTK4/Adw unavailable")
class R3GtkHotplugAndCoalesceTests(unittest.TestCase):
    """R3-7: GTK update install hotplug flush + manual refresh defer/coalesce."""

    def test_gtk_updates_dialog_flushes_deferred_hotplug_on_install_done(self) -> None:
        """Counterexample R3-7: deferred hotplug during GTK update install must flush on install completion."""
        from bootforge_ui import window as gtk_win_mod
        from bootforge_ui.widgets import UpdatesDialog
        from engine.updater import UpdateCheckResult

        captured_kwargs = {}

        class _CaptureDlg:
            def __init__(self, **kw):
                captured_kwargs.update(kw)

            def present(self, _parent):
                pass

        win = SimpleNamespace(
            _proc=mock.MagicMock(),
            show_toast=mock.MagicMock(),
            _latest_update_result=None,
            _sync_update_pill=mock.MagicMock(),
            _on_busy_change=mock.MagicMock(),
        )
        with mock.patch.object(gtk_win_mod, "UpdatesDialog", _CaptureDlg):
            gtk_win_mod.BootForgeWindow._open_updates(win)

        self.assertIn(
            "on_busy_change",
            captured_kwargs,
            "BootForgeWindow._open_updates must wire on_busy_change into UpdatesDialog so deferred hotplug flushes",
        )
        self.assertIs(captured_kwargs["on_busy_change"], win._on_busy_change)

        # Now prove UpdatesDialog._on_install_done actually invokes on_busy_change(False) -> flushes deferred hotplug
        busy_calls = []
        dlg_stub = mock.MagicMock()
        dlg_stub._busy_net = True
        dlg_stub._result = UpdateCheckResult(status="available", current_version="1.0.0", latest_version="1.0.2", verified=True)
        dlg_stub._is_busy = lambda: False
        dlg_stub._on_busy_change = lambda b: busy_calls.append(b)
        UpdatesDialog._on_install_done(dlg_stub, True, {"action": "installed_deb"}, "")
        self.assertEqual(busy_calls, [False], "UpdatesDialog._on_install_done must notify on_busy_change(False)")

    def test_gtk_manual_refresh_deferred_during_busy_and_coalesced_when_in_flight(self) -> None:
        """Counterexample R3-7: manual refresh must defer while busy and coalesce rapid concurrent clicks."""
        from bootforge_ui import window as gtk_win_mod

        async_calls = []

        def _fake_run_async(fn, on_ok, on_err):
            async_calls.append((fn, on_ok, on_err))

        win = SimpleNamespace(
            _proc=mock.MagicMock(),
            _refresh_gen=0,
            _refresh_in_flight=False,
            _refresh_pending=False,
            _deferred_hotplug_refresh=False,
            _btn_refresh_dev=mock.MagicMock(),
            _devices=[],
            _rebuild_device_dropdown=mock.MagicMock(),
            show_toast=mock.MagicMock(),
            append_log=mock.MagicMock(),
        )

        # 1. While busy: manual refresh MUST defer, NOT spawn lsblk immediately
        win._proc.is_busy.return_value = True
        with mock.patch.object(gtk_win_mod, "run_async", side_effect=_fake_run_async):
            gtk_win_mod.BootForgeWindow.refresh_devices(win, silent=False)
        self.assertEqual(len(async_calls), 0, "Manual refresh during active job must NOT spawn concurrent lsblk")
        self.assertTrue(win._deferred_hotplug_refresh, "Manual refresh during active job must set _deferred_hotplug_refresh")

        # 2. While idle: 3 rapid manual refreshes must coalesce into 1 in-flight + 1 follow-up (not 3 concurrent)
        win._proc.is_busy.return_value = False
        win._deferred_hotplug_refresh = False
        with mock.patch.object(gtk_win_mod, "run_async", side_effect=_fake_run_async):
            gtk_win_mod.BootForgeWindow.refresh_devices(win, silent=False)
            gtk_win_mod.BootForgeWindow.refresh_devices(win, silent=False)
            gtk_win_mod.BootForgeWindow.refresh_devices(win, silent=False)
            self.assertEqual(len(async_calls), 1, "Rapid manual refreshes must coalesce instead of spawning 3 concurrent scans")
            # Complete first scan -> triggers exactly 1 coalesced follow-up scan
            async_calls[0][1]([])
            self.assertEqual(len(async_calls), 2, "Coalesced pending refresh must fire once after first scan completes")
            async_calls[1][1]([])
            self.assertEqual(len(async_calls), 2)


@unittest.skipUnless(has_pyqt6_gui(), "PyQt6 GUI unavailable")
class R3WinHotplugAndCoalesceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_win_manual_refresh_deferred_during_busy_and_coalesced_when_in_flight(self) -> None:
        """Counterexample R3-7: Windows manual refresh must defer while busy and coalesce rapid concurrent clicks."""
        from bootforge_win.window import BootForgeMainWindow

        async_calls = []

        with (
            mock.patch.object(BootForgeMainWindow, "refresh_devices"),
            mock.patch.object(BootForgeMainWindow, "_schedule_startup_update_check"),
        ):
            win = BootForgeMainWindow()

        win._async_helper.run_fn = lambda fn, on_ok, on_err: async_calls.append((fn, on_ok, on_err))

        # 1. While busy -> defer
        with mock.patch.object(win._task_ctrl, "is_busy", return_value=True):
            BootForgeMainWindow.refresh_devices(win, silent=False)
        self.assertEqual(len(async_calls), 0, "Windows manual refresh during active job must defer")
        self.assertTrue(win._deferred_hotplug_refresh)

        # 2. While idle -> 3 rapid manual refreshes coalesce to 1 in-flight + 1 follow-up
        win._deferred_hotplug_refresh = False
        with mock.patch.object(win._task_ctrl, "is_busy", return_value=False):
            BootForgeMainWindow.refresh_devices(win, silent=False)
            BootForgeMainWindow.refresh_devices(win, silent=False)
            BootForgeMainWindow.refresh_devices(win, silent=False)
            self.assertEqual(len(async_calls), 1, "Rapid Windows manual refreshes must coalesce")
            async_calls[0][1]([])
            self.assertEqual(len(async_calls), 2, "Pending coalesced Windows refresh must run once after first finishes")
            async_calls[1][1]([])
            self.assertEqual(len(async_calls), 2)


if __name__ == "__main__":
    unittest.main()
