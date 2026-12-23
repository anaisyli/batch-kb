#!/usr/bin/env python3
"""面向优化师的批量建库调度 CLI（纯 Python 标准库，兼容 Windows 与 Linux）。

主流程（4 步完成一批项目）：
  1. init     初始化工作区（支持 --raw-root 扫描或 --csv 导入任意命名文件夹）
  2. estimate 开跑前单表预估（文件量、页数、预计耗时、Token 区间、本机空间检查）
  3. prep     一键串联：批量初筛 + 校验 + 阶段1预检，并自动生成《批次确认与D类勾选页.html》
  4. build    读入确认结果，按磁盘断点续跑至本机待发布库（极速版默认全读画册/PPT）
  5. report   生成统一批量建库报告与发布选择表
  6. release  自选达标知识库成对发布到共享目录，自动修复 UNC 原件链接并防覆盖老库
  7. cleanup  清理已发布项目的临时 run/_working 目录释放本机空间
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from confirm_page import build_batch_confirm_html, group_d_items, load_batch_approval, screen_summary  # noqa: E402
from estimator import estimate_project, load_weights, render_estimate_reports  # noqa: E402
from storage_utils import (  # noqa: E402
    BatchLock,
    StorageProfile,
    check_disk_space,
    kill_tree,
    load_storage_profile,
    long_path,
    save_storage_profile,
    to_canonical_path,
)


CONFIG_NAME = "batch-config.json"
TASKS_NAME = "tasks.csv"
LEGACY_TASKS_NAME = "任务清单.csv"
STORAGE_PROFILE_NAME = "storage-profile.json"
WEIGHTS_NAME = "estimator-weights.json"
SCREEN_APPROVAL = "批准-初筛.txt"
BUILD_APPROVAL = "批准-建库.txt"
SUMMARY_MD = "02_阶段1汇总确认表.md"
SUMMARY_CSV = "02_阶段1汇总确认表.csv"
CONFIRM_HTML = "批次确认与D类勾选页.html"
REPORT_MD = "03_批量建库报告.md"
REPORT_CSV = "03_批量建库报告.csv"
REPORT_JSON = "03_批量建库报告.json"
PUBLISH_CSV = "publish-selection.csv"
RELEASE_LOG = "04_发布记录.jsonl"
STOP_FILE = "STOP"
SCHEMA_FILE = ".result-schema.json"
CARD_NAME = "阶段1确认卡.md"
PLACEHOLDER = "【请填写"

PROJECT_DIR = re.compile(r"^(P-\d{3,4})[_\-\s]+(.+)$")
# Project IDs become folder names: letters, digits, "-" and "_" only, so no ID can point outside the workspace.
SAFE_PID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
PROJECT_ID = re.compile(r"P-(\d{3,4})")
PROJECT_RANGE = re.compile(r"P-(\d{3,4})\s*[~～至到—–-]\s*P-(\d{3,4})")

COLUMNS = [
    "项目ID", "公司名", "官网", "负责人", "原始资料", "项目文件夹", "模式", "跳过",
    "状态", "阶段", "最近说明", "需人处理", "问题类别", "更新时间", "批次",
]
DEFAULT_RUNS_ROOT = "K:\\SEO-Runs"
RECORD_DIR = "02_初筛记录"
SCREEN_CSV = "初筛清单.csv"
SCREEN_SETTINGS = "初筛设置.json"
SCREEN_NOTE = "初筛说明.md"
FOLDER_UNSURE = "需确认"
FOLDER_PREFIX = re.compile(r"^\s*(?:P-\d{3,4}[_\-\s]+|\d+\s*[.．、_\-\s]\s*)", re.I)
FOLDER_SUFFIXES = ("客户提供知识库", "知识库", "SEO")
BUILD_DIR = "04_知识库构建"
WEBSITE_CANDIDATE = "website-candidate.json"
RECEIPT_REL = Path("05_数据与审核/50_运行记录/compile-enterprise-knowledge-receipt.json")
RELEASE_RECEIPT_REL = Path("05_数据与审核/50_运行记录/release-receipt.json")

DEFAULT_AGENT = [
    "codex", "exec", "--sandbox", "workspace-write", "--skip-git-repo-check",
    "-c", "sandbox_workspace_write.network_access=true",
    "-c", "shell_environment_policy.ignore_default_excludes=true",
]
RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["done", "continue", "need_human", "failed"]},
        "stage": {"type": "string"},
        "summary": {"type": "string"},
        "human_action": {"type": "string"},
    },
    "required": ["status", "stage", "summary", "human_action"],
    "additionalProperties": False,
}
UNATTENDED = """
这是无人值守的批量运行，没有人能实时回答问题：
- 不要停下来等用户回复。能按 Skill 规则自己判断的，自己判断并落盘。
- 只有遇到 Skill 规定必须由人决定的事才停下，status 回 need_human，并在 human_action 写清楚要人做什么（如：授权范围不清、云端识别页数或费用超限、Token 失效或额度用完、官网完全抓不到、必须人工拍板的高风险待办）。
- 客户确认网页只生成、不发送；不要联系客户。
- 结束时只按要求的 JSON 格式回报：status（done / continue / need_human / failed）、stage（当前阶段）、summary（一两句话）、human_action（没有就写空字符串）。
"""

STAGE_CN = {
    "not_started": "未开始建库",
    "stage1_plan": "阶段1",
    "stage2_extract": "阶段2",
    "stage3_page_check": "阶段3",
    "stage4_governance": "阶段4",
    "stage5_curate_publish": "阶段5",
    "done": "已建库(本地)",
    "status_error": "状态查询失败",
}

_io_lock = threading.Lock()
DRY_RUN = False


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def log(msg: str) -> None:
    with _io_lock:
        print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(long_path(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_folder_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"|?*\\/\x00-\x1f]', "_", (name or "").strip()).strip(" .")
    return cleaned[:70] or "company"


def default_work_root() -> Path:
    """Choose a fixed local disk workspace directory automatically (never on SMB/network shares)."""
    if os.name == "nt":
        try:
            import ctypes
            if ctypes.windll.kernel32.GetDriveTypeW("D:\\") == 3:  # DRIVE_FIXED
                return Path("D:/KB-Batch/workspace")
        except Exception:
            pass
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return Path(base) / "batch-kb" / "workspace"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "batch-kb" / "workspace"


# ---------- 配置与任务表 ----------

def load_config(work_root: Path) -> dict[str, Any]:
    path = work_root / CONFIG_NAME
    if not path.is_file():
        raise SystemExit(f"找不到 {path}，请先运行 init。")
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["work_root"] = str(work_root)
    cfg.setdefault("staged_vault_root", str(work_root / "staged_vaults"))
    cfg.setdefault("storage_profile", str(work_root / STORAGE_PROFILE_NAME))
    cfg.setdefault("agent_type", "codex")
    cfg.setdefault("max_reducto_pages_per_batch", 500)
    cfg.setdefault("max_reducto_pages_per_project", 200)
    return cfg


def tasks_file_path(work_root: Path) -> Path:
    new = work_root / TASKS_NAME
    legacy = work_root / LEGACY_TASKS_NAME
    if new.is_file() or not legacy.is_file():
        return new
    return legacy


def load_tasks(work_root: Path) -> dict[str, dict[str, str]]:
    path = tasks_file_path(work_root)
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = {}
        for row in csv.DictReader(fh):
            pid = (row.get("项目ID") or "").strip()
            if not pid:
                continue
            item = {c: (row.get(c) or "").strip() for c in COLUMNS}
            if item["模式"] == "极简版":  # --fast was removed (2026-12-11); old task lists fall back to 极速版
                item["模式"] = "极速版"
            if not item["模式"]:
                item["模式"] = "极速版"
            if not item["跳过"]:
                item["跳过"] = "否"
            rows[pid] = item
        return rows


def save_tasks(work_root: Path, tasks: dict[str, dict[str, str]]) -> None:
    path = work_root / TASKS_NAME
    with _io_lock:
        try:
            with path.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=COLUMNS)
                writer.writeheader()
                writer.writerows(tasks[k] for k in sorted(tasks))
        except PermissionError:
            print(f"!! 写不进 {path.name}（可能正被 Excel 打开）。进度已保存在磁盘，关掉 Excel 后运行 status 会同步。", flush=True)


def update_task(work_root: Path, tasks: dict[str, dict[str, str]], pid: str, **fields: str) -> None:
    with _io_lock:
        tasks[pid].update({k: v for k, v in fields.items() if k in COLUMNS}, 更新时间=now())
    save_tasks(work_root, tasks)
    write_progress(work_root, tasks, pid)


_progress_cache: dict[str, Any] = {}


def effective_progress_root(profile: StorageProfile, skills_dir: Path | None = None) -> str:
    """progress_root as configured, else the shared rule of compile's claim_id.default_progress_root
    (<共享盘>\\_进度\\<组>, next to _发号机): a workspace that claims numbers always writes progress cards."""
    if profile.progress_root or not profile.claim_root:
        return profile.progress_root
    group = profile.group or (Path(profile.shared_vault_root).name if profile.shared_vault_root else "")
    module = _compile_module(skills_dir or default_skills_dir(), "claim_id")
    if module is not None and hasattr(module, "default_progress_root"):
        return module.default_progress_root(profile.claim_root, group)
    return str(Path(profile.claim_root).parent / "_进度" / (group or "未分组"))


def _progress_target(work_root: Path) -> tuple[Any, StorageProfile] | None:
    key = str(Path(work_root).resolve())
    if not _progress_cache.get(key):  # a missing target is looked up again: the profile may have been fixed meanwhile
        target = None
        try:
            cfg = json.loads((Path(work_root) / CONFIG_NAME).read_text(encoding="utf-8"))
            prof_path = cfg.get("storage_profile") or str(Path(work_root) / STORAGE_PROFILE_NAME)
            profile = load_storage_profile(Path(prof_path))
            skills = Path(cfg.get("skills_dir") or default_skills_dir())
            profile.progress_root = effective_progress_root(profile, skills)
            if profile.progress_root:
                module = _compile_module(skills, "progress_card")
                target = (module, profile) if module else None
                if module is None and key not in _progress_cache:
                    print("提示：compile-enterprise-knowledge 缺少 scripts/progress_card.py，这次不写进度卡。", flush=True)
        except (OSError, ValueError):
            target = None
        _progress_cache[key] = target
    return _progress_cache[key]


def write_progress(work_root: Path, tasks: dict[str, dict[str, str]], pid: str) -> None:
    """ADR-0004 progress card: the dashboard's only view of builds on this computer. Never blocks the build."""
    if DRY_RUN:
        return
    try:
        target = _progress_target(work_root)
        if not target:
            return
        module, profile = target
        row = tasks.get(pid) or {}
        record = ""
        if profile.project_archive_root and _folder_ok(row.get("项目文件夹", "")):
            record = str(Path(profile.project_archive_root) / row["项目文件夹"] / RECORD_DIR)
        module.write_card(profile.progress_root, pid, {
            "company": row.get("公司名", ""), "owner": row.get("负责人", ""),
            "group": profile.group or (Path(profile.shared_vault_root).name if profile.shared_vault_root else ""),
            "raw_dir": row.get("原始资料", ""), "record": record, "vault_root": profile.shared_vault_root,
            "mode": row.get("模式", ""), "batch": row.get("批次", ""), "status": row.get("状态", ""),
            "stage": row.get("阶段", ""), "note": row.get("最近说明", ""), "need_human": row.get("需人处理", ""),
            "problem": row.get("问题类别", ""), "skipped": row.get("跳过", "") == "是",
        })
    except Exception as exc:  # noqa: BLE001 - a dashboard side channel must not break the build
        print(f"提示：写进度卡失败（{exc}），不影响建库。", flush=True)


def _local_drive(drive: str) -> bool:
    """True for a local fixed/removable disk; a network, missing or unknown drive is not local."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(drive.upper() + "\\") in (2, 3, 6)
    except Exception:
        return False


def to_shared_unc(raw: str, profile: StorageProfile, label: str) -> str:
    """Canonical UNC for a shared folder; a mapped drive without a known UNC stops, a local path only warns."""
    text = (raw or "").strip().rstrip("\\/")
    canon = to_canonical_path(text, profile)
    if canon.startswith("\\\\"):
        return canon
    m = re.match(r"^([A-Za-z]:)", text)
    if m and not _local_drive(m.group(1)):
        drive = m.group(1).upper()
        raise SystemExit(f"{label} {text} 在映射盘 {drive} 上，但查不到它对应的共享盘地址（UNC）。"
                         f"请加 --drive-map {drive}=\\\\服务器\\共享目录 后重跑。")
    print(f"注意：{label} {canon} 是本机路径，同事的电脑打不开；正式使用请改放共享盘。")
    return canon


def _folder_key(name: str) -> str:
    key = FOLDER_PREFIX.sub("", (name or "").strip())
    changed = True
    while changed:
        changed = False
        for suffix in FOLDER_SUFFIXES:
            if len(key) > len(suffix) and key.upper().endswith(suffix.upper()):
                key = key[: -len(suffix)].rstrip(" _-－—")
                changed = True
    return key.strip().casefold()


def match_project_folder(runs_root: Path, company: str, raw_dir: str) -> tuple[str, list[str]]:
    """Find the project's SEO-Runs folder by company or raw-folder name; ambiguous matches need a person."""
    keys = {_folder_key(company), _folder_key(Path(raw_dir).name)} - {""}
    try:
        names = sorted(d.name for d in runs_root.iterdir() if d.is_dir() and not d.name.startswith(("_", ".")))
    except OSError:
        names = []
    hits = [n for n in names if _folder_key(n) in keys]
    if len(hits) == 1:
        return hits[0], []
    if hits:
        return FOLDER_UNSURE, hits
    return safe_folder_name(company), []


def assign_project_folders(work: Path, tasks: dict[str, dict[str, str]], profile: StorageProfile, pids: list[str]) -> None:
    if not profile.project_archive_root:
        return
    runs_root = Path(profile.project_archive_root)
    changed = False
    for pid in pids:
        row = tasks[pid]
        if row.get("项目文件夹") and row["项目文件夹"] != FOLDER_UNSURE:
            continue
        folder, hits = match_project_folder(runs_root, row.get("公司名") or pid, row.get("原始资料") or "")
        row["项目文件夹"] = folder
        if hits:
            row.update(状态="需人处理", 问题类别="项目文件夹", 更新时间=now(),
                       需人处理=f"项目档案目录 {runs_root} 下有多个候选文件夹：{'、'.join(hits)}；"
                       "请在 tasks.csv「项目文件夹」列填写其中一个后重跑")
        changed = True
    if changed:
        save_tasks(work, tasks)


def default_skills_dir() -> Path:
    for candidate in (Path.home() / ".codex" / "skills", Path.home() / ".agents" / "skills", HERE.parent):
        if (candidate / "compile-enterprise-knowledge" / "SKILL.md").is_file():
            return candidate.resolve()
    return (Path.home() / ".codex" / "skills").resolve()


# ---------- 路径、缓存校验与阶段检测 ----------

def _compile_module(skills_dir: Path, name: str):
    """Load one script of compile-enterprise-knowledge (claim_id / progress_card) by path."""
    import importlib.util
    path = Path(skills_dir) / "compile-enterprise-knowledge" / "scripts" / f"{name}.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(f"cek_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def company_from_folder(name: str) -> str:
    """示例甲客户提供知识库 -> 示例甲; 65.示例乙科技有限公司 -> 示例乙科技有限公司."""
    key = FOLDER_PREFIX.sub("", (name or "").strip())
    changed = True
    while changed:
        changed = False
        for suffix in FOLDER_SUFFIXES:
            if len(key) > len(suffix) and key.upper().endswith(suffix.upper()):
                key = key[: -len(suffix)].rstrip(" _-－—")
                changed = True
    return key.strip() or name


class IdClaimer:
    """ADR-0004: with a 发号机 configured, every new project takes a company-wide number at init.

    The number lands in <项目档案目录>\\<项目文件夹>\\02_初筛记录\\项目卡.json; a later import of the same
    raw folder (this workspace's task list, or the card on the share) reuses it instead of claiming again.
    """

    def __init__(self, skills_dir: Path, profile: StorageProfile) -> None:
        self.profile = profile
        self.root = Path(profile.claim_root) if profile.claim_root else None
        self.runs_root = Path(profile.project_archive_root) if profile.project_archive_root else None
        self.group = profile.group or (Path(profile.shared_vault_root).name if profile.shared_vault_root else "")
        self.progress_root = profile.progress_root
        self.vault_root = Path(profile.shared_vault_root) if profile.shared_vault_root else None
        self.module = None
        if self.root:
            self.module = _compile_module(skills_dir, "claim_id")
            if self.module is None:
                raise SystemExit("配置了发号机，但 compile-enterprise-knowledge 太旧，缺少 scripts/claim_id.py，请先更新。")
            if not self.runs_root:
                raise SystemExit("领号要把项目卡写进 SEO-Runs 的初筛记录，请先配置项目档案目录（--runs-root）。")

    @property
    def on(self) -> bool:
        return self.root is not None

    def locate(self, tasks: dict[str, dict[str, str]], raw_dir: str, company: str, folder: str) -> tuple[str, str]:
        """Phase 1, claims nothing: (ID this workspace already gave the raw folder or "", project folder).
        Raises ValueError for a problem a person must fix."""
        known = ""
        def location(path: str) -> str:
            return os.path.normcase(os.path.realpath(to_canonical_path(path, self.profile)))

        raw_key = location(raw_dir)
        for pid, row in tasks.items():
            if row.get("原始资料") and location(row["原始资料"]) == raw_key:
                if row.get("公司名") and row["公司名"].strip().casefold() != company.strip().casefold():
                    raise ValueError(f"{pid} 的任务清单公司为「{row['公司名']}」，本次为「{company}」，请核对")
                saved = row.get("项目文件夹") or ""
                if _folder_ok(saved):
                    if _folder_ok(folder) and saved.casefold() != folder.casefold():
                        raise ValueError(f"{pid} 的任务清单档案目录为「{saved}」，本次为「{folder}」，请核对")
                    folder = saved
                known = pid
                break
        if not _folder_ok(folder):
            folder, hits = match_project_folder(self.runs_root, company, raw_dir)
            if hits:
                raise ValueError(f"{company}：项目档案目录 {self.runs_root} 下有多个候选文件夹（{'、'.join(hits)}），"
                                 "请在导入清单的「项目文件夹」列写明一个再导入，避免同一个客户领两个号")
        return known, folder

    def take(self, hint: str, raw_dir: str, company: str, folder: str, owner: str = "",
             website: str = "", required_id: str = "") -> tuple[str, str]:
        """Phase 2, only after every project passed locate(): reuse the card's number or claim one."""
        record = self.runs_root / folder / RECORD_DIR
        try:
            got = self.module.claim_for_project(self.root, record, company=company, group=self.group, owner=owner,
                                                website=website, raw_dirs=[to_canonical_path(raw_dir, self.profile)],
                                                wanted=hint, required_id=required_id,
                                                progress_root=self.progress_root, vault_root=self.vault_root)
        except self.module.ClaimError as exc:
            raise SystemExit(f"{exc}。领不到号就不开工：请确认已连上共享盘后重跑 init。") from exc
        note = got["note"]
        if got["reused"] and hint and hint != got["project_id"]:
            note = f"{company} 的项目卡上已经是 {got['project_id']}，不用清单里的 {hint}"
        return got["project_id"], note


# Folders under a raw root that are never a client when every folder counts as a project (发号机 on).
NOT_A_CLIENT = re.compile(r"^(?:[._~]|\$|新建文件夹)")


def _empty_dir(folder: Path) -> bool:
    try:
        with os.scandir(folder) as it:
            return not any(True for _ in it)
    except OSError:
        return True


def check_pid(pid: str) -> str:
    if not SAFE_PID.match(pid or ""):
        raise SystemExit(f"项目编号「{pid}」不合规：只能用字母、数字、横线和下划线（如 P-001），请改任务清单后重跑。")
    return pid


def _is_link_or_reparse(path: Path) -> bool:
    """Detect symlinks, Windows junctions, or reparse points without following them."""
    s = str(path)
    if path.is_symlink() or os.path.islink(s):
        return True
    if os.name == "nt":
        isjunction = getattr(os.path, "isjunction", None)
        if callable(isjunction) and isjunction(s):
            return True
        try:
            st = os.lstat(long_path(path))
            if getattr(st, "st_file_attributes", 0) & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                return True
        except OSError:
            pass
    return False


def _assert_no_links_below(folder: Path, top: Path) -> None:
    """Refuse when folder or any directory between it and top (exclusive) is a link/junction.

    Resolving a path through a junctioned parent would make an outside folder look like a child of root."""
    top_n = os.path.normcase(os.path.abspath(top))
    cur = Path(os.path.abspath(folder))
    while os.path.normcase(str(cur)) != top_n:
        if _is_link_or_reparse(cur):
            raise SystemExit(f"拒绝删除 {folder}：路径中的 {cur} 是符号链接或目录联接（junction），禁止沿链接删除。")
        if cur.parent == cur:
            raise SystemExit(f"拒绝删除 {folder}：不在 {top} 之内。")
        cur = cur.parent


def safe_rmtree(folder: Path, root: Path, *, allowed_names: set[str] | None = None, trusted_root: Path | None = None) -> None:
    """Delete folder only when it is a real direct child directory inside root (never links/junctions).

    With trusted_root, every directory from folder up to trusted_root must also be a real directory."""
    folder_p = Path(folder)
    if _is_link_or_reparse(folder_p):
        raise SystemExit(f"拒绝删除 {folder_p}：检测到符号链接或目录联接（junction），禁止沿链接删除。")
    if trusted_root is not None:
        _assert_no_links_below(folder_p, trusted_root)
    if allowed_names is not None and folder_p.name not in allowed_names:
        raise SystemExit(f"拒绝删除 {folder_p}：仅允许清理 {sorted(allowed_names)}。")
    target, base = folder_p.resolve(), Path(root).resolve()
    if (
        target == base
        or not target.is_relative_to(base)
        or folder_p.parent.resolve() != base
        or target != base / folder_p.name
    ):
        raise SystemExit(f"拒绝删除 {target}：不在 {base} 的直接子目录之内。")
    shutil.rmtree(long_path(target))


def raw_dir_fingerprint(raw_dir: Path) -> str:
    """Compute a lightweight deterministic fingerprint of raw files (relative path, size, mtime_ns)."""
    h = hashlib.sha256()
    root_s = long_path(raw_dir)
    entries: list[str] = []
    for root, dirnames, filenames in os.walk(root_s):
        dirnames.sort()
        filenames.sort()
        root_p = Path(root.removeprefix("\\\\?\\"))
        for fname in filenames:
            fpath = root_p / fname
            rel = fpath.relative_to(raw_dir).as_posix()
            try:
                st = os.stat(long_path(fpath))
                entries.append(f"{rel}\t{st.st_size}\t{st.st_mtime_ns}")
            except OSError:
                entries.append(f"{rel}\tmissing")
    h.update("\n".join(entries).encode("utf-8"))
    return h.hexdigest()


def _load_project_state(p: dict[str, Path]) -> dict[str, Any]:
    state_path = p["state"]
    if not state_path.is_file():
        return {}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_project_state(p: dict[str, Path], data: dict[str, Any]) -> None:
    p["state"].parent.mkdir(parents=True, exist_ok=True)
    p["state"].write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _folder_ok(name: str) -> bool:
    return bool(name) and name not in (FOLDER_UNSURE, ".", "..") and not re.search(r'[<>:"|?*\\/\x00-\x1f]', name)


def attach_records(cfg: dict[str, Any], tasks: dict[str, dict[str, str]]) -> None:
    """Remember each project's on-share 02_初筛记录 when the profile opts into the in-place layout."""
    prof_path = cfg.get("storage_profile")
    profile = load_storage_profile(Path(prof_path)) if prof_path else None
    root = profile.project_archive_root if profile else ""
    cfg["_runs_root"] = root
    cfg["_records"] = {
        pid: str(Path(root) / row["项目文件夹"] / RECORD_DIR)
        for pid, row in tasks.items() if root and _folder_ok(row.get("项目文件夹", ""))
    }


def legacy_packages(cfg: dict[str, Any], pid: str, row: dict[str, str]) -> list[Path]:
    """Old 02_初筛包* folders beside the record, so scan can keep their item IDs."""
    root = cfg.get("_runs_root") or ""
    if not root or not _folder_ok(row.get("项目文件夹", "")):
        return []
    folder = Path(root) / row["项目文件夹"]
    try:
        return sorted(d for d in folder.iterdir() if d.is_dir() and d.name.startswith("02_初筛包")
                      and (d / "审计记录" / "package-manifest.json").is_file())
    except OSError:
        return []


def proj_paths(cfg: dict[str, Any], pid: str) -> dict[str, Any]:
    base = Path(cfg["work_root"]) / "projects" / check_pid(pid)
    # Backward compatibility with older layout directly under work_root/<PID>
    legacy_base = Path(cfg["work_root"]) / pid
    if legacy_base.is_dir() and not base.exists():
        base = legacy_base
    legacy_pkg = base / "02_初筛包"
    record = (cfg.get("_records") or {}).get(pid)
    # A project already screened into a local old-style package keeps using it.
    use_record = bool(record) and not (legacy_pkg / "审计记录" / "package-manifest.json").is_file()
    return {
        "base": base,
        "package": Path(record) if use_record else legacy_pkg,
        "record": use_record,
        "working": base / "_working",
        "run": base / "run",
        "logs": base / "logs",
        "card": base / CARD_NAME,
        "verify_cache": base / ".verify-cache.json",
        "metrics": base / "metrics.jsonl",
        "state": base / "project-state.json",
    }


def find_vault(vault_root: Path, pid: str) -> Path | None:
    if not vault_root.is_dir():
        return None
    hits = sorted(p for p in vault_root.glob(f"{pid}_*") if p.is_dir())
    return hits[0] if hits else None


def staged_vault_of(cfg: dict[str, Any], pid: str) -> Path | None:
    return find_vault(Path(cfg["staged_vault_root"]), pid)


def skill_script(cfg: dict[str, Any], skill: str, name: str) -> Path:
    return Path(cfg["skills_dir"]) / skill / "scripts" / name


def run_json(cmd: list[str], timeout: int = 600) -> tuple[dict[str, Any] | None, str]:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return None, "超时"
    try:
        return json.loads(proc.stdout), ""
    except json.JSONDecodeError:
        return None, (proc.stderr or proc.stdout)[-400:].strip()


def record_digest(record: Path) -> str:
    return hashlib.sha256("".join(sha256_file(record / n) for n in (SCREEN_CSV, SCREEN_SETTINGS)).encode()).hexdigest()


def package_ok(cfg: dict[str, Any], pid: str, *, use_cache: bool = True, raw_dir: Path | None = None) -> bool:
    """Old package: verify_package.py; in-place record: screen_sources.py check. Both cached per raw fingerprint."""
    p = proj_paths(cfg, pid)
    if p["record"]:
        key, inputs = "record_sha256", [p["package"] / SCREEN_CSV, p["package"] / SCREEN_SETTINGS]
    else:
        key, inputs = "manifest_sha256", [p["package"] / "审计记录" / "package-manifest.json"]
    if not all(f.is_file() for f in inputs):
        return False
    cur_fp = raw_dir_fingerprint(raw_dir) if (raw_dir and raw_dir.is_dir()) else ""
    state = _load_project_state(p)
    if cur_fp and state.get("screened_raw_fingerprint") and state.get("screened_raw_fingerprint") != cur_fp:
        return False
    manifest_hash = record_digest(p["package"]) if p["record"] else sha256_file(inputs[0])
    if use_cache and p["verify_cache"].is_file():
        try:
            cached = json.loads(p["verify_cache"].read_text(encoding="utf-8"))
            fp_ok = (not cur_fp) or (not cached.get("raw_fingerprint")) or (cached.get("raw_fingerprint") == cur_fp)
            if fp_ok and cached.get(key) == manifest_hash and cached.get("verified") is True:
                return True
        except (OSError, json.JSONDecodeError):
            pass

    if p["record"]:
        cmd = [sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "screen_sources.py")),
               "check", "--record", str(p["package"])]
    else:
        cmd = [sys.executable, str(skill_script(cfg, "prepare-seo-knowledge-materials", "verify_package.py")), str(p["package"])]
        for flag, name in (("--extract-status", "extract-status.json"), ("--mail-candidates", "mail-candidates.jsonl")):
            found = sorted(p["working"].rglob(name)) if p["working"].is_dir() else []
            if found:
                cmd += [flag, str(found[-1])]
    data, _ = run_json(cmd)
    ok = bool(data and data.get("verified"))
    p["verify_cache"].parent.mkdir(parents=True, exist_ok=True)
    cache_obj: dict[str, Any] = {key: manifest_hash, "verified": ok, "checked_at": now()}
    if p["record"] and data and data.get("problems"):
        cache_obj["problems"] = list(data["problems"])[:20]
    if cur_fp:
        cache_obj["raw_fingerprint"] = cur_fp
    p["verify_cache"].write_text(
        json.dumps(cache_obj, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if ok and cur_fp:
        state["raw_fingerprint"] = cur_fp
        state["screened_raw_fingerprint"] = cur_fp
        _save_project_state(p, state)
    return ok


def kb_stage(cfg: dict[str, Any], pid: str, *, package_override: Path | None = None) -> dict[str, Any]:
    p = proj_paths(cfg, pid)
    vault = staged_vault_of(cfg, pid)
    if not (p["run"] / BUILD_DIR).is_dir():
        if vault and (vault / RECEIPT_REL).is_file():
            return {"stage": "done", "verified": True, "published": True, "gate": "none", "from_vault_only": True}
        return {"stage": "not_started", "gate": "none"}
    pkg = package_override if package_override is not None else p["package"]
    cmd = [
        sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "kb_next.py")), "status",
        "--out", str(p["run"]), "--package", str(pkg),
    ]
    if vault:
        cmd += ["--vault", str(vault)]
    data, err = run_json(cmd)
    return data or {"stage": "status_error", "detail": err, "gate": "error"}


def progress_key(status: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in status.items() if k not in ("instruction", "next_chat_prompt")},
                      ensure_ascii=False, sort_keys=True)


def classify_gate(status: dict[str, Any], result: dict[str, Any]) -> str:
    text = f"{result.get('summary', '')} {result.get('human_action', '')}"
    if "费用" in text or "Reducto" in text or "页数超限" in text:
        return "费用"
    if "Token" in text or "Key" in text or "凭证" in text or "MINERU" in text or "REDUCTO" in text or "额度" in text:
        return "凭证"
    if "官网" in text or "抓取" in text:
        return "官网"
    if "授权" in text or "范围" in text or "确认" in text:
        return "授权"
    if result.get("status") == "failed":
        return "失败"
    if not text.strip() and status.get("gate") == "human_approval":
        return "授权"
    return "人工处理"


# ---------- AI 适配器调用 ----------

def resolve_agent(cfg: dict[str, Any]) -> list[str]:
    cmd = list(cfg.get("agent_cmd") or DEFAULT_AGENT)
    exe = shutil.which(cmd[0])
    if not exe and not Path(cmd[0]).is_file() and not DRY_RUN:
        raise SystemExit(f"找不到命令 {cmd[0]}。请先安装对应 CLI（如 npm install -g @openai/codex && codex login），或在 batch-config.json 修改 agent_cmd。")
    return [exe or cmd[0]] + cmd[1:]


def _parse_token_usage(log_text: str) -> tuple[int | None, int | None]:
    # Best-effort parse across CLI stdout logs (e.g. "tokens used: 12345" or JSON usage)
    m_in = re.search(r'"input_tokens"\s*:\s*(\d+)', log_text)
    m_out = re.search(r'"output_tokens"\s*:\s*(\d+)', log_text)
    if m_in or m_out:
        return (int(m_in.group(1)) if m_in else 0, int(m_out.group(1)) if m_out else 0)
    m_tot = re.search(r"(?i)tokens?\s*(?:used)?\s*[:=]\s*([\d,]+)", log_text)
    if m_tot:
        return int(m_tot.group(1).replace(",", "")), 0
    return None, None


def run_agent(cfg: dict[str, Any], pid: str, row: dict[str, str], label: str, prompt: str) -> dict[str, Any]:
    p = proj_paths(cfg, pid)
    p["logs"].mkdir(parents=True, exist_ok=True)
    p["base"].mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    schema = Path(cfg["work_root"]) / SCHEMA_FILE
    if not schema.is_file():
        schema.write_text(json.dumps(RESULT_SCHEMA, ensure_ascii=False, indent=2), encoding="utf-8")

    result_file = p["logs"] / f"{stamp}-{label}-result.json"
    log_file = p["logs"] / f"{stamp}-{label}.log"
    (p["logs"] / f"{stamp}-{label}-prompt.txt").write_text(prompt, encoding="utf-8")

    agent_type = cfg.get("agent_type", "codex")
    base_cmd = resolve_agent(cfg)
    raw_dir = str(Path(row["原始资料"]).resolve()) if row.get("原始资料") else str(p["base"])
    skills_dir = str(Path(cfg["skills_dir"]).resolve())
    staged_root = str(Path(cfg["staged_vault_root"]).resolve())

    local_review = label in {"review_brief", "review_plan"}
    local_build = (p["working"] / "record_mirror").is_dir()
    if agent_type == "codex" and local_review:
        cmd = base_cmd + ["-C", str(p["base"]), "--output-schema", str(schema), "-o", str(result_file), "-"]
    elif agent_type == "codex" and local_build:
        # Stage 1 apply-plan and Stage 2 SMB/cloud extraction already ran on the host; keep Codex inside local workspace.
        cmd = base_cmd + [
            "-C", str(p["base"]),
            "--add-dir", skills_dir,
            "--add-dir", staged_root,
            "--output-schema", str(schema),
            "-o", str(result_file),
            "-",
        ]
    elif agent_type == "codex":
        cmd = base_cmd + [
            "-C", str(p["base"]),
            "--add-dir", raw_dir,
            "--add-dir", skills_dir,
            "--add-dir", staged_root,
        ] + (["--add-dir", str(p["package"])] if p["record"] else []) + [
            "--output-schema", str(schema),
            "-o", str(result_file),
            "-",
        ]
    else:
        cmd = base_cmd

    if DRY_RUN:
        log(f"{pid} [{label}] 演示模式，不调用 AI。命令：{' '.join(cmd)}")
        return {"status": "dry_run", "stage": "", "summary": "演示模式未执行", "human_action": ""}

    pkg_for_env = str(p["working"] / "record_mirror") if local_build else str(p["package"])
    raw_for_env = pkg_for_env if local_build else raw_dir
    env = dict(
        os.environ,
        PYTHONIOENCODING="utf-8",
        PYTHONUTF8="1",
        BATCH_KB_PROJECT_ID=pid,
        BATCH_KB_COMPANY=row.get("公司名", ""),
        BATCH_KB_PROJECT_BASE=str(p["base"]),
        BATCH_KB_PACKAGE=pkg_for_env,
        BATCH_KB_RAW_DIR=raw_for_env,
        BATCH_KB_SKILLS_DIR=skills_dir,
        BATCH_KB_VAULT_ROOT=staged_root,
        BATCH_KB_RESULT_FILE=str(result_file),
        BATCH_KB_LABEL=label,
        KB_PROGRESS_BY="batch-kb",  # explicit, in case a custom agent_cmd does not pass the parent's environment on
    )
    t0 = time.monotonic()
    started = datetime.now().isoformat(timespec="seconds")
    timeout = int(cfg.get("round_timeout_minutes", 180)) * 60
    log(f"{pid} [{label}] 开始，日志：{log_file.name}")

    popen_kwargs: dict[str, Any] = {}
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True

    timed_out = False
    with log_file.open("w", encoding="utf-8", errors="replace") as fh:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=fh, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", cwd=str(p["base"]), env=env, **popen_kwargs,
        )
        try:
            proc.communicate(prompt, timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_tree(proc)

    elapsed = round(time.monotonic() - t0, 1)
    ended = datetime.now().isoformat(timespec="seconds")
    log_text = log_file.read_text(encoding="utf-8", errors="replace") if log_file.is_file() else ""
    tok_in, tok_out = _parse_token_usage(log_text)

    if timed_out:
        res = {"status": "failed", "stage": "", "summary": f"本轮超过 {timeout // 60} 分钟被停止", "human_action": f"看日志 {log_file.name}"}
    else:
        try:
            res = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            res = {"status": "failed", "stage": "", "summary": f"AI 没有给出结构化回报（退出码 {proc.returncode}）", "human_action": f"看日志 {log_file.name}"}

    metric = {
        "label": label,
        "started_at": started,
        "ended_at": ended,
        "elapsed_seconds": elapsed,
        "exit_code": -1 if timed_out else proc.returncode,
        "status": res.get("status", ""),
        "stage": res.get("stage", ""),
        "tokens_in": tok_in,
        "tokens_out": tok_out,
    }
    with p["metrics"].open("a", encoding="utf-8", newline="\n") as mfh:
        mfh.write(json.dumps(metric, ensure_ascii=False) + "\n")
    return res


# ---------- 提示词 ----------

def basics(cfg: dict[str, Any], row: dict[str, str], p: dict[str, Path]) -> str:
    local_pkg = p["working"] / "record_mirror" if p.get("record") and (p["working"] / "record_mirror").is_dir() else p["package"]
    return (
        f"- 项目ID：{row['项目ID']}\n"
        f"- 公司名：{row['公司名']}\n"
        f"- 官网：{row['官网'] or '无'}\n"
        f"- 内容运营负责人：{row['负责人']}\n"
        + (
            f"- 初筛记录目录（本机只读镜像，原件留在共享盘；run_pipeline / kb_next 请传本路径，kb_project --source-root 写 {p['package']}）：{local_pkg}\n"
            if p.get("record") else f"- 初筛包：{p['package']}\n"
        )
        + f"- Obsidian 知识库统一根目录：{cfg['staged_vault_root']}\n"
        f"- 运行目录（固定用这个，不要另建临时目录）：{p['run']}\n"
        f"- 配置文件：{p['run'] / 'kb-config.json'}"
    )


def screen_prompt(row: dict[str, str], p: dict[str, Path], submitter: str) -> str:
    scope = (
        f"scope_confirmation: confirmed=true, confirmed_at={datetime.now():%Y-%m-%d}, "
        f"declared_scope={row['原始资料']}, confirmation_source=batch-submission:{submitter or row['负责人'] or 'optimizer'}"
    )
    return (
        f"使用 $prepare-seo-knowledge-materials 初筛 {row['原始资料']}。\n"
        f"本次批量提交已自动记录范围确认：{scope}。\n"
        f"整理包输出到 {p['package']}，工作文件放在 {p['working']}。\n"
        f"不要修改源文件。完成后必须运行 verify_package.py 并确认输出 \"verified\": true，此时 status 回 done。\n"
        + UNATTENDED
    )


def _normalize_website_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw or raw in {"无", "暂无", "none", "null", "-"}:
        return ""
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw.lstrip("/")
    return raw.rstrip("/")


def _load_website_candidate(cfg: dict[str, Any], tasks: dict[str, dict[str, str]], pid: str) -> dict[str, Any]:
    task_url = _normalize_website_url(tasks.get(pid, {}).get("官网", ""))
    if task_url:
        return {
            "candidate_url": task_url,
            "source": "task_csv",
            "evidence": "来自导入任务清单/项目表",
            "verified_in_materials": True,
        }
    p = proj_paths(cfg, pid)
    cand_file = p["run"] / BUILD_DIR / WEBSITE_CANDIDATE
    if cand_file.is_file():
        try:
            data = json.loads(cand_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                url = _normalize_website_url(str(data.get("candidate_url") or ""))
                src = str(data.get("source") or ("web_search" if url else "none"))
                if not url:
                    src = "none"
                verified = bool(url and (data.get("verified_in_materials") or src in {"task_csv", "package_file"}))
                return {
                    "candidate_url": url,
                    "source": src,
                    "evidence": str(data.get("evidence") or ""),
                    "verified_in_materials": verified,
                }
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "candidate_url": "",
        "source": "none",
        "evidence": "任务清单未填官网，预检未找到候选网址",
        "verified_in_materials": False,
    }


def plan_prompt(cfg: dict[str, Any], row: dict[str, str], p: dict[str, Path]) -> str:
    mode = row.get("模式") or "极速版"
    mode_note = (
        "本项目计划走【极速版】（apply-plan 时会加 --express）：全量提取画册/PPT 与捞回的 D 类，仅跳过阶段3看图核对；阶段4照常自动消化待办，只是不生成双网页。"
        if mode == "极速版" else "本项目计划走【完整版】。"
    )
    has_site = bool(_normalize_website_url(row.get("官网", "")))
    website_step = (
        f"4. 任务清单未填官网：请先在{'初筛清单登记的原始资料' if p.get('record') else '初筛包文件'}（文档/画册/PPT 页脚、名片、报价单网址和企业邮箱域名）里找官网，找不到或需核实时再联网搜索公司名并对照资料里的产品/电话/地址核实；"
        f"把结果写到 {p['run'] / BUILD_DIR / WEBSITE_CANDIDATE}（JSON：candidate_url, source 为 package_file/web_search/none, evidence, verified_in_materials）；\n"
        if not has_site else ""
    )
    stop_step_no = "5" if not has_site else "4"
    return (
        f"用 compile-enterprise-knowledge 对 {p['package']} 执行阶段 1 预检：\n"
        f"五项基础信息由批量任务清单提供：\n{basics(cfg, row, p)}\n{mode_note}\n\n"
        "请只做阶段 1：\n"
        "1. 运行 kb_next.py plan；\n"
        "2. 如 stage1-plan.json 中有 d_undecided，按 Skill 规则完成全量 D 类初判并写入 run/04_知识库构建/d-decisions.jsonl（供离线网页与后续建库使用），再运行 apply-plan --dry-run 核算 effective_pages；\n"
        f"3. 把阶段 1 确认卡写到 {p['card']}；\n"
        f"{website_step}"
        f"{stop_step_no}. 不要运行正式的 apply-plan，不要提取正文，不要上传云端，不要建库发布。\n"
        "完成后 status 回 done，summary 写页数与建议。\n" + UNATTENDED
    )


def screen_plan_prompt(cfg: dict[str, Any], row: dict[str, str], p: dict[str, Any]) -> str:
    """One Agent round for the in-place record: review flagged files by content, then stage 1."""
    script = skill_script(cfg, "compile-enterprise-knowledge", "screen_sources.py")
    rec = p["package"]
    decisions = p["working"] / "screen-decisions.jsonl"
    return (
        f"用 compile-enterprise-knowledge 的轻量初筛复核 {row['原始资料']} 的初筛结果，然后接着做阶段 1 预检。\n"
        f"脚本已经跑完 scan，初筛记录目录：{rec}。原始资料只读：不要在原始资料目录里新建、修改、移动、删除或解压任何文件。\n"
        "初筛规则：客户授权资料默认纳入（A）；系统/临时/空/程序文件脚本已直接判 E；"
        "`brief` 已为全部非 E 文档附带开头正文快照，并单独列出「必须读内容逐一复核」与「可能含文字的图片」。"
        "请逐一复核「必须读内容逐一复核」全部项，同时扫一遍其余文档的开头正文快照——无论文件名如何，只要内容像空壳占位就判 E（必填 reason_note）；"
        "带明确建站栏目/产品详情页归属的客户文案（如 Footer 文案、发展历程/工艺流程、Product_Detail_Page）直接归 A，不要当未署名草稿塞进 D；"
        "同批次系统下载 PDF 若统一署名同一个英文公司主体且为同系列产品资料（排除竞品后），视为客户英文主体直接判 A，仅无字扫描件或归属不明的单份判 D；"
        "我方共用行业知识库判 A，仅作行业背景，不进入客户问题。整份疑似竞对文章/中英文行业科普、无归属依据的未署名草稿或来源不确定的系统下载 PDF 判 D 并写 ask_client（或 cus_note）转客户确认；"
        "拿不准的再调 `sniff` 读前几页/前几千字。图片/视频默认留在原位作纯配图（`needs_ocr=否`），仅证书/资质/参数表/带字详情图等需识字入库的标 `needs_ocr: true`。\n"
        f"1. 运行 python \"{script}\" brief --record \"{rec}\" 看精简视图（含全部文档开头预览、待复核清单与可能含文字的图片）；\n"
        f"2. 对「必须读内容逐一复核」清单中的每个文件以及扫完开头预览仍拿不准的文档，运行 python \"{script}\" sniff --record \"{rec}\" --id <编号> 读前几页/前几千字，够判断归属和是否可用即可；\n"
        f"3. 把所有待复核项及改判条目逐行写进 {decisions}（每行 JSON：item_id, decision 为 A/D/E, reason_code, reason_note，"
        "可选 resource_type, needs_ocr, ask_client/cus_note），然后运行 "
        f"python \"{script}\" apply --record \"{rec}\" --decisions \"{decisions}\"；没有待复核项且无需改判时可跳过；\n"
        f"4. 运行 python \"{script}\" check --record \"{rec}\" --require-reviewed，必须输出 \"verified\": true；再运行 summary --record \"{rec}\" 刷新初筛说明.md。\n\n"
        "初筛确认后，继续：\n" + plan_prompt(cfg, row, p)
    )


def mode_flag_for(mode: str) -> str:
    if mode == "极速版":
        return " --express"
    return ""


def build_prompt(
    cfg: dict[str, Any],
    row: dict[str, str],
    p: dict[str, Path],
    first: bool,
    approver: str,
    evidence: str,
    mode: str,
    fallback_mineru: bool,
    d_file: Path | None,
) -> str:
    head = f"用 compile-enterprise-knowledge 继续推进这个项目：\n{basics(cfg, row, p)}\n\n"
    local_mirror = p["working"] / "record_mirror"
    if p.get("record") and local_mirror.is_dir():
        head += (
            f"阶段 1 已由 {approver} 通过确认页批准并由宿主完成 apply-plan 落盘，阶段 2 共享盘抽取、官网抓取与云端 OCR 也已由宿主完成。\n"
            f"【沙盒规则】严禁访问共享盘原件或原始资料目录；后续所有 `kb_next.py`、`run_pipeline.py` 一律传本机只读镜像 `--package \"{local_mirror}\"`"
            f"（`kb_project.py --source-root` 仍写 `{p['package']}` 仅作文本登记）。\n"
            f"请先运行 `kb_next.py status --out \"{p['run']}\" --package \"{local_mirror}\"` 从当前磁盘阶段接上进度并推进直到发布到上面的本地知识库根目录；第一次发布前运行 kb_project.py 时直接带 --confirm。\n"
        )
    elif first:
        flags = mode_flag_for(mode)
        if fallback_mineru:
            flags += " --fallback-mineru"
        d_arg = f' --d-decisions "{d_file}"' if d_file and d_file.is_file() else ""
        head += (
            f"阶段 1 确认卡在 {p['card']}，批准人 {approver} 已确认开跑，原话如下（原样传给 --evidence）：\n"
            f"\"\"\"\n{evidence}\n\"\"\"\n"
            f"请先运行 kb_next.py apply-plan --out \"{p['run']}\" --config \"{p['run'] / 'kb-config.json'}\" "
            f"--approved-by \"{approver}\" --evidence \"<上面的原话>\"{d_arg}{flags}，"
            "然后按阶段推进并发布到上面的本地知识库根目录；第一次发布前运行 kb_project.py 时直接带 --confirm。\n"
        )
    else:
        head += "先运行 kb_next.py status 从磁盘接上进度，再继续推进直到发布到上面的本地知识库根目录。\n"
    express_guard = (
        "【极速版红线】本项目为极速版，严禁调用 `governance_state.py cus-export`、`cus-sent`，严禁生成客户确认页 HTML，所有 CUS 事项保持「待汇总」。\n"
        "【极速版阶段 4】照常按 compile-enterprise-knowledge SKILL.md「处理这个项目的待办」①–⑨ 把已发现、能处理的 MAT/ANM 全部自动消化掉"
        "（包括 ⑥「规则删得多的资料」heavy_removal：对照《内容清理记录》核查，删得对就 collect 关闭，误删就放行重跑）；"
        "自动消化后只要还有剩余内部待办（含待审资料 MAT），就运行 `governance_state.py review --webpage-json` 并生成内部决策页 HTML 放进知识库 `内部决策/`（一条都不剩则不生成），"
        "照常往下建库和发布，不要停下来问人。处理完先运行 `governance_state.py review`，再运行 `kb_next.py mark-stage4`。\n"
        if mode == "极速版" else ""
    )
    return head + express_guard + (
        "【配置红线】严禁在 `kb-config.json` 中自行添加 `package_read_only: true`（会跳过原件快捷方式导致本地文档缺失「打开原件」链接）。\n"
        "【阶段 5 轻量整理】进入 stage5_curate_publish 后统一按 compile-enterprise-knowledge SKILL.md 第 8 步执行："
        "先 `publish_vault.py --sources-only` 落来源层 → 有官网页时 `website_profile.py extract/record` 识别项目行业 → "
        "`kb_dictionary.py draft/apply` 编《客户词典》→ 写精简正式页与逐页原件地图（缺口页里“待整理”小项全部写进对应正式页）→ "
        "运行 `light_mode.py finalize --vault <本地库> --strict` 拿到 ok: true。"
        "严禁为通过校验删除原文里有的型号、数字或事实；对不上就按原文改正或换出处，确实修不了的列清单停下。\n"
        "若阶段 2 状态提示 `ai_missing`（例如无 Reducto Key 时画册/PPT 由 AI 自己处理），请直接查看已导出到本机运行目录的图片并运行 `ai_read.py collect`，再重跑 `run_pipeline.py --images all`。\n"
        "目标是本地发布完成（kb_next.py status 显示 done）。如上下文接近上限，请在阶段边界停下并回 continue，脚本会自动续跑下一轮。\n"
        + UNATTENDED
    )


# ---------- 批准文件兼容解析 ----------

def parse_legacy_approval(path: Path) -> tuple[str, str, set[str]]:
    if not path.is_file():
        raise SystemExit(f"找不到批准文件 {path}。")
    text = path.read_text(encoding="utf-8-sig")
    if PLACEHOLDER in text:
        raise SystemExit(f"{path.name} 里还有「{PLACEHOLDER}…】」没填，请填写后再运行。")
    approver = next(
        (line.split("：", 1)[-1].split(":", 1)[-1].strip() for line in text.splitlines() if line.strip().startswith("批准人")),
        "",
    )
    marker = text.find("批准原话")
    evidence = text[marker:].split("\n", 1)[1].strip() if marker >= 0 and "\n" in text[marker:] else ""
    if not approver or not evidence:
        raise SystemExit(f"{path.name} 需要写明「批准人：」和「批准原话：」。")
    ids = {f"P-{m}" for m in PROJECT_ID.findall(evidence)}
    for start, end in PROJECT_RANGE.findall(evidence):
        ids.update(f"P-{n:03d}" if len(start) == 3 and len(end) == 3 else f"P-{n}" for n in range(int(start), int(end) + 1))
    if not ids:
        raise SystemExit(f"{path.name} 的批准原话里没有写项目编号（如 P-001 或 P-001~P-020）。")
    return approver, evidence, ids


# ---------- 子命令 ----------

def selected_pids(tasks: dict[str, dict[str, str]], only: set[str], batch: str = "", *, include_skipped: bool = False) -> list[str]:
    """Explicit --projects wins; otherwise only the given import batch (empty = every project)."""
    return [
        pid for pid in sorted(tasks)
        if (pid in only if only else (not batch or tasks[pid].get("批次") == batch))
        and (include_skipped or tasks[pid].get("跳过") != "是")
    ]


def stop_requested(cfg: dict[str, Any]) -> bool:
    return (Path(cfg["work_root"]) / STOP_FILE).exists()


def run_pool(pids: list[str], worker, workers: int) -> None:
    if not pids:
        log("没有需要处理的项目。")
        return
    log(f"本批待处理 {len(pids)} 个项目，并发 {workers}。")
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for future in [pool.submit(worker, pid) for pid in pids]:
            future.result()


RAW_CONTAINER_NAMES = {"原始资料", "原始文件"}


def infer_share_root(raw_root: str, profile: StorageProfile) -> Path | None:
    """When raw_root sits inside a 原始资料/原始文件 folder, its parent is the shared root."""
    if not raw_root:
        return None
    canonical = to_canonical_path(raw_root, profile)
    p = Path(canonical)
    for cand in (p, *p.parents):
        if cand.name in RAW_CONTAINER_NAMES and cand.parent != cand:
            return cand.parent
    return None


def default_vault_root_under(share_root: Path, group: str = "") -> Path:
    kb_root = share_root / "知识库"
    if group.strip():
        return kb_root / group.strip()
    if kb_root.is_dir():
        groups = sorted(d for d in kb_root.iterdir() if d.is_dir() and not d.name.startswith((".", "_")))
        if len(groups) == 1:
            return groups[0]
    return kb_root


def cmd_init(args: argparse.Namespace) -> int:
    work = Path(args.work_root or default_work_root()).resolve()
    work.mkdir(parents=True, exist_ok=True)
    (work / "projects").mkdir(exist_ok=True)
    (work / "staged_vaults").mkdir(exist_ok=True)
    (work / "reports").mkdir(exist_ok=True)
    (work / "approvals").mkdir(exist_ok=True)

    skills_dir = Path(args.skills_dir).resolve() if args.skills_dir else default_skills_dir()
    profile_path = Path(args.storage_profile).resolve() if args.storage_profile else (work / STORAGE_PROFILE_NAME)
    shared_root = (getattr(args, "shared_root", "") or "").strip().rstrip("\\/")
    drive_maps = getattr(args, "drive_map", None) or []
    vault_root = (getattr(args, "vault_root", "") or "").strip()
    runs_root = (getattr(args, "runs_root", "") or "").strip()
    group = (getattr(args, "group", "") or "").strip()
    if shared_root:
        print("提示：--shared-root 是旧参数（配置 01_Obsidian知识库 / 02_初筛包归档 / 03_批量建库记录 旧布局）。"
              f"新布局请改用 --vault-root <知识库分组目录>（或 --group <分组名>）--runs-root <项目档案目录，默认同盘 SEO-Runs>。")
    profile = load_storage_profile(profile_path if profile_path.is_file() else None)
    for item in drive_maps:
        if "=" in item:
            drv, target = item.split("=", 1)
            drv = drv.strip().rstrip("\\/")
            if len(drv) == 1 and drv.isalpha():
                drv += ":"
            if drv and target.strip():
                profile.drive_mappings[drv.upper()] = target.strip().rstrip("\\/")
    inferred_root = infer_share_root(args.raw_root, profile) if (args.raw_root and not shared_root) else None
    if shared_root or drive_maps or vault_root or runs_root or group or inferred_root:
        if shared_root:
            sroot = Path(shared_root)
            profile.shared_vault_root = str(sroot / "01_Obsidian知识库")
            profile.shared_package_root = str(sroot / "02_初筛包归档")
            profile.shared_batch_reports_root = str(sroot / "03_批量建库记录")
            profile.shared_registry_dir = str(sroot / "_hub" / "registry")
        if not shared_root and (vault_root or runs_root or group or inferred_root):
            if vault_root and inferred_root and not any(ch in vault_root for ch in ("\\", "/", ":")):
                vault_root = str(inferred_root / "知识库" / vault_root)
            elif not vault_root and (group or inferred_root) and not profile.shared_vault_root:
                if inferred_root is None:
                    raise SystemExit("指定了 --group，但无法从 --raw-root 推导共享盘根目录，请改用 --vault-root <完整路径>。")
                vault_root = str(default_vault_root_under(inferred_root, group))
            elif not vault_root and group and inferred_root:
                vault_root = str(default_vault_root_under(inferred_root, group))
            if not vault_root and not profile.shared_vault_root:
                raise SystemExit("新布局需要 --vault-root <知识库分组目录>（如 K:\\知识库\\示例库），或把原始资料放在 <共享盘>\\原始资料\\ 下自动推导。")
            if vault_root:
                profile.shared_vault_root = to_shared_unc(vault_root, profile, "知识库分组目录")
            default_runs = str(inferred_root / "SEO-Runs") if inferred_root else DEFAULT_RUNS_ROOT
            profile.project_archive_root = to_shared_unc(runs_root or profile.project_archive_root or default_runs,
                                                         profile, "项目档案目录")
        save_storage_profile(profile_path, profile)
    elif not profile_path.is_file():
        save_storage_profile(profile_path, profile)
    _progress_cache.pop(str(work.resolve()), None)
    claim_arg = (getattr(args, "claim_root", "") or "").strip()
    progress_arg = (getattr(args, "progress_root", "") or "").strip()
    if claim_arg or progress_arg or (group and not profile.group):
        if claim_arg:
            profile.claim_root = to_shared_unc(claim_arg, profile, "发号机目录")
        if progress_arg:
            profile.progress_root = to_shared_unc(progress_arg, profile, "进度卡目录")
        if group:
            profile.group = group
        save_storage_profile(profile_path, profile)
    if profile.claim_root and not profile.progress_root:
        profile.progress_root = effective_progress_root(profile, skills_dir)
        save_storage_profile(profile_path, profile)
        print(f"进度卡目录没指定，按发号机同盘规则自动定为：{profile.progress_root}（要换可在 init 加 --progress-root）", flush=True)
    claimer = IdClaimer(skills_dir, profile)

    cfg_path = work / CONFIG_NAME
    if not cfg_path.is_file():
        cfg = {
            "raw_root": str(Path(args.raw_root).resolve()) if args.raw_root else "",
            "staged_vault_root": str(work / "staged_vaults"),
            "storage_profile": str(profile_path),
            "skills_dir": str(skills_dir),
            "review_versions": review_versions(skills_dir),
            "agent_type": "codex",
            "agent_cmd": DEFAULT_AGENT,
            "workers": 1,
            "round_timeout_minutes": 180,
            "max_rounds": 8,
            "max_reducto_pages_per_batch": 500,
            "max_reducto_pages_per_project": 200,
        }
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    weights_path = work / WEIGHTS_NAME
    if not weights_path.is_file():
        weights_path.write_text(json.dumps(load_weights(None), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    legacy_build_tpl = work / "approvals" / BUILD_APPROVAL
    if not legacy_build_tpl.is_file():
        legacy_build_tpl.write_text(
            "批准人：【请填写姓名】\n批准原话：\n同意，按推荐开跑：【请填写项目编号，如 P-001~P-020】。\n",
            encoding="utf-8",
        )

    tasks = load_tasks(work)
    disk_cfg_existing = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    used_batches = {r.get("批次") for r in tasks.values()} | set((disk_cfg_existing.get("batch_archive_map") or {}).keys())
    if disk_cfg_existing.get("current_batch"):
        used_batches.add(str(disk_cfg_existing["current_batch"]))
    batch_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    if batch_id in used_batches:
        batch_id = next(f"{batch_id}-{n}" for n in range(2, 10_000) if f"{batch_id}-{n}" not in used_batches)
    added = 0
    in_batch: list[str] = []
    kept_published: list[str] = []
    ignored: list[str] = []
    problems: list[str] = []
    claim_notes: list[str] = []
    pending: list[tuple[str, str, dict[str, str]]] = []
    new_fps: list[tuple[str, str]] = []

    def same_place(a: str, b: str) -> bool:
        if claimer.on:
            a, b = to_canonical_path(a, profile), to_canonical_path(b, profile)
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))

    def register(pid: str, raw_dir: str, fields: dict[str, str]) -> None:
        nonlocal added
        if not SAFE_PID.match(pid):
            problems.append(f"项目编号「{pid}」不合规（只能用字母、数字、横线和下划线）")
            return
        if pid in tasks:
            # The same ID with other raw materials would silently resume the earlier batch's project.
            if not same_place(tasks[pid]["原始资料"], raw_dir):
                problems.append(f"{pid} 已在这个工作区里，原始资料是 {tasks[pid]['原始资料']}，这次是 {raw_dir}")
                return
            raw_path = Path(raw_dir)
            if raw_path.is_dir():
                cur_fp = raw_dir_fingerprint(raw_path)
                p_info = proj_paths({"work_root": str(work)}, pid)
                state = _load_project_state(p_info)
                prev_fp = str(state.get("raw_fingerprint") or state.get("screened_raw_fingerprint") or "")
                if prev_fp and prev_fp != cur_fp:
                    problems.append(
                        f"{pid} 的原始资料目录 {raw_dir} 内容已变化，为防误用旧初筛包或旧建库结果，请换新项目编号或新工作区后重跑"
                    )
                    return
            if claimer.on:
                tasks[pid]["项目文件夹"] = fields["项目文件夹"]
            # Re-listed projects join this import's batch (resume), except ones already published.
            if tasks[pid].get("状态") == "已发布共享":
                kept_published.append(pid)
            else:
                tasks[pid]["批次"] = batch_id
                in_batch.append(pid)
            return
        tasks[pid] = {c: "" for c in COLUMNS} | fields | {
            "项目ID": pid, "原始资料": raw_dir, "跳过": fields.get("跳过") or "否", "状态": "待预估", "更新时间": now(),
            "批次": batch_id,
        }
        in_batch.append(pid)
        raw_path = Path(raw_dir)
        if raw_path.is_dir():
            new_fps.append((pid, raw_dir_fingerprint(raw_path)))
        added += 1

    if args.csv:
        csv_in = Path(args.csv).resolve()
        if not csv_in.is_file():
            raise SystemExit(f"找不到导入清单 CSV：{csv_in}")
        with csv_in.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                pid = (row.get("项目ID") or row.get("project_id") or "").strip()
                company = (row.get("公司名") or row.get("company") or "").strip()
                raw_dir = (row.get("原始资料") or row.get("raw_dir") or "").strip()
                if not raw_dir or (not pid and not claimer.on):
                    continue
                raw_dir = str(Path(raw_dir).resolve()) if Path(raw_dir).exists() else raw_dir
                fields = {
                    "公司名": company or pid or company_from_folder(Path(raw_dir).name),
                    "官网": (row.get("官网") or row.get("website") or "").strip(),
                    "负责人": (row.get("负责人") or row.get("owner") or "").strip(),
                    "模式": (row.get("模式") or row.get("mode") or "极速版").strip() or "极速版",
                    "跳过": (row.get("跳过") or "否").strip() or "否",
                    "项目文件夹": (row.get("项目文件夹") or row.get("project_folder") or "").strip(),
                }
                if claimer.on:
                    pending.append((pid, raw_dir, fields))
                    continue
                register(pid, raw_dir, fields)
    elif args.raw_root:
        raw = Path(args.raw_root).resolve()
        if not raw.is_dir():
            raise SystemExit(f"原始资料根目录不存在：{raw}")
        for folder in sorted(p for p in raw.iterdir() if p.is_dir()):
            m = PROJECT_DIR.match(folder.name)
            if claimer.on:  # every client folder counts; the number comes from the 发号机
                if NOT_A_CLIENT.match(folder.name) or _empty_dir(folder):
                    ignored.append(folder.name)
                    continue
                company = m.group(2).strip() if m else company_from_folder(folder.name)
                pending.append((m.group(1) if m else "", str(folder), {"公司名": company, "模式": "极速版", "项目文件夹": ""}))
                continue
            if not m:
                ignored.append(folder.name)
                continue
            register(m.group(1), str(folder), {"公司名": m.group(2).strip(), "模式": "极速版"})
    else:
        raise SystemExit("init 需要指定 --raw-root 或 --csv。")

    if pending:
        # Two phases: check every project first, claim numbers only when nothing stops the import,
        # so a problem with one folder never spends numbers or writes cards for the others.
        located = []
        folder_owner: dict[str, str] = {}
        for hint, raw_dir, fields in pending:
            try:
                known, fields["项目文件夹"] = claimer.locate(tasks, raw_dir, fields["公司名"], fields["项目文件夹"])
            except ValueError as exc:
                problems.append(str(exc))
                continue
            key = fields["项目文件夹"].casefold()
            if key in folder_owner and folder_owner[key] != raw_dir:
                problems.append(f"{folder_owner[key]} 和 {raw_dir} 对上了同一个项目文件夹「{fields['项目文件夹']}」，"
                                "请在导入清单的「项目文件夹」列分开写，避免两份资料共用一个号")
                continue
            folder_owner[key] = raw_dir
            located.append((known, hint, raw_dir, fields))
        if not problems:
            for known, hint, raw_dir, fields in sorted(located, key=lambda item: not item[0]):
                pid, note = claimer.take(
                    hint, raw_dir, fields["公司名"], fields["项目文件夹"], fields.get("负责人", ""), fields.get("官网", ""), known)
                if note:
                    claim_notes.append(note)
                register(pid, raw_dir, fields)

    if problems:
        raise SystemExit("导入停止，任务清单没有改动：\n- " + "\n- ".join(problems)
                         + "\n同一个编号是另一家客户时，请换一个编号；要开新的一批，请换一个新的 --work-root。")
    save_tasks(work, tasks)
    assign_project_folders(work, tasks, load_storage_profile(profile_path), in_batch)
    for pid, fp in new_fps:
        p_info = proj_paths({"work_root": str(work)}, pid)
        state = _load_project_state(p_info)
        state["raw_fingerprint"] = fp
        _save_project_state(p_info, state)
    if cfg_path.is_file():
        disk_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        new_raw_root = str(Path(args.raw_root).resolve()) if args.raw_root else ""
        raw_root_changed = bool(new_raw_root and disk_cfg.get("raw_root") and not same_place(disk_cfg["raw_root"], new_raw_root))
        if added > 0 or raw_root_changed:
            disk_cfg.pop("batch_archive_name", None)
            if new_raw_root:
                disk_cfg["raw_root"] = new_raw_root
        disk_cfg["current_batch"] = batch_id
        cfg_path.write_text(json.dumps(disk_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已初始化工作区：{work}；新增 {added} 个项目，清单共 {len(tasks)} 个 -> {work / TASKS_NAME}")
    print(f"本次导入批次：{batch_id}（{len(in_batch)} 个项目）；后续 prep/build/report/cleanup 默认只处理这一批，"
          f"续跑旧批次请加 --batch <批次编号>。")
    if kept_published:
        print(f"以下项目已发布到共享盘且原始资料未变，不纳入本批：{'、'.join(kept_published[:20])}")
    if ignored and claimer.on:
        print(f"已跳过不像客户的文件夹（. _ ~ 开头、新建文件夹或空文件夹；如需纳入请用 --csv 导入）：{'、'.join(ignored[:15])}")
    elif ignored:
        print(f"已跳过非「P-001_公司名」格式的文件夹（如需纳入请用 --csv 导入）：{'、'.join(ignored[:15])}")
    if claimer.on:
        print(f"项目号来自发号机 {claimer.root}（全公司唯一，给了就不改）。")
        for note in claim_notes:
            print(f"- {note}")
    for pid in in_batch:
        write_progress(work, tasks, pid)
    return 0


def review_versions(root: Path) -> dict[str, str]:
    result = {}
    for skill, files in {
        "compile-enterprise-knowledge": ("SKILL.md", "scripts/governance.py", "scripts/governance_state.py",
                                        "scripts/page_check.py", "scripts/screen_sources.py", "scripts/kb_next.py"),
        "customer-confirmation-webpage": ("SKILL.md", "scripts/build_review_page.py", "assets/review-template.html"),
    }.items():
        digest = hashlib.sha256()
        for file in files:
            source = root / skill / file
            digest.update(file.encode())
            digest.update(source.read_bytes().replace(b"\r\n", b"\n") if source.is_file() else b"missing")
        if (root / skill).is_dir():
            result[skill] = digest.hexdigest()
    return result


def cmd_doctor(args: argparse.Namespace) -> int:
    work = Path(args.work_root).resolve()
    cfg = load_config(work)
    ok = True

    def check(cond: bool, good: str, bad: str) -> None:
        nonlocal ok
        ok &= cond
        print(("  [好] " + good) if cond else ("  [缺] " + bad))

    versions = review_versions(Path(cfg["skills_dir"]))
    print("确认页规则版本：" + json.dumps(versions, ensure_ascii=False))
    if versions != cfg.get("review_versions"):
        print("[提示] 运行规则与初始化记录不同或旧批次没有版本记录。重新出页前请核对版本。")
    current = review_versions(Path(__file__).resolve().parent.parent)
    if any(current.get(k, v) != v for k, v in versions.items()):
        print("[提示] 批次快照与本机主仓库规则不同，已有页面不会自动更新。")
    print("环境检查：")
    check(sys.version_info >= (3, 10), f"Python {sys.version.split()[0]}", "需要 Python 3.10+")
    agent = (cfg.get("agent_cmd") or DEFAULT_AGENT)[0]
    check(bool(shutil.which(agent) or Path(agent).is_file()), f"找到 Agent CLI：{agent}", f"找不到 {agent}")
    profile = load_storage_profile(Path(cfg["storage_profile"]))
    required_skills = ["compile-enterprise-knowledge"]
    if not profile.project_archive_root:
        required_skills.insert(0, "prepare-seo-knowledge-materials")
    for skill in required_skills:
        check((Path(cfg["skills_dir"]) / skill / "SKILL.md").is_file(), f"Skill {skill}", f"{cfg['skills_dir']} 下缺少 {skill}")
    if profile.project_archive_root:
        check(skill_script(cfg, "compile-enterprise-knowledge", "screen_sources.py").is_file(),
              "compile-enterprise-knowledge 支持轻量初筛（screen_sources.py）",
              "compile-enterprise-knowledge 版本太旧，缺少 scripts/screen_sources.py，请先更新")
        check(Path(profile.project_archive_root).is_dir(), f"项目档案目录可访问：{profile.project_archive_root}",
              f"访问不到项目档案目录：{profile.project_archive_root}")
    disk = check_disk_space(work)
    check(not disk["low_space"], f"本机可用空间 {disk['free_gb']} GB（充足）", f"本机可用空间仅 {disk['free_gb']} GB（建议预留 20 GB 以上）")
    check(bool(os.environ.get("MINERU_API_TOKEN")), "MINERU_API_TOKEN 已配置", "未配置 MINERU_API_TOKEN")
    has_extend = bool(os.environ.get("EXTEND_API_KEY"))
    has_reducto = bool(os.environ.get("REDUCTO_API_KEY"))
    check(has_extend or has_reducto,
          "高版面识别 Key 已配置（" + " + ".join(x for x, ok_ in (("Extend", has_extend), ("Reducto", has_reducto)) if ok_) + "）",
          "未配置 EXTEND_API_KEY（必配；双击 compile-enterprise-knowledge 根目录「安装向导」绑定，用公司/学校域名邮箱免费注册）")
    if has_extend and not has_reducto:
        print("  [提示] REDUCTO_API_KEY 未配置（已由 Extend 自动接管画册/PPT 解析；可选）")
    tasks = load_tasks(work)
    missing = [pid for pid, r in tasks.items() if r["跳过"] != "是" and not (r["负责人"] and r["公司名"])]
    check(not missing, f"任务清单 {len(tasks)} 个项目必填项齐全", f"缺公司名或负责人：{'、'.join(missing[:20])}")
    tool = skill_script(cfg, "compile-enterprise-knowledge", "check_tools.py")
    if tool.is_file():
        subprocess.run([sys.executable, str(tool)], env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
    print("结论：" + ("可以开跑。" if ok else "请先补齐上述 [缺] 项。"))
    return 0 if ok else 1


def cmd_estimate(args: argparse.Namespace, cfg: dict[str, Any], tasks: dict[str, dict[str, str]]) -> int:
    work = Path(cfg["work_root"])
    weights = load_weights(work / WEIGHTS_NAME)
    skills_dir = Path(cfg["skills_dir"])
    pids = selected_pids(tasks, args.only, getattr(args, "batch_id", ""))
    results = [
        estimate_project(
            pid, tasks[pid]["公司名"], Path(tasks[pid]["原始资料"]),
            website=tasks[pid]["官网"], mode=tasks[pid]["模式"],
            skills_dir=skills_dir, weights=weights,
        )
        for pid in pids
    ]
    total_peak = int(sum(r.get("peak_disk_gb", 0) for r in results) * (1024 ** 3))
    disk = check_disk_space(work, total_peak)
    md_path, csv_path, json_path = render_estimate_reports(work, results, disk, weights)
    for r in results:
        pid = r["project_id"]
        if not r.get("exists"):
            update_task(work, tasks, pid, 状态="需人处理", 问题类别="失败", 需人处理=r.get("error", ""))
        elif tasks[pid]["状态"] in {"", "待预估"}:
            update_task(work, tasks, pid, 状态="待初筛", 最近说明=f"{r['tier']}，预计{r['selected_minutes'][0]}-{r['selected_minutes'][1]}分")
    print(f"已生成预估总表：\n  - {md_path}\n  - {csv_path}\n  - {json_path}")
    return 0


def _batch_reports_dir(cfg: dict[str, Any], batch_id: str = "") -> Path:
    """Return the per-batch local reports directory when batch_id is given, else work/reports."""
    reports = Path(cfg["work_root"]) / "reports"
    bid = (batch_id or "").strip()
    if bid:
        return reports / "batches" / safe_folder_name(bid)
    return reports


def _collect_stage1_summary(
    cfg: dict[str, Any],
    tasks: dict[str, dict[str, str]],
    pids: list[str],
    *,
    batch_id: str = "",
) -> list[dict[str, Any]]:
    work = Path(cfg["work_root"])
    rows_for_html: list[dict[str, Any]] = []
    md_rows: list[dict[str, Any]] = []
    est_path = work / "reports" / "01_建库预估总表.json"
    est_by_pid = {}
    if est_path.is_file():
        try:
            est_by_pid = {p["project_id"]: p for p in json.loads(est_path.read_text(encoding="utf-8")).get("projects", [])}
        except (OSError, json.JSONDecodeError):
            pass

    for pid in pids:
        p = proj_paths(cfg, pid)
        plan_file = p["run"] / BUILD_DIR / "stage1-plan.json"
        if not plan_file.is_file() or not p["card"].is_file():
            continue
        plan_data = json.loads(plan_file.read_text(encoding="utf-8"))
        plan_digest = sha256_file(plan_file)
        s = plan_data.get("summary", {})
        d_file = p["run"] / BUILD_DIR / "d-decisions.jsonl"
        existing_d: dict[str, dict[str, str]] = {}
        if d_file.is_file():
            for ln in d_file.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    rec = json.loads(ln)
                    if rec.get("item_id"):
                        existing_d[rec["item_id"]] = rec
        d_groups = group_d_items(plan_data.get("d_undecided", []), existing_d)
        est = est_by_pid.get(pid, {})
        est_time = (f"{est['selected_minutes'][0]}–{est['selected_minutes'][1]} 分钟"
                    if est.get("selected_minutes") else "-")
        creds = plan_data.get("credentials", {})
        reducto_ok = bool(creds.get("reducto_ok"))
        extend_ok = bool(creds.get("extend_ok"))
        default_layout_engine = str(creds.get("default_layout_engine") or ("reducto" if reducto_ok else ("extend" if extend_ok else "ai")))
        ai_files = s.get("ai_files", 0)
        ai_pages = s.get("ai_pages", 0)
        w_info = _load_website_candidate(cfg, tasks, pid)
        md_rows.append({
            "项目ID": pid,
            "公司名": tasks[pid]["公司名"],
            "候选官网": w_info["candidate_url"] or "无",
            "模式": tasks[pid]["模式"],
            "MinerU页": s.get("mineru_pages", 0),
            "Reducto页": s.get("reducto_pages", 0),
            "AI自处理页": ai_pages,
            "页数待定": (s.get("mineru_unknown_pages") or 0) + (s.get("reducto_unknown_pages") or 0) + (s.get("ai_unknown_pages") or 0),
            "D类组数": len(d_groups),
            "D类文件数": sum(len(g.get("items") or []) for g in d_groups),
            "预计用时": est_time,
            "计划指纹": plan_digest[:12],
            "确认卡": str(p["card"]),
        })
        rows_for_html.append({
            "project_id": pid,
            "company": tasks[pid]["公司名"],
            "mode": tasks[pid]["模式"],
            "fallback_mineru": False,
            "reducto_ok": reducto_ok,
            "extend_ok": extend_ok,
            "default_layout_engine": default_layout_engine,
            "mineru_pages": s.get("mineru_pages", 0),
            "reducto_pages": s.get("reducto_pages", 0),
            "ai_files": ai_files,
            "ai_pages": ai_pages,
            "plan_digest": plan_digest,
            "estimate_time": est_time,
            "website_info": w_info,
            "d_groups": d_groups,
            "screen_info": screen_summary(p["package"]) if p["record"] else None,
        })

    if md_rows:
        reports = work / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        bid = (batch_id or "").strip() or str(cfg.get("current_batch") or "").strip()
        batch_dir = _batch_reports_dir(cfg, bid)
        batch_dir.mkdir(parents=True, exist_ok=True)
        targets = [batch_dir] if batch_dir == reports else [batch_dir, reports]
        for out_dir in targets:
            with (out_dir / SUMMARY_CSV).open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(md_rows[0]))
                w.writeheader()
                w.writerows(md_rows)
        tot_m = sum(r["MinerU页"] for r in md_rows)
        tot_r = sum(r["Reducto页"] for r in md_rows)
        tot_ai = sum(r["AI自处理页"] for r in md_rows)
        lines = [
            f"# 阶段 1 汇总确认总表（{now()}）", "",
            f"- 共 **{len(md_rows)}** 个项目完成预检：MinerU 合计 **{tot_m}** 页，Reducto 合计 **{tot_r}** 页，AI 自己处理合计 **{tot_ai}** 页。",
            f"- 已生成离线勾选网页：`{batch_dir / CONFIRM_HTML}`（双击打开勾选后导出 `batch-approval.json` 再跑 `build`）。", "",
            "| " + " | ".join(md_rows[0]) + " |",
            "|" + " --- |" * len(md_rows[0]),
        ]
        for r in md_rows:
            lines.append("| " + " | ".join(str(r[k]).replace("|", "/") for k in md_rows[0]) + " |")
        summary_md_text = "\n".join(lines) + "\n"
        for out_dir in targets:
            (out_dir / SUMMARY_MD).write_text(summary_md_text, encoding="utf-8")

        total_d_groups = sum(len(p["d_groups"]) for p in rows_for_html)
        if getattr(cfg, "__getitem__", None) is not None and (len(rows_for_html) >= 1 or total_d_groups > 0):
            caps = {
                "max_reducto_pages_per_batch": int(cfg.get("max_reducto_pages_per_batch", 500)),
                "max_reducto_pages_per_project": int(cfg.get("max_reducto_pages_per_project", 200)),
            }
            for out_dir in targets:
                build_batch_confirm_html(rows_for_html, out_dir / CONFIRM_HTML, caps)
    return rows_for_html


def _record_problems(p: dict[str, Any]) -> str:
    try:
        problems = json.loads(p["verify_cache"].read_text(encoding="utf-8")).get("problems") or []
    except (OSError, json.JSONDecodeError):
        problems = []
    return "；".join(str(x) for x in problems[:5])


def run_screen_scan(cfg: dict[str, Any], pid: str, row: dict[str, str], p: dict[str, Any]) -> tuple[bool, str]:
    """Rule screening straight from the raw folder into the on-share record (screen_sources.py scan)."""
    cmd = [
        sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "screen_sources.py")), "scan",
        "--source", row["原始资料"], "--record", str(p["package"]),
        "--project-id", pid, "--company", row.get("公司名") or pid,
    ]
    for old in legacy_packages(cfg, pid, row):
        cmd += ["--legacy-package", str(old)]
    if DRY_RUN:
        log(f"{pid} [scan] 演示模式，不运行。命令：{subprocess.list2cmdline(cmd)}")
        return True, ""
    log(f"{pid} [scan] 轻量初筛：{row['原始资料']} -> {p['package']}")
    data, err = run_json(cmd, timeout=int(cfg.get("round_timeout_minutes", 180)) * 60)
    if not isinstance(data, dict) or not data or data.get("error"):
        return False, str(data.get("error") if isinstance(data, dict) and data.get("error") else err or "screen_sources.py scan 没有输出结果")
    p["working"].mkdir(parents=True, exist_ok=True)
    (p["working"] / "screen-scan.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    note = f"初筛：A {data.get('A', 0)} / D {data.get('D', 0)} / E {data.get('E', 0)}，沿用旧编号 {data.get('legacy_matched', 0)}"
    log(f"{pid} [scan] {note}")
    return True, note


def review_shared_record(cfg, pid, row, p):
    """The parent owns SMB access. The two reviewer rounds only use local files."""
    brief = p["working"] / "screen-brief.md"
    snippets = p["working"] / "screen-snippets.md"
    decisions = p["working"] / "screen-decisions.jsonl"
    build = p["run"] / BUILD_DIR
    config = p["run"] / "kb-config.json"
    screen = [sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "screen_sources.py"))]
    kb = [sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "kb_next.py"))]
    record_args = ["--record", str(p["package"])]

    def execute(cmd):
        data, err = run_json(cmd, timeout=int(cfg.get("round_timeout_minutes", 180)) * 60)
        if not isinstance(data, dict) or not data or data.get("error") or data.get("problems"):
            raise ValueError(err or str(data))
        return data

    pending_card = p["working"] / "stage1-card.pending.md"
    try:
        p["working"].mkdir(parents=True, exist_ok=True)
        p["card"].unlink(missing_ok=True)
        pending_card.unlink(missing_ok=True)
        decisions.unlink(missing_ok=True)
        snippets.unlink(missing_ok=True)
        digest = record_digest(p["package"])
        execute(screen + ["brief", *record_args, "--out", str(brief), "--snippets", str(snippets)])
        review = run_agent(cfg, pid, row, "review_brief",
            f"只读本地初筛简表 {brief}（已附全部文档开头正文预览和可能含文字的图片线索）及待复核深读预览 {snippets}。"
            "授权常规资料默认纳入（A）；必须逐一复核「必须读内容逐一复核」全部项，同时扫一遍其余文档的开头正文预览——"
            "无论文件名如何，空壳占位文档判 E（必填 reason_note）；"
            "带明确建站栏目/产品详情页归属的客户文案（如 Footer 文案、发展历程/工艺流程、Product_Detail_Page）直接归 A；"
            "同批次系统下载 PDF 若统一署名同一个英文公司主体且为同系列产品资料（排除竞品后），视为客户英文主体直接判 A，仅无字扫描件或归属不明的单份判 D；"
            "我方共用行业知识库判 A，仅作行业背景，不进入客户问题。疑似竞对文章/中英文行业科普、无归属依据的未署名宣传草稿或来源不确定的系统下载 PDF 判 D 并写 ask_client（或 cus_note）转客户确认；"
            "普通产品图/厂房图保持 needs_ocr=否（纯配图），证书/资质/参数表截图等含文字图片标 needs_ocr: true。"
            f"把全部待复核项与改判写到 {decisions}，每行 JSON 含 item_id, decision (A/D/E), reason_code, reason_note（可选 needs_ocr, ask_client/cus_note）。"
            "若无待复核项且无需改判，生成空文件。不要打开共享盘。" + UNATTENDED)
        if review["status"] != "done":
            return review
        if not decisions.is_file() or digest != record_digest(p["package"]):
            raise ValueError("缺少本轮复核结果或共享盘登记表已变更，请重新预检")
        if decisions.stat().st_size:
            execute(screen + ["apply", *record_args, "--decisions", str(decisions)])
        if execute(screen + ["check", *record_args, "--require-reviewed"]).get("verified") is not True:
            raise ValueError("共享盘初筛记录未通过校验（可能仍有未复核的 suspect_* 文件）")
        execute(screen + ["summary", *record_args])
        # Refresh local brief after apply so review_plan sees the updated A/D/E decisions instead of the stale pre-apply snapshot.
        execute(screen + ["brief", *record_args, "--out", str(brief)])
        p["run"].mkdir(parents=True, exist_ok=True)
        if not config.exists():
            init_cfg: dict[str, Any] = {
                "project_id": pid,
                "company": row["公司名"],
                "website": row.get("官网", ""),
                "owner": row["负责人"],
            }
            _ensure_own_identity(init_cfg)
            config.write_text(json.dumps(init_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        execute(kb + ["plan", "--package", str(p["package"]), "--out", str(p["run"]), "--config", str(config), "--json"])
        d_file = build / "d-decisions.jsonl"
        d_file.unlink(missing_ok=True)
        review = run_agent(cfg, pid, row, "review_plan",
            f"只使用本地阶段1计划 {build / 'stage1-plan.json'} 和已刷新的最新初筛简表 {brief}。项目模式 {row.get('模式') or '极速版'}。"
            f"对全部 d_undecided 写入 {d_file}，每行 JSON 含 item_id, decision (keep/drop/ask_client), reason。"
            "注意：stage1-plan.json 中带 ask_client_hint（初筛已判定来源不明/疑似转载需问客户）的 D 类文件，decision 必须保持 ask_client，严禁改回 keep。"
            f"将含逐文件分流、D类建议和待处理事项的确认卡写入 {pending_card}。"
            f"如未提供官网（当前值 {row.get('官网') or '无'}），根据本地证据或公开搜索写 {build / WEBSITE_CANDIDATE}，"
            "字段 candidate_url, source, evidence, verified_in_materials。不要自行授权、提取或访问共享盘。" + UNATTENDED)
        if review["status"] != "done":
            return review
        preview = execute(kb + ["apply-plan", "--dry-run", "--out", str(p["run"]), "--config", str(config)]
                          + (["--d-decisions", str(d_file)] if d_file.is_file() else [])
                          + mode_flag_for(row.get("模式") or "极速版").split())
        if preview.get("d_still_undecided") or not pending_card.is_file():
            raise ValueError("D 类建议或本轮确认卡不完整")
        with pending_card.open("a", encoding="utf-8") as fh:
            fh.write("\n预演页数：" + json.dumps(preview["effective_pages"], ensure_ascii=False) + "\n")
        pending_card.replace(p["card"])
        return review
    except (OSError, ValueError, KeyError) as exc:
        return {"status": "need_human", "summary": "共享盘预检未完成", "human_action": str(exc)}


def _prep_one(cfg: dict[str, Any], tasks: dict[str, dict[str, str]], pid: str, submitter: str, do_plan: bool) -> None:
    work = Path(cfg["work_root"])
    if stop_requested(cfg):
        return
    row, p = tasks[pid], proj_paths(cfg, pid)
    if not Path(row["原始资料"]).is_dir():
        update_task(work, tasks, pid, 状态="需人处理", 问题类别="失败", 最近说明="原始资料目录不存在", 需人处理=f"检查路径 {row['原始资料']}")
        return

    raw_dir = Path(row["原始资料"])
    if cfg.get("_runs_root") and not p["record"] and not (p["package"] / "审计记录" / "package-manifest.json").is_file():
        folder = row.get("项目文件夹", "")
        hint = (row["需人处理"] if folder == FOLDER_UNSURE and row.get("需人处理") else
                f"tasks.csv「项目文件夹」列{'是空的' if not folder else f'「{folder}」不能当文件夹名'}，"
                f"请填写项目档案目录 {cfg['_runs_root']} 下的项目文件夹名后重跑")
        update_task(work, tasks, pid, 状态="需人处理", 问题类别="项目文件夹", 最近说明="项目文件夹未确定", 需人处理=hint)
        return
    rescreened = False
    if not package_ok(cfg, pid, raw_dir=raw_dir):
        update_task(work, tasks, pid, 状态="初筛中")
        if p["record"]:
            ok, note = run_screen_scan(cfg, pid, row, p)
            if DRY_RUN and not do_plan:
                return
            if not ok:
                update_task(work, tasks, pid, 状态="需人处理", 问题类别="初筛", 最近说明="轻量初筛脚本没有完成", 需人处理=note)
                return
            if not do_plan:
                if package_ok(cfg, pid, use_cache=False, raw_dir=raw_dir):
                    update_task(work, tasks, pid, 状态="初筛完成", 问题类别="", 需人处理="", 最近说明=note)
                else:
                    update_task(work, tasks, pid, 状态="需人处理", 问题类别="初筛", 最近说明=note,
                                需人处理=f"初筛记录没通过 check：{_record_problems(p) or '见 初筛说明.md'}")
                return
            rescreened = True
        else:
            res = run_agent(cfg, pid, row, "screen", screen_prompt(row, p, submitter))
            if DRY_RUN:
                return
            if not package_ok(cfg, pid, use_cache=False, raw_dir=raw_dir):
                gate = classify_gate({"gate": "none"}, res)
                st = "需人处理" if res["status"] == "need_human" else "失败"
                update_task(work, tasks, pid, 状态=st, 问题类别=gate, 最近说明=res["summary"], 需人处理=res["human_action"])
                return
            update_task(work, tasks, pid, 状态="初筛完成", 问题类别="", 需人处理="", 最近说明=res["summary"])

    if not do_plan:
        return
    st = kb_stage(cfg, pid)
    if st["stage"] not in ("not_started", "stage1_plan"):
        return
    # New raw files were just screened, so an earlier stage-1 card is out of date.
    if not rescreened and p["card"].is_file() and (p["run"] / BUILD_DIR / "stage1-plan.json").is_file():
        update_task(work, tasks, pid, 状态="待审阶段1", 阶段=STAGE_CN.get(st["stage"], st["stage"]))
        return
    if not row.get("负责人"):
        if submitter and submitter != "optimizer":
            update_task(work, tasks, pid, 负责人=submitter)
            row["负责人"] = submitter
        else:
            update_task(work, tasks, pid, 状态="需人处理", 问题类别="授权", 需人处理="任务清单缺少负责人，无法进入阶段 1")
            return

    shared = any(Path(path).resolve().as_posix().startswith("//") for path in (raw_dir, p["package"]))
    if p["record"] and shared:
        if DRY_RUN:
            log(f"{pid} [prep] 演示模式：生成本地简表 → AI 复核 → 父进程回写、校验及预检 → AI 制卡 → 父进程核算页数")
            return
        res = review_shared_record(cfg, pid, row, p)
    elif p["record"]:
        res = run_agent(cfg, pid, row, "screen_plan", screen_plan_prompt(cfg, row, p))
    else:
        res = run_agent(cfg, pid, row, "plan", plan_prompt(cfg, row, p))
    if DRY_RUN:
        return
    ready = p["card"].is_file() and (p["run"] / BUILD_DIR / "stage1-plan.json").is_file()
    if ready and p["record"] and not package_ok(cfg, pid, use_cache=False, raw_dir=raw_dir):
        ready = False
        res = dict(res, status="need_human",
                   human_action=res.get("human_action") or f"初筛记录没通过 check：{_record_problems(p) or '见 初筛说明.md'}")
    cur_stage = kb_stage(cfg, pid)["stage"]
    if ready:
        update_task(work, tasks, pid, 状态="待审阶段1", 阶段=STAGE_CN.get(cur_stage, cur_stage),
                    问题类别="", 需人处理="", 最近说明=res["summary"])
    else:
        gate = classify_gate({"gate": "human_approval"}, res)
        update_task(work, tasks, pid, 状态="需人处理" if res["status"] == "need_human" else "失败",
                    阶段=STAGE_CN.get(cur_stage, cur_stage), 问题类别=gate,
                    最近说明=res["summary"], 需人处理=res["human_action"])


def _sync_reports_to_shared(
    cfg: dict[str, Any],
    *,
    submitter: str = "",
    approval_file: Path | None = None,
    storage_profile_path: str = "",
    batch_id: str | None = None,
) -> Path | None:
    """Copy batch-level webpages, approvals, and reports to <shared_root>/03_批量建库记录/<batch>/."""
    if DRY_RUN:
        return None
    work = Path(cfg["work_root"])
    p_arg = Path(storage_profile_path).resolve() if storage_profile_path else Path(cfg["storage_profile"])
    profile = load_storage_profile(p_arg)
    root = profile.resolved_batch_reports_root()
    if not root:
        return None

    all_batches = batch_id == ""
    bid = str(cfg.get("current_batch") or "").strip() if batch_id is None else batch_id.strip()
    archive_map = dict(cfg.get("batch_archive_map") or {})
    if all_batches:
        batch_name = str(cfg.get("all_batches_archive_name") or "").strip()
    elif bid and bid in archive_map:
        batch_name = str(archive_map[bid]).strip()
    elif not bid:
        batch_name = str(cfg.get("batch_archive_name") or "").strip()
    else:
        batch_name = ""

    if not batch_name:
        tag = safe_folder_name(submitter if submitter and submitter != "optimizer" else work.name)
        base_name = f"{datetime.now():%Y-%m-%d_%H%M%S}_{tag}"
        candidate = base_name
        idx = 2
        while (root / candidate).exists():
            candidate = f"{base_name}_{idx}"
            idx += 1
        batch_name = candidate
        if all_batches:
            cfg["all_batches_archive_name"] = batch_name
        elif bid:
            archive_map[bid] = batch_name
            cfg["batch_archive_map"] = archive_map
        if not all_batches and (not bid or bid == str(cfg.get("current_batch") or "").strip()):
            cfg["batch_archive_name"] = batch_name
        cfg_path = work / CONFIG_NAME
        if cfg_path.is_file():
            disk_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if all_batches:
                disk_cfg["all_batches_archive_name"] = batch_name
            elif bid:
                disk_map = dict(disk_cfg.get("batch_archive_map") or {})
                disk_map[bid] = batch_name
                disk_cfg["batch_archive_map"] = disk_map
            if not all_batches and (not bid or bid == str(disk_cfg.get("current_batch") or "").strip()):
                disk_cfg["batch_archive_name"] = batch_name
            cfg_path.write_text(json.dumps(disk_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    dst = root / batch_name
    dst.mkdir(parents=True, exist_ok=True)
    reports = work / "reports"
    batch_dir = _batch_reports_dir(cfg, bid)
    copied = 0
    report_files = (CONFIRM_HTML, SUMMARY_MD, SUMMARY_CSV, REPORT_MD, REPORT_CSV, REPORT_JSON, PUBLISH_CSV, RELEASE_LOG)
    batch_pids = set(selected_pids(load_tasks(work), set(), bid, include_skipped=True)) if bid else set()
    for fname in report_files:
        src = batch_dir / fname if bid else reports / fname
        if bid and fname == RELEASE_LOG and not src.is_file():
            aggregate_log = reports / RELEASE_LOG
            if aggregate_log.is_file():
                matching_records: list[str] = []
                for line in aggregate_log.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    record_batch = str(record.get("batch_id") or "").strip()
                    if record_batch == bid or (not record_batch and record.get("project_id") in batch_pids):
                        matching_records.append(line)
                if matching_records:
                    batch_dir.mkdir(parents=True, exist_ok=True)
                    src.write_text("\n".join(matching_records) + "\n", encoding="utf-8")
        if src.is_file():
            shutil.copy2(long_path(src), long_path(dst / fname))
            copied += 1
        elif bid or all_batches:
            (dst / fname).unlink(missing_ok=True)
    if approval_file and approval_file.is_file():
        shutil.copy2(long_path(approval_file), long_path(dst / "batch-approval.json"))
        copied += 1
    if copied:
        log(f"已同步批次网页与报告到共享目录：{dst}")
    return dst


def _append_release_record(cfg: dict[str, Any], record: dict[str, Any]) -> None:
    """Append a release to both the workspace-wide log and its batch-specific log."""
    work = Path(cfg["work_root"])
    release_logs = [work / "reports" / RELEASE_LOG]
    batch_id = str(record.get("batch_id") or "").strip()
    if batch_id:
        batch_dir = _batch_reports_dir(cfg, batch_id)
        batch_dir.mkdir(parents=True, exist_ok=True)
        release_logs.insert(0, batch_dir / RELEASE_LOG)

    serialized = json.dumps(record, ensure_ascii=False) + "\n"
    for log_path in release_logs:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(serialized)


def cmd_prep(args: argparse.Namespace, cfg: dict[str, Any], tasks: dict[str, dict[str, str]], *, do_plan: bool = True) -> int:
    batch_arg = getattr(args, "batch_id", "")
    pids = selected_pids(tasks, args.only, batch_arg)
    submitter = getattr(args, "submitted_by", "") or "optimizer"
    workers = args.workers or int(cfg.get("workers", 1))
    assign_project_folders(Path(cfg["work_root"]), tasks, load_storage_profile(Path(cfg["storage_profile"])), pids)
    attach_records(cfg, tasks)
    run_pool(pids, lambda pid: _prep_one(cfg, tasks, pid, submitter, do_plan), workers)
    if do_plan and not DRY_RUN:
        _collect_stage1_summary(cfg, tasks, pids, batch_id=batch_arg)
        _sync_reports_to_shared(cfg, submitter=submitter, batch_id=batch_arg)
    return 0


def _resolve_build_approvals(work: Path, cfg: dict[str, Any], tasks: dict[str, dict[str, str]], args: argparse.Namespace) -> dict[str, dict[str, Any]]:
    """Return {pid: {approved_by, evidence, mode, fallback_mineru, plan_digest, d_decisions}}."""
    if getattr(args, "approval", ""):
        data = load_batch_approval(Path(args.approval).resolve())
        resolved: dict[str, dict[str, Any]] = {}
        for pid, spec in data["projects"].items():
            resolved[pid] = {
                "approved_by": data["approved_by"],
                "evidence": data["evidence"],
                "mode": spec.get("mode") or tasks.get(pid, {}).get("模式") or "极速版",
                "fallback_mineru": bool(spec.get("fallback_mineru")),
                "layout_engine": str(spec.get("layout_engine") or "auto"),
                "plan_digest": spec.get("plan_digest") or "",
                # A confirmation page export always carries the plan's fingerprint; without it nothing proves
                # the person approved the plan now on disk.
                "require_digest": True,
                "d_decisions": spec.get("d_decisions") or [],
                "website_action": str(spec.get("website_action") or ""),
                "website_url": _normalize_website_url(str(spec.get("website_url") or "")),
                "website_max_pages": int(spec.get("website_max_pages") or 0),
            }
        return resolved

    legacy = work / "approvals" / BUILD_APPROVAL
    if not legacy.is_file() and (work / BUILD_APPROVAL).is_file():
        legacy = work / BUILD_APPROVAL
    approver, evidence, ids = parse_legacy_approval(legacy)
    return {
        pid: {
            "approved_by": approver,
            "evidence": evidence,
            "mode": tasks.get(pid, {}).get("模式") or "极速版",
            "fallback_mineru": False,
            "plan_digest": "",
            "require_digest": False,
            "d_decisions": [],
        }
        for pid in sorted(ids)
    }


def _approved_d_file(p: dict[str, Path], spec: dict[str, Any]) -> Path | None:
    if spec["d_decisions"]:
        d_file = p["run"] / BUILD_DIR / "d-decisions-approved.jsonl"
        d_file.parent.mkdir(parents=True, exist_ok=True)
        d_file.write_text("".join(json.dumps(rec, ensure_ascii=False) + "\n" for rec in spec["d_decisions"]),
                          encoding="utf-8")
        return d_file
    d_file = p["run"] / BUILD_DIR / "d-decisions.jsonl"
    return d_file if d_file.is_file() else None


def _extract_root_domain(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").strip().lower().removeprefix("www.")
    return host if "." in host else ""


def _ensure_own_identity(kb_cfg: dict[str, Any]) -> None:
    """Populate own_terms and own_domains from company and website(s) so own contacts are never stripped."""
    own_terms = kb_cfg.setdefault("own_terms", [])
    if not isinstance(own_terms, list):
        own_terms = kb_cfg["own_terms"] = []
    company = str(kb_cfg.get("company") or "").strip()
    if company and company.casefold() not in {str(t).strip().casefold() for t in own_terms if str(t).strip()}:
        own_terms.append(company)

    own_domains = kb_cfg.setdefault("own_domains", [])
    if not isinstance(own_domains, list):
        own_domains = kb_cfg["own_domains"] = []
    existing = {str(d).strip().casefold().removeprefix("www.") for d in own_domains if str(d).strip()}
    urls: list[str] = []
    if isinstance(kb_cfg.get("website"), str) and kb_cfg["website"].strip():
        urls.append(kb_cfg["website"])
    for entry in kb_cfg.get("websites") or []:
        if isinstance(entry, dict) and isinstance(entry.get("url"), str) and entry["url"].strip():
            urls.append(entry["url"])
        elif isinstance(entry, str) and entry.strip():
            urls.append(entry)
    for url in urls:
        host = _extract_root_domain(url)
        if host and host not in existing:
            own_domains.append(host)
            existing.add(host)


def _apply_confirmed_website(
    work: Path,
    tasks: dict[str, dict[str, str]],
    pid: str,
    p: dict[str, Path],
    spec: dict[str, Any],
) -> None:
    """Sync the confirmed website choice from batch-approval.json into tasks.csv and run/kb-config.json."""
    action = spec.get("website_action") or ""
    if not action:
        return
    confirmed_url = "" if action == "skip" else _normalize_website_url(spec.get("website_url") or "")
    max_pages = int(spec.get("website_max_pages") or 0)
    if tasks[pid].get("官网", "") != confirmed_url:
        update_task(work, tasks, pid, 官网=confirmed_url)
    cfg_file = p["run"] / "kb-config.json"
    if cfg_file.is_file() and not DRY_RUN:
        try:
            kb_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(kb_cfg, dict):
                kb_cfg["website"] = confirmed_url
                kb_cfg["websites"] = [{"url": confirmed_url, "role": "primary"}] if confirmed_url else []
                if confirmed_url and max_pages > 0:
                    kb_cfg["website_max_pages"] = max_pages
                else:
                    kb_cfg.pop("website_max_pages", None)
                _ensure_own_identity(kb_cfg)
                cfg_file.write_text(json.dumps(kb_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass


def _approved_reducto_pages(cfg: dict[str, Any], p: dict[str, Path], spec: dict[str, Any], d_file: Path | None) -> int | None:
    """Reducto pages of the plan as approved, rescued D files included: apply-plan's own dry run counts them."""
    cmd = [sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "kb_next.py")), "apply-plan",
           "--out", str(p["run"]), "--config", str(p["run"] / "kb-config.json"), "--dry-run"]
    if d_file:
        cmd += ["--d-decisions", str(d_file)]
    cmd += mode_flag_for(spec["mode"]).split()
    if spec["fallback_mineru"]:
        cmd.append("--fallback-mineru")
    if spec.get("layout_engine") in {"reducto", "extend"}:
        cmd += ["--layout-engine", spec["layout_engine"]]
    data, _ = run_json(cmd)
    pages = (data or {}).get("effective_pages", {}).get("reducto_pages")
    return int(pages) if isinstance(pages, (int, float)) else None


def _mirror_record_locally(p: dict[str, Any]) -> Path:
    """Mirror SMB screening record metadata/unpacked docs to local working dir so Codex sandbox never touches UNC."""
    mirror = p["working"] / "record_mirror"
    mirror.mkdir(parents=True, exist_ok=True)
    _copy_package_without_hardlinks(p["package"], mirror)
    return mirror


def _restore_run_info_package(p: dict[str, Any], vault: Path | None) -> None:
    """Replace temporary local record_mirror path in run-info.json with the canonical shared record path."""
    if not p.get("record"):
        return
    mirror_str = str((p["working"] / "record_mirror").resolve())
    real_str = str(p["package"])
    candidates = [p["run"] / BUILD_DIR / "run-info.json"]
    if vault is not None:
        candidates.append(vault / "05_数据与审核" / "70_构建状态" / "run-info.json")
        candidates.append(vault / "05_数据与审核" / "50_运行记录" / "状态" / "run-info.json")
    for info_path in candidates:
        if not info_path.is_file():
            continue
        try:
            data = json.loads(info_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        pkgs = data.get("packages")
        if not isinstance(pkgs, list):
            continue
        updated = [real_str if str(x) == mirror_str else x for x in pkgs]
        if updated != pkgs:
            data["packages"] = updated
            info_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _run_host_step(cmd: list[str], timeout: int = 1800) -> tuple[bool, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if proc.returncode == 0:
        return True, (proc.stdout or "").strip()
    detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
    return False, detail[-1000:]


def _host_prepare_build(
    cfg: dict[str, Any],
    pid: str,
    p: dict[str, Any],
    spec: dict[str, Any],
    d_file: Path | None,
) -> tuple[Path, dict[str, Any] | None]:
    """Run Stage 1 apply-plan and Stage 2 SMB/cloud extraction on the host, then expose local record_mirror."""
    if not p.get("record") or DRY_RUN:
        return p["package"], None

    kb = [sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "kb_next.py"))]
    run_cfg = p["run"] / "kb-config.json"
    vault = staged_vault_of(cfg, pid)
    timeout = int(cfg.get("round_timeout_minutes", 180)) * 60

    local_pkg = _mirror_record_locally(p)
    st = kb_stage(cfg, pid, package_override=local_pkg)

    if st.get("stage") in ("not_started", "stage1_plan"):
        cmd = kb + [
            "apply-plan", "--out", str(p["run"]), "--config", str(run_cfg),
            "--approved-by", spec["approved_by"], "--evidence", spec["evidence"],
        ]
        if d_file and d_file.is_file():
            cmd += ["--d-decisions", str(d_file)]
        cmd += mode_flag_for(spec["mode"]).split()
        if spec.get("fallback_mineru"):
            cmd.append("--fallback-mineru")
        if spec.get("layout_engine") in {"reducto", "extend"}:
            cmd += ["--layout-engine", spec["layout_engine"]]
        data, err = run_json(cmd, timeout=timeout)
        if not data or data.get("error"):
            return local_pkg, {"status": "need_human", "summary": "阶段 1 授权落盘失败", "human_action": err or str(data)}
        st = kb_stage(cfg, pid, package_override=local_pkg)

    if st.get("stage") in ("stage2_extract", "stage2_ocr", "stage2_ai_read"):
        try:
            kb_cfg = json.loads(run_cfg.read_text(encoding="utf-8")) if run_cfg.is_file() else {}
        except (OSError, json.JSONDecodeError):
            kb_cfg = {}
        if isinstance(kb_cfg, dict) and kb_cfg.get("websites") and not (p["run"] / BUILD_DIR / "website" / "fetch-report.json").is_file():
            fetch_cmd = [
                sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "fetch_website.py")),
                "--out", str(p["run"]), "--config", str(run_cfg),
            ]
            max_pages = int(kb_cfg.get("website_max_pages") or spec.get("website_max_pages") or 0)
            if max_pages > 0:
                fetch_cmd += ["--max-pages", str(max_pages)]
            if vault and vault.is_dir():
                fetch_cmd += ["--vault", str(vault)]
            ok, detail = _run_host_step(fetch_cmd, timeout=timeout)
            if not ok:
                return local_pkg, {"status": "need_human", "summary": "官网抓取失败", "human_action": detail}

        pipe_cmd = [
            sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "run_pipeline.py")),
            "--package", str(local_pkg), "--out", str(p["run"]), "--config", str(run_cfg), "--images", "all",
        ]
        if vault and vault.is_dir():
            pipe_cmd += ["--vault", str(vault)]
        if st.get("stage") == "stage2_extract" or not (p["run"] / BUILD_DIR / "routes.json").is_file():
            ok, detail = _run_host_step(pipe_cmd, timeout=timeout)
            if not ok:
                return local_pkg, {"status": "failed", "summary": "阶段 2 来源提取失败", "human_action": detail}
            st = kb_stage(cfg, pid, package_override=local_pkg)

        ocr_ran = False
        if st.get("mineru_missing"):
            ok, detail = _run_host_step([
                sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "mineru_ocr.py")),
                "run", "--out", str(p["run"]), "--package", str(local_pkg), "--config", str(run_cfg),
            ], timeout=timeout)
            if not ok:
                return local_pkg, {"status": "need_human", "summary": "MinerU 云端识别未完成", "human_action": detail}
            ocr_ran = True
        if st.get("reducto_missing"):
            ok, detail = _run_host_step([
                sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "reducto_ocr.py")),
                "run", "--out", str(p["run"]), "--package", str(local_pkg), "--config", str(run_cfg),
            ], timeout=timeout)
            if not ok:
                return local_pkg, {"status": "need_human", "summary": "Reducto 云端识别未完成", "human_action": detail}
            ocr_ran = True
        if ocr_ran:
            ok, detail = _run_host_step(pipe_cmd, timeout=timeout)
            if not ok:
                return local_pkg, {"status": "failed", "summary": "阶段 2 合入 OCR 结果失败", "human_action": detail}
            st = kb_stage(cfg, pid, package_override=local_pkg)

        if st.get("stage") == "stage2_ai_read":
            ok, detail = _run_host_step([
                sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "ai_read.py")),
                "export", "--out", str(p["run"]), "--package", str(local_pkg),
            ], timeout=timeout)
            if not ok:
                return local_pkg, {"status": "failed", "summary": "导出 AI 看图页失败", "human_action": detail}

    return local_pkg, None


def cmd_build(args: argparse.Namespace, cfg: dict[str, Any], tasks: dict[str, dict[str, str]]) -> int:
    work = Path(cfg["work_root"])
    approvals = _resolve_build_approvals(work, cfg, tasks, args)
    ap_path = Path(args.approval).resolve() if getattr(args, "approval", "") else None
    if not DRY_RUN and ap_path and ap_path.is_file():
        try:
            _sync_reports_to_shared(
                cfg,
                approval_file=ap_path,
                storage_profile_path=getattr(args, "storage_profile", ""),
                batch_id=getattr(args, "batch_id", ""),
            )
        except Exception as exc:
            log(f"开跑前预归档 batch-approval.json 失败（不影响建库，收尾时会重试）：{exc}")
    pids = [pid for pid in selected_pids(tasks, args.only, getattr(args, "batch_id", "")) if pid in approvals and proj_paths(cfg, pid)["card"].is_file()]
    max_rounds = int(cfg.get("max_rounds", 8))
    proj_cap = int(cfg.get("max_reducto_pages_per_project", 200))
    batch_cap = int(cfg.get("max_reducto_pages_per_batch", 500))

    # Enforce plan_digest binding & Reducto cost fuse BEFORE spawning workers
    reducto_running_total = 0
    runnable: list[str] = []
    for pid in pids:
        p = proj_paths(cfg, pid)
        plan_file = p["run"] / BUILD_DIR / "stage1-plan.json"
        if not plan_file.is_file():
            update_task(work, tasks, pid, 状态="待审阶段1", 问题类别="计划缺失", 需人处理="缺少 stage1-plan.json，请先跑 prep")
            continue
        spec = approvals[pid]
        actual_digest = sha256_file(plan_file)
        expected_digest = spec["plan_digest"]
        if spec["require_digest"] and not expected_digest:
            update_task(work, tasks, pid, 状态="待审阶段1", 问题类别="计划指纹缺失",
                        需人处理="确认文件里这个项目没有计划指纹，请重新打开确认网页勾选并导出")
            continue
        if expected_digest and actual_digest != expected_digest:
            update_task(work, tasks, pid, 状态="待审阶段1", 问题类别="计划已变更",
                        需人处理="stage1-plan.json 摘要已变化，请重新查看汇总表并导出确认")
            continue
        spec["d_file"] = _approved_d_file(p, spec)
        _apply_confirmed_website(work, tasks, pid, p, spec)
        if kb_stage(cfg, pid)["stage"] not in ("not_started", "stage1_plan"):
            runnable.append(pid)  # Already past Stage 1: its pages were checked when it started.
            continue
        red_pages = _approved_reducto_pages(cfg, p, spec, spec["d_file"])
        if red_pages is None:
            update_task(work, tasks, pid, 状态="需人处理", 问题类别="费用",
                        需人处理="核算不出这批要识别的 Reducto 页数（apply-plan --dry-run 失败），请看 run 目录里的阶段 1 计划")
            continue
        if red_pages > 0:
            if red_pages > proj_cap or (reducto_running_total + red_pages > batch_cap):
                update_task(
                    work, tasks, pid,
                    状态="需人处理",
                    问题类别="费用",
                    需人处理=f"Reducto 页数（{red_pages} 页，累计 {reducto_running_total + red_pages}）超出上限（单库 {proj_cap}/批 {batch_cap}），请改用 MinerU 或调高上限",
                )
                continue
            reducto_running_total += red_pages
        runnable.append(pid)

    def worker(pid: str) -> None:
        row, p, spec = tasks[pid], proj_paths(cfg, pid), approvals[pid]
        d_file: Path | None = spec.get("d_file")

        local_pkg, prep_err = _host_prepare_build(cfg, pid, p, spec, d_file)
        pkg_override = local_pkg if (p.get("record") and not DRY_RUN) else None
        if prep_err is not None:
            after = kb_stage(cfg, pid, package_override=pkg_override)
            gate = classify_gate(after, prep_err)
            update_task(work, tasks, pid,
                        状态="需人处理" if prep_err["status"] == "need_human" else "失败",
                        阶段=STAGE_CN.get(after["stage"], after["stage"]),
                        问题类别=gate, 最近说明=prep_err["summary"], 需人处理=prep_err["human_action"])
            return

        stalled = 0
        for round_no in range(1, max_rounds + 1):
            if stop_requested(cfg):
                log(f"{pid} 收到 STOP 文件，停在当前磁盘进度。")
                return
            before = kb_stage(cfg, pid, package_override=pkg_override)
            if before["stage"] == "done":
                staged_v = staged_vault_of(cfg, pid)
                _restore_run_info_package(p, staged_v)
                _host_repair_missing_originals(cfg, pid, p, staged_v)
                update_task(work, tasks, pid, 状态="已建库(本地)", 阶段="已建库(本地)", 问题类别="", 需人处理="")
                return
            first = before["stage"] in ("stage1_plan", "not_started")
            update_task(work, tasks, pid, 状态="建库中", 阶段=STAGE_CN.get(before["stage"], before["stage"]))
            res = run_agent(
                cfg, pid, row, f"build{round_no}",
                build_prompt(cfg, row, p, first, spec["approved_by"], spec["evidence"],
                             spec["mode"], spec["fallback_mineru"], d_file),
            )
            if DRY_RUN:
                return
            after = kb_stage(cfg, pid, package_override=pkg_override)
            update_task(work, tasks, pid, 阶段=STAGE_CN.get(after["stage"], after["stage"]),
                        最近说明=res["summary"], 需人处理=res["human_action"])
            if after["stage"] == "done":
                staged_v = staged_vault_of(cfg, pid)
                _restore_run_info_package(p, staged_v)
                _host_repair_missing_originals(cfg, pid, p, staged_v)
                update_task(work, tasks, pid, 状态="已建库(本地)", 问题类别="", 需人处理="")
                log(f"{pid} 本地建库完成。")
                return
            if res["status"] in ("need_human", "failed"):
                gate = classify_gate(after, res)
                update_task(work, tasks, pid, 状态="需人处理" if res["status"] == "need_human" else "失败", 问题类别=gate)
                return
            stalled = stalled + 1 if progress_key(after) == progress_key(before) else 0
            if stalled >= 2:
                update_task(work, tasks, pid, 状态="需人处理", 问题类别="停滞",
                            需人处理="连续两轮无进展，请看 logs 最近两轮日志")
                return
        update_task(work, tasks, pid, 状态="需人处理", 问题类别="超轮次",
                    需人处理=f"跑满 {max_rounds} 轮仍未完成，重跑 build 可续上")

    run_pool(runnable, worker, args.workers or int(cfg.get("workers", 1)))
    if getattr(args, "auto_release", False) and not DRY_RUN:
        profile_path = Path(args.storage_profile).resolve() if getattr(args, "storage_profile", "") else Path(cfg["storage_profile"])
        profile: StorageProfile = load_storage_profile(profile_path)
        force_merge = bool(getattr(args, "force_merge", False))
        for pid in runnable:
            if tasks[pid]["状态"] != "已建库(本地)":
                continue
            if not profile.shared_vault_root or not (profile.shared_package_root or profile.project_archive_root):
                update_task(
                    work, tasks, pid, 状态="需人处理", 问题类别="发布配置缺失",
                    需人处理=f"请先在 {profile_path} 填写 shared_vault_root 和 project_archive_root（旧初筛包项目填 shared_package_root），再运行 release。",
                )
                continue
            try:
                _release_one(cfg, tasks, pid, profile, force_merge=force_merge)
                _cleanup_project(cfg, pid)
                log(f"{pid} 已自动清理本机临时目录。")
            except (SystemExit, OSError, RuntimeError) as exc:
                update_task(work, tasks, pid, 状态="需人处理", 问题类别="发布拦截", 需人处理=str(exc))
                log(f"{pid} 自动发布被拦截（已保留本机库与临时文件）：{exc}")
    if not DRY_RUN:
        cmd_report(args, cfg, tasks)
        ap_path = Path(args.approval).resolve() if getattr(args, "approval", "") else None
        if ap_path and ap_path.is_file():
            _sync_reports_to_shared(
                cfg,
                approval_file=ap_path,
                storage_profile_path=getattr(args, "storage_profile", ""),
                batch_id=getattr(args, "batch_id", ""),
            )
    return 0


def _read_metrics(metrics_path: Path) -> tuple[float, int]:
    if not metrics_path.is_file():
        return 0.0, 0
    sec = 0.0
    toks = 0
    for ln in metrics_path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        try:
            rec = json.loads(ln)
            sec += float(rec.get("elapsed_seconds") or 0)
            toks += int(rec.get("tokens_in") or 0) + int(rec.get("tokens_out") or 0)
        except (ValueError, TypeError):
            pass
    return round(sec / 60.0, 1), toks


def _host_repair_missing_originals(cfg: dict[str, Any], pid: str, p: dict[str, Any], vault: Path | None) -> None:
    """For shared screen-record builds, repair missing [打开原件] links on the host where UNC is writable."""
    if not p.get("record") or vault is None or not vault.is_dir() or DRY_RUN:
        return
    _, _, missing_originals = _check_vault_links_detail(cfg, vault)
    run_cfg = p["run"] / "kb-config.json"
    cfg_data = {}
    if run_cfg.is_file():
        try:
            cfg_data = json.loads(run_cfg.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cfg_data = {}
    read_only_set = bool(isinstance(cfg_data, dict) and cfg_data.get("package_read_only"))
    if missing_originals <= 0 and not read_only_set:
        return
    if isinstance(cfg_data, dict):
        if cfg_data.pop("package_read_only", None) is not None:
            run_cfg.write_text(json.dumps(cfg_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        build_cfg = p["run"] / BUILD_DIR / "kb-config.json"
        if build_cfg.is_file():
            try:
                bc = json.loads(build_cfg.read_text(encoding="utf-8"))
                if isinstance(bc, dict) and bc.pop("package_read_only", None) is not None:
                    build_cfg.write_text(json.dumps(bc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            except (OSError, json.JSONDecodeError):
                pass
    log(f"{pid} 检测到本地净化原文缺失 {missing_originals} 处[打开原件]链接，正在宿主机补建共享盘别名并重渲染…")
    timeout = int(cfg.get("round_timeout_minutes", 180)) * 60
    pipe_cmd = [
        sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "run_pipeline.py")),
        "--package", str(p["package"]), "--out", str(p["run"]), "--config", str(run_cfg),
        "--vault", str(vault), "--images", "all",
    ]
    ok, detail = _run_host_step(pipe_cmd, timeout=timeout)
    if not ok:
        log(f"!! {pid} 宿主机补建原件链接重跑流水线失败：{detail}")
        return
    ver_cmd = [
        sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "verify_kb.py")),
        "--package", str(p["package"]), "--text-dir", str(p["run"] / BUILD_DIR / "text-units"),
        "--out", str(p["run"]), "--config", str(run_cfg),
    ]
    ok, detail = _run_host_step(ver_cmd, timeout=timeout)
    if not ok:
        log(f"!! {pid} 宿主机补建原件链接校验失败：{detail}")
        return
    pub_cmd = [
        sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "publish_vault.py")),
        "--out", str(p["run"]), "--vault", str(vault),
    ]
    ok, detail = _run_host_step(pub_cmd, timeout=timeout)
    if not ok:
        log(f"!! {pid} 宿主机补建原件链接发布到本地库失败：{detail}")


def _check_vault_links_detail(cfg: dict[str, Any], vault: Path) -> tuple[int, int, int]:
    cmd = [sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "kb_relink.py")), "--vault", str(vault), "--check"]
    data, _ = run_json(cmd)
    if not data:
        return -1, -1, -1
    return int(data.get("broken", 0)), int(data.get("wiki_broken", 0)), int(data.get("missing_originals", 0))


def _check_vault_links(cfg: dict[str, Any], vault: Path) -> tuple[int, int]:
    broken, wiki_broken, missing_originals = _check_vault_links_detail(cfg, vault)
    if broken < 0:
        return -1, -1
    return broken + max(missing_originals, 0), wiki_broken


def _read_governance_counts(vault: Path | None, run_dir: Path, rel_rec: dict[str, Any] | None = None) -> dict[str, int]:
    """Read open CUS/MAT/ANM counts from vault state (preferred, survives cleanup) or run build dir."""
    candidates: list[Path] = []
    if vault:
        candidates.append(vault / "05_数据与审核" / "70_构建状态" / "governance-state.json")
    shared_v = str((rel_rec or {}).get("shared_vault") or "").strip()
    if shared_v:
        candidates.append(Path(shared_v) / "05_数据与审核" / "70_构建状态" / "governance-state.json")
    candidates.append(run_dir / BUILD_DIR / "governance-state.json")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        items = state.get("items") if isinstance(state, dict) else None
        if isinstance(items, dict):
            counts = {"CUS": 0, "MAT": 0, "ANM": 0}
            for item in items.values():
                if not isinstance(item, dict):
                    continue
                ledger = item.get("ledger")
                status = item.get("status", "")
                if ledger == "CUS" and status not in {"closed", "answered"}:
                    counts["CUS"] += 1
                elif ledger in {"MAT", "ANM"} and status not in {"closed", "risk_retained", "escalated_cus"}:
                    counts[ledger] += 1
            return counts
    gov_candidates: list[Path] = []
    if vault:
        gov_candidates.append(vault / "05_数据与审核" / "70_构建状态" / "governance.json")
    if shared_v:
        gov_candidates.append(Path(shared_v) / "05_数据与审核" / "70_构建状态" / "governance.json")
    gov_candidates.append(run_dir / BUILD_DIR / "governance.json")
    for path in gov_candidates:
        if not path.is_file():
            continue
        try:
            gov = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(gov, dict):
            return {k: len(gov.get(k) or []) for k in ("CUS", "MAT", "ANM")}
    return {"CUS": 0, "MAT": 0, "ANM": 0}


def _check_release_hygiene(vault: Path, v_cfg: dict[str, Any]) -> list[str]:
    """Verify express-mode confirmation-page rules before release.

    Leftover internal MAT/ANM items do NOT block release: Stage 4 digests everything it can,
    what it cannot settle stays in the ledger and is counted in the batch report.
    """
    problems: list[str] = []
    express = bool(v_cfg.get("express_mode"))
    confirm_dir = vault / "05_数据与审核" / "10_确认网页与反馈"
    if express and confirm_dir.is_dir():
        internal_dir = confirm_dir / "内部决策"
        htmls = sorted(
            p.relative_to(vault).as_posix()
            for p in confirm_dir.rglob("*.html")
            if not p.is_relative_to(internal_dir)
        )
        if htmls:
            problems.append(f"极速版不允许包含客户确认网页 HTML（发现 {len(htmls)} 份：{', '.join(htmls[:3])}）")
    state_path = vault / "05_数据与审核" / "70_构建状态" / "governance-state.json"
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            state = {}
        items = state.get("items") if isinstance(state, dict) else None
        if isinstance(items, dict):
            if express:
                exported_cus = sorted(
                    iid for iid, item in items.items()
                    if isinstance(item, dict) and item.get("ledger") == "CUS"
                    and item.get("status") in {"exported", "sent"}
                )
                if exported_cus:
                    problems.append(
                        f"极速版不允许将 CUS 标为已导出/已发送（发现 {len(exported_cus)} 条：{', '.join(exported_cus[:5])}）"
                    )
    return problems


def _update_vault_project_path(cfg: dict[str, Any], target_vault: Path, canonical_vault: str) -> None:
    """Update 01_工作台/10_项目基础信息.md Obsidian项目路径 to the released shared path and refresh receipt hash."""
    info_path = target_vault / "01_工作台" / "10_项目基础信息.md"
    if info_path.is_file():
        text = info_path.read_text(encoding="utf-8")
        updated = re.sub(
            r"(?m)^- Obsidian项目路径[:：].*$",
            lambda _: f"- Obsidian项目路径：{canonical_vault}",
            text,
        )
        if updated != text:
            info_path.write_text(updated, encoding="utf-8", newline="\n")
    scripts_dir = Path(cfg["skills_dir"]) / "compile-enterprise-knowledge" / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    try:
        from kb_relink import attach_csv_open_links, keep_receipt  # type: ignore
        vault_for_links = Path(canonical_vault) if Path(canonical_vault).is_dir() else target_vault
        changed = attach_csv_open_links(vault_for_links, False)
        keep_receipt(target_vault, changed, False)
    except Exception:
        pass


def _website_limit_note(p: dict[str, Any], vault: Path | None, rel_rec: dict[str, Any]) -> str:
    candidates = [p["run"] / BUILD_DIR / "website" / "fetch-report.json"]
    if vault:
        candidates.append(vault / "05_数据与审核" / "50_运行记录" / "状态" / "website" / "fetch-report.json")
    shared_v = str(rel_rec.get("shared_vault") or "").strip()
    if shared_v:
        candidates.append(Path(shared_v) / "05_数据与审核" / "50_运行记录" / "状态" / "website" / "fetch-report.json")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        crawl = data.get("last_crawl", data) if isinstance(data, dict) else {}
        if isinstance(crawl, dict) and crawl.get("hit_page_limit"):
            max_p = int(crawl.get("max_pages") or 150)
            rem_u = int(crawl.get("remaining_urls") or 0)
            return f"⚠ 官网满 {max_p} 页上限（另有约 {rem_u} 个站内链接未抓，可调大上限重抓）"
    return ""


def cmd_report(args: argparse.Namespace, cfg: dict[str, Any], tasks: dict[str, dict[str, str]]) -> int:
    work = Path(cfg["work_root"])
    reports = work / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    sel_rows: list[dict[str, str]] = []

    releases_by_pid: dict[str, dict[str, Any]] = {}
    rel_log = reports / RELEASE_LOG
    if rel_log.is_file():
        for ln in rel_log.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            try:
                rec = json.loads(ln)
                if rec.get("project_id"):
                    releases_by_pid[rec["project_id"]] = rec
            except json.JSONDecodeError:
                pass

    for pid in selected_pids(tasks, args.only, getattr(args, "batch_id", "")):
        row, p = tasks[pid], proj_paths(cfg, pid)
        vault = staged_vault_of(cfg, pid)
        st = kb_stage(cfg, pid)
        mins, toks = _read_metrics(p["metrics"])
        released = row["状态"] == "已发布共享"
        rel_rec = releases_by_pid.get(pid, {})

        verify_file = p["run"] / BUILD_DIR / "校验结果.json"
        verified = False
        if released:
            verified = True
        elif verify_file.is_file():
            try:
                verified = bool(json.loads(verify_file.read_text(encoding="utf-8")).get("verified"))
            except (OSError, json.JSONDecodeError):
                pass
        elif vault and (vault / RECEIPT_REL).is_file():
            verified = True

        if released:
            broken = int(rel_rec.get("broken_links", 0))
            wiki_broken = int(rel_rec.get("wiki_broken", 0))
        else:
            broken, wiki_broken = _check_vault_links(cfg, vault) if vault else (-1, -1)

        v_cfg_path = (vault / "05_数据与审核/70_构建状态/kb-config.json") if vault else (p["run"] / BUILD_DIR / "kb-config.json")
        v_cfg = json.loads(v_cfg_path.read_text(encoding="utf-8")) if v_cfg_path.is_file() else {}
        build_mode = (
            rel_rec.get("build_mode")
            or ("极速版" if v_cfg.get("express_mode") else "完整版")
        )

        gov = _read_governance_counts(vault, p["run"], rel_rec)

        if released:
            readiness = "✅ 已发布共享"
            stage_text = "已发布共享"
        elif row["状态"] in ("需人处理", "失败"):
            readiness = "🔴 失败/需处理"
            stage_text = STAGE_CN.get(st.get("stage", ""), st.get("stage", ""))
        elif st.get("stage") == "done" and verified and broken == 0 and wiki_broken == 0:
            readiness = "🟢 完整版达标(在本地)" if build_mode == "完整版" else f"🟡 {build_mode}达标(在本地)"
            stage_text = STAGE_CN.get(st.get("stage", ""), st.get("stage", ""))
        else:
            readiness = "🔴 失败/需处理"
            stage_text = STAGE_CN.get(st.get("stage", ""), st.get("stage", ""))

        rows.append({
            "项目ID": pid,
            "公司名": row["公司名"],
            "状态": row["状态"],
            "阶段": stage_text,
            "模式": build_mode,
            "结果判断": readiness,
            "校验通过": "是" if verified else "否",
            "断链(原件/Wiki)": f"{broken}/{wiki_broken}" if broken >= 0 else "-",
            "待办(CUS/MAT/ANM)": f"{gov.get('CUS', 0)}/{gov.get('MAT', 0)}/{gov.get('ANM', 0)}",
            "剩几条要人看": gov.get("MAT", 0) + gov.get("ANM", 0),
            "累计分钟": mins,
            "实测Token": toks or "-",
            "问题类别": row.get("问题类别", ""),
            "说明": "；".join(x for x in (row.get("需人处理") or row.get("最近说明") or "", _website_limit_note(p, vault, rel_rec)) if x),
        })
        sel_rows.append({
            "项目ID": pid,
            "公司名": row["公司名"],
            "结果判断": readiness,
            "当前状态": "已发布共享" if released else row["状态"],
            "发布": "是" if released else "",
        })

    batch_arg = getattr(args, "batch_id", "")
    batch_dir = _batch_reports_dir(cfg, batch_arg)
    batch_dir.mkdir(parents=True, exist_ok=True)
    targets = [batch_dir] if batch_dir == reports else [batch_dir, reports]

    if rows:
        for out_dir in targets:
            with (out_dir / REPORT_CSV).open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
            with (out_dir / PUBLISH_CSV).open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(sel_rows[0]))
                w.writeheader()
                w.writerows(sel_rows)

    published_cnt = sum(1 for r in rows if r["结果判断"].startswith("✅"))
    local_ready_cnt = sum(1 for r in rows if r["结果判断"].startswith(("🟢", "🟡")))
    failed_cnt = sum(1 for r in rows if r["结果判断"].startswith("🔴"))
    site_limit_pids = [f"{r['项目ID']}（{r['公司名']}）" for r in rows if "官网满 " in r["说明"]]
    lines = [
        f"# 批量建库与发布报告（{now()}）", "",
        f"- 项目总数：**{len(rows)}**；✅ 成功并已发布共享：**{published_cnt}**；"
        f"🟡 已建库在本地（未发布）：**{local_ready_cnt}**；🔴 失败/需处理：**{failed_cnt}**",
        f"- 累计记录耗时：**{round(sum(r['累计分钟'] for r in rows), 1)}** 分钟。", "",
    ]
    if site_limit_pids:
        lines.extend([
            f"> ⚠️ **以下项目官网触达抓取页数上限**：{'、'.join(site_limit_pids)}。"
            "如产品页未抓全，可直接告诉 AI「把该项目的官网抓取上限调到 300 页重抓官网并更新知识库」。",
            "",
        ])
    lines.extend([
        "如需补发未上共享盘的本地达标库：在 `publish-selection.csv` 的「发布」列填 `是`，或运行 `release --projects P-001,P-002`。", "",
    ])
    if rows:
        lines += ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * len(rows[0])]
        lines += ["| " + " | ".join(str(r[k]).replace("|", "/") for k in rows[0]) + " |" for r in rows]
    report_md_text = "\n".join(lines) + "\n"
    report_json_text = json.dumps({"generated_at": now(), "batch_id": batch_arg, "projects": rows}, ensure_ascii=False, indent=2) + "\n"
    for out_dir in targets:
        (out_dir / REPORT_MD).write_text(report_md_text, encoding="utf-8")
        (out_dir / REPORT_JSON).write_text(report_json_text, encoding="utf-8")
    print(f"已生成批量建库报告：{batch_dir / REPORT_MD}\n发布选择表：{batch_dir / PUBLISH_CSV}")
    _sync_reports_to_shared(cfg, storage_profile_path=getattr(args, "storage_profile", ""), batch_id=batch_arg)
    return 0


def _sync_package_new_files(src_pkg: Path, dst_pkg: Path, backup_dir: Path | None = None) -> list[str]:
    """Copy new or updated files from local package to shared copy without deleting existing files yet.

    Files about to be overwritten are first copied into backup_dir (same relative path).
    Returns the relative paths of files that did not exist before, so a failed release can remove them."""
    skip_rel = Path("审计记录") / "按知识库名字"
    created: list[str] = []
    for root, dirnames, filenames in os.walk(long_path(src_pkg)):
        root_p = Path(root.removeprefix("\\\\?\\"))
        rel = root_p.relative_to(src_pkg) if root_p != src_pkg else Path(".")
        if rel == Path("审计记录"):
            dirnames[:] = [d for d in dirnames if d != "按知识库名字"]
        elif rel == skip_rel:
            dirnames[:] = []
            continue
        target_dir = dst_pkg / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for fname in filenames:
            s_file = root_p / fname
            d_file = target_dir / fname
            if not d_file.is_file():
                shutil.copy2(long_path(s_file), long_path(d_file))
                created.append((rel / fname).as_posix())
            elif d_file.stat().st_size != s_file.stat().st_size or sha256_file(s_file) != sha256_file(d_file):
                if backup_dir is not None:
                    keep = backup_dir / rel / fname
                    keep.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(long_path(d_file), long_path(keep))
                shutil.copy2(long_path(s_file), long_path(d_file))
    return created


def _prune_package_removed_files(src_pkg: Path, dst_pkg: Path, backup_dir: Path | None = None) -> list[str]:
    """Delete shared package files no longer present in src_pkg, keeping 审计记录/按知识库名字.

    With backup_dir the files are moved there instead, so a failed release can put them back."""
    removed: list[str] = []
    base = dst_pkg.resolve()
    for root, dirnames, filenames in os.walk(dst_pkg):
        rel = Path(os.path.relpath(root, dst_pkg))
        if rel == Path("审计记录"):
            dirnames[:] = [d for d in dirnames if d != "按知识库名字"]
        for fname in filenames:
            rel_file = rel / fname
            if (src_pkg / rel_file).is_file():
                continue
            target = (dst_pkg / rel_file).resolve()
            if not target.is_relative_to(base):
                continue
            if backup_dir is not None:
                keep = backup_dir / rel_file
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(long_path(target), long_path(keep))
            else:
                Path(long_path(target)).unlink()
            removed.append(rel_file.as_posix())
    return sorted(removed)


def _restore_package(dst_pkg: Path, created: list[str], backup_dir: Path) -> None:
    """Undo a partial package sync: drop files this release added, put back overwritten/pruned ones."""
    for rel in created:
        f = dst_pkg / rel
        if f.is_file():
            Path(long_path(f)).unlink()
    if backup_dir.is_dir():
        for root, _dirs, filenames in os.walk(backup_dir):
            for fname in filenames:
                keep = Path(root) / fname
                dest = dst_pkg / keep.relative_to(backup_dir)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(long_path(keep), long_path(dest))


def _copy_package_without_hardlinks(src_pkg: Path, dst_pkg: Path) -> list[str]:
    """Make the shared package match the local one, except 审计记录/按知识库名字 (kb_relink rebuilds it there).

    Files the new package no longer holds (withdrawn or excluded on re-screening) are removed from the
    shared copy; the local package still holds the screening record. Returns the removed relative paths."""
    _sync_package_new_files(src_pkg, dst_pkg)
    return _prune_package_removed_files(src_pkg, dst_pkg)


def _acquire_vault_lock(cfg: dict[str, Any], vault: Path, what: str) -> bool:
    scripts_dir = Path(cfg["skills_dir"]) / "compile-enterprise-knowledge" / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    from kb_common import vault_lock  # type: ignore
    return bool(vault_lock(vault, what))


def _release_vault_lock(cfg: dict[str, Any], vault: Path) -> None:
    """Drop our own vault lock so a child script (publish_vault.py) can take it; a child sees our live PID as a holder."""
    scripts_dir = Path(cfg["skills_dir"]) / "compile-enterprise-knowledge" / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    from kb_common import VAULT_LOCK  # type: ignore
    lock = vault / VAULT_LOCK
    try:
        if lock.is_file() and lock.read_text(encoding="utf-8").split("\t")[:2] == [str(os.getpid()), socket.gethostname()]:
            lock.unlink()
    except OSError:
        pass


def _rollback_release(
    pid: str, target_vault: Path, vault_root: Path, vault_touched: bool,
    target_pkg: Path, pkg_bak: Path, pkg_root: Path, pkg_existed: bool, created: list[str], aliases_before: set[str],
    keep_package: bool = False,
) -> None:
    """Undo a failed first-time release; keep the package backup (and say where) if that fails.

    keep_package: the in-place 02_初筛记录 was not made by this release, so it is never touched."""
    problems: list[str] = []
    try:
        if keep_package:
            pass
        elif pkg_existed:
            _restore_package(target_pkg, created, pkg_bak)
            # kb_relink.py may already have made 打开原件 shortcuts for this release's files.
            alias_dir = target_pkg / "审计记录" / "按知识库名字"
            if alias_dir.is_dir():
                for f in alias_dir.iterdir():
                    if f.is_file() and f.name not in aliases_before:
                        f.unlink()
        elif target_pkg.exists():
            safe_rmtree(target_pkg, pkg_root)
        if not keep_package and pkg_bak.exists():
            safe_rmtree(pkg_bak, pkg_root)
    except BaseException as exc:  # noqa: BLE001
        problems.append(f"初筛包未能完全恢复（{exc}），被覆盖/撤回文件的备份在 {pkg_bak}")
    try:
        if vault_touched and target_vault.exists():
            safe_rmtree(target_vault, vault_root)
    except BaseException as exc:  # noqa: BLE001
        problems.append(f"本次新建的共享知识库目录未能删除（{exc}）：{target_vault}")
    if problems:
        log(f"!! {pid} 发布失败且回滚不完整：" + "；".join(problems))
    else:
        log(f"{pid} 发布失败，本次新建的共享目录已清除。")


def _release_one(
    cfg: dict[str, Any],
    tasks: dict[str, dict[str, str]],
    pid: str,
    profile: StorageProfile,
    *,
    force_merge: bool = False,
) -> dict[str, Any] | None:
    """Validate and safely release one built KB + preparation package to shared storage."""
    if pid not in tasks:
        raise SystemExit(f"任务清单里找不到项目 {pid}")
    work = Path(cfg["work_root"])
    shared_vault_root = Path(profile.shared_vault_root)
    shared_pkg_root = Path(profile.shared_package_root)
    row, p = tasks[pid], proj_paths(cfg, pid)
    # In-place record: already on the share under SEO-Runs, so nothing is copied, relinked or pruned.
    record = bool(p["record"])
    if not record and not profile.shared_package_root:
        raise SystemExit(f"{pid} 用的是旧初筛包，发布前请在 storage-profile.json 填写 shared_package_root。")
    vault = staged_vault_of(cfg, pid)
    if not vault:
        raise SystemExit(f"{pid} 尚未生成本地知识库，无法发布。")
    st = kb_stage(cfg, pid)
    if st.get("stage") != "done":
        raise SystemExit(f"{pid} 当前阶段为 {st.get('stage')}（未达到 done），拒绝发布。")
    verify_file = p["run"] / BUILD_DIR / "校验结果.json"
    if verify_file.is_file() and not json.loads(verify_file.read_text(encoding="utf-8")).get("verified"):
        raise SystemExit(f"{pid} 的校验结果.json 未通过 verified，拒绝发布。")
    broken, wiki_broken = _check_vault_links(cfg, vault)
    if broken != 0 or wiki_broken != 0:
        raise SystemExit(
            f"{pid} 本地库链接检查未通过（原件断链/缺链 {broken} / Wiki 断链 {wiki_broken}），请修复后再发布。"
        )
    local_cfg_path = vault / "05_数据与审核/70_构建状态/kb-config.json"
    local_cfg = json.loads(local_cfg_path.read_text(encoding="utf-8")) if local_cfg_path.is_file() else {}
    hygiene_problems = _check_release_hygiene(vault, local_cfg)
    if hygiene_problems:
        raise SystemExit(f"{pid} 发布前质检未通过：" + "；".join(hygiene_problems))
    if record and not package_ok(cfg, pid, use_cache=False):
        raise SystemExit(f"{pid} 的初筛记录 {p['package']} 没通过 check（{_record_problems(p) or '见 初筛说明.md'}），拒绝发布。")

    target_vault = shared_vault_root / vault.name
    target_pkg = p["package"] if record else shared_pkg_root / f"{pid}_{safe_folder_name(row['公司名'])}_初筛包"
    canonical_pkg = to_canonical_path(target_pkg, profile)
    local_receipt = json.loads((vault / RECEIPT_REL).read_text(encoding="utf-8")) if (vault / RECEIPT_REL).is_file() else {}
    local_build_id = local_receipt.get("build_id") or ""
    local_pub_at = local_receipt.get("published_at") or ""

    if DRY_RUN:
        if record:
            print(f"[DRY-RUN] {pid}: 初筛记录已在共享盘 {canonical_pkg}（不复制）；知识库 -> {target_vault}")
        else:
            print(f"[DRY-RUN] {pid}: 初筛包 {p['package']} -> {target_pkg} (链接规范化: {canonical_pkg})；知识库 -> {target_vault}")
        return None

    target_vault.parent.mkdir(parents=True, exist_ok=True)
    if not record:
        target_pkg.parent.mkdir(parents=True, exist_ok=True)

    existing_receipt = target_vault / RELEASE_RECEIPT_REL
    old_kb_receipt = target_vault / RECEIPT_REL
    is_existing = target_vault.is_dir() and (old_kb_receipt.is_file() or existing_receipt.is_file())
    if target_vault.exists() and not is_existing:
        raise SystemExit(
            f"{pid} 共享目录 {target_vault} 已存在但没有建库/发布回执，可能是上次发布中途失败留下的半成品；"
            "请人工确认里面没有需要保留的内容后删除该目录，再重新发布。"
        )
    if is_existing:
        if not _acquire_vault_lock(cfg, target_vault, f"batch_kb release {pid}"):
            raise SystemExit(f"无法获取共享库写锁：{target_vault}")
        shared_rec = json.loads(old_kb_receipt.read_text(encoding="utf-8")) if old_kb_receipt.is_file() else {}
        shared_pub = shared_rec.get("published_at") or ""
        # Same build_id on the share means an earlier release of this very build stopped halfway: finish it.
        same_build = bool(local_build_id) and shared_rec.get("build_id") == local_build_id
        if shared_pub and local_pub_at and shared_pub > local_pub_at and not same_build and not force_merge:
            raise SystemExit(f"{pid} 共享目录版本（{shared_pub}）比本地版本（{local_pub_at}）更新，拒绝覆盖；确认要合并请加 --force-merge。")
        if not (p["run"] / BUILD_DIR).is_dir():
            raise SystemExit(f"{pid} 共享目录已存在旧库且本机 run 目录已删，为防覆盖人工台账，请带 --vault <共享库> 重建后再发布。")

    # Existing vault: same rule as a single-project update — publish_vault.py archives every page it replaces into
    # 05_数据与审核/60_版本归档 and can simply be rerun, so no full copy of the vault is made. The shared package is
    # only touched after the vault publish succeeds, so a failed publish never leaves old pages pointing at new originals.
    # New vault: on any failure the folders this release created are removed again.
    pkg_bak = shared_pkg_root / f".bak_{pid}_{os.getpid()}"
    if not record and pkg_bak.exists():
        safe_rmtree(pkg_bak, shared_pkg_root)
    pkg_existed = target_pkg.is_dir()
    alias_dir = target_pkg / "审计记录" / "按知识库名字"
    aliases_before = {f.name for f in alias_dir.iterdir()} if alias_dir.is_dir() and not record else set()
    created: list[str] = []
    removed_files: list[str] = []
    vault_touched = False
    try:
        if is_existing:
            pub_cmd = [
                sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "publish_vault.py")),
                "--out", str(p["run"]), "--vault", str(target_vault),
            ]
            # publish_vault.py takes the vault lock itself and would see ours as held by another live process.
            _release_vault_lock(cfg, target_vault)
            pub_proc = subprocess.run(pub_cmd, capture_output=True, text=True, encoding="utf-8",
                                      env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
            if pub_proc.returncode != 0:
                raise SystemExit(f"{pid} 合并发布到已有共享库失败（共享初筛包未改动；被替换的旧页面在库内 60_版本归档，"
                                 f"排除问题后重跑 release 即可）：{pub_proc.stderr or pub_proc.stdout}")
            if not _acquire_vault_lock(cfg, target_vault, f"batch_kb release {pid}"):
                raise SystemExit(f"无法重新获取共享库写锁：{target_vault}")
        else:
            tmp_vault = shared_vault_root / f".tmp_{pid}_{os.getpid()}"
            if tmp_vault.exists():
                safe_rmtree(tmp_vault, shared_vault_root)
            shutil.copytree(long_path(vault), long_path(tmp_vault))
            os.replace(tmp_vault, target_vault)
            vault_touched = True
            if not _acquire_vault_lock(cfg, target_vault, f"batch_kb release {pid}"):
                raise SystemExit(f"无法获取共享库写锁：{target_vault}")
        if not record:
            created = _sync_package_new_files(p["package"], target_pkg, None if is_existing else pkg_bak)

            # Relink vault file:// links to shared package (preferring canonical UNC when reachable locally, else relink local then rewrite UNC if needed)
            relink_pkg_arg = canonical_pkg if Path(canonical_pkg).is_dir() else str(target_pkg)
            relink_cmd = [
                sys.executable, str(skill_script(cfg, "compile-enterprise-knowledge", "kb_relink.py")),
                "--vault", str(target_vault), "--package", relink_pkg_arg,
            ]
            rel_proc = subprocess.run(relink_cmd, capture_output=True, text=True, encoding="utf-8",
                                      env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
            if rel_proc.returncode != 0:
                raise SystemExit(f"{pid} 共享库链接修复失败：{rel_proc.stderr or rel_proc.stdout}")

        _update_vault_project_path(cfg, target_vault, to_canonical_path(target_vault, profile))
        sb, sw = _check_vault_links(cfg, target_vault)
        if sb != 0 or sw != 0:
            raise SystemExit(
                f"{pid} 发布到共享目录后仍检测到链接问题（原件断链/缺链 {sb} / Wiki 断链 {sw}），请排查后重试。"
            )

        # If mapped drive was used during relink while canonical UNC differs (e.g. K: -> \\fileserver\kb-share),
        # normalize file:// URI prefix so every teammate can open originals regardless of drive letter.
        if not record and canonical_pkg != relink_pkg_arg:
            scripts_dir = Path(cfg["skills_dir"]) / "compile-enterprise-knowledge" / "scripts"
            if str(scripts_dir) not in sys.path:
                sys.path.insert(0, str(scripts_dir))
            from kb_relink import relink_pages, record_place, keep_receipt  # type: ignore
            pairs = {str(target_pkg): Path(canonical_pkg)}
            changed = relink_pages(target_vault, pairs, False)
            record_place(target_vault, pairs, False)
            keep_receipt(target_vault, changed, False)

        # Withdrawn files leave the shared package only after vault publish + relink + 0 broken links succeed.
        if not record:
            removed_files = _prune_package_removed_files(p["package"], target_pkg, None if is_existing else pkg_bak)

        v_cfg_path = target_vault / "05_数据与审核/70_构建状态/kb-config.json"
        v_cfg = json.loads(v_cfg_path.read_text(encoding="utf-8")) if v_cfg_path.is_file() else {}
        build_mode = "极速版" if v_cfg.get("express_mode") else "完整版"

        rec = {
            "schema": "release-receipt.v1",
            "project_id": pid,
            "batch_id": row.get("批次", ""),
            "company": row["公司名"],
            "owner": row["负责人"],
            "released_at": datetime.now().isoformat(timespec="seconds"),
            "released_by_host": socket.gethostname(),
            "build_id": local_build_id,
            "build_mode": build_mode,
            "shared_vault": str(target_vault),
            "shared_package": str(target_pkg),
            "canonical_package": canonical_pkg,
            "screen_record": record,
            "broken_links": sb,
            "wiki_broken": sw,
            # Files the shared package dropped because the new package no longer holds them.
            "package_files_removed": removed_files,
        }
        r_path = target_vault / RELEASE_RECEIPT_REL
        r_path.parent.mkdir(parents=True, exist_ok=True)
        r_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except BaseException:
        if is_existing:
            log(f"{pid} 发布未完成：已有库按单库更新规则处理（被替换的旧页面在库内 05_数据与审核/60_版本归档，"
                "撤回的原件尚未从共享初筛包删除），排除问题后重跑 release 会从断点补完。")
        else:
            _rollback_release(pid, target_vault, shared_vault_root, vault_touched,
                              target_pkg, pkg_bak, shared_pkg_root, pkg_existed, created, aliases_before,
                              keep_package=record)
        raise
    if not record and pkg_bak.exists():
        safe_rmtree(pkg_bak, shared_pkg_root)

    reg_dir = profile.resolved_registry_dir()
    if reg_dir:
        reg_dir.mkdir(parents=True, exist_ok=True)
        with (reg_dir / "releases.jsonl").open("a", encoding="utf-8", newline="\n") as rfh:
            rfh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    _append_release_record(cfg, rec)

    update_task(work, tasks, pid, 状态="已发布共享", 阶段="已发布共享", 问题类别="", 需人处理="",
                最近说明=f"已发布至 {target_vault}")
    log(f"{pid} 已安全发布到共享目录：{target_vault}")
    return rec


def _cleanup_project(cfg: dict[str, Any], pid: str) -> int:
    """Remove local temporary run/ and _working/ directories for a released project; return bytes freed."""
    p = proj_paths(cfg, pid)
    work = Path(cfg["work_root"])
    freed = 0
    for folder in (p["run"], p["working"]):
        # The project folder (or projects/) itself may be a junction to somewhere outside the workspace.
        _assert_no_links_below(folder, work)
        if _is_link_or_reparse(folder):
            if DRY_RUN:
                raise SystemExit(f"拒绝清理 {folder}：检测到符号链接或目录联接（junction）。")
            safe_rmtree(folder, p["base"], allowed_names={"run", "_working"}, trusted_root=work)
        elif folder.is_dir():
            size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
            if DRY_RUN:
                print(f"[DRY-RUN] 将清理 {folder}（约 {round(size / (1024**2), 1)} MB）")
            else:
                safe_rmtree(folder, p["base"], allowed_names={"run", "_working"}, trusted_root=work)
                freed += size
    return freed


def cmd_release(args: argparse.Namespace, cfg: dict[str, Any], tasks: dict[str, dict[str, str]]) -> int:
    work = Path(cfg["work_root"])
    profile_path = Path(args.storage_profile).resolve() if getattr(args, "storage_profile", "") else Path(cfg["storage_profile"])
    profile: StorageProfile = load_storage_profile(profile_path)
    if not profile.shared_vault_root or not (profile.shared_package_root or profile.project_archive_root):
        raise SystemExit(f"请先在 {profile_path} 填写 shared_vault_root 和 project_archive_root（旧初筛包项目填 shared_package_root）。")

    batch_arg = getattr(args, "batch_id", "")
    allowed_pids = set(selected_pids(tasks, set(), batch_arg, include_skipped=False))
    chosen_pids = set(args.only)
    if chosen_pids and batch_arg:
        outside = sorted(chosen_pids - allowed_pids)
        if outside:
            raise SystemExit(
                f"项目 {', '.join(outside)} 不在当前批次 {batch_arg} 中；如需发布其他批次，请加 --batch <批次号> 或 --batch all。"
            )

    if getattr(args, "from_selection", False) or not chosen_pids:
        sel_csv = _batch_reports_dir(cfg, batch_arg) / PUBLISH_CSV
        if sel_csv.is_file() and not chosen_pids:
            with sel_csv.open(encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    pid_val = (row.get("项目ID") or "").strip()
                    if (row.get("发布") or "").strip() == "是" and pid_val and pid_val in allowed_pids:
                        chosen_pids.add(pid_val)
    if not chosen_pids:
        raise SystemExit("请用 --projects P-001,P-002 指定要发布的项目，或在当前批次的 publish-selection.csv 的「发布」列填「是」。")

    force_merge = bool(getattr(args, "force_merge", False))
    for pid in sorted(chosen_pids):
        _release_one(cfg, tasks, pid, profile, force_merge=force_merge)
    if not DRY_RUN:
        _sync_reports_to_shared(cfg, storage_profile_path=getattr(args, "storage_profile", ""), batch_id=batch_arg)
    return 0


def cmd_cleanup(args: argparse.Namespace, cfg: dict[str, Any], tasks: dict[str, dict[str, str]]) -> int:
    pids = selected_pids(tasks, args.only, getattr(args, "batch_id", ""))
    freed = 0
    for pid in pids:
        if tasks[pid]["状态"] != "已发布共享":
            continue
        freed += _cleanup_project(cfg, pid)
    print(f"清理完成，释放本机空间约 {round(freed / (1024 ** 2), 1)} MB。")
    return 0


def cmd_status(args: argparse.Namespace, cfg: dict[str, Any], tasks: dict[str, dict[str, str]]) -> int:
    work = Path(cfg["work_root"])
    shown = set(selected_pids(tasks, args.only, getattr(args, "batch_id", ""), include_skipped=True))
    for pid in sorted(tasks):
        if pid not in shown:
            continue
        row = tasks[pid]
        if row["状态"] == "已发布共享":
            continue
        st = kb_stage(cfg, pid)["stage"]
        if st == "done":
            state = "已建库(本地)"
        elif st == "not_started":
            state = row["状态"] if row["状态"] in ("需人处理", "失败", "待预估") else ("初筛完成" if package_ok(cfg, pid) else "待初筛")
        elif st == "stage1_plan":
            state = "待审阶段1" if proj_paths(cfg, pid)["card"].is_file() else row["状态"]
        else:
            state = row["状态"] if row["状态"] in ("需人处理", "失败") else "建库中"
        row.update(状态=state, 阶段=STAGE_CN.get(st, st))
    save_tasks(work, tasks)
    counts: dict[str, int] = {}
    for pid in sorted(shown):
        row = tasks[pid]
        key = "跳过" if row["跳过"] == "是" else row["状态"] or "未知"
        counts[key] = counts.get(key, 0) + 1
    batch = getattr(args, "batch_id", "")
    print((f"批次 {batch} " if batch and not args.only else "") + "总览：" + "，".join(f"{k} {v}" for k, v in sorted(counts.items())))
    for pid, row in sorted(tasks.items()):
        if pid in shown and row["状态"] in ("需人处理", "失败"):
            cat = f"[{row['问题类别']}] " if row.get("问题类别") else ""
            print(f"  {pid} {row['公司名']}（{row['状态']}，{row['阶段']}）：{cat}{row['需人处理'] or row['最近说明']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    # batch-kb writes the progress cards itself; compile scripts it starts (directly or via the agent) skip theirs.
    os.environ["KB_PROGRESS_BY"] = "batch-kb"
    global DRY_RUN
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="面向优化师的批量建库调度工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="初始化工作区并导入项目清单")
    p_init.add_argument("--work-root", default="", help="本机工作区路径（默认自动选固定本地盘目录）")
    p_init.add_argument("--raw-root", default="")
    p_init.add_argument("--csv", default="", help="可选：按 CSV 导入任意命名的项目目录")
    p_init.add_argument("--skills-dir", default="")
    p_init.add_argument("--storage-profile", default="")
    p_init.add_argument("--shared-root", default="", help="旧参数：共享盘根目录（配置 01_Obsidian知识库 / 02_初筛包归档 / 03_批量建库记录 旧布局）")
    p_init.add_argument("--vault-root", default="", help="知识库分组目录（可填完整路径或分组短名，不填则从 原始资料 同盘自动推导）")
    p_init.add_argument("--group", default="", help="知识库分组名（如 九组），配合 原始资料 同盘自动拼出 <共享盘>\\知识库\\<分组名>")
    p_init.add_argument("--runs-root", default="", help=f"项目档案目录（不填则优先用同盘 SEO-Runs，否则 {DEFAULT_RUNS_ROOT}）")
    p_init.add_argument("--drive-map", action="append", default=[], help="盘符映射，如 K:=\\\\fileserver\\kb-share（可重复）")
    p_init.add_argument("--claim-root", default="", help="发号机目录（ADR-0004，如 \\\\server\\share\\_发号机）；设了就自动领全公司唯一项目号")
    p_init.add_argument("--progress-root", default="", help="本组进度卡目录（ADR-0004，如 \\\\server\\share\\九组\\_进度）")

    for name, text in (
        ("doctor", "检查本机环境与空间"),
        ("estimate", "开跑前单表预估"),
        ("prep", "一键串联：初筛 + 校验 + 阶段1预检与勾选页"),
        ("screen", "仅跑批量初筛（新布局只跑脚本规则初筛，不调 AI）"),
        ("plan", "仅跑阶段1预检"),
        ("build", "批量建库到本地待发布库"),
        ("report", "生成批量建库报告与发布选择表"),
        ("release", "发布已选达标库到共享目录"),
        ("ship", "release 别名"),
        ("cleanup", "清理已发布项目的临时 run/_working 目录"),
        ("status", "刷新并查看进度总览"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("--work-root", default="", help="本机工作区路径（默认自动选固定本地盘目录）")
        p.add_argument("--projects", default="", help="只处理指定项目，如 P-001,P-002")
        p.add_argument("--batch", default="", help="只处理指定导入批次（默认最近一次 init 的批次；填 all 处理工作区全部项目）")
        p.add_argument("--workers", type=int, default=0, help="并发数（默认 1）")
        p.add_argument("--dry-run", action="store_true", help="演示/预览，不真正改动或调 AI")
        if name in {"prep", "screen"}:
            p.add_argument("--submitted-by", default="", help="提交人姓名（自动写入资料范围确认记录）")
        if name == "build":
            p.add_argument("--approval", default="", help="离线网页导出的 batch-approval.json 路径")
            p.add_argument("--auto-release", action="store_true", help="建库达标后自动发布到共享目录并清理已发布项目的本机临时文件")
            p.add_argument("--storage-profile", default="", help="存储配置文件路径（默认读取工作区 storage-profile.json）")
            p.add_argument("--force-merge", action="store_true", help="自动发布时强制合并更新已有共享库")
        if name in {"release", "ship"}:
            p.add_argument("--storage-profile", default="", help="存储配置文件路径（默认读取工作区 storage-profile.json）")
            p.add_argument("--from-selection", action="store_true", help="从 publish-selection.csv 读取「发布=是」的项目")
            p.add_argument("--force-merge", action="store_true", help="强制合并更新已有共享库")

    args = parser.parse_args(argv)
    args.work_root = args.work_root or str(default_work_root())
    if args.command == "init":
        return cmd_init(args)
    if args.command == "doctor":
        return cmd_doctor(args)

    DRY_RUN = bool(getattr(args, "dry_run", False))
    args.only = {x.strip() for x in re.split(r"[,，;；]+", getattr(args, "projects", "")) if x.strip()}
    work = Path(args.work_root).resolve()
    cfg = load_config(work)
    tasks = load_tasks(work)
    attach_records(cfg, tasks)
    batch_arg = (getattr(args, "batch", "") or "").strip()
    args.batch_id = "" if batch_arg.lower() == "all" else (batch_arg or str(cfg.get("current_batch") or ""))
    if batch_arg and args.batch_id and not any(r.get("批次") == args.batch_id for r in tasks.values()):
        raise SystemExit(f"任务清单里没有批次 {args.batch_id}，请核对批次编号（见任务清单「批次」列）。")

    if args.command == "status":
        return cmd_status(args, cfg, tasks)
    if args.command == "estimate":
        return cmd_estimate(args, cfg, tasks)
    if args.command == "report":
        return cmd_report(args, cfg, tasks)

    with BatchLock(work, args.command):
        if args.command == "prep":
            return cmd_prep(args, cfg, tasks, do_plan=True)
        if args.command == "screen":
            return cmd_prep(args, cfg, tasks, do_plan=False)
        if args.command == "plan":
            return cmd_prep(args, cfg, tasks, do_plan=True)
        if args.command == "build":
            return cmd_build(args, cfg, tasks)
        if args.command in {"release", "ship"}:
            return cmd_release(args, cfg, tasks)
        if args.command == "cleanup":
            return cmd_cleanup(args, cfg, tasks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
