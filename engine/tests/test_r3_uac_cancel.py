"""Round 3 behavioral regression tests for R3-2 (Windows UAC prompt cancel, null hProcess lock, TerminateProcess refused, WAIT_FAILED)."""

from __future__ import annotations

import ctypes
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from engine import proc_control


def _has_pyqt6_gui() -> bool:
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets  # noqa: F401

        return True
    except Exception:
        return False


_HAS_PYQT6 = _has_pyqt6_gui()


@unittest.skipUnless(_HAS_PYQT6, "PyQt6 (QtCore/QtGui/QtWidgets) non disponible")
class R3WinUacConcurrencyTests(unittest.TestCase):
    def tearDown(self) -> None:
        proc_control.get_global_registry().reset(force=True)

    def test_cancel_during_uac_prompt_does_not_block_and_stops_elevated_worker(self) -> None:
        """Counterexample R3-2: cancel() must NOT block on ShellExecuteExW, and worker must NOT finish rc=0."""
        from bootforge_win import backend as win_ui_backend

        ctrl = win_ui_backend.WinTaskController()
        ch = proc_control.CancelChannel()
        in_prompt = threading.Event()
        release_prompt = threading.Event()
        cancel_file_seen: list[str] = []
        cancel_set_before_return: list[bool] = []
        terminated = threading.Event()
        wait_calls = 0

        class FakeShell32:
            def ShellExecuteExW(self, sei_ref):
                obj = sei_ref._obj
                params = str(obj.lpParameters or "")
                m = re.search(r'--cancel-file "([^"]+)"', params)
                if m:
                    cancel_file_seen.append(m.group(1))
                in_prompt.set()
                release_prompt.wait(timeout=2.0)
                if cancel_file_seen:
                    cancel_set_before_return.append(
                        Path(cancel_file_seen[0]).read_bytes().startswith(b"1")
                    )
                obj.hProcess = 0x1234
                return 1

        class FakeKernel32:
            def WaitForSingleObject(self, _h, _ms):
                nonlocal wait_calls
                wait_calls += 1
                if terminated.is_set():
                    return 0  # WAIT_OBJECT_0
                return 258 if wait_calls < 3 else 0

            def TerminateProcess(self, _h, _code):
                terminated.set()
                return 1

            def GetExitCodeProcess(self, _h, out_ref):
                # If TerminateProcess was never called, worker "succeeds" with rc=0!
                out_ref._obj.value = 143 if terminated.is_set() else 0
                return 1

            def CloseHandle(self, _h):
                return 1

        fake_windll = mock.MagicMock()
        fake_windll.shell32 = FakeShell32()
        fake_windll.kernel32 = FakeKernel32()
        ctrl._cancel_channel = ch
        ctrl._busy = True
        ctrl._is_engine_job = True

        result_box: list[tuple[int, str]] = []
        try:
            with tempfile.TemporaryDirectory() as td:
                jf = os.path.join(td, "j.json")
                ef = os.path.join(td, "e.jsonl")
                Path(jf).write_text("{}", encoding="utf-8")

                def _run():
                    with mock.patch.object(ctypes, "windll", fake_windll, create=True):
                        result_box.append(ctrl._run_windows_uac_elevated(jf, ef, ch))

                th = threading.Thread(target=_run, daemon=True)
                th.start()
                self.assertTrue(in_prompt.wait(timeout=2.0), "ShellExecuteExW was never entered")

                # Call cancel() WHILE ShellExecuteExW is still blocking on UAC prompt
                t0 = time.monotonic()
                ctrl.cancel()
                cancel_elapsed = time.monotonic() - t0
                release_prompt.set()
                th.join(timeout=5.0)

            self.assertLess(
                cancel_elapsed,
                0.35,
                f"cancel() blocked on _lock during ShellExecuteExW ({cancel_elapsed:.2f}s)!",
            )
            self.assertFalse(th.is_alive(), "UAC worker thread hung after cancel during prompt")
            self.assertEqual(cancel_set_before_return, [True], "cancel_channel must be signalled while UAC prompt is open")
            self.assertEqual(len(result_box), 1)
            rc, _msg = result_box[0]
            self.assertNotEqual(rc, 0, "Elevated worker MUST NOT finish with rc=0 when cancelled during UAC prompt!")
        finally:
            ch.cleanup()

    def test_null_hprocess_keeps_busy_locked_and_blocks_second_destructive_job(self) -> None:
        """Counterexample R3-2: null hProcess must keep _busy locked so no second destructive job can start."""
        from PyQt6.QtCore import Qt
        from bootforge_win import backend as win_ui_backend

        ctrl = win_ui_backend.WinTaskController()
        done_ev = threading.Event()
        done_res: list[tuple[bool, int, str]] = []
        ctrl.job_done.connect(
            lambda ok, rc, msg: (done_res.append((ok, rc, msg)), done_ev.set()),
            Qt.ConnectionType.DirectConnection,
        )

        class FakeShell32:
            def ShellExecuteExW(self, sei_ref):
                sei_ref._obj.hProcess = None
                return 1

        fake_windll = mock.MagicMock()
        fake_windll.shell32 = FakeShell32()
        fake_windll.kernel32 = mock.MagicMock()

        with (
            mock.patch.object(win_ui_backend.sys, "platform", "win32"),
            mock.patch("engine.win_backend.is_windows_admin", return_value=False),
            mock.patch.object(ctypes, "windll", fake_windll, create=True),
        ):
            started1 = ctrl.run_engine_job({"action": "flash_direct", "device": r"\\.\PhysicalDrive2"}, dry_run=False)
            self.assertTrue(started1)
            self.assertTrue(done_ev.wait(timeout=4.0), "job_done not emitted for null hProcess")

        self.assertEqual(done_res[0][0], False)
        self.assertTrue(
            ctrl.is_busy(),
            "_busy MUST remain True when ShellExecuteExW succeeded with null hProcess (elevated worker untracked)!",
        )
        started2 = ctrl.run_engine_job({"action": "flash_direct", "device": r"\\.\PhysicalDrive2"}, dry_run=True)
        self.assertFalse(started2, "A second destructive job MUST be blocked while untracked elevated worker may write!")

    def test_terminate_process_refused_is_bounded_and_reports_diagnostic(self) -> None:
        """Counterexample R3-2: TerminateProcess returning 0 (ACCESS_DENIED) must NOT spin infinitely."""
        from bootforge_win import backend as win_ui_backend

        ctrl = win_ui_backend.WinTaskController()
        ch = proc_control.CancelChannel()
        wait_calls = 0

        class FakeShell32:
            def ShellExecuteExW(self, sei_ref):
                sei_ref._obj.hProcess = 0x5678
                return 1

        class FakeKernel32:
            def WaitForSingleObject(self, _h, _ms):
                nonlocal wait_calls
                wait_calls += 1
                if wait_calls == 1:
                    ctrl._cancel_flag.set()
                time.sleep(0.01)
                return 258  # WAIT_TIMEOUT forever (unterminated elevated process)

            def TerminateProcess(self, _h, _code):
                return 0  # Refused (e.g. ERROR_ACCESS_DENIED across UAC integrity level)

            def GetExitCodeProcess(self, _h, out_ref):
                out_ref._obj.value = 259  # STILL_ACTIVE
                return 1

            def CloseHandle(self, _h):
                return 1

        fake_windll = mock.MagicMock()
        fake_windll.shell32 = FakeShell32()
        fake_windll.kernel32 = FakeKernel32()
        result_box: list[tuple[int, str]] = []
        try:
            with tempfile.TemporaryDirectory() as td:
                jf = os.path.join(td, "j.json")
                ef = os.path.join(td, "e.jsonl")
                Path(jf).write_text("{}", encoding="utf-8")

                now = [0.0]

                def fast_mono():
                    now[0] += 0.5
                    return now[0]

                def _run():
                    with (
                        mock.patch.object(ctypes, "windll", fake_windll, create=True),
                        mock.patch.object(ctypes, "GetLastError", return_value=5, create=True),
                        mock.patch("time.monotonic", side_effect=fast_mono),
                    ):
                        result_box.append(ctrl._run_windows_uac_elevated(jf, ef, ch))

                th = threading.Thread(target=_run, daemon=True)
                th.start()
                th.join(timeout=2.5)
                self.assertFalse(
                    th.is_alive(),
                    f"UAC wait loop spun infinitely when TerminateProcess was refused ({wait_calls} waits)!",
                )
            rc, msg = result_box[0]
            self.assertNotEqual(rc, 0)
            self.assertTrue(
                "refus" in msg.lower() or "termin" in msg.lower() or "uac" in msg.lower() or "win32" in msg.lower(),
                f"Expected clear diagnostic on refused TerminateProcess, got: {msg!r}",
            )
        finally:
            ch.cleanup()

    def test_wait_failed_exits_immediately_with_diagnostic(self) -> None:
        """Counterexample R3-2: WaitForSingleObject returning WAIT_FAILED (0xFFFFFFFF) must exit immediately."""
        from bootforge_win import backend as win_ui_backend

        ctrl = win_ui_backend.WinTaskController()
        ch = proc_control.CancelChannel()
        wait_calls = 0

        class FakeShell32:
            def ShellExecuteExW(self, sei_ref):
                sei_ref._obj.hProcess = 0x9999
                return 1

        class FakeKernel32:
            def WaitForSingleObject(self, _h, _ms):
                nonlocal wait_calls
                wait_calls += 1
                time.sleep(0.01)
                return 0xFFFFFFFF  # WAIT_FAILED

            def CloseHandle(self, _h):
                return 1

        fake_windll = mock.MagicMock()
        fake_windll.shell32 = FakeShell32()
        fake_windll.kernel32 = FakeKernel32()
        result_box: list[tuple[int, str]] = []
        try:
            with tempfile.TemporaryDirectory() as td:
                jf = os.path.join(td, "j.json")
                ef = os.path.join(td, "e.jsonl")
                Path(jf).write_text("{}", encoding="utf-8")

                def _run():
                    with (
                        mock.patch.object(ctypes, "windll", fake_windll, create=True),
                        mock.patch.object(ctypes, "GetLastError", return_value=6, create=True),
                    ):
                        result_box.append(ctrl._run_windows_uac_elevated(jf, ef, ch))

                th = threading.Thread(target=_run, daemon=True)
                th.start()
                th.join(timeout=2.0)
                self.assertFalse(th.is_alive(), f"WAIT_FAILED spun infinitely ({wait_calls} waits)!")
            self.assertEqual(wait_calls, 1, "WAIT_FAILED must abort on first failed wait")
            rc, msg = result_box[0]
            self.assertNotEqual(rc, 0)
            self.assertTrue(msg, "WAIT_FAILED must return a diagnostic message")
        finally:
            ch.cleanup()


if __name__ == "__main__":
    unittest.main()
