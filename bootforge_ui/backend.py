"""Non-blocking background task runner & system integration for BootForge."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib

from engine.catalog import catalog_item_filename, default_downloads_dir
from engine.net_security import CATALOG_INITIAL_HOSTS, download_https_atomic

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENGINE_PATH = PROJECT_ROOT / "engine" / "bootforge_engine.py"

DEVICE_RE = re.compile(r"^/dev/(sd[a-z]+|vd[a-z]+|hd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")
PARTITION_RE = re.compile(r"^/dev/(sd[a-z]+\d+|vd[a-z]+\d+|hd[a-z]+\d+|nvme\d+n\d+p\d+|mmcblk\d+p\d+)$")


def run_async(
    fn: Callable[[], Any],
    on_success: Callable[[Any], None],
    on_error: Callable[[str], None],
) -> None:
    """Execute blocking function in daemon thread and dispatch result on GLib main loop."""

    def _worker() -> None:
        try:
            res = fn()
        except Exception as exc:
            err_msg = str(exc)
            GLib.idle_add(on_error, err_msg)
            return
        GLib.idle_add(on_success, res)

    threading.Thread(target=_worker, daemon=True).start()


def read_ventoy_state_on_device(device_path: str) -> Dict[str, Any]:
    """Mount (via udisksctl if unmounted) and inspect partition 1 of a Ventoy USB drive."""
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from engine.disk_utils import list_block_devices
    from engine.ventoy_manager import read_ventoy_partition_state

    if not DEVICE_RE.match(device_path):
        raise ValueError(f"Chemin de périphérique invalide : {device_path}")

    devices = list_block_devices()
    dev = next((d for d in devices if d["path"] == device_path), None)
    if not dev:
        raise RuntimeError(f"Périphérique introuvable : {device_path}")

    parts = dev.get("partitions") or []
    if not parts:
        raise RuntimeError("Aucune partition trouvée sur cette clé USB.")

    data_part = next(
        (p for p in parts if str(p.get("label") or "").upper() != "VTOYEFI"),
        parts[0],
    )
    part_path = str(data_part.get("path") or "")
    mounts = data_part.get("mountpoints") or []
    mount_point = mounts[0] if mounts else ""

    if not mount_point:
        if not PARTITION_RE.match(part_path):
            raise RuntimeError(f"Chemin de partition invalide : {part_path}")
        from engine.proc_control import get_global_registry

        proc = get_global_registry().run_managed(
            ["udisksctl", "mount", "-b", part_path],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "Échec montage udisksctl")
        m = re.search(r"Mounted\s+\S+\s+at\s+(.+)\.?$", proc.stdout, flags=re.M)
        if m:
            mount_point = m.group(1).strip().rstrip(".")

    if not mount_point:
        refreshed = list_block_devices()
        rdev = next((d for d in refreshed if d["path"] == device_path), None)
        if rdev:
            for p in rdev.get("partitions") or []:
                if p.get("path") == part_path and p.get("mountpoints"):
                    mount_point = p["mountpoints"][0]
                    break

    if not mount_point:
        raise RuntimeError("Impossible de monter la partition Ventoy pour lecture.")

    return read_ventoy_partition_state(mount_point)


class ActiveProcessController:
    """Thread-safe controller managing one active engine job, hash job, download, or update install."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._cancel_channel: Optional[Any] = None
        self._busy = False
        self._is_update_job = False
        self._cancel_flag = threading.Event()

    def is_busy(self) -> bool:
        with self._lock:
            return self._busy

    def _safe_idle_call(self, fn: Callable[..., Any], *args: Any) -> None:
        def _run() -> bool:
            try:
                fn(*args)
            except Exception:
                pass
            return False

        GLib.idle_add(_run)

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

    def cancel(self) -> bool:
        from engine.proc_control import get_global_registry, terminate_process_tree

        self._cancel_flag.set()
        with self._lock:
            proc = self._proc
            channel = self._cancel_channel
            is_update = self._is_update_job
        if channel is not None:
            channel.signal_cancel()
        if is_update:
            reg = get_global_registry()
            reg.request_cancel()
            try:
                threading.Thread(target=reg.terminate_all, args=(1.5, 2.0), daemon=True).start()
            except Exception:
                reg.terminate_all(1.5, 2.0)
        if proc is not None and proc.poll() is None:
            try:
                threading.Thread(
                    target=terminate_process_tree,
                    args=(proc, 1.5, 2.0),
                    daemon=True,
                ).start()
            except Exception:
                terminate_process_tree(proc, 1.5, 2.0)
            return True
        return True

    def cancel_and_wait(
        self,
        grace_sec: float = 1.5,
        kill_wait_sec: float = 2.0,
        thread_timeout_sec: float = 8.0,
    ) -> bool:
        """Request cancel, terminate active process group with kill escalation, and wait for worker exit."""
        from engine.proc_control import get_global_registry, terminate_process_tree

        self._cancel_flag.set()
        with self._lock:
            proc = self._proc
            channel = self._cancel_channel
            th = self._worker_thread
            is_update = self._is_update_job

        if channel is not None:
            channel.signal_cancel()

        proc_dead = True
        if is_update:
            reg = get_global_registry()
            reg.request_cancel()
            if not reg.terminate_all(grace_sec=grace_sec, kill_wait_sec=kill_wait_sec):
                proc_dead = False
        if proc is not None and proc.poll() is None:
            proc_dead = terminate_process_tree(proc, grace_sec=grace_sec, kill_wait_sec=kill_wait_sec) and proc_dead

        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=max(0.1, thread_timeout_sec))

        with self._lock:
            if proc is not None and proc.poll() is None:
                proc_dead = False
            still_running = bool(th is not None and th.is_alive() and th is not threading.current_thread())
            if proc_dead and not still_running:
                self._proc = None
                self._busy = False
                self._is_update_job = False
                self._worker_thread = None

        return proc_dead and not still_running

    def run_engine_job(
        self,
        job: Dict[str, Any],
        dry_run: bool,
        on_telemetry: Callable[[Dict[str, Any]], None],
        on_done: Callable[[bool, int], None],
    ) -> bool:
        from engine.proc_control import CancelChannel, popen_new_group_kwargs, terminate_process_tree

        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self._cancel_flag.clear()
            try:
                cancel_channel = CancelChannel()
            except Exception:
                self._busy = False
                self._cancel_channel = None
                raise
            self._cancel_channel = cancel_channel

        def _worker() -> None:
            job_file: Optional[str] = None
            exit_code = 1
            try:
                fd, job_file = tempfile.mkstemp(prefix="bootforge-job-", suffix=".json")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(job, f, indent=2, ensure_ascii=False)
                os.chmod(job_file, 0o600)

                engine_args = [
                    str(ENGINE_PATH),
                    "run-job",
                    "--job",
                    job_file,
                    "--cancel-file",
                    cancel_channel.path,
                ]
                if dry_run:
                    cmd = [sys.executable, *engine_args, "--dry-run"]
                elif str(ENGINE_PATH) == "/usr/share/bootforge/engine/bootforge_engine.py":
                    cmd = ["pkexec", *engine_args]
                else:
                    cmd = ["pkexec", sys.executable, *engine_args]

                # Re-check cancellation right before launching the subprocess (eliminates pre-Popen race)
                with self._lock:
                    if self._cancel_flag.is_set():
                        exit_code = 143
                        cancel_channel.signal_cancel()
                        proc = None
                    else:
                        proc = subprocess.Popen(
                            cmd,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            bufsize=1,
                            **popen_new_group_kwargs(),
                        )
                        self._proc = proc

                if proc is None:
                    self._safe_idle_call(
                        on_telemetry,
                        {"type": "error", "code": "CANCELLED", "message": "Opération annulée avant le démarrage."},
                    )
                    return

                # If cancel raced right after Popen assignment, terminate immediately
                if self._cancel_flag.is_set():
                    cancel_channel.signal_cancel()
                    terminate_process_tree(proc, grace_sec=1.5, kill_wait_sec=2.0)

                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                        self._safe_idle_call(on_telemetry, ev)
                    except json.JSONDecodeError:
                        self._safe_idle_call(on_telemetry, {"type": "log", "level": "stdout", "message": line})

                exit_code = proc.wait()
                if exit_code in (126, 127) and not dry_run:
                    self._safe_idle_call(
                        on_telemetry,
                        {
                            "type": "error",
                            "code": "AUTH_CANCELLED",
                            "message": "Authentification administrateur annulée ou refusée.",
                        },
                    )
            except Exception as exc:
                exit_code = 1
                self._safe_idle_call(on_telemetry, {"type": "error", "code": "RUNNER_ERROR", "message": str(exc)})
            finally:
                with self._lock:
                    self._proc = None
                    self._cancel_channel = None
                    self._busy = False
                self._cancel_flag.clear()
                cancel_channel.cleanup()
                if job_file:
                    try:
                        os.unlink(job_file)
                    except OSError:
                        pass
                self._safe_idle_call(on_done, exit_code == 0, exit_code)

        try:
            self._start_worker(_worker)
        except Exception as exc:
            with self._lock:
                self._proc = None
                self._cancel_channel = None
                self._busy = False
            self._cancel_flag.clear()
            cancel_channel.cleanup()
            self._safe_idle_call(on_telemetry, {"type": "error", "message": str(exc)})
            self._safe_idle_call(on_done, False, 1)
            return False
        return True

    def run_hash_check(
        self,
        file_path: str,
        expected_hash: str,
        on_telemetry: Callable[[Dict[str, Any]], None],
        on_done: Callable[[Optional[Dict[str, Any]], Optional[str]], None],
    ) -> bool:
        from engine.proc_control import CancelChannel, popen_new_group_kwargs, terminate_process_tree

        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self._cancel_flag.clear()
            try:
                cancel_channel = CancelChannel()
            except Exception:
                self._busy = False
                self._cancel_channel = None
                raise
            self._cancel_channel = cancel_channel

        def _worker() -> None:
            hash_res: Optional[Dict[str, Any]] = None
            err_msg: Optional[str] = None
            try:
                args = [
                    sys.executable,
                    str(ENGINE_PATH),
                    "hash-file",
                    file_path,
                    "--cancel-file",
                    cancel_channel.path,
                ]
                if expected_hash.strip():
                    args.extend(["--expected", expected_hash.strip()])

                with self._lock:
                    if self._cancel_flag.is_set():
                        err_msg = "Calcul annulé avant le démarrage."
                        proc = None
                    else:
                        proc = subprocess.Popen(
                            args,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            bufsize=1,
                            **popen_new_group_kwargs(),
                        )
                        self._proc = proc

                if proc is None:
                    return

                if self._cancel_flag.is_set():
                    cancel_channel.signal_cancel()
                    terminate_process_tree(proc, grace_sec=1.0, kill_wait_sec=2.0)

                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                        self._safe_idle_call(on_telemetry, ev)
                        if ev.get("type") == "hash_result":
                            hash_res = ev.get("result")
                        elif ev.get("type") == "error":
                            err_msg = str(ev.get("message") or "Erreur hachage")
                    except json.JSONDecodeError:
                        self._safe_idle_call(on_telemetry, {"type": "log", "level": "stdout", "message": line})

                rc = proc.wait()
                if rc != 0 and not err_msg:
                    err_msg = f"Calcul interrompu (code {rc})"
            except Exception as exc:
                err_msg = str(exc)
            finally:
                with self._lock:
                    self._proc = None
                    self._cancel_channel = None
                    self._busy = False
                self._cancel_flag.clear()
                cancel_channel.cleanup()
                self._safe_idle_call(on_done, hash_res, err_msg)

        try:
            self._start_worker(_worker)
        except Exception as exc:
            with self._lock:
                self._proc = None
                self._cancel_channel = None
                self._busy = False
            self._cancel_flag.clear()
            cancel_channel.cleanup()
            self._safe_idle_call(on_done, None, str(exc))
            return False
        return True

    def run_update_install(
        self,
        res: Any,
        progress_cb: Callable[[int, int, float], None],
        on_done: Callable[[bool, Dict[str, Any], str], None],
    ) -> bool:
        """Download and install a verified BootForge update under the global busy/cancel guard."""
        from engine.proc_control import get_global_registry
        from engine.updater import apply_downloaded_update, download_verified_update

        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self._is_update_job = True
            self._cancel_flag.clear()

        def _worker() -> None:
            ok = False
            outcome: Dict[str, Any] = {}
            err = ""
            reg = get_global_registry()
            try:
                reg.reset(force=False)
                if self._cancel_flag.is_set():
                    raise InterruptedError("Mise à jour annulée.")
                asset_path = download_verified_update(
                    res,
                    progress_cb=progress_cb,
                    cancel_check=self._cancel_flag.is_set,
                )
                if self._cancel_flag.is_set():
                    raise InterruptedError("Mise à jour annulée avant installation.")
                outcome = apply_downloaded_update(asset_path, res)
                ok = True
            except Exception as exc:
                err = str(exc)
            finally:
                try:
                    reg.reset(force=False)
                except Exception as reset_exc:
                    if ok:
                        ok = False
                        err = str(reset_exc)
                    elif not err:
                        err = str(reset_exc)
                with self._lock:
                    self._is_update_job = False
                    self._busy = False
                self._cancel_flag.clear()
                self._safe_idle_call(on_done, ok, outcome, err)

        try:
            self._start_worker(_worker)
        except Exception as exc:
            with self._lock:
                self._is_update_job = False
                self._busy = False
            self._cancel_flag.clear()
            self._safe_idle_call(on_done, False, {}, str(exc))
            return False
        return True

    def run_catalog_download(
        self,
        item: Dict[str, str],
        dest_dir: str,
        on_telemetry: Callable[[Dict[str, Any]], None],
        on_done: Callable[[bool, str], None],
    ) -> bool:
        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self._cancel_flag.clear()

        def _worker() -> None:
            try:
                url = str(item.get("url") or "")
                safe_name = catalog_item_filename(item)
                target_dir = Path(dest_dir or str(default_downloads_dir())).resolve()
                target_dir.mkdir(parents=True, exist_ok=True)
                dest_path = target_dir / safe_name

                def _on_progress(received: int, total: int, speed: float) -> None:
                    pct = (received / total * 100.0) if total > 0 else 0.0
                    self._safe_idle_call(
                        on_telemetry,
                        {
                            "type": "progress",
                            "percent": round(pct, 1),
                            "stage": "download",
                            "speed_bps": speed,
                            "message": (
                                f"Téléchargement {safe_name} : {received / (1024**2):.1f} Mo"
                                + (f" / {total / (1024**2):.0f} Mo" if total else "")
                            ),
                        },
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

                self._safe_idle_call(
                    on_telemetry,
                    {"type": "progress", "percent": 100.0, "stage": "done", "message": f"Téléchargement terminé : {dest_path}"},
                )
                ok_dl, msg_dl = True, str(dest_path)
            except Exception as exc:
                ok_dl, msg_dl = False, str(exc)
            finally:
                with self._lock:
                    self._busy = False
                self._cancel_flag.clear()
                self._safe_idle_call(on_done, ok_dl, msg_dl)

        try:
            self._start_worker(_worker)
        except Exception as exc:
            with self._lock:
                self._busy = False
            self._cancel_flag.clear()
            self._safe_idle_call(on_done, False, str(exc))
            return False
        return True


def build_qemu_preview_command(
    device_path: str,
    *,
    ovmf_path: Optional[str] = None,
    has_kvm: Optional[bool] = None,
) -> tuple[List[str], bool]:
    """Build QEMU preview argv using pflash for split OVMF_CODE images or -bios for unified OVMF."""
    ovmf_candidates = (
        "/usr/share/OVMF/OVMF_CODE_4M.fd",
        "/usr/share/OVMF/OVMF_CODE.fd",
        "/usr/share/ovmf/OVMF.fd",
        "/usr/share/qemu/OVMF.fd",
    )
    if ovmf_path is None:
        ovmf_path = next((c for c in ovmf_candidates if os.path.exists(c)), None)
    if has_kvm is None:
        has_kvm = os.path.exists("/dev/kvm")

    cmd = ["pkexec", "qemu-system-x86_64", "-m", "2048", "-smp", "2"]
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    cmd.extend(["-drive", f"file={device_path},format=raw,snapshot=on"])
    if ovmf_path:
        if os.path.basename(ovmf_path).startswith("OVMF_CODE"):
            # Split flash images (OVMF_CODE_4M.fd / OVMF_CODE.fd) fail with -bios on modern QEMU
            cmd.extend(["-drive", f"if=pflash,format=raw,readonly=on,file={ovmf_path}"])
        else:
            cmd.extend(["-bios", ovmf_path])
    return cmd, bool(ovmf_path)


def launch_qemu_preview(device_path: str) -> tuple[bool, str]:
    """Launch QEMU OVMF/BIOS read-only snapshot boot preview detached from UI."""
    if not DEVICE_RE.match(device_path):
        return False, "Chemin de périphérique invalide."
    if not shutil.which("qemu-system-x86_64"):
        return False, "QEMU n’est pas installé. Exécutez : sudo apt install qemu-system-x86 ovmf"

    cmd, has_ovmf = build_qemu_preview_command(device_path)
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    mode_txt = "UEFI OVMF" if has_ovmf else "BIOS Legacy"
    return True, f"Aperçu QEMU lancé en mode lecture seule (-snapshot) · {mode_txt}."
