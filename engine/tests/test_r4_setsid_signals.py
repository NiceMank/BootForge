"""Round 4 behavioral regression tests for R4-1 (setsid grandchild, SIGTERM-ignoring setsid, double-fork, signal during scan)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from engine.tests._guards import is_posix

ROOT = Path(__file__).resolve().parents[2]


def _wait_file(path: Path, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and path.read_text(encoding="utf-8").strip():
            return True
        time.sleep(0.02)
    return False


def _write_setsid_scripts(td: str, *, ignore_sigterm: bool = False) -> tuple[Path, Path, Path]:
    """Leader (exits quickly on SIGTERM) spawns a setsid grandchild writing a heartbeat file."""
    hb = Path(td) / "heartbeat.txt"
    gc_pid_file = Path(td) / "gc.pid"
    gc_script = Path(td) / "gc_setsid.py"
    ign = (
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        if ignore_sigterm
        else ""
    )
    gc_script.write_text(
        "import os, pathlib, signal, time\n"
        "os.setsid()\n"
        + ign
        + f"pathlib.Path({str(gc_pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
        + f"p = pathlib.Path({str(hb)!r})\n"
        + "i = 0\n"
        + "while True:\n"
        + "    p.write_text(str(i), encoding='utf-8')\n"
        + "    i += 1\n"
        + "    time.sleep(0.04)\n",
        encoding="utf-8",
    )
    leader_script = Path(td) / "leader.py"
    leader_script.write_text(
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, {str(gc_script)!r}])\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    return hb, gc_pid_file, leader_script


def _write_double_fork_scripts(td: str) -> tuple[Path, Path, Path]:
    """Leader spawns an intermediate child that forks a setsid daemon and immediately exits."""
    hb = Path(td) / "df_heartbeat.txt"
    gc_pid_file = Path(td) / "df_gc.pid"
    daemon_script = Path(td) / "daemon.py"
    daemon_script.write_text(
        "import os, pathlib, signal, time\n"
        "os.setsid()\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"pathlib.Path({str(gc_pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
        f"p = pathlib.Path({str(hb)!r})\n"
        "i = 0\n"
        "while True:\n"
        "    p.write_text(str(i), encoding='utf-8')\n"
        "    i += 1\n"
        "    time.sleep(0.04)\n",
        encoding="utf-8",
    )
    mid_script = Path(td) / "mid.py"
    mid_script.write_text(
        "import subprocess, sys\n"
        f"subprocess.Popen([sys.executable, {str(daemon_script)!r}])\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    leader_script = Path(td) / "leader_df.py"
    leader_script.write_text(
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, {str(mid_script)!r}])\n"
        "p.wait()\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    return hb, gc_pid_file, leader_script


@unittest.skipUnless(is_posix() and os.path.isdir("/proc"), "POSIX + /proc requis")
class R4SetsidSignalTests(unittest.TestCase):
    def _assert_dead_and_no_heartbeat(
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
            try:
                os.kill(gc_pid, signal.SIGKILL)
            except OSError:
                pass
            self.fail("Engine process deadlocked after signal!")
        self.assertNotEqual(rc, 0)
        val_after = hb.read_text(encoding="utf-8").strip()
        time.sleep(0.28)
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
            f"Grandchild kept writing after stop! heartbeat {val_after} -> {val_later}",
        )
        self.assertFalse(alive, f"Grandchild pid {gc_pid} survived stop!")

    def _run_engine_signal_case(self, td: str, leader_script: Path, hb: Path, gc_pid_file: Path) -> None:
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
            self.assertTrue(_wait_file(ready), "Driver not ready")
            self.assertTrue(_wait_file(gc_pid_file), "Grandchild pid not written")
            self.assertTrue(_wait_file(hb), "Heartbeat not started")
            gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
            p.send_signal(signal.SIGTERM)
            self._assert_dead_and_no_heartbeat(p, hb, gc_pid)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=2.0)
            if gc_pid_file.exists():
                try:
                    os.kill(int(gc_pid_file.read_text(encoding="utf-8").strip()), signal.SIGKILL)
                except (OSError, ValueError):
                    pass
            for s in (p.stdout, p.stderr):
                if s:
                    s.close()

    def test_setsid_grandchild_stopped_on_sigterm(self) -> None:
        """Counterexample R4-1: setsid grandchild of registered child must NOT survive SIGTERM."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_setsid_scripts(td, ignore_sigterm=False)
            self._run_engine_signal_case(td, leader_script, hb, gc_pid_file)

    def test_setsid_grandchild_ignoring_sigterm_stopped_on_sigterm(self) -> None:
        """Variant R4-1: setsid grandchild ignoring SIGTERM must be escalated to SIGKILL and stopped."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_setsid_scripts(td, ignore_sigterm=True)
            self._run_engine_signal_case(td, leader_script, hb, gc_pid_file)

    def test_setsid_grandchild_stopped_by_terminate_all_without_subreaper(self) -> None:
        """Variant R4-1: ProcessRegistry.terminate_all() captures descendants BEFORE killing leader even without subreaper."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_setsid_scripts(td, ignore_sigterm=True)
            driver = (
                "import pathlib, subprocess, sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine.proc_control import ProcessRegistry, popen_new_group_kwargs\n"
                "reg = ProcessRegistry()\n"
                f"child = subprocess.Popen([sys.executable, {str(leader_script)!r}], **popen_new_group_kwargs())\n"
                "reg.register(child)\n"
                f"hb = pathlib.Path({str(hb)!r})\n"
                "deadline = time.monotonic() + 4.0\n"
                "while time.monotonic() < deadline and not (hb.exists() and hb.read_text().strip()):\n"
                "    time.sleep(0.02)\n"
                "ok = reg.terminate_all(grace_sec=0.3, kill_wait_sec=1.5)\n"
                "sys.exit(0 if ok else 2)\n"
            )
            p = subprocess.Popen(
                [sys.executable, "-c", driver],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                rc = p.wait(timeout=8.0)
                self.assertTrue(gc_pid_file.exists(), "Grandchild never started")
                gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                val_after = hb.read_text(encoding="utf-8").strip()
                time.sleep(0.28)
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
                self.assertEqual(rc, 0, f"terminate_all returned rc={rc}")
                self.assertEqual(val_after, val_later, f"setsid grandchild kept writing: {val_after} -> {val_later}")
                self.assertFalse(alive, f"setsid grandchild pid {gc_pid} survived terminate_all()")
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=2.0)
                for s in (p.stdout, p.stderr):
                    if s:
                        s.close()

    def test_double_fork_daemon_stopped_on_sigterm(self) -> None:
        """Variant R4-1: double-fork daemon (intermediate parent already exited) stopped on Linux via PR_SET_CHILD_SUBREAPER."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_double_fork_scripts(td)
            self._run_engine_signal_case(td, leader_script, hb, gc_pid_file)

    def test_second_signal_during_descendant_scan_still_kills_setsid_grandchild(self) -> None:
        """Variant R4-1: second SIGTERM arriving mid-/proc scan must NOT abort killing setsid grandchild."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_setsid_scripts(td, ignore_sigterm=True)
            ready = Path(td) / "ready"
            scanning = Path(td) / "scanning"
            driver = (
                "import pathlib, signal, subprocess, sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine import bootforge_engine, proc_control\n"
                "from engine.proc_control import popen_new_group_kwargs\n"
                "_orig_scan = proc_control._list_linux_descendants\n"
                "_first = [True]\n"
                "def _slow_scan(root_pid):\n"
                "    if _first[0]:\n"
                "        _first[0] = False\n"
                f"        pathlib.Path({str(scanning)!r}).write_text('SCANNING', encoding='utf-8')\n"
                "        time.sleep(0.35)\n"
                "    return _orig_scan(root_pid)\n"
                "proc_control._list_linux_descendants = _slow_scan\n"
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
                self.assertTrue(_wait_file(scanning, timeout=3.0), "Descendant scan was not reached")
                if p.poll() is None:
                    p.send_signal(signal.SIGTERM)
                self._assert_dead_and_no_heartbeat(p, hb, gc_pid)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=2.0)
                if gc_pid_file.exists():
                    try:
                        os.kill(int(gc_pid_file.read_text(encoding="utf-8").strip()), signal.SIGKILL)
                    except (OSError, ValueError):
                        pass
                for s in (p.stdout, p.stderr):
                    if s:
                        s.close()


if __name__ == "__main__":
    unittest.main()
