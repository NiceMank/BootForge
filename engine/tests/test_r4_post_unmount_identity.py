"""Round 4 behavioral regression tests for R4-2 (device swap during unmount, Ventoy Phase 2, Windows diskpart assign)."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, win_backend
from engine.disk_utils import BlockDeviceInfo, SafetyViolationError, build_device_identity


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


class R4PostUnmountIdentityTests(unittest.TestCase):
    def test_linux_flash_direct_swap_during_unmount_blocks_wipefs(self) -> None:
        """Counterexample R4-2: swap during unmount in flash_direct must abort BEFORE wipefs/write."""
        dev_a = _make_dev("/dev/sdb", "SN-ORIG-001")
        dev_b = _make_dev("/dev/sdb", "SN-SWAP-999")
        expected = build_device_identity(dev_a)
        state = {"swapped": False}
        cmds: list[list[str]] = []

        def fake_validate(_path: str) -> BlockDeviceInfo:
            return dev_b if state["swapped"] else dev_a

        def fake_unmount(_path: str) -> None:
            state["swapped"] = True

        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "disk.img"
            img.write_bytes(b"\x00" * 4096)
            job = {
                "action": "flash_direct",
                "device": "/dev/sdb",
                "image_path": str(img),
                "write_mode": "dd",
                "expected_device_identity": expected,
            }
            with (
                mock.patch.object(bootforge_engine, "validate_target_device", side_effect=fake_validate),
                mock.patch.object(bootforge_engine, "validate_paths_not_on_device"),
                mock.patch.object(bootforge_engine, "unmount_device_partitions", side_effect=fake_unmount),
                mock.patch.object(bootforge_engine, "run_cmd", side_effect=lambda c, **_kw: cmds.append(list(c))),
                mock.patch.object(bootforge_engine, "_write_raw_stream_to_device", side_effect=lambda *a, **kw: cmds.append(["WRITE"])),
            ):
                with self.assertRaises(SafetyViolationError):
                    bootforge_engine.execute_flash_direct(job, dry_run=False)
        self.assertEqual(cmds, [], f"Destructive commands ran after swap during unmount: {cmds}")

    def test_linux_wipe_reset_swap_during_unmount_blocks_wipefs(self) -> None:
        """Counterexample R4-2: swap during unmount in usb_wipe_reset must abort BEFORE wipefs."""
        dev_a = _make_dev("/dev/sdb", "SN-ORIG-002")
        dev_b = _make_dev("/dev/sdb", "SN-SWAP-999")
        expected = build_device_identity(dev_a)
        state = {"swapped": False}
        cmds: list[list[str]] = []

        def fake_validate(_path: str) -> BlockDeviceInfo:
            return dev_b if state["swapped"] else dev_a

        def fake_unmount(_path: str) -> None:
            state["swapped"] = True

        job = {
            "action": "usb_wipe_reset",
            "device": "/dev/sdb",
            "filesystem": "exfat",
            "expected_device_identity": expected,
        }
        with (
            mock.patch.object(bootforge_engine, "validate_target_device", side_effect=fake_validate),
            mock.patch.object(bootforge_engine, "unmount_device_partitions", side_effect=fake_unmount),
            mock.patch.object(bootforge_engine, "run_cmd", side_effect=lambda c, **_kw: cmds.append(list(c))),
        ):
            with self.assertRaises(SafetyViolationError):
                bootforge_engine.execute_toolbox_operation(job, dry_run=False)
        self.assertEqual(cmds, [], f"wipefs/parted ran after swap during unmount: {cmds}")

    def test_linux_restore_swap_during_unmount_blocks_wipefs_and_write(self) -> None:
        """Counterexample R4-2: swap during unmount in usb_restore_img must abort BEFORE wipefs/raw write."""
        dev_a = _make_dev("/dev/sdb", "SN-ORIG-003")
        dev_b = _make_dev("/dev/sdb", "SN-SWAP-999")
        expected = build_device_identity(dev_a)
        state = {"swapped": False}
        cmds: list[list[str]] = []

        def fake_validate(_path: str) -> BlockDeviceInfo:
            return dev_b if state["swapped"] else dev_a

        def fake_unmount(_path: str) -> None:
            state["swapped"] = True

        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "backup.img"
            img.write_bytes(b"\x55" * 4096)
            job = {
                "action": "usb_restore_img",
                "device": "/dev/sdb",
                "image_path": str(img),
                "expected_device_identity": expected,
            }
            with (
                mock.patch.object(bootforge_engine, "validate_target_device", side_effect=fake_validate),
                mock.patch.object(bootforge_engine, "validate_paths_not_on_device"),
                mock.patch.object(bootforge_engine, "unmount_device_partitions", side_effect=fake_unmount),
                mock.patch.object(bootforge_engine, "run_cmd", side_effect=lambda c, **_kw: cmds.append(list(c))),
                mock.patch.object(bootforge_engine, "_write_raw_stream_to_device", side_effect=lambda *a, **kw: cmds.append(["WRITE"])),
            ):
                with self.assertRaises(SafetyViolationError):
                    bootforge_engine.execute_toolbox_operation(job, dry_run=False)
        self.assertEqual(cmds, [], f"restore ran wipefs/write after swap during unmount: {cmds}")

    def test_linux_destructive_badblocks_swap_during_unmount_blocks_popen(self) -> None:
        """Counterexample R4-2: swap during unmount in destructive usb_badblocks must abort BEFORE Popen(badblocks)."""
        dev_a = _make_dev("/dev/sdb", "SN-ORIG-004")
        dev_b = _make_dev("/dev/sdb", "SN-SWAP-999")
        expected = build_device_identity(dev_a)
        state = {"swapped": False}
        launched: list[list[str]] = []

        def fake_validate(_path: str) -> BlockDeviceInfo:
            return dev_b if state["swapped"] else dev_a

        def fake_unmount(_path: str) -> None:
            state["swapped"] = True

        def fake_popen(cmd, **_kw):
            launched.append(list(cmd))
            raise AssertionError(f"badblocks should never launch after swap: {cmd}")

        job = {
            "action": "usb_badblocks",
            "device": "/dev/sdb",
            "destructive": True,
            "expected_device_identity": expected,
        }
        with (
            mock.patch.object(bootforge_engine, "validate_target_device", side_effect=fake_validate),
            mock.patch.object(bootforge_engine, "unmount_device_partitions", side_effect=fake_unmount),
            mock.patch.object(bootforge_engine.subprocess, "Popen", side_effect=fake_popen),
        ):
            with self.assertRaises(SafetyViolationError):
                bootforge_engine.execute_toolbox_operation(job, dry_run=False)
        self.assertEqual(launched, [])

    def test_linux_ventoy_install_swap_during_unmount_blocks_ventoy2disk(self) -> None:
        """Counterexample R4-2: swap during unmount in ventoy_install must abort BEFORE Ventoy2Disk.sh."""
        dev_a = _make_dev("/dev/sdb", "SN-ORIG-005")
        dev_b = _make_dev("/dev/sdb", "SN-SWAP-999")
        expected = build_device_identity(dev_a)
        state = {"swapped": False}
        ran: list[list[str]] = []

        def fake_validate(_path: str) -> BlockDeviceInfo:
            return dev_b if state["swapped"] else dev_a

        def fake_unmount(_path: str) -> None:
            state["swapped"] = True

        def fake_run_managed(cmd, **_kw):
            ran.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as td:
            vdir = Path(td) / "ventoy"
            vdir.mkdir()
            (vdir / "Ventoy2Disk.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            job = {
                "action": "ventoy_install",
                "device": "/dev/sdb",
                "expected_device_identity": expected,
            }
            with (
                mock.patch.object(bootforge_engine, "validate_target_device", side_effect=fake_validate),
                mock.patch.object(bootforge_engine, "validate_paths_not_on_device"),
                mock.patch.object(bootforge_engine, "find_cached_ventoy_dir", return_value=vdir),
                mock.patch.object(bootforge_engine, "unmount_device_partitions", side_effect=fake_unmount),
                mock.patch.object(bootforge_engine._PROC_REGISTRY, "run_managed", side_effect=fake_run_managed),
            ):
                with self.assertRaises(SafetyViolationError):
                    bootforge_engine.execute_ventoy_operation(job, dry_run=False)
        self.assertEqual(ran, [], f"Ventoy2Disk.sh ran after swap during unmount: {ran}")

    def test_linux_ventoy_install_phase2_swap_after_ventoy2disk_blocks_mutation(self) -> None:
        """Counterexample R4-2: swap after Ventoy2Disk.sh (before Phase 2 writes) must abort before mutating partition."""
        dev_a = _make_dev("/dev/sdb", "SN-ORIG-006")
        dev_b = _make_dev("/dev/sdb", "SN-SWAP-999")
        expected = build_device_identity(dev_a)
        state = {"after_v2d": False}

        def fake_validate(_path: str) -> BlockDeviceInfo:
            return dev_b if state["after_v2d"] else dev_a

        def fake_run_managed(cmd, **_kw):
            state["after_v2d"] = True
            return subprocess.CompletedProcess(cmd, 0, "ok", "")

        with tempfile.TemporaryDirectory() as td:
            vdir = Path(td) / "ventoy"
            vdir.mkdir()
            (vdir / "Ventoy2Disk.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            mnt = Path(td) / "mnt"
            mnt.mkdir()
            victim = mnt / "existing.iso"
            victim.write_bytes(b"KEEP_ME")

            job = {
                "action": "ventoy_install",
                "device": "/dev/sdb",
                "remove_isos": ["/existing.iso"],
                "expected_device_identity": expected,
            }
            fake_devs = [{"path": "/dev/sdb", "partitions": [{"path": "/dev/sdb1", "mountpoints": [str(mnt)]}]}]
            with (
                mock.patch.object(bootforge_engine, "validate_target_device", side_effect=fake_validate),
                mock.patch.object(bootforge_engine, "validate_paths_not_on_device"),
                mock.patch.object(bootforge_engine, "find_cached_ventoy_dir", return_value=vdir),
                mock.patch.object(bootforge_engine, "unmount_device_partitions"),
                mock.patch.object(bootforge_engine, "run_cmd"),
                mock.patch.object(bootforge_engine, "wait_for_partition"),
                mock.patch.object(bootforge_engine, "list_block_devices", return_value=fake_devs),
                mock.patch.object(bootforge_engine._PROC_REGISTRY, "run_managed", side_effect=fake_run_managed),
            ):
                with self.assertRaises(SafetyViolationError):
                    bootforge_engine.execute_ventoy_operation(job, dry_run=False)
            self.assertTrue(victim.exists(), "Phase 2 deleted file on swapped device!")
            self.assertFalse((mnt / "ventoy" / "ventoy.json").exists(), "Phase 2 wrote ventoy.json on swapped device!")

    def test_windows_ventoy_apply_swap_before_diskpart_assign_blocks_assign(self) -> None:
        """Counterexample R4-2: swap before Windows diskpart assign in ventoy_apply must abort BEFORE assign."""
        dev_a = _make_dev(r"\\.\PhysicalDrive2", "WIN-ORIG-007")
        dev_b = _make_dev(r"\\.\PhysicalDrive2", "WIN-SWAP-999")
        expected = build_device_identity(dev_a)
        calls = {"n": 0}
        diskpart_calls: list[list[str]] = []

        def fake_validate(_path: str) -> tuple[BlockDeviceInfo, int]:
            calls["n"] += 1
            return (dev_a, 2) if calls["n"] == 1 else (dev_b, 2)

        job = {
            "action": "ventoy_apply",
            "device": r"\\.\PhysicalDrive2",
            "expected_device_identity": expected,
        }
        with (
            mock.patch.object(win_backend, "is_windows_admin", return_value=True),
            mock.patch.object(win_backend, "validate_windows_target", side_effect=fake_validate),
            mock.patch.object(win_backend, "validate_paths_not_on_device"),
            mock.patch.object(
                win_backend,
                "_get_disk_partitions_win",
                return_value=[{"PartitionNumber": 1, "Label": "Ventoy", "DriveLetter": ""}],
            ),
            mock.patch.object(
                win_backend,
                "_run_diskpart",
                side_effect=lambda cmds, _log: diskpart_calls.append(list(cmds)),
            ),
        ):
            with self.assertRaises(SafetyViolationError):
                win_backend.execute_win_ventoy(
                    job,
                    dry_run=False,
                    emit=lambda *a, **kw: None,
                    emit_progress=lambda *a, **kw: None,
                    emit_log=lambda *a, **kw: None,
                    copy_with_progress=lambda *a, **kw: None,
                )
        self.assertEqual(diskpart_calls, [], f"diskpart assign ran before revalidation: {diskpart_calls}")

    def test_windows_ventoy_install_phase2_swap_blocks_mutation(self) -> None:
        """Variant R4-2: swap after Ventoy2Disk.exe on Windows must abort BEFORE Phase 2 writes/deletes."""
        dev_a = _make_dev(r"\\.\PhysicalDrive2", "WIN-ORIG-008")
        dev_b = _make_dev(r"\\.\PhysicalDrive2", "WIN-SWAP-999")
        expected = build_device_identity(dev_a)
        state = {"after_v2d": False}

        def fake_validate(_path: str) -> tuple[BlockDeviceInfo, int]:
            return (dev_b, 2) if state["after_v2d"] else (dev_a, 2)

        def fake_run_managed(cmd, **_kw):
            state["after_v2d"] = True
            return subprocess.CompletedProcess(cmd, 0, "ok", "")

        with tempfile.TemporaryDirectory() as td:
            vdir = Path(td) / "ventoy_win"
            vdir.mkdir()
            (vdir / "Ventoy2Disk.exe").write_bytes(b"MZ")
            mnt = Path(td) / "vol"
            mnt.mkdir()
            victim = mnt / "keep.iso"
            victim.write_bytes(b"KEEP_ME")

            job = {
                "action": "ventoy_install",
                "device": r"\\.\PhysicalDrive2",
                "remove_isos": ["/keep.iso"],
                "expected_device_identity": expected,
            }
            from engine.proc_control import get_global_registry

            orig_path = win_backend.Path

            def fake_path(arg, *rest):
                if isinstance(arg, str) and arg == "Z:\\":
                    return mnt
                return orig_path(arg, *rest)

            with (
                mock.patch.object(win_backend, "is_windows_admin", return_value=True),
                mock.patch.object(win_backend, "validate_windows_target", side_effect=fake_validate),
                mock.patch.object(win_backend, "validate_paths_not_on_device"),
                mock.patch.object(win_backend, "find_cached_ventoy_windows_dir", return_value=vdir),
                mock.patch.object(get_global_registry(), "run_managed", side_effect=fake_run_managed),
                mock.patch.object(win_backend.time, "sleep"),
                mock.patch.object(
                    win_backend,
                    "_get_disk_partitions_win",
                    return_value=[{"PartitionNumber": 1, "Label": "Ventoy", "DriveLetter": "Z"}],
                ),
                mock.patch.object(win_backend, "Path", side_effect=fake_path),
            ):
                with self.assertRaises(SafetyViolationError):
                    win_backend.execute_win_ventoy(
                        job,
                        dry_run=False,
                        emit=lambda *a, **kw: None,
                        emit_progress=lambda *a, **kw: None,
                        emit_log=lambda *a, **kw: None,
                        copy_with_progress=lambda *a, **kw: None,
                    )
            self.assertTrue(victim.exists(), "Windows Ventoy Phase 2 deleted file on swapped device!")
            self.assertFalse((mnt / "ventoy" / "ventoy.json").exists(), "Windows Ventoy Phase 2 wrote ventoy.json!")


if __name__ == "__main__":
    unittest.main()
