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
SKILLS_ROOT = ROOT.parent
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
            self.assertEqual(prof.drive_mappings.get("K:"), "\\\\192.0.2.10\\kb-share")


if __name__ == "__main__":
    unittest.main()
