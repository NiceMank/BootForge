"""Windows async worker threads, UAC elevation runner, and Ventoy reader for BootForge."""

from __future__ import annotations

import atexit
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import weakref
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import QObject, Qt, QThread, pyqtSignal

from engine.catalog import default_downloads_dir
from engine.iso_inspector import compute_hashes
from engine.net_security import CATALOG_INITIAL_HOSTS, download_https_atomic
from engine.ventoy_manager import read_ventoy_partition_state


class _CallableWorker(QThread):
    finished_ok = pyqtSignal(object)
    finished_err = pyqtSignal(str)

    def __init__(self, fn: Callable[[], Any], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn()
            self.finished_ok.emit(res)
        except Exception as exc:
            self.finished_err.emit(str(exc))


class _CallbackBridge(QObject):
    """QObject living on the GUI thread so QueuedConnection strictly dispatches callbacks there."""

    def __init__(
        self,
        on_ok: Callable[[Any], None],
        on_err: Callable[[str], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_ok = on_ok
        self._on_err = on_err

    def dispatch_ok(self, value: Any) -> None:
        self._on_ok(value)

    def dispatch_err(self, message: str) -> None:
        self._on_err(message)


class AsyncHelper(QObject):
    """Manage background QThreads cleanly without premature GC, dispatching callbacks on GUI thread."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._threads: List[QThread] = []
        self._bridges: List[_CallbackBridge] = []
        self_ref = weakref.ref(self)

        def _on_exit() -> None:
            helper = self_ref()
            if helper is not None:
                helper.wait_all(25000)

        atexit.register(_on_exit)

    def run_fn(self, fn: Callable[[], Any], on_ok: Callable[[Any], None], on_err: Callable[[str], None]) -> None:
        t = _CallableWorker(fn, self)
        bridge = _CallbackBridge(on_ok, on_err, self)
        self._threads.append(t)
        self._bridges.append(bridge)

        def _cleanup() -> None:
            if t in self._threads:
                self._threads.remove(t)
            if bridge in self._bridges:
                self._bridges.remove(bridge)
            bridge.deleteLater()
            t.deleteLater()

        t.finished_ok.connect(bridge.dispatch_ok, Qt.ConnectionType.QueuedConnection)
        t.finished_err.connect(bridge.dispatch_err, Qt.ConnectionType.QueuedConnection)
        t.finished.connect(_cleanup, Qt.ConnectionType.QueuedConnection)
        t.start()

    def wait_all(self, timeout_ms: int = 25000) -> None:
        for t in list(self._threads):
            try:
                if t.isRunning():
                    t.wait(timeout_ms)
            except RuntimeError:
                continue


def read_ventoy_state_for_device(device: Dict[str, Any]) -> Dict[str, Any]:
    """Read existing Ventoy partition content via mounted drive letter / mountpoint."""
    parts = device.get("partitions") or []
    data_part = next(
        (p for p in parts if str(p.get("label") or "").upper() != "VTOYEFI"),
        parts[0] if parts else None,
    )
    if not data_part:
        raise RuntimeError("Aucune partition trouvée sur cette clé USB.")

    mounts = data_part.get("mountpoints") or []
    mp = mounts[0] if mounts else ""
    if not mp and sys.platform != "win32":
        from bootforge_ui.backend import read_ventoy_state_on_device

        return read_ventoy_state_on_device(device["path"])
    if not mp:
        raise RuntimeError("La partition Ventoy n'a pas de lettre de lecteur attribuée sous Windows.")
    return read_ventoy_partition_state(mp)


class WinTaskController(QObject):
    """Single active job controller for engine execution, hash verification, and ISO downloads."""

    telemetry = pyqtSignal(dict)
    job_done = pyqtSignal(bool, int, str)
    hash_done = pyqtSignal(object, str)
    download_done = pyqtSignal(bool, str)
    busy_changed = pyqtSignal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._busy = False
        self._untracked_elevated_active = False
        self._is_engine_job = False
        self._cancel_flag = threading.Event()
        self._active_proc: Optional[subprocess.Popen] = None
        self._uac_handle: Optional[int] = None
        self._uac_job_handle: Optional[int] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._cancel_channel: Optional[Any] = None

    def is_busy(self) -> bool:
        with self._lock:
            return self._busy or self._untracked_elevated_active

    def is_untracked_elevated_active(self) -> bool:
        with self._lock:
            return self._untracked_elevated_active

    def _start_worker(self, target: Callable[[], None]) -> None:
        th = threading.Thread(target=target, daemon=True)
        with self._lock:
            self._worker_thread = th
        try:
            th.start()
        except Exception:
            with self._lock:
                if self._worker_thread is th:
                    self._worker_thread = None
            raise

    def cancel(self) -> None:
        from engine.proc_control import get_global_registry, terminate_process_tree

        self._cancel_flag.set()
        with self._lock:
            proc = self._active_proc
            channel = self._cancel_channel
            is_engine = self._is_engine_job
        if is_engine:
            get_global_registry().request_cancel()
        if channel is not None:
            channel.signal_cancel()
        if proc is not None and proc.poll() is None:
            try:
                threading.Thread(
                    target=terminate_process_tree,
                    args=(proc, 1.5, 2.0),
                    daemon=True,
                ).start()
            except Exception:
                terminate_process_tree(proc, 1.5, 2.0)

    def wait_all(self, timeout_ms: int = 10000) -> bool:
        """Wait for the active job worker thread (if any) to terminate."""
        with self._lock:
            th = self._worker_thread
        if th is None or not th.is_alive() or th is threading.current_thread():
            return True
        th.join(timeout=max(0.1, timeout_ms / 1000.0))
        return not th.is_alive()

    def cancel_and_wait(
        self,
        grace_sec: float = 1.5,
        kill_wait_sec: float = 2.0,
        timeout_ms: int = 10000,
    ) -> bool:
        """Cancel active job/process (including admin/UAC), escalate to kill, and wait for thread exit."""
        from engine.proc_control import get_global_registry, terminate_job, terminate_process_tree

        self._cancel_flag.set()
        with self._lock:
            proc = self._active_proc
            channel = self._cancel_channel
            is_engine = self._is_engine_job
            uac_job = self._uac_job_handle
            uac_handle = self._uac_handle
        if is_engine:
            get_global_registry().request_cancel()
        if channel is not None:
            channel.signal_cancel()
        proc_dead = True
        if proc is not None and proc.poll() is None:
            proc_dead = terminate_process_tree(proc, grace_sec=grace_sec, kill_wait_sec=kill_wait_sec)
        if is_engine and not get_global_registry().terminate_all(grace_sec=grace_sec, kill_wait_sec=kill_wait_sec):
            proc_dead = False
        thread_done = self.wait_all(timeout_ms=timeout_ms)
        if not thread_done and uac_job:
            terminate_job(uac_job, 143)
            thread_done = self.wait_all(timeout_ms=max(1000, int(kill_wait_sec * 1000)))
        if not thread_done and uac_handle and sys.platform == "win32":
            try:
                ctypes.windll.kernel32.TerminateProcess(uac_handle, 143)
            except Exception:
                pass
            thread_done = self.wait_all(timeout_ms=max(1000, int(kill_wait_sec * 1000)))
        with self._lock:
            if self._untracked_elevated_active:
                proc_dead = False
        return proc_dead and thread_done

    def _set_busy(self, busy: bool) -> None:
        with self._lock:
            self._busy = busy
        self.busy_changed.emit(busy)

    def run_engine_job(self, job: Dict[str, Any], dry_run: bool) -> bool:
        from engine.proc_control import CancelChannel, get_global_registry, popen_new_group_kwargs, terminate_process_tree

        with self._lock:
            if self._busy or self._untracked_elevated_active:
                return False
            self._busy = True
            self._is_engine_job = True
            self._cancel_flag.clear()
            try:
                cancel_channel = CancelChannel()
            except Exception:
                self._busy = False
                self._is_engine_job = False
                self._cancel_channel = None
                raise
            self._cancel_channel = cancel_channel
        self.busy_changed.emit(True)

        def _worker() -> None:
            job_file: Optional[str] = None
            event_file: Optional[str] = None
            exit_code = 1
            msg = ""
            try:
                fd, job_file = tempfile.mkstemp(prefix="bootforge-job-", suffix=".json")
                efd, event_file = tempfile.mkstemp(prefix="bootforge-ev-", suffix=".jsonl")
                os.close(efd)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(job, f, indent=2, ensure_ascii=False)

                if self._cancel_flag.is_set():
                    exit_code = 143
                    msg = "Opération annulée avant le démarrage."
                    return

                get_global_registry().reset()
                if dry_run or sys.platform != "win32":
                    from engine.bootforge_engine import main as engine_main

                    if dry_run:
                        if self._cancel_flag.is_set():
                            exit_code = 143
                            msg = "Opération annulée avant le démarrage."
                            return
                        rc = engine_main(
                            ["run-job", "--job", job_file, "--dry-run", "--event-log", event_file, "--cancel-file", cancel_channel.path]
                        )
                        self._tail_events_once(event_file)
                        exit_code = rc
                    else:
                        cmd = [
                            sys.executable,
                            str(Path(__file__).resolve().parent.parent / "engine" / "bootforge_engine.py"),
                            "run-job",
                            "--job",
                            job_file,
                            "--cancel-file",
                            cancel_channel.path,
                        ]
                        with self._lock:
                            if self._cancel_flag.is_set():
                                exit_code = 143
                                msg = "Opération annulée avant le démarrage."
                                return
                            proc = subprocess.Popen(
                                cmd,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                text=True,
                                bufsize=1,
                                **popen_new_group_kwargs(),
                            )
                            self._active_proc = proc
                        if self._cancel_flag.is_set():
                            cancel_channel.signal_cancel()
                            terminate_process_tree(proc, grace_sec=1.5, kill_wait_sec=2.0)
                        assert proc.stdout is not None
                        for raw in proc.stdout:
                            self._emit_raw_line(raw)
                        exit_code = proc.wait()
                else:
                    from engine.win_backend import is_windows_admin

                    if self._cancel_flag.is_set():
                        exit_code = 143
                        msg = "Opération annulée avant le démarrage."
                        return

                    if is_windows_admin():
                        from engine.bootforge_engine import main as engine_main

                        rc = engine_main(
                            ["run-job", "--job", job_file, "--event-log", event_file, "--cancel-file", cancel_channel.path]
                        )
                        self._tail_events_once(event_file)
                        exit_code = rc
                    else:
                        exit_code, msg = self._run_windows_uac_elevated(job_file, event_file, cancel_channel)
            except Exception as exc:
                self.telemetry.emit({"type": "error", "code": "RUNNER_ERROR", "message": str(exc)})
                exit_code = 1
                msg = str(exc)
            finally:
                with self._lock:
                    keep_locked = self._untracked_elevated_active
                    self._active_proc = None
                    self._uac_handle = None
                    self._uac_job_handle = None
                    if not keep_locked:
                        self._cancel_channel = None
                        self._is_engine_job = False
                if not keep_locked:
                    try:
                        get_global_registry().reset(force=False)
                    except Exception:
                        pass
                    self._set_busy(False)
                    cancel_channel.cleanup()
                    for p in (job_file, event_file):
                        if p:
                            try:
                                os.unlink(p)
                            except OSError:
                                pass
                self.job_done.emit(exit_code == 0 and not keep_locked, exit_code, msg)

        try:
            self._start_worker(_worker)
        except Exception as exc:
            with self._lock:
                self._active_proc = None
                self._uac_handle = None
                self._uac_job_handle = None
                self._cancel_channel = None
                self._is_engine_job = False
            self._set_busy(False)
            cancel_channel.cleanup()
            self.job_done.emit(False, 1, str(exc))
            return False
        return True

    def _emit_raw_line(self, raw: str) -> None:
        line = raw.strip()
        if not line:
            return
        try:
            self.telemetry.emit(json.loads(line))
        except json.JSONDecodeError:
            self.telemetry.emit({"type": "log", "level": "stdout", "message": line})

    def _tail_events_once(self, event_file: str) -> None:
        try:
            with open(event_file, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    self._emit_raw_line(line)
        except OSError:
            pass

    def _run_windows_uac_elevated(
        self,
        job_file: str,
        event_file: str,
        cancel_channel: Optional[Any] = None,
    ) -> tuple[int, str]:
        """Launch hidden UAC-elevated worker and stream JSONL telemetry events live.

        - Does NOT hold _lock during ShellExecuteExW so cancel() never blocks on the UAC prompt.
        - If ShellExecuteExW returns null hProcess, keeps _untracked_elevated_active=True so no
          concurrent destructive job can launch while the untracked elevated worker may write.
        - Distinguishes WAIT_FAILED and bounds post-TerminateProcess waits (including ACCESS_DENIED
          across UAC integrity levels).
        """
        from engine.proc_control import assign_process_to_job, close_win_handle, create_kill_on_close_job, terminate_job

        cancel_arg = f' --cancel-file "{cancel_channel.path}"' if cancel_channel is not None else ""
        if getattr(sys, "frozen", False):
            exe = sys.executable
            params = f'--engine-job "{job_file}" --event-log "{event_file}"{cancel_arg}'
        else:
            launcher = str(Path(__file__).resolve().parent.parent / "bootforge")
            exe = sys.executable
            params = f'"{launcher}" --engine-job "{job_file}" --event-log "{event_file}"{cancel_arg}'

        class SHELLEXECUTEINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_ulong),
                ("fMask", ctypes.c_ulong),
                ("hwnd", ctypes.c_void_p),
                ("lpVerb", ctypes.c_wchar_p),
                ("lpFile", ctypes.c_wchar_p),
                ("lpParameters", ctypes.c_wchar_p),
                ("lpDirectory", ctypes.c_wchar_p),
                ("nShow", ctypes.c_int),
                ("hInstApp", ctypes.c_void_p),
                ("lpIDList", ctypes.c_void_p),
                ("lpClass", ctypes.c_wchar_p),
                ("hkeyClass", ctypes.c_void_p),
                ("dwHotKey", ctypes.c_ulong),
                ("hIcon", ctypes.c_void_p),
                ("hProcess", ctypes.c_void_p),
            ]

        if self._cancel_flag.is_set():
            if cancel_channel is not None:
                cancel_channel.signal_cancel()
            return 143, "Opération annulée avant élévation UAC."

        SEE_MASK_NOCLOSEPROCESS = 0x00000040
        WAIT_OBJECT_0 = 0
        WAIT_FAILED = 0xFFFFFFFF
        sei = SHELLEXECUTEINFO()
        sei.cbSize = ctypes.sizeof(SHELLEXECUTEINFO)
        sei.fMask = SEE_MASK_NOCLOSEPROCESS
        sei.lpVerb = "runas"
        sei.lpFile = exe
        sei.lpParameters = params
        sei.nShow = 0  # SW_HIDE

        # IMPORTANT: ShellExecuteExW blocks during UAC prompt; NEVER hold self._lock here!
        if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
            err = ctypes.GetLastError()
            if err == 1223:
                return 126, "Authentification administrateur Windows annulée."
            return 1, f"Impossible de lancer le worker élevé (Win32={err})."

        h_proc = sei.hProcess
        if not h_proc:
            if self._cancel_flag.is_set() and cancel_channel is not None:
                cancel_channel.signal_cancel()
            with self._lock:
                self._untracked_elevated_active = True
            err_txt = "Handle de processus élevé absent : suivi impossible, interface verrouillée par sécurité."
            self.telemetry.emit({"type": "error", "code": "UNTRACKED_ELEVATED", "message": err_txt})
            return 1, err_txt

        job_h = create_kill_on_close_job()
        if job_h:
            if not assign_process_to_job(job_h, int(h_proc)):
                close_win_handle(job_h)
                job_h = None

        with self._lock:
            self._uac_handle = int(h_proc)
            self._uac_job_handle = job_h
            cancelled_during_prompt = self._cancel_flag.is_set()

        import time as _time

        kernel32 = ctypes.windll.kernel32
        pos = 0
        exit_code_c = ctypes.c_ulong(1)
        cancel_sent_at: Optional[float] = None
        forced_terminate = False
        forced_at: Optional[float] = None
        term_refused_err: Optional[int] = None

        def _force_kill_uac() -> None:
            nonlocal forced_terminate, forced_at, term_refused_err
            if forced_terminate:
                return
            forced_terminate = True
            forced_at = _time.monotonic()
            job_ok = terminate_job(job_h, 143) if job_h else False
            term_ok = bool(kernel32.TerminateProcess(h_proc, 143))
            if not term_ok and not job_ok:
                term_refused_err = ctypes.GetLastError()

        if cancelled_during_prompt:
            if cancel_channel is not None:
                cancel_channel.signal_cancel()
            cancel_sent_at = _time.monotonic()
            # Cancelled while UAC prompt was open: terminate elevated worker immediately before it writes
            _force_kill_uac()

        try:
            while True:
                if self._cancel_flag.is_set() and h_proc:
                    if cancel_sent_at is None:
                        if cancel_channel is not None:
                            cancel_channel.signal_cancel()
                        cancel_sent_at = _time.monotonic()
                    elif (_time.monotonic() - cancel_sent_at) >= 2.5 and not forced_terminate:
                        _force_kill_uac()

                if os.path.exists(event_file):
                    with open(event_file, "r", encoding="utf-8", errors="replace") as f:
                        f.seek(pos)
                        chunk = f.read()
                        pos = f.tell()
                    for line in chunk.splitlines():
                        self._emit_raw_line(line)

                wait_rc = kernel32.WaitForSingleObject(h_proc, 120)
                if wait_rc == WAIT_OBJECT_0:
                    if os.path.exists(event_file):
                        with open(event_file, "r", encoding="utf-8", errors="replace") as f:
                            f.seek(pos)
                            for line in f:
                                self._emit_raw_line(line)
                    kernel32.GetExitCodeProcess(h_proc, ctypes.byref(exit_code_c))
                    break

                if wait_rc == WAIT_FAILED or wait_rc < 0:
                    err = ctypes.GetLastError()
                    with self._lock:
                        self._untracked_elevated_active = True
                    diag = f"Suivi du processus élevé échoué (WAIT_FAILED, Win32={err}) — interface verrouillée par sécurité."
                    self.telemetry.emit({"type": "error", "code": "UAC_WAIT_FAILED", "message": diag})
                    return 1, diag

                if forced_terminate and forced_at is not None:
                    post_limit = 1.0 if term_refused_err is not None else 3.0
                    if (_time.monotonic() - forced_at) >= post_limit:
                        with self._lock:
                            self._untracked_elevated_active = True
                        if term_refused_err is not None:
                            diag = (
                                f"Arrêt forcé TerminateProcess refusé par Windows/UAC (Win32={term_refused_err}) ; "
                                "annulation coopérative signalée, interface verrouillée par sécurité."
                            )
                        else:
                            diag = (
                                "Le worker élevé ne s'est pas arrêté dans le délai imparti après TerminateProcess ; "
                                "interface verrouillée par sécurité."
                            )
                        self.telemetry.emit({"type": "error", "code": "UAC_TERMINATE_REFUSED", "message": diag})
                        return 143, diag
        finally:
            with self._lock:
                self._uac_handle = None
                self._uac_job_handle = None
            if job_h:
                close_win_handle(job_h)
            if h_proc:
                kernel32.CloseHandle(h_proc)

        if forced_terminate:
            return 143, "Opération élevée interrompue après demande d'annulation."
        return int(exit_code_c.value), ""

    def run_hash_check(self, file_path: str, expected_hash: str) -> bool:
        with self._lock:
            if self._busy or self._untracked_elevated_active:
                return False
            self._busy = True
            self._cancel_flag.clear()
        self.busy_changed.emit(True)

        def _worker() -> None:
            res = None
            err = ""
            try:
                if self._cancel_flag.is_set():
                    raise InterruptedError("Analyse annulée.")
                res = compute_hashes(
                    file_path,
                    algorithms=["sha256", "sha1", "md5"],
                    expected_hash=expected_hash.strip() or None,
                    cancel_check=self._cancel_flag.is_set,
                    progress_cb=lambda done, tot, spd: self.telemetry.emit(
                        {
                            "type": "progress",
                            "percent": round((done / max(tot, 1)) * 100.0, 1),
                            "stage": "hash",
                            "speed_bps": spd,
                            "message": f"Analyse : {done // (1024**2)} / {tot // (1024**2)} Mo",
                        }
                    ),
                )
            except Exception as exc:
                err = str(exc)
            finally:
                self._set_busy(False)
                self.hash_done.emit(res, err)

        try:
            self._start_worker(_worker)
        except Exception as exc:
            self._set_busy(False)
            self.hash_done.emit(None, str(exc))
            return False
        return True

    def run_catalog_download(self, item: Dict[str, str], dest_dir: str) -> bool:
        with self._lock:
            if self._busy or self._untracked_elevated_active:
                return False
            self._busy = True
            self._cancel_flag.clear()
        self.busy_changed.emit(True)

        def _worker() -> None:
            ok = False
            msg = ""
            try:
                from engine.catalog import catalog_item_filename

                url = str(item.get("url") or "")
                safe_name = catalog_item_filename(item)
                target_dir = Path(dest_dir or str(default_downloads_dir())).resolve()
                target_dir.mkdir(parents=True, exist_ok=True)
                dest_path = target_dir / safe_name

                def _on_progress(received: int, total: int, speed: float) -> None:
                    pct = (received / total * 100.0) if total > 0 else 0.0
                    self.telemetry.emit(
                        {
                            "type": "progress",
                            "percent": round(pct, 1),
                            "stage": "download",
                            "speed_bps": speed,
                            "message": f"Téléchargement {safe_name} : {received / (1024**2):.1f} Mo"
                            + (f" / {total / (1024**2):.0f} Mo" if total else ""),
                        }
                    )

                expected_sha = str(item.get("sha256") or "").strip().lower() or None
                ref_size_raw = item.get("size_bytes")
                ref_max_bytes: Optional[int] = None
                if ref_size_raw:
                    try:
                        parsed_sz = int(ref_size_raw)
                        if parsed_sz > 0:
                            ref_max_bytes = parsed_sz
                    except (TypeError, ValueError):
                        raise ValueError(f"Taille catalogue invalide : {ref_size_raw!r}")
                download_https_atomic(
                    url,
                    dest_path,
                    allowed_hosts=CATALOG_INITIAL_HOSTS,
                    allow_any_https_redirect=True,
                    expected_sha256=expected_sha,
                    max_bytes=ref_max_bytes,
                    timeout=45,
                    cancel_check=self._cancel_flag.is_set,
                    progress_cb=_on_progress,
                )

                self.telemetry.emit(
                    {"type": "progress", "percent": 100.0, "stage": "done", "message": f"Téléchargement terminé : {dest_path}"}
                )
                ok = True
                msg = str(dest_path)
            except Exception as exc:
                ok = False
                msg = str(exc)
            finally:
                self._set_busy(False)
                self.download_done.emit(ok, msg)

        try:
            self._start_worker(_worker)
        except Exception as exc:
            self._set_busy(False)
            self.download_done.emit(False, str(exc))
            return False
        return True
