"""Cross-platform child process registry, group termination, Windows Job Objects, and cancel-file helpers."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence


def popen_new_group_kwargs() -> Dict[str, Any]:
    """Return subprocess.Popen kwargs placing the child in its own process group/session."""
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        return {"creationflags": flags} if flags else {}
    return {"start_new_session": True}


# ---------------------------------------------------------------------------
# Best-effort Windows Job Object helpers (KILL_ON_JOB_CLOSE)
# ---------------------------------------------------------------------------
def create_kill_on_close_job() -> Optional[int]:
    """Create a Windows Job Object configured to kill all assigned children on close/terminate.

    Returns an integer handle on Windows, or None on POSIX / if disallowed by OS policy.
    """
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        class _IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS = 9
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            wintypes.HANDLE(job),
            JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            kernel32.CloseHandle(wintypes.HANDLE(job))
            return None
        return int(job)
    except Exception:
        return None


def assign_process_to_job(job_handle: Optional[int], proc_or_handle: Any) -> bool:
    """Assign a subprocess.Popen or raw Win32 process handle to a Job Object."""
    if os.name != "nt" or not job_handle:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        if isinstance(proc_or_handle, int):
            hproc = proc_or_handle
        else:
            raw_h = getattr(proc_or_handle, "_handle", None)
            if raw_h is None:
                return False
            hproc = int(raw_h)
        return bool(kernel32.AssignProcessToJobObject(wintypes.HANDLE(job_handle), wintypes.HANDLE(hproc)))
    except Exception:
        return False


def terminate_job(job_handle: Optional[int], exit_code: int = 143) -> bool:
    """Terminate all processes inside a Windows Job Object."""
    if os.name != "nt" or not job_handle:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        return bool(ctypes.windll.kernel32.TerminateJobObject(wintypes.HANDLE(job_handle), int(exit_code)))
    except Exception:
        return False


def close_win_handle(handle: Optional[int]) -> None:
    if os.name != "nt" or not handle:
        return
    try:
        import ctypes
        from ctypes import wintypes

        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Process-group termination (POSIX verifies whole process group is empty)
# ---------------------------------------------------------------------------
def _pgroup_alive(pgid: int) -> bool:
    """Return True if any live process remains in POSIX process group pgid."""
    if os.name != "posix" or pgid <= 0:
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _resolve_safe_pgid(proc: subprocess.Popen[Any], explicit_pgid: Optional[int] = None) -> Optional[int]:
    """Resolve child process group ID if and only if distinct from our own process group."""
    if os.name != "posix":
        return None
    try:
        own_pgid = os.getpgid(0)
    except OSError:
        return None
    pgid: Optional[int] = explicit_pgid
    if pgid is None:
        try:
            pgid = os.getpgid(proc.pid)
        except (ProcessLookupError, OSError):
            # Leader may already have exited while grandchildren remain in group == proc.pid
            # (valid when spawned with start_new_session=True).
            pgid = proc.pid
    if pgid is None or pgid <= 0 or pgid == own_pgid:
        return None
    return pgid


def enable_linux_child_subreaper() -> bool:
    """Best-effort Linux PR_SET_CHILD_SUBREAPER so double-forked grandchildren reparent to this process."""
    if os.name != "posix" or not sys.platform.startswith("linux"):
        return False
    try:
        import ctypes

        PR_SET_CHILD_SUBREAPER = 36
        libc = ctypes.CDLL(None)
        return libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    except Exception:
        return False


def is_linux_child_subreaper() -> bool:
    """Return True if Linux PR_GET_CHILD_SUBREAPER is enabled on the current process."""
    if os.name != "posix" or not sys.platform.startswith("linux"):
        return False
    try:
        import ctypes

        PR_GET_CHILD_SUBREAPER = 37
        val = ctypes.c_int(0)
        libc = ctypes.CDLL(None)
        if libc.prctl(PR_GET_CHILD_SUBREAPER, ctypes.byref(val), 0, 0, 0) == 0:
            return bool(val.value)
        return False
    except Exception:
        return False


def _read_proc_stat_fields(pid: int) -> Optional[tuple[str, int, int, str]]:
    """Read (state, ppid, pgid, starttime) from Linux /proc/<pid>/stat, or None if gone."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            raw = f.read().decode("latin1", errors="ignore")
    except OSError:
        return None
    rparen = raw.rfind(")")
    if rparen < 0:
        return None
    rest = raw[rparen + 2 :].split()
    if len(rest) < 20:
        return None
    state = rest[0]
    try:
        ppid = int(rest[1])
        pgid = int(rest[2])
    except ValueError:
        return None
    starttime = rest[19]
    return state, ppid, pgid, starttime


def _list_linux_descendants(root_pid: int) -> List[tuple[int, int]]:
    """Return list of (pid, pgid) for all live non-zombie strict descendants of root_pid via /proc."""
    if os.name != "posix" or not os.path.isdir("/proc"):
        return []
    children_map: Dict[int, List[int]] = {}
    meta: Dict[int, tuple[int, str]] = {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        fields = _read_proc_stat_fields(pid)
        if fields is None:
            continue
        state, ppid, pgid, _starttime = fields
        meta[pid] = (pgid, state)
        children_map.setdefault(ppid, []).append(pid)

    descendants: List[tuple[int, int]] = []
    queue = list(children_map.get(root_pid, ()))
    visited = {root_pid}
    while queue:
        cur = queue.pop(0)
        if cur in visited:
            continue
        visited.add(cur)
        pgid, state = meta.get(cur, (0, "Z"))
        if state != "Z":
            descendants.append((cur, pgid))
        queue.extend(children_map.get(cur, ()))
    return descendants


def _reap_untracked_zombies(exclude_pids: Optional[set[int]] = None) -> int:
    """Reap direct Linux zombie children (e.g. subreaper-reparented orphans) not in exclude_pids."""
    if os.name != "posix" or not os.path.isdir("/proc"):
        return 0
    own_pid = os.getpid()
    excluded = set(exclude_pids or ())
    reaped = 0
    try:
        entries = os.listdir("/proc")
    except OSError:
        return 0
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid in excluded or pid == own_pid:
            continue
        fields = _read_proc_stat_fields(pid)
        if fields is None:
            continue
        state, ppid, _pgid, _st = fields
        if ppid == own_pid and state == "Z":
            try:
                got, _ = os.waitpid(pid, os.WNOHANG)
                if got > 0:
                    reaped += 1
            except (ChildProcessError, OSError):
                pass
    return reaped


def capture_linux_descendants(
    root_pids: Sequence[int],
    *,
    exclude_pids: Optional[set[int]] = None,
) -> Dict[int, tuple[int, Optional[str]]]:
    """Snapshot live Linux descendants of root_pids as {pid: (pgid, starttime)} BEFORE killing leaders."""
    if os.name != "posix" or not os.path.isdir("/proc"):
        return {}
    own_pid = os.getpid()
    excluded = set(exclude_pids or ())
    excluded.add(own_pid)
    captured: Dict[int, tuple[int, Optional[str]]] = {}
    scanned_roots: set[int] = set()
    # If own_pid is requested, scanning it first covers all registered children in one /proc pass
    ordered_roots: List[int] = []
    if own_pid in root_pids:
        ordered_roots.append(own_pid)
    for root in root_pids:
        if root > 0 and root not in ordered_roots:
            ordered_roots.append(root)
    for root in ordered_roots:
        if root in scanned_roots:
            continue
        scanned_roots.add(root)
        for pid, pgid in _list_linux_descendants(root):
            scanned_roots.add(pid)
            if pid in excluded or pid in captured:
                continue
            fields = _read_proc_stat_fields(pid)
            if fields is None or fields[0] == "Z":
                continue
            captured[pid] = (fields[2] if fields[2] > 0 else pgid, fields[3])
    return captured


def _filter_alive_captured(
    captured: Dict[int, tuple[int, Optional[str]]],
    *,
    reap_specific: bool = True,
) -> Dict[int, tuple[int, Optional[str]]]:
    """Return subset of captured {pid: (pgid, starttime)} that are still alive with the same starttime."""
    alive: Dict[int, tuple[int, Optional[str]]] = {}
    for pid, (pgid, starttime) in captured.items():
        if reap_specific:
            try:
                os.waitpid(pid, os.WNOHANG)
            except (ChildProcessError, OSError):
                pass
        fields = _read_proc_stat_fields(pid)
        if fields is None:
            continue
        state, _ppid, cur_pgid, cur_start = fields
        if state == "Z":
            continue
        if starttime is not None and cur_start != starttime:
            # PID was recycled by the OS — never touch it.
            continue
        alive[pid] = (cur_pgid if cur_pgid > 0 else pgid, starttime)
    return alive


def _signal_captured_descendants(
    captured: Dict[int, tuple[int, Optional[str]]],
    sig: int,
    own_pgid: int,
) -> None:
    pgids = {pg for pg, _st in captured.values() if pg > 0 and pg != own_pgid}
    for pg in pgids:
        try:
            os.killpg(pg, sig)
        except OSError:
            pass
    for pid in list(captured.keys()):
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def terminate_untracked_descendants(
    grace_sec: float = 0.4,
    kill_wait_sec: float = 1.5,
    *,
    force_kill_check: Optional[Any] = None,
    pre_captured: Optional[Dict[int, tuple[int, Optional[str]]]] = None,
    exclude_pids: Optional[set[int]] = None,
) -> bool:
    """POSIX cleanup for direct/indirect descendants (including subreaper-reparented and pre-captured setsid orphans).

    Returns True ONLY when no live non-excluded descendant remains; returns False if any survives.
    """
    if os.name != "posix" or not os.path.isdir("/proc"):
        return True
    own_pid = os.getpid()
    excluded = set(exclude_pids or ())
    try:
        own_pgid = os.getpgid(0)
    except OSError:
        own_pgid = -1

    captured: Dict[int, tuple[int, Optional[str]]] = {
        pid: meta for pid, meta in (pre_captured or {}).items() if pid not in excluded
    }

    def _refresh() -> Dict[int, tuple[int, Optional[str]]]:
        nonlocal captured
        fresh = capture_linux_descendants([own_pid], exclude_pids=excluded)
        for pid, meta in fresh.items():
            captured.setdefault(pid, meta)
        captured = _filter_alive_captured(captured, reap_specific=True)
        return captured

    if not _refresh():
        _reap_untracked_zombies(exclude_pids=excluded)
        return True

    _signal_captured_descendants(captured, signal.SIGTERM, own_pgid)
    deadline = time.monotonic() + max(0.05, grace_sec)
    while time.monotonic() < deadline:
        if not _refresh():
            _reap_untracked_zombies(exclude_pids=excluded)
            return True
        if force_kill_check is not None and force_kill_check():
            break
        time.sleep(0.025)

    if _refresh():
        _signal_captured_descendants(captured, signal.SIGKILL, own_pgid)
        kill_deadline = time.monotonic() + max(0.1, kill_wait_sec)
        while time.monotonic() < kill_deadline:
            if not _refresh():
                _reap_untracked_zombies(exclude_pids=excluded)
                return True
            # Re-signal any newly spawned descendant caught during kill wait
            _signal_captured_descendants(captured, signal.SIGKILL, own_pgid)
            time.sleep(0.025)

    still_alive = _refresh()
    _reap_untracked_zombies(exclude_pids=excluded)
    return not still_alive


def terminate_process_tree(
    proc: subprocess.Popen[Any],
    grace_sec: float = 2.0,
    kill_wait_sec: float = 2.0,
    *,
    pgid: Optional[int] = None,
    job_handle: Optional[int] = None,
    force_kill_check: Optional[Any] = None,
    exclude_sibling_pids: Optional[set[int]] = None,
) -> bool:
    """Terminate a process AND its entire group + captured Linux descendants (POSIX) or Job Object (Windows).

    On Linux/POSIX, descendants (including setsid grandchildren) are captured BEFORE signaling the leader so
    reparented grandchildren cannot escape once the leader exits. When the current process is a Linux child
    subreaper and the leader has already exited, reparented non-sibling descendants of os.getpid() are also
    captured and terminated so dead-leader setsid orphans cannot survive.
    """
    safe_pgid = _resolve_safe_pgid(proc, explicit_pgid=pgid)
    own_pgid = -1
    subreaper_active = False
    if os.name == "posix":
        try:
            own_pgid = os.getpgid(0)
        except OSError:
            own_pgid = -1
        subreaper_active = os.path.isdir("/proc") and is_linux_child_subreaper()

    def _protected_sibling_tree() -> set[int]:
        protected: set[int] = set(exclude_sibling_pids or ())
        if _GLOBAL_REGISTRY is not None:
            for p_other, _pg, _jh in list(_GLOBAL_REGISTRY._snapshot):
                opid = getattr(p_other, "pid", 0)
                if opid and opid != proc.pid and p_other.poll() is None:
                    protected.add(opid)
        if protected and os.name == "posix" and os.path.isdir("/proc"):
            protected.update(capture_linux_descendants(list(protected)).keys())
        protected.discard(proc.pid)
        return protected

    # Capture descendants BEFORE signaling/killing the leader!
    captured_desc: Dict[int, tuple[int, Optional[str]]] = {}
    if os.name == "posix" and os.path.isdir("/proc") and proc.pid > 0:
        captured_desc = capture_linux_descendants([proc.pid], exclude_pids={proc.pid})
        if subreaper_active and proc.poll() is not None:
            protected = _protected_sibling_tree()
            for pid, meta in capture_linux_descendants([os.getpid()], exclude_pids=protected | {proc.pid}).items():
                captured_desc.setdefault(pid, meta)

    def _refresh_desc() -> Dict[int, tuple[int, Optional[str]]]:
        nonlocal captured_desc
        if os.name != "posix" or not os.path.isdir("/proc"):
            return {}
        if proc.poll() is None and proc.pid > 0:
            for pid, meta in capture_linux_descendants([proc.pid], exclude_pids={proc.pid}).items():
                captured_desc.setdefault(pid, meta)
        elif subreaper_active:
            protected = _protected_sibling_tree()
            for pid, meta in capture_linux_descendants([os.getpid()], exclude_pids=protected | {proc.pid}).items():
                captured_desc.setdefault(pid, meta)
        captured_desc = _filter_alive_captured(captured_desc, reap_specific=True)
        return captured_desc

    def _is_group_done() -> bool:
        leader_done = proc.poll() is not None
        if os.name == "posix":
            if safe_pgid is not None and _pgroup_alive(safe_pgid):
                return False
            if _refresh_desc():
                return False
        return leader_done

    if _is_group_done():
        if subreaper_active:
            _reap_untracked_zombies(exclude_pids=_protected_sibling_tree())
        return True

    def _signal_posix(sig: int) -> None:
        if captured_desc:
            _signal_captured_descendants(captured_desc, sig, own_pgid)
        if safe_pgid is not None:
            try:
                os.killpg(safe_pgid, sig)
            except (ProcessLookupError, OSError):
                pass
        if proc.poll() is None:
            try:
                if sig == signal.SIGTERM:
                    proc.terminate()
                else:
                    proc.kill()
            except OSError:
                pass

    try:
        if os.name == "posix":
            _signal_posix(signal.SIGTERM)
        else:
            if job_handle:
                terminate_job(job_handle, 143)
            if proc.poll() is None:
                proc.terminate()
    except OSError:
        if _is_group_done():
            return True

    deadline = time.monotonic() + max(0.05, grace_sec)
    while time.monotonic() < deadline:
        if _is_group_done():
            if subreaper_active:
                _reap_untracked_zombies(exclude_pids=_protected_sibling_tree())
            return True
        if force_kill_check is not None and force_kill_check():
            break
        time.sleep(0.025)

    # Still alive (leader, process group, or any captured setsid descendant): escalate to forced kill
    if os.name == "posix":
        _refresh_desc()
    try:
        if os.name == "posix":
            _signal_posix(signal.SIGKILL)
        else:
            if job_handle:
                terminate_job(job_handle, 137)
            if proc.poll() is None:
                proc.kill()
    except OSError:
        pass

    kill_deadline = time.monotonic() + max(0.1, kill_wait_sec)
    while time.monotonic() < kill_deadline:
        if proc.poll() is None:
            try:
                proc.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                pass
        if _is_group_done():
            if subreaper_active:
                _reap_untracked_zombies(exclude_pids=_protected_sibling_tree())
            return True
        if os.name == "posix" and captured_desc:
            _signal_captured_descendants(captured_desc, signal.SIGKILL, own_pgid)
        time.sleep(0.025)

    done = _is_group_done()
    if subreaper_active:
        _reap_untracked_zombies(exclude_pids=_protected_sibling_tree())
    return done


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
    """Thread-safe registry of active child Popen processes for bounded group stop (POSIX) and best-effort Job Object stop (Windows)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._procs: List[subprocess.Popen[Any]] = []
        self._pgids: Dict[int, Optional[int]] = {}
        self._jobs: Dict[int, Optional[int]] = {}
        self._snapshot: tuple[tuple[subprocess.Popen[Any], Optional[int], Optional[int]], ...] = ()
        self._cancelled = threading.Event()
        self._force_kill: bool = False

    def _refresh_snapshot_locked(self) -> None:
        self._snapshot = tuple(
            (p, self._pgids.get(id(p)), self._jobs.get(id(p)))
            for p in self._procs
        )

    def reset(self, *, force: bool = False) -> None:
        """Clear cancel flag only when no live registered processes remain.

        If force=True, live processes are terminated first before clearing state.
        """
        with self._lock:
            alive_entries = [
                (p, self._pgids.get(id(p)), self._jobs.get(id(p)))
                for p in self._procs
                if p.poll() is None
                or (os.name == "posix" and self._pgids.get(id(p)) is not None and _pgroup_alive(int(self._pgids[id(p)])))  # type: ignore[arg-type]
            ]
            self._procs = [p for p, _pg, _jh in alive_entries]
            self._refresh_snapshot_locked()
        if alive_entries:
            if not force:
                raise RuntimeError(
                    f"Impossible de réinitialiser le registre : {len(alive_entries)} processus enfant(s) encore actif(s)."
                )
            for p, pg, jh in alive_entries:
                terminate_process_tree(p, grace_sec=0.3, kill_wait_sec=1.5, pgid=pg, job_handle=jh)
                self.unregister(p)
        with self._lock:
            remaining = [
                p
                for p in self._procs
                if p.poll() is None
                or (os.name == "posix" and self._pgids.get(id(p)) is not None and _pgroup_alive(int(self._pgids[id(p)])))  # type: ignore[arg-type]
            ]
            if remaining:
                raise RuntimeError(
                    f"Impossible de réinitialiser le registre : {len(remaining)} processus enfant(s) toujours actif(s) après arrêt forcé."
                )
            self._procs.clear()
            self._pgids.clear()
            self._jobs.clear()
            self._snapshot = ()
            self._force_kill = False
            self._cancelled.clear()

    def request_cancel(self) -> None:
        self._cancelled.set()

    def request_force_kill(self) -> None:
        """Lock-free signal-safe hint to cut grace periods short and escalate to kill."""
        self._force_kill = True

    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def register(
        self,
        proc: subprocess.Popen[Any],
        *,
        pgid: Optional[int] = None,
        job_handle: Optional[int] = None,
    ) -> None:
        resolved_pg = _resolve_safe_pgid(proc, explicit_pgid=pgid)
        with self._lock:
            self._procs.append(proc)
            self._pgids[id(proc)] = resolved_pg
            if job_handle is not None:
                self._jobs[id(proc)] = job_handle
            self._refresh_snapshot_locked()
            already_cancelled = self._cancelled.is_set()
        if already_cancelled:
            terminate_process_tree(
                proc,
                grace_sec=1.0,
                pgid=resolved_pg,
                job_handle=job_handle,
                force_kill_check=lambda: self._force_kill,
            )

    def unregister(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            if proc in self._procs:
                self._procs.remove(proc)
            self._pgids.pop(id(proc), None)
            jh = self._jobs.pop(id(proc), None)
            self._refresh_snapshot_locked()
        if jh:
            close_win_handle(jh)

    def active_processes(self) -> List[subprocess.Popen[Any]]:
        with self._lock:
            return list(self._procs)

    def terminate_all(self, grace_sec: float = 1.5, kill_wait_sec: float = 2.0) -> bool:
        self._cancelled.set()
        acquired = self._lock.acquire(timeout=0.25)
        if acquired:
            try:
                entries = [
                    (p, self._pgids.get(id(p)), self._jobs.get(id(p)))
                    for p in self._procs
                ]
            finally:
                self._lock.release()
        else:
            # Lock held by another thread (or interrupted caller): fall back to atomic snapshot without deadlocking
            entries = list(self._snapshot)
        leader_pids = [p.pid for p, _pg, _jh in entries if getattr(p, "pid", 0) and p.pid > 0]
        leader_set = set(leader_pids)
        pre_captured: Dict[int, tuple[int, Optional[str]]] = {}
        if os.name == "posix" and os.path.isdir("/proc"):
            pre_captured = capture_linux_descendants([os.getpid(), *leader_pids], exclude_pids=leader_set)
        all_dead = True
        for p, pg, jh in entries:
            siblings = leader_set - {getattr(p, "pid", 0)}
            if not terminate_process_tree(
                p,
                grace_sec=grace_sec,
                kill_wait_sec=kill_wait_sec,
                pgid=pg,
                job_handle=jh,
                force_kill_check=lambda: self._force_kill,
                exclude_sibling_pids=siblings,
            ):
                all_dead = False
        # Always sweep/terminate untracked & subreaper-reparented descendants even if entries or pre_captured was empty
        if os.name == "posix" and os.path.isdir("/proc"):
            if not terminate_untracked_descendants(
                grace_sec=min(grace_sec, 0.35),
                kill_wait_sec=kill_wait_sec,
                force_kill_check=lambda: self._force_kill,
                pre_captured=pre_captured,
            ):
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
        timeout: Optional[float] = None,
        orphan_pipe_grace_sec: float = 0.2,
    ) -> subprocess.CompletedProcess[Any]:
        """Run a subprocess in its own process group, tracked for cancellation/SIGTERM, with bounded stdin/stdout/stderr."""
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

        job_handle: Optional[int] = None
        proc: Optional[subprocess.Popen[Any]] = None
        safe_pgid: Optional[int] = None
        stdout_chunks: List[Any] = []
        stderr_chunks: List[Any] = []
        readers: List[threading.Thread] = []

        def _drain_stream(stream: Any, bucket: List[Any]) -> None:
            try:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    bucket.append(chunk)
            except (OSError, ValueError):
                pass
            finally:
                try:
                    stream.close()
                except OSError:
                    pass

        try:
            job_handle = create_kill_on_close_job()
            proc = subprocess.Popen(cmd, **kwargs)
            if job_handle is not None:
                assigned = assign_process_to_job(job_handle, proc)
                if not assigned:
                    close_win_handle(job_handle)
                    job_handle = None
            safe_pgid = _resolve_safe_pgid(proc, explicit_pgid=proc.pid if os.name == "posix" else None)
            self.register(proc, pgid=safe_pgid, job_handle=job_handle)

            if capture_output:
                if proc.stdout is not None:
                    t_out = threading.Thread(target=_drain_stream, args=(proc.stdout, stdout_chunks), daemon=True)
                    t_out.start()
                    readers.append(t_out)
                if proc.stderr is not None:
                    t_err = threading.Thread(target=_drain_stream, args=(proc.stderr, stderr_chunks), daemon=True)
                    t_err.start()
                    readers.append(t_err)

            stdin_stop = threading.Event()
            stdin_writer: Optional[threading.Thread] = None
            if stdin_data is not None and proc.stdin is not None:
                def _feed_stdin(stream: Any, payload: Any) -> None:
                    chunk_len = 65536
                    pos = 0
                    total_len = len(payload)
                    try:
                        while pos < total_len and not stdin_stop.is_set() and not self._cancelled.is_set():
                            stream.write(payload[pos : pos + chunk_len])
                            stream.flush()
                            pos += chunk_len
                    except (OSError, BrokenPipeError, ValueError):
                        pass
                    finally:
                        try:
                            stream.close()
                        except OSError:
                            pass

                stdin_writer = threading.Thread(
                    target=_feed_stdin,
                    args=(proc.stdin, stdin_data),
                    daemon=True,
                )
                stdin_writer.start()

            deadline = (time.monotonic() + timeout) if timeout is not None else None
            while proc.poll() is None:
                if self._cancelled.is_set():
                    stdin_stop.set()
                    terminate_process_tree(proc, grace_sec=grace_sec, pgid=safe_pgid, job_handle=job_handle)
                    raise InterruptedError("Opération annulée pendant l'exécution de la commande.")
                if deadline is not None and time.monotonic() >= deadline:
                    stdin_stop.set()
                    terminate_process_tree(proc, grace_sec=grace_sec, pgid=safe_pgid, job_handle=job_handle)
                    raise subprocess.TimeoutExpired(cmd, timeout or 0)
                time.sleep(0.05)

            stdin_stop.set()
            if stdin_writer is not None:
                stdin_writer.join(timeout=0.2)

            if self._cancelled.is_set():
                terminate_process_tree(proc, grace_sec=grace_sec, pgid=safe_pgid, job_handle=job_handle)
                raise InterruptedError("Opération annulée pendant l'exécution de la commande.")

            # Bounded wait for stdout/stderr readers so orphan grandchildren holding pipes cannot hang us
            drain_deadline = time.monotonic() + max(0.05, orphan_pipe_grace_sec)
            for rt in readers:
                rem = max(0.01, drain_deadline - time.monotonic())
                rt.join(timeout=rem)

            if any(rt.is_alive() for rt in readers) or (os.name == "posix" and safe_pgid is not None and _pgroup_alive(safe_pgid)):
                terminate_process_tree(
                    proc,
                    grace_sec=min(grace_sec, 0.25),
                    kill_wait_sec=1.0,
                    pgid=safe_pgid,
                    job_handle=job_handle,
                    force_kill_check=lambda: self._force_kill,
                )
                for rt in readers:
                    rt.join(timeout=0.2)
                for st in (proc.stdout, proc.stderr):
                    if st is not None:
                        try:
                            st.close()
                        except OSError:
                            pass
        except BaseException:
            if proc is not None:
                terminate_process_tree(
                    proc,
                    grace_sec=grace_sec,
                    pgid=safe_pgid,
                    job_handle=job_handle,
                    force_kill_check=lambda: self._force_kill,
                )
                for st in (proc.stdin, proc.stdout, proc.stderr):
                    if st is not None:
                        try:
                            st.close()
                        except OSError:
                            pass
                for rt in readers:
                    rt.join(timeout=0.2)
            raise
        finally:
            if proc is not None:
                self.unregister(proc)
            elif job_handle is not None:
                close_win_handle(job_handle)

        if capture_output:
            joiner: Any = "" if text else b""
            stdout_val: Any = joiner.join(stdout_chunks)
            stderr_val: Any = joiner.join(stderr_chunks)
        else:
            stdout_val = None
            stderr_val = None

        res = subprocess.CompletedProcess(cmd, proc.returncode, stdout_val, stderr_val)
        if check and res.returncode != 0:
            raise subprocess.CalledProcessError(res.returncode, cmd, output=stdout_val, stderr=stderr_val)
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

    if expected_total_bytes <= 0:
        raise ValueError(
            f"Taille source invalide pour la sauvegarde ({expected_total_bytes} octets)."
        )

    # Conservative pre-check: incompressible/random data does not shrink under gzip
    required_bytes = expected_total_bytes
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
        final_speed = 0.0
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
                    if progress_cb is not None and (now - last_emit >= 0.25):
                        elapsed = max(now - t0, 0.001)
                        shown = min(copied, max(0, expected_total_bytes - 1))
                        progress_cb(shown, expected_total_bytes, copied / elapsed)
                        last_emit = now
            finally:
                if fout_gz is not None:
                    fout_gz.close()
            raw_fout.flush()
            os.fsync(raw_fout.fileno())
            final_speed = copied / max(time.monotonic() - t0, 0.001)

        if copied != expected_total_bytes:
            raise OSError(
                errno.EIO,
                f"Sauvegarde incomplète : {copied} octets lus sur {expected_total_bytes} attendus.",
                str(out_p),
            )

        os.replace(tmp_p, out_p)
        fsync_directory(out_p.parent)
        if progress_cb is not None:
            progress_cb(copied, expected_total_bytes, final_speed)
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


def copy_file_chunked_cancelable(
    src: Path,
    dst: Path,
    *,
    cancel_check: Callable[[], bool],
    chunk_size: int = 1024 * 1024,
    fsync: bool = True,
) -> int:
    """Copy a single file in bounded chunks, aborting mid-file on cancel and removing partials."""
    from engine.i18n import t

    if cancel_check():
        raise InterruptedError(t("copy_interrupted"))
    copied = 0
    try:
        with open(src, "rb") as fin, open(dst, "wb") as fout:
            while True:
                if cancel_check():
                    raise InterruptedError(t("copy_interrupted"))
                buf = fin.read(chunk_size)
                if not buf:
                    break
                fout.write(buf)
                copied += len(buf)
            if cancel_check():
                raise InterruptedError(t("copy_interrupted"))
            fout.flush()
            if fsync:
                try:
                    os.fsync(fout.fileno())
                except OSError:
                    pass
    except BaseException:
        try:
            dst.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    try:
        shutil.copystat(src, dst, follow_symlinks=False)
    except OSError:
        pass
    return copied


def copy_drivers_dir_cancelable(
    src_dir: str,
    dst_dir: Path,
    *,
    cancel_check: Callable[[], bool],
    emit_log_fn: Optional[Callable[[str, str], None]] = None,
    chunk_size: int = 1024 * 1024,
    check_case_collisions: bool = True,
) -> List[str]:
    """Recursively copy a driver tree with case-collision pre-check, os.walk error logging, chunked mid-file cancel, fsync, and symlink logging."""
    from engine.i18n import t

    src_root = Path(os.path.realpath(src_dir))
    skipped: List[str] = []
    seen_case_entries: Dict[str, str] = {}
    planned_dirs: List[Path] = []
    planned_files: List[tuple[Path, Path]] = []

    def _on_walk_err(exc: OSError) -> None:
        bad = getattr(exc, "filename", None) or str(src_root)
        try:
            rel_bad = str(Path(bad).relative_to(src_root))
        except ValueError:
            rel_bad = str(bad)
        skipped.append(rel_bad)
        if emit_log_fn is not None:
            emit_log_fn("warn", t("driver_walk_err", path=rel_bad, err=exc))

    # Pass 1: validate tree (case collisions, symlinks, walk errors) BEFORE mutating dst_dir
    for root, dirs, files in os.walk(src_root, followlinks=False, onerror=_on_walk_err):
        if cancel_check():
            raise InterruptedError(t("driver_copy_cancelled"))
        rel_root = Path(root).relative_to(src_root)
        kept_dirs: List[str] = []
        for d in dirs:
            dp = Path(root) / d
            rel_d = str(rel_root / d)
            if dp.is_symlink():
                skipped.append(rel_d)
                if emit_log_fn is not None:
                    emit_log_fn("warn", t("driver_skip_symlink_dir", path=rel_d))
                continue
            if check_case_collisions:
                dkey = rel_d.lower()
                if dkey in seen_case_entries:
                    raise ValueError(t("driver_case_collision", a=seen_case_entries[dkey], b=rel_d))
                seen_case_entries[dkey] = rel_d
            kept_dirs.append(d)
        dirs[:] = kept_dirs
        planned_dirs.append(dst_dir / rel_root)
        for fn in files:
            if cancel_check():
                raise InterruptedError(t("driver_copy_cancelled"))
            sf = Path(root) / fn
            rel_f = str(rel_root / fn)
            if sf.is_symlink():
                skipped.append(rel_f)
                if emit_log_fn is not None:
                    emit_log_fn("warn", t("driver_skip_symlink", path=rel_f))
                continue
            if not sf.is_file():
                skipped.append(rel_f)
                if emit_log_fn is not None:
                    emit_log_fn("warn", t("driver_skip_nonreg", path=rel_f))
                continue
            if check_case_collisions:
                fkey = rel_f.lower()
                if fkey in seen_case_entries:
                    raise ValueError(t("driver_case_collision", a=seen_case_entries[fkey], b=rel_f))
                seen_case_entries[fkey] = rel_f
            planned_files.append((sf, dst_dir / rel_root / fn))

    # Pass 2: create directories and copy validated driver files in cancelable chunks
    for target_sub in planned_dirs:
        if cancel_check():
            raise InterruptedError(t("driver_copy_cancelled"))
        target_sub.mkdir(parents=True, exist_ok=True)
    for sf, df in planned_files:
        copy_file_chunked_cancelable(
            sf,
            df,
            cancel_check=cancel_check,
            chunk_size=chunk_size,
            fsync=True,
        )
    if skipped and emit_log_fn is not None:
        emit_log_fn("warn", t("driver_skip_summary", count=len(skipped)))
    return skipped
