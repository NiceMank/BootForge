"""Round 2 behavioral regression tests for R2-3 (pure-Python write cancel, UAC handle/null hProcess, CancelChannel/mkstemp finally)."""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, proc_control, win_backend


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


class R2WriteCancelTests(unittest.TestCase):
    def tearDown(self) -> None:
        proc_control.get_global_registry().reset(force=True)

    def test_linux_dd_write_respects_cancel_before_writing(self) -> None:
        """Counterexample R2-3: cancel already requested -> DD must write 0 bytes (not 8 MiB)."""
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.img"
            dst = Path(td) / "dst.img"
            payload = b"A" * (8 * 1024 * 1024)
            src.write_bytes(payload)
            dst.write_bytes(b"")

            proc_control.get_global_registry().request_cancel()
            with self.assertRaises(InterruptedError):
                bootforge_engine._write_raw_stream_to_device(
                    str(src), str(dst), dev_size_bytes=16 * 1024 * 1024
                )
            self.assertEqual(dst.stat().st_size, 0, "DD wrote bytes despite cancel already requested!")

    def test_windows_raw_write_respects_cancel_before_writing(self) -> None:
        """Counterexample R2-3: Windows raw write loop must abort on cancel before WriteFile."""
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.img"
            src.write_bytes(b"B" * (2 * 1024 * 1024))
            write_calls: list[int] = []

            class FakeK32:
                def CreateFileW(self, *_a):
                    return 42

                def DeviceIoControl(self, *_a):
                    return 1

                def SetFilePointerEx(self, *_a):
                    return 1

                def WriteFile(self, _h, _buf, n, _out, _ov):
                    write_calls.append(int(n))
                    return 1

                def FlushFileBuffers(self, *_a):
                    return 1

                def CloseHandle(self, *_a):
                    return 1

            fake_windll = mock.MagicMock()
            fake_windll.kernel32 = FakeK32()
            proc_control.get_global_registry().request_cancel()
            with (
                mock.patch.object(win_backend.ctypes, "windll", fake_windll, create=True),
                mock.patch.object(win_backend, "_lock_and_dismount_disk_volumes", return_value=[]),
            ):
                with self.assertRaises(InterruptedError):
                    win_backend._write_raw_windows_disk(
                        2,
                        0,
                        lambda: open(src, "rb"),
                        2 * 1024 * 1024,
                        lambda *_a, **_k: None,
                        "dd",
                        "test",
                        0.0,
                        100.0,
                        max_bytes=16 * 1024 * 1024,
                    )
            self.assertEqual(write_calls, [], "WriteFile must NOT be called after cancel requested!")

    def test_linux_uefi_copy_respects_cancel(self) -> None:
        """Counterexample R2-3: UEFI:NTFS copy loop must stop on cancel instead of copyfileobj."""
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "uefi.img"
            dst = Path(td) / "part"
            src.write_bytes(b"U" * (2 * 1024 * 1024))
            dst.write_bytes(b"")
            proc_control.get_global_registry().request_cancel()
            with self.assertRaises(InterruptedError):
                bootforge_engine._copy_file_with_cancel(src, dst)
            self.assertEqual(dst.stat().st_size, 0)

    @unittest.skipUnless(_HAS_GTK, "GTK4/gi non disponible")
    def test_gtk_busy_released_if_cancel_channel_or_mkstemp_raises(self) -> None:
        from bootforge_ui import backend as gtk_backend

        ctrl = gtk_backend.ActiveProcessController()
        with mock.patch("engine.proc_control.CancelChannel", side_effect=OSError("no tmp")):
            with self.assertRaises(OSError):
                ctrl.run_engine_job({"action": "flash_direct"}, True, lambda _e: None, lambda _ok, _rc: None)
        self.assertFalse(ctrl.is_busy(), "_busy stuck True after CancelChannel() raised!")

        done_ev = threading.Event()
        done_res: list[tuple[bool, int]] = []
        orig_mkstemp = gtk_backend.tempfile.mkstemp

        def fail_job_mkstemp(*args, **kwargs):
            if str(kwargs.get("prefix", "")).startswith("bootforge-job-"):
                raise OSError("mkstemp failed")
            return orig_mkstemp(*args, **kwargs)

        with (
            mock.patch.object(gtk_backend.tempfile, "mkstemp", side_effect=fail_job_mkstemp),
            mock.patch.object(gtk_backend.GLib, "idle_add", side_effect=lambda fn, *a: fn(*a) or False),
        ):
            ctrl.run_engine_job(
                {"action": "flash_direct"},
                True,
                lambda _e: None,
                lambda ok, rc: (done_res.append((ok, rc)), done_ev.set()),
            )
            self.assertTrue(done_ev.wait(timeout=3.0), "on_done was lost when mkstemp raised!")
        self.assertFalse(ctrl.is_busy(), "_busy stuck True after mkstemp raised!")
        self.assertEqual(done_res[0][0], False)

    @unittest.skipUnless(_HAS_PYQT6, "PyQt6 non disponible")
    def test_win_busy_released_if_cancel_channel_or_mkstemp_raises(self) -> None:
        from PyQt6.QtCore import Qt
        from bootforge_win import backend as win_ui_backend

        ctrl = win_ui_backend.WinTaskController()
        with mock.patch("engine.proc_control.CancelChannel", side_effect=OSError("no tmp")):
            with self.assertRaises(OSError):
                ctrl.run_engine_job({"action": "flash_direct"}, True)
        self.assertFalse(ctrl.is_busy(), "_busy stuck True after CancelChannel() raised on Windows!")

        done_ev = threading.Event()
        done_res: list[tuple[bool, int, str]] = []
        ctrl.job_done.connect(lambda ok, rc, msg: (done_res.append((ok, rc, msg)), done_ev.set()), Qt.ConnectionType.DirectConnection)
        orig_mkstemp = win_ui_backend.tempfile.mkstemp

        def fail_job_mkstemp(*args, **kwargs):
            if str(kwargs.get("prefix", "")).startswith("bootforge-job-"):
                raise OSError("mkstemp failed")
            return orig_mkstemp(*args, **kwargs)

        with mock.patch.object(win_ui_backend.tempfile, "mkstemp", side_effect=fail_job_mkstemp):
            ctrl.run_engine_job({"action": "flash_direct"}, True)
            self.assertTrue(done_ev.wait(timeout=3.0), "job_done was lost when mkstemp raised!")
        self.assertFalse(ctrl.is_busy())
        self.assertEqual(done_res[0][0], False)

    @unittest.skipUnless(_HAS_PYQT6, "PyQt6 non disponible")
    def test_win_uac_null_hprocess_returns_error_never_success(self) -> None:
        """Counterexample R2-3: ShellExecuteExW succeeding with NULL hProcess must NOT claim exit code 0."""
        import ctypes
        from bootforge_win import backend as win_ui_backend

        ctrl = win_ui_backend.WinTaskController()
        called = []

        class FakeShell32:
            def ShellExecuteExW(self, sei_ref):
                called.append("ShellExecuteExW")
                # Leave hProcess as None/0
                return 1

        fake_windll = mock.MagicMock()
        fake_windll.shell32 = FakeShell32()
        fake_windll.kernel32 = mock.MagicMock()

        with tempfile.TemporaryDirectory() as td:
            jf = os.path.join(td, "j.json")
            ef = os.path.join(td, "e.jsonl")
            Path(jf).write_text("{}", encoding="utf-8")
            with mock.patch.object(ctypes, "windll", fake_windll, create=True):
                rc, msg = ctrl._run_windows_uac_elevated(jf, ef, proc_control.CancelChannel())
        self.assertEqual(called, ["ShellExecuteExW"])
        self.assertNotEqual(rc, 0, "Null hProcess must NEVER report exit code 0!")
        self.assertTrue(msg, "Null hProcess must return a clear diagnostic message")

    @unittest.skipUnless(_HAS_PYQT6, "PyQt6 non disponible")
    def test_win_uac_cancel_exercises_fakes_and_signals_before_terminate(self) -> None:
        """Behavioral replacement for the empty R1 UAC test: exercises ShellExecuteExW and kernel32."""
        import ctypes
        import re
        from bootforge_win import backend as win_ui_backend

        ctrl = win_ui_backend.WinTaskController()
        ch = proc_control.CancelChannel()
        events: list[str] = []
        cancel_file_seen: list[str] = []
        cancel_val_at_terminate: list[bool] = []
        wait_calls = 0

        class FakeShell32:
            def ShellExecuteExW(self, sei_ref):
                obj = sei_ref._obj
                params = str(obj.lpParameters or "")
                m = re.search(r'--cancel-file "([^"]+)"', params)
                if m:
                    cancel_file_seen.append(m.group(1))
                obj.hProcess = 0x1234
                events.append("launched")
                return 1

        class FakeKernel32:
            def WaitForSingleObject(self, h, _ms):
                nonlocal wait_calls
                wait_calls += 1
                self.assert_h = h
                if wait_calls == 1:
                    events.append("wait1")
                    ctrl._cancel_flag.set()
                    return 258  # WAIT_TIMEOUT -> next loop signals cancel_channel
                if wait_calls == 2:
                    events.append("wait2")
                    return 258  # WAIT_TIMEOUT -> next loop exceeds 2.5s -> TerminateProcess
                return 0  # WAIT_OBJECT_0 after terminate

            def TerminateProcess(self, h, code):
                events.append(f"terminate:{code}")
                if cancel_file_seen:
                    cancel_val_at_terminate.append(
                        Path(cancel_file_seen[0]).read_bytes().startswith(b"1")
                    )
                return 1

            def GetExitCodeProcess(self, _h, out_ref):
                out_ref._obj.value = 143
                return 1

            def CloseHandle(self, _h):
                events.append("close")
                return 1

        fake_windll = mock.MagicMock()
        fake_windll.shell32 = FakeShell32()
        fake_windll.kernel32 = FakeKernel32()
        try:
            with tempfile.TemporaryDirectory() as td:
                jf = os.path.join(td, "j.json")
                ef = os.path.join(td, "e.jsonl")
                Path(jf).write_text("{}", encoding="utf-8")
                now = [0.0]

                def fake_mono():
                    now[0] += 3.0 if wait_calls >= 2 else 0.1
                    return now[0]

                with (
                    mock.patch.object(ctypes, "windll", fake_windll, create=True),
                    mock.patch("time.monotonic", side_effect=fake_mono),
                ):
                    rc, _msg = ctrl._run_windows_uac_elevated(jf, ef, ch)
            self.assertIn("launched", events)
            self.assertIn("terminate:143", events)
            self.assertEqual(cancel_val_at_terminate, [True], "Cancel file must be set BEFORE TerminateProcess!")
            self.assertEqual(rc, 143)
        finally:
            ch.cleanup()


if __name__ == "__main__":
    unittest.main()
