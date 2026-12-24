"""Round 4 behavioral regression tests for R4-5 (cryptography guard, gi OSError on QEMU, Windows 0o600 & symlink guards)."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class R4CiGuardsTests(unittest.TestCase):
    def _run_py(self, code: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_no_cryptography_skips_cleanly_zero_errors(self) -> None:
        """Counterexample R4-5: missing cryptography must skip cleanly in test_updater & test_phase2_regression, never ERROR."""
        script = (
            "import sys, unittest\n"
            "class _BlockCrypto:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'cryptography' or name.startswith('cryptography.'):\n"
            "            raise ModuleNotFoundError('No module named cryptography')\n"
            "sys.meta_path.insert(0, _BlockCrypto())\n"
            "loader = unittest.defaultTestLoader\n"
            "suite = unittest.TestSuite([\n"
            "    loader.discover('engine/tests', pattern='test_updater.py'),\n"
            "    loader.discover('engine/tests', pattern='test_phase2_regression.py'),\n"
            "])\n"
            "res = unittest.TextTestRunner(verbosity=0).run(suite)\n"
            "print(f'RUN={res.testsRun} ERR={len(res.errors)} FAIL={len(res.failures)} SKIP={len(res.skipped)}')\n"
            "sys.exit(0 if (not res.errors and not res.failures and res.skipped) else 1)\n"
        )
        proc = self._run_py(script)
        self.assertEqual(proc.returncode, 0, f"Expected clean skips without cryptography:\n{proc.stdout}\n{proc.stderr}")

    def test_qemu_preview_skips_when_gi_raises_oserror(self) -> None:
        """Counterexample R4-5: QEMU preview test must skip cleanly if gi raises OSError (not only ImportError)."""
        script = (
            "import sys, unittest\n"
            "class _BrokenGi:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'gi' or name.startswith('gi.'):\n"
            "            raise OSError('libgirepository-1.0.so.1: cannot open shared object file')\n"
            "sys.meta_path.insert(0, _BrokenGi())\n"
            "suite = unittest.defaultTestLoader.loadTestsFromName(\n"
            "    'engine.tests.test_phase2_regression.Phase2RegressionTests.test_qemu_preview_command_uses_pflash_for_split_ovmf_code'\n"
            ")\n"
            "res = unittest.TextTestRunner(verbosity=0).run(suite)\n"
            "print(f'RUN={res.testsRun} ERR={len(res.errors)} FAIL={len(res.failures)} SKIP={len(res.skipped)}')\n"
            "sys.exit(0 if (not res.errors and not res.failures and len(res.skipped) == 1) else 1)\n"
        )
        proc = self._run_py(script)
        self.assertEqual(proc.returncode, 0, f"QEMU test errored instead of skipping on gi OSError:\n{proc.stdout}\n{proc.stderr}")

    def test_windows_stat_0666_and_symlink_privilege_error_handled_cleanly(self) -> None:
        """Counterexample R4-5: backup 0o600 check and symlink tests must pass/skip on Windows (st_mode=0o666 or WinError 1314)."""
        # Part A: test_p1_backup when os.name='nt' and st_mode returns 0o100666 (Windows default)
        script_a = (
            "import os, unittest\n"
            "from unittest import mock\n"
            "orig_stat = os.stat\n"
            "class _WinStat:\n"
            "    def __init__(self, st):\n"
            "        self._st = st\n"
            "        self.st_mode = (st.st_mode & ~0o777) | 0o666\n"
            "    def __getattr__(self, k):\n"
            "        return getattr(self._st, k)\n"
            "from engine.tests import _guards, test_p1_backup\n"
            "suite = unittest.defaultTestLoader.loadTestsFromNames([\n"
            "    'test_linux_backup_ignores_planted_part_symlink',\n"
            "    'test_windows_backup_ignores_planted_part_symlink',\n"
            "], test_p1_backup.BackupSafetyTests)\n"
            "with mock.patch.object(_guards, 'is_posix', return_value=False), \\\n"
            "     mock.patch.object(test_p1_backup.os, 'stat', side_effect=lambda p, *a, **k: _WinStat(orig_stat(p, *a, **k))):\n"
            "    res = unittest.TextTestRunner(verbosity=0).run(suite)\n"
            "print(f'A: RUN={res.testsRun} ERR={len(res.errors)} FAIL={len(res.failures)} SKIP={len(res.skipped)}')\n"
            "raise SystemExit(0 if (not res.errors and not res.failures) else 1)\n"
        )
        proc_a = self._run_py(script_a)
        self.assertEqual(proc_a.returncode, 0, f"Backup 0o600 test failed under Windows st_mode=0o666:\n{proc_a.stdout}\n{proc_a.stderr}")

        # Part B: symlink tests when os.symlink raises OSError (Windows without SeCreateSymbolicLinkPrivilege)
        script_b = (
            "import os, unittest\n"
            "from unittest import mock\n"
            "from engine.tests import test_ui_helpers, test_security_hardening\n"
            "def _deny_symlink(*_a, **_k):\n"
            "    raise OSError(1314, 'A required privilege is not held by the client')\n"
            "suite = unittest.TestSuite([\n"
            "    test_ui_helpers.BootForgeUIHelpersTests('test_copy_tree_exclude_and_skip_symlink'),\n"
            "    test_security_hardening.SecurityHardeningTests('test_validate_target_device_resolves_symlink_trap'),\n"
            "])\n"
            "with mock.patch.object(os, 'symlink', side_effect=_deny_symlink):\n"
            "    res = unittest.TextTestRunner(verbosity=0).run(suite)\n"
            "print(f'B: RUN={res.testsRun} ERR={len(res.errors)} FAIL={len(res.failures)} SKIP={len(res.skipped)}')\n"
            "raise SystemExit(0 if (not res.errors and not res.failures and len(res.skipped) == 2) else 1)\n"
        )
        proc_b = self._run_py(script_b)
        self.assertEqual(proc_b.returncode, 0, f"Symlink tests errored instead of skipping on privilege OSError:\n{proc_b.stdout}\n{proc_b.stderr}")


if __name__ == "__main__":
    unittest.main()
