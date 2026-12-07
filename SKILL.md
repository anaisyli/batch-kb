---
name: batch-kb
description: 面向优化师的批量建库助手（自动串联 prepare-seo-knowledge-materials 与 compile-enterprise-knowledge）。适合一次处理 3 个及以上客户项目：批量初筛与阶段1预检并生成离线《批次确认与D类勾选页.html》、按磁盘断点自动批量建库（极速版全读画册与PPT、照常自动消化待办，只跳过逐页看图挑错和双确认网页）、建库达标自动发布到共享目录并清理本机临时文件，最后输出清晰的成功/失败报告。
---

# 批量建库助手（Agent 执行规范）

把分散在优化师电脑里的多个客户项目资料，按统一质检门槛批量建成企业知识库；建完达标的库自动发布到共享目录并清理本机临时文件，最后只向用户汇报成功发布与失败/拦截汇总报告。

> 供优化师直接复制使用的开跑话术（Prompt）存放在 [README.md](README.md) 中，本文件只保留 Agent 执行流程与硬性规则。

## 适用范围与前置检查

- **1–2 个项目**：直接按 `prepare-seo-knowledge-materials` + `compile-enterprise-knowledge` 单项目执行。
- **3 个及以上项目**：使用本 Skill 批量执行，**全程只在阶段 1 离线勾选页停 1 次**，后面一路完成建库、自动发布与清理。
- **前置检查**：执行前确认本机已安装配套 Skill（[prepare-seo-knowledge-materials](https://github.com/anaisyli/prepare-seo-knowledge-materials) 与 [compile-enterprise-knowledge](https://github.com/anaisyli/compile-enterprise-knowledge)），并可运行 `python batch_kb.py doctor --work-root <工作区>` 自检环境。

## 执行流程（1 次人工确认，其余全自动）

1. **初始化与批量预检（不改源文件，遇卡跳过继续）**：
   - `python batch_kb.py init --work-root <工作区> --raw-root <资料根目录> [--storage-profile <storage-profile.json>]`（若各项目文件夹命名不规则，先帮用户生成 `--csv projects.csv` 再导入）。
   - `python batch_kb.py prep --work-root <工作区> --submitted-by "<提交人>"`：自动完成批量初筛（自动记录 `scope_confirmation`）与阶段 1 预检，并把分组后的 D 类文件汇总输出到 `reports/批次确认与D类勾选页.html`。
   - **在此停下 1 次**：把 `reports/批次确认与D类勾选页.html` 路径交给用户，等待用户选好 **极速版（默认）** / **完整版** 与 D 类去留后发回 `batch-approval.json`。
2. **批量建库 + 自动发布共享目录 + 自动清理临时文件 + 出报告**：
   - 收到 `batch-approval.json` 后运行：
     `python batch_kb.py build --work-root <工作区> --approval <batch-approval.json> --auto-release [--storage-profile <storage-profile.json>]`
   - 该命令会按磁盘断点自动建库到本机待发布库；建库达标（`done`、校验通过且断链数为 `0`）的项目自动规范化 UNC 链接发布到共享目录，并自动清理该项目的本机临时 `run/` 与 `_working/`；未达标、失败或被防覆盖拦截的项目保留在本地不动。
   - 完成后自动生成 `reports/03_批量建库报告.md` 与 `reports/publish-selection.csv`；直接向用户简洁汇报 **哪些已成功发布、哪些失败/拦截及原因**。
3. **可选命令（按需单用）**：
   - 安全暂停：在 `<工作区>` 根目录创建空文件 `STOP`，当前一步落盘后即停；删掉 `STOP` 后重跑对应 `prep` / `build` 命令即从磁盘断点续跑。
   - 手动分步 / 补发：`--auto-release` 省略时先建在本地，随后可按需运行 `release --from-selection --dry-run`、`release --from-selection`、`cleanup`、`report`、`status` 或只读预估 `estimate`。

## 核心规则

- **绝不跳过初筛，绝不修改客户原文件**：所有项目必须先跑 `prepare-seo-knowledge-materials` 并通过 `verify_package.py` 校验，再进 `compile-enterprise-knowledge`。
- **批准绑定确认内容摘要**：离线 HTML 勾选页导出的 `batch-approval.json` 必须与当前批次的阶段 1 计划摘要一致；如果重跑了阶段 1，必须重新确认后再建库，严禁把旧批准套到新计划上。
- **极速版默认全读画册和 PPT**：通过 MinerU 或 Reducto 读出全部可用资料并捞回选定的 D 类文件，照常跑阶段 4 自动消化待办，只跳过阶段 3（逐页对照原图挑错）和阶段 4 的两份离线 HTML 网页；后续随时可用 `kb_next.py resume-full` 补全。
- **极速版写文章：写具体，但交付前核对**：型号、参数照常具体写，不因为未看图核对就含糊带过；交付前对照《极速版交付前核对清单》（仅列含型号、规格、标准或数字的句子），直接点开每条后面的提取稿链接核对原图即可。
- **达标才自动发布并规范化共享链接**：`--auto-release` 仅发布状态为 `done`、校验通过且断链数为 `0` 的项目；共享映射盘符（如 `K:`）会自动按 `storage-profile.json` 规范化为标准 UNC 路径（如 `\\<共享服务器地址>\<共享目录>\...`），保证全团队能直接点开原件；**严禁直接覆盖更新的共享老库**（遇到冲突或失败会自动拦截并保留本地文件，写入报告）。
