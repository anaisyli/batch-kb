---
name: batch-kb
description: 面向优化师的批量建库助手（自动串联 prepare-seo-knowledge-materials 与 compile-enterprise-knowledge）。适合一次处理 3 个及以上客户项目：批量初筛与阶段1预检并生成离线《批次确认与D类勾选页.html》、按磁盘断点自动批量建库（极速版全读画册与PPT、照常自动消化待办，只跳过逐页看图挑错和双确认网页）、建库达标自动在共享盘建好目录并规范化链接发布、同步归档批次网页与报告到共享盘 03_批量建库记录/、清理本机临时文件，最后输出成功/失败汇总报告。
---

# 批量建库助手（Agent 执行规范）

把分散在优化师电脑或共享目录里的多个客户项目资料，按统一质检门槛批量建成企业知识库；建完达标的库自动发布到共享目录、批次网页与报告自动同步到共享目录 `03_批量建库记录/`、并清理本机临时文件，最后只向用户汇报成功发布与失败/拦截汇总报告。

> 供优化师直接复制使用的 1 句式开跑 Prompt 存放在 [README.md](README.md) 中，本文件只保留 Agent 执行流程与硬性规则。

## 适用范围与目录约定

- **1–2 个项目**：直接按 `prepare-seo-knowledge-materials` + `compile-enterprise-knowledge` 单项目执行。
- **3 个及以上项目**：使用本 Skill 批量执行，**全程只在阶段 1 离线勾选页停 1 次**。
- **本机工作区自动选定（不用用户自己起名或填路径）**：
  - 所有子命令的 `--work-root` 均可省略，默认调用 `default_work_root()`（Windows 下若 `D:` 为本机固定硬盘则自动用 `D:\KB-Batch\workspace`，否则用 `%LOCALAPPDATA%\batch-kb\workspace`；Linux/macOS 用 `~/.local/share/batch-kb/workspace`）。
  - **严禁**把工作区建在共享盘或网络盘上；临时跑批与临时运行目录始终留在本机固定硬盘。
- **共享目录自动建好 3 个归档目录（无需提前手工建）**：
  - 原始资料可放在共享盘自建的 `原始文件` 目录或优化师自己电脑里（工具只读不改，不会自动上传或搬运原始文件）。
  - 初始化时传入 `--shared-root <共享盘根目录>`（若用户电脑有盘符映射，附 `--drive-map K:=\\fileserver\kb-share`），`batch_kb.py` 会自动写入 `storage-profile.json`；正式运行与发布时会自动在共享根目录下新建并使用：
    - `01_Obsidian知识库\`（内含 `05_数据与审核/10_确认网页与反馈/` 存放该项目的客户/内部决策网页与回传反馈）
    - `02_初筛包归档\`
    - `03_批量建库记录\<YYYY-MM-DD_HHMM_提交人>\`（自动同步批次确认网页、确认文件 `batch-approval.json`、阶段1汇总表、批量建库报告与发布记录）
- **前置检查**：执行前确认本机已安装配套 Skill（[prepare-seo-knowledge-materials](https://github.com/anaisyli/prepare-seo-knowledge-materials) 与 [compile-enterprise-knowledge](https://github.com/anaisyli/compile-enterprise-knowledge)），必要时运行 `python batch_kb.py doctor` 自检。

## 执行流程（1 次人工确认，其余全自动）

1. **初始化与批量预检（不改源文件，遇卡跳过继续）**：
   - 若项目文件夹命名不规则，先由 Agent 生成 `--csv projects.csv`，再运行：
     `python batch_kb.py init --raw-root <原始资料目录> --shared-root <共享盘根目录> [--drive-map K:=\\server\share]`（或 `--csv projects.csv`；也可按需显式传 `--work-root`；同工作区遇到同编号却指向不同原始资料路径时自动报错拦截）。每次 `init` 都会生成一个**导入批次编号**（如 `20261208-1230`，写入任务清单「批次」列）；之后的 `prep` / `build` / `report` / `cleanup` / `status` 默认只处理最近一次导入的这一批，固定工作区里以前批次的项目不会混进来；已发布且原始资料没变的项目即使重新导入也不纳入新批次。
   - 运行 `python batch_kb.py prep --submitted-by "<提交人姓名>"`：自动完成批量初筛（自动记录 `scope_confirmation`；若任务行缺少负责人则自动回填 `--submitted-by`）与阶段 1 预检（任务清单未填官网的项目，Agent 先从初筛包文件里找网址与企业邮箱域名，找不到或需核实时再联网搜索公司名并对照资料产品/电话/地址核实，结果写入 `run/04_知识库构建/website-candidate.json`），输出 `reports/批次确认与D类勾选页.html` 并自动同步一份到共享盘 `03_批量建库记录/<批次>/`。
   - **在此停下 1 次**：把 `reports/批次确认与D类勾选页.html` 路径交给用户，等待用户选好 **极速版（默认）** / **完整版**、**各项目官网（用候选 / 改填 / 不抓）** 与 D 类去留后发回 `batch-approval.json`。
2. **批量建库 + 自动发布共享目录 + 自动清理临时文件 + 同步批次报告**：
   - 收到 `batch-approval.json` 后运行：
     `python batch_kb.py build --approval <batch-approval.json> --auto-release`
   - 该命令会强制校验 `plan_digest` 并计入捞回 D 类页数的 Reducto 上限，按磁盘断点自动建库到本机待发布库；建库达标（`done`、校验通过且断链数为 `0`）的项目自动在共享根目录创建（或安全合并）目标目录并规范化 UNC 链接发布（同步删除共享旧包里已撤回的文件，保留“打开原件”目录），同时自动清理该项目的本机临时 `run/` 与 `_working/`；未达标、失败或被防覆盖拦截的项目保留在本地不动。
   - 完成后自动生成 `reports/03_批量建库报告.md` 与 `reports/publish-selection.csv` 并连同 `batch-approval.json` 同步到共享盘 `03_批量建库记录/<批次>/`；用通俗中文向用户直接汇报 **哪些已成功发布、哪些失败/拦截及具体原因**，并附上共享记录目录位置。
3. **暂停与断点续跑**：
   - 当用户说“先暂停 / 等这步做完停下”时，在工作区根目录创建空文件 `STOP`，当前一步落盘后即停。
   - 当用户说“继续跑我上次没跑完的那批项目”时，检查并删除工作区里的 `STOP` 文件（如有），用 `status` 核对进度后继续运行 `prep` 或 `build --auto-release` 从磁盘断点续跑（默认续跑最近一次导入的批次；要续跑更早的批次，给命令加 `--batch <批次编号>`，编号见任务清单「批次」列，`--batch all` 表示工作区全部项目）。
4. **可选命令（按需单用）**：`doctor`、`release`、`cleanup`、`report`、`status`、`estimate`。

## 核心规则

- **绝不跳过初筛，绝不修改客户原文件**：所有项目必须先跑 `prepare-seo-knowledge-materials` 并通过 `verify_package.py` 校验，再进 `compile-enterprise-knowledge`。
- **批准绑定确认内容摘要**：离线 HTML 勾选页导出的 `batch-approval.json` 必须携带且匹配当前阶段 1 的 `plan_digest`；如果重跑了阶段 1，必须重新确认后再建库，严禁把旧批准套到新计划上。
- **极速版默认全读画册和 PPT**：通过 MinerU 或 Reducto 读出全部可用资料并捞回选定的 D 类文件，照常跑阶段 4 自动消化待办，只跳过阶段 3（逐页对照原图挑错）和阶段 4 的两份离线 HTML 网页；后续随时可用 `kb_next.py resume-full` 补全。
- **极速版写文章：写具体，但交付前核对**：型号、参数照常具体写，不因为未看图核对就含糊带过；交付前对照《极速版交付前核对清单》（仅列含型号、规格、标准或数字的句子），直接点开每条后面的提取稿链接核对原图即可。
- **达标才自动发布并规范化共享链接**：`--auto-release` 仅发布状态为 `done`、校验通过且断链数为 `0` 的项目；共享映射盘符（如 `K:`）会自动按 `storage-profile.json` 规范化为标准 UNC 路径（如 `\\<共享服务器地址>\<共享目录>\...`），保证全团队能直接点开原件；**严禁直接覆盖更新的共享老库**（遇到冲突或失败会自动拦截并保留本地文件，写入报告）。发布失败的处理：**首次发布**任何一步失败，自动删除本次在共享盘新建的知识库目录，初筛包恢复原样（含链接修复新建的“打开原件”快捷副本）；**更新已有库**沿用单库更新规则，不整库备份——`publish_vault.py` 替换任何页面前都会把旧版存进库内 `05_数据与审核/60_版本归档/`，共享初筛包只在知识库发布成功后才改动、撤回的原件最后才删，失败后排除问题重跑 `release` 即从断点补完（同一次建库的重跑不会被“共享版本更新”拦截）。共享盘上有同名目录却没有建库/发布回执（上次中途失败的残留）时拒绝发布，提示人工确认后删除。
