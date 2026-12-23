"""Cross-platform child process registry, group termination, and cancel-file helpers."""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional


def popen_new_group_kwargs() -> Dict[str, Any]:
    """Return subprocess.Popen kwargs placing the child in its own process group/session."""
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        return {"creationflags": flags} if flags else {}
    return {"start_new_session": True}


def terminate_process_tree(
    proc: subprocess.Popen[Any],
    grace_sec: float = 2.0,
    kill_wait_sec: float = 2.0,
) -> bool:
    """Terminate a process (and its group on POSIX), wait boundedly, escalate to kill.

    Returns True when the process is confirmed terminated, False if still alive.
    """
    if proc.poll() is not None:
        return True

    def _signal_posix(sig: int) -> None:
        if os.name == "posix":
            try:
                pgid = os.getpgid(proc.pid)
                os.killpg(pgid, sig)
                return
            except (ProcessLookupError, PermissionError, OSError):
                pass
        if sig == signal.SIGTERM:
            proc.terminate()
        else:
            proc.kill()

    try:
        if os.name == "posix":
            _signal_posix(signal.SIGTERM)
        else:
            proc.terminate()
    except OSError:
        if proc.poll() is not None:
            return True

    deadline = time.monotonic() + max(0.05, grace_sec)
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return True
        time.sleep(0.025)

    # Still alive after grace period: escalate to forced kill
    try:
        if os.name == "posix":
            _signal_posix(signal.SIGKILL)
        else:
            proc.kill()
    except OSError:
        pass

    try:
        proc.wait(timeout=max(0.1, kill_wait_sec))
    except subprocess.TimeoutExpired:
        return proc.poll() is not None
    return proc.poll() is not None


class CancelChannel:
    """Exclusive 0o600 cancel-flag file readable by elevated child engines."""

    def __init__(self) -> None:
        fd, path = tempfile.mkstemp(prefix="bootforge-cancel-", suffix=".flag")
        try:
            os.write(fd, b"0")
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        finally:
            os.close(fd)
        self.path = path

    def signal_cancel(self) -> None:
        try:
            with open(self.path, "r+b") as f:
                f.seek(0)
                f.write(b"1")
                f.truncate()
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            pass

    def is_cancelled(self) -> bool:
        return is_cancel_file_triggered(self.path)

    def cleanup(self) -> None:
        try:
            os.unlink(self.path)
        except OSError:
            pass


def is_cancel_file_triggered(path: Optional[str]) -> bool:
    """Safely check whether a regular cancel-flag file contains '1' (never follows symlinks)."""
    if not path:
        return False
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        import stat as _stat

        if not _stat.S_ISREG(st.st_mode):
            return False
        data = os.read(fd, 8)
        return data.startswith(b"1")
    except OSError:
        return False
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


class ProcessRegistry:
    """Thread-safe registry of active child Popen processes for guaranteed cleanup."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._procs: List[subprocess.Popen[Any]] = []
        self._cancelled = threading.Event()

    def reset(self) -> None:
        self._cancelled.clear()

    def request_cancel(self) -> None:
        self._cancelled.set()

    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def register(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            self._procs.append(proc)
            already_cancelled = self._cancelled.is_set()
        if already_cancelled:
            terminate_process_tree(proc, grace_sec=1.0)

    def unregister(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            if proc in self._procs:
                self._procs.remove(proc)

    def active_processes(self) -> List[subprocess.Popen[Any]]:
        with self._lock:
            return list(self._procs)

    def terminate_all(self, grace_sec: float = 1.5, kill_wait_sec: float = 2.0) -> bool:
        self._cancelled.set()
        with self._lock:
            procs = list(self._procs)
        all_dead = True
        for p in procs:
            if not terminate_process_tree(p, grace_sec=grace_sec, kill_wait_sec=kill_wait_sec):
                all_dead = False
        return all_dead

    def run_managed(
        self,
        cmd: List[str],
        *,
        stdin_data: Optional[str] = None,
        capture_output: bool = True,
        text: bool = True,
        check: bool = False,
        env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
        encoding: Optional[str] = None,
        errors: Optional[str] = None,
        grace_sec: float = 1.5,
    ) -> subprocess.CompletedProcess[Any]:
        """Run a subprocess in its own process group, tracked for cancellation/SIGTERM."""
        if self._cancelled.is_set():
            raise InterruptedError("Opération annulée avant le lancement de la commande.")

        kwargs: Dict[str, Any] = {
            "text": text,
            **popen_new_group_kwargs(),
        }
        if env is not None:
            kwargs["env"] = env
        if cwd is not None:
            kwargs["cwd"] = cwd
        if encoding is not None:
            kwargs["encoding"] = encoding
        if errors is not None:
            kwargs["errors"] = errors
        if stdin_data is not None:
            kwargs["stdin"] = subprocess.PIPE
        if capture_output:
            kwargs["stdout"] = subprocess.PIPE
            kwargs["stderr"] = subprocess.PIPE

        proc = subprocess.Popen(cmd, **kwargs)
        self.register(proc)
        try:
            if self._cancelled.is_set():
                terminate_process_tree(proc, grace_sec=grace_sec)
                raise InterruptedError("Opération annulée pendant l'exécution de la commande.")
            stdout, stderr = proc.communicate(input=stdin_data)
            if self._cancelled.is_set():
                raise InterruptedError("Opération annulée pendant l'exécution de la commande.")
        except BaseException:
            terminate_process_tree(proc, grace_sec=grace_sec)
            raise
        finally:
            self.unregister(proc)

        res = subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
        if check and res.returncode != 0:
            raise subprocess.CalledProcessError(res.returncode, cmd, output=stdout, stderr=stderr)
        return res


_GLOBAL_REGISTRY = ProcessRegistry()


def get_global_registry() -> ProcessRegistry:
    return _GLOBAL_REGISTRY


def fsync_directory(dir_path: Any) -> None:
    """Flush directory metadata (best-effort on platforms disallowing dir fsync)."""
    if os.name != "posix":
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        dfd = os.open(str(dir_path), flags)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        try:
            os.close(dfd)
        except OSError:
            pass


def write_backup_stream_atomic(
    source_path: str,
    output_path: str,
    expected_total_bytes: int,
    *,
    compress_gz: bool = False,
    cancel_check: Optional[Any] = None,
    progress_cb: Optional[Any] = None,
    chunk_size: int = 4 * 1024 * 1024,
) -> int:
    """Safely stream a block device backup into an exclusive 0o600 mkstemp file and atomically replace output.

    Prevents symlink attacks (P1-2) and enforces free-space pre-check, copied==total check,
    and file + parent-directory fsync before os.replace (P2-4).
    """
    import errno
    import gzip
    import shutil
    from pathlib import Path

    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    required_bytes = expected_total_bytes if not compress_gz else max(1, expected_total_bytes // 4)
    if expected_total_bytes > 0:
        free_bytes = shutil.disk_usage(out_p.parent).free
        if free_bytes < required_bytes:
            raise OSError(
                errno.ENOSPC,
                f"Espace disque insuffisant pour la sauvegarde ({required_bytes / (1024**3):.2f} Go requis, {free_bytes / (1024**3):.2f} Go disponibles).",
                str(out_p),
            )

    fd, tmp_name = tempfile.mkstemp(prefix=f".{out_p.name}.", suffix=".part", dir=str(out_p.parent))
    tmp_p = Path(tmp_name)
    try:
        try:
            os.chmod(tmp_p, 0o600)
        except OSError:
            pass

        copied = 0
        t0 = time.monotonic()
        last_emit = t0
        with open(source_path, "rb") as fin, os.fdopen(fd, "wb") as raw_fout:
            fd = -1  # Ownership transferred to raw_fout
            fout_gz = gzip.GzipFile(fileobj=raw_fout, mode="wb", compresslevel=4) if compress_gz else None
            target_out: Any = fout_gz if fout_gz is not None else raw_fout
            try:
                while True:
                    if cancel_check is not None and cancel_check():
                        raise InterruptedError("Sauvegarde annulée par l'utilisateur.")
                    buf = fin.read(chunk_size)
                    if not buf:
                        break
                    target_out.write(buf)
                    copied += len(buf)
                    now = time.monotonic()
                    if progress_cb is not None and (now - last_emit >= 0.25 or copied >= expected_total_bytes):
                        elapsed = max(now - t0, 0.001)
                        progress_cb(copied, expected_total_bytes, copied / elapsed)
                        last_emit = now
            finally:
                if fout_gz is not None:
                    fout_gz.close()
            raw_fout.flush()
            os.fsync(raw_fout.fileno())

        if expected_total_bytes > 0 and copied != expected_total_bytes:
            raise OSError(
                errno.EIO,
                f"Sauvegarde incomplète : {copied} octets lus sur {expected_total_bytes} attendus.",
                str(out_p),
            )

        os.replace(tmp_p, out_p)
        fsync_directory(out_p.parent)
        return copied
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            tmp_p.unlink(missing_ok=True)
        except OSError:
            pass
        raise
