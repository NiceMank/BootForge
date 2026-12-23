"""Round 2 behavioral regression tests for R2-7 (deferred hotplug flush, _busy_net finally) and R2-4 UI behaviors."""

from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from engine.disk_utils import build_device_identity


def _has_gtk() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, GLib, Gtk  # noqa: F401

        return True
    except Exception:
        return False


def _has_pyqt6() -> bool:
    try:
        from PyQt6 import QtCore  # noqa: F401

        return True
    except Exception:
        return False


_HAS_GTK = _has_gtk()
_HAS_PYQT6 = _has_pyqt6()


class R2HotplugAndUpdateBehavioralTests(unittest.TestCase):
    @unittest.skipUnless(_HAS_GTK, "GTK4/gi non disponible")
    def test_gtk_deferred_hotplug_flushes_on_busy_false(self) -> None:
        from bootforge_ui.window import BootForgeWindow

        refreshed: list[bool] = []
        fake = SimpleNamespace(
            _btn_cancel=mock.MagicMock(),
            _simple_mode=False,
            _progress_bar=mock.MagicMock(),
            _pct_lbl=mock.MagicMock(),
            _status_badge=mock.MagicMock(),
            _deferred_hotplug_refresh=True,
            refresh_devices=lambda silent=False: refreshed.append(silent),
            _sync_all_views=lambda: None,
        )
        BootForgeWindow._on_busy_changed(fake, False)
        self.assertFalse(fake._deferred_hotplug_refresh)
        self.assertEqual(refreshed, [True])

    @unittest.skipUnless(_HAS_PYQT6, "PyQt6 non disponible")
    def test_win_deferred_hotplug_flushes_on_busy_false(self) -> None:
        from bootforge_win.window import BootForgeMainWindow

        refreshed: list[bool] = []
        fake = SimpleNamespace(
            _btn_cancel=mock.MagicMock(),
            _simple_mode=False,
            _progress_bar=mock.MagicMock(),
            _lbl_pct=mock.MagicMock(),
            _deferred_hotplug_refresh=True,
            refresh_devices=lambda silent=False: refreshed.append(silent),
            _view_direct=mock.MagicMock(),
            _view_ventoy=mock.MagicMock(),
            _view_toolbox=mock.MagicMock(),
            _view_catalog=mock.MagicMock(),
        )
        BootForgeMainWindow._handle_busy_changed(fake, False)
        self.assertFalse(fake._deferred_hotplug_refresh)
        self.assertEqual(refreshed, [True])

    @unittest.skipUnless(_HAS_GTK, "GTK4/gi non disponible")
    def test_gtk_updates_dialog_resets_busy_net_when_install_raises(self) -> None:
        from bootforge_ui.widgets import UpdatesDialog

        bad_ctrl = SimpleNamespace(
            run_update_install=mock.MagicMock(side_effect=RuntimeError("boom"))
        )
        toasts: list[str] = []
        fake = SimpleNamespace(
            _result=SimpleNamespace(latest_version="2.0.0"),
            _busy_net=False,
            _is_busy=lambda: False,
            _btn_install=mock.MagicMock(),
            _btn_check=mock.MagicMock(),
            _progress=mock.MagicMock(),
            _row_ver=mock.MagicMock(),
            _controller=bad_ctrl,
            _on_install_done=lambda *_a: None,
            _on_toast=lambda m: toasts.append(m),
        )
        UpdatesDialog._start_install(fake)
        self.assertFalse(fake._busy_net, "_busy_net MUST reset to False if run_update_install raises!")
        self.assertEqual(toasts, ["boom"])
        fake._btn_check.set_sensitive.assert_called_with(True)

    @unittest.skipUnless(_HAS_GTK, "GTK4/gi non disponible")
    def test_gtk_updates_dialog_resets_busy_net_when_thread_start_raises(self) -> None:
        from bootforge_ui.widgets import UpdatesDialog

        toasts: list[str] = []
        fake = SimpleNamespace(
            _result=SimpleNamespace(latest_version="2.0.0"),
            _busy_net=False,
            _is_busy=lambda: False,
            _btn_install=mock.MagicMock(),
            _btn_check=mock.MagicMock(),
            _progress=mock.MagicMock(),
            _row_ver=mock.MagicMock(),
            _controller=None,
            _on_install_done=lambda *_a: None,
            _on_toast=lambda m: toasts.append(m),
        )
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("no threads")):
            UpdatesDialog._start_install(fake)
        self.assertFalse(fake._busy_net)
        self.assertEqual(toasts, ["no threads"])

    @unittest.skipUnless(_HAS_PYQT6, "PyQt6 non disponible")
    def test_win_updates_dialog_resets_busy_net_when_thread_start_raises(self) -> None:
        from bootforge_win.dialogs import UpdatesWinDialog

        toasts: list[str] = []
        fake = SimpleNamespace(
            _result=SimpleNamespace(latest_version="2.0.0"),
            _busy_net=False,
            _is_busy=lambda: False,
            _btn_install=mock.MagicMock(),
            _btn_check=mock.MagicMock(),
            _progress=mock.MagicMock(),
            _lbl_status=mock.MagicMock(),
            _sig_progress=mock.MagicMock(),
            _sig_install_done=mock.MagicMock(),
            _on_toast=lambda m: toasts.append(m),
        )
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("no threads")):
            UpdatesWinDialog._start_install(fake)
        self.assertFalse(fake._busy_net)
        self.assertEqual(toasts, ["no threads"])

    @unittest.skipUnless(_HAS_GTK, "GTK4/gi non disponible")
    def test_gtk_direct_edit_unblocks_analyze_button(self) -> None:
        from bootforge_ui.views_direct import DirectFlashView

        fake = SimpleNamespace(
            _iso_path="/tmp/old.iso",
            _iso_gen=1,
            _iso_info={"os_label": "Old"},
            _analyze_btn=mock.MagicMock(),
            _badge_os=mock.MagicMock(),
            _refresh_detected_summary=lambda: None,
            _sync_action_sensitivity=lambda: None,
        )
        entry = SimpleNamespace(get_text=lambda: "/tmp/new.iso")
        DirectFlashView._on_iso_text_changed(fake, entry)
        self.assertIsNone(fake._iso_info)
        self.assertEqual(fake._iso_gen, 2)
        fake._analyze_btn.set_sensitive.assert_called_with(True)

    @unittest.skipUnless(_HAS_GTK, "GTK4/gi non disponible")
    def test_gtk_toolbox_attaches_identity_and_blocks_swap(self) -> None:
        from bootforge_ui import views_toolbox

        dev_a = {"path": "/dev/sdz", "model": "USB_A", "size_bytes": 16 * 1024**3, "serial": "SN_A", "vendor": "V", "vid_pid": "1:2"}
        dev_b = {"path": "/dev/sdz", "model": "USB_B", "size_bytes": 16 * 1024**3, "serial": "SN_B", "vendor": "V", "vid_pid": "1:2"}
        started_jobs: list[dict] = []
        toasts: list[str] = []
        captured_cb = []

        def fake_dialog(_view, _dev, _t, _d, on_confirmed, simple_mode=True):
            captured_cb.append(on_confirmed)

        fake = SimpleNamespace(
            _get_device=lambda: dev_a,
            _on_start_job=lambda j, _dry: started_jobs.append(j),
            _on_log=lambda *_a: None,
            _on_toast=lambda m: toasts.append(m),
            _simple_mode=False,
        )
        job = {"action": "usb_wipe_reset", "device": "/dev/sdz"}
        with mock.patch.object(views_toolbox, "present_confirm_destroy_dialog", side_effect=fake_dialog):
            views_toolbox.ToolboxView._confirm_and_start_toolbox(fake, dev_a, job, "Wipe", "Detail")
        self.assertEqual(job["expected_device_identity"], build_device_identity(dev_a))
        # Simulate drive swap between confirm open and confirm click!
        fake._get_device = lambda: dev_b
        captured_cb[0]()
        self.assertEqual(started_jobs, [], "Swapped device must block Toolbox launch!")
        self.assertTrue(toasts)


if __name__ == "__main__":
    unittest.main()
