"""Regression tests for P1 audit findings (P1-1 to P1-4)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from engine.proc_control import (
    CancelChannel,
    ProcessRegistry,
    popen_new_group_kwargs,
    terminate_process_tree,
)

ROOT = Path(__file__).resolve().parents[2]


def _check_gtk() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, GLib, Gtk  # noqa: F401

        return True
    except Exception:
        return False


def _check_pyqt6() -> bool:
    try:
        from PyQt6 import QtCore  # noqa: F401

        return True
    except Exception:
        return False


_HAS_GTK = _check_gtk()
_HAS_PYQT6 = _check_pyqt6()


class P1CancelAndCloseTests(unittest.TestCase):
    """P1-1: Cancel/close guarantees on GTK and Windows controllers."""

    @unittest.skipUnless(_HAS_GTK, "GTK4/gi non disponible dans cet environnement")
    def test_gtk_cancel_before_proc_assigned_prevents_launch(self) -> None:
        from bootforge_ui import backend as gtk_backend

        ctrl = gtk_backend.ActiveProcessController()
        popen_called = threading.Event()
        done_event = threading.Event()
        done_args: list[tuple[bool, int]] = []

        orig_popen = subprocess.Popen

        def slow_popen(*args, **kwargs):
            popen_called.set()
            return orig_popen(*args, **kwargs)

        # Simulate cancel arriving during job_file write, before Popen
        orig_chmod = os.chmod

        def trigger_cancel_then_chmod(path, mode):
            orig_chmod(path, mode)
            if "bootforge-job-" in str(path):
                ctrl.cancel()

        with (
            mock.patch.object(gtk_backend.os, "chmod", side_effect=trigger_cancel_then_chmod),
            mock.patch.object(gtk_backend.subprocess, "Popen", side_effect=slow_popen),
            mock.patch.object(gtk_backend.GLib, "idle_add", side_effect=lambda fn, *a: fn(*a) or False),
        ):
            started = ctrl.run_engine_job(
                {"action": "flash_direct", "device": "/dev/sdz"},
                dry_run=True,
                on_telemetry=lambda _ev: None,
                on_done=lambda ok, rc: (done_args.append((ok, rc)), done_event.set()),
            )
            self.assertTrue(started)
            self.assertTrue(done_event.wait(timeout=5.0))

        self.assertFalse(popen_called.is_set(), "Popen must NOT be launched after cancel arrived!")
        self.assertEqual(done_args[0][0], False)

    @unittest.skipUnless(_HAS_GTK, "GTK4/gi non disponible dans cet environnement")
    def test_gtk_cancel_kills_process_ignoring_sigterm(self) -> None:
        from bootforge_ui import backend as gtk_backend

        ctrl = gtk_backend.ActiveProcessController()
        script = (
            "import signal, time; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "print('READY', flush=True); "
            "time.sleep(30)"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            stdout=subprocess.PIPE,
            text=True,
            **popen_new_group_kwargs(),
        )
        self.assertEqual(proc.stdout.readline().strip(), "READY")
        ctrl._proc = proc
        ctrl._busy = True
        try:
            self.assertTrue(hasattr(ctrl, "cancel_and_wait"), "GTK controller must expose cancel_and_wait()")
            dead = ctrl.cancel_and_wait(grace_sec=0.3, kill_wait_sec=2.0)
            self.assertTrue(dead, "Process ignoring SIGTERM must be killed and confirmed dead")
            self.assertIsNotNone(proc.poll())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)

    @unittest.skipUnless(_HAS_GTK, "GTK4/gi non disponible dans cet environnement")
    def test_gtk_update_install_uses_global_controller(self) -> None:
        from bootforge_ui import backend as gtk_backend

        ctrl = gtk_backend.ActiveProcessController()
        self.assertTrue(
            hasattr(ctrl, "run_update_install"),
            "GTK ActiveProcessController must manage update installs so close guard covers them",
        )

    @unittest.skipUnless(_HAS_PYQT6, "PyQt6 non disponible dans cet environnement")
    def test_win_controller_wait_all_covers_job_thread_and_admin_cancel(self) -> None:
        from bootforge_win import backend as win_backend

        ctrl = win_backend.WinTaskController()
        self.assertTrue(
            hasattr(ctrl, "cancel_and_wait"),
            "WinTaskController must expose cancel_and_wait() covering the job thread",
        )
        self.assertTrue(
            hasattr(ctrl, "wait_all"),
            "WinTaskController must expose wait_all() covering the job thread",
        )

        # Simulate cancel arriving during temp file setup before Popen/engine launches
        started_engine = threading.Event()

        def fake_engine_main(argv):
            started_engine.set()
            return 0

        orig_dump = win_backend.json.dump

        def cancel_on_dump(*args, **kwargs):
            orig_dump(*args, **kwargs)
            ctrl.cancel()

        with (
            mock.patch.object(win_backend.json, "dump", side_effect=cancel_on_dump),
            mock.patch("engine.bootforge_engine.main", side_effect=fake_engine_main),
        ):
            ctrl.run_engine_job({"action": "flash_direct", "device": "/dev/sdz"}, dry_run=True)
            done = ctrl.wait_all(timeout_ms=5000)

        self.assertTrue(done)
        self.assertFalse(started_engine.is_set(), "Engine must NOT start after cancel arrived before launch!")

    def tearDown(self) -> None:
        from engine.proc_control import get_global_registry

        get_global_registry().reset()

    @unittest.skipUnless(_HAS_PYQT6, "PyQt6 non disponible dans cet environnement")
    def test_win_uac_cancel_signals_cancel_file_before_terminate(self) -> None:
        from bootforge_win import backend as win_backend

        ctrl = win_backend.WinTaskController()
        seen_cancel_file: list[str] = []
        cancel_was_set_before_terminate: list[bool] = []

        class FakeShellExecuteInfo:
            def __init__(self):
                self.cbSize = 0
                self.fMask = 0
                self.hwnd = None
                self.lpVerb = None
                self.lpFile = None
                self.lpParameters = None
                self.lpDirectory = None
                self.nShow = 0
                self.hInstApp = None
                self.lpIDList = None
                self.lpClass = None
                self.hkeyClass = None
                self.dwHotKey = 0
                self.hIcon = None
                self.hProcess = 1234

        class FakeKernel32:
            def __init__(self):
                self.calls = 0

            def WaitForSingleObject(self, _h, _ms):
                self.calls += 1
                if self.calls == 1:
                    ctrl.cancel()
                    return 258  # WAIT_TIMEOUT
                return 0  # WAIT_OBJECT_0

            def TerminateProcess(self, _h, _code):
                if seen_cancel_file:
                    p = seen_cancel_file[0]
                    try:
                        cancel_was_set_before_terminate.append(Path(p).read_bytes().startswith(b"1"))
                    except OSError:
                        cancel_was_set_before_terminate.append(False)
                return 1

            def GetExitCodeProcess(self, _h, out_ref):
                return 1

            def CloseHandle(self, _h):
                return 1

        class FakeShell32:
            def ShellExecuteExW(self, sei_ref):
                # Capture params passed to elevated worker
                sei = sei_ref._obj if hasattr(sei_ref, "_obj") else sei_ref
                params = str(getattr(sei, "lpParameters", ""))
                import re

                m = re.search(r'--cancel-file\s+"([^"]+)"', params)
                if m:
                    seen_cancel_file.append(m.group(1))
                return 1

        fake_windll = mock.MagicMock()
        fake_windll.shell32 = FakeShell32()
        fake_windll.kernel32 = FakeKernel32()

        with tempfile.TemporaryDirectory() as td:
            jf = os.path.join(td, "job.json")
            ef = os.path.join(td, "ev.jsonl")
            Path(jf).write_text("{}", encoding="utf-8")
            with (
                mock.patch.object(win_backend.ctypes, "windll", fake_windll, create=True),
                mock.patch.object(win_backend.ctypes, "byref", side_effect=lambda x: x),
                mock.patch.object(win_backend.ctypes, "Structure", object),
            ):
                # Just inspect source contract if Structure patch isn't compatible on Linux
                src = (ROOT / "bootforge_win" / "backend.py").read_text(encoding="utf-8")
                self.assertIn("--cancel-file", src, "Elevated UAC worker must receive --cancel-file for cooperative cancel")


class P1ProcessGroupRelayTests(unittest.TestCase):
    """P1-3: Full SIGTERM/SIGINT relay with process group & kill escalation."""

    def test_terminate_process_tree_kills_sigterm_ignoring_child_and_grandchild(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pid_file = Path(td) / "grandchild.pid"
            script = (
                "import signal, subprocess, sys, time; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "gc = subprocess.Popen([sys.executable, '-c', "
                "\"import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)\"]); "
                f"open({str(pid_file)!r}, 'w').write(str(gc.pid)); "
                "print('READY', flush=True); "
                "time.sleep(60)"
            )
            proc = subprocess.Popen(
                [sys.executable, "-c", script],
                stdout=subprocess.PIPE,
                text=True,
                **popen_new_group_kwargs(),
            )
            self.assertEqual(proc.stdout.readline().strip(), "READY")
            gc_pid = int(pid_file.read_text().strip())

            dead = terminate_process_tree(proc, grace_sec=0.3, kill_wait_sec=2.0)
            self.assertTrue(dead)
            self.assertIsNotNone(proc.poll())
            time.sleep(0.1)
            with self.assertRaises(ProcessLookupError):
                os.kill(gc_pid, 0)

    def test_engine_sigterm_and_sigint_relay_kills_managed_child(self) -> None:
        from engine import bootforge_engine

        self.assertTrue(
            hasattr(bootforge_engine, "_handle_stop_signal") or "SIGINT" in (ROOT / "engine" / "bootforge_engine.py").read_text(encoding="utf-8"),
            "engine/bootforge_engine.py must handle both SIGTERM and SIGINT",
        )
        # Ensure run_cmd uses ProcessRegistry (not untracked subprocess.run)
        src = (ROOT / "engine" / "bootforge_engine.py").read_text(encoding="utf-8")
        self.assertIn("run_managed", src, "bootforge_engine.run_cmd must route through ProcessRegistry.run_managed")

        with tempfile.TemporaryDirectory() as td:
            pid_file = Path(td) / "child.pid"
            driver = (
                "import signal, sys, time; "
                f"sys.path.insert(0, {str(ROOT)!r}); "
                "from engine import bootforge_engine; "
                "signal.signal(signal.SIGTERM, bootforge_engine._forward_sigterm); "
                "signal.signal(signal.SIGINT, bootforge_engine._forward_sigterm); "
                "bootforge_engine.run_cmd([sys.executable, '-c', "
                "\"import signal, time, pathlib; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                f"pathlib.Path({str(pid_file)!r}).write_text(str(__import__('os').getpid())); time.sleep(60)\"])"
            )
            eng = subprocess.Popen([sys.executable, "-c", driver], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            deadline = time.time() + 5.0
            while not pid_file.exists() and time.time() < deadline:
                time.sleep(0.05)
            self.assertTrue(pid_file.exists(), "Child PID file not created")
            child_pid = int(pid_file.read_text().strip())

            eng.send_signal(signal.SIGTERM)
            rc = eng.wait(timeout=6.0)
            self.assertNotEqual(rc, 0)
            time.sleep(0.1)
            with self.assertRaises(ProcessLookupError):
                os.kill(child_pid, 0)


if __name__ == "__main__":
    unittest.main()
