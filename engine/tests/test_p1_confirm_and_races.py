"""Regression tests for P1-4 (Ventoy removal confirm, device identity revalidation, async races, _busy release)."""

from __future__ import annotations

import os
import threading
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, disk_utils
from engine.disk_utils import BlockDeviceInfo, SafetyViolationError


def _make_dev(path: str = "/dev/sdz", serial: str = "AAA111", size: int = 32 * 1024**3, model: str = "USB_A") -> BlockDeviceInfo:
    return BlockDeviceInfo(
        name=os.path.basename(path),
        path=path,
        size_bytes=size,
        model=model,
        vendor="Test",
        serial=serial,
        transport="usb",
        removable=True,
        read_only=False,
        hotplug=True,
        pttype="gpt",
        usb_speed_mbps=None,
        vid_pid="1234:5678",
        is_system_disk=False,
        system_reasons=[],
        ventoy_detected=True,
        partitions=[],
    )


class P1ConfirmAndRaceTests(unittest.TestCase):
    def test_device_identity_swap_blocked_by_engine(self) -> None:
        self.assertTrue(
            hasattr(disk_utils, "build_device_identity"),
            "engine.disk_utils must expose build_device_identity()",
        )
        self.assertTrue(
            hasattr(disk_utils, "verify_device_identity"),
            "engine.disk_utils must expose verify_device_identity()",
        )
        dev_a = _make_dev(serial="AAA111", model="USB_A")
        dev_b = _make_dev(serial="BBB222", model="USB_B")  # Swapped onto same /dev/sdz!

        expected_id = disk_utils.build_device_identity(dev_a)
        # Same device passes
        disk_utils.verify_device_identity(dev_a, expected_id)
        # Swapped device on same path MUST raise SafetyViolationError
        with self.assertRaises(SafetyViolationError):
            disk_utils.verify_device_identity(dev_b, expected_id)

    def test_engine_rejects_job_when_device_swapped_after_confirm(self) -> None:
        dev_a = _make_dev(serial="AAA111", model="USB_A")
        dev_b = _make_dev(serial="BBB222", model="USB_B")
        expected_id = disk_utils.build_device_identity(dev_a)
        job = {
            "action": "usb_wipe_reset",
            "device": "/dev/sdz",
            "expected_device_identity": expected_id,
        }
        with (
            mock.patch.object(bootforge_engine, "list_block_devices", return_value=[dev_b]),
            mock.patch.object(bootforge_engine, "validate_target_device", return_value=dev_b),
            mock.patch.object(bootforge_engine, "unmount_device_partitions"),
            mock.patch.object(bootforge_engine, "run_cmd"),
        ):
            with self.assertRaises(SafetyViolationError):
                bootforge_engine.execute_toolbox_operation(job, dry_run=False)

    def test_gtk_ventoy_apply_with_removals_requires_confirmation_dialog(self) -> None:
        src = (Path(__file__).resolve().parents[2] / "bootforge_ui" / "views_ventoy.py").read_text(encoding="utf-8")
        self.assertIn(
            "remove_isos",
            src,
        )
        # Ensure _trigger_ventoy confirms when remove_isos is non-empty AND uses generation token
        self.assertIn("_scan_gen", src, "GTK Ventoy view must guard async USB scans with a generation token (_scan_gen)")
        self.assertIn(
            "present_confirm_remove_isos_dialog",
            src,
            "GTK Ventoy view must show an explicit confirmation dialog listing every removed ISO before ventoy_apply",
        )

    def test_gtk_direct_invalidates_iso_info_and_uses_generation_token(self) -> None:
        src = (Path(__file__).resolve().parents[2] / "bootforge_ui" / "views_direct.py").read_text(encoding="utf-8")
        self.assertIn("_iso_gen", src, "GTK Direct view must guard async ISO inspect with _iso_gen token")
        self.assertIn("build_device_identity", src, "GTK Direct view must capture and revalidate device identity")

    def test_win_ventoy_confirms_iso_removals_and_revalidates_identity(self) -> None:
        src = (Path(__file__).resolve().parents[2] / "bootforge_win" / "views_ventoy.py").read_text(encoding="utf-8")
        self.assertIn("build_device_identity", src, "Windows Ventoy view must capture and revalidate device identity")
        self.assertIn(
            "remove_isos",
            src,
        )
        self.assertIn("ventoy_confirm_remove_title", src, "Windows Ventoy view must confirm removed ISOs before applying")

    @unittest.skipUnless(
        __import__("importlib").util.find_spec("gi") is not None,
        "GTK4/gi non disponible dans cet environnement",
    )
    def test_gtk_controller_releases_busy_even_when_on_done_raises(self) -> None:
        from bootforge_ui import backend as gtk_backend

        ctrl = gtk_backend.ActiveProcessController()
        done_called = threading.Event()

        def bad_on_done(_ok: bool, _rc: int) -> None:
            done_called.set()
            raise RuntimeError("boom in UI callback")

        # Cancel immediately so no real job executes
        orig_chmod = os.chmod

        def cancel_on_chmod(path, mode):
            orig_chmod(path, mode)
            if "bootforge-job-" in str(path):
                ctrl.cancel()

        with (
            mock.patch.object(gtk_backend.os, "chmod", side_effect=cancel_on_chmod),
            mock.patch.object(gtk_backend.GLib, "idle_add", side_effect=lambda fn, *a: fn(*a) or False),
        ):
            ctrl.run_engine_job(
                {"action": "flash_direct", "device": "/dev/sdz"},
                dry_run=True,
                on_telemetry=lambda _ev: None,
                on_done=bad_on_done,
            )
            self.assertTrue(done_called.wait(timeout=5.0))
        self.assertFalse(ctrl.is_busy(), "_busy MUST be False even if on_done raises!")


if __name__ == "__main__":
    unittest.main()
