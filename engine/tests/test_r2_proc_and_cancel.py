"""Round 2 behavioral regression tests for R2-2 (process-group stop, deadlock-free signals, bounded communicate, reset)."""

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

from engine.proc_control import ProcessRegistry, popen_new_group_kwargs, terminate_process_tree

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.name == "posix", "Signaux POSIX (SIGTERM/SIGKILL/killpg) requis")
class R2ProcessGroupAndSignalTests(unittest.TestCase):
    def test_terminate_process_tree_stops_grandchild_even_when_leader_exits_on_sigterm(self) -> None:
        """Counterexample R2-2: leader dies immediately on SIGTERM, grandchild ignores SIGTERM and keeps writing."""
        with tempfile.TemporaryDirectory() as td:
            hb = Path(td) / "heartbeat.txt"
            gc_pid_file = Path(td) / "gc.pid"
            # Leader spawns grandchild that ignores SIGTERM and appends ticks every 0.05s.
            # Leader exits immediately on SIGTERM (default handler).
            gc_script = (
                "import pathlib, signal, time\n"
                "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                f"p = pathlib.Path({str(hb)!r})\n"
                "i = 0\n"
                "while True:\n"
                "    p.write_text(str(i))\n"
                "    i += 1\n"
                "    time.sleep(0.05)\n"
            )
            gc_file = Path(td) / "gc.py"
            gc_file.write_text(gc_script, encoding="utf-8")
            script = (
                "import pathlib, subprocess, sys, time\n"
                f"gc = subprocess.Popen([sys.executable, {str(gc_file)!r}])\n"
                f"pathlib.Path({str(gc_pid_file)!r}).write_text(str(gc.pid))\n"
                "print('READY', flush=True)\n"
                "time.sleep(30)\n"
            )
            proc = subprocess.Popen(
                [sys.executable, "-c", script],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                **popen_new_group_kwargs(),
            )
            try:
                assert proc.stdout is not None
                self.assertEqual(proc.stdout.readline().strip(), "READY")
                gc_pid = int(gc_pid_file.read_text().strip())
                # Wait for at least one tick
                deadline = time.monotonic() + 2.0
                while not hb.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(hb.exists(), "Grandchild heartbeat never started")

                confirmed = terminate_process_tree(proc, grace_sec=0.25, kill_wait_sec=2.0)
                self.assertTrue(confirmed, "terminate_process_tree must confirm whole group is stopped")
                val_after = hb.read_text().strip()
                time.sleep(0.25)
                val_later = hb.read_text().strip()
                self.assertEqual(
                    val_after,
                    val_later,
                    f"Grandchild kept writing after confirmed stop! ({val_after} -> {val_later})",
                )
                with self.assertRaises(ProcessLookupError):
                    os.kill(gc_pid, 0)
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                for s in (proc.stdout, proc.stderr):
                    if s:
                        s.close()

    def test_run_managed_does_not_hang_on_orphan_holding_pipe(self) -> None:
        """Counterexample R2-2: run_managed must return promptly even if grandchild inherits stdout and sleeps."""
        reg = ProcessRegistry()
        script = (
            "import signal, subprocess, sys, time\n"
            "gc = subprocess.Popen([sys.executable, '-c', 'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)'])\n"
            "print('DONE', flush=True)\n"
            "sys.exit(0)\n"
        )
        t0 = time.monotonic()
        res = reg.run_managed([sys.executable, "-c", script], capture_output=True, text=True, timeout=2.0)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 3.0, f"run_managed blocked on orphan pipe for {elapsed:.2f}s!")
        self.assertIn("DONE", res.stdout)

    def test_engine_sigterm_while_registry_lock_held_does_not_deadlock(self) -> None:
        """Counterexample R2-2: SIGTERM arriving while _PROC_REGISTRY._lock is held must NOT deadlock."""
        with tempfile.TemporaryDirectory() as td:
            ready = Path(td) / "ready"
            driver = (
                "import pathlib, signal, sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine import bootforge_engine\n"
                "signal.signal(signal.SIGTERM, bootforge_engine._handle_stop_signal)\n"
                "with bootforge_engine._PROC_REGISTRY._lock:\n"
                f"    pathlib.Path({str(ready)!r}).write_text('LOCKED')\n"
                "    time.sleep(10)\n"
            )
            p = subprocess.Popen([sys.executable, "-c", driver], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic() + 3.0
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(ready.exists())
                p.send_signal(signal.SIGTERM)
                rc = p.wait(timeout=3.0)
                self.assertNotEqual(rc, 0)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=2.0)
                self.fail("Engine deadlocked on SIGTERM while _PROC_REGISTRY._lock was held!")
            finally:
                for s in (p.stdout, p.stderr):
                    if s:
                        s.close()

    def test_registry_reset_refuses_to_clear_cancel_while_live_proc_exists(self) -> None:
        """Counterexample R2-2: reset() must NOT clear _cancelled while live processes remain registered."""
        reg = ProcessRegistry()
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **popen_new_group_kwargs(),
        )
        try:
            reg._procs.append(proc)
            reg.request_cancel()
            with self.assertRaises(RuntimeError):
                reg.reset()
            self.assertTrue(reg.is_cancelled(), "Cancel flag must remain set while live processes remain!")
        finally:
            terminate_process_tree(proc, grace_sec=0.2, kill_wait_sec=1.0)
            reg.unregister(proc)
            reg.reset()
            self.assertFalse(reg.is_cancelled())


if __name__ == "__main__":
    unittest.main()
