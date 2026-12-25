from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class R3CiPlatformAndGuiGuardTests(unittest.TestCase):
    """R3-6: Behavioral proof that missing libEGL and non-POSIX hosts skip cleanly (never ERROR)."""

    def test_missing_libegl_on_qtgui_skips_cleanly_without_error(self) -> None:
        """Counterexample R3-6: PyQt6.QtCore present, PyQt6.QtGui fails with missing libEGL.so.1 -> 0 errors."""
        script = r"""
import importlib.abc
import importlib.machinery
import importlib.util
import sys
import unittest

_REAL_PYQT6 = importlib.util.find_spec("PyQt6") is not None

class _FakeLoader(importlib.abc.Loader):
    def create_module(self, spec):
        import types
        m = types.ModuleType(spec.name)
        if spec.name == "PyQt6":
            m.__path__ = []
        return m
    def exec_module(self, module):
        pass

class _BlockQtGui(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname in ("PyQt6.QtGui", "PyQt6.QtWidgets"):
            raise ImportError("libEGL.so.1: cannot open shared object file: No such file or directory")
        if not _REAL_PYQT6 and fullname in ("PyQt6", "PyQt6.QtCore"):
            return importlib.machinery.ModuleSpec(fullname, _FakeLoader(), is_package=(fullname == "PyQt6"))
        return None

sys.meta_path.insert(0, _BlockQtGui())

for k in list(sys.modules):
    if k == "PyQt6" or k.startswith("PyQt6."):
        del sys.modules[k]

mods = [
    "engine.tests.test_p1_safety",
    "engine.tests.test_p2_threads_and_hotplug",
    "engine.tests.test_p2_engine_integrity",
    "engine.tests.test_r2_write_cancel",
    "engine.tests.test_r2_hotplug_and_update",
]

loader = unittest.TestLoader()
suite = unittest.TestSuite()
for m in mods:
    suite.addTests(loader.loadTestsFromName(m))

pyqt_suite = unittest.TestSuite()
def _collect(s):
    for item in s:
        if isinstance(item, unittest.TestSuite):
            _collect(item)
        else:
            name = item.id().lower()
            if any(tok in name for tok in ("win", "async_helper", "uac", "qt")):
                pyqt_suite.addTest(item)
_collect(suite)

runner = unittest.TextTestRunner(verbosity=0)
res = runner.run(pyqt_suite)
print(f"RUN={res.testsRun} SKIP={len(res.skipped)} FAIL={len(res.failures)} ERR={len(res.errors)}")
for tc, tb in res.errors + res.failures:
    print("BAD:", tc.id(), tb.splitlines()[-1])
sys.exit(0 if (len(res.errors) == 0 and len(res.failures) == 0 and len(res.skipped) > 0) else 1)
"""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"PyQt6 tests must skip cleanly when libEGL/QtGui is missing, got rc={proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_non_posix_host_skips_posix_signal_and_killpg_tests_cleanly(self) -> None:
        """Counterexample R3-6: POSIX-only signal/killpg tests must skip on Windows (os.name='nt'), never ERROR."""
        script = r"""
import os
import shutil  # noqa: F401 - pre-import stdlib before simulating Windows os.name
import subprocess  # noqa: F401
import sys
import tempfile  # noqa: F401
import unittest

os.name = "nt"

loader = unittest.TestLoader()
suite = unittest.TestSuite()
suite.addTests(loader.loadTestsFromName("engine.tests.test_r2_proc_and_cancel"))
suite.addTests(loader.loadTestsFromName("engine.tests.test_p1_safety.P1ProcessGroupRelayTests"))
suite.addTests(loader.loadTestsFromName("engine.tests.test_r3_signals"))

runner = unittest.TextTestRunner(verbosity=0)
res = runner.run(suite)
print(f"RUN={res.testsRun} SKIP={len(res.skipped)} FAIL={len(res.failures)} ERR={len(res.errors)}")
for tc, tb in res.errors + res.failures:
    print("BAD:", tc.id(), tb.splitlines()[-1])
sys.exit(0 if (len(res.errors) == 0 and len(res.failures) == 0 and len(res.skipped) == res.testsRun and res.testsRun > 0) else 1)
"""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"POSIX-only tests must ALL skip when os.name=='nt', got rc={proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_broken_gi_without_adw_skips_cleanly_without_error(self) -> None:
        """Counterexample R3-6: gi spec present but Adw typelib missing must skip GTK tests cleanly."""
        script = r"""
import importlib.abc
import importlib.machinery
import sys
import types
import unittest

class _BrokenGi(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == "gi":
            return importlib.machinery.ModuleSpec("gi", _BrokenGiLoader())
        return None

class _BrokenGiLoader(importlib.abc.Loader):
    def create_module(self, spec):
        m = types.ModuleType("gi")
        def _req(ns, ver):
            raise ValueError(f"Namespace {ns} not available")
        m.require_version = _req
        return m
    def exec_module(self, module):
        pass

sys.meta_path.insert(0, _BrokenGi())
for k in list(sys.modules):
    if k == "gi" or k.startswith("gi."):
        del sys.modules[k]

loader = unittest.TestLoader()
suite = unittest.TestSuite()
suite.addTests(loader.loadTestsFromName("engine.tests.test_p1_confirm_and_races.P1ConfirmAndRaceTests.test_gtk_controller_releases_busy_even_when_on_done_raises"))
runner = unittest.TextTestRunner(verbosity=0)
res = runner.run(suite)
print(f"RUN={res.testsRun} SKIP={len(res.skipped)} FAIL={len(res.failures)} ERR={len(res.errors)}")
for tc, tb in res.errors + res.failures:
    print("BAD:", tc.id(), tb.splitlines()[-1])
sys.exit(0 if (len(res.errors) == 0 and len(res.failures) == 0 and len(res.skipped) == 1) else 1)
"""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Broken gi without Adw must skip cleanly, got rc={proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
