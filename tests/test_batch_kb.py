#!/usr/bin/env python3
"""Unit and end-to-end tests for batch-kb (pure standard library + deterministic mock agent)."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _resolve_skills_root() -> Path:
    for cand in (ROOT.parent, Path.home() / ".codex" / "skills", Path.home() / ".agents" / "skills", Path(r"D:\CodexSkills")):
        if (cand / "compile-enterprise-knowledge" / "scripts" / "kb_next.py").is_file() and (
            cand / "prepare-seo-knowledge-materials" / "scripts" / "verify_package.py"
        ).is_file():
            return cand
    return ROOT.parent


SKILLS_ROOT = _resolve_skills_root()
sys.path.insert(0, str(ROOT))

import batch_kb  # noqa: E402
import confirm_page  # noqa: E402
import estimator  # noqa: E402
import storage_utils  # noqa: E402


def make_pdf(path: Path, *, pages: int = 2, landscape: bool = False, text: str = "Standard specification text " * 25) -> None:
    import pymupdf as fitz  # type: ignore

    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    w, h = (842, 595) if landscape else (595, 842)
    for idx in range(pages):
        pg = doc.new_page(width=w, height=h)
        if text:
            pg.insert_textbox(fitz.Rect(40, 40, w - 40, h - 40), f"Page {idx + 1}\n{text}")
    doc.save(str(path))
    doc.close()


def make_pptx(path: Path, slides: int = 3) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for i in range(1, slides + 1):
            zf.writestr(f"ppt/slides/slide{i}.xml", "<p:sld/>")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


MOCK_AGENT_CODE = r'''
import hashlib
import json
import os
import sys
from pathlib import Path

prompt = sys.stdin.read()
pid = os.environ["BATCH_KB_PROJECT_ID"]
company = os.environ["BATCH_KB_COMPANY"]
base = Path(os.environ["BATCH_KB_PROJECT_BASE"])
raw_dir = Path(os.environ["BATCH_KB_RAW_DIR"])
vault_root = Path(os.environ["BATCH_KB_VAULT_ROOT"])
result_file = Path(os.environ["BATCH_KB_RESULT_FILE"])
label = os.environ["BATCH_KB_LABEL"]
skills_dir = Path(os.environ["BATCH_KB_SKILLS_DIR"])

pkg = base / "02_初筛包"
run = base / "run"
build = run / "04_知识库构建"

def write_json(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()

if label == "screen":
    import subprocess
    prep_scripts = skills_dir / "prepare-seo-knowledge-materials" / "scripts"
    working = base / "_working"
    working.mkdir(parents=True, exist_ok=True)
    inv_path = working / "inventory.json"
    ext_path = working / "extract-status.json"
    triage_path = working / "triage-results.json"
    subprocess.run([sys.executable, str(prep_scripts / "inventory_materials.py"), str(raw_dir), "--output", str(inv_path)], check=True)
    subprocess.run([sys.executable, str(prep_scripts / "extract_text.py"), str(inv_path), "--work", str(working)], check=True)
    inv_data = json.loads(inv_path.read_text(encoding="utf-8"))
    triage_items = []
    for it in inv_data["items"]:
        triage_items.append({
            "item_id": it["item_id"],
            "source_kind": it["source_kind"],
            "source_ref": it["source_ref"],
            "source_hash": it["source_hash"],
            "decision": "A",
            "resource_type": "product",
            "business_tags": ["website"],
            "content_read": True,
            "content_codes": ["R1"],
            "reason_codes": [],
            "summary": it["display_name"],
        })
    write_json(triage_path, {
        "plan_version": "1.0",
        "run_id": f"batch-{pid}",
        "created_at": "2026-12-07T14:20:00Z",
        "triage_status": "completed",
        "approval_status": "pending",
        "scope_confirmation": {
            "confirmed": True,
            "confirmed_at": "2026-12-07",
            "declared_scope": str(raw_dir),
            "confirmation_source": "batch-submission:test",
        },
        "items": triage_items,
    })
    subprocess.run([sys.executable, str(prep_scripts / "build_package.py"), "--inventory", str(inv_path),
                    "--triage", str(triage_path), "--output", str(pkg), "--company", company], check=True)
    subprocess.run([sys.executable, str(prep_scripts / "verify_package.py"), str(pkg), "--extract-status", str(ext_path)], check=True)
    res = {"status": "done", "stage": "screen", "summary": f"{pid} 初筛完成", "human_action": ""}
elif label == "plan":
    import subprocess
    cfg = run / "kb-config.json"
    if not cfg.is_file():
        write_json(cfg, {"project_id": pid, "company": company, "websites": [], "owner": "测试员"})
    kb_next = skills_dir / "compile-enterprise-knowledge" / "scripts" / "kb_next.py"
    subprocess.run([sys.executable, str(kb_next), "plan", "--package", str(pkg), "--out", str(run), "--config", str(cfg)], check=True)
    # Write sample d-decisions.jsonl if any d_undecided
    plan_data = json.loads((build / "stage1-plan.json").read_text(encoding="utf-8"))
    if plan_data.get("d_undecided"):
        (build / "d-decisions.jsonl").write_text(
            "".join(json.dumps({"item_id": d["item_id"], "decision": "keep", "reason": "捞回"}, ensure_ascii=False) + "\n"
                    for d in plan_data["d_undecided"]),
            encoding="utf-8",
        )
    (base / "阶段1确认卡.md").write_text(f"# {pid} {company} 阶段 1 确认卡\n", encoding="utf-8")
    res = {"status": "done", "stage": "stage1_plan", "summary": "阶段1预检完成", "human_action": ""}
elif label.startswith("build"):
    if os.environ.get("MOCK_MODE") == "need_human":
        res = {"status": "need_human", "stage": "stage2_extract", "summary": "官网抓取失败", "human_action": "请检查官网网址"}
    elif os.environ.get("MOCK_MODE") == "stall":
        res = {"status": "continue", "stage": "stage2_extract", "summary": "原地踏步", "human_action": ""}
    else:
        import urllib.parse
        vault = vault_root / f"{pid}_{company}知识库"
        (vault / "01_工作台").mkdir(parents=True, exist_ok=True)
        (vault / "02_源资料" / "10_净化原文" / "产品资料").mkdir(parents=True, exist_ok=True)
        (vault / "03_正式知识" / "10_客户知识" / "20_产品介绍").mkdir(parents=True, exist_ok=True)
        (vault / "05_数据与审核" / "30_异常与待决定" / "10_待客户补充").mkdir(parents=True, exist_ok=True)
        (vault / "05_数据与审核" / "50_运行记录").mkdir(parents=True, exist_ok=True)
        (vault / "05_数据与审核" / "70_构建状态").mkdir(parents=True, exist_ok=True)
        # Point a file:// link at the package's first file so kb_relink.py --check exercises real relinking!
        manifest = json.loads((pkg / "审计记录" / "package-manifest.json").read_text(encoding="utf-8"))
        first_rel = manifest["assets"][0]["path"]
        first_uri = (pkg / first_rel).resolve().as_uri()
        src_md = vault / "02_源资料" / "10_净化原文" / "产品资料" / "产品资料-手册.md"
        src_md.write_text(f"---\ndoc_id: DOC-1\n---\n\n# 产品资料-手册\n\n[打开原件]({first_uri})\n", encoding="utf-8")
        (vault / "03_正式知识" / "10_客户知识" / "20_产品介绍" / "产品页.md").write_text("# 产品页\n\n详见 [[产品资料-手册]]。\n", encoding="utf-8")
        (vault / "01_工作台" / "10_项目基础信息.md").write_text(f"# 项目基础信息\n\n- 客户原始资料路径：{pkg}\n", encoding="utf-8")
        write_json(vault / "05_数据与审核" / "70_构建状态" / "run-info.json", {"packages": [str(pkg)]})
        write_json(vault / "05_数据与审核" / "70_构建状态" / "kb-config.json", {"project_id": pid, "company": company, "express_mode": True})
        cfg_file = run / "kb-config.json"
        write_json(build / "校验结果.json", {"verified": True})
        write_json(vault / "05_数据与审核" / "50_运行记录" / "compile-enterprise-knowledge-receipt.json",
                   {"build_id": "b-mock-1", "build_stage": "full", "published_at": "2026-12-07T14:30:00"})
        (build / "curation" / "company").mkdir(parents=True, exist_ok=True)
        (build / "curation" / "company" / "page.md").write_text("# 公司\n", encoding="utf-8")
        write_json(build / "curation" / "topics.json", [{"slug": "company", "blocks": ["b1"]}])
        sys.path.insert(0, str(skills_dir / "compile-enterprise-knowledge" / "scripts"))
        from build_progress import PIPELINE_CHECKPOINT, VERIFY_REPORT, curation_inputs, extracted_inputs, file_digest, output_digests, package_digests, package_input_digests, routing_inputs
        from kb_common import load_config
        cfg_obj = load_config(cfg_file) if cfg_file.is_file() else {}
        cfg_obj.update({"project_id": pid, "company": company, "express_mode": True, "build_stage": "full"})
        cfg_obj["stage_authorization"] = {"batch_id": "batch-1", "packages": package_digests([pkg]), "plan_digest": file_digest(build / "stage1-plan.json")}
        write_json(cfg_file, cfg_obj)
        write_json(build / "kb-config.json", cfg_obj)
        cfg_loaded = load_config(cfg_file)
        write_json(build / "sample-decisions.json", {"document": {"status": "已确认"}})
        write_json(build / "routes.json", {})
        write_json(build / "page-triage.json", {"files": {}})
        (build / "docs.jsonl").write_text("{}\n", encoding="utf-8")
        write_json(build / PIPELINE_CHECKPOINT, {
            "build_id": "b-mock-1", "batch_id": "batch-1", "build_stage": "full",
            "packages": package_digests([pkg]), "package_inputs": package_input_digests([pkg]),
            "routing": routing_inputs(build, cfg_loaded), "source_inputs": extracted_inputs(build),
            "curation": curation_inputs(build), "report": file_digest(build / VERIFY_REPORT),
            "config": file_digest(cfg_file), "validated_files": output_digests(run, "full"),
        })
        # 极速版仍要消化待办：Agent 消化完后运行 kb_next.py mark-stage4
        write_json(build / "stage4-done.json", {"batch_id": "batch-1"})
        res = {"status": "done", "stage": "done", "summary": f"{pid} 已发布到本地待发布库", "human_action": ""}
else:
    res = {"status": "done", "stage": label, "summary": "ok", "human_action": ""}

print("tokens used: 1200")
result_file.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
'''


class BatchKbTests(unittest.TestCase):
    def test_storage_utils_unc_and_lock(self) -> None:
        profile = storage_utils.StorageProfile(
            shared_vault_root="K:\\01_Obsidian知识库",
            shared_package_root="K:\\02_初筛包归档",
            drive_mappings={"K:": "\\\\192.0.2.10\\kb-share"},
        )
        self.assertEqual(
            storage_utils.to_canonical_path("K:\\02_初筛包归档\\P-001_测试", profile),
            "\\\\192.0.2.10\\kb-share\\02_初筛包归档\\P-001_测试",
        )
        self.assertEqual(
            storage_utils.to_canonical_path("//192.0.2.10/kb-share/abc/def", profile),
            "\\\\192.0.2.10\\kb-share\\abc\\def",
        )
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            # Stale dead-PID lock on same host should be auto-recovered
            import socket
            (work / storage_utils.LOCK_FILE).write_text(
                f"99999999\t{socket.gethostname()}\t2026-12-07T10:00:00\told_crashed\n",
                encoding="utf-8",
            )
            with storage_utils.BatchLock(work, "test_cmd"):
                self.assertTrue((work / storage_utils.LOCK_FILE).is_file())
            self.assertFalse((work / storage_utils.LOCK_FILE).exists())

            disk = storage_utils.check_disk_space(work)
            self.assertGreater(disk["total_gb"], 0)

    def test_estimator_upfront_single_sheet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "P-001_示例公司"
            raw.mkdir(parents=True)
            (raw / "简介.docx").write_bytes(b"PK\x03\x04")
            make_pdf(raw / "规格书.pdf", pages=4, landscape=False, text="Spec content " * 30)
            make_pdf(raw / "产品画册.pdf", pages=6, landscape=True, text="Hi")
            make_pptx(raw / "宣讲.pptx", slides=5)
            (raw / "老资料.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
            (raw / "主图.png").write_bytes(b"\x89PNG\r\n\x1a\n")

            est = estimator.estimate_project("P-001", "示例公司", raw, website="https://example.com", skills_dir=SKILLS_ROOT)
            self.assertTrue(est["exists"])
            self.assertEqual(est["mineru_pages"], 4)
            self.assertEqual(est["reducto_pages"], 11)  # 6 catalog PDF + 5 PPTX slides
            self.assertEqual(est["archives"], 1)
            self.assertEqual(est["images"], 1)
            self.assertEqual(est["recommended_mode"], "极速版")

            md, csv_p, js_p = estimator.render_estimate_reports(root / "work", [est], {"free_gb": 100.0, "low_space": False}, estimator.DEFAULT_WEIGHTS)
            self.assertTrue(md.is_file() and csv_p.is_file() and js_p.is_file())
            self.assertIn("免费 4 / 复杂 11", md.read_text(encoding="utf-8"))

    def test_confirm_page_grouping_and_offline_html(self) -> None:
        d_items = [
            {"item_id": "s1", "name": "~$draft.docx", "folder": ".", "suffix": ".docx"},
            {"item_id": "s2", "name": ".DS_Store", "folder": ".", "suffix": ".ds_store"},
            {"item_id": "z1", "name": "pack1.zip", "folder": "杂项", "suffix": ".zip", "kind": "archive"},
            {"item_id": "m1", "name": "1.jpg", "folder": "现场图", "suffix": ".jpg"},
            {"item_id": "m2", "name": "2.jpg", "folder": "现场图", "suffix": ".jpg"},
            {"item_id": "m3", "name": "3.jpg", "folder": "现场图", "suffix": ".jpg"},
            {"item_id": "d1", "name": "2023旧画册.pdf", "folder": "画册", "suffix": ".pdf", "pages": 12, "recommended_method": "reducto", "screening": "疑似旧版"},
        ]
        groups = confirm_page.group_d_items(d_items)
        by_kind = {g["group_kind"]: g for g in groups}
        self.assertEqual(len(by_kind["system"]["items"]), 2)
        self.assertEqual(by_kind["system"]["default_decision"], "drop")
        self.assertEqual(len(by_kind["archive"]["items"]), 1)
        self.assertEqual(len(by_kind["media_folder"]["items"]), 3)
        self.assertEqual(by_kind["document"]["default_decision"], "drop")

        with tempfile.TemporaryDirectory() as tmp:
            html_path = confirm_page.build_batch_confirm_html(
                [{"project_id": "P-001", "company": "示例", "mode": "极速版", "mineru_pages": 4, "reducto_pages": 11, "plan_digest": "abc123", "d_groups": groups}],
                Path(tmp) / "confirm.html",
            )
            html_text = html_path.read_text(encoding="utf-8")
            self.assertNotIn("https://cdn", html_text)
            self.assertIn("batch-approval.v1", html_text)
            self.assertIn("abc123", html_text)

            ap_file = Path(tmp) / "batch-approval.json"
            ap_file.write_text(
                json.dumps(
                    {
                        "schema": "batch-approval.v1",
                        "approved_by": "测试员",
                        "approved_at": "2026-12-07T14:20:00",
                        "evidence": "同意开跑",
                        "projects": {"P-001": {"project_id": "P-001", "plan_digest": "abc123", "mode": "极速版", "fallback_mineru": False, "d_decisions": []}},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            loaded = confirm_page.load_batch_approval(ap_file)
            self.assertEqual(loaded["approved_by"], "测试员")

    def test_confirm_page_buckets_docs_spot_checks_and_overrides(self) -> None:
        d_items = [
            {"item_id": "b4-1", "name": "外部样册.pdf", "folder": "样册", "suffix": ".pdf", "ask_client_hint": "署名别家公司"},
            {"item_id": "b1-1", "name": "Shipping Documents For PO1.xls", "folder": "邮箱", "suffix": ".xls"},
            {"item_id": "b1-2", "name": "Shipping Documents For PO2.xls", "folder": "邮箱", "suffix": ".xls"},
            {"item_id": "b1-3", "name": "Shipping Documents For PO3.xls", "folder": "邮箱", "suffix": ".xls"},
            {"item_id": "b2-1", "name": "DIN934-Standard.pdf", "folder": "邮箱", "suffix": ".pdf"},
            {"item_id": "b2-2", "name": "ISO4759-1.pdf", "folder": "邮箱", "suffix": ".pdf"},
            {"item_id": "b3-1", "name": "000037161.pdf", "folder": "邮箱", "suffix": ".pdf", "screen_bucket": "B3", "screening": "AI 读首页后判定不用"},
            {"item_id": "b3-2", "name": "000037162.pdf", "folder": "邮箱", "suffix": ".pdf", "screen_bucket": "B3", "screening": "AI 读首页后判定不用"},
            {"item_id": "b3-3", "name": "000037163.pdf", "folder": "邮箱", "suffix": ".pdf", "screen_bucket": "B3", "screening": "AI 读首页后判定不用"},
        ]
        groups = confirm_page.group_d_items(d_items, {"b1-3": {"decision": "keep", "reason": "人工保留"}})
        # B4 must be sorted first
        self.assertEqual(groups[0]["bucket"], "B4")
        self.assertEqual(groups[0]["items"][0]["item_id"], "b4-1")
        # Individually overridden b1-3 stays standalone
        standalone_ids = {g["items"][0]["item_id"] for g in groups if len(g["items"]) == 1}
        self.assertIn("b1-3", standalone_ids)
        # B3 group (>=3) gets spot_checks
        b3_grp = next(g for g in groups if g["bucket"] == "B3")
        self.assertEqual(len(b3_grp["items"]), 3)
        self.assertEqual(len(b3_grp["spot_checks"]), 3)
        # Total items across all groups == len(d_items)
        self.assertEqual(sum(len(g["items"]) for g in groups), len(d_items))

        with tempfile.TemporaryDirectory() as tmp:
            out = confirm_page.build_batch_confirm_html(
                [{"project_id": "P-016", "company": "测试", "mode": "极速版", "plan_digest": "d1", "d_groups": groups}],
                Path(tmp) / "confirm.html",
            )
            txt = out.read_text(encoding="utf-8")
            self.assertIn("setItemD", txt)
            self.assertIn("抽查入口", txt)
            self.assertIn("item_overrides", txt)

    def test_end_to_end_batch_workflow_prep_build_release_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            shared_root = root / "shared_share"
            shared_vaults = shared_root / "01_Obsidian知识库"
            shared_pkgs = shared_root / "02_初筛包归档"
            profile_path = work / "storage-profile.json"
            mock_script = root / "mock_agent.py"
            mock_script.write_text(MOCK_AGENT_CODE, encoding="utf-8")

            # Raw folders with arbitrary names via CSV + 4-digit ID support
            raw1 = root / "任意文件夹_甲公司"
            raw2 = root / "任意文件夹_乙公司"
            make_pdf(raw1 / "产品画册.pdf", pages=5, landscape=True, text="X100 valve " * 20)
            make_pdf(raw2 / "超大画册.pdf", pages=12, landscape=True, text="Big catalog " * 20)
            csv_in = root / "projects.csv"
            with csv_in.open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["项目ID", "公司名", "官网", "负责人", "原始资料", "模式"])
                w.writerow(["P-001", "甲公司", "https://a.example.com", "优化师A", str(raw1), "极速版"])
                w.writerow(["P-1002", "乙公司", "", "优化师B", str(raw2), "极速版"])
                w.writerow(["P-003", "缺失公司", "", "优化师C", str(root / "不存在目录"), "极速版"])

            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(csv_in), "--skills-dir", str(SKILLS_ROOT)]), 0)
            # Configure mock agent + Reducto cap of 10 pages/project so P-1002 hits cost fuse cleanly
            cfg = json.loads((work / batch_kb.CONFIG_NAME).read_text(encoding="utf-8"))
            cfg["agent_type"] = "generic_json"
            cfg["agent_cmd"] = [sys.executable, str(mock_script)]
            cfg["max_reducto_pages_per_project"] = 10
            (work / batch_kb.CONFIG_NAME).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            storage_utils.save_storage_profile(
                profile_path,
                storage_utils.StorageProfile(
                    shared_vault_root=str(shared_vaults),
                    shared_package_root=str(shared_pkgs),
                    max_reducto_pages_per_batch=500,
                    max_reducto_pages_per_project=10,
                ),
            )

            self.assertEqual(batch_kb.main(["estimate", "--work-root", str(work)]), 0)
            self.assertTrue((work / "reports/01_建库预估总表.md").is_file())

            # Mock verify_package compatibility by replacing verify_package call with real prepare verify?
            # Wait: mock_agent's screen builds package-manifest + triage-results + inventory. Let's verify verify_package passes on it:
            self.assertEqual(batch_kb.main(["prep", "--work-root", str(work), "--submitted-by", "优化师A"]), 0)
            tasks = batch_kb.load_tasks(work)
            self.assertEqual(tasks["P-001"]["状态"], "待审阶段1")
            self.assertEqual(tasks["P-1002"]["状态"], "待审阶段1")
            self.assertEqual(tasks["P-003"]["状态"], "需人处理")  # Missing raw dir did NOT block P-001/P-1002!
            self.assertTrue((work / "reports/02_阶段1汇总确认表.md").is_file())
            self.assertTrue((work / "reports/批次确认与D类勾选页.html").is_file())

            # 1) Plan digest mismatch must be rejected
            p1_plan = work / "projects/P-001/run/04_知识库构建/stage1-plan.json"
            p2_plan = work / "projects/P-1002/run/04_知识库构建/stage1-plan.json"
            bad_approval = root / "bad-approval.json"
            bad_approval.write_text(
                json.dumps({
                    "schema": "batch-approval.v1", "approved_by": "优化师A", "approved_at": "2026-12-07T14:20:00",
                    "evidence": "确认", "projects": {"P-001": {"project_id": "P-001", "plan_digest": "wrong-digest", "mode": "极速版", "fallback_mineru": False, "d_decisions": []}},
                }),
                encoding="utf-8",
            )
            self.assertEqual(batch_kb.main(["build", "--work-root", str(work), "--approval", str(bad_approval)]), 0)
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["问题类别"], "计划已变更")

            # 2) Valid plan_digest: P-001 builds to done, P-1002 (12 Reducto pages > cap 10) trips cost fuse!
            good_approval = root / "good-approval.json"
            good_approval.write_text(
                json.dumps({
                    "schema": "batch-approval.v1", "approved_by": "优化师A", "approved_at": "2026-12-07T14:25:00",
                    "evidence": "确认开跑 P-001, P-1002",
                    "projects": {
                        "P-001": {"project_id": "P-001", "plan_digest": sha(p1_plan), "mode": "极速版", "fallback_mineru": False, "d_decisions": []},
                        "P-1002": {"project_id": "P-1002", "plan_digest": sha(p2_plan), "mode": "极速版", "fallback_mineru": False, "d_decisions": []},
                    },
                }),
                encoding="utf-8",
            )
            self.assertEqual(batch_kb.main(["build", "--work-root", str(work), "--approval", str(good_approval)]), 0)
            tasks_after = batch_kb.load_tasks(work)
            self.assertEqual(tasks_after["P-001"]["状态"], "已建库(本地)")
            self.assertEqual(tasks_after["P-1002"]["状态"], "需人处理")
            self.assertEqual(tasks_after["P-1002"]["问题类别"], "费用")
            self.assertTrue((work / "projects/P-001/metrics.jsonl").is_file())

            # 3) Report & release gating
            self.assertEqual(batch_kb.main(["report", "--work-root", str(work)]), 0)
            rep_md = (work / "reports/03_批量建库报告.md").read_text(encoding="utf-8")
            self.assertIn("极速版达标", rep_md)

            # Releasing unbuilt P-1002 must fail
            with self.assertRaises(SystemExit):
                batch_kb.main(["release", "--work-root", str(work), "--projects", "P-1002"])

            # Dry-run release P-001 leaves shared dir untouched
            self.assertEqual(batch_kb.main(["release", "--work-root", str(work), "--projects", "P-001", "--dry-run"]), 0)
            self.assertFalse((shared_vaults / "P-001_甲公司知识库").exists())

            # Real release P-001: skips 审计记录/按知识库名字/, relinks with 0 broken links, writes receipt & registry
            self.assertEqual(batch_kb.main(["release", "--work-root", str(work), "--projects", "P-001"]), 0)
            sv = shared_vaults / "P-001_甲公司知识库"
            sp = shared_pkgs / "P-001_甲公司_初筛包"
            self.assertTrue((sv / batch_kb.RELEASE_RECEIPT_REL).is_file())
            self.assertTrue((shared_root / "_hub/registry/releases.jsonl").is_file())
            # kb_relink recreated aliases at destination, and source link inside vault now points to shared pkg!
            src_md = (sv / "02_源资料/10_净化原文/产品资料/产品资料-手册.md").read_text(encoding="utf-8")
            self.assertIn(sp.name, urllib.parse.unquote(src_md))

            # Anti-overwrite protection: if shared vault has newer published_at, release refuses unless --force-merge
            rec_path = sv / batch_kb.RECEIPT_REL
            rec = json.loads(rec_path.read_text(encoding="utf-8"))
            rec["published_at"] = "2099-01-01T00:00:00"
            rec_path.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(SystemExit):
                batch_kb.main(["release", "--work-root", str(work), "--projects", "P-001"])

            # Cleanup only deletes run/_working for released P-001
            self.assertEqual(batch_kb.main(["cleanup", "--work-root", str(work)]), 0)
            self.assertFalse((work / "projects/P-001/run").exists())
            self.assertTrue((work / "projects/P-1002/run").exists())
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["状态"], "已发布共享")

    def test_stop_file_and_need_human_classification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            raw = root / "P-001_测试"
            make_pdf(raw / "产品.pdf", pages=2, landscape=False, text="ok " * 20)
            mock_script = root / "mock_agent.py"
            mock_script.write_text(MOCK_AGENT_CODE, encoding="utf-8")

            batch_kb.main(["init", "--work-root", str(work), "--raw-root", str(root), "--skills-dir", str(SKILLS_ROOT)])
            tasks = batch_kb.load_tasks(work)
            batch_kb.update_task(work, tasks, "P-001", 负责人="测试员")
            cfg = json.loads((work / batch_kb.CONFIG_NAME).read_text(encoding="utf-8"))
            cfg["agent_type"] = "generic_json"
            cfg["agent_cmd"] = [sys.executable, str(mock_script)]
            (work / batch_kb.CONFIG_NAME).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            # Place STOP file -> prep must stop before calling AI
            (work / batch_kb.STOP_FILE).write_text("", encoding="utf-8")
            batch_kb.main(["prep", "--work-root", str(work)])
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["状态"], "待预估")
            (work / batch_kb.STOP_FILE).unlink()

            batch_kb.main(["prep", "--work-root", str(work)])
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["状态"], "待审阶段1")
            self.assertFalse((work / "reports/01_建库预估总表.md").exists())

            p1_plan = work / "projects/P-001/run/04_知识库构建/stage1-plan.json"
            ap = root / "ap.json"
            ap.write_text(
                json.dumps({
                    "schema": "batch-approval.v1", "approved_by": "测试", "approved_at": "2026-12-07T14:25:00",
                    "evidence": "确认", "projects": {"P-001": {"project_id": "P-001", "plan_digest": sha(p1_plan), "mode": "极速版", "fallback_mineru": False, "d_decisions": []}},
                }),
                encoding="utf-8",
            )
            old_env = os.environ.get("MOCK_MODE")
            os.environ["MOCK_MODE"] = "need_human"
            try:
                batch_kb.main(["build", "--work-root", str(work), "--approval", str(ap)])
            finally:
                if old_env is None:
                    os.environ.pop("MOCK_MODE", None)
                else:
                    os.environ["MOCK_MODE"] = old_env
            row = batch_kb.load_tasks(work)["P-001"]
            self.assertEqual(row["状态"], "需人处理")
            self.assertEqual(row["问题类别"], "官网")
            self.assertTrue((work / "reports/03_批量建库报告.md").is_file())
            self.assertTrue((work / "reports/publish-selection.csv").is_file())

    def test_build_auto_release_and_cleanup_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            shared_root = root / "shared_share"
            shared_vaults = shared_root / "01_Obsidian知识库"
            shared_pkgs = shared_root / "02_初筛包归档"
            profile_path = root / "storage-profile.json"
            profile_path.write_text(
                json.dumps({
                    "shared_vault_root": str(shared_vaults),
                    "shared_package_root": str(shared_pkgs),
                    "shared_registry_dir": str(shared_root / "_hub/registry"),
                    "max_reducto_pages_per_batch": 500,
                    "max_reducto_pages_per_project": 200,
                }, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            raw_root = root / "raw"
            make_pdf(raw_root / "P-001_甲公司/产品.pdf", pages=2, landscape=False, text="ok " * 20)
            make_pdf(raw_root / "P-002_乙公司/产品.pdf", pages=2, landscape=False, text="ok " * 20)

            mock_script = root / "mock_agent.py"
            mock_script.write_text(MOCK_AGENT_CODE, encoding="utf-8")

            batch_kb.main([
                "init", "--work-root", str(work), "--raw-root", str(raw_root),
                "--skills-dir", str(SKILLS_ROOT), "--storage-profile", str(profile_path),
            ])
            cfg = json.loads((work / batch_kb.CONFIG_NAME).read_text(encoding="utf-8"))
            cfg["agent_type"] = "generic_json"
            cfg["agent_cmd"] = [sys.executable, str(mock_script)]
            (work / batch_kb.CONFIG_NAME).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            batch_kb.main(["prep", "--work-root", str(work), "--submitted-by", "测试员"])

            # Pre-seed a newer shared vault for P-002 so auto-release blocks P-002 without affecting P-001
            p2_newer = shared_vaults / "P-002_乙公司知识库" / batch_kb.RECEIPT_REL
            p2_newer.parent.mkdir(parents=True, exist_ok=True)
            p2_newer.write_text(
                json.dumps({"build_id": "old", "build_stage": "full", "published_at": "2099-01-01T00:00:00"}, ensure_ascii=False),
                encoding="utf-8",
            )

            p1_plan = work / "projects/P-001/run/04_知识库构建/stage1-plan.json"
            p2_plan = work / "projects/P-002/run/04_知识库构建/stage1-plan.json"
            ap = root / "ap.json"
            ap.write_text(
                json.dumps({
                    "schema": "batch-approval.v1", "approved_by": "测试员", "approved_at": "2026-12-07T17:30:00",
                    "evidence": "确认开跑",
                    "projects": {
                        "P-001": {"project_id": "P-001", "plan_digest": sha(p1_plan), "mode": "极速版", "fallback_mineru": False, "d_decisions": []},
                        "P-002": {"project_id": "P-002", "plan_digest": sha(p2_plan), "mode": "极速版", "fallback_mineru": False, "d_decisions": []},
                    },
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            rc = batch_kb.main(["build", "--work-root", str(work), "--approval", str(ap), "--auto-release"])
            self.assertEqual(rc, 0)

            tasks = batch_kb.load_tasks(work)
            self.assertEqual(tasks["P-001"]["状态"], "已发布共享")
            self.assertFalse((work / "projects/P-001/run").exists())
            self.assertFalse((work / "projects/P-001/_working").exists())
            self.assertTrue((shared_vaults / "P-001_甲公司知识库" / batch_kb.RELEASE_RECEIPT_REL).is_file())

            # P-002 was blocked from overwriting a newer shared vault and kept safely on local disk
            self.assertEqual(tasks["P-002"]["状态"], "需人处理")
            self.assertEqual(tasks["P-002"]["问题类别"], "发布拦截")
            self.assertTrue((work / "projects/P-002/run").is_dir())

            report_md = (work / "reports/03_批量建库报告.md").read_text(encoding="utf-8")
            self.assertIn("批量建库与发布报告", report_md)
            self.assertIn("✅ 成功并已发布共享：**1**", report_md)
            self.assertIn("🔴 失败/需处理：**1**", report_md)
            self.assertIn("✅ 已发布共享", report_md)

            # Batch webpages, approvals, and reports are also archived under <shared_root>/03_批量建库记录/<batch>/
            batch_dirs = list((shared_root / "03_批量建库记录").iterdir())
            self.assertEqual(len(batch_dirs), 1)
            bdir = batch_dirs[0]
            self.assertIn("测试员", bdir.name)
            for expected_name in (
                batch_kb.CONFIRM_HTML,
                batch_kb.SUMMARY_MD,
                "batch-approval.json",
                batch_kb.REPORT_MD,
                batch_kb.RELEASE_LOG,
            ):
                self.assertTrue((bdir / expected_name).is_file(), f"missing shared batch file: {expected_name}")

    def test_init_shared_root_and_default_work_root(self) -> None:
        dw = batch_kb.default_work_root()
        self.assertTrue(str(dw).endswith("workspace"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            empty_shared = root / "brand_new_share"
            empty_shared.mkdir()  # Empty shared root without 01_Obsidian知识库 or 02_初筛包归档 yet
            raw_root = root / "raw"
            make_pdf(raw_root / "P-001_丙公司/手册.pdf", pages=2, landscape=False, text="ok " * 20)

            rc = batch_kb.main([
                "init", "--work-root", str(work), "--raw-root", str(raw_root),
                "--skills-dir", str(SKILLS_ROOT),
                "--shared-root", str(empty_shared),
                "--drive-map", "K:=\\\\192.0.2.10\\kb-share",
            ])
            self.assertEqual(rc, 0)
            prof = storage_utils.load_storage_profile(work / batch_kb.STORAGE_PROFILE_NAME)
            self.assertEqual(prof.shared_vault_root, str(empty_shared / "01_Obsidian知识库"))
            self.assertEqual(prof.shared_package_root, str(empty_shared / "02_初筛包归档"))
            self.assertEqual(prof.shared_batch_reports_root, str(empty_shared / "03_批量建库记录"))
            self.assertEqual(prof.drive_mappings.get("K:"), "\\\\192.0.2.10\\kb-share")


def write_csv(path: Path, rows: list[list[str]]) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["项目ID", "公司名", "官网", "负责人", "原始资料", "模式"])
        w.writerows(rows)
    return path


class SafetyFixTests(unittest.TestCase):
    def test_init_refuses_unsafe_ids_and_ids_reused_for_other_materials(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            raw1, raw2 = root / "甲", root / "乙"
            raw1.mkdir()
            raw2.mkdir()
            first = write_csv(root / "a.csv", [["P-001", "甲公司", "", "优化师A", str(raw1), "极速版"]])
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(first)]), 0)
            # Same ID, same materials: a rerun is fine.
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(first)]), 0)

            reused = write_csv(root / "b.csv", [["P-001", "乙公司", "", "优化师B", str(raw2), "极速版"]])
            with self.assertRaises(SystemExit) as ctx:
                batch_kb.main(["init", "--work-root", str(work), "--csv", str(reused)])
            self.assertIn("P-001 已在这个工作区里", str(ctx.exception))
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["原始资料"], str(raw1.resolve()))

            unsafe = write_csv(root / "c.csv", [["../../outside", "坏编号", "", "优化师C", str(raw2), "极速版"]])
            with self.assertRaises(SystemExit):
                batch_kb.main(["init", "--work-root", str(work), "--csv", str(unsafe)])
            self.assertNotIn("../../outside", batch_kb.load_tasks(work))
            with self.assertRaises(SystemExit):
                batch_kb.proj_paths({"work_root": str(work)}, "../../outside")

    def test_safe_rmtree_never_leaves_its_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inside, outside = root / "project" / "run", root / "outside"
            inside.mkdir(parents=True)
            outside.mkdir()
            for bad in (outside, root / "project" / ".." / "outside", root / "project"):
                with self.assertRaises(SystemExit):
                    batch_kb.safe_rmtree(bad, root / "project")
            self.assertTrue(outside.is_dir())
            batch_kb.safe_rmtree(inside, root / "project")
            self.assertFalse(inside.exists())

    def _stage1_project(self, root: Path) -> tuple[Path, Path]:
        work = root / "work"
        raw = root / "raw"
        raw.mkdir()
        csv_in = write_csv(root / "p.csv", [["P-001", "甲公司", "", "优化师A", str(raw), "极速版"]])
        batch_kb.main(["init", "--work-root", str(work), "--csv", str(csv_in), "--skills-dir", str(SKILLS_ROOT)])
        build = work / "projects/P-001/run" / batch_kb.BUILD_DIR
        build.mkdir(parents=True)
        plan = build / "stage1-plan.json"
        plan.write_text(json.dumps({"summary": {"reducto_pages": 5}}), encoding="utf-8")
        (work / "projects/P-001" / batch_kb.CARD_NAME).write_text("# 确认卡\n", encoding="utf-8")
        cfg = json.loads((work / batch_kb.CONFIG_NAME).read_text(encoding="utf-8"))
        cfg["max_reducto_pages_per_project"] = 10
        (work / batch_kb.CONFIG_NAME).write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        return work, plan

    def _approval(self, path: Path, project: dict) -> Path:
        path.write_text(json.dumps({"schema": "batch-approval.v1", "approved_by": "优化师A", "evidence": "确认开跑",
                                    "projects": {"P-001": {"project_id": "P-001", "mode": "极速版", "fallback_mineru": False,
                                                           "d_decisions": [], **project}}}, ensure_ascii=False), encoding="utf-8")
        return path

    def test_approval_without_plan_fingerprint_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, _ = self._stage1_project(root)
            ap = self._approval(root / "ap.json", {"plan_digest": ""})
            self.assertEqual(batch_kb.main(["build", "--work-root", str(work), "--approval", str(ap)]), 0)
            row = batch_kb.load_tasks(work)["P-001"]
            self.assertEqual(row["状态"], "待审阶段1")
            self.assertEqual(row["问题类别"], "计划指纹缺失")

    def test_reducto_cap_counts_rescued_d_files(self) -> None:
        """The plan summary says 5 Reducto pages; the approved D file adds 9, so 14 > cap 10 must stop."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, plan = self._stage1_project(root)
            ap = self._approval(root / "ap.json", {"plan_digest": sha(plan),
                                                   "d_decisions": [{"item_id": "d-cat", "decision": "keep"}]})
            calls: list[list[str]] = []

            def fake_run_json(cmd: list[str], timeout: int = 600):
                calls.append(cmd)
                if "status" in cmd:
                    return {"stage": "stage1_plan"}, ""
                return {"effective_pages": {"reducto_pages": 14}}, ""

            from unittest import mock
            with mock.patch.object(batch_kb, "run_json", fake_run_json):
                self.assertEqual(batch_kb.main(["build", "--work-root", str(work), "--approval", str(ap)]), 0)
            dry = next(c for c in calls if "apply-plan" in c)
            self.assertIn("--dry-run", dry)
            self.assertIn("--express", dry)
            self.assertTrue(Path(dry[dry.index("--d-decisions") + 1]).is_file())
            row = batch_kb.load_tasks(work)["P-001"]
            self.assertEqual(row["问题类别"], "费用")
            self.assertIn("14 页", row["需人处理"])

    def test_shared_package_sync_drops_withdrawn_files_but_keeps_original_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dst = root / "local_pkg", root / "shared_pkg"
            for rel in ("A-原文保留/a.pdf", "审计记录/package-manifest.json"):
                (src / rel).parent.mkdir(parents=True, exist_ok=True)
                (src / rel).write_text(rel, encoding="utf-8")
            (dst / "A-原文保留").mkdir(parents=True)
            (dst / "A-原文保留/withdrawn.pdf").write_text("old", encoding="utf-8")
            alias = dst / "审计记录/按知识库名字/产品资料-手册.pdf"
            alias.parent.mkdir(parents=True)
            alias.write_text("alias", encoding="utf-8")

            removed = batch_kb._copy_package_without_hardlinks(src, dst)
            self.assertEqual(removed, ["A-原文保留/withdrawn.pdf"])
            self.assertFalse((dst / "A-原文保留/withdrawn.pdf").exists())
            self.assertTrue((dst / "A-原文保留/a.pdf").is_file())
            self.assertTrue(alias.is_file())

    def test_media_group_keeps_earlier_stricter_judgements(self) -> None:
        d_items = [{"item_id": f"m{i}", "name": f"{i}.jpg", "folder": "现场图", "suffix": ".jpg"} for i in range(1, 5)]
        groups = confirm_page.group_d_items(d_items, {"m2": {"decision": "drop", "reason": "模糊废片"},
                                                      "m3": {"decision": "ask_client", "reason": "有人物"}})
        media = next(g for g in groups if g["group_kind"] == "media_folder")
        self.assertEqual({x["item_id"] for x in media["items"]}, {"m1", "m4"})
        singles = {g["items"][0]["item_id"]: g["default_decision"] for g in groups if g["group_kind"] == "document"}
        self.assertEqual(singles, {"m2": "drop", "m3": "ask_client"})

    def test_canonical_unc_prefix_stands_in_for_unresolved_shared_drive(self) -> None:
        profile = storage_utils.StorageProfile(shared_vault_root="Q:\\01_Obsidian知识库",
                                               shared_package_root="Q:\\02_初筛包归档",
                                               canonical_unc_prefix="\\\\192.0.2.10\\kb-share")
        from unittest import mock
        with mock.patch.object(storage_utils, "_wnet_unc_for_drive", return_value=None):
            self.assertEqual(storage_utils.to_canonical_path("Q:\\02_初筛包归档\\P-001", profile),
                             "\\\\192.0.2.10\\kb-share\\02_初筛包归档\\P-001")
            # A drive that is not the shared root's is left alone.
            self.assertNotIn("kb-share", storage_utils.to_canonical_path("R:\\other", profile))

    def test_safe_rmtree_and_cleanup_refuse_windows_junction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            base = work / "projects" / "P-001"
            pkg = base / "02_初筛包"
            run_link = base / "run"
            pkg.mkdir(parents=True)
            (pkg / "a.txt").write_text("important", encoding="utf-8")

            try:
                if os.name == "nt":
                    proc = subprocess.run(
                        ["cmd", "/c", "mklink", "/J", str(run_link), str(pkg)],
                        capture_output=True, text=True,
                    )
                    if proc.returncode != 0:
                        self.skipTest(f"mklink /J unavailable: {proc.stderr or proc.stdout}")
                else:
                    os.symlink(pkg, run_link)

                cfg = {"work_root": str(work)}
                with self.assertRaises(SystemExit):
                    batch_kb.safe_rmtree(run_link, base, allowed_names={"run", "_working"})
                with self.assertRaises(SystemExit):
                    batch_kb._cleanup_project(cfg, "P-001")
                self.assertEqual((pkg / "a.txt").read_text(encoding="utf-8"), "important")
            finally:
                if run_link.exists() or os.path.islink(run_link):
                    try:
                        os.rmdir(run_link)
                    except OSError:
                        if os.path.islink(run_link):
                            os.unlink(run_link)

    def test_init_and_package_ok_detect_changed_raw_materials(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            raw = root / "raw_p1"
            raw.mkdir()
            (raw / "v1.txt").write_text("version 1", encoding="utf-8")
            csv_in = write_csv(root / "p.csv", [["P-001", "甲公司", "", "优化师A", str(raw), "极速版"]])
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(csv_in), "--skills-dir", str(SKILLS_ROOT)]), 0)
            # Same materials: re-init succeeds.
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(csv_in)]), 0)

            # Mutate raw materials -> re-init must stop instead of silently reusing stale project.
            (raw / "v2.txt").write_text("version 2", encoding="utf-8")
            with self.assertRaises(SystemExit) as ctx:
                batch_kb.main(["init", "--work-root", str(work), "--csv", str(csv_in)])
            self.assertIn("内容已变化", str(ctx.exception))

            # package_ok must return False if screened_raw_fingerprint differs from current raw_dir.
            cfg = batch_kb.load_config(work)
            p = batch_kb.proj_paths(cfg, "P-001")
            manifest = p["package"] / "审计记录" / "package-manifest.json"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text('{"files": []}', encoding="utf-8")
            p["verify_cache"].write_text(
                json.dumps({"manifest_sha256": batch_kb.sha256_file(manifest), "verified": True, "raw_fingerprint": "old-fp"}),
                encoding="utf-8",
            )
            batch_kb._save_project_state(p, {"screened_raw_fingerprint": "old-fp"})
            self.assertFalse(batch_kb.package_ok(cfg, "P-001", raw_dir=raw))

    def test_new_batch_gets_fresh_shared_archive_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            shared = root / "shared"
            raw1, raw2 = root / "raw1", root / "raw2"
            raw1.mkdir()
            raw2.mkdir()
            (raw1 / "a.txt").write_text("a", encoding="utf-8")
            (raw2 / "b.txt").write_text("b", encoding="utf-8")

            c1 = write_csv(root / "b1.csv", [["P-001", "甲公司", "", "张三", str(raw1), "极速版"]])
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(c1), "--shared-root", str(shared)]), 0)
            cfg = batch_kb.load_config(work)
            batch1_reports = batch_kb._batch_reports_dir(cfg, cfg["current_batch"])
            batch1_reports.mkdir(parents=True, exist_ok=True)
            (batch1_reports / batch_kb.REPORT_MD).write_text("# batch 1\n", encoding="utf-8")
            dst1 = batch_kb._sync_reports_to_shared(cfg, submitter="张三")
            self.assertIsNotNone(dst1)
            assert dst1 is not None
            self.assertTrue((dst1 / batch_kb.REPORT_MD).is_file())

            # Resuming the same unchanged batch keeps the same batch_archive_name.
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(c1)]), 0)
            self.assertEqual(batch_kb.load_config(work).get("batch_archive_name"), dst1.name)

            # Adding a new project (new batch) clears batch_archive_name and mints a fresh archive dir.
            c2 = write_csv(root / "b2.csv", [["P-002", "乙公司", "", "张三", str(raw2), "极速版"]])
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(c2)]), 0)
            self.assertNotIn("batch_archive_name", batch_kb.load_config(work))
            cfg2 = batch_kb.load_config(work)
            batch2_reports = batch_kb._batch_reports_dir(cfg2, cfg2["current_batch"])
            batch2_reports.mkdir(parents=True, exist_ok=True)
            (batch2_reports / batch_kb.REPORT_MD).write_text("# batch 2\n", encoding="utf-8")
            dst2 = batch_kb._sync_reports_to_shared(cfg2, submitter="张三")
            self.assertIsNotNone(dst2)
            assert dst2 is not None
            self.assertNotEqual(dst1, dst2)
            self.assertIn("# batch 1", (dst1 / batch_kb.REPORT_MD).read_text(encoding="utf-8"))
            self.assertIn("# batch 2", (dst2 / batch_kb.REPORT_MD).read_text(encoding="utf-8"))

    def test_release_failure_does_not_delete_withdrawn_shared_package_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            shared = root / "shared"
            raw = root / "raw"
            raw.mkdir()
            c1 = write_csv(root / "p.csv", [["P-001", "甲公司", "", "优化师A", str(raw), "极速版"]])
            self.assertEqual(batch_kb.main([
                "init", "--work-root", str(work), "--csv", str(c1),
                "--skills-dir", str(SKILLS_ROOT), "--shared-root", str(shared),
            ]), 0)
            cfg = batch_kb.load_config(work)
            tasks = batch_kb.load_tasks(work)
            p = batch_kb.proj_paths(cfg, "P-001")
            # Local package (new version without old.pdf) & valid local vault.
            (p["package"] / "A-原文保留").mkdir(parents=True)
            (p["package"] / "A-原文保留" / "new.pdf").write_text("new", encoding="utf-8")
            (p["package"] / "审计记录").mkdir(parents=True)
            (p["package"] / "审计记录" / "package-manifest.json").write_text("{}", encoding="utf-8")
            (p["run"] / batch_kb.BUILD_DIR).mkdir(parents=True)
            (p["run"] / batch_kb.BUILD_DIR / "校验结果.json").write_text('{"verified": true}', encoding="utf-8")

            local_vault = Path(cfg["staged_vault_root"]) / "P-001_甲公司知识库"
            (local_vault / "05_数据与审核" / "50_运行记录").mkdir(parents=True)
            (local_vault / batch_kb.RECEIPT_REL).write_text(
                json.dumps({"build_id": "b-2", "published_at": "2026-12-08T10:00:00"}), encoding="utf-8"
            )

            # Existing shared vault + shared package containing old.pdf (withdrawn in new package).
            profile = storage_utils.load_storage_profile(Path(cfg["storage_profile"]))
            shared_vault = Path(profile.shared_vault_root) / local_vault.name
            (shared_vault / "05_数据与审核" / "50_运行记录").mkdir(parents=True)
            (shared_vault / batch_kb.RECEIPT_REL).write_text(
                json.dumps({"build_id": "b-1", "published_at": "2026-12-07T10:00:00"}), encoding="utf-8"
            )
            shared_pkg = Path(profile.shared_package_root) / "P-001_甲公司_初筛包"
            (shared_pkg / "A-原文保留").mkdir(parents=True)
            withdrawn_file = shared_pkg / "A-原文保留" / "old.pdf"
            withdrawn_file.write_text("still linked by old vault", encoding="utf-8")

            from unittest import mock

            def fail_publish(cmd, **_kwargs):
                if any("publish_vault.py" in str(x) for x in cmd):
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="模拟网络中断")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with mock.patch.object(batch_kb, "kb_stage", return_value={"stage": "done"}), \
                 mock.patch.object(batch_kb, "_check_vault_links", return_value=(0, 0)), \
                 mock.patch.object(batch_kb.subprocess, "run", side_effect=fail_publish):
                with self.assertRaises(SystemExit) as ctx:
                    batch_kb._release_one(cfg, tasks, "P-001", profile)
                self.assertIn("合并发布到已有共享库失败", str(ctx.exception))

            self.assertTrue(withdrawn_file.is_file())
            # Nothing from the failed release stays on the share.
            self.assertFalse((shared_pkg / "A-原文保留" / "new.pdf").exists())
            self.assertFalse(any(p.name.startswith(".bak_") for p in shared_pkg.parent.iterdir()))

    def test_cleanup_refuses_junctioned_project_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            outside = root / "outside"
            (outside / "run").mkdir(parents=True)
            (outside / "run" / "keep.txt").write_text("outside data", encoding="utf-8")
            (work / "projects").mkdir(parents=True)
            proj_link = work / "projects" / "P-001"
            try:
                if os.name == "nt":
                    proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(proj_link), str(outside)],
                                          capture_output=True)
                    if proc.returncode != 0:
                        self.skipTest("mklink /J unavailable")
                else:
                    os.symlink(outside, proj_link)
                with self.assertRaises(SystemExit) as ctx:
                    batch_kb._cleanup_project({"work_root": str(work)}, "P-001")
                self.assertIn("junction", str(ctx.exception))
                self.assertEqual((outside / "run" / "keep.txt").read_text(encoding="utf-8"), "outside data")
            finally:
                if os.path.lexists(proj_link):
                    try:
                        os.rmdir(proj_link)
                    except OSError:
                        os.unlink(proj_link)

    def test_each_init_is_its_own_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            raws = {}
            for pid in ("P-001", "P-002"):
                raws[pid] = root / pid
                raws[pid].mkdir()
                (raws[pid] / "a.txt").write_text(pid, encoding="utf-8")
            c1 = write_csv(root / "b1.csv", [["P-001", "甲公司", "", "张三", str(raws["P-001"]), "极速版"]])
            c2 = write_csv(root / "b2.csv", [["P-002", "乙公司", "", "张三", str(raws["P-002"]), "极速版"]])

            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(c1)]), 0)
            first = batch_kb.load_config(work)["current_batch"]
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(c2)]), 0)
            second = batch_kb.load_config(work)["current_batch"]
            self.assertNotEqual(first, second)
            tasks = batch_kb.load_tasks(work)
            self.assertEqual(batch_kb.selected_pids(tasks, set(), second), ["P-002"])
            self.assertEqual(batch_kb.selected_pids(tasks, set(), first), ["P-001"])
            self.assertEqual(batch_kb.selected_pids(tasks, set(), ""), ["P-001", "P-002"])
            with self.assertRaises(SystemExit):
                batch_kb.main(["status", "--work-root", str(work), "--batch", "no-such-batch"])

            # Re-importing to resume moves a project into the new batch, unless it is already published.
            batch_kb.update_task(work, tasks, "P-002", 状态="已发布共享")
            both = write_csv(root / "b3.csv", [
                ["P-001", "甲公司", "", "张三", str(raws["P-001"]), "极速版"],
                ["P-002", "乙公司", "", "张三", str(raws["P-002"]), "极速版"],
            ])
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(both)]), 0)
            third = batch_kb.load_config(work)["current_batch"]
            self.assertEqual(batch_kb.selected_pids(batch_kb.load_tasks(work), set(), third), ["P-001"])

    def _release_fixture(self, root: Path) -> tuple[dict, dict, object, Path, Path]:
        work, shared, raw = root / "work", root / "shared", root / "raw"
        raw.mkdir()
        c1 = write_csv(root / "p.csv", [["P-001", "甲公司", "", "优化师A", str(raw), "极速版"]])
        batch_kb.main(["init", "--work-root", str(work), "--csv", str(c1),
                       "--skills-dir", str(SKILLS_ROOT), "--shared-root", str(shared)])
        cfg = batch_kb.load_config(work)
        p = batch_kb.proj_paths(cfg, "P-001")
        (p["package"] / "A-原文保留").mkdir(parents=True)
        (p["package"] / "A-原文保留" / "same.pdf").write_text("NEW content", encoding="utf-8")
        (p["package"] / "A-原文保留" / "added.pdf").write_text("added", encoding="utf-8")
        (p["run"] / batch_kb.BUILD_DIR).mkdir(parents=True)
        local_vault = Path(cfg["staged_vault_root"]) / "P-001_甲公司知识库"
        (local_vault / "05_数据与审核" / "50_运行记录").mkdir(parents=True)
        (local_vault / batch_kb.RECEIPT_REL).write_text(
            json.dumps({"build_id": "b-2", "published_at": "2026-12-08T10:00:00"}), encoding="utf-8")
        (local_vault / "page.md").write_text("new page", encoding="utf-8")
        profile = storage_utils.load_storage_profile(Path(cfg["storage_profile"]))
        return cfg, batch_kb.load_tasks(work), profile, Path(profile.shared_vault_root), Path(profile.shared_package_root)

    def test_first_release_failure_leaves_no_half_published_folders(self) -> None:
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            cfg, tasks, profile, vault_root, pkg_root = self._release_fixture(Path(tmp))

            def fail_relink(cmd, **_kwargs):
                code = 1 if any("kb_relink.py" in str(x) for x in cmd) else 0
                return subprocess.CompletedProcess(cmd, code, stdout="", stderr="模拟中断")

            with mock.patch.object(batch_kb, "kb_stage", return_value={"stage": "done"}), \
                 mock.patch.object(batch_kb, "_check_vault_links", return_value=(0, 0)), \
                 mock.patch.object(batch_kb.subprocess, "run", side_effect=fail_relink):
                with self.assertRaises(SystemExit):
                    batch_kb._release_one(cfg, tasks, "P-001", profile)
            self.assertEqual(list(vault_root.iterdir()), [])
            self.assertEqual(list(pkg_root.iterdir()), [])

            # A leftover folder without any receipt is refused instead of being merged into.
            (vault_root / "P-001_甲公司知识库" / "junk").mkdir(parents=True)
            with mock.patch.object(batch_kb, "kb_stage", return_value={"stage": "done"}), \
                 mock.patch.object(batch_kb, "_check_vault_links", return_value=(0, 0)):
                with self.assertRaises(SystemExit) as ctx:
                    batch_kb._release_one(cfg, tasks, "P-001", profile)
            self.assertIn("半成品", str(ctx.exception))

    def test_first_release_failure_restores_preexisting_package_and_aliases(self) -> None:
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            cfg, tasks, profile, vault_root, pkg_root = self._release_fixture(Path(tmp))
            pkg = pkg_root / "P-001_甲公司_初筛包"
            (pkg / "A-原文保留").mkdir(parents=True)
            (pkg / "A-原文保留" / "same.pdf").write_text("OLD content", encoding="utf-8")
            alias_dir = pkg / "审计记录" / "按知识库名字"
            alias_dir.mkdir(parents=True)
            (alias_dir / "旧快捷.pdf").write_text("old alias", encoding="utf-8")

            def relink_makes_alias_then_fails(cmd, **_kwargs):
                if any("kb_relink.py" in str(x) for x in cmd):
                    (alias_dir / "新快捷.pdf").write_text("new alias", encoding="utf-8")
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="模拟中断")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with mock.patch.object(batch_kb, "kb_stage", return_value={"stage": "done"}), \
                 mock.patch.object(batch_kb, "_check_vault_links", return_value=(0, 0)), \
                 mock.patch.object(batch_kb.subprocess, "run", side_effect=relink_makes_alias_then_fails):
                with self.assertRaises(SystemExit):
                    batch_kb._release_one(cfg, tasks, "P-001", profile)
            self.assertEqual((pkg / "A-原文保留" / "same.pdf").read_text(encoding="utf-8"), "OLD content")
            self.assertFalse((pkg / "A-原文保留" / "added.pdf").exists())
            self.assertEqual(sorted(f.name for f in alias_dir.iterdir()), ["旧快捷.pdf"])
            self.assertEqual(list(vault_root.iterdir()), [])
            self.assertEqual(sorted(p.name for p in pkg_root.iterdir()), ["P-001_甲公司_初筛包"])

    def test_existing_release_failure_follows_single_project_update_rule(self) -> None:
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            cfg, tasks, profile, vault_root, pkg_root = self._release_fixture(Path(tmp))
            shared_vault = vault_root / "P-001_甲公司知识库"
            (shared_vault / "05_数据与审核" / "50_运行记录").mkdir(parents=True)
            receipt = shared_vault / batch_kb.RECEIPT_REL
            receipt.write_text(json.dumps({"build_id": "b-1", "published_at": "2026-12-07T10:00:00"}), encoding="utf-8")
            (shared_vault / "page.md").write_text("old page", encoding="utf-8")
            shared_pkg = pkg_root / "P-001_甲公司_初筛包" / "A-原文保留"
            shared_pkg.mkdir(parents=True)
            (shared_pkg / "same.pdf").write_text("OLD content", encoding="utf-8")
            (shared_pkg / "withdrawn.pdf").write_text("withdrawn", encoding="utf-8")
            lock_seen_by_publish: list[bool] = []
            publish_ok = {"value": False}

            def run(cmd, **_kwargs):
                if any("publish_vault.py" in str(x) for x in cmd):
                    lock_seen_by_publish.append((shared_vault / "05_数据与审核/70_构建状态/.vault.lock").exists())
                    if not publish_ok["value"]:
                        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="模拟发布失败")
                    (shared_vault / "page.md").write_text("new page", encoding="utf-8")
                    receipt.write_text(json.dumps({"build_id": "b-2", "published_at": "2026-12-08T13:00:00"}), encoding="utf-8")
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="模拟链接修复失败")

            patches = (mock.patch.object(batch_kb, "kb_stage", return_value={"stage": "done"}),
                       mock.patch.object(batch_kb, "_check_vault_links", return_value=(0, 0)),
                       mock.patch.object(batch_kb.subprocess, "run", side_effect=run))
            with patches[0], patches[1], patches[2]:
                # 1) publish_vault.py fails: the shared package is not touched at all.
                with self.assertRaises(SystemExit):
                    batch_kb._release_one(cfg, tasks, "P-001", profile)
                self.assertEqual((shared_pkg / "same.pdf").read_text(encoding="utf-8"), "OLD content")
                self.assertFalse((shared_pkg / "added.pdf").exists())

                # 2) publish succeeds, relink fails: vault and package are the new version; withdrawn files stay.
                publish_ok["value"] = True
                with self.assertRaises(SystemExit) as ctx:
                    batch_kb._release_one(cfg, tasks, "P-001", profile)
                self.assertIn("链接修复失败", str(ctx.exception))
                self.assertEqual((shared_pkg / "same.pdf").read_text(encoding="utf-8"), "NEW content")
                self.assertTrue((shared_pkg / "added.pdf").is_file())
                self.assertTrue((shared_pkg / "withdrawn.pdf").is_file())

                # 3) A rerun of the same build is not blocked by the newer published_at it left behind.
                with self.assertRaises(SystemExit) as ctx:
                    batch_kb._release_one(cfg, tasks, "P-001", profile)
                self.assertIn("链接修复失败", str(ctx.exception))
            self.assertEqual(lock_seen_by_publish, [False, False, False])  # publish_vault.py can take the lock
            self.assertFalse(any(p.name.startswith(".bak_") for p in pkg_root.iterdir()))

    def test_confirm_page_shows_ai_fallback_when_reducto_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html_path = confirm_page.build_batch_confirm_html(
                [{
                    "project_id": "P-001", "company": "示例", "mode": "极速版",
                    "reducto_ok": False, "mineru_pages": 3, "reducto_pages": 0, "ai_pages": 9,
                    "plan_digest": "abc123", "d_groups": [],
                }],
                Path(tmp) / "confirm.html",
                {"max_reducto_pages_per_batch": 10, "max_reducto_pages_per_project": 5},
            )
            html_text = html_path.read_text(encoding="utf-8")
            self.assertIn("AI 自处理", html_text)
            self.assertIn("本机未配 Reducto API", html_text)
            self.assertIn("看图页会发给当前使用的 AI 服务", html_text)
            self.assertNotIn("不传云端", html_text)
            self.assertIn('"reducto_pages": 0', html_text)

    def test_website_candidate_discovery_confirm_and_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            raw = root / "raw"
            raw.mkdir()
            c1 = write_csv(root / "p.csv", [["P-001", "甲公司", "", "优化师A", str(raw), "极速版"]])
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(c1), "--skills-dir", str(SKILLS_ROOT)]), 0)
            cfg = batch_kb.load_config(work)
            tasks = batch_kb.load_tasks(work)
            p = batch_kb.proj_paths(cfg, "P-001")
            (p["run"] / batch_kb.BUILD_DIR).mkdir(parents=True)
            (p["run"] / batch_kb.BUILD_DIR / "stage1-plan.json").write_text('{"summary": {"reducto_pages": 0}}', encoding="utf-8")
            (p["run"] / "kb-config.json").write_text(json.dumps({"project_id": "P-001", "company": "甲公司", "websites": []}, ensure_ascii=False), encoding="utf-8")
            p["card"].write_text("# 确认卡\n", encoding="utf-8")

            # Candidate found by web search only (not verified in materials) -> defaults to skip in HTML.
            (p["run"] / batch_kb.BUILD_DIR / batch_kb.WEBSITE_CANDIDATE).write_text(
                json.dumps({
                    "candidate_url": "example-candidate.com",
                    "source": "web_search",
                    "evidence": "仅网上搜到，资料未佐证",
                    "verified_in_materials": False,
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            rows = batch_kb._collect_stage1_summary(cfg, tasks, ["P-001"])
            self.assertEqual(rows[0]["website_info"]["candidate_url"], "https://example-candidate.com")
            self.assertFalse(rows[0]["website_info"]["verified_in_materials"])
            html_text = (work / "reports" / batch_kb.CONFIRM_HTML).read_text(encoding="utf-8")
            self.assertIn("https://example-candidate.com", html_text)
            self.assertIn("仅网上搜索，资料无佐证", html_text)
            self.assertIn("改成别的网址", html_text)

            # Applying confirmed website syncs tasks.csv and run/kb-config.json.
            batch_kb._apply_confirmed_website(
                work, tasks, "P-001", p,
                {"website_action": "custom", "website_url": "www.confirmed-client.com"},
            )
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["官网"], "https://www.confirmed-client.com")
            kb_cfg = json.loads((p["run"] / "kb-config.json").read_text(encoding="utf-8"))
            self.assertEqual(kb_cfg["websites"], [{"url": "https://www.confirmed-client.com", "role": "primary"}])

            # Selecting skip clears website in tasks.csv and kb-config.json.
            batch_kb._apply_confirmed_website(
                work, tasks, "P-001", p,
                {"website_action": "skip", "website_url": ""},
            )
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["官网"], "")
            kb_cfg = json.loads((p["run"] / "kb-config.json").read_text(encoding="utf-8"))
            self.assertEqual(kb_cfg["websites"], [])

    def test_release_and_reports_are_isolated_by_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            shared = root / "shared"
            raw1, raw2 = root / "raw1", root / "raw2"
            raw1.mkdir()
            raw2.mkdir()
            (raw1 / "a.txt").write_text("a", encoding="utf-8")
            (raw2 / "b.txt").write_text("b", encoding="utf-8")

            c1 = write_csv(root / "b1.csv", [["P-001", "甲公司", "", "张三", str(raw1), "极速版"]])
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(c1), "--shared-root", str(shared)]), 0)
            b1 = batch_kb.load_config(work)["current_batch"]

            # Batch 1 produces report & shared publish-selection.csv with P-001 marked 发布=是.
            self.assertEqual(batch_kb.main(["report", "--work-root", str(work)]), 0)
            for sel_path in (
                work / "reports" / batch_kb.PUBLISH_CSV,
                batch_kb._batch_reports_dir(batch_kb.load_config(work), b1) / batch_kb.PUBLISH_CSV,
            ):
                with sel_path.open(encoding="utf-8-sig", newline="") as fh:
                    rows = list(csv.DictReader(fh))
                rows[0]["发布"] = "是"
                with sel_path.open("w", encoding="utf-8-sig", newline="") as fh:
                    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                    w.writeheader()
                    w.writerows(rows)

            batch_kb._append_release_record(batch_kb.load_config(work), {
                "project_id": "P-001", "batch_id": b1, "broken_links": 0, "wiki_broken": 0,
            })
            batch_kb._sync_reports_to_shared(batch_kb.load_config(work), batch_id=b1)

            # Import Batch 2 (P-002) and generate Batch 2's shared archive folder.
            c2 = write_csv(root / "b2.csv", [["P-002", "乙公司", "", "张三", str(raw2), "极速版"]])
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(c2)]), 0)
            b2 = batch_kb.load_config(work)["current_batch"]
            self.assertNotEqual(b1, b2)

            # Before Batch 2 has generated its own reports, syncing must not copy Batch 1's global reports.
            cfg2 = batch_kb.load_config(work)
            dst2 = batch_kb._sync_reports_to_shared(cfg2, batch_id=b2)
            self.assertIsNotNone(dst2)
            assert dst2 is not None
            for fname in (batch_kb.REPORT_MD, batch_kb.REPORT_JSON, batch_kb.PUBLISH_CSV, batch_kb.RELEASE_LOG):
                self.assertFalse((dst2 / fname).exists(), f"Batch 2 inherited Batch 1's {fname}")

            # A previously contaminated Batch 2 archive is scrubbed of generated report files, while
            # unrelated files in that archive are preserved.
            for fname in (batch_kb.REPORT_MD, batch_kb.PUBLISH_CSV, batch_kb.RELEASE_LOG):
                (dst2 / fname).write_text("stale Batch 1 content", encoding="utf-8")
            sentinel = dst2 / "manual-note.txt"
            sentinel.write_text("keep", encoding="utf-8")
            batch_kb._sync_reports_to_shared(cfg2, batch_id=b2)
            for fname in (batch_kb.REPORT_MD, batch_kb.PUBLISH_CSV, batch_kb.RELEASE_LOG):
                self.assertFalse((dst2 / fname).exists(), f"stale generated file was not removed: {fname}")
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")

            # Even though work/reports/publish-selection.csv still has P-001 marked 是 from Batch 1,
            # `release --from-selection` for Batch 2 must NOT pick up P-001.
            with self.assertRaises(SystemExit) as ctx:
                batch_kb.main(["release", "--work-root", str(work), "--from-selection"])
            self.assertIn("当前批次的 publish-selection.csv", str(ctx.exception))

            # Explicit `--projects P-001` without `--batch` must also be rejected when P-001 belongs to Batch 1.
            with self.assertRaises(SystemExit) as ctx2:
                batch_kb.main(["release", "--work-root", str(work), "--projects", "P-001"])
            self.assertIn("不在当前批次", str(ctx2.exception))

            # Generate Batch 2's report so Batch 2 gets its own shared archive directory.
            self.assertEqual(batch_kb.main(["report", "--work-root", str(work)]), 0)
            cfg_now = batch_kb.load_config(work)
            b1_dir = cfg_now["batch_archive_map"][b1]
            b2_dir = cfg_now["batch_archive_map"][b2]
            self.assertNotEqual(b1_dir, b2_dir)

            batch_kb._append_release_record(batch_kb.load_config(work), {
                "project_id": "P-002", "batch_id": b2, "broken_links": 0, "wiki_broken": 0,
            })
            batch_kb._sync_reports_to_shared(batch_kb.load_config(work), batch_id=b2)
            b1_log = (shared / "03_批量建库记录" / b1_dir / batch_kb.RELEASE_LOG).read_text(encoding="utf-8")
            b2_log = (shared / "03_批量建库记录" / b2_dir / batch_kb.RELEASE_LOG).read_text(encoding="utf-8")
            all_log = (work / "reports" / batch_kb.RELEASE_LOG).read_text(encoding="utf-8")
            self.assertIn('"project_id": "P-001"', b1_log)
            self.assertNotIn('"project_id": "P-002"', b1_log)
            self.assertIn('"project_id": "P-002"', b2_log)
            self.assertNotIn('"project_id": "P-001"', b2_log)
            self.assertEqual(len(all_log.splitlines()), 2)

            # Re-running `report --batch <b1>` updates Batch 1's own archive folder, NOT Batch 2's!
            self.assertEqual(batch_kb.main(["report", "--work-root", str(work), "--batch", b1]), 0)
            b1_shared_json = json.loads((shared / "03_批量建库记录" / b1_dir / batch_kb.REPORT_JSON).read_text(encoding="utf-8"))
            b2_shared_json = json.loads((shared / "03_批量建库记录" / b2_dir / batch_kb.REPORT_JSON).read_text(encoding="utf-8"))
            self.assertEqual([r["项目ID"] for r in b1_shared_json["projects"]], ["P-001"])
            self.assertEqual([r["项目ID"] for r in b2_shared_json["projects"]], ["P-002"])

            # The explicit all-batches report has its own archive and does not overwrite either batch archive.
            self.assertEqual(batch_kb.main(["report", "--work-root", str(work), "--batch", "all"]), 0)
            all_cfg = batch_kb.load_config(work)
            all_dir = all_cfg["all_batches_archive_name"]
            self.assertNotIn(all_dir, (b1_dir, b2_dir))
            all_shared_json = json.loads((shared / "03_批量建库记录" / all_dir / batch_kb.REPORT_JSON).read_text(encoding="utf-8"))
            self.assertEqual([r["项目ID"] for r in all_shared_json["projects"]], ["P-001", "P-002"])


class InPlaceRecordTests(unittest.TestCase):
    def test_shared_record_review_uses_local_handoff(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "source"
            raw.mkdir()
            (raw / "spec.txt").write_text("Example specification", encoding="utf-8")
            (raw / "网站SEO知识库.txt").write_text("客户自己的产品与知识库内容", encoding="utf-8")
            pid = "P-001"
            cfg = {"work_root": str(root / "work"), "skills_dir": str(SKILLS_ROOT),
                   "_records": {pid: str(root / "record")}}
            p = batch_kb.proj_paths(cfg, pid)
            row = {"原始资料": str(raw), "公司名": "示例甲", "负责人": "优化师", "模式": "极速版"}
            self.assertTrue(batch_kb.run_screen_scan(cfg, pid, row, p)[0])

            def review(cfg, pid, row, label, prompt):
                self.assertNotIn(str(p["package"]), prompt)
                if label == "review_brief":
                    brief_text = (p["working"] / "screen-brief.md").read_text(encoding="utf-8")
                    snip_text = (p["working"] / "screen-snippets.md").read_text(encoding="utf-8")
                    self.assertIn("spec.txt", brief_text)
                    self.assertIn("必须读内容逐一复核", brief_text)
                    self.assertIn("客户自己的产品与知识库内容", snip_text)
                    seo_id = next(
                        line.split("|")[0].lstrip("- ").strip()
                        for line in brief_text.splitlines()
                        if "网站SEO知识库.txt" in line and "suspect_seo_ops" in line
                    )
                    (p["working"] / "screen-decisions.jsonl").write_text(json.dumps({
                        "item_id": seo_id, "decision": "A", "reason_code": "reviewed",
                        "reason_note": "读内容确认为客户知识库，纳入",
                    }, ensure_ascii=False) + "\n", encoding="utf-8")
                else:
                    self.assertTrue((p["run"] / batch_kb.BUILD_DIR / "stage1-plan.json").is_file())
                    (p["working"] / "stage1-card.pending.md").write_text("确认卡", encoding="utf-8")
                return {"status": "done", "summary": "", "human_action": ""}

            with patch.object(batch_kb, "run_agent", side_effect=review):
                result = batch_kb.review_shared_record(cfg, pid, row, p)
            self.assertEqual(result["status"], "done", result)
            self.assertIn("预演页数", p["card"].read_text(encoding="utf-8"))

    def test_profile_project_archive_root_and_batch_reports_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "old-profile.json"
            old.write_text(json.dumps({"shared_vault_root": "\\\\192.0.2.10\\kb\\01_Obsidian知识库"}), encoding="utf-8")
            prof = storage_utils.load_storage_profile(old)
            self.assertEqual(prof.project_archive_root, "")
            self.assertEqual(prof.resolved_batch_reports_root(), Path("\\\\192.0.2.10\\kb\\03_批量建库记录"))
            prof.project_archive_root = "\\\\192.0.2.10\\kb\\SEO-Runs"
            storage_utils.save_storage_profile(old, prof)
            again = storage_utils.load_storage_profile(old)
            self.assertEqual(again.resolved_batch_reports_root(), Path("\\\\192.0.2.10\\kb\\SEO-Runs\\_批量建库记录"))
            again.shared_batch_reports_root = "\\\\192.0.2.10\\kb\\自定义"
            self.assertEqual(again.resolved_batch_reports_root(), Path("\\\\192.0.2.10\\kb\\自定义"))

    def test_init_new_roots_are_stored_as_unc(self) -> None:
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            c1 = write_csv(root / "p.csv", [["P-001", "甲公司", "", "张三", str(raw), "极速版"]])
            work = root / "work"
            with mock.patch.object(batch_kb, "match_project_folder", return_value=("甲公司", [])):
                self.assertEqual(batch_kb.main([
                    "init", "--work-root", str(work), "--csv", str(c1),
                    "--vault-root", "Z:\\知识库\\示例库", "--runs-root", "Z:\\SEO-Runs",
                    "--drive-map", "Z:=\\\\192.0.2.10\\example-share",
                ]), 0)
            prof = storage_utils.load_storage_profile(work / batch_kb.STORAGE_PROFILE_NAME)
            self.assertEqual(prof.shared_vault_root, "\\\\192.0.2.10\\example-share\\知识库\\示例库")
            self.assertEqual(prof.project_archive_root, "\\\\192.0.2.10\\example-share\\SEO-Runs")
            self.assertEqual(prof.shared_package_root, "")
            self.assertEqual(prof.resolved_batch_reports_root(), Path("\\\\192.0.2.10\\example-share\\SEO-Runs\\_批量建库记录"))
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["项目文件夹"], "甲公司")

            # A mapped drive with no known UNC stops instead of writing a drive letter into shared records.
            work2 = root / "work2"
            with mock.patch.object(storage_utils, "_wnet_unc_for_drive", return_value=None), \
                 mock.patch.object(batch_kb, "_local_drive", return_value=False):
                with self.assertRaises(SystemExit) as ctx:
                    batch_kb.main(["init", "--work-root", str(work2), "--csv", str(c1), "--vault-root", "Q:\\知识库\\组"])
            self.assertIn("--drive-map Q:", str(ctx.exception))
            self.assertFalse((work2 / batch_kb.STORAGE_PROFILE_NAME).exists())

    def test_legacy_shared_root_still_works_but_points_to_new_options(self) -> None:
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            c1 = write_csv(root / "p.csv", [["P-001", "甲公司", "", "张三", str(raw), "极速版"]])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                batch_kb.main(["init", "--work-root", str(root / "work"), "--csv", str(c1), "--shared-root", str(root / "s")])
            self.assertIn("--vault-root", out.getvalue())
            prof = storage_utils.load_storage_profile(root / "work" / batch_kb.STORAGE_PROFILE_NAME)
            self.assertEqual(prof.project_archive_root, "")
            # Legacy layout: no SEO-Runs folder is chosen and the package stays on this computer.
            self.assertEqual(batch_kb.load_tasks(root / "work")["P-001"]["项目文件夹"], "")

    def test_project_folder_column_is_added_and_matched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            work.mkdir()
            with (work / batch_kb.TASKS_NAME).open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["项目ID", "公司名", "官网", "负责人", "原始资料", "模式", "跳过", "状态"])
                w.writerow(["P-001", "示例甲科技有限公司", "", "张三", str(root / "65.示例甲科技有限公司"), "极速版", "否", "待预估"])
                w.writerow(["P-002", "示例乙企业", "", "张三", str(root / "示例乙企业"), "极速版", "否", "待预估"])
                w.writerow(["P-003", "新客户", "", "张三", str(root / "新客户资料"), "极速版", "否", "待预估"])
            tasks = batch_kb.load_tasks(work)
            self.assertEqual(tasks["P-001"]["项目文件夹"], "")
            runs = root / "SEO-Runs"
            for name in ("65.示例甲科技有限公司客户提供知识库", "示例乙企业知识库", "示例乙企业 SEO", "_批量建库记录", "其他公司"):
                (runs / name).mkdir(parents=True)
            profile = storage_utils.StorageProfile(project_archive_root=str(runs))
            batch_kb.assign_project_folders(work, tasks, profile, sorted(tasks))
            again = batch_kb.load_tasks(work)
            self.assertEqual(again["P-001"]["项目文件夹"], "65.示例甲科技有限公司客户提供知识库")
            self.assertEqual(again["P-002"]["项目文件夹"], batch_kb.FOLDER_UNSURE)
            self.assertEqual(again["P-002"]["状态"], "需人处理")
            self.assertIn("示例乙企业知识库", again["P-002"]["需人处理"])
            self.assertEqual(again["P-003"]["项目文件夹"], "新客户")
            header = (work / batch_kb.TASKS_NAME).read_text(encoding="utf-8-sig").splitlines()[0]
            self.assertIn("项目文件夹", header)
            # A folder the optimizer filled in by hand is kept.
            again["P-002"]["项目文件夹"] = "示例乙企业知识库"
            batch_kb.assign_project_folders(work, again, profile, ["P-002"])
            self.assertEqual(again["P-002"]["项目文件夹"], "示例乙企业知识库")

    # ---- 原位初筛记录：prep ----

    FAKE_SCREEN = r'''
import csv, hashlib, json, os, sys
from pathlib import Path
args = sys.argv[1:]
cmd = args[0]
def opt(name):
    vals = [args[i + 1] for i, a in enumerate(args) if a == name]
    return vals[0] if vals else ""
rec = Path(opt("--record"))
with open(os.environ["FAKE_CALLS"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"cmd": cmd, "argv": args}, ensure_ascii=False) + "\n")
if cmd == "scan":
    src = Path(opt("--source"))
    rec.mkdir(parents=True, exist_ok=True)
    rows = []
    for f in sorted(src.rglob("*")):
        if f.is_file():
            rel = f.relative_to(src).as_posix()
            tmp = f.name.startswith("~$")
            rows.append({"编号": "src-" + hashlib.sha256(rel.casefold().encode()).hexdigest()[:16], "根目录": "R1",
                         "相对位置": rel, "文件名": f.name, "类别": "E" if tmp else "A",
                         "原因代码": "temp_file" if tmp else "default"})
    rows.append({"编号": "src-order", "根目录": "R1", "相对位置": "x/PI-001.pdf", "文件名": "PI-001.pdf", "类别": "E", "原因代码": "order_finance"})
    rows.append({"编号": "src-dddd", "根目录": "R1", "相对位置": "x/a.rar", "文件名": "a.rar", "类别": "D", "原因代码": "unsupported_archive"})
    with (rec / "初筛清单.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (rec / "初筛设置.json").write_text(json.dumps({"schema": "screen-record.v1", "roots": {"R1": str(src)}}, ensure_ascii=False), encoding="utf-8")
    (rec / "初筛说明.md").write_text("# 初筛说明\n", encoding="utf-8")
    print(json.dumps({"files": len(rows), "A": sum(r["类别"] == "A" for r in rows), "D": 1, "E": sum(r["类别"] == "E" for r in rows),
                      "archives": 1, "unpacked": 0, "legacy_matched": 0, "warnings": []}))
elif cmd == "check":
    bad = os.environ.get("FAKE_CHECK") == "fail"
    print(json.dumps({"verified": not bad, "problems": ["A 类文件不见了：x.pdf"] if bad else []}, ensure_ascii=False))
else:
    print("{}")
'''

    FAKE_AGENT = r'''
import json, os, sys
from pathlib import Path
prompt = sys.stdin.read()
base = Path(os.environ["BATCH_KB_PROJECT_BASE"])
with open(os.environ["FAKE_CALLS"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"cmd": "agent", "label": os.environ["BATCH_KB_LABEL"], "brief": "brief --record" in prompt,
                         "plan": "kb_next.py plan" in prompt, "package": os.environ["BATCH_KB_PACKAGE"]}, ensure_ascii=False) + "\n")
build = base / "run" / "04_知识库构建"
build.mkdir(parents=True, exist_ok=True)
(build / "stage1-plan.json").write_text(json.dumps({"summary": {"mineru_pages": 3}}), encoding="utf-8")
(base / "阶段1确认卡.md").write_text("# 确认卡\n", encoding="utf-8")
Path(os.environ["BATCH_KB_RESULT_FILE"]).write_text(json.dumps({"status": "done", "stage": "stage1_plan", "summary": "初筛复核与阶段1完成", "human_action": ""}, ensure_ascii=False), encoding="utf-8")
'''

    def _record_workspace(self, root: Path, rows: list[list[str]]) -> tuple[Path, Path, Path]:
        skills = root / "skills"
        scripts = skills / "compile-enterprise-knowledge" / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "screen_sources.py").write_text(self.FAKE_SCREEN, encoding="utf-8")
        (scripts / "kb_next.py").write_text('import json\nprint(json.dumps({"stage": "stage1_plan", "gate": "human_approval"}))\n', encoding="utf-8")
        (scripts / "kb_common.py").write_text('VAULT_LOCK = ".vault.lock"\n\ndef vault_lock(vault, what):\n    return True\n', encoding="utf-8")
        agent = root / "agent.py"
        agent.write_text(self.FAKE_AGENT, encoding="utf-8")
        runs = root / "SEO-Runs"
        runs.mkdir()
        work = root / "work"
        profile_path = root / "storage-profile.json"
        storage_utils.save_storage_profile(profile_path, storage_utils.StorageProfile(
            shared_vault_root=str(root / "知识库" / "组"), project_archive_root=str(runs)))
        c1 = write_csv(root / "p.csv", rows)
        self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(c1), "--skills-dir", str(skills),
                                        "--storage-profile", str(profile_path)]), 0)
        cfg = json.loads((work / batch_kb.CONFIG_NAME).read_text(encoding="utf-8"))
        cfg.update(agent_type="generic_json", agent_cmd=[sys.executable, str(agent)])
        (work / batch_kb.CONFIG_NAME).write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        calls = root / "calls.jsonl"
        os.environ["FAKE_CALLS"] = str(calls)
        self.addCleanup(os.environ.pop, "FAKE_CALLS", None)
        return work, runs, calls

    @staticmethod
    def _calls(calls: Path) -> list[dict]:
        return [json.loads(x) for x in calls.read_text(encoding="utf-8").splitlines()] if calls.is_file() else []

    @staticmethod
    def _snapshot(folder: Path) -> list[tuple[str, int, int, str]]:
        return [(f.relative_to(folder).as_posix(), f.stat().st_size, f.stat().st_mtime_ns, sha(f))
                for f in sorted(folder.rglob("*")) if f.is_file()]

    def test_prep_dry_run_shows_scan_and_one_agent_round(self) -> None:
        import contextlib
        import io
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "原始资料" / "甲公司"
            raw.mkdir(parents=True)
            (raw / "画册.pdf").write_text("pdf", encoding="utf-8")
            work, runs, _ = self._record_workspace(root, [["P-001", "甲公司", "", "张三", str(raw), "极速版"]])
            old_pkg = runs / "甲公司" / "02_初筛包-20261202补充"
            (old_pkg / "审计记录").mkdir(parents=True)
            (old_pkg / "审计记录" / "package-manifest.json").write_text("{}", encoding="utf-8")
            (runs / "甲公司" / "02_初筛包-无清单").mkdir()
            labels: list[str] = []

            def fake_agent(cfg, pid, row, label, prompt):
                labels.append(label)
                self.assertIn("brief --record", prompt)
                self.assertIn("kb_next.py plan", prompt)
                return {"status": "dry_run", "stage": "", "summary": "", "human_action": ""}

            out = io.StringIO()
            with mock.patch.object(batch_kb, "run_agent", side_effect=fake_agent), contextlib.redirect_stdout(out):
                self.assertEqual(batch_kb.main(["prep", "--work-root", str(work), "--dry-run"]), 0)
            self.assertEqual(labels, ["screen_plan"])
            text = out.getvalue()
            self.assertIn("[scan]", text)
            self.assertIn(str(runs / "甲公司" / "02_初筛记录"), text)
            self.assertIn(f"--legacy-package {subprocess.list2cmdline([str(old_pkg)])}", text)
            self.assertNotIn("02_初筛包-无清单", text)
            self.assertFalse((runs / "甲公司" / "02_初筛记录").exists())
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["项目文件夹"], "甲公司")

    def test_prep_screens_in_place_then_runs_one_agent_round(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw1, raw2 = root / "原始资料" / "甲公司", root / "原始资料" / "乙公司"
            for raw in (raw1, raw2):
                (raw / "画册").mkdir(parents=True)
                (raw / "画册" / "产品.pdf").write_text("pdf", encoding="utf-8")
                (raw / "~$临时.docx").write_text("tmp", encoding="utf-8")
            work, runs, calls = self._record_workspace(root, [
                ["P-001", "甲公司", "", "张三", str(raw1), "极速版"],
                ["P-002", "乙公司", "", "张三", str(raw2), "极速版"],
            ])
            before = {r: self._snapshot(r) for r in (raw1, raw2)}

            self.assertEqual(batch_kb.main(["screen", "--work-root", str(work), "--projects", "P-001"]), 0)
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["状态"], "初筛完成")
            self.assertFalse(any(c["cmd"] == "agent" for c in self._calls(calls)))

            self.assertEqual(batch_kb.main(["prep", "--work-root", str(work)]), 0)
            tasks = batch_kb.load_tasks(work)
            self.assertEqual(tasks["P-001"]["状态"], "待审阶段1")
            self.assertEqual(tasks["P-002"]["状态"], "待审阶段1")
            calls_now = self._calls(calls)
            scans = [c for c in calls_now if c["cmd"] == "scan"]
            agents = [c for c in calls_now if c["cmd"] == "agent"]
            self.assertEqual(len(scans), 2)  # P-001 was already screened by `screen`
            self.assertEqual(sorted(a["label"] for a in agents), ["screen_plan", "screen_plan"])
            self.assertTrue(all(a["brief"] and a["plan"] for a in agents))
            rec1 = runs / "甲公司" / "02_初筛记录"
            self.assertIn(str(rec1), {a["package"] for a in agents})
            self.assertTrue((rec1 / "初筛清单.csv").is_file())
            cfg = batch_kb.load_config(work)
            batch_kb.attach_records(cfg, tasks)
            p = batch_kb.proj_paths(cfg, "P-001")
            self.assertTrue(p["record"])
            self.assertEqual(p["package"], rec1)
            self.assertIn("record_sha256", json.loads(p["verify_cache"].read_text(encoding="utf-8")))
            self.assertFalse((p["base"] / "02_初筛包").exists())
            self.assertEqual({r: self._snapshot(r) for r in (raw1, raw2)}, before)
            # Batch records go to SEO-Runs\_批量建库记录.
            self.assertTrue(any((runs / "_批量建库记录").iterdir()))
            page = (work / "reports" / batch_kb.CONFIRM_HTML).read_text(encoding="utf-8")
            self.assertIn('"screen_info": {"A": 1, "D": 1, "E": 2', page)
            self.assertIn("订单/财务单据", page)
            self.assertIn("临时文件", page)
            self.assertIn((rec1 / "初筛说明.md").as_uri(), page)
            self.assertIn("初筛：A 纳入", page)

            # Rerun: verified record is cached, the card exists, so neither scan nor agent runs again.
            self.assertEqual(batch_kb.main(["prep", "--work-root", str(work)]), 0)
            self.assertEqual(self._calls(calls), calls_now)

            # New raw material means a rescan and a fresh stage-1 round.
            (raw2 / "20261209补充").mkdir()
            (raw2 / "20261209补充" / "新资料.pdf").write_text("new", encoding="utf-8")
            self.assertEqual(batch_kb.main(["prep", "--work-root", str(work), "--projects", "P-002"]), 0)
            later = self._calls(calls)
            self.assertEqual(len([c for c in later if c["cmd"] == "scan"]), 3)
            self.assertEqual(len([c for c in later if c["cmd"] == "agent"]), 3)

    def test_prep_record_check_failure_and_unsure_folder_need_a_person(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw1, raw2 = root / "原始资料" / "甲公司", root / "原始资料" / "示例乙"
            for raw in (raw1, raw2):
                raw.mkdir(parents=True)
                (raw / "a.pdf").write_text("a", encoding="utf-8")
            work, runs, calls = self._record_workspace(root, [
                ["P-001", "甲公司", "", "张三", str(raw1), "极速版"],
            ])
            for name in ("示例乙知识库", "示例乙SEO"):
                (runs / name).mkdir()
            c2 = write_csv(root / "p2.csv", [["P-002", "示例乙", "", "张三", str(raw2), "极速版"]])
            batch_kb.main(["init", "--work-root", str(work), "--csv", str(c2)])
            os.environ["FAKE_CHECK"] = "fail"
            self.addCleanup(os.environ.pop, "FAKE_CHECK", None)
            self.assertEqual(batch_kb.main(["prep", "--work-root", str(work), "--batch", "all"]), 0)
            tasks = batch_kb.load_tasks(work)
            self.assertEqual(tasks["P-001"]["状态"], "需人处理")
            self.assertIn("A 类文件不见了", tasks["P-001"]["需人处理"])
            self.assertEqual(tasks["P-002"]["状态"], "需人处理")
            self.assertEqual(tasks["P-002"]["问题类别"], "项目文件夹")
            self.assertIn("示例乙SEO", tasks["P-002"]["需人处理"])
            self.assertFalse(any(c["argv"][c["argv"].index("--project-id") + 1] == "P-002"
                                 for c in self._calls(calls) if c["cmd"] == "scan"))

    def test_local_old_package_keeps_old_flow_even_with_new_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "原始资料" / "甲公司"
            raw.mkdir(parents=True)
            work, runs, _ = self._record_workspace(root, [["P-001", "甲公司", "", "张三", str(raw), "极速版"]])
            cfg = batch_kb.load_config(work)
            batch_kb.attach_records(cfg, batch_kb.load_tasks(work))
            self.assertEqual(batch_kb.proj_paths(cfg, "P-001")["package"], runs / "甲公司" / "02_初筛记录")
            manifest = work / "projects" / "P-001" / "02_初筛包" / "审计记录" / "package-manifest.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text("{}", encoding="utf-8")
            p = batch_kb.proj_paths(cfg, "P-001")
            self.assertFalse(p["record"])
            self.assertEqual(p["package"], work / "projects" / "P-001" / "02_初筛包")
            self.assertFalse(batch_kb.proj_paths({"work_root": str(work)}, "P-001")["record"])

    # ---- 原位初筛记录：release ----

    def _released_record_project(self, root: Path) -> tuple[Path, Path, Path, Path]:
        raw = root / "原始资料" / "甲公司"
        raw.mkdir(parents=True)
        (raw / "产品.pdf").write_text("pdf", encoding="utf-8")
        work, runs, calls = self._record_workspace(root, [["P-001", "甲公司", "", "张三", str(raw), "极速版"]])
        self.assertEqual(batch_kb.main(["prep", "--work-root", str(work)]), 0)
        cfg = batch_kb.load_config(work)
        local_vault = Path(cfg["staged_vault_root"]) / "P-001_甲公司知识库"
        (local_vault / batch_kb.RECEIPT_REL).parent.mkdir(parents=True)
        (local_vault / batch_kb.RECEIPT_REL).write_text(json.dumps({"build_id": "b-1", "published_at": "2026-12-09T10:00:00"}), encoding="utf-8")
        (local_vault / "01_工作台").mkdir()
        (local_vault / "01_工作台" / "首页.md").write_text("# 首页\n", encoding="utf-8")
        return work, runs / "甲公司" / "02_初筛记录", root / "知识库" / "组" / local_vault.name, calls

    def _no_package_sync(self):
        from unittest import mock

        def boom(*_a, **_k):
            raise AssertionError("初筛记录不应被同步、撤回或重新链接")

        real_run = subprocess.run

        def guarded_run(cmd, *a, **k):
            if any("kb_relink.py" in str(x) for x in cmd):
                boom()
            return real_run(cmd, *a, **k)

        return [mock.patch.object(batch_kb, name, side_effect=boom)
                for name in ("_sync_package_new_files", "_prune_package_removed_files", "_restore_package")] + [
            mock.patch.object(batch_kb.subprocess, "run", side_effect=guarded_run),
            mock.patch.object(batch_kb, "kb_stage", return_value={"stage": "done"}),
        ]

    def test_release_record_project_copies_vault_only(self) -> None:
        import contextlib
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, record, target_vault, _ = self._released_record_project(root)
            before = self._snapshot(record)
            with contextlib.ExitStack() as stack:
                for patch in self._no_package_sync():
                    stack.enter_context(patch)
                stack.enter_context(mock.patch.object(batch_kb, "_check_vault_links", return_value=(0, 0)))
                self.assertEqual(batch_kb.main(["release", "--work-root", str(work), "--projects", "P-001", "--dry-run"]), 0)
                self.assertFalse(target_vault.exists())
                self.assertEqual(batch_kb.main(["release", "--work-root", str(work), "--projects", "P-001"]), 0)
            receipt = json.loads((target_vault / batch_kb.RELEASE_RECEIPT_REL).read_text(encoding="utf-8"))
            self.assertTrue(receipt["screen_record"])
            self.assertEqual(Path(receipt["shared_package"]), record)
            self.assertEqual(receipt["package_files_removed"], [])
            self.assertTrue((target_vault / "01_工作台" / "首页.md").is_file())
            self.assertEqual(self._snapshot(record), before)
            self.assertEqual(batch_kb.load_tasks(work)["P-001"]["状态"], "已发布共享")
            # Cleanup frees run/_working but never touches the record on the share.
            self.assertEqual(batch_kb.main(["cleanup", "--work-root", str(work)]), 0)
            self.assertEqual(self._snapshot(record), before)

    def test_failed_first_release_keeps_record_and_unverified_record_blocks_release(self) -> None:
        import contextlib
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, record, target_vault, _ = self._released_record_project(root)
            before = self._snapshot(record)
            links = iter([(0, 0), (2, 0)])  # fine locally, broken after copying to the share
            with contextlib.ExitStack() as stack:
                for patch in self._no_package_sync():
                    stack.enter_context(patch)
                stack.enter_context(mock.patch.object(batch_kb, "_check_vault_links", side_effect=lambda *_: next(links)))
                with self.assertRaises(SystemExit) as ctx:
                    batch_kb.main(["release", "--work-root", str(work), "--projects", "P-001"])
            self.assertIn("断链", str(ctx.exception))
            self.assertFalse(target_vault.exists())
            self.assertEqual(self._snapshot(record), before)

            os.environ["FAKE_CHECK"] = "fail"
            self.addCleanup(os.environ.pop, "FAKE_CHECK", None)
            with contextlib.ExitStack() as stack:
                for patch in self._no_package_sync():
                    stack.enter_context(patch)
                stack.enter_context(mock.patch.object(batch_kb, "_check_vault_links", return_value=(0, 0)))
                with self.assertRaises(SystemExit) as ctx2:
                    batch_kb.main(["release", "--work-root", str(work), "--projects", "P-001"])
            self.assertIn("没通过 check", str(ctx2.exception))
            self.assertFalse(target_vault.exists())

    def test_init_infers_share_root_and_group_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            share = Path(tmp) / "new_share"
            raw_root = share / "原始资料" / "批量测试-九组"
            (raw_root / "P-001_示例公司").mkdir(parents=True)
            (raw_root / "P-001_示例公司" / "a.txt").write_text("hello", encoding="utf-8")

            # 1. Empty share (only 原始资料 exists) + --group 九组 -> infers SEO-Runs & 知识库\九组
            work1 = Path(tmp) / "work1"
            self.assertEqual(batch_kb.main([
                "init", "--work-root", str(work1), "--raw-root", str(raw_root), "--group", "九组",
            ]), 0)
            prof1 = storage_utils.load_storage_profile(work1 / batch_kb.STORAGE_PROFILE_NAME)
            self.assertEqual(Path(prof1.project_archive_root), share / "SEO-Runs")
            self.assertEqual(Path(prof1.shared_vault_root), share / "知识库" / "九组")

            # 2. Only --raw-root (no --group / --vault-root / --runs-root) on empty 知识库 -> defaults to 知识库
            work2 = Path(tmp) / "work2"
            self.assertEqual(batch_kb.main([
                "init", "--work-root", str(work2), "--raw-root", str(raw_root),
            ]), 0)
            prof2 = storage_utils.load_storage_profile(work2 / batch_kb.STORAGE_PROFILE_NAME)
            self.assertEqual(Path(prof2.project_archive_root), share / "SEO-Runs")
            self.assertEqual(Path(prof2.shared_vault_root), share / "知识库")

            # 3. Existing single group folder under 知识库 -> automatically reused when --group omitted
            (share / "知识库" / "示例库").mkdir(parents=True)
            work3 = Path(tmp) / "work3"
            self.assertEqual(batch_kb.main([
                "init", "--work-root", str(work3), "--raw-root", str(raw_root),
            ]), 0)
            prof3 = storage_utils.load_storage_profile(work3 / batch_kb.STORAGE_PROFILE_NAME)
            self.assertEqual(Path(prof3.shared_vault_root), share / "知识库" / "示例库")

    def test_confirm_page_ask_client_hint_file_links_and_dynamic_pages(self) -> None:
        d_items = [
            {
                "item_id": "d-ext",
                "name": "什么是拆卸接头.doc",
                "folder": "科普",
                "suffix": ".doc",
                "pages": 0,
                "recommended_method": "local",
                "ask_client_hint": "请确认这是不是贵司自己的内容？",
                "file_path": r"\\share\raw\科普\什么是拆卸接头.doc",
                "file_uri": "file://share/raw/%E7%A7%91%E6%99%AE/%E4%BB%80%E4%B9%88%E6%98%AF%E6%8B%86%E5%8D%B8%E6%8E%A5%E5%A4%B4.doc",
            },
            {
                "item_id": "d-pdf",
                "name": "leadscloud_scan.pdf",
                "folder": "下载",
                "suffix": ".pdf",
                "pages": 12,
                "recommended_method": "reducto",
                "hint": "来源不确定",
                "file_path": r"\\share\raw\下载\leadscloud_scan.pdf",
                "file_uri": "file://share/raw/%E4%B8%8B%E8%BD%BD/leadscloud_scan.pdf",
            },
        ]
        groups = confirm_page.group_d_items(d_items, {})
        by_id = {g["items"][0]["item_id"]: g for g in groups}
        self.assertEqual(by_id["d-ext"]["default_decision"], "ask_client")
        self.assertEqual(by_id["d-ext"]["items"][0]["file_path"], r"\\share\raw\科普\什么是拆卸接头.doc")
        self.assertTrue(by_id["d-ext"]["items"][0]["file_uri"].startswith("file://"))
        self.assertEqual(by_id["d-pdf"]["default_decision"], "ask_client")
        self.assertEqual(by_id["d-pdf"]["pages"], 12)
        self.assertEqual(by_id["d-pdf"]["recommended_method"], "reducto")

        with tempfile.TemporaryDirectory() as tmp:
            out_html = Path(tmp) / "confirm.html"
            confirm_page.build_batch_confirm_html(
                [{
                    "project_id": "P-920",
                    "company": "示例科技",
                    "owner": "张三",
                    "mode": "极速版",
                    "status": "待审阶段1",
                    "plan_digest": "abc123",
                    "mineru_pages": 0,
                    "reducto_pages": 0,
                    "ai_pages": 0,
                    "reducto_unknown_pages": 0,
                    "card_uri": "file:///card.md",
                    "plan_uri": "file:///plan.md",
                    "d_groups": groups,
                }],
                out_html,
                {"max_reducto_pages_per_project": 200, "max_reducto_pages_per_batch": 500},
            )
            html = out_html.read_text(encoding="utf-8")
        self.assertIn("function projectPages(p, st)", html)
        self.assertIn("function copyPath(btn)", html)
        self.assertIn("下载查看", html)
        self.assertIn("打开原件", html)
        self.assertIn("复制路径", html)
        self.assertIn("leadscloud_scan.pdf", html)
        self.assertIn("什么是拆卸接头.doc", html)

    def test_review_shared_record_refreshes_brief_after_apply(self) -> None:
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            (raw / "a.txt").write_text("hello", encoding="utf-8")
            work = root / "work"
            rec = root / "record"
            rec.mkdir()
            (rec / "初筛清单.csv").write_text("item_id\n", encoding="utf-8")
            (rec / "初筛设置.json").write_text("{}", encoding="utf-8")
            base = work / "projects/P-001"
            run_dir = base / "run"
            (run_dir / batch_kb.BUILD_DIR).mkdir(parents=True)
            (run_dir / batch_kb.BUILD_DIR / "stage1-plan.json").write_text("{}", encoding="utf-8")
            (run_dir / batch_kb.BUILD_DIR / "stage1-plan.md").write_text("# plan\n", encoding="utf-8")
            p = {
                "base": base,
                "working": base / "_working",
                "run": run_dir,
                "package": rec,
                "card": base / batch_kb.CARD_NAME,
            }
            cfg = {"work_root": str(work), "skills_dir": str(SKILLS_ROOT)}
            row = {"项目ID": "P-001", "公司名": "甲公司", "官网": "", "负责人": "张三", "原始资料": str(raw)}
            events: list[str] = []

            def fake_run_json(cmd, timeout=600):
                if "screen_sources.py" in str(cmd[1]):
                    events.append(f"screen:{cmd[2]}")
                    if cmd[2] == "check":
                        return {"verified": True}, ""
                elif "kb_next.py" in str(cmd[1]):
                    events.append(f"kb_next:{cmd[2]}")
                    if cmd[2] == "apply-plan":
                        return {"effective_pages": {"mineru_pages": 0, "reducto_pages": 0, "ai_pages": 0}}, ""
                return {"ok": True}, ""

            def fake_run_agent(_cfg, _pid, _row, label, _prompt):
                events.append(f"agent:{label}")
                if label == "review_brief":
                    (p["working"] / "screen-decisions.jsonl").write_text('{"item_id":"1"}\n', encoding="utf-8")
                elif label == "review_plan":
                    (p["working"] / "stage1-card.pending.md").write_text("# card\n", encoding="utf-8")
                return {"status": "done"}

            with mock.patch.object(batch_kb, "run_json", side_effect=fake_run_json), \
                 mock.patch.object(batch_kb, "run_agent", side_effect=fake_run_agent):
                res = batch_kb.review_shared_record(cfg, "P-001", row, p)
            self.assertEqual(res["status"], "done", res)

            # brief must be called before review_brief AND refreshed after apply/summary before review_plan.
            brief_indices = [i for i, e in enumerate(events) if e == "screen:brief"]
            self.assertGreaterEqual(len(brief_indices), 2, events)
            self.assertLess(events.index("screen:apply"), brief_indices[-1], events)
            self.assertLess(brief_indices[-1], events.index("agent:review_plan"), events)

    def test_host_prepare_build_isolates_codex_from_shared_record(self) -> None:
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "共享" / "原始资料" / "甲公司"
            raw.mkdir(parents=True)
            (raw / "a.txt").write_text("hello", encoding="utf-8")
            rec = root / "共享" / "SEO-Runs" / "甲公司" / "02_初筛记录"
            (rec / "审计记录" / "按知识库名字").mkdir(parents=True)
            (rec / "初筛清单.csv").write_text("编号\n", encoding="utf-8")
            (rec / "初筛设置.json").write_text(json.dumps({"roots": {"R1": str(raw)}}), encoding="utf-8")
            (rec / "审计记录" / "按知识库名字" / "alias.txt").write_text("alias", encoding="utf-8")

            work = root / "work"
            base = work / "projects" / "P-001"
            run_dir = base / "run"
            (run_dir / batch_kb.BUILD_DIR).mkdir(parents=True)
            (run_dir / "kb-config.json").write_text(json.dumps({"websites": [{"url": "https://example.com"}]}), encoding="utf-8")
            (run_dir / batch_kb.BUILD_DIR / "run-info.json").write_text(
                json.dumps({"packages": [str((base / "_working" / "record_mirror").resolve())]}), encoding="utf-8"
            )
            p = {
                "base": base,
                "working": base / "_working",
                "run": run_dir,
                "package": rec,
                "card": base / batch_kb.CARD_NAME,
                "logs": base / "logs",
                "metrics": base / "logs" / "metrics.jsonl",
                "record": True,
            }
            cfg = {"work_root": str(work), "skills_dir": str(SKILLS_ROOT), "staged_vault_root": str(work / "vaults"), "agent_type": "codex"}
            row = {"项目ID": "P-001", "公司名": "甲公司", "官网": "https://example.com", "负责人": "张三", "原始资料": str(raw)}
            spec = {"approved_by": "优化师A", "evidence": "同意开跑", "mode": "极速版", "fallback_mineru": False}

            stages = iter([
                {"stage": "stage1_plan"},
                {"stage": "stage2_extract"},
                {"stage": "stage2_ocr", "mineru_missing": ["x1"]},
                {"stage": "stage2_ai_read"},
            ])
            host_cmds: list[list[str]] = []

            def fake_run_json(cmd, timeout=600):
                host_cmds.append(cmd)
                if "apply-plan" in cmd:
                    return {"effective_pages": {"mineru_pages": 11, "reducto_pages": 0}}, ""
                return next(stages), ""

            def fake_host_step(cmd, timeout=1800):
                host_cmds.append(cmd)
                return True, "ok"

            with mock.patch.object(batch_kb, "run_json", side_effect=fake_run_json), \
                 mock.patch.object(batch_kb, "_run_host_step", side_effect=fake_host_step):
                local_pkg, err = batch_kb._host_prepare_build(cfg, "P-001", p, spec, None)

            self.assertIsNone(err)
            self.assertEqual(local_pkg, p["working"] / "record_mirror")
            self.assertTrue((local_pkg / "初筛清单.csv").is_file())
            self.assertFalse((local_pkg / "审计记录" / "按知识库名字" / "alias.txt").exists())
            flat = [" ".join(c) for c in host_cmds]
            self.assertTrue(any("apply-plan" in s for s in flat))
            self.assertTrue(any("fetch_website.py" in s for s in flat))
            self.assertTrue(any("mineru_ocr.py" in s for s in flat))
            self.assertTrue(any("ai_read.py" in s for s in flat))

            # Codex build command must NOT include --add-dir for SMB raw_dir or SMB package.
            captured_cmd: list[str] = []
            captured_env: dict[str, str] = {}

            class DummyProc:
                returncode = 0
                def communicate(self, *_a, **_k):
                    return "", ""

            def fake_popen(cmd, **_kwargs):
                captured_cmd.extend(cmd)
                captured_env.update(_kwargs.get("env") or {})
                return DummyProc()

            prompt = batch_kb.build_prompt(cfg, row, p, True, "优化师A", "同意开跑", "极速版", False, None)
            self.assertNotIn("apply-plan --out", prompt)
            self.assertIn(str(local_pkg), prompt)

            with mock.patch.object(batch_kb, "resolve_agent", return_value=["codex"]), \
                 mock.patch.object(batch_kb.subprocess, "Popen", side_effect=fake_popen):
                batch_kb.run_agent(cfg, "P-001", row, "build1", prompt)

            self.assertNotIn(str(raw), captured_cmd)
            self.assertNotIn(str(rec), captured_cmd)
            self.assertEqual(captured_env.get("BATCH_KB_PACKAGE"), str(local_pkg))

            # Restoring run-info.json puts back the canonical shared record path.
            batch_kb._restore_run_info_package(p, None)
            restored = json.loads((run_dir / batch_kb.BUILD_DIR / "run-info.json").read_text(encoding="utf-8"))
            self.assertEqual(restored["packages"], [str(rec)])

    def test_website_max_pages_confirm_page_and_report_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_html = root / "confirm.html"
            confirm_page.build_batch_confirm_html(
                [{
                    "project_id": "P-930",
                    "company": "大站科技",
                    "owner": "张三",
                    "mode": "极速版",
                    "status": "待审阶段1",
                    "plan_digest": "digest930",
                    "mineru_pages": 0,
                    "reducto_pages": 0,
                    "ai_pages": 0,
                    "website_info": {"candidate_url": "https://www.bigsite.example", "source": "task_csv", "verified_in_materials": True},
                    "d_groups": [],
                }],
                out_html,
            )
            html = out_html.read_text(encoding="utf-8")
            self.assertIn("setSiteMaxPages", html)
            self.assertIn("大站 300 页", html)
            self.assertIn("超大站 500 页", html)
            self.assertIn("website_max_pages", html)

            work = root / "work"
            raw = root / "raw"
            raw.mkdir()
            (raw / "a.txt").write_text("a", encoding="utf-8")
            c1 = write_csv(root / "p.csv", [["P-930", "大站科技", "", "张三", str(raw), "极速版"]])
            self.assertEqual(batch_kb.main(["init", "--work-root", str(work), "--csv", str(c1)]), 0)
            cfg = batch_kb.load_config(work)
            tasks = batch_kb.load_tasks(work)
            p_info = batch_kb.proj_paths(cfg, "P-930")
            p_info["run"].mkdir(parents=True, exist_ok=True)
            cfg_file = p_info["run"] / "kb-config.json"
            cfg_file.write_text("{}", encoding="utf-8")
            batch_kb._apply_confirmed_website(work, tasks, "P-930", p_info, {
                "website_action": "use_candidate",
                "website_url": "https://www.bigsite.example",
                "website_max_pages": 300,
            })
            saved_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(saved_cfg["website_max_pages"], 300)

            web_dir = p_info["run"] / batch_kb.BUILD_DIR / "website"
            web_dir.mkdir(parents=True, exist_ok=True)
            (web_dir / "fetch-report.json").write_text(json.dumps({
                "fetched": 150, "max_pages": 150, "hit_page_limit": True, "remaining_urls": 85,
            }), encoding="utf-8")
            note = batch_kb._website_limit_note(p_info, None, {})
            self.assertIn("官网满 150 页上限", note)
            self.assertIn("85 个站内链接未抓", note)


class ClaimMachineTests(unittest.TestCase):
    """ADR-0004: with a 发号机, init takes company-wide numbers, writes 项目卡.json and progress cards."""

    def _init(self, root: Path, work: Path) -> None:
        profile = work / "storage-profile.json"
        storage_utils.save_storage_profile(profile, storage_utils.StorageProfile(
            shared_vault_root=str(root / "知识库" / "九组"), project_archive_root=str(root / "SEO-Runs")))
        rc = batch_kb.main(["init", "--work-root", str(work), "--raw-root", str(root / "原始资料" / "九组"),
                            "--skills-dir", str(SKILLS_ROOT), "--storage-profile", str(profile),
                            "--claim-root", str(root / "_发号机"), "--progress-root", str(root / "九组" / "_进度")])
        self.assertEqual(rc, 0)

    def test_init_claims_numbers_and_reuses_them(self) -> None:
        claim_id = batch_kb._compile_module(SKILLS_ROOT, "claim_id")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("示例甲客户提供知识库", "P-003_示例乙"):
                (root / "原始资料" / "九组" / name).mkdir(parents=True)
                (root / "原始资料" / "九组" / name / "a.txt").write_text("x", encoding="utf-8")
            claim_id.seed(root / "_发号机", "P-011")
            self._init(root, root / "work1")
            tasks = batch_kb.load_tasks(root / "work1")
            # P-003 is taken by the seed, so 示例乙 gets a fresh number instead of colliding
            self.assertEqual(sorted((t["公司名"], pid) for pid, t in tasks.items()), [("示例乙", "P-012"), ("示例甲", "P-013")])
            card = json.loads((root / "SEO-Runs" / "示例甲" / "02_初筛记录" / "项目卡.json").read_text(encoding="utf-8"))
            self.assertEqual(card["project_id"], "P-013")
            progress = sorted(p.name.split("__")[0] for p in (root / "九组" / "_进度").glob("*.json"))
            self.assertEqual(progress, ["P-012", "P-013"])
            # Another computer importing the same folders reuses the cards: no new numbers
            self._init(root, root / "work2")
            self.assertEqual(sorted(batch_kb.load_tasks(root / "work2")), ["P-012", "P-013"])
            self.assertEqual(len(list((root / "_发号机").glob("*.claim"))), 13)

    def test_progress_cards_without_progress_root_go_next_to_claim_machine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "原始资料" / "三组" / "示例丙").mkdir(parents=True)
            (root / "原始资料" / "三组" / "示例丙" / "a.txt").write_text("x", encoding="utf-8")
            work = root / "work"
            profile = work / "storage-profile.json"
            storage_utils.save_storage_profile(profile, storage_utils.StorageProfile(
                shared_vault_root=str(root / "知识库" / "三组"), project_archive_root=str(root / "SEO-Runs"), group="三组"))
            rc = batch_kb.main(["init", "--work-root", str(work), "--raw-root", str(root / "原始资料" / "三组"),
                                "--skills-dir", str(SKILLS_ROOT), "--storage-profile", str(profile),
                                "--claim-root", str(root / "_发号机")])
            self.assertEqual(rc, 0)
            self.assertEqual(storage_utils.load_storage_profile(profile).progress_root, str(root / "_进度" / "三组"))
            self.assertEqual([p.name.split("__")[0] for p in (root / "_进度" / "三组").glob("*.json")], ["P-001"])
            # An older workspace whose profile has a 发号机 but no progress_root still writes cards.
            prof = storage_utils.load_storage_profile(profile)
            prof.progress_root = ""
            self.assertEqual(batch_kb.effective_progress_root(prof, SKILLS_ROOT), str(root / "_进度" / "三组"))

    def test_init_migrates_fixed_legacy_id_or_refuses_ambiguous_claim(self):
        for occupied in (False, True):
            with self.subTest(occupied=occupied), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                raw = root / "原始资料" / "九组" / "P-017_示例甲"
                raw.mkdir(parents=True)
                (raw / "a.txt").write_text("x")
                work = root / "work"
                batch_kb.main(["init", "--work-root", str(work), "--raw-root", str(raw.parent)])
                tasks_file = work / batch_kb.TASKS_NAME
                before = tasks_file.read_bytes()
                claims = root / "_发号机"
                if occupied:
                    claims.mkdir()
                    (claims / "P-017.claim").touch()
                    with self.assertRaisesRegex(SystemExit, "旧号 P-017 已登记"):
                        self._init(root, work)
                    self.assertEqual(tasks_file.read_bytes(), before)
                    self.assertFalse(list((root / "SEO-Runs").rglob("项目卡.json")))
                else:
                    self._init(root, work)
                    self.assertTrue((claims / "P-017.claim").exists())
                    card = root / "SEO-Runs" / "示例甲" / "02_初筛记录" / "项目卡.json"
                    self.assertEqual(json.loads(card.read_text("utf-8"))["project_id"], "P-017")

    def test_init_skips_non_client_folders_and_claims_nothing_when_one_project_is_unclear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "原始资料" / "九组"
            for name in ("_归档", ".git", "新建文件夹", "空客户", "甲公司", "乙公司"):
                (raw / name).mkdir(parents=True)
            for name in ("_归档", ".git", "新建文件夹", "甲公司", "乙公司"):
                (raw / name / "a.txt").write_text("x", encoding="utf-8")
            (root / "SEO-Runs" / "乙公司").mkdir(parents=True)
            (root / "SEO-Runs" / "乙公司SEO").mkdir(parents=True)  # two candidate folders for 乙公司
            with self.assertRaises(SystemExit):
                self._init(root, root / "work")
            self.assertFalse(list((root / "_发号机").glob("*.claim")) if (root / "_发号机").exists() else [])
            self.assertFalse(list((root / "SEO-Runs").rglob("项目卡.json")))
            (root / "SEO-Runs" / "乙公司SEO").rmdir()
            self._init(root, root / "work")
            self.assertEqual(sorted(t["公司名"] for t in batch_kb.load_tasks(root / "work").values()), ["乙公司", "甲公司"])

    def test_release_hygiene_governance_counts_and_project_path_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "P-010_旺实知识库"
            state_dir = vault / "05_数据与审核" / "70_构建状态"
            confirm_dir = vault / "05_数据与审核" / "10_确认网页与反馈" / "交付客户"
            info_path = vault / "01_工作台" / "10_项目基础信息.md"
            state_dir.mkdir(parents=True)
            confirm_dir.mkdir(parents=True)
            info_path.parent.mkdir(parents=True)

            internal_dir = confirm_dir.parent / "内部决策"
            internal_dir.mkdir()
            (internal_dir / "待审决策页.html").write_text("<html></html>", encoding="utf-8")
            self.assertEqual(batch_kb._check_release_hygiene(vault, {"express_mode": True}), [])

            (confirm_dir / "旺实-客户确认页.html").write_text("<html></html>", encoding="utf-8")
            (state_dir / "governance-state.json").write_text(json.dumps({
                "items": {
                    "P-010-CUS-001": {"ledger": "CUS", "status": "exported"},
                    "P-010-MAT-002": {"ledger": "MAT", "status": "action_needed"},
                    "P-010-ANM-001": {"ledger": "ANM", "status": "risk_retained"},
                }
            }, ensure_ascii=False), encoding="utf-8")
            info_path.write_text("# 项目基础信息\n- Obsidian项目路径：D:\\KB-Batch\\staged\\P-010_旺实知识库\n", encoding="utf-8")

            problems = batch_kb._check_release_hygiene(vault, {"express_mode": True})
            self.assertEqual(len(problems), 2)
            self.assertTrue(any("确认网页 HTML" in p for p in problems))
            self.assertTrue(any("CUS 标为已导出" in p for p in problems))
            # Leftover internal items stay in the ledger and never block release.
            self.assertFalse(any("待内部处理" in p for p in problems))
            self.assertEqual(batch_kb._check_release_hygiene(vault, {}), [])

            counts = batch_kb._read_governance_counts(vault, root / "deleted_run", {})
            self.assertEqual(counts, {"CUS": 1, "MAT": 1, "ANM": 0})

            kb_cfg = {"company": "旺实", "website": "https://www.wanshistone.net/"}
            batch_kb._ensure_own_identity(kb_cfg)
            self.assertEqual(kb_cfg["own_terms"], ["旺实"])
            self.assertEqual(kb_cfg["own_domains"], ["wanshistone.net"])

            batch_kb._update_vault_project_path({"skills_dir": str(Path(batch_kb.__file__).resolve().parent.parent)}, vault, r"\\server\share\P-010_旺实知识库")
            self.assertIn(r"- Obsidian项目路径：\\server\share\P-010_旺实知识库", info_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
