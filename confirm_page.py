#!/usr/bin/env python3
"""Group D-class undecided items and build a standalone single-file offline HTML confirmation page."""

from __future__ import annotations

import html
import json
import random
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any


ARCHIVE_EXTS = {".zip", ".rar", ".7z", ".tar", ".gz"}
MEDIA_EXTS = {
    ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".svg",
    ".mp4", ".mov", ".avi", ".mkv", ".mp3", ".wav", ".m4a",
    ".psd", ".ai", ".eps", ".dwg", ".dxf", ".step", ".stp",
}
SYSTEM_NAMES = {"thumbs.db", "ehthumbs.db", ".ds_store", "desktop.ini"}
E_REASON_CN = {
    "system_file": "系统文件", "temp_file": "临时文件", "empty_file": "空文件", "program_file": "程序文件",
    "program_archive": "程序/开发包压缩包", "empty_archive": "空压缩包", "archive_already_extracted": "已解压过的压缩包",
    "duplicate_archive": "重复压缩包", "duplicate_in_source": "与原件重复", "unpacked_archive": "已解压的压缩包本体",
    "embedded_package_archive": "打包的旧初筛包（已并入）", "placeholder": "空壳/占位文档",
    "source_missing": "原件已不在", "competitor": "竞品资料", "seo_ops": "SEO 运营资料", "internal_ops": "内部运营资料",
    "order_finance": "订单/财务单据", "quotation": "报价单",
    "shipping_logistics": "物流/订舱/报关单据", "rfq_quote": "询价/核价/费用单",
    "batch_qc_or_ops": "单批次质检/MTC/问卷", "order_finance_strict": "订单/发票/财务单据",
    "duplicate_variant": "同名重复副本",
}

_W = r"(?<![A-Za-z0-9])"
_WE = r"(?![A-Za-z0-9])"
_DOC_B1_CATS: list[tuple[str, str, re.Pattern[str]]] = [
    ("shipping_logistics", "物流/订舱/报关/装箱单据", re.compile(
        rf"shipping|shipment|booking|bookin{_WE}|{_W}vgm{_WE}|{_W}ens(?:\s*信息|信息)|{_W}b/?l{_WE}|bill[ _-]?of[ _-]?lading|"
        rf"packing[ _-]?list|{_W}ci\s*\+\s*pl{_WE}|{_W}pl\s*\+\s*co{_WE}|certificate[ _-]?of[ _-]?origin|fumigation|"
        rf"container|{_W}[124]\s*x\s*(?:20|40)\s*'?\s*[a-z]{{0,3}}{_WE}|{_W}(?:20|40)'?\s*(?:gp|hq|hc|ft){_WE}|"
        rf"{_W}awb{_WE}|waybill|customs|freight|cargo|manifest|tracking|delivery[ _-]?note|dispatch|palett|"
        r"箱信息|装箱|箱单|提单|订舱|报关|出货|发货|拖车|货代|清关|海运|空运|熏蒸|放单|电放|保函|进仓|托书|自拉自报|唛头|托盘",
        re.I,
    )),
    ("rfq_quote", "询价/报价/费用单据", re.compile(
        rf"{_W}rfq{_WE}|inquiry|enquiry|quot(?:e|ation)|{_W}price(?:[ _-]?list|s)?{_WE}|pricing|tooling[ _-]?cost|"
        r"报价|询价|核价|价格表|价目表|费用单|总费用|无费用证明|费用",
        re.I,
    )),
    ("batch_qc_or_ops", "单批次质检/MTC/供应商问卷", re.compile(
        rf"{_W}mtc{_WE}|inspection[ _-]?report|检验报告|质检报告|supplier[ _-]?qa[ _-]?question|供应商调查|问卷",
        re.I,
    )),
    ("order_finance", "订单/发票/合同/财务单据", re.compile(
        rf"(?-i:{_W}(?:PI|PO){_WE})|purchase[ _-]?order|sales[ _-]?order|{_W}order{_WE}|"
        rf"proforma|invoice|contract|payment|remittance|receipt|bank[ _-]?detail|swift|{_W}soa{_WE}|"
        r"账单|发票|形式发票|订单|合同|付款|水单|回单|对账|退税|结汇|结算|保费|реквизиты",
        re.I,
    )),
]
_DOC_B2_CATS: list[tuple[str, str, re.Pattern[str]]] = [
    ("drawing", "工程图纸/尺寸图", re.compile(
        rf"drawing|{_W}(?:drw|dwg|cad|2d|3d){_WE}|blueprint|dimension|图纸|工程图|零件图|尺寸图|效果图", re.I
    )),
    ("spec_catalog_guide", "规格书/样册/手册/指南", re.compile(
        rf"spec(?:ification)?|datasheet|data[ _-]?sheet|catalog(?:ue)?|brochure|manual|handbook|"
        rf"{_W}guide(?:line)?{_WE}|technical|规格书|技术规范|样册|画册|产品目录|手册|指南|产品介绍|参数表",
        re.I,
    )),
    ("standard_cert", "行业标准/明确资质证书", re.compile(
        rf"{_W}din\s*\d{{2,5}}{_WE}|{_W}iso\s*\d{{2,5}}{_WE}|{_W}asme{_WE}|{_W}ansi{_WE}|{_W}astm{_WE}|{_W}bs\s*\d{{2,5}}{_WE}|"
        rf"{_W}gb/?t?\s*\d{{2,5}}{_WE}|{_W}jis{_WE}|{_W}en\s*\d{{3,5}}{_WE}|{_W}cbam{_WE}|{_W}rohs{_WE}|{_W}reach{_WE}|{_W}efda{_WE}|"
        r"iso\s*9001|iso\s*14001|iatf\s*16949|ce\s*认证|资质证书|检测证书|行业标准",
        re.I,
    )),
]
_UNCLEAR_STEM_RE = re.compile(r"^(?:fax|skan|scan|img|doc|skm)?[\d_\-\s]+$", re.I)
_BUCKET_META = {
    "B4": ("需人/客户确认", 0),
    "B3": ("文件名看不出·AI读首页分流", 1),
    "B2": ("规则建议捞回", 2),
    "B1": ("规则建议不用", 3),
}
_DEC_LABEL = {"keep": "建议捞回入库", "drop": "建议丢弃不用", "ask_client": "建议问客户"}


def _norm_dup_title(name: str) -> str:
    p = Path(name)
    s = p.stem.replace("\xa0", " ").replace("&nbsp;", " ")
    s = re.sub(r"^copy\s+of\s+", "", s, flags=re.I)
    s = re.sub(r"(?:\s*\(\d{1,2}\)|_[1-9]|\s*-\s*copy(?:\s*\d+)?|\s*副本\d*)$", "", s.strip(), flags=re.I)
    return f"{re.sub(r'\s+', ' ', s).strip().casefold()}{p.suffix.casefold()}"


def _is_dup_variant_title(name: str) -> bool:
    stem = Path(name).stem.strip()
    return bool(
        "\xa0" in name
        or "&nbsp;" in name.casefold()
        or re.match(r"^copy\s+of\s+", stem, re.I)
        or re.search(r"(?:\(\d{1,2}\)|_[1-9]|-\s*copy(?:\s*\d+)?|副本\d*)$", stem, re.I)
    )


def _classify_doc_bucket(
    item: dict[str, Any],
    dec: str,
    reason: str,
    *,
    is_dup: bool = False,
) -> tuple[str, str, str, str, str]:
    """Return (bucket, cat_key, cat_label, effective_decision, effective_reason) for a document item."""
    name = item.get("name") or item.get("item_id", "")
    explicit_bucket = str(item.get("screen_bucket") or "").upper()
    reason_code = str(item.get("screen_reason") or item.get("reason_code") or "")
    if dec == "ask_client" or explicit_bucket == "B4":
        return "B4", "ask_client", "需人工/客户确认", "ask_client", reason
    if is_dup or reason_code in {"duplicate_variant", "duplicate_in_source"}:
        return "B1", "duplicate_variant", "同名重复副本", "drop", "同名或内容重复副本，建议直接不用"
    for cat_key, cat_label, pat in _DOC_B1_CATS:
        if reason_code == cat_key or pat.search(name):
            return "B1", cat_key, cat_label, "drop", f"命中排除类目（{cat_label}），建议不用"
    for cat_key, cat_label, pat in _DOC_B2_CATS:
        if reason_code == cat_key or pat.search(name):
            if dec == "drop" and not ("邮箱附件" in reason or "旧初筛包" in reason):
                return "B1", "obsolete_or_drop", "旧版/疑似无用文档", "drop", reason
            return "B2", cat_key, cat_label, "keep", f"命中保留类目（{cat_label}），建议捞回进素材"
    if explicit_bucket == "B3" or reason_code == "unclear_filename" or (
        len(Path(name).stem.strip()) >= 4 and _UNCLEAR_STEM_RE.match(Path(name).stem.strip())
    ):
        ai_tag = "AI 读首页后判定" if ("AI" in reason or "首页" in reason) else "文件名看不出用途（待 AI 读首页）"
        return "B3", f"unclear_{dec}", ai_tag, dec, reason or "文件名看不出用途，需读首页后分流"
    if explicit_bucket == "B1" or dec == "drop":
        if "邮箱附件" in reason or "旧初筛包" in reason:
            return "B3", "mail_unclear_drop", "旧邮箱附件（文件名看不出用途）", "drop", reason
        return "B1", "other_drop", "其他建议不用文档", "drop", reason
    return "B2", "other_keep", "常规待捞回文档", dec, reason


E_NOISE_CODES = {
    "system_file", "temp_file", "empty_file", "program_file", "program_archive",
    "empty_archive", "archive_already_extracted", "duplicate_archive",
    "duplicate_in_source", "unpacked_archive", "embedded_package_archive",
}


def _resolve_e_file(roots: dict[str, str], row: dict[str, str]) -> tuple[str, str]:
    """Return (file_path, file_uri) for a top-level E-class row when its root is known."""
    if (row.get("所属压缩包") or "").strip():
        return "", ""
    rid = (row.get("根目录") or "").strip()
    rel = (row.get("相对位置") or "").strip()
    base = roots.get(rid) or ""
    if not base or not rel:
        return "", ""
    try:
        fp = Path(base) / Path(rel)
        return str(fp), fp.as_uri()
    except Exception:
        return "", ""


def screen_summary(record: Path) -> dict[str, Any] | None:
    """A/D/E counts, top E reasons, E-class file list, media/OCR breakdown, CUS count, and links."""
    import csv
    from collections import Counter

    csv_path = record / "初筛清单.csv"
    if not csv_path.is_file():
        return None
    roots: dict[str, str] = {}
    settings_path = record / "初筛设置.json"
    if settings_path.is_file():
        try:
            raw_roots = (json.loads(settings_path.read_text(encoding="utf-8")) or {}).get("roots") or {}
            if isinstance(raw_roots, dict):
                roots = {str(k): str(v) for k, v in raw_roots.items() if v}
        except Exception:
            roots = {}
    counts = {"A": 0, "D": 0, "E": 0}
    reasons: Counter[str] = Counter()
    e_biz: list[dict[str, str]] = []
    e_noise: list[dict[str, str]] = []
    e_biz_total = 0
    e_noise_total = 0
    plain_media = 0
    ocr_images = 0
    with csv_path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            cls = (row.get("类别") or "").strip()
            code = (row.get("原因代码") or "").strip()
            if cls in counts:
                counts[cls] += 1
            if cls == "E":
                label = E_REASON_CN.get(code, code or "未写原因")
                reasons[label] += 1
                is_noise = code in E_NOISE_CODES
                if is_noise:
                    e_noise_total += 1
                    bucket, cap = e_noise, 15
                else:
                    e_biz_total += 1
                    bucket, cap = e_biz, 50
                if len(bucket) < cap:
                    fpath, furi = _resolve_e_file(roots, row)
                    rel = (row.get("相对位置") or row.get("文件名") or "").strip()
                    bucket.append({
                        "name": (row.get("文件名") or Path(rel).name).strip(),
                        "relpath": rel,
                        "reason": label,
                        "note": (row.get("说明") or "").strip(),
                        "file_path": fpath,
                        "file_uri": furi,
                    })
            elif cls == "A":
                kind = (row.get("类型") or "").strip()
                if kind == "image" and (row.get("识别文字") or "").strip() == "是":
                    ocr_images += 1
                elif kind in {"image", "video", "audio"}:
                    plain_media += 1
    ask_path = record / "审计记录" / "ask_client.json"
    ask_count = 0
    if ask_path.is_file():
        try:
            ask_data = json.loads(ask_path.read_text(encoding="utf-8"))
            if isinstance(ask_data, dict):
                ask_count = len(ask_data)
        except Exception:
            ask_count = 0
    note = record / "初筛说明.md"
    return {
        **counts,
        "top_e": reasons.most_common(3),
        "e_biz": e_biz,
        "e_biz_total": e_biz_total,
        "e_noise": e_noise,
        "e_noise_total": e_noise_total,
        "plain_media": plain_media,
        "ocr_images": ocr_images,
        "ask_client_count": ask_count,
        "note_uri": note.as_uri() if note.is_file() else "",
        "csv_uri": csv_path.as_uri(),
        "csv_path": str(csv_path),
    }


def _is_system(name: str) -> bool:
    low = name.casefold()
    return low in SYSTEM_NAMES or low.startswith(("~$", "._"))


def _default_for_doc(item: dict[str, Any], suggested: dict[str, dict[str, str]] | None) -> tuple[str, str]:
    iid = item["item_id"]
    if suggested and iid in suggested:
        dec = suggested[iid].get("decision") or "keep"
        reason = suggested[iid].get("reason") or item.get("ask_client_hint") or item.get("screening") or item.get("hint") or ""
        return dec, reason
    if item.get("ask_client_hint"):
        return "ask_client", item["ask_client_hint"]
    hint_text = f"{item.get('name', '')} {item.get('screening', '')} {item.get('hint', '')}"
    if item.get("recommended_method") == "asset":
        return "keep", "图纸/素材 PDF，捞回直接存入 90_素材"
    if re.search(r"旧初筛包\s*D-待定邮箱附件|批量模式不自动捞回", hint_text):
        return "drop", item.get("screening") or "旧初筛包邮箱附件，建议按桶分流"
    if re.search(r"客户|标志|logo|第三方|授权|归属不清|转载|科普|未署名|来源不确定|external_article|unsigned_draft|unverified_source", hint_text, re.I):
        return "ask_client", item.get("screening") or "需客户确认归属或公开使用范围"
    if re.search(r"旧版|过期|临时|草稿|无关|丢弃|drop", hint_text, re.I):
        return "drop", item.get("screening") or "疑似旧版或无用文件，建议丢弃"
    return "keep", item.get("screening") or "建议捞回并随本批一起建库"


def _item_ref(x: dict[str, Any], folder_override: str | None = None) -> dict[str, str]:
    return {
        "item_id": x["item_id"],
        "name": x["name"],
        "folder": folder_override if folder_override is not None else x.get("folder", ""),
        "file_path": x.get("file_path") or "",
        "file_uri": x.get("file_uri") or "",
    }


def group_d_items(
    d_undecided: list[dict[str, Any]],
    existing_decisions: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Collapse noisy D-class lists into clean review groups before rendering HTML or tables."""
    if not d_undecided:
        return []

    sys_items: list[dict[str, Any]] = []
    archive_items: list[dict[str, Any]] = []
    media_by_folder: dict[str, list[dict[str, Any]]] = {}
    doc_items: list[dict[str, Any]] = []

    for item in d_undecided:
        name = item.get("name") or item.get("item_id", "")
        suffix = (item.get("suffix") or Path(name).suffix).casefold()
        folder = item.get("folder") or "."
        if _is_system(name):
            sys_items.append(item)
        elif item.get("kind") == "archive" or suffix in ARCHIVE_EXTS:
            archive_items.append(item)
        elif suffix in MEDIA_EXTS or item.get("recommended_method") == "asset":
            media_by_folder.setdefault(folder, []).append(item)
        else:
            doc_items.append(item)

    def split(items: list[dict[str, Any]], default: str) -> list[dict[str, Any]]:
        """Items already judged differently from the group default stay on their own line with that judgement."""
        keep = []
        for item in items:
            judged = (existing_decisions or {}).get(item["item_id"], {}).get("decision")
            if judged and judged != default:
                doc_items.append(item)
            else:
                keep.append(item)
        return keep

    sys_items = split(sys_items, "drop")
    archive_items = split(archive_items, "drop")
    groups: list[dict[str, Any]] = []
    if sys_items:
        groups.append({
            "group_id": "grp-system",
            "group_kind": "system",
            "bucket": "B1",
            "bucket_label": _BUCKET_META["B1"][0],
            "risk_rank": 4,
            "title": f"系统/Office 临时文件（共 {len(sys_items)} 个）",
            "folder": "多目录",
            "pages": 0,
            "recommended_method": "-",
            "default_decision": "drop",
            "default_reason": "系统或 Office 临时文件，建议直接丢弃",
            "items": [_item_ref(x) for x in sys_items],
        })

    if archive_items:
        groups.append({
            "group_id": "grp-archives",
            "group_kind": "archive",
            "bucket": "B1",
            "bucket_label": _BUCKET_META["B1"][0],
            "risk_rank": 4,
            "title": f"未解压压缩包（共 {len(archive_items)} 个）",
            "folder": "多目录",
            "pages": 0,
            "recommended_method": "-",
            "default_decision": "drop",
            "default_reason": "压缩包未自动展开；不需要解压补筛则丢弃",
            "items": [_item_ref(x) for x in archive_items],
        })

    for folder, items in sorted(media_by_folder.items()):
        if len(items) >= 3:
            joined = " ".join(f"{x.get('name', '')} {x.get('screening', '')}" for x in items)
            def_dec = "ask_client" if re.search(r"客户|logo|门店|人物|第三方", joined, re.I) else "keep"
            def_reason = "需确认是否可公开使用" if def_dec == "ask_client" else "同目录产品/图纸素材，整组捞回"
            items = split(items, def_dec)
            if not items:
                continue
            b_code = "B4" if def_dec == "ask_client" else "B2"
            groups.append({
                "group_id": f"grp-media-{len(groups) + 1}",
                "group_kind": "media_folder",
                "bucket": b_code,
                "bucket_label": _BUCKET_META[b_code][0],
                "risk_rank": _BUCKET_META[b_code][1],
                "title": f"文件夹「{folder}」内图片/视频/图纸（共 {len(items)} 份）",
                "folder": folder,
                "pages": 0,
                "recommended_method": "素材直存",
                "default_decision": def_dec,
                "default_reason": def_reason,
                "items": [_item_ref(x, folder) for x in items],
            })
        else:
            doc_items.extend(items)

    # Detect normalized duplicate variants among doc_items (when >=2 docs share normalized title)
    norm_map: dict[str, list[int]] = defaultdict(list)
    for idx, item in enumerate(doc_items):
        norm_map[_norm_dup_title(item.get("name") or item.get("item_id", ""))].append(idx)
    dup_idxs: set[int] = set()
    for idxs in norm_map.values():
        if len(idxs) > 1:
            ordered = sorted(
                idxs,
                key=lambda i: (
                    _is_dup_variant_title(doc_items[i].get("name") or ""),
                    len(doc_items[i].get("name") or ""),
                    doc_items[i].get("item_id") or "",
                ),
            )
            dup_idxs.update(ordered[1:])

    # Bucket documents by (bucket, effective_decision, cat_key); keep B4 & individually overridden items standalone.
    bucket_pools: dict[tuple[str, str, str], list[tuple[dict[str, Any], str, str, str]]] = defaultdict(list)
    standalone_docs: list[tuple[dict[str, Any], str, str, str]] = []
    for idx, item in enumerate(doc_items):
        base_dec, base_reason = _default_for_doc(item, existing_decisions)
        explicit_judge = (existing_decisions or {}).get(item["item_id"])
        bucket, cat_key, cat_label, eff_dec, eff_reason = _classify_doc_bucket(
            item, base_dec, base_reason, is_dup=(idx in dup_idxs)
        )
        # Keep existing explicit judge decision if it differs from bucket default
        if explicit_judge and explicit_judge.get("decision") and explicit_judge["decision"] != eff_dec:
            standalone_docs.append((item, bucket, explicit_judge["decision"], base_reason))
        elif bucket == "B4":
            standalone_docs.append((item, bucket, eff_dec, eff_reason))
        else:
            bucket_pools[(bucket, eff_dec, cat_key)].append((item, cat_label, eff_dec, eff_reason))

    for item, bucket, dec, reason in standalone_docs:
        b_label, r_rank = _BUCKET_META.get(bucket, ("待确认", 1))
        groups.append({
            "group_id": f"doc-{item['item_id']}",
            "group_kind": "document",
            "bucket": bucket,
            "bucket_label": b_label,
            "risk_rank": r_rank,
            "title": item["name"],
            "folder": item.get("folder") or ".",
            "pages": item.get("pages") or 0,
            "recommended_method": item.get("recommended_method") or "local",
            "default_decision": dec,
            "default_reason": reason,
            "items": [_item_ref(item)],
        })

    for (bucket, eff_dec, cat_key), entries in sorted(bucket_pools.items()):
        b_label, r_rank = _BUCKET_META.get(bucket, ("待确认", 2))
        if len(entries) == 1:
            item, _cat_label, dec, reason = entries[0]
            groups.append({
                "group_id": f"doc-{item['item_id']}",
                "group_kind": "document",
                "bucket": bucket,
                "bucket_label": b_label,
                "risk_rank": r_rank,
                "title": item["name"],
                "folder": item.get("folder") or ".",
                "pages": item.get("pages") or 0,
                "recommended_method": item.get("recommended_method") or "local",
                "default_decision": dec,
                "default_reason": reason,
                "items": [_item_ref(item)],
            })
            continue

        cat_label = entries[0][1]
        rep_reason = entries[0][3]
        raw_items = [e[0] for e in entries]
        folders = {it.get("folder") or "." for it in raw_items}
        folder_label = next(iter(folders)) if len(folders) == 1 else f"多目录（{len(folders)} 处）"
        total_pages = sum(int(it.get("pages") or 0) for it in raw_items)
        methods = {it.get("recommended_method") or "local" for it in raw_items}
        rec_method = next(iter(methods)) if len(methods) == 1 else "mixed"
        item_refs = [_item_ref(it) for it in raw_items]
        # Deterministic spot-check sample (up to 5 items) for quick verification of grouped/AI decisions
        spot_checks: list[dict[str, str]] = []
        if len(item_refs) >= 3:
            rng = random.Random(f"{bucket}:{eff_dec}:{cat_key}:{len(item_refs)}")
            spot_checks = rng.sample(item_refs, min(5, len(item_refs)))
        dec_cn = _DEC_LABEL.get(eff_dec, eff_dec)
        groups.append({
            "group_id": f"grp-{bucket.lower()}-{cat_key}-{eff_dec}",
            "group_kind": "doc_bucket",
            "bucket": bucket,
            "bucket_label": b_label,
            "risk_rank": r_rank,
            "title": f"{cat_label}（共 {len(raw_items)} 份 → {dec_cn}）",
            "folder": folder_label,
            "pages": total_pages,
            "recommended_method": rec_method,
            "default_decision": eff_dec,
            "default_reason": rep_reason,
            "spot_checks": spot_checks,
            "items": item_refs,
        })

    groups.sort(key=lambda g: (int(g.get("risk_rank", 2)), -len(g.get("items") or []), g.get("title") or ""))
    return groups


def build_batch_confirm_html(
    projects: list[dict[str, Any]],
    output_html: Path,
    batch_caps: dict[str, int] | None = None,
) -> Path:
    """Generate a self-contained single-file offline HTML page for batch approval + grouped D-class decisions."""
    caps = batch_caps or {"max_reducto_pages_per_batch": 500, "max_reducto_pages_per_project": 200}
    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "caps": caps,
        "projects": projects,
    }
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    doc_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>批次建库确认与 D 类文件勾选</title>
<style>
  :root {{
    --bg: #f6f8fb; --card: #ffffff; --text: #1f2937; --muted: #6b7280;
    --border: #e5e7eb; --primary: #2563eb; --primary-soft: #eff6ff;
    --warn: #b45309; --warn-bg: #fffbeb; --danger: #b91c1c; --ok: #047857;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
         background: var(--bg); color: var(--text); line-height: 1.5; }}
  .wrap {{ max-width: 1120px; margin: 0 auto; padding: 20px; }}
  header {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px 20px; margin-bottom: 16px; }}
  h1 {{ margin: 0 0 6px; font-size: 20px; }}
  .sub {{ color: var(--muted); font-size: 13px; margin: 0; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; margin: 14px 0; }}
  .kpi {{ background: var(--primary-soft); border-radius: 10px; padding: 10px 12px; }}
  .kpi .lbl {{ font-size: 12px; color: var(--muted); }}
  .kpi .val {{ font-size: 18px; font-weight: 700; margin-top: 2px; }}
  .kpi.warn {{ background: var(--warn-bg); color: var(--warn); }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; background: var(--card);
              border: 1px solid var(--border); border-radius: 12px; padding: 12px 16px; margin-bottom: 16px; position: sticky; top: 8px; z-index: 10; }}
  input[type=text], select {{ padding: 6px 10px; border: 1px solid var(--border); border-radius: 8px; font-size: 13px; background: #fff; }}
  button {{ border: 0; border-radius: 8px; padding: 8px 14px; font-size: 13px; cursor: pointer; font-weight: 600; }}
  .btn-primary {{ background: var(--primary); color: #fff; }}
  .btn-secondary {{ background: #e5e7eb; color: var(--text); }}
  .btn-ok {{ background: var(--ok); color: #fff; }}
  .proj {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin-bottom: 14px; }}
  .proj-head {{ display: flex; flex-wrap: wrap; justify-content: space-between; gap: 10px; align-items: center; border-bottom: 1px solid var(--border); padding-bottom: 10px; }}
  .proj-title {{ font-size: 16px; font-weight: 700; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; background: #f3f4f6; margin-left: 6px; }}
  .badge.warn {{ background: var(--warn-bg); color: var(--warn); }}
  .proj-controls {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 10px; font-size: 13px; }}
  .d-list {{ margin-top: 12px; }}
  .d-row {{ border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-top: 8px; background: #fafafa; }}
  .d-row.b4 {{ border-left: 4px solid #dc2626; background: #fef2f2; }}
  .d-row.b3 {{ border-left: 4px solid #d97706; background: #fffbeb; }}
  .d-row.b2 {{ border-left: 4px solid #059669; background: #f0fdf4; }}
  .d-row.b1 {{ border-left: 4px solid #9ca3af; background: #f9fafb; }}
  .b-tag {{ display: inline-block; padding: 1px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; margin-right: 6px; }}
  .b-tag.b4 {{ background: #fee2e2; color: #b91c1c; }}
  .b-tag.b3 {{ background: #fef3c7; color: #b45309; }}
  .b-tag.b2 {{ background: #d1fae5; color: #047857; }}
  .b-tag.b1 {{ background: #e5e7eb; color: #4b5563; }}
  .spot-box {{ margin-top: 6px; padding: 6px 10px; border-radius: 6px; background: rgba(255,255,255,0.75); border: 1px dashed var(--border); font-size: 12px; }}
  .spot-box ul, details ul {{ margin: 4px 0 0; padding-left: 18px; }}
  .spot-box li, details li {{ margin: 3px 0; }}
  .item-sel {{ padding: 1px 5px; font-size: 11px; margin-left: 6px; border: 1px solid var(--border); border-radius: 4px; background: #fff; }}
  .ov-badge {{ display: inline-block; padding: 1px 6px; border-radius: 999px; font-size: 11px; background: #dbeafe; color: #1d4ed8; margin-left: 6px; }}
  .d-top {{ display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px; align-items: center; }}
  .d-title {{ font-weight: 600; font-size: 13px; }}
  .d-note {{ font-size: 12px; color: var(--muted); margin-top: 3px; }}
  .copy-btn {{ padding: 2px 7px; font-size: 11px; font-weight: 500; border-radius: 5px; background: #e5e7eb; color: var(--text); margin: 0 6px 0 4px; }}
  .copy-btn:hover {{ background: #d1d5db; }}
  .site-box {{ border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-top: 10px; background: #f8fafc; font-size: 13px; }}
  .site-head {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 6px; }}
  .site-tag {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; }}
  .site-tag.ok {{ background: #ecfdf5; color: #047857; }}
  .site-tag.warn {{ background: var(--warn-bg); color: var(--warn); }}
  .site-tag.none {{ background: #f3f4f6; color: var(--muted); }}
  .site-custom {{ margin-top: 6px; width: min(460px, 100%); }}
  .radios {{ display: flex; flex-wrap: wrap; gap: 12px; font-size: 13px; }}
  .radios label {{ display: inline-flex; align-items: center; gap: 4px; cursor: pointer; }}
  details {{ margin-top: 6px; font-size: 12px; color: var(--muted); }}
  summary {{ cursor: pointer; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>企业知识库 · 批次开跑确认与 D 类文件勾选页</h1>
    <p class="sub">离线单文件网页（不需要联网）。请确认各项目的建库方式、画册/PPT 识别引擎与待定 D 类文件去向，确认后点右上角「导出确认文件」，把下载的 <code>batch-approval.json</code> 交给批量脚本继续跑完。</p>
    <div class="kpis" id="kpis"></div>
  </header>

  <div class="toolbar">
    <label>确认人姓名：<input type="text" id="approver" placeholder="请填写姓名" /></label>
    <button class="btn-secondary" onclick="applyAllRecommended()">全部按建议勾选</button>
    <button class="btn-secondary" onclick="allFallbackMineru()">付费页数全改免费 MinerU</button>
    <button class="btn-ok" onclick="exportApproval()">导出确认文件（batch-approval.json）</button>
    <span id="statusMsg" style="font-size:12px;color:#047857;"></span>
  </div>

  <div id="projects"></div>
</div>

<script>
const PAYLOAD = {data_json};
const state = {{}};

function initState() {{
  for (const p of PAYLOAD.projects) {{
    const dMap = {{}};
    for (const g of (p.d_groups || [])) {{
      dMap[g.group_id] = g.default_decision || 'keep';
    }}
    const wi = p.website_info || {{}};
    const hasVerifiedCandidate = !!(wi.candidate_url && (wi.verified_in_materials || wi.source === 'task_csv' || wi.source === 'package_file'));
    state[p.project_id] = {{
      mode: p.mode || '极速版',
      fallback_mineru: !!p.fallback_mineru,
      layout_engine: p.default_layout_engine || (p.reducto_ok ? 'reducto' : (p.extend_ok ? 'extend' : 'auto')),
      website_action: hasVerifiedCandidate ? 'use_candidate' : 'skip',
      website_custom: '',
      website_max_pages: Number(p.website_max_pages || 0),
      d_choices: dMap,
      item_overrides: {{}}
    }};
  }}
}}

function projectPages(p, st) {{
  let mineru = p.mineru_pages || 0;
  let reducto = p.reducto_pages || 0;
  let ai = p.ai_pages || 0;
  for (const g of (p.d_groups || [])) {{
    if ((st.d_choices[g.group_id] || 'keep') !== 'keep') continue;
    const pg = g.pages || 0;
    if (!pg) continue;
    const m = g.recommended_method || '';
    if (m === 'mineru') mineru += pg;
    else if (m === 'reducto') reducto += pg;
    else if (m === 'ai') ai += pg;
  }}
  if (st.fallback_mineru) {{
    return {{ mineru: mineru + reducto + ai, reducto: 0, ai: 0 }};
  }}
  return {{ mineru, reducto, ai }};
}}

function renderKpis() {{
  let mineru = 0, reducto = 0, aiPages = 0, dGroups = 0, active = 0;
  for (const p of PAYLOAD.projects) {{
    const st = state[p.project_id];
    if (st.mode === '跳过') continue;
    active++;
    const eff = projectPages(p, st);
    mineru += eff.mineru;
    reducto += eff.reducto;
    aiPages += eff.ai;
    dGroups += (p.d_groups || []).length;
  }}
  const cap = PAYLOAD.caps.max_reducto_pages_per_batch || 500;
  const overCap = reducto > cap;
  const aiKpi = aiPages > 0 ? `<div class="kpi"><div class="lbl">AI 自处理页数（看图页发当前 AI 服务）</div><div class="val">${{aiPages}} 页</div></div>` : '';
  document.getElementById('kpis').innerHTML = `
    <div class="kpi"><div class="lbl">本次开跑项目</div><div class="val">${{active}} / ${{PAYLOAD.projects.length}}</div></div>
    <div class="kpi"><div class="lbl">免费 MinerU 总页数</div><div class="val">${{mineru}} 页</div></div>
    <div class="kpi ${{overCap ? 'warn' : ''}}"><div class="lbl">付费 Reducto 总页数（上限 ${{cap}}）</div><div class="val">${{reducto}} 页</div></div>
    ${{aiKpi}}
    <div class="kpi"><div class="lbl">D 类待定分组</div><div class="val">${{dGroups}} 组</div></div>
  `;
}}

function esc(s) {{
  return String(s || '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}

const METHOD_CN = {{ mineru: 'MinerU 免费', reducto: 'Reducto 付费', ai: 'AI 自处理', local: '本地直读' }};
const DOWNLOAD_EXT_RE = /\\.(docx?|xlsx?|pptx?|csv|zip|rar|7z|dwg|dxf)$/i;

function isDownloadFile(nameOrPath) {{
  return DOWNLOAD_EXT_RE.test(String(nameOrPath || ''));
}}

function copyPath(btn) {{
  const text = btn.dataset.path || '';
  if (!text) return;
  const done = () => {{
    const old = btn.textContent;
    btn.textContent = '已复制';
    setTimeout(() => {{ btn.textContent = old; }}, 1500);
  }};
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
  }} else {{
    fallbackCopy(text, done);
  }}
}}

function fallbackCopy(text, done) {{
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  try {{ document.execCommand('copy'); done(); }} catch (_e) {{}}
  document.body.removeChild(ta);
}}

function renderProjects() {{
  const box = document.getElementById('projects');
  box.innerHTML = PAYLOAD.projects.map(p => {{
    const st = state[p.project_id];
    const groups = p.d_groups || [];
    const eff = projectPages(p, st);
    const projCap = PAYLOAD.caps.max_reducto_pages_per_project || 200;
    const overProj = !st.fallback_mineru && eff.reducto > projCap;
    const dHtml = groups.length === 0
      ? '<div style="margin-top:10px;font-size:13px;color:#047857;">√ 无待定 D 类文件</div>'
      : `<div class="d-list">` + groups.map(g => {{
          const chosen = st.d_choices[g.group_id] || 'keep';
          const bCode = String(g.bucket || 'B2').toLowerCase();
          const bTag = g.bucket_label ? `<span class="b-tag ${{esc(bCode)}}">${{esc(g.bucket_label)}}</span>` : '';
          const ovCount = (g.items || []).filter(it => st.item_overrides && st.item_overrides[it.item_id] && st.item_overrides[it.item_id] !== chosen).length;
          const ovBadge = ovCount > 0 ? `<span class="ov-badge">已单独改判 ${{ovCount}} 份</span>` : '';
          const mLabel = METHOD_CN[g.recommended_method] || '';
          const pageBadge = g.pages ? `（${{g.pages}} 页${{mLabel ? ' · ' + mLabel : ''}}）` : '';
          const singleItem = (g.items || []).length === 1 ? g.items[0] : null;
          const singleLinkLabel = singleItem && isDownloadFile(singleItem.name || singleItem.file_path) ? '下载查看' : '打开原件';
          const singleCopyBtn = singleItem && singleItem.file_path
            ? `<button type="button" class="copy-btn" data-path="${{esc(singleItem.file_path)}}" onclick="copyPath(this)" title="复制路径后按 Win+R 粘贴回车可直接用本机软件打开">复制路径</button>`
            : '';
          const singlePathHtml = singleItem && (singleItem.file_uri || singleItem.file_path)
            ? `<div class="d-note">原件路径：${{singleItem.file_uri ? `<a href="${{esc(singleItem.file_uri)}}" target="_blank">${{singleLinkLabel}}</a>` : ''}}${{singleCopyBtn}}<code>${{esc(singleItem.file_path || '')}}</code></div>`
            : '';
          const renderItemLi = (it) => {{
            const label = esc((it.folder ? it.folder + '/' : '') + it.name);
            const act = isDownloadFile(it.name || it.file_path) ? '下载查看' : '打开原件';
            const link = it.file_uri ? `<a href="${{esc(it.file_uri)}}" target="_blank" title="${{act}}">${{label}}</a>` : label;
            const cbtn = it.file_path ? `<button type="button" class="copy-btn" data-path="${{esc(it.file_path)}}" onclick="copyPath(this)">复制路径</button>` : '';
            const curOv = (st.item_overrides && st.item_overrides[it.item_id]) || '';
            const sel = `<select class="item-sel" onchange="setItemD('${{p.project_id}}','${{esc(it.item_id)}}',this.value)" title="仅单独修改这一份文件的决定">
              <option value="" ${{!curOv ? 'selected' : ''}}>随整组</option>
              <option value="keep" ${{curOv === 'keep' ? 'selected' : ''}}>单独捞回</option>
              <option value="drop" ${{curOv === 'drop' ? 'selected' : ''}}>单独不用</option>
              <option value="ask_client" ${{curOv === 'ask_client' ? 'selected' : ''}}>单独问客户</option>
            </select>`;
            return `<li>${{link}}${{cbtn}}${{sel}}</li>`;
          }};
          const spotHtml = (g.spot_checks && g.spot_checks.length)
            ? `<div class="spot-box"><strong>抽查入口（随机抽 ${{g.spot_checks.length}} / ${{g.items.length}} 份，可点开抽检或单独改判）：</strong><ul>${{g.spot_checks.map(renderItemLi).join('')}}</ul></div>`
            : '';
          const filesPreview = (g.items || []).slice(0, 50).map(renderItemLi).join('');
          const more = g.items.length > 50 ? `<li>…另有 ${{g.items.length - 50}} 份（整组生效）</li>` : '';
          return `
            <div class="d-row ${{esc(bCode)}}">
              <div class="d-top">
                <div>
                  <div class="d-title">${{bTag}}${{esc(g.title)}} ${{pageBadge}}${{ovBadge}}</div>
                  <div class="d-note">所在目录：${{esc(g.folder)}} ｜ 建议：${{esc(g.default_reason)}}</div>
                  ${{singlePathHtml}}
                </div>
                <div class="radios">
                  <label><input type="radio" name="d_${{p.project_id}}_${{g.group_id}}" value="keep" ${{chosen === 'keep' ? 'checked' : ''}} onchange="setD('${{p.project_id}}','${{g.group_id}}','keep')"> 一起捞回入库</label>
                  <label><input type="radio" name="d_${{p.project_id}}_${{g.group_id}}" value="drop" ${{chosen === 'drop' ? 'checked' : ''}} onchange="setD('${{p.project_id}}','${{g.group_id}}','drop')"> 丢弃不用</label>
                  <label><input type="radio" name="d_${{p.project_id}}_${{g.group_id}}" value="ask_client" ${{chosen === 'ask_client' ? 'checked' : ''}} onchange="setD('${{p.project_id}}','${{g.group_id}}','ask_client')"> 留给客户确认</label>
                </div>
              </div>
              ${{spotHtml}}
              ${{g.items.length > 1 ? `<details><summary>展开查看组内 ${{g.items.length}} 个文件名（可逐条预览或单独改判）</summary><ul>${{filesPreview}}${{more}}</ul></details>` : ''}}
            </div>
          `;
        }}).join('') + `</div>`;

    const aiBadge = eff.ai > 0 && !st.fallback_mineru
      ? `<span class="badge">AI 自处理 ${{eff.ai}} 页</span>` : '';
    const hasCloudLayout = !!(p.reducto_ok || p.extend_ok);
    const aiNote = !hasCloudLayout && eff.ai > 0 && !st.fallback_mineru
      ? '<div style="margin-top:6px;font-size:12px;color:#0369a1;">ℹ 本机未配 Extend / Reducto API，画册/PPT 默认由 AI 自己处理（0 付费页，不调用 MinerU/Reducto/Extend；看图页会发给当前使用的 AI 服务）；如需改用免费 MinerU 可勾选上方选项。</div>'
      : '';
    const layoutEngineSelect = (p.reducto_ok && p.extend_ok && !st.fallback_mineru)
      ? `<label>画册/PPT 引擎：
          <select onchange="setLayoutEngine('${{p.project_id}}', this.value)">
            <option value="reducto" ${{st.layout_engine === 'reducto' ? 'selected' : ''}}>Reducto（默认）</option>
            <option value="extend" ${{st.layout_engine === 'extend' ? 'selected' : ''}}>Extend</option>
          </select>
        </label>`
      : (hasCloudLayout && !st.fallback_mineru
          ? `<span class="badge">画册引擎：${{p.reducto_ok ? 'Reducto' : 'Extend'}}</span>` : '');
    const wi = p.website_info || {{}};
    const candUrl = wi.candidate_url || '';
    const siteTag = wi.source === 'task_csv'
      ? '<span class="site-tag ok">来自项目表</span>'
      : (candUrl && (wi.verified_in_materials || wi.source === 'package_file')
          ? '<span class="site-tag ok">资料内找到，有佐证</span>'
          : (candUrl ? '<span class="site-tag warn">仅网上搜索，资料无佐证（默认不抓）</span>'
                     : '<span class="site-tag none">未找到候选官网</span>'));
    const useCandidateRadio = candUrl
      ? `<label><input type="radio" name="site_${{p.project_id}}" value="use_candidate" ${{st.website_action === 'use_candidate' ? 'checked' : ''}} onchange="setSiteAction('${{p.project_id}}','use_candidate')"> 用这个（${{esc(candUrl)}}）</label>`
      : '';
    const customInput = st.website_action === 'custom'
      ? `<div><input type="text" class="site-custom" placeholder="请输入要抓取的官网网址，如 https://www.example.com" value="${{esc(st.website_custom)}}" oninput="setSiteCustom('${{p.project_id}}', this.value)" /></div>`
      : '';
    const siteLimitSelect = st.website_action !== 'skip'
      ? `<label style="margin-left:8px;">抓取上限：
          <select onchange="setSiteMaxPages('${{p.project_id}}', this.value)">
            <option value="0" ${{Number(st.website_max_pages) === 0 ? 'selected' : ''}}>自动（默认 150，大站自动增补至 1000）</option>
            <option value="150" ${{Number(st.website_max_pages) === 150 ? 'selected' : ''}}>手动上限 150 页</option>
            <option value="300" ${{Number(st.website_max_pages) === 300 ? 'selected' : ''}}>手动上限 300 页</option>
            <option value="500" ${{Number(st.website_max_pages) === 500 ? 'selected' : ''}}>手动上限 500 页</option>
          </select>
        </label>`
      : '';
    const siteHtml = `
      <div class="site-box">
        <div class="site-head">
          <strong>项目官网：</strong>${{siteTag}}
          <span style="color:#4b5563;">${{candUrl ? esc(candUrl) : '无候选网址'}}</span>
        </div>
        ${{wi.evidence ? `<div class="d-note" style="margin-bottom:6px;">依据：${{esc(wi.evidence)}}</div>` : ''}}
        <div class="radios">
          ${{useCandidateRadio}}
          <label><input type="radio" name="site_${{p.project_id}}" value="custom" ${{st.website_action === 'custom' ? 'checked' : ''}} onchange="setSiteAction('${{p.project_id}}','custom')"> 改成别的网址</label>
          <label><input type="radio" name="site_${{p.project_id}}" value="skip" ${{st.website_action === 'skip' ? 'checked' : ''}} onchange="setSiteAction('${{p.project_id}}','skip')"> 不抓官网</label>
          ${{siteLimitSelect}}
        </div>
        ${{customInput}}
      </div>
    `;
    const si = p.screen_info;
    const mediaPart = si && ((si.plain_media || 0) > 0 || (si.ocr_images || 0) > 0)
      ? ` ｜ 素材：纯配图/音视频 ${{si.plain_media || 0}} 个（留原位登记 90_素材），需识字图片 ${{si.ocr_images || 0}} 张`
      : '';
    const cusPart = si && (si.ask_client_count || 0) > 0
      ? ` ｜ 初筛转 CUS 确认 ${{si.ask_client_count}} 项`
      : '';
    const renderEItems = (list, total) => {{
      const rows = (list || []).map(it => {{
        const label = esc(it.relpath || it.name);
        const act = isDownloadFile(it.name || it.file_path) ? '下载查看' : '打开原件';
        const link = it.file_uri ? `<a href="${{esc(it.file_uri)}}" target="_blank" title="${{act}}">${{label}}</a>` : label;
        const cbtn = it.file_path ? `<button type="button" class="copy-btn" data-path="${{esc(it.file_path)}}" onclick="copyPath(this)">复制路径</button>` : '';
        const note = it.note ? ` — ${{esc(it.note)}}` : '';
        return `<li><strong>[${{esc(it.reason)}}]</strong> ${{link}}${{cbtn}}${{note}}</li>`;
      }}).join('');
      const more = total > (list || []).length ? `<li>…其余 ${{total - (list || []).length}} 份见完整初筛清单.csv</li>` : '';
      return `<ul>${{rows}}${{more}}</ul>`;
    }};
    const eDetailsHtml = si && (si.E || 0) > 0 && ((si.e_biz || []).length || (si.e_noise || []).length)
      ? `<details style="margin-top:6px;"><summary>展开查看 E 类排除明细（共 ${{si.E}} 份：业务排除 ${{si.e_biz_total || 0}} 份，技术/临时文件 ${{si.e_noise_total || 0}} 份）</summary>`
        + ((si.e_biz || []).length ? `<div style="margin-top:6px;color:var(--text);"><strong>业务/内容排除（${{si.e_biz_total}} 份，建议扫一眼确认无误杀）：</strong></div>${{renderEItems(si.e_biz, si.e_biz_total || 0)}}` : '')
        + ((si.e_noise || []).length ? `<div style="margin-top:6px;"><strong>系统/临时/重复/空文件等技术排除（${{si.e_noise_total}} 份）：</strong></div>${{renderEItems(si.e_noise, si.e_noise_total || 0)}}` : '')
        + `</details>`
      : '';
    const screenHtml = si
      ? `<div class="d-note" style="margin-top:8px;">初筛：A 纳入 ${{si.A}} / D 待定 ${{si.D}} / E 排除 ${{si.E}}`
        + ((si.top_e || []).length ? `（主要排除原因：${{si.top_e.map(x => esc(x[0]) + ' ' + x[1]).join('、')}}）` : '')
        + mediaPart
        + cusPart
        + (si.note_uri ? ` · <a href="${{esc(si.note_uri)}}" target="_blank">初筛说明.md</a>` : '')
        + (si.csv_uri ? ` · <a href="${{esc(si.csv_uri)}}" target="_blank">初筛清单.csv</a>` : '')
        + eDetailsHtml
        + '</div>'
      : '';
    return `
      <div class="proj">
        <div class="proj-head">
          <div>
            <span class="proj-title">${{esc(p.project_id)}} · ${{esc(p.company)}}</span>
            <span class="badge">免费 ${{eff.mineru}} 页</span>
            <span class="badge ${{overProj ? 'warn' : ''}}">画册/PPT ${{eff.reducto}} 页</span>
            ${{aiBadge}}
            <span class="badge">预计 ${{esc(p.estimate_time || '-')}}</span>
          </div>
          <div style="font-size:12px;color:#6b7280;">计划指纹：${{esc((p.plan_digest || '').slice(0, 12))}}</div>
        </div>
        ${{screenHtml}}
        <div class="proj-controls">
          <label>建库模式：
            <select onchange="setMode('${{p.project_id}}', this.value)">
              <option value="极速版" ${{st.mode === '极速版' ? 'selected' : ''}}>极速版（全读画册/PPT，跳过逐页核对和双确认网页）</option>
              <option value="完整版" ${{st.mode === '完整版' ? 'selected' : ''}}>完整版（全读 + 逐页核对 + 客户网页）</option>
              <option value="跳过" ${{st.mode === '跳过' ? 'selected' : ''}}>本次先跳过</option>
            </select>
          </label>
          ${{layoutEngineSelect}}
          <label><input type="checkbox" ${{st.fallback_mineru ? 'checked' : ''}} onchange="setFallback('${{p.project_id}}', this.checked)" /> 画册/PPT 改用免费 MinerU（省去付费页数）</label>
        </div>
        ${{aiNote}}
        ${{siteHtml}}
        ${{dHtml}}
      </div>
    `;
  }}).join('');
  renderKpis();
}}

function setMode(pid, val) {{ state[pid].mode = val; renderKpis(); }}
function setFallback(pid, val) {{ state[pid].fallback_mineru = !!val; renderProjects(); }}
function setLayoutEngine(pid, val) {{ state[pid].layout_engine = val; renderProjects(); }}
function setSiteAction(pid, val) {{ state[pid].website_action = val; renderProjects(); }}
function setSiteCustom(pid, val) {{ state[pid].website_custom = val; }}
function setSiteMaxPages(pid, val) {{ state[pid].website_max_pages = Number(val) || 0; }}
function setD(pid, gid, val) {{ state[pid].d_choices[gid] = val; renderProjects(); }}
function setItemD(pid, iid, val) {{
  if (!state[pid].item_overrides) state[pid].item_overrides = {{}};
  if (!val) delete state[pid].item_overrides[iid];
  else state[pid].item_overrides[iid] = val;
  renderProjects();
}}

function applyAllRecommended() {{
  initState();
  renderProjects();
  document.getElementById('statusMsg').textContent = '已恢复全部默认建议';
}}

function allFallbackMineru() {{
  for (const pid of Object.keys(state)) state[pid].fallback_mineru = true;
  renderProjects();
  document.getElementById('statusMsg').textContent = '已全部切换为免费 MinerU';
}}

function exportApproval() {{
  const approver = document.getElementById('approver').value.trim();
  if (!approver) {{
    alert('请先在上方填写确认人姓名！');
    document.getElementById('approver').focus();
    return;
  }}
  const projDecisions = {{}};
  const approvedIds = [];
  for (const p of PAYLOAD.projects) {{
    const st = state[p.project_id];
    if (st.mode === '跳过') continue;
    let siteUrl = '';
    if (st.website_action === 'use_candidate') {{
      siteUrl = (p.website_info && p.website_info.candidate_url) || '';
    }} else if (st.website_action === 'custom') {{
      siteUrl = (st.website_custom || '').trim();
      if (!siteUrl) {{
        alert(`项目 ${{p.project_id}} 选择了「改成别的网址」，请填写官网网址或改选「不抓官网」！`);
        return;
      }}
    }}
    approvedIds.push(p.project_id);
    const dFlat = [];
    for (const g of (p.d_groups || [])) {{
      const groupDec = st.d_choices[g.group_id] || g.default_decision || 'keep';
      for (const it of (g.items || [])) {{
        const ov = st.item_overrides && st.item_overrides[it.item_id];
        const dec = ov || groupDec;
        const reason = ov ? `单独改判（原组：${{g.title || g.group_id}}）` : (g.default_reason || '');
        dFlat.push({{ item_id: it.item_id, decision: dec, reason }});
      }}
    }}
    projDecisions[p.project_id] = {{
      project_id: p.project_id,
      plan_digest: p.plan_digest,
      mode: st.mode,
      fallback_mineru: st.fallback_mineru,
      layout_engine: st.fallback_mineru ? 'mineru' : (st.layout_engine || 'auto'),
      website_action: st.website_action || 'skip',
      website_url: siteUrl,
      website_max_pages: st.website_action === 'skip' ? 0 : (Number(st.website_max_pages) || 0),
      d_decisions: dFlat
    }};
  }}
  const out = {{
    schema: 'batch-approval.v1',
    approved_by: approver,
    approved_at: new Date().toISOString().slice(0, 19),
    evidence: `确认人 ${{approver}} 通过离线确认页同意开跑：${{approvedIds.join('、')}}`,
    projects: projDecisions
  }};
  const blob = new Blob([JSON.stringify(out, null, 2)], {{ type: 'application/json;charset=utf-8' }});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'batch-approval.json';
  a.click();
  document.getElementById('statusMsg').textContent = `已导出 batch-approval.json（共 ${{approvedIds.length}} 个项目）`;
}}

initState();
renderProjects();
</script>
</body>
</html>
"""
    output_html.parent.mkdir(parents=True, exist_ok=True)
    output_html.write_text(doc_html, encoding="utf-8")
    return output_html


def load_batch_approval(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise SystemExit(f"找不到确认文件：{path}")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("schema") != "batch-approval.v1":
        raise SystemExit(f"确认文件格式不正确（应为 batch-approval.v1）：{path}")
    if not str(data.get("approved_by") or "").strip():
        raise SystemExit("确认文件缺少确认人姓名 approved_by。")
    if not str(data.get("evidence") or "").strip():
        raise SystemExit("确认文件缺少确认原话 evidence。")
    if not isinstance(data.get("projects"), dict) or not data["projects"]:
        raise SystemExit("确认文件中没有选中任何项目。")
    return data
