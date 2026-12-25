from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, disk_utils, win_backend
from engine.disk_utils import BlockDeviceInfo, PartitionInfo, SafetyViolationError, build_device_identity
from engine.i18n import t


def _has_pyqt6_gui() -> bool:
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets  # noqa: F401
        return True
    except Exception:
        return False


def _has_gtk4_adw() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk  # noqa: F401
        return True
    except Exception:
        return False


def _make_dev(path: str, serial: str, size_bytes: int = 32 * 1024**3, model: str = "USB Stick") -> BlockDeviceInfo:
    return BlockDeviceInfo(
        name=os.path.basename(path) or "sdz",
        path=path,
        size_bytes=size_bytes,
        model=model,
        vendor="Generic",
        serial=serial,
        transport="usb",
        removable=True,
        read_only=False,
        hotplug=True,
        pttype="gpt",
        usb_speed_mbps=480,
        vid_pid="1234:5678",
        is_system_disk=False,
        system_reasons=[],
        ventoy_detected=True,
        partitions=[
            PartitionInfo(
                name="sdz1",
                path=f"{path}1",
                size_bytes=size_bytes - 32 * 1024**2,
                fstype="exfat",
                label="Ventoy",
                uuid="1111-2222",
                mountpoints=[],
            )
        ],
    )


class R3LateRevalidationEngineTests(unittest.TestCase):
    """R3-3: Late hardware identity revalidation right before destructive acts."""

    def test_linux_restore_img_revalidates_before_wipe_and_write(self) -> None:
        dev_a = _make_dev("/dev/sdz", "SN-ORIG")
        dev_b = _make_dev("/dev/sdz", "SN-SWAPPED")
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "backup.img"
            img.write_bytes(b"BOOT" * 1024)
            job = {
                "action": "usb_restore_img",
                "device": "/dev/sdz",
                "image_path": str(img),
                "expected_device_identity": build_device_identity(dev_a),
            }
            with (
                mock.patch.object(bootforge_engine, "validate_target_device", side_effect=[dev_a, dev_b]) as m_val,
                mock.patch.object(bootforge_engine, "unmount_device_partitions") as m_umount,
                mock.patch.object(bootforge_engine, "run_cmd") as m_cmd,
                mock.patch.object(bootforge_engine, "_write_raw_stream_to_device") as m_write,
            ):
                with self.assertRaises(SafetyViolationError):
                    bootforge_engine.execute_toolbox_operation(job, dry_run=False)
                self.assertGreaterEqual(m_val.call_count, 2, "restore_img must revalidate device right before wipe/write")
                m_umount.assert_not_called()
                m_cmd.assert_not_called()
                m_write.assert_not_called()

    def test_linux_destructive_badblocks_revalidates_before_popen(self) -> None:
        dev_a = _make_dev("/dev/sdz", "SN-ORIG")
        dev_b = _make_dev("/dev/sdz", "SN-SWAPPED")
        job = {
            "action": "usb_badblocks",
            "device": "/dev/sdz",
            "destructive": True,
            "expected_device_identity": build_device_identity(dev_a),
        }
        with (
            mock.patch.object(bootforge_engine, "validate_target_device", side_effect=[dev_a, dev_b]) as m_val,
            mock.patch.object(bootforge_engine, "unmount_device_partitions") as m_umount,
            mock.patch.object(bootforge_engine.subprocess, "Popen") as m_popen,
        ):
            with self.assertRaises(SafetyViolationError):
                bootforge_engine.execute_toolbox_operation(job, dry_run=False)
            self.assertGreaterEqual(m_val.call_count, 2, "destructive badblocks must revalidate right before starting")
            m_umount.assert_not_called()
            m_popen.assert_not_called()

    def test_linux_ventoy_apply_revalidates_before_remove_and_write(self) -> None:
        dev_a = _make_dev("/dev/sdz", "SN-ORIG")
        dev_b = _make_dev("/dev/sdz", "SN-SWAPPED")
        with tempfile.TemporaryDirectory() as tmp:
            mnt = Path(tmp) / "mnt"
            mnt.mkdir()
            keep_iso = mnt / "keep.iso"
            keep_iso.write_bytes(b"ISO-DATA" * 64)
            fake_devices = [
                {
                    "path": "/dev/sdz",
                    "partitions": [{"path": "/dev/sdz1", "mountpoints": [str(mnt)]}],
                }
            ]
            job = {
                "action": "ventoy_apply",
                "device": "/dev/sdz",
                "expected_device_identity": build_device_identity(dev_a),
                "remove_isos": ["/keep.iso"],
                "add_isos": [],
                "ventoy_config": {},
            }
            with (
                mock.patch.object(bootforge_engine, "validate_target_device", side_effect=[dev_a, dev_b]) as m_val,
                mock.patch.object(bootforge_engine, "wait_for_partition"),
                mock.patch.object(bootforge_engine, "list_block_devices", return_value=fake_devices),
            ):
                with self.assertRaises(SafetyViolationError):
                    bootforge_engine.execute_ventoy_operation(job, dry_run=False)
                self.assertGreaterEqual(m_val.call_count, 2, "ventoy_apply must revalidate right before mutating USB")
                self.assertTrue(keep_iso.is_file(), "ISO on swapped USB must NOT be deleted")
                self.assertFalse((mnt / "ventoy" / "ventoy.json").exists(), "ventoy.json must NOT be written on swapped USB")

    def test_win_restore_img_revalidates_before_diskpart(self) -> None:
        dev_a = _make_dev(r"\\.\PhysicalDrive2", "SN-WIN-A")
        dev_b = _make_dev(r"\\.\PhysicalDrive2", "SN-WIN-B")
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "backup.img"
            img.write_bytes(b"BOOT" * 1024)
            job = {
                "action": "usb_restore_img",
                "device": r"\\.\PhysicalDrive2",
                "image_path": str(img),
                "expected_device_identity": build_device_identity(dev_a),
            }
            with (
                mock.patch.object(win_backend, "is_windows_admin", return_value=True),
                mock.patch.object(win_backend, "validate_windows_target", side_effect=[(dev_a, 2), (dev_b, 2)]) as m_val,
                mock.patch.object(win_backend, "_run_diskpart") as m_dp,
                mock.patch.object(win_backend, "_write_raw_windows_disk") as m_wr,
            ):
                with self.assertRaises(SafetyViolationError):
                    win_backend.execute_win_toolbox(job, False, lambda *a, **k: None, lambda *a, **k: None, lambda *a: None)
                self.assertGreaterEqual(m_val.call_count, 2)
                m_dp.assert_not_called()
                m_wr.assert_not_called()

    def test_win_destructive_badblocks_revalidates_before_diskpart(self) -> None:
        dev_a = _make_dev(r"\\.\PhysicalDrive2", "SN-WIN-A")
        dev_b = _make_dev(r"\\.\PhysicalDrive2", "SN-WIN-B")
        job = {
            "action": "usb_badblocks",
            "device": r"\\.\PhysicalDrive2",
            "destructive": True,
            "expected_device_identity": build_device_identity(dev_a),
        }
        with (
            mock.patch.object(win_backend, "is_windows_admin", return_value=True),
            mock.patch.object(win_backend, "validate_windows_target", side_effect=[(dev_a, 2), (dev_b, 2)]) as m_val,
            mock.patch.object(win_backend, "_run_diskpart") as m_dp,
            mock.patch.object(win_backend, "_write_raw_windows_disk") as m_wr,
        ):
            with self.assertRaises(SafetyViolationError):
                win_backend.execute_win_toolbox(job, False, lambda *a, **k: None, lambda *a, **k: None, lambda *a: None)
            self.assertGreaterEqual(m_val.call_count, 2)
            m_dp.assert_not_called()
            m_wr.assert_not_called()

    def test_win_ventoy_apply_revalidates_before_remove_and_write(self) -> None:
        dev_a = _make_dev(r"\\.\PhysicalDrive2", "SN-WIN-A")
        dev_b = _make_dev(r"\\.\PhysicalDrive2", "SN-WIN-B")
        with tempfile.TemporaryDirectory() as tmp:
            mnt = Path(tmp) / "vroot"
            mnt.mkdir()
            keep_iso = mnt / "keep.iso"
            keep_iso.write_bytes(b"ISO-DATA" * 64)
            job = {
                "action": "ventoy_apply",
                "device": r"\\.\PhysicalDrive2",
                "expected_device_identity": build_device_identity(dev_a),
                "remove_isos": ["/keep.iso"],
                "add_isos": [],
                "ventoy_config": {},
            }
            orig_path = win_backend.Path

            def _fake_path(arg):
                if str(arg) == "Z:\\":
                    return mnt
                return orig_path(arg)

            with (
                mock.patch.object(win_backend, "is_windows_admin", return_value=True),
                mock.patch.object(win_backend, "validate_windows_target", side_effect=[(dev_a, 2), (dev_b, 2)]) as m_val,
                mock.patch.object(win_backend, "_get_disk_partitions_win", return_value=[{"Label": "Ventoy", "DriveLetter": "Z", "PartitionNumber": 1}]),
                mock.patch.object(win_backend, "Path", side_effect=_fake_path),
            ):
                with self.assertRaises(SafetyViolationError):
                    win_backend.execute_win_ventoy(
                        job,
                        False,
                        lambda *a, **k: None,
                        lambda *a, **k: None,
                        lambda *a: None,
                        lambda *a, **k: None,
                    )
                self.assertGreaterEqual(m_val.call_count, 2)
                self.assertTrue(keep_iso.is_file(), "ISO on swapped Windows USB must NOT be deleted")
                self.assertFalse((mnt / "ventoy" / "ventoy.json").exists())


@unittest.skipUnless(_has_pyqt6_gui(), "PyQt6 GUI unavailable")
class R3WinIdentityAndLauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_win_confirm_destroy_dialog_requires_explicit_empty_serial_ack(self) -> None:
        from bootforge_win.dialogs import ConfirmDestroyDialog

        confirmed = []
        dev_no_sn = {"path": r"\\.\PhysicalDrive2", "model": "Generic USB", "size_bytes": 16 * 1024**3, "serial": ""}
        dlg = ConfirmDestroyDialog(
            device=dev_no_sn,
            operation_title="Flash",
            detail_msg="test.iso",
            on_confirmed=lambda: confirmed.append(True),
        )
        dlg._txt_confirm.setText("EFFACER")
        self.assertFalse(
            dlg._btn_exec.isEnabled(),
            "Confirm button MUST stay disabled when serial is empty until user explicitly acknowledges undetectable swap",
        )
        dlg._accept_and_run()
        self.assertEqual(confirmed, [], "Confirmation MUST NOT fire without explicit empty-serial acknowledgment")

        chk = getattr(dlg, "_chk_empty_serial", None)
        self.assertIsNotNone(chk, "ConfirmDestroyDialog must expose an explicit empty-serial acknowledgment checkbox")
        chk.setChecked(True)
        self.assertTrue(dlg._btn_exec.isEnabled())
        dlg._accept_and_run()
        self.assertEqual(confirmed, [True])

    def test_win_ventoy_apply_requires_explicit_empty_serial_dialog(self) -> None:
        from bootforge_win import views_ventoy
        from bootforge_win.views_ventoy import MultiBootWinView

        dev_no_sn = {
            "path": r"\\.\PhysicalDrive2",
            "model": "Generic USB",
            "size_bytes": 16 * 1024**3,
            "serial": "",
            "vendor": "Gen",
            "vid_pid": "",
            "ventoy_detected": True,
            "is_system_disk": False,
        }
        started_jobs = []
        toasts = []
        view = MultiBootWinView(
            get_device=lambda: dev_no_sn,
            is_busy=lambda: False,
            on_start_job=lambda job, dr: started_jobs.append((job, dr)),
            on_log=lambda *_: None,
            on_toast=lambda m: toasts.append(m),
        )
        view._action_mode = "ventoy_apply"

        # 1. Must present an explicit empty-serial dialog (ConfirmEmptySerialDialog) and NOT toast device_swapped_error silently
        shown = []

        def _fake_dialog(device, on_confirmed, parent=None):
            shown.append(device)
            dlg = mock.MagicMock()
            dlg.exec.side_effect = lambda: on_confirmed()
            return dlg

        with mock.patch.object(views_ventoy, "ConfirmEmptySerialDialog", side_effect=_fake_dialog, create=True):
            view._trigger_ventoy(dry_run=False)
        self.assertEqual(len(shown), 1, "ventoy_apply on empty-serial drive must present explicit empty-serial dialog")
        self.assertEqual(len(started_jobs), 1, "After explicit empty-serial confirmation, ventoy_apply must start")
        self.assertTrue(started_jobs[0][0]["allow_empty_serial"])
        self.assertEqual(toasts, [])

    def test_win_ventoy_on_device_changed_invalidates_same_path_different_serial(self) -> None:
        from bootforge_win.views_ventoy import MultiBootWinView

        dev_a = {
            "path": r"\\.\PhysicalDrive2",
            "model": "USB",
            "size_bytes": 16 * 1024**3,
            "serial": "SER-AAA",
            "vendor": "Gen",
            "vid_pid": "",
            "ventoy_detected": True,
            "is_system_disk": False,
        }
        dev_b = {**dev_a, "serial": "SER-BBB"}
        cur = [dev_a]
        view = MultiBootWinView(
            get_device=lambda: cur[0],
            is_busy=lambda: False,
            on_start_job=lambda *_: None,
            on_log=lambda *_: None,
            on_toast=lambda *_: None,
        )
        with mock.patch.object(view, "_read_usb_state") as m_read:
            view.on_device_changed()
            m_read.assert_called_once()
            view._entries = [
                {"rel_path": "/old_usb.iso", "name": "old_usb.iso", "source_path": None, "on_usb": True, "size_bytes": 100, "os_hint": "linux", "alias": "", "default_img": False, "unattend_profile": "none"},
                {"rel_path": "/local_new.iso", "name": "local_new.iso", "source_path": "/tmp/local_new.iso", "on_usb": False, "size_bytes": 200, "os_hint": "linux", "alias": "", "default_img": False, "unattend_profile": "none"},
            ]
            view._remove_relpaths.append("/old_usb.iso")
            gen_before = view._scan_gen

            # Swap to a DIFFERENT physical drive on the EXACT SAME PATH
            cur[0] = dev_b
            view.on_device_changed()

            self.assertGreater(view._scan_gen, gen_before, "Swapping drive on same path must bump _scan_gen")
            self.assertEqual(m_read.call_count, 2, "Swapping drive on same path must re-read Ventoy state")
            self.assertFalse(any(e.get("on_usb") for e in view._entries), "Old drive on_usb entries must be cleared")
            self.assertEqual(list(view._remove_relpaths), [], "Queued deletions from old drive must be cleared")

    def test_win_start_engine_job_and_views_honor_false_return(self) -> None:
        from bootforge_win.views_toolbox import ToolboxWinView
        from bootforge_win.window import BootForgeMainWindow

        with (
            mock.patch.object(BootForgeMainWindow, "refresh_devices"),
            mock.patch.object(BootForgeMainWindow, "_schedule_startup_update_check"),
        ):
            win = BootForgeMainWindow()
            toasts = []
            win.show_toast = lambda msg, **kw: toasts.append(msg)
            win._lbl_status_badge.setText(t("status_badge_ready"))
            win._btn_cancel.setVisible(False)
            win._progress_bar.setVisible(False)

            with (
                mock.patch.object(win._task_ctrl, "is_busy", return_value=False),
                mock.patch.object(win._task_ctrl, "run_engine_job", return_value=False),
            ):
                res = win.start_engine_job({"action": "flash_direct", "device": r"\\.\PhysicalDrive2"}, False)

            self.assertFalse(res)
            self.assertFalse(win._btn_cancel.isVisible(), "Cancel button must not be left visible when run_engine_job returns False")
            self.assertNotEqual(win._lbl_status_badge.text(), t("status_badge_running"))
            self.assertTrue(any(t("app_job_busy") in m for m in toasts))

            # Toolbox hash check honors False return
            tb_toasts = []
            ctrl = mock.MagicMock()
            ctrl.is_busy.return_value = False
            ctrl.run_hash_check.return_value = False
            tb = ToolboxWinView(
                get_device=lambda: None,
                task_ctrl=ctrl,
                on_start_job=lambda *_: None,
                on_log=lambda *_: None,
                on_toast=lambda m: tb_toasts.append(m),
            )
            with tempfile.NamedTemporaryFile() as tf:
                tb._txt_hash_file.setText(tf.name)
                tb._lbl_hash_result.setText("IDLE")
                tb._run_hash_check()
                self.assertEqual(tb._lbl_hash_result.text(), "IDLE", "Hash status must not say running when run_hash_check returns False")
                self.assertTrue(any(t("app_job_busy") in m for m in tb_toasts))


@unittest.skipUnless(_has_gtk4_adw(), "GTK4/Adw unavailable")
class R3GtkIdentityAndLauncherTests(unittest.TestCase):
    def test_gtk_ventoy_on_device_changed_invalidates_same_path_different_serial(self) -> None:
        from bootforge_ui.views_ventoy import MultiBootView

        dev_a = {
            "path": "/dev/sdz",
            "model": "USB",
            "size_bytes": 16 * 1024**3,
            "serial": "SER-AAA",
            "vendor": "Gen",
            "vid_pid": "",
            "ventoy_detected": True,
            "is_system_disk": False,
        }
        dev_b = {**dev_a, "serial": "SER-BBB"}
        cur = [dev_a]
        read_calls = []

        stub = mock.MagicMock()
        stub._get_device = lambda: cur[0]
        stub._last_read_device = ""
        stub._last_read_device_id = None
        stub._scan_gen = 0
        stub._entries = []
        stub._remove_relpaths = []
        stub._read_usb_state = lambda notify=False: read_calls.append(cur[0]["serial"])
        stub._on_device_changed_reset = mock.MagicMock()
        stub._rebuild_queue_list = mock.MagicMock()

        MultiBootView.on_device_changed(stub)
        self.assertEqual(read_calls, ["SER-AAA"])
        stub._entries = [
            {"rel_path": "/old_usb.iso", "on_usb": True},
            {"rel_path": "/local.iso", "on_usb": False},
        ]
        stub._remove_relpaths = ["/old_usb.iso"]
        gen_before = stub._scan_gen

        cur[0] = dev_b
        MultiBootView.on_device_changed(stub)

        self.assertGreater(stub._scan_gen, gen_before, "GTK Ventoy on_device_changed must bump _scan_gen on same-path serial swap")
        self.assertEqual(read_calls, ["SER-AAA", "SER-BBB"], "GTK Ventoy must re-read state on same-path serial swap")
        self.assertFalse(any(e.get("on_usb") for e in stub._entries), "GTK Ventoy must purge old on_usb entries on serial swap")
        self.assertEqual(list(stub._remove_relpaths), [], "GTK Ventoy must clear queued removals on serial swap")

    def test_gtk_start_engine_job_and_views_honor_false_return(self) -> None:
        from bootforge_ui.views_catalog import CatalogView
        from bootforge_ui.views_toolbox import ToolboxView
        from bootforge_ui.window import BootForgeWindow

        # 1. BootForgeWindow.start_engine_job
        win = mock.MagicMock()
        win._simple_mode = False
        win._proc = mock.MagicMock()
        win._proc.is_busy.return_value = False
        win._proc.run_engine_job.return_value = False
        toasts = []
        win.show_toast = lambda m: toasts.append(m)
        res = BootForgeWindow.start_engine_job(win, {"action": "flash_direct", "device": "/dev/sdz"}, False)
        self.assertFalse(res)
        win._btn_cancel.set_visible.assert_not_called()
        win._set_status_badge.assert_not_called()
        self.assertTrue(any(t("app_job_busy") in m for m in toasts))

        # 2. CatalogView._start_download
        cat = mock.MagicMock()
        cat._proc = mock.MagicMock()
        cat._proc.is_busy.return_value = False
        cat._proc.run_catalog_download.return_value = False
        cat._dest_dir = "/tmp"
        busy_events = []
        cat_toasts = []
        cat._on_busy_change = lambda b: busy_events.append(b)
        cat._on_toast = lambda m: cat_toasts.append(m)
        CatalogView._start_download(cat, {"id": "ubuntu", "url": "https://example.com/a.iso", "name": "Ubuntu"})
        self.assertNotEqual(busy_events[-1:] if busy_events else [], [True], "Catalog must not leave busy=True on False return")
        self.assertTrue(any(t("app_job_busy") in m for m in cat_toasts))

        # 3. ToolboxView._run_hash
        tb = mock.MagicMock()
        tb._proc = mock.MagicMock()
        tb._proc.is_busy.return_value = False
        tb._proc.run_hash_check.return_value = False
        tb_busy = []
        tb_toasts = []
        tb._on_busy_change = lambda b: tb_busy.append(b)
        tb._on_toast = lambda m: tb_toasts.append(m)
        with tempfile.NamedTemporaryFile() as tf:
            tb._hash_file_entry.get_text.return_value = tf.name
            tb._expected_entry.get_text.return_value = ""
            ToolboxView._run_hash(tb)
            self.assertNotEqual(tb_busy[-1:] if tb_busy else [], [True], "Toolbox hash must not leave busy=True on False return")
            self.assertTrue(any(t("app_job_busy") in m for m in tb_toasts))

    def test_gtk_ventoy_apply_requires_explicit_empty_serial_dialog(self) -> None:
        from bootforge_ui import views_ventoy

        dev_no_sn = {
            "path": "/dev/sdz",
            "model": "Generic USB",
            "size_bytes": 16 * 1024**3,
            "serial": "",
            "vendor": "Gen",
            "vid_pid": "",
            "ventoy_detected": True,
            "is_system_disk": False,
        }
        started = []
        toasts = []
        stub = mock.MagicMock()
        stub._get_device = lambda: dev_no_sn
        stub._action_mode = "ventoy_apply"
        stub._simple_mode = True
        stub._collect_ventoy_payload.return_value = {"add_isos": [], "remove_isos": [], "ventoy_config": {}, "create_persistence": [], "unattend_profiles": []}
        stub._on_start_job = lambda job, dr: started.append((job, dr))
        stub._on_toast = lambda m: toasts.append(m)

        shown = []

        def _fake_empty_sn_dlg(parent, dev, on_confirmed):
            shown.append(dev)
            on_confirmed()

        with mock.patch.object(views_ventoy, "present_confirm_empty_serial_dialog", side_effect=_fake_empty_sn_dlg, create=True):
            views_ventoy.MultiBootView._trigger_ventoy(stub, dry_run=False)
        self.assertEqual(len(shown), 1, "GTK ventoy_apply on empty-serial drive must present explicit empty-serial dialog")
        self.assertEqual(len(started), 1)
        self.assertTrue(started[0][0]["allow_empty_serial"])
        self.assertEqual(toasts, [])


if __name__ == "__main__":
    unittest.main()
