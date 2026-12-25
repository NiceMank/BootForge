"""Round 4 behavioral regression tests for R4-4 (untracked UAC close recovery, Win registry poison, GTK update finally)."""

from __future__ import annotations

import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from engine.proc_control import get_global_registry
from engine.tests._guards import has_gtk4_adw, has_pyqt6_gui


@unittest.skipUnless(has_pyqt6_gui(), "PyQt6 GUI requis")
class R4WinStuckStatesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        reg = get_global_registry()
        try:
            reg.reset(force=True)
        except Exception:
            pass

    def test_untracked_elevated_window_can_be_closed_honestly_after_explicit_confirmation(self) -> None:
        """Counterexample R4-4a: _untracked_elevated_active must NOT trap closeEvent forever when user confirms force-close."""
        from PyQt6.QtGui import QCloseEvent
        from PyQt6.QtWidgets import QMessageBox

        from bootforge_win import window as win_mod
        from bootforge_win.backend import WinTaskController

        win = win_mod.BootForgeMainWindow()
        try:
            ctrl: WinTaskController = win._task_ctrl
            ctrl._untracked_elevated_active = True
            ctrl._busy = True
            self.assertTrue(ctrl.is_busy())
            self.assertFalse(ctrl.cancel_and_wait(grace_sec=0.1, kill_wait_sec=0.1, timeout_ms=200))

            # 1) If user declines warning -> window stays open and locked
            ev_no = QCloseEvent()
            with mock.patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.No):
                win.closeEvent(ev_no)
            self.assertFalse(ev_no.isAccepted(), "Window should stay open if user clicks No")
            self.assertTrue(ctrl.is_busy(), "Controller must remain locked while window stays open")

            # 2) If user explicitly confirms force-close after honest untracked-elevated warning -> closes cleanly
            ev_yes = QCloseEvent()
            shown_messages: list[str] = []

            def _fake_warn(_parent, title, text, *_a, **_kw):
                shown_messages.append(f"{title} {text}")
                return QMessageBox.StandardButton.Yes

            with mock.patch.object(QMessageBox, "warning", side_effect=_fake_warn):
                win.closeEvent(ev_yes)
            self.assertTrue(ev_yes.isAccepted(), "Window remained permanently unclosable despite user confirmation!")
            self.assertTrue(shown_messages, "Expected explicit warning dialog before closing untracked elevated job")
            # Must honestly warn about untracked elevated process (not pretend it was stopped)
            combined = shown_messages[0].lower()
            self.assertTrue(
                any(tok in combined for tok in ("suivi", "élevé", "elevated", "untracked", "écrire", "writing")),
                f"Warning dialog did not honestly explain untracked elevated state: {shown_messages[0]!r}",
            )
        finally:
            win._allow_close_now = True
            win.close()

    def test_windows_registry_not_poisoned_after_cancelled_job(self) -> None:
        """Counterexample R4-4b: cancelling a Windows job must reset global ProcessRegistry at job end so subsequent commands work."""
        from bootforge_win.backend import WinTaskController

        reg = get_global_registry()
        reg.reset(force=True)
        ctrl = WinTaskController()

        done_events: list[tuple[bool, int, str]] = []
        ctrl.job_done.connect(lambda ok, rc, msg: done_events.append((ok, rc, msg)))

        def fake_engine_main(_argv):
            # Simulate cancel arriving during an in-process Windows job
            ctrl.cancel()
            return 143

        with mock.patch("engine.bootforge_engine.main", side_effect=fake_engine_main):
            started = ctrl.run_engine_job({"action": "usb_benchmark", "device": "/dev/null"}, dry_run=True)
            self.assertTrue(started)
            self.assertTrue(ctrl.wait_all(timeout_ms=5000))

        self.assertFalse(
            reg.is_cancelled(),
            "Global ProcessRegistry remained poisoned (_cancelled=True) after Windows job finished!",
        )
        # Verify a subsequent run_managed (such as refresh_devices -> lsblk/powershell) succeeds instead of raising InterruptedError
        res = reg.run_managed([sys.executable, "-c", "print('OK')"], timeout=5.0)
        self.assertEqual(res.returncode, 0)
        self.assertIn("OK", res.stdout)


@unittest.skipUnless(has_gtk4_adw(), "GTK4/Libadwaita requis")
class R4GtkUpdateFinallyTests(unittest.TestCase):
    def test_gtk_update_finally_releases_busy_and_calls_on_done_when_reset_raises(self) -> None:
        """Counterexample R4-4c: if ProcessRegistry.reset() raises inside update finally, _busy/on_done/_btn_install must still recover."""
        from bootforge_ui.backend import ActiveProcessController
        from bootforge_ui.widgets import UpdatesDialog
        from engine import proc_control, updater

        ctrl = ActiveProcessController()
        done_calls: list[tuple[bool, dict, str]] = []
        busy_states: list[bool] = []
        btn_states: list[bool] = []

        # Build an UpdatesDialog shell without requiring an X display, using real _on_install_done
        dlg = UpdatesDialog.__new__(UpdatesDialog)
        dlg._is_busy = ctrl.is_busy
        dlg._controller = ctrl
        dlg._on_toast = lambda _msg: None
        dlg._on_busy_change = lambda b: busy_states.append(bool(b))
        dlg._on_result_changed = None
        dlg._result = SimpleNamespace(status="available", verified=True, latest_version="9.9.9")
        dlg._btn_install = SimpleNamespace(set_sensitive=lambda v: btn_states.append(bool(v)), set_visible=lambda _v: None)
        dlg._btn_check = SimpleNamespace(set_sensitive=lambda _v: None)
        dlg._btn_cancel_install = SimpleNamespace(set_visible=lambda _v: None, set_sensitive=lambda _v: None)
        dlg._progress = SimpleNamespace(set_visible=lambda _v: None, set_fraction=lambda _f: None)
        dlg._status_lbl = SimpleNamespace(set_text=lambda _s: None)
        dlg._row_ver = SimpleNamespace(set_subtitle=lambda _s: None)

        def _on_done(ok: bool, outcome: dict, err: str) -> None:
            done_calls.append((ok, outcome, err))
            UpdatesDialog._on_install_done(dlg, ok, outcome, err)

        class _FailingResetRegistry:
            def __init__(self) -> None:
                self.reset_calls = 0

            def reset(self, *, force: bool = False) -> None:
                self.reset_calls += 1
                if self.reset_calls >= 2:
                    raise RuntimeError("Simulated leftover child during finally reset")

        fake_reg = _FailingResetRegistry()
        with (
            mock.patch.object(ctrl, "_safe_idle_call", side_effect=lambda fn, *a: fn(*a)),
            mock.patch.object(proc_control, "get_global_registry", return_value=fake_reg),
            mock.patch.object(updater, "download_verified_update", return_value="/tmp/fake.deb"),
            mock.patch.object(updater, "apply_downloaded_update", return_value={"message": "ok"}),
        ):
            started = ctrl.run_update_install(dlg._result, lambda *_a: None, _on_done)
            self.assertTrue(started)
            th = ctrl._worker_thread
            if th is not None:
                th.join(timeout=5.0)

        self.assertFalse(ctrl.is_busy(), "_busy stayed stuck True when reg.reset() raised in finally!")
        self.assertEqual(len(done_calls), 1, "on_done was NEVER called when reg.reset() raised in finally!")
        self.assertIn(True, btn_states, "_btn_install was NEVER re-enabled when reg.reset() raised in finally!")
        self.assertIn(False, busy_states, "on_busy_change(False) was NEVER emitted when reg.reset() raised in finally!")


if __name__ == "__main__":
    unittest.main()
