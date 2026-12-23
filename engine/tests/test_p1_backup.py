"""Regression tests for P1-2 (backup .part symlink safety) and P2-4 (backup verification & fsync)."""

from __future__ import annotations

import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, win_backend
from engine.disk_utils import BlockDeviceInfo


def _fake_dev(src_path: str, size_bytes: int) -> BlockDeviceInfo:
    return BlockDeviceInfo(
        name=os.path.basename(src_path),
        path=src_path,
        size_bytes=size_bytes,
        model="FakeUSB",
        vendor="Test",
        serial="SN123",
        transport="usb",
        removable=True,
        read_only=False,
        hotplug=True,
        pttype="gpt",
        usb_speed_mbps=None,
        vid_pid="",
        is_system_disk=False,
        system_reasons=[],
        ventoy_detected=False,
        partitions=[],
    )


class BackupSafetyTests(unittest.TestCase):
    """P1-2 & P2-4 tests for Linux and Windows backup routines."""

    def _assert_symlink_not_overwritten(self, engine_fn, is_win: bool = False) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.bin"
            payload = b"DISKDATA" * 128
            src.write_bytes(payload)

            canary = Path(td) / "canary.txt"
            canary.write_text("DO_NOT_TOUCH", encoding="utf-8")

            out_img = Path(td) / "backup.img"
            planted_link = Path(td) / f".{out_img.name}.part"
            try:
                os.symlink(canary, planted_link)
            except OSError as exc:
                if os.name != "posix":
                    self.skipTest(f"os.symlink indisponible sans privilège Windows : {exc}")
                raise

            dev = _fake_dev(str(src), len(payload))
            job = {"action": "usb_backup_img", "device": str(src), "output_path": str(out_img), "compress_gz": False}

            if is_win:
                with (
                    mock.patch.object(win_backend, "validate_windows_target", return_value=(dev, 1)),
                    mock.patch.object(win_backend, "is_windows_admin", return_value=True),
                    mock.patch.object(win_backend, "validate_paths_not_on_device"),
                ):
                    engine_fn(job, dry_run=False, emit=lambda *a, **k: None, emit_progress=lambda *a, **k: None, emit_log=lambda *a, **k: None)
            else:
                with (
                    mock.patch.object(bootforge_engine, "list_block_devices", return_value=[dev]),
                    mock.patch.object(bootforge_engine, "validate_target_device", return_value=dev),
                    mock.patch.object(bootforge_engine, "validate_paths_not_on_device"),
                    mock.patch.object(bootforge_engine, "unmount_device_partitions"),
                    mock.patch.object(bootforge_engine, "run_cmd"),
                ):
                    engine_fn(job, dry_run=False)

            self.assertEqual(canary.read_text(encoding="utf-8"), "DO_NOT_TOUCH", "Symlink target MUST stay intact!")
            self.assertEqual(out_img.read_bytes(), payload)
            mode = os.stat(out_img).st_mode & 0o777
            self.assertEqual(mode, 0o600, f"Backup file permissions must be 0o600, got {oct(mode)}")

    def test_linux_backup_ignores_planted_part_symlink(self) -> None:
        self._assert_symlink_not_overwritten(bootforge_engine.execute_toolbox_operation, is_win=False)

    def test_windows_backup_ignores_planted_part_symlink(self) -> None:
        self._assert_symlink_not_overwritten(win_backend.execute_win_toolbox, is_win=True)

    def test_linux_backup_fails_on_short_read_and_leaves_no_final_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.bin"
            src.write_bytes(b"A" * 512)
            out_img = Path(td) / "short.img"
            dev = _fake_dev(str(src), 4096)  # Expect 4096 bytes, source has 512
            job = {"action": "usb_backup_img", "device": str(src), "output_path": str(out_img), "compress_gz": False}

            with (
                mock.patch.object(bootforge_engine, "list_block_devices", return_value=[dev]),
                mock.patch.object(bootforge_engine, "validate_target_device", return_value=dev),
                mock.patch.object(bootforge_engine, "validate_paths_not_on_device"),
                mock.patch.object(bootforge_engine, "unmount_device_partitions"),
                mock.patch.object(bootforge_engine, "run_cmd"),
            ):
                with self.assertRaises(OSError):
                    bootforge_engine.execute_toolbox_operation(job, dry_run=False)

            self.assertFalse(out_img.exists(), "Incomplete backup must NOT produce final output file")

    def test_linux_backup_prechecks_free_space(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.bin"
            src.write_bytes(b"A" * 1024)
            out_img = Path(td) / "nospace.img"
            dev = _fake_dev(str(src), 1024 * 1024)
            job = {"action": "usb_backup_img", "device": str(src), "output_path": str(out_img), "compress_gz": False}
            fake_usage = mock.Mock(free=100)

            with (
                mock.patch.object(bootforge_engine, "list_block_devices", return_value=[dev]),
                mock.patch.object(bootforge_engine, "validate_target_device", return_value=dev),
                mock.patch.object(bootforge_engine, "validate_paths_not_on_device"),
                mock.patch.object(bootforge_engine, "unmount_device_partitions"),
                mock.patch.object(bootforge_engine, "run_cmd"),
                mock.patch("shutil.disk_usage", return_value=fake_usage),
            ):
                with self.assertRaises(OSError) as ctx:
                    bootforge_engine.execute_toolbox_operation(job, dry_run=False)
                self.assertEqual(ctx.exception.errno, errno.ENOSPC)

            self.assertFalse(out_img.exists())


if __name__ == "__main__":
    unittest.main()
