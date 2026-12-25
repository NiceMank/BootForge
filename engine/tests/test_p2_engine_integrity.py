"""Regression tests for P2-1 (Ventoy pre-check/atomic copy), P2-2 (Win hash cancel),
P2-3 (strict Content-Length & cap), and P2-5 (copy_tree_with_progress logging/case/fsync)."""

from __future__ import annotations

import hashlib
import io
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from engine import bootforge_engine, net_security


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


class P2NetSecurityStrictLengthTests(unittest.TestCase):
    """P2-3: Strict Content-Length parsing, stream cap, and 100% only after SHA-256."""

    def _download_with(self, data: bytes, headers: dict[str, str], **kwargs):
        url = "https://example.org/file.iso"
        opener = mock.MagicMock()
        opener.open.return_value = _FakeResp(data, url, headers)
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "file.iso"
            with mock.patch.object(net_security, "build_https_opener", return_value=opener):
                return net_security.download_https_atomic(url, dest, allowed_hosts={"example.org"}, **kwargs)

    def test_malformed_content_length_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self._download_with(b"abc", {"Content-Length": "abc"})

    def test_negative_content_length_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self._download_with(b"abc", {"Content-Length": "-5"})

    def test_stream_exceeding_content_length_rejected(self) -> None:
        with self.assertRaises(OSError):
            self._download_with(b"0123456789", {"Content-Length": "4"})

    def test_stream_exceeding_max_bytes_without_header_rejected(self) -> None:
        with self.assertRaises(OSError):
            self._download_with(b"X" * 100, {}, max_bytes=32)

    def test_progress_100_not_emitted_when_sha256_fails(self) -> None:
        seen_done: list[tuple[int, int]] = []
        wrong_sha = "0" * 64
        with self.assertRaises(ValueError):
            self._download_with(
                b"hello world",
                {"Content-Length": "11"},
                expected_sha256=wrong_sha,
                progress_cb=lambda rec, tot, _spd: seen_done.append((rec, tot)),
            )
        # Must NOT have emitted (11, 11) before SHA-256 verification failed!
        self.assertNotIn((11, 11), seen_done, "100% progress must only be emitted AFTER SHA-256 passes!")


class P2VentoyPrecheckAndAtomicCopyTests(unittest.TestCase):
    """P2-1: Ventoy source validation, basename collision error, net space accounting, atomic copy."""

    def test_validate_ventoy_add_isos_rejects_missing_and_collisions(self) -> None:
        self.assertTrue(
            hasattr(bootforge_engine, "validate_and_plan_ventoy_isos"),
            "engine must expose validate_and_plan_ventoy_isos() pre-check before any mutation",
        )
        with tempfile.TemporaryDirectory() as td:
            vroot = Path(td) / "usb"
            vroot.mkdir()
            d1 = Path(td) / "a"
            d2 = Path(td) / "b"
            d1.mkdir()
            d2.mkdir()
            iso1 = d1 / "ubuntu.iso"
            iso2 = d2 / "ubuntu.iso"
            iso1.write_bytes(b"1" * 100)
            iso2.write_bytes(b"2" * 100)

            # Missing source -> FileNotFoundError
            with self.assertRaises(FileNotFoundError):
                bootforge_engine.validate_and_plan_ventoy_isos([str(Path(td) / "missing.iso")], [], vroot, free_bytes=10000)

            # Duplicate basename collision -> ValueError
            with self.assertRaises(ValueError):
                bootforge_engine.validate_and_plan_ventoy_isos([str(iso1), str(iso2)], [], vroot, free_bytes=10000)

    def test_copy_with_progress_is_atomic_and_preserves_old_file_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "new.iso"
            src.write_bytes(b"NEWDATA" * 100)
            dst = Path(td) / "target.iso"
            dst.write_bytes(b"OLD_GOOD_ISO")

            def fail_emit(*_a, **_k):
                raise RuntimeError("mid-copy interruption")

            with mock.patch.object(bootforge_engine, "emit_progress", side_effect=fail_emit):
                with self.assertRaises(RuntimeError):
                    bootforge_engine.copy_with_progress(src, dst, 0.0, 100.0, "test")

            self.assertEqual(dst.read_bytes(), b"OLD_GOOD_ISO", "Existing ISO must NOT be truncated on interrupted copy!")


class P2CopyTreeSafetyTests(unittest.TestCase):
    """P2-5: copy_tree_with_progress logs skipped entries, detects FAT case collisions, fsyncs before 100%."""

    @unittest.skipUnless(os.name == "posix", "Symlinks POSIX et FS sensible à la casse requis")
    def test_copy_tree_reports_skipped_symlinks_and_detects_case_collision(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            dst = Path(td) / "dst"
            src.mkdir()
            dst.mkdir()
            (src / "good.txt").write_bytes(b"ok")
            os.symlink(src / "good.txt", src / "link.txt")

            logs: list[tuple[str, str]] = []
            with mock.patch.object(bootforge_engine, "emit_log", side_effect=lambda lvl, msg: logs.append((lvl, msg))):
                with mock.patch.object(bootforge_engine, "emit_progress"):
                    bootforge_engine.copy_tree_with_progress(src, dst, 0.0, 100.0)

            self.assertTrue(
                any("link.txt" in msg for _lvl, msg in logs),
                "Skipped symlinks must be logged explicitly (never silent)!",
            )

            # Case collision check
            src2 = Path(td) / "src2"
            dst2 = Path(td) / "dst2"
            src2.mkdir()
            dst2.mkdir()
            (src2 / "README.txt").write_bytes(b"A")
            (src2 / "readme.txt").write_bytes(b"B")
            with mock.patch.object(bootforge_engine, "emit_progress"):
                with self.assertRaises(ValueError):
                    bootforge_engine.copy_tree_with_progress(src2, dst2, 0.0, 100.0, check_case_collisions=True)


class P2WinHashCancelTests(unittest.TestCase):
    """P2-2: Windows compute_hashes wires cancel_check and stops mid-hash."""

    @unittest.skipUnless(
        __import__("engine.tests._guards", fromlist=["has_pyqt6_gui"]).has_pyqt6_gui(),
        "PyQt6 GUI non disponible dans cet environnement",
    )
    def test_win_hash_check_cancels_mid_stream(self) -> None:
        from PyQt6.QtCore import Qt, QCoreApplication
        from bootforge_win import backend as win_backend

        _app = QCoreApplication.instance() or QCoreApplication([])
        ctrl = win_backend.WinTaskController()
        done_ev = threading.Event()
        result_box: list[tuple[object, str]] = []
        cancel_seen_inside = threading.Event()

        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "big.iso"
            f.write_bytes(b"Z" * (4 * 1024 * 1024))

            def fake_compute(path, algorithms=None, expected_hash=None, progress_cb=None, cancel_check=None):
                self.assertIsNotNone(cancel_check, "compute_hashes MUST receive cancel_check!")
                if progress_cb:
                    progress_cb(1024, 4 * 1024 * 1024, 1024.0)
                if cancel_check():
                    cancel_seen_inside.set()
                    raise InterruptedError("Hash cancelled mid-stream")
                return {"sha256": "deadbeef"}

            def on_tel(ev: dict) -> None:
                if ev.get("stage") == "hash":
                    ctrl.cancel()

            ctrl.telemetry.connect(on_tel, Qt.ConnectionType.DirectConnection)
            ctrl.hash_done.connect(lambda res, err: (result_box.append((res, err)), done_ev.set()), Qt.ConnectionType.DirectConnection)

            with mock.patch.object(win_backend, "compute_hashes", side_effect=fake_compute):
                ctrl.run_hash_check(str(f), "")
                self.assertTrue(done_ev.wait(timeout=5.0))

        self.assertTrue(cancel_seen_inside.is_set(), "cancel_check must flip True mid-hash")
        self.assertIsNone(result_box[0][0], "Cancelled hash must NOT return a completed result")
        self.assertIn("cancel", result_box[0][1].lower())


if __name__ == "__main__":
    unittest.main()
