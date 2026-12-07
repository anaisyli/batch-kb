#!/usr/bin/env python3
"""Upfront read-only project scale, complexity, duration, and Token estimator."""

from __future__ import annotations

import csv
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from storage_utils import long_path


DEFAULT_WEIGHTS: dict[str, Any] = {
    "schema": "estimator-weights.v1",
    "calibrated": False,
    "calibration_note": "初始未校准基线（需先由专员自跑 5–8 个项目后回填实测系数）",
    # Time in minutes (min, max)
    "base_minutes": [6.0, 12.0],
    "per_doc_minutes": [0.25, 0.5],
    "per_mail_minutes": [0.35, 0.7],
    "per_ocr_page_minutes": [0.15, 0.3],
    "per_check_page_minutes": [0.45, 0.9],
    # Tokens in thousands (kTokens) (min, max)
    "base_ktokens": [60.0, 140.0],
    "per_doc_ktokens": [3.0, 7.0],
    "per_mail_ktokens": [5.0, 12.0],
    "per_check_page_ktokens": [6.0, 14.0],
    "per_curated_page_ktokens": [25.0, 55.0],
    # Disk multiplier for local work + package + staged vault
    "disk_multiplier": 3.0,
}

EXCLUDED_DIRS = {".git", ".svn", "__pycache__", "seo-knowledge-triage", "seo-knowledge-output", "seo-knowledge-review"}
SYSTEM_FILES = {"thumbs.db", "ehthumbs.db", ".ds_store", "desktop.ini"}
OFFICE_EXTS = {".docx", ".xlsx", ".csv", ".tsv", ".txt", ".md", ".markdown", ".rtf", ".json", ".jsonl", ".yaml", ".yml", ".xml"}
LEGACY_OFFICE_EXTS = {".doc", ".xls", ".ppt"}
MAIL_EXTS = {".eml", ".msg", ".mbox"}
ARCHIVE_EXTS = {".zip", ".rar", ".7z", ".tar", ".gz"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".svg"}
MEDIA_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".mp3", ".wav", ".m4a", ".psd", ".ai", ".eps", ".dwg", ".dxf", ".step", ".stp"}
MAIL_HEAD_FRONTMATTER = re.compile(r"\A---\s*\n(?=(?:.*\n)*?subject:)(?=(?:.*\n)*?date:)", re.I)
MAIL_HEAD_FROM = re.compile(r"(?mi)^[\s*#>]*(from|发件人|发件)[\s*]*[:：]")
MAIL_HEAD_SUBJ = re.compile(r"(?mi)^[\s*#>]*(subject|主题)[\s*]*[:：]")


def load_weights(path: Path | None) -> dict[str, Any]:
    if path and path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {**DEFAULT_WEIGHTS, **data}
    return dict(DEFAULT_WEIGHTS)


def _import_kb_inspectors(skills_dir: Path) -> tuple[Any, Any, Any]:
    scripts_dir = skills_dir / "compile-enterprise-knowledge" / "scripts"
    if scripts_dir.is_dir() and str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    try:
        from kb_next import count_pptx_slides, inspect_pdf_layout, is_drawing_pdf  # type: ignore
        return inspect_pdf_layout, count_pptx_slides, is_drawing_pdf
    except Exception:
        return None, None, None


def _is_system(name: str) -> bool:
    low = name.casefold()
    return low in SYSTEM_FILES or low.startswith(("~$", "._"))


def _looks_like_mail(path: Path, ext: str) -> bool:
    if ext in MAIL_EXTS:
        return True
    if ext not in {".md", ".markdown", ".txt"}:
        return False
    try:
        with open(long_path(path), encoding="utf-8", errors="replace") as fh:
            head = fh.read(1800)
    except OSError:
        return False
    return bool(MAIL_HEAD_FRONTMATTER.search(head) or (MAIL_HEAD_FROM.search(head) and MAIL_HEAD_SUBJ.search(head)))


def estimate_project(
    project_id: str,
    company: str,
    raw_dir: Path,
    website: str = "",
    mode: str = "极速版",
    skills_dir: Path | None = None,
    weights: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read-only scan of raw materials to estimate pages, complexity, duration, and Tokens."""
    w = weights or DEFAULT_WEIGHTS
    if not raw_dir.is_dir():
        return {
            "project_id": project_id,
            "company": company,
            "raw_dir": str(raw_dir),
            "exists": False,
            "error": f"原始资料文件夹不存在：{raw_dir}",
            "tier": "无法评估",
            "recommended_mode": mode or "极速版",
        }

    inspect_pdf, count_pptx, is_drawing = (
        _import_kb_inspectors(skills_dir) if skills_dir else (None, None, None)
    )

    counts = {
        "total_files": 0,
        "total_bytes": 0,
        "office_docs": 0,
        "legacy_office": 0,
        "pdf_files": 0,
        "pptx_files": 0,
        "drawing_pdfs": 0,
        "mail_files": 0,
        "archives": 0,
        "images": 0,
        "videos_audio": 0,
        "large_50mb": 0,
        "mineru_pages": 0,
        "reducto_pages": 0,
        "unknown_page_files": 0,
    }

    for cur, dirnames, filenames in os.walk(long_path(raw_dir), followlinks=False):
        cur_p = Path(cur.removeprefix("\\\\?\\UNC\\") if cur.startswith("\\\\?\\UNC\\") else cur.removeprefix("\\\\?\\"))
        if cur.startswith("\\\\?\\UNC\\"):
            cur_p = Path("\\\\" + cur.removeprefix("\\\\?\\UNC\\"))
        dirnames[:] = sorted(
            d for d in dirnames
            if d.casefold() not in EXCLUDED_DIRS and not _is_system(d) and not os.path.islink(long_path(cur_p / d))
        )
        for fname in sorted(filenames):
            if _is_system(fname):
                continue
            fpath = cur_p / fname
            if os.path.islink(long_path(fpath)):
                continue
            try:
                size = os.stat(long_path(fpath)).st_size
            except OSError:
                continue
            counts["total_files"] += 1
            counts["total_bytes"] += size
            if size >= 50 * 1024 * 1024:
                counts["large_50mb"] += 1

            ext = fpath.suffix.casefold()
            rel = fpath.relative_to(raw_dir).as_posix() if raw_dir in fpath.parents or fpath.parent == raw_dir else fname
            if ext == ".pdf":
                counts["pdf_files"] += 1
                layout = inspect_pdf(fpath) if inspect_pdf else {"pages": None, "landscape_ratio": 0.0, "visual_ratio": 0.0}
                pages = layout.get("pages")
                if is_drawing and is_drawing(rel, "", pages, {}):
                    counts["drawing_pdfs"] += 1
                elif pages is None:
                    counts["unknown_page_files"] += 1
                elif layout.get("landscape_ratio", 0.0) >= 0.4 or layout.get("visual_ratio", 0.0) >= 0.45 or re.search(r"画册|手册|catalog|brochure", rel, re.I):
                    counts["reducto_pages"] += int(pages)
                else:
                    counts["mineru_pages"] += int(pages)
            elif ext == ".pptx":
                counts["pptx_files"] += 1
                slides = count_pptx(fpath) if count_pptx else None
                if slides is None:
                    counts["unknown_page_files"] += 1
                else:
                    counts["reducto_pages"] += int(slides)
            elif ext in LEGACY_OFFICE_EXTS:
                counts["legacy_office"] += 1
                if ext == ".ppt":
                    counts["unknown_page_files"] += 1
            elif _looks_like_mail(fpath, ext):
                counts["mail_files"] += 1
            elif ext in OFFICE_EXTS:
                counts["office_docs"] += 1
            elif ext in ARCHIVE_EXTS:
                counts["archives"] += 1
            elif ext in IMAGE_EXTS:
                counts["images"] += 1
            elif ext in MEDIA_EXTS:
                counts["videos_audio"] += 1

    total_pages = counts["mineru_pages"] + counts["reducto_pages"]
    doc_like = counts["office_docs"] + counts["legacy_office"] + counts["pdf_files"] + counts["pptx_files"]

    # Complexity tier
    if doc_like > 150 or total_pages > 300 or counts["mail_files"] > 200:
        tier = "超厚"
    elif doc_like > 50 or total_pages > 120 or counts["mail_files"] > 50:
        tier = "大"
    elif doc_like > 15 or total_pages > 30:
        tier = "中"
    else:
        tier = "小"

    # Estimate duration & Tokens for both 极速版 (skips page-check and the Stage 4 webpages) and 完整版
    check_pages_full = round(counts["reducto_pages"] * 0.65 + counts["mineru_pages"] * 0.35)
    curated_topics = max(3, min(18, 3 + doc_like // 8))

    def calc(express: bool) -> tuple[tuple[int, int], tuple[int, int]]:
        chk = 0 if express else check_pages_full
        t_min = (
            w["base_minutes"][0]
            + doc_like * w["per_doc_minutes"][0]
            + counts["mail_files"] * w["per_mail_minutes"][0]
            + total_pages * w["per_ocr_page_minutes"][0]
            + chk * w["per_check_page_minutes"][0]
        )
        t_max = (
            w["base_minutes"][1]
            + doc_like * w["per_doc_minutes"][1]
            + counts["mail_files"] * w["per_mail_minutes"][1]
            + total_pages * w["per_ocr_page_minutes"][1]
            + chk * w["per_check_page_minutes"][1]
        )
        k_min = (
            w["base_ktokens"][0]
            + doc_like * w["per_doc_ktokens"][0]
            + counts["mail_files"] * w["per_mail_ktokens"][0]
            + chk * w["per_check_page_ktokens"][0]
            + curated_topics * w["per_curated_page_ktokens"][0]
        )
        k_max = (
            w["base_ktokens"][1]
            + doc_like * w["per_doc_ktokens"][1]
            + counts["mail_files"] * w["per_mail_ktokens"][1]
            + chk * w["per_check_page_ktokens"][1]
            + curated_topics * w["per_curated_page_ktokens"][1]
        )
        return (max(5, round(t_min)), max(10, round(t_max))), (max(50, round(k_min)), max(100, round(k_max)))

    exp_time, exp_tok = calc(True)
    full_time, full_tok = calc(False)

    notes: list[str] = []
    if counts["archives"]:
        notes.append(f"含 {counts['archives']} 个压缩包（需确认是否先解压）")
    if counts["unknown_page_files"]:
        notes.append(f"{counts['unknown_page_files']} 份旧版/异常文件页数待定")
    if counts["large_50mb"]:
        notes.append(f"{counts['large_50mb']} 个超过 50MB 大文件")
    if not website and counts["reducto_pages"] > 0:
        notes.append("无官网，主要依赖画册/PPT提取")
    if tier == "超厚":
        notes.append("建议优先极速版或拆分批次")

    size_mb = round(counts["total_bytes"] / (1024 ** 2), 1)
    peak_disk_gb = round((counts["total_bytes"] * float(w.get("disk_multiplier", 3.0))) / (1024 ** 3), 2)
    selected_mode = mode or "极速版"
    use_express = selected_mode != "完整版"
    sel_time = exp_time if use_express else full_time
    sel_tok = exp_tok if use_express else full_tok

    return {
        "project_id": project_id,
        "company": company,
        "raw_dir": str(raw_dir),
        "website": website or "无",
        "exists": True,
        "tier": tier,
        "recommended_mode": "极速版" if selected_mode != "完整版" else "完整版",
        "size_mb": size_mb,
        "peak_disk_gb": peak_disk_gb,
        **counts,
        "express_minutes": list(exp_time),
        "express_ktokens": list(exp_tok),
        "full_minutes": list(full_time),
        "full_ktokens": list(full_tok),
        "selected_minutes": list(sel_time),
        "selected_ktokens": list(sel_tok),
        "notes": "；".join(notes) if notes else "常规资料，可直接开跑",
    }


def render_estimate_reports(work_root: Path, results: list[dict[str, Any]], disk_info: dict[str, Any], weights: dict[str, Any]) -> tuple[Path, Path, Path]:
    """Write single plain-Chinese estimation table (MD, CSV, JSON) that non-technical staff read in 10 seconds."""
    reports = work_root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    md_path = reports / "01_建库预估总表.md"
    csv_path = reports / "01_建库预估总表.csv"
    json_path = reports / "01_建库预估总表.json"

    valid = [r for r in results if r.get("exists")]
    tot_mineru = sum(r.get("mineru_pages", 0) for r in valid)
    tot_reducto = sum(r.get("reducto_pages", 0) for r in valid)
    tot_disk_gb = round(sum(r.get("peak_disk_gb", 0.0) for r in valid), 1)
    tot_tmin = sum(r["selected_minutes"][0] for r in valid)
    tot_tmax = sum(r["selected_minutes"][1] for r in valid)
    tot_kmin = sum(r["selected_ktokens"][0] for r in valid)
    tot_kmax = sum(r["selected_ktokens"][1] for r in valid)

    cal_note = "已按公司实测校准" if weights.get("calibrated") else "当前为参考基线（将随试点实测自动校准）"
    lines = [
        f"# 建库开跑前预估总表（{datetime.now():%Y-%m-%d %H:%M}）",
        "",
        f"- 评估项目数：**{len(results)}** 个（可用 {len(valid)} 个）；估算依据：{cal_note}",
        f"- 预计总页数：免费 MinerU **{tot_mineru}** 页；付费/复杂画册与 PPT（Reducto，确认时可改免费）**{tot_reducto}** 页",
        f"- 预计总用时（单机串行）：约 **{round(tot_tmin / 60, 1)}–{round(tot_tmax / 60, 1)} 小时**；预计总 Token：约 **{tot_kmin:,}k–{tot_kmax:,}k**",
        f"- 本机当前可用空间：**{disk_info['free_gb']} GB**；预计本批建库过程峰值占用约 **{tot_disk_gb} GB**"
        + ("（⚠ 空间偏紧，建议分批跑并及时清理已上传项目的临时目录）" if disk_info.get("low_space") else "（空间充足）"),
        "",
        "> 极速版说明：照常提取全部文档、官网、**厚画册与 PPT**，并一起捞回可用 D 类资料，整理成正式知识页和速查卡，照常自动消化待办；仅跳过最耗时的逐页看图挑错和双确认网页（以后可随时一键补全）。写文章时写具体，但用到的型号、参数交付前要对照原图核对。",
        "",
        "| 项目 | 资料总量 | 主要构成（文档/PDF/PPT/邮件/图视） | 免费页 / 画册PPT页 | 复杂度 | 建议模式 | 预计用时 | 预计 Token | 特别提醒 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    csv_rows: list[dict[str, Any]] = []
    for r in results:
        if not r.get("exists"):
            lines.append(f"| {r['project_id']} {r['company']} | 缺失 | - | - | 无法评估 | 跳过 | - | - | {r.get('error', '')} |")
            continue
        comp = (
            f"文档{r['office_docs'] + r['legacy_office']} / PDF{r['pdf_files']} / "
            f"PPT{r['pptx_files']} / 邮件{r['mail_files']} / 图视{r['images'] + r['videos_audio']}"
        )
        pages_col = f"免费 {r['mineru_pages']} / 复杂 {r['reducto_pages']}"
        time_col = f"{r['selected_minutes'][0]}–{r['selected_minutes'][1]} 分钟"
        tok_col = f"{r['selected_ktokens'][0]}k–{r['selected_ktokens'][1]}k"
        lines.append(
            f"| {r['project_id']} {r['company']} | {r['total_files']} 份（{r['size_mb']} MB） | {comp} | "
            f"{pages_col} | {r['tier']} | {r['recommended_mode']} | {time_col} | {tok_col} | {r['notes']} |"
        )
        csv_rows.append({
            "项目ID": r["project_id"],
            "公司名": r["company"],
            "文件数": r["total_files"],
            "体积MB": r["size_mb"],
            "文档数": r["office_docs"] + r["legacy_office"],
            "PDF数": r["pdf_files"],
            "PPT数": r["pptx_files"],
            "邮件数": r["mail_files"],
            "图视数": r["images"] + r["videos_audio"],
            "压缩包": r["archives"],
            "MinerU页": r["mineru_pages"],
            "Reducto页": r["reducto_pages"],
            "复杂度": r["tier"],
            "建议模式": r["recommended_mode"],
            "预计用时": time_col,
            "预计Token": tok_col,
            "预计峰值GB": r["peak_disk_gb"],
            "特别提醒": r["notes"],
        })

    lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    if csv_rows:
        with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(csv_rows[0]))
            writer.writeheader()
            writer.writerows(csv_rows)
    else:
        csv_path.write_text("", encoding="utf-8-sig")
    json_path.write_text(
        json.dumps(
            {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"), "disk": disk_info,
             "weights_calibrated": bool(weights.get("calibrated")), "projects": results},
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    return md_path, csv_path, json_path
