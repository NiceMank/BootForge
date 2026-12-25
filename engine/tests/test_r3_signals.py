"""Round 3 behavioral regression tests for R3-1 (signal under lock, SIGINT, double signal, run_managed, unregistered child)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _write_heartbeat_scripts(td: str) -> tuple[Path, Path, Path]:
    """Create (hb_file, gc_pid_file, leader_script) where leader spawns a SIGTERM/SIGINT-ignoring grandchild."""
    hb = Path(td) / "heartbeat.txt"
    gc_pid_file = Path(td) / "gc.pid"
    gc_script = Path(td) / "gc.py"
    gc_script.write_text(
        "import pathlib, signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        f"p = pathlib.Path({str(hb)!r})\n"
        "i = 0\n"
        "while True:\n"
        "    p.write_text(str(i), encoding='utf-8')\n"
        "    i += 1\n"
        "    time.sleep(0.04)\n",
        encoding="utf-8",
    )
    leader_script = Path(td) / "leader.py"
    leader_script.write_text(
        "import pathlib, signal, subprocess, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        f"gc = subprocess.Popen([sys.executable, {str(gc_script)!r}])\n"
        f"pathlib.Path({str(gc_pid_file)!r}).write_text(str(gc.pid), encoding='utf-8')\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    return hb, gc_pid_file, leader_script


def _wait_file(path: Path, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and path.read_text(encoding="utf-8").strip():
            return True
        time.sleep(0.02)
    return False


@unittest.skipUnless(os.name == "posix", "Signaux POSIX SIGTERM/SIGINT requis")
class R3SignalCleanupTests(unittest.TestCase):
    def _assert_stopped_and_no_heartbeat(
        self,
        proc: subprocess.Popen[str],
        hb: Path,
        gc_pid: int,
        timeout: float = 6.0,
    ) -> None:
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)
            self.fail("Engine process deadlocked / failed to exit after signal!")
        self.assertNotEqual(rc, 0, f"Expected non-zero exit code after signal, got {rc}")
        val_after = hb.read_text(encoding="utf-8").strip()
        time.sleep(0.25)
        val_later = hb.read_text(encoding="utf-8").strip()
        try:
            os.kill(gc_pid, 0)
            alive = True
        except ProcessLookupError:
            alive = False
        finally:
            try:
                os.kill(gc_pid, signal.SIGKILL)
            except OSError:
                pass
        self.assertEqual(
            val_after,
            val_later,
            f"Grandchild kept writing after engine exit! heartbeat {val_after} -> {val_later}",
        )
        self.assertFalse(alive, f"Grandchild pid {gc_pid} survived engine exit!")

    def _run_lock_held_signal_test(self, sig: int) -> None:
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_heartbeat_scripts(td)
            ready = Path(td) / "ready"
            driver = (
                "import pathlib, signal, subprocess, sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine import bootforge_engine\n"
                "from engine.proc_control import popen_new_group_kwargs\n"
                "bootforge_engine._ensure_stop_reaper()\n"
                "signal.signal(signal.SIGTERM, bootforge_engine._handle_stop_signal)\n"
                "signal.signal(signal.SIGINT, bootforge_engine._handle_stop_signal)\n"
                f"child = subprocess.Popen([sys.executable, {str(leader_script)!r}], **popen_new_group_kwargs())\n"
                "bootforge_engine._PROC_REGISTRY.register(child)\n"
                "with bootforge_engine._PROC_REGISTRY._lock:\n"
                f"    pathlib.Path({str(ready)!r}).write_text('LOCKED', encoding='utf-8')\n"
                "    time.sleep(20)\n"
            )
            p = subprocess.Popen(
                [sys.executable, "-c", driver],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                self.assertTrue(_wait_file(ready), "Driver did not acquire lock in time")
                self.assertTrue(_wait_file(gc_pid_file), "Grandchild pid not written")
                self.assertTrue(_wait_file(hb), "Grandchild heartbeat not started")
                gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                p.send_signal(sig)
                self._assert_stopped_and_no_heartbeat(p, hb, gc_pid)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=2.0)
                for s in (p.stdout, p.stderr):
                    if s:
                        s.close()

    def test_sigterm_while_registry_lock_held_stops_grandchild_heartbeat(self) -> None:
        """Counterexample R3-1: SIGTERM while _PROC_REGISTRY._lock is held must stop grandchild."""
        self._run_lock_held_signal_test(signal.SIGTERM)

    def test_sigint_while_registry_lock_held_stops_grandchild_heartbeat(self) -> None:
        """Variant R3-1: SIGINT while _PROC_REGISTRY._lock is held must stop grandchild."""
        self._run_lock_held_signal_test(signal.SIGINT)

    def test_double_sigterm_during_cleanup_still_kills_grandchild(self) -> None:
        """Variant R3-1: second SIGTERM during grace period must NOT abort child cleanup."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_heartbeat_scripts(td)
            ready = Path(td) / "ready"
            driver = (
                "import pathlib, signal, subprocess, sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine import bootforge_engine\n"
                "from engine.proc_control import popen_new_group_kwargs\n"
                "bootforge_engine._ensure_stop_reaper()\n"
                "signal.signal(signal.SIGTERM, bootforge_engine._handle_stop_signal)\n"
                f"child = subprocess.Popen([sys.executable, {str(leader_script)!r}], **popen_new_group_kwargs())\n"
                "bootforge_engine._PROC_REGISTRY.register(child)\n"
                f"pathlib.Path({str(ready)!r}).write_text('READY', encoding='utf-8')\n"
                "time.sleep(20)\n"
            )
            p = subprocess.Popen(
                [sys.executable, "-c", driver],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                self.assertTrue(_wait_file(ready))
                self.assertTrue(_wait_file(gc_pid_file))
                self.assertTrue(_wait_file(hb))
                gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                p.send_signal(signal.SIGTERM)
                time.sleep(0.15)
                if p.poll() is None:
                    p.send_signal(signal.SIGTERM)
                self._assert_stopped_and_no_heartbeat(p, hb, gc_pid)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=2.0)
                for s in (p.stdout, p.stderr):
                    if s:
                        s.close()

    def test_double_sigterm_during_run_managed_stops_grandchild_heartbeat(self) -> None:
        """Variant R3-1: double SIGTERM while inside run_managed must stop child and grandchild."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_heartbeat_scripts(td)
            driver = (
                "import signal, sys\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine import bootforge_engine\n"
                "signal.signal(signal.SIGTERM, bootforge_engine._handle_stop_signal)\n"
                f"bootforge_engine._PROC_REGISTRY.run_managed([sys.executable, {str(leader_script)!r}])\n"
            )
            p = subprocess.Popen(
                [sys.executable, "-c", driver],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                self.assertTrue(_wait_file(gc_pid_file))
                self.assertTrue(_wait_file(hb))
                gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                p.send_signal(signal.SIGTERM)
                time.sleep(0.15)
                if p.poll() is None:
                    p.send_signal(signal.SIGTERM)
                self._assert_stopped_and_no_heartbeat(p, hb, gc_pid)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=2.0)
                for s in (p.stdout, p.stderr):
                    if s:
                        s.close()

    def test_sigterm_while_bg_thread_holds_lock_stops_grandchild(self) -> None:
        """Variant R3-1: SIGTERM when a background thread holds _PROC_REGISTRY._lock must neither deadlock nor leak."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_heartbeat_scripts(td)
            ready = Path(td) / "ready"
            driver = (
                "import pathlib, signal, subprocess, sys, threading, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine import bootforge_engine\n"
                "from engine.proc_control import popen_new_group_kwargs\n"
                "signal.signal(signal.SIGTERM, bootforge_engine._handle_stop_signal)\n"
                f"child = subprocess.Popen([sys.executable, {str(leader_script)!r}], **popen_new_group_kwargs())\n"
                "bootforge_engine._PROC_REGISTRY.register(child)\n"
                "def _hold():\n"
                "    with bootforge_engine._PROC_REGISTRY._lock:\n"
                f"        pathlib.Path({str(ready)!r}).write_text('BG_LOCKED', encoding='utf-8')\n"
                "        time.sleep(20)\n"
                "threading.Thread(target=_hold, daemon=True).start()\n"
                "time.sleep(20)\n"
            )
            p = subprocess.Popen(
                [sys.executable, "-c", driver],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                self.assertTrue(_wait_file(ready))
                self.assertTrue(_wait_file(gc_pid_file))
                self.assertTrue(_wait_file(hb))
                gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                p.send_signal(signal.SIGTERM)
                self._assert_stopped_and_no_heartbeat(p, hb, gc_pid)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=2.0)
                for s in (p.stdout, p.stderr):
                    if s:
                        s.close()

    def test_sigterm_while_waiting_unregistered_child_stops_grandchild(self) -> None:
        """Variant R3-1: SIGTERM while waiting on an unregistered subprocess must still stop it."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_heartbeat_scripts(td)
            driver = (
                "import signal, subprocess, sys\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine import bootforge_engine\n"
                "signal.signal(signal.SIGTERM, bootforge_engine._handle_stop_signal)\n"
                f"c = subprocess.Popen([sys.executable, {str(leader_script)!r}])\n"
                "c.wait()\n"
            )
            p = subprocess.Popen(
                [sys.executable, "-c", driver],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                self.assertTrue(_wait_file(gc_pid_file))
                self.assertTrue(_wait_file(hb))
                gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                p.send_signal(signal.SIGTERM)
                self._assert_stopped_and_no_heartbeat(p, hb, gc_pid)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=2.0)
                for s in (p.stdout, p.stderr):
                    if s:
                        s.close()


if __name__ == "__main__":
    unittest.main()
