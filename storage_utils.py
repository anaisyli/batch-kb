#!/usr/bin/env python3
"""Cross-platform storage profile, canonical UNC path translation, batch lock, and process helpers."""

from __future__ import annotations

import atexit
import ctypes
import json
import os
import re
import shutil
import signal
import socket
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


LOCK_FILE = ".batch.lock"
LOCK_HOURS = 6
MIN_FREE_BYTES = 20 * 1024 * 1024 * 1024  # 20 GB safety headroom


@dataclass
class StorageProfile:
    """Storage-agnostic destination config (Windows SMB/UNC, NAS, or Linux mount)."""

    shared_vault_root: str = ""  # 知识库分组目录，如 \\server\share\知识库\示例库
    shared_package_root: str = ""  # 只给旧初筛包发布用
    shared_batch_reports_root: str = ""
    project_archive_root: str = ""  # 项目档案目录（SEO-Runs）；有值时新项目走原位初筛记录
    registry_dir: str = ""
    claim_root: str = ""  # ADR-0004 发号机（共享盘根目录 _发号机）；空 = 不领号，沿用任务清单里的编号
    progress_root: str = ""  # ADR-0004 本组进度卡目录（<组>\_进度）；空 = 不写进度卡
    group: str = ""  # 本组名，写进进度卡和项目卡
    canonical_unc_prefix: str = ""
    drive_mappings: dict[str, str] = field(default_factory=dict)
    max_reducto_pages_per_batch: int = 500
    max_reducto_pages_per_project: int = 200

    def resolved_registry_dir(self) -> Path | None:
        if self.registry_dir:
            return Path(self.registry_dir)
        if self.shared_vault_root:
            return Path(self.shared_vault_root).parent / "_hub" / "registry"
        return None

    def resolved_batch_reports_root(self) -> Path | None:
        if self.shared_batch_reports_root:
            return Path(self.shared_batch_reports_root)
        if self.project_archive_root:
            return Path(self.project_archive_root) / "_批量建库记录"
        if self.shared_vault_root:
            return Path(self.shared_vault_root).parent / "03_批量建库记录"
        return None


def default_storage_profile() -> StorageProfile:
    return StorageProfile(
        shared_vault_root="",
        shared_package_root="",
        shared_batch_reports_root="",
        registry_dir="",
        canonical_unc_prefix="",
        drive_mappings={},
        max_reducto_pages_per_batch=500,
        max_reducto_pages_per_project=200,
    )


def load_storage_profile(path: Path | None) -> StorageProfile:
    if path is None or not path.is_file():
        return default_storage_profile()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"storage-profile 必须是 JSON 对象：{path}")
    return StorageProfile(
        shared_vault_root=str(data.get("shared_vault_root") or ""),
        shared_package_root=str(data.get("shared_package_root") or ""),
        shared_batch_reports_root=str(data.get("shared_batch_reports_root") or ""),
        project_archive_root=str(data.get("project_archive_root") or ""),
        registry_dir=str(data.get("registry_dir") or ""),
        claim_root=str(data.get("claim_root") or ""),
        progress_root=str(data.get("progress_root") or ""),
        group=str(data.get("group") or ""),
        canonical_unc_prefix=str(data.get("canonical_unc_prefix") or ""),
        drive_mappings={str(k).upper(): str(v) for k, v in (data.get("drive_mappings") or {}).items()},
        max_reducto_pages_per_batch=int(data.get("max_reducto_pages_per_batch") or 500),
        max_reducto_pages_per_project=int(data.get("max_reducto_pages_per_project") or 200),
    )


def save_storage_profile(path: Path, profile: StorageProfile) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(profile), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _wnet_unc_for_drive(drive: str) -> str | None:
    """Query Windows MPR for the UNC remote path of a mapped network drive like 'K:'."""
    if os.name != "nt":
        return None
    try:
        mpr = ctypes.windll.mpr
        buf_len = ctypes.c_ulong(1024)
        buf = ctypes.create_unicode_buffer(1024)
        rc = mpr.WNetGetConnectionW(drive, buf, ctypes.byref(buf_len))
        if rc == 0 and buf.value:
            return buf.value.rstrip("\\/")
    except Exception:
        return None
    return None


def to_canonical_path(path: Path | str, profile: StorageProfile | None = None) -> str:
    """Normalize a local or mapped-drive path to canonical UNC on Windows when available.

    - Already UNC (\\\\server\\share\\... or //server/share/...): normalized to \\\\server\\share\\... on Windows.
    - Mapped drive (e.g. K:\\foo): resolved via profile.drive_mappings or WNetGetConnectionW to UNC,
      preserving local K: drive usage while writing universal UNC links into shared vaults.
    - POSIX: returns resolved POSIX path string.
    """
    raw = str(path).strip()
    if not raw:
        return ""
    if os.name != "nt" and not (raw.startswith("\\\\") or re.match(r"^[A-Za-z]:[\\/]", raw)):
        return str(Path(raw).resolve())

    # Handle UNC strings (both \\host\share and //host/share)
    if raw.startswith("\\\\") or raw.startswith("//"):
        normalized = "\\\\" + raw.lstrip("\\/").replace("/", "\\")
        return normalized.rstrip("\\") or normalized

    # Handle Windows drive-letter paths (even when unit-tested on POSIX with explicit drive_mappings)
    m = re.match(r"^([A-Za-z]:)(.*)$", raw)
    if m:
        drive = m.group(1).upper()
        rest = m.group(2).replace("/", "\\")
        mappings = {k.upper().rstrip("\\/"): v.rstrip("\\/") for k, v in (profile.drive_mappings if profile else {}).items()}
        mapped = mappings.get(drive) or _wnet_unc_for_drive(drive)
        if not mapped and profile and profile.canonical_unc_prefix:
            # The shared roots' own drive letter stands for canonical_unc_prefix when nothing else resolves it.
            shared_drives = {r[:2].upper() for r in (profile.shared_vault_root, profile.shared_package_root,
                                                      profile.project_archive_root)
                             if re.match(r"^[A-Za-z]:", r or "")}
            if drive in shared_drives:
                mapped = profile.canonical_unc_prefix.rstrip("\\/")
        if mapped:
            mapped_norm = "\\\\" + mapped.lstrip("\\/").replace("/", "\\") if mapped.startswith(("\\\\", "//")) else mapped
            suffix = rest if rest.startswith("\\") or not rest else "\\" + rest
            return (mapped_norm.rstrip("\\") + suffix).rstrip("\\")

    return str(Path(raw).resolve()) if os.name == "nt" else raw


def long_path(path: Path | str) -> str:
    text = os.path.abspath(str(path))
    if os.name == "nt" and len(text) >= 240 and not text.startswith("\\\\?\\"):
        if text.startswith("\\\\"):
            return "\\\\?\\UNC\\" + text[2:]
        return "\\\\?\\" + text
    return text


def alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(handle)
            return code.value == 259  # STILL_ACTIVE
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class BatchLock:
    """PID + host + timestamp batch lock with automatic dead-process recovery."""

    def __init__(self, work_root: Path, command: str) -> None:
        self.work_root = work_root
        self.command = command
        self.lock_path = work_root / LOCK_FILE
        self.host = socket.gethostname()
        self.pid = str(os.getpid())
        self._acquired = False

    def acquire(self) -> None:
        self.work_root.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    parts = (self.lock_path.read_text(encoding="utf-8").split("\t") + ["", "", "", ""])[:4]
                    pid_s, other_host, when_s, holder = parts
                    started = datetime.fromisoformat(when_s)
                except (OSError, ValueError):
                    pid_s, other_host, started, holder = "", "", datetime.min, ""
                fresh = datetime.now() - started < timedelta(hours=LOCK_HOURS)
                if pid_s == self.pid and other_host == self.host:
                    self._acquired = True
                    return
                held = fresh and (other_host != self.host or (pid_s.isdigit() and alive(int(pid_s))))
                if held:
                    raise SystemExit(
                        f"另一个批量任务正在运行：{holder.strip() or 'batch'}（主机 {other_host}，进程 {pid_s}，开始于 {started:%Y-%m-%d %H:%M}）。"
                        f"等它跑完再试；确认已退出可删除 {self.lock_path}。"
                    )
                try:
                    self.lock_path.unlink()
                except OSError as exc:
                    raise SystemExit(f"无法清理失效锁文件 {self.lock_path}：{exc}") from exc
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(f"{self.pid}\t{self.host}\t{datetime.now().isoformat(timespec='seconds')}\t{self.command}\n")
            self._acquired = True
            atexit.register(self.release)
            return
        raise SystemExit(f"无法获取批量锁 {self.lock_path}")

    def release(self) -> None:
        if not self._acquired:
            return
        try:
            if self.lock_path.is_file():
                parts = self.lock_path.read_text(encoding="utf-8").split("\t")[:2]
                if parts == [self.pid, self.host]:
                    self.lock_path.unlink()
        except OSError:
            pass
        self._acquired = False

    def __enter__(self) -> "BatchLock":
        self.acquire()
        return self

    def __exit__(self, *_: Any) -> None:
        self.release()


def kill_tree(proc: subprocess.Popen[Any]) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            proc.kill()


def check_disk_space(path: Path, required_bytes: int = 0) -> dict[str, Any]:
    probe = path.resolve()
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    usage = shutil.disk_usage(probe)
    threshold = max(MIN_FREE_BYTES, required_bytes)
    return {
        "path": str(probe),
        "free_gb": round(usage.free / (1024 ** 3), 1),
        "total_gb": round(usage.total / (1024 ** 3), 1),
        "required_gb": round(required_bytes / (1024 ** 3), 1),
        "low_space": usage.free < threshold,
    }
