"""Round 5 behavioral regression tests for R5-1 (dead leader + setsid orphan on cancel/terminate_all/terminate_process_tree) and R5-2 (usb_backup_img identity revalidation)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, proc_control, win_backend
from engine.disk_utils import BlockDeviceInfo, SafetyViolationError, build_device_identity
from engine.tests._guards import is_posix

ROOT = Path(__file__).resolve().parents[2]


def _wait_file(path: Path, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and path.read_text(encoding="utf-8").strip():
            return True
        time.sleep(0.02)
    return False


def _write_dead_leader_setsid_scripts(td: str, *, ignore_sigterm: bool = True, double_fork: bool = False) -> tuple[Path, Path, Path]:
    """Create a leader that spawns a setsid (or double-fork) heartbeat worker and IMMEDIATELY exits."""
    hb = Path(td) / "hb.txt"
    gc_pid_file = Path(td) / "gc.pid"
    gc_script = Path(td) / "gc.py"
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
    if double_fork:
        mid_script = Path(td) / "mid.py"
        mid_script.write_text(
            "import subprocess, sys\n"
            f"subprocess.Popen([sys.executable, {str(gc_script)!r}], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            "sys.exit(0)\n",
            encoding="utf-8",
        )
        leader_script = Path(td) / "leader_dead_df.py"
        leader_script.write_text(
            "import subprocess, sys\n"
            f"p = subprocess.Popen([sys.executable, {str(mid_script)!r}], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            "p.wait()\n"
            "sys.exit(0)\n",
            encoding="utf-8",
        )
    else:
        leader_script = Path(td) / "leader_dead.py"
        leader_script.write_text(
            "import subprocess, sys\n"
            f"subprocess.Popen([sys.executable, {str(gc_script)!r}], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            "sys.exit(0)\n",
            encoding="utf-8",
        )
    return hb, gc_pid_file, leader_script


def _make_dev(path: str, serial: str, size: int = 8 * 1024**3) -> BlockDeviceInfo:
    return BlockDeviceInfo(
        name=Path(path).name,
        path=path,
        size_bytes=size,
        model="SanDisk Ultra",
        vendor="SanDisk",
        serial=serial,
        transport="usb",
        removable=True,
        read_only=False,
        hotplug=True,
        pttype="gpt",
        usb_speed_mbps=5000,
        vid_pid="0781:5581",
        is_system_disk=False,
        system_reasons=[],
        ventoy_detected=False,
        partitions=[],
    )


@unittest.skipUnless(is_posix() and os.path.isdir("/proc"), "Linux POSIX + /proc requis")
class R5DeadLeaderCancelTests(unittest.TestCase):
    def _run_driver_and_check_gc_dead(self, driver: str, hb: Path, gc_pid_file: Path, timeout: float = 8.0) -> None:
        p = subprocess.Popen(
            [sys.executable, "-c", driver],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            rc = p.wait(timeout=timeout)
            out = p.stdout.read() if p.stdout else ""
            err = p.stderr.read() if p.stderr else ""
            self.assertTrue(gc_pid_file.exists(), f"Grandchild never started! rc={rc} out={out!r} err={err!r}")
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
            self.assertEqual(rc, 0, f"Driver returned rc={rc} out={out!r} err={err!r}")
            self.assertEqual(
                val_after,
                val_later,
                f"Dead-leader setsid grandchild kept writing after cancel! heartbeat {val_after} -> {val_later}",
            )
            self.assertFalse(alive, f"Dead-leader setsid grandchild pid {gc_pid} survived cancel!")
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

    def test_dead_leader_setsid_grandchild_stopped_on_terminate_all(self) -> None:
        """Counterexample R5-1: registered leader already dead -> terminate_all() must kill reparented setsid grandchild."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_dead_leader_setsid_scripts(td, ignore_sigterm=True)
            driver = (
                "import pathlib, subprocess, sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine.proc_control import ProcessRegistry, enable_linux_child_subreaper, popen_new_group_kwargs\n"
                "enable_linux_child_subreaper()\n"
                "reg = ProcessRegistry()\n"
                f"child = subprocess.Popen([sys.executable, {str(leader_script)!r}], **popen_new_group_kwargs())\n"
                "reg.register(child)\n"
                "child.wait(timeout=4.0)\n"
                f"hb = pathlib.Path({str(hb)!r})\n"
                "deadline = time.monotonic() + 4.0\n"
                "while time.monotonic() < deadline and not (hb.exists() and hb.read_text().strip()):\n"
                "    time.sleep(0.02)\n"
                "ok = reg.terminate_all(grace_sec=0.3, kill_wait_sec=1.5)\n"
                "sys.exit(0 if ok else 2)\n"
            )
            self._run_driver_and_check_gc_dead(driver, hb, gc_pid_file)

    def test_dead_leader_plus_alive_childless_leader_stops_setsid_grandchild(self) -> None:
        """Variant R5-1: dead leader + another live leader with NO children -> terminate_all() must still stop reparented setsid grandchild."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_dead_leader_setsid_scripts(td, ignore_sigterm=True)
            driver = (
                "import pathlib, subprocess, sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine.proc_control import ProcessRegistry, enable_linux_child_subreaper, popen_new_group_kwargs\n"
                "enable_linux_child_subreaper()\n"
                "reg = ProcessRegistry()\n"
                f"dead_child = subprocess.Popen([sys.executable, {str(leader_script)!r}], **popen_new_group_kwargs())\n"
                "reg.register(dead_child)\n"
                "dead_child.wait(timeout=4.0)\n"
                "alive_child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], **popen_new_group_kwargs())\n"
                "reg.register(alive_child)\n"
                f"hb = pathlib.Path({str(hb)!r})\n"
                "deadline = time.monotonic() + 4.0\n"
                "while time.monotonic() < deadline and not (hb.exists() and hb.read_text().strip()):\n"
                "    time.sleep(0.02)\n"
                "ok = reg.terminate_all(grace_sec=0.3, kill_wait_sec=1.5)\n"
                "sys.exit(0 if (ok and alive_child.poll() is not None) else 2)\n"
            )
            self._run_driver_and_check_gc_dead(driver, hb, gc_pid_file)

    def test_dead_leader_double_fork_stopped_via_engine_cancel_file_watcher(self) -> None:
        """Variant R5-1: engine cancel-file watcher path stops double-fork daemon whose leader already exited."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_dead_leader_setsid_scripts(td, ignore_sigterm=True, double_fork=True)
            driver = (
                "import pathlib, subprocess, sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine import bootforge_engine\n"
                "from engine.proc_control import CancelChannel, popen_new_group_kwargs\n"
                "ch = CancelChannel()\n"
                "try:\n"
                "    th = bootforge_engine._start_cancel_watcher(ch.path)\n"
                f"    child = subprocess.Popen([sys.executable, {str(leader_script)!r}], **popen_new_group_kwargs())\n"
                "    bootforge_engine._PROC_REGISTRY.register(child)\n"
                "    child.wait(timeout=4.0)\n"
                f"    hb = pathlib.Path({str(hb)!r})\n"
                "    deadline = time.monotonic() + 4.0\n"
                "    while time.monotonic() < deadline and not (hb.exists() and hb.read_text().strip()):\n"
                "        time.sleep(0.02)\n"
                "    ch.signal_cancel()\n"
                "    assert th is not None\n"
                "    th.join(timeout=6.0)\n"
                "    sys.exit(0 if not th.is_alive() else 3)\n"
                "finally:\n"
                "    ch.cleanup()\n"
            )
            self._run_driver_and_check_gc_dead(driver, hb, gc_pid_file)

    def test_terminate_process_tree_stops_setsid_grandchild_when_leader_already_dead(self) -> None:
        """Variant R5-1: terminate_process_tree() on an already-dead leader must still kill reparented setsid grandchild."""
        with tempfile.TemporaryDirectory() as td:
            hb, gc_pid_file, leader_script = _write_dead_leader_setsid_scripts(td, ignore_sigterm=True)
            driver = (
                "import pathlib, subprocess, sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from engine.proc_control import enable_linux_child_subreaper, popen_new_group_kwargs, terminate_process_tree\n"
                "enable_linux_child_subreaper()\n"
                f"child = subprocess.Popen([sys.executable, {str(leader_script)!r}], **popen_new_group_kwargs())\n"
                "child.wait(timeout=4.0)\n"
                f"hb = pathlib.Path({str(hb)!r})\n"
                "deadline = time.monotonic() + 4.0\n"
                "while time.monotonic() < deadline and not (hb.exists() and hb.read_text().strip()):\n"
                "    time.sleep(0.02)\n"
                "ok = terminate_process_tree(child, grace_sec=0.3, kill_wait_sec=1.5)\n"
                "sys.exit(0 if ok else 2)\n"
            )
            self._run_driver_and_check_gc_dead(driver, hb, gc_pid_file)

    def test_terminate_all_returns_false_honestly_if_untracked_descendants_survive(self) -> None:
        """Counterexample R5-1: terminate_all() must return False when untracked descendants cannot be confirmed dead."""
        reg = proc_control.ProcessRegistry()
        with mock.patch.object(proc_control, "terminate_untracked_descendants", return_value=False) as m_untracked:
            ok = reg.terminate_all(grace_sec=0.1, kill_wait_sec=0.2)
        m_untracked.assert_called_once()
        self.assertFalse(ok, "terminate_all() returned True despite surviving untracked descendants!")


class R5BackupIdentityRevalidationTests(unittest.TestCase):
    def test_linux_usb_backup_img_swap_during_unmount_blocks_read(self) -> None:
        """Counterexample R5-2: device swap during unmount in usb_backup_img must abort BEFORE reading source device."""
        dev_a = _make_dev("/dev/sdb", "SN-BACKUP-ORIG", size=4096)
        dev_b = _make_dev("/dev/sdb", "SN-BACKUP-SWAP", size=4096)
        expected = build_device_identity(dev_a)
        state = {"swapped": False}
        read_called = []

        def fake_validate(_path: str) -> BlockDeviceInfo:
            return dev_b if state["swapped"] else dev_a

        def fake_unmount(_path: str) -> None:
            state["swapped"] = True

        with tempfile.TemporaryDirectory() as td:
            out_img = Path(td) / "backup.img"
            job = {
                "action": "usb_backup_img",
                "device": "/dev/sdb",
                "output_path": str(out_img),
                "compress_gz": False,
                "expected_device_identity": expected,
            }
            with (
                mock.patch.object(bootforge_engine, "validate_target_device", side_effect=fake_validate),
                mock.patch.object(bootforge_engine, "validate_paths_not_on_device"),
                mock.patch.object(bootforge_engine, "unmount_device_partitions", side_effect=fake_unmount),
                mock.patch.object(bootforge_engine, "run_cmd"),
                mock.patch.object(
                    proc_control,
                    "write_backup_stream_atomic",
                    side_effect=lambda *a, **k: read_called.append(a),
                ),
            ):
                with self.assertRaises(SafetyViolationError):
                    bootforge_engine.execute_toolbox_operation(job, dry_run=False)
            self.assertEqual(read_called, [], "usb_backup_img read the swapped device!")
            self.assertFalse(out_img.exists(), "Backup output file must not be created after swap!")

    def test_windows_usb_backup_img_swap_before_read_blocks_read(self) -> None:
        """Variant R5-2: device swap before read in Windows usb_backup_img must abort BEFORE write_backup_stream_atomic."""
        dev_a = _make_dev(r"\\.\PhysicalDrive2", "WIN-BACKUP-ORIG", size=4096)
        dev_b = _make_dev(r"\\.\PhysicalDrive2", "WIN-BACKUP-SWAP", size=4096)
        expected = build_device_identity(dev_a)
        calls = {"n": 0}
        read_called = []

        def fake_validate(_path: str) -> tuple[BlockDeviceInfo, int]:
            calls["n"] += 1
            return (dev_a, 2) if calls["n"] == 1 else (dev_b, 2)

        with tempfile.TemporaryDirectory() as td:
            out_img = Path(td) / "win_backup.img"
            job = {
                "action": "usb_backup_img",
                "device": r"\\.\PhysicalDrive2",
                "output_path": str(out_img),
                "compress_gz": False,
                "expected_device_identity": expected,
            }
            with (
                mock.patch.object(win_backend, "is_windows_admin", return_value=True),
                mock.patch.object(win_backend, "validate_windows_target", side_effect=fake_validate),
                mock.patch.object(win_backend, "validate_paths_not_on_device"),
                mock.patch.object(
                    proc_control,
                    "write_backup_stream_atomic",
                    side_effect=lambda *a, **k: read_called.append(a),
                ),
            ):
                with self.assertRaises(SafetyViolationError):
                    win_backend.execute_win_toolbox(
                        job,
                        dry_run=False,
                        emit=lambda *a, **k: None,
                        emit_progress=lambda *a, **k: None,
                        emit_log=lambda *a, **k: None,
                    )
            self.assertEqual(read_called, [], "Windows usb_backup_img read the swapped device!")
            self.assertFalse(out_img.exists(), "Windows backup output file must not be created after swap!")


if __name__ == "__main__":
    unittest.main()
