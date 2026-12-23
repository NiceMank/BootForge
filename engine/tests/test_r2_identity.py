"""Round 2 behavioral regression tests for R2-4 (strict device identity, Toolbox, empty serial, late revalidation)."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from engine import bootforge_engine, disk_utils
from engine.disk_utils import BlockDeviceInfo, SafetyViolationError


def _make_dev(path: str = "/dev/sdz", serial: str = "AAA111", size: int = 32 * 1024**3, model: str = "USB_A") -> BlockDeviceInfo:
    return BlockDeviceInfo(
        name=os.path.basename(path),
        path=path,
        size_bytes=size,
        model=model,
        vendor="TestVendor",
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


class R2DeviceIdentityTests(unittest.TestCase):
    def test_verify_device_identity_rejects_missing_expected(self) -> None:
        """Counterexample R2-4: expected=None on destructive job must be explicitly refused."""
        dev = _make_dev()
        with self.assertRaises(SafetyViolationError):
            disk_utils.verify_device_identity(dev, None)

    def test_verify_device_identity_rejects_empty_serial_by_default(self) -> None:
        """Counterexample R2-4: two keys same model/size with empty serial must NOT silently pass."""
        dev_a = _make_dev(serial="", model="GenericFlash")
        dev_b = _make_dev(serial="", model="GenericFlash")
        exp = disk_utils.build_device_identity(dev_a)
        with self.assertRaises(SafetyViolationError):
            disk_utils.verify_device_identity(dev_b, exp)
        # Explicit opt-in after user warning passes only when all other fields match
        disk_utils.verify_device_identity(dev_b, exp, allow_empty_serial=True)

    def test_toolbox_wipe_without_identity_refused_by_engine(self) -> None:
        """Counterexample R2-4: destructive Toolbox job without expected_device_identity must fail."""
        dev = _make_dev()
        job = {"action": "usb_wipe_reset", "device": "/dev/sdz", "scheme": "gpt", "filesystem": "exfat"}
        with (
            mock.patch.object(bootforge_engine, "validate_target_device", return_value=dev),
            mock.patch.object(bootforge_engine, "list_block_devices", return_value=[dev.__dict__]),
            mock.patch.object(bootforge_engine, "unmount_device_partitions"),
            mock.patch.object(bootforge_engine, "wait_for_partition"),
            mock.patch.object(bootforge_engine, "run_cmd"),
            mock.patch("time.sleep"),
        ):
            with self.assertRaises(SafetyViolationError):
                bootforge_engine.execute_toolbox_operation(job, dry_run=False)

    def test_toolbox_revalidates_identity_after_prep_before_destructive_wipe(self) -> None:
        """Counterexample R2-4: device swapped between entry check and actual wipe must abort."""
        dev_a = _make_dev(serial="AAA111")
        dev_b = _make_dev(serial="BBB222")
        exp = disk_utils.build_device_identity(dev_a)
        job = {
            "action": "usb_wipe_reset",
            "device": "/dev/sdz",
            "expected_device_identity": exp,
        }
        with (
            mock.patch.object(bootforge_engine, "validate_target_device", side_effect=[dev_a, dev_b]),
            mock.patch.object(bootforge_engine, "list_block_devices", return_value=[dev_a.__dict__]),
            mock.patch.object(bootforge_engine, "unmount_device_partitions"),
            mock.patch.object(bootforge_engine, "wait_for_partition"),
            mock.patch.object(bootforge_engine, "run_cmd") as mock_cmd,
            mock.patch("time.sleep"),
        ):
            with self.assertRaises(SafetyViolationError):
                bootforge_engine.execute_toolbox_operation(job, dry_run=False)
            mock_cmd.assert_not_called()

    def test_ventoy_revalidates_identity_after_download_before_format(self) -> None:
        """Counterexample R2-4: device swapped during Ventoy download must abort before Ventoy2Disk."""
        dev_a = _make_dev(serial="AAA111")
        dev_b = _make_dev(serial="BBB222")
        exp = disk_utils.build_device_identity(dev_a)
        job = {
            "action": "ventoy_install",
            "device": "/dev/sdz",
            "expected_device_identity": exp,
            "add_isos": [],
        }
        with (
            mock.patch.object(bootforge_engine, "validate_target_device", side_effect=[dev_a, dev_b]),
            mock.patch.object(bootforge_engine, "list_block_devices", return_value=[dev_a.__dict__]),
            mock.patch.object(bootforge_engine, "download_and_extract_ventoy", return_value=__import__("pathlib").Path("/tmp/fake_ventoy")),
            mock.patch.object(bootforge_engine, "unmount_device_partitions"),
            mock.patch.object(bootforge_engine, "get_global_registry") as mock_reg,
            mock.patch("time.sleep"),
        ):
            with self.assertRaises(SafetyViolationError):
                bootforge_engine.execute_ventoy_operation(job, dry_run=False)
            mock_reg.assert_not_called()


if __name__ == "__main__":
    unittest.main()
