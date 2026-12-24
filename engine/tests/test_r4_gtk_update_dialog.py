"""Round 4 behavioral regression tests for R4-3 (GTK _open_updates AttributeError on real BootForgeWindow)."""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest import mock

from engine.tests._guards import has_gtk4_adw


@unittest.skipUnless(has_gtk4_adw(), "GTK4/Libadwaita requis")
class R4GtkUpdateDialogTests(unittest.TestCase):
    def test_open_updates_on_real_window_class_no_stub_for_busy_callback(self) -> None:
        """Counterexample R4-3: BootForgeWindow._open_updates must bind real _on_busy_changed without AttributeError."""
        from bootforge_ui import window as win_mod
        from bootforge_ui.window import BootForgeWindow

        # Construct real BootForgeWindow instance without stubbing _on_busy_change / _on_busy_changed.
        win = BootForgeWindow.__new__(BootForgeWindow)
        win._proc = SimpleNamespace(is_busy=lambda: False)
        win._latest_update_result = None
        win._simple_mode = False
        win._deferred_hotplug_refresh = True
        win._btn_cancel = SimpleNamespace(set_visible=lambda _v: None)
        win._progress_bar = SimpleNamespace(set_visible=lambda _v: None)
        win._pct_lbl = SimpleNamespace(set_visible=lambda _v: None)
        win._status_badge = SimpleNamespace(set_visible=lambda _v: None)
        win._view_direct = SimpleNamespace(sync_sensitivity=lambda: None)
        win._view_ventoy = SimpleNamespace(sync_sensitivity=lambda: None)
        win._view_toolbox = SimpleNamespace(sync_sensitivity=lambda: None)
        win._view_catalog = SimpleNamespace(sync_sensitivity=lambda: None)

        refreshed: list[bool] = []
        win.refresh_devices = lambda silent=False: refreshed.append(bool(silent))  # type: ignore[method-assign]

        captured: dict[str, object] = {}

        class _CaptureDialog:
            def __init__(self, **kwargs):
                captured.update(kwargs)

            def present(self, parent) -> None:
                captured["presented_on"] = parent

        with mock.patch.object(win_mod, "UpdatesDialog", _CaptureDialog):
            # Must NOT raise AttributeError: 'BootForgeWindow' object has no attribute '_on_busy_change'
            BootForgeWindow._open_updates(win)

        self.assertIs(captured.get("presented_on"), win)
        cb = captured.get("on_busy_change")
        self.assertTrue(callable(cb), "on_busy_change callback was not passed")
        self.assertEqual(getattr(cb, "__name__", ""), "_on_busy_changed")

        # Exercise the real BootForgeWindow._on_busy_changed(False) through the captured callback
        cb(False)  # type: ignore[misc]
        self.assertFalse(win._deferred_hotplug_refresh)
        self.assertEqual(refreshed, [True])

    @unittest.skipUnless(
        bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
        "Serveur graphique (DISPLAY/WAYLAND_DISPLAY) requis pour instanciation complète Adw.Application",
    )
    def test_open_updates_end_to_end_live_adw_window(self) -> None:
        """End-to-end R4-3 under xvfb/display: real Adw.Application + BootForgeWindow._open_updates()."""
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw

        from bootforge_ui.window import BootForgeWindow

        errors: list[BaseException] = []
        opened: list[bool] = []

        def _on_activate(app: Adw.Application) -> None:
            try:
                w = BootForgeWindow(app)
                w._open_updates()
                opened.append(True)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                app.quit()

        app = Adw.Application(application_id="org.bootforge.test.r4.updates")
        app.connect("activate", _on_activate)
        app.run([])
        if errors:
            raise errors[0]
        self.assertEqual(opened, [True])


if __name__ == "__main__":
    unittest.main()
