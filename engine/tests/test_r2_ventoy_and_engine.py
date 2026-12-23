"""Round 2 behavioral regression tests for R2-5 (Ventoy peak/hash/dedup) and R2-6 (P2-3, P2-4, P2-5, P2-9)."""

from __future__ import annotations

import errno
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, catalog, net_security, proc_control


class _FakeResp(io.BytesIO):
    def __init__(self, data: bytes, url: str, headers: dict[str, str]):
        super().__init__(data)
        self._url = url
        self.headers = headers

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class R2VentoyAccountingTests(unittest.TestCase):
    """R2-5: Ventoy atomic peak, content-verified identical, deduped remove_isos, human-readable ENOSPC."""

    def test_atomic_peak_rejects_replace_without_space_for_temp_copy(self) -> None:
        """Counterexample R2-5: dst=90, src=100, free=10 must FAIL ENOSPC because .part + old dst coexist."""
        with tempfile.TemporaryDirectory() as td:
            vroot = Path(td) / "usb"
            vroot.mkdir()
            src = Path(td) / "ubuntu.iso"
            src.write_bytes(b"N" * 100)
            (vroot / "ubuntu.iso").write_bytes(b"O" * 90)
            with self.assertRaises(OSError) as ctx:
                bootforge_engine.validate_and_plan_ventoy_isos([str(src)], [], vroot, free_bytes=10)
            self.assertEqual(ctx.exception.errno, errno.ENOSPC)
            # Human-readable bytes, not truncated "0 Mo"
            self.assertNotIn("0 Mo nets requis", str(ctx.exception))

    def test_same_size_different_content_not_treated_as_identical(self) -> None:
        """Counterexample R2-5: dst=100 ('A'), src=100 ('B'), free=0 must NOT silently accept."""
        with tempfile.TemporaryDirectory() as td:
            vroot = Path(td) / "usb"
            vroot.mkdir()
            src = Path(td) / "test.iso"
            src.write_bytes(b"B" * 100)
            (vroot / "test.iso").write_bytes(b"A" * 100)
            with self.assertRaises(OSError) as ctx:
                bootforge_engine.validate_and_plan_ventoy_isos([str(src)], [], vroot, free_bytes=0)
            self.assertEqual(ctx.exception.errno, errno.ENOSPC)

    def test_duplicate_remove_isos_not_double_counted(self) -> None:
        """Counterexample R2-5: remove_isos=['old.iso','old.iso'] (1000B) must NOT reclaim 2000B."""
        with tempfile.TemporaryDirectory() as td:
            vroot = Path(td) / "usb"
            vroot.mkdir()
            (vroot / "old.iso").write_bytes(b"X" * 1000)
            src = Path(td) / "new.iso"
            src.write_bytes(b"Y" * 1500)
            with self.assertRaises(OSError) as ctx:
                bootforge_engine.validate_and_plan_ventoy_isos(
                    [str(src)], ["old.iso", "old.iso"], vroot, free_bytes=100
                )
            self.assertEqual(ctx.exception.errno, errno.ENOSPC)

    def test_ventoy_install_prechecks_space_before_format(self) -> None:
        """Counterexample R2-5: ventoy_install with ISO bigger than drive must fail ENOSPC before download/format."""
        from engine.disk_utils import BlockDeviceInfo, build_device_identity

        small = BlockDeviceInfo(
            name="sdz",
            path="/dev/sdz",
            size_bytes=512 * 1024 * 1024,
            model="SmallUSB",
            vendor="Test",
            serial="S123",
            transport="usb",
            removable=True,
            read_only=False,
            hotplug=True,
            pttype="gpt",
            usb_speed_mbps=None,
            vid_pid="1234:5678",
            is_system_disk=False,
            system_reasons=[],
            ventoy_detected=False,
            partitions=[],
        )
        with tempfile.TemporaryDirectory() as td:
            big_iso = Path(td) / "big.iso"
            with open(big_iso, "wb") as f:
                f.truncate(700 * 1024 * 1024)
            job = {
                "action": "ventoy_install",
                "device": "/dev/sdz",
                "expected_device_identity": build_device_identity(small),
                "add_isos": [str(big_iso)],
            }
            with (
                mock.patch.object(bootforge_engine, "validate_target_device", return_value=small),
                mock.patch.object(bootforge_engine, "download_and_extract_ventoy") as mock_dl,
            ):
                with self.assertRaises(OSError) as ctx:
                    bootforge_engine.execute_ventoy_operation(job, dry_run=False)
                self.assertEqual(ctx.exception.errno, errno.ENOSPC)
                mock_dl.assert_not_called()


class R2EngineReservesTests(unittest.TestCase):
    """R2-6: P2-3, P2-4, P2-5, P2-9 probes."""

    def _dl(self, data: bytes, headers: dict[str, str], **kwargs):
        url = "https://example.org/test.iso"
        opener = mock.MagicMock()
        opener.open.return_value = _FakeResp(data, url, headers)
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "test.iso"
            with mock.patch.object(net_security, "build_https_opener", return_value=opener):
                return net_security.download_https_atomic(url, dest, allowed_hosts={"example.org"}, **kwargs)

    def test_p2_3_content_length_zero_with_nonempty_body_rejected(self) -> None:
        with self.assertRaises(OSError):
            self._dl(b"hello", {"Content-Length": "0"})

    def test_p2_3_empty_content_length_header_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self._dl(b"hello", {"Content-Length": ""})

    def test_p2_3_progress_100_emitted_after_os_replace(self) -> None:
        events: list[str] = []
        orig_replace = os.replace

        def track_replace(src, dst):
            events.append("replace")
            return orig_replace(src, dst)

        with mock.patch.object(net_security.os, "replace", side_effect=track_replace):
            self._dl(
                b"hello world",
                {"Content-Length": "11"},
                progress_cb=lambda rec, tot, _spd: events.append(f"prog:{rec}/{tot}"),
            )
        self.assertIn("replace", events)
        self.assertIn("prog:11/11", events)
        self.assertLess(events.index("replace"), events.index("prog:11/11"))

    def test_p2_4_gzip_backup_precheck_rejects_incompressible_insufficient_space(self) -> None:
        """Counterexample R2-6/P2-4: random 200_000 bytes with free=60_000 must fail ENOSPC."""
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "dev.bin"
            dst = Path(td) / "out.img.gz"
            src.write_bytes(os.urandom(200_000))
            fake_usage = mock.MagicMock(free=60_000)
            with mock.patch("shutil.disk_usage", return_value=fake_usage):
                with self.assertRaises(OSError) as ctx:
                    proc_control.write_backup_stream_atomic(
                        str(src), str(dst), expected_total_bytes=200_000, compress_gz=True
                    )
                self.assertEqual(ctx.exception.errno, errno.ENOSPC)

    def test_p2_4_backup_zero_expected_total_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "dev.bin"
            dst = Path(td) / "out.img"
            src.write_bytes(b"1234")
            with self.assertRaises(ValueError):
                proc_control.write_backup_stream_atomic(str(src), str(dst), expected_total_bytes=0)

    @unittest.skipUnless(os.name == "posix", "Système de fichiers sensible à la casse requis")
    def test_p2_5_copy_tree_detects_directory_case_collision(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            dst = Path(td) / "dst"
            (src / "Dir").mkdir(parents=True)
            (src / "dir").mkdir(parents=True)
            (src / "Dir" / "a.txt").write_bytes(b"1")
            (src / "dir" / "b.txt").write_bytes(b"2")
            dst.mkdir()
            with mock.patch.object(bootforge_engine, "emit_progress"):
                with self.assertRaises(ValueError):
                    bootforge_engine.copy_tree_with_progress(src, dst, 0.0, 100.0, check_case_collisions=True)

    def test_p2_5_copy_tree_preserves_empty_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            dst = Path(td) / "dst"
            (src / "empty_sub").mkdir(parents=True)
            (src / "file.txt").write_bytes(b"ok")
            dst.mkdir()
            with mock.patch.object(bootforge_engine, "emit_progress"):
                bootforge_engine.copy_tree_with_progress(src, dst, 0.0, 100.0)
            self.assertTrue((dst / "empty_sub").is_dir(), "Empty directory must be preserved!")

    def test_p2_9_invalid_size_bytes_is_corrupted_not_silently_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            item = {"id": "demo", "url": "https://example.org/demo.iso", "size_bytes": "not-an-int"}
            (Path(td) / "demo.iso").write_bytes(b"X" * 2048)
            path, status = catalog.inspect_local_catalog_file(item, td)
            self.assertEqual(path, "")
            self.assertEqual(status, "corrupted")


if __name__ == "__main__":
    unittest.main()
