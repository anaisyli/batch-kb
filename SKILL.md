---
name: batch-kb
description: 面向优化师的批量建库助手（自动串联 prepare-seo-knowledge-materials 与 compile-enterprise-knowledge）。适合一次处理多个客户项目：自动评估规模/用时/Token、批量初筛与阶段1预检并生成离线《批次确认与D类勾选页.html》、按磁盘断点自动批量建库（极速版全读画册与PPT、照常自动消化待办，仅跳过逐页看图挑错和双确认网页）、自动生成统一建库报告，以及自选达标库安全发布到共享目录并规范化共享链接。
---

# 批量建库助手（优化师端）

把分散在个人电脑里的多个客户项目资料，按统一质检门槛批量建成企业知识库，再挑选达标的知识库一键上传到共享目录。

## 什么时候用它？

- **1–2 个项目**：直接用 `prepare-seo-knowledge-materials` + `compile-enterprise-knowledge` 单跑即可，不用开批量。
- **3 个及以上项目**：使用本 Skill（`batch-kb`），只需要发 **1 句开工 Prompt**，后台自动串联“预估 → 初筛 → 阶段 1 预检 → 建库 → 出报告”，你只在两个关键节点拍板即可。

## 配套依赖与一键安装 / 更新（不用一个一个装）

本 Skill 会在后台调用另外两个 Skill，只需在首次使用或需要更新时，复制下方这段发给 AI 一口气装好 / 更新到最新版：

```text
帮我一口气安装或更新「批量建库 3 件套」Skill 到我的本地 skills 目录（只管安装和更新，先不要跑任何项目）：
1. batch-kb：https://github.com/anaisyli/batch-kb
2. prepare-seo-knowledge-materials：https://github.com/anaisyli/prepare-seo-knowledge-materials
3. compile-enterprise-knowledge：https://github.com/anaisyli/compile-enterprise-knowledge

逐个处理：如果本机还没装就克隆/下载进去；如果已经是 git 仓库就 git pull --ff-only；如果是以前直接下载的文件夹（非 git）就从对应 GitHub 仓库拉取最新版覆盖更新。完成后汇报 3 个 Skill 各自的状态；若离线或某一项失败，提醒我即可。
```

> 建议同时安装 Python 3.10+、`pymupdf`、`pypdf`（以及旧版 Office 所需的 LibreOffice），并配置本机 MinerU / Reducto API 环境变量（**绝不要把 Key/Token 粘贴进聊天框**）。

---

## 一键开工 Prompt（发这 1 句就行，不用分步发指令）

把下面 `<...>` 换成你的实际目录、名字和共享目录（不需要共用某些项可删掉对应行），直接发给 AI：

```text
使用 $batch-kb 帮我批量处理这批客户项目的知识库建设：
- 批量工作区：`<批量工作区路径>`
- 原始资料目录：`<资料根目录路径>`（若项目文件夹命名不规则，请先帮我整理成导入清单 CSV）
- 提交人：`<你的名字>`
- 共享目标目录 / 存储配置：`<storage-profile.json 路径或共享服务器路径>`

请按以下两段自动推进（不要改动客户原文件，先全部建在本机待发布区）：
1. 开始前先一口气检查并按需更新下面 3 个 Skill（若是 git 仓库就 git pull --ff-only，否则从各自 GitHub 仓库拉取最新版覆盖；有更新就重读对应 SKILL.md；若离线则提醒我一声后按现有版本继续）：
   - batch-kb：https://github.com/anaisyli/batch-kb
   - prepare-seo-knowledge-materials：https://github.com/anaisyli/prepare-seo-knowledge-materials
   - compile-enterprise-knowledge：https://github.com/anaisyli/compile-enterprise-knowledge
2. 自动完成初始化、空间/页数/用时预估、批量初筛（自动写入我的资料范围确认声明）以及阶段 1 预检，单个项目卡住时记录断点并跳过继续其余项目；然后把《01_建库预估总表》和离线《批次确认与D类勾选页.html》路径交给我，在这里停下等我勾选。
3. 等我发回导出的 `batch-approval.json` 后，自动批量建库到本机待发布区（同样遇卡跳过并保留断点），全部完成后自动生成《03_批量建库报告》和 `publish-selection.csv` 汇报给我；我确定要发布的达标项目名单后，再先 `--dry-run` 预览规范化 UNC 链接并正式发布到共享目录，发布完清理已发布项目的本机临时文件释放空间。
```

### 发完上面这 1 句后，你只需要拍板 2 次：

1. **第 1 次停下（刚筛完、还没花建库 Token）**：AI 递给你《01_建库预估总表》和离线《批次确认与D类勾选页.html》。你双击打开网页选好每个项目走 **极速版（默认）** 或 **完整版**、批量勾选 D 类去留，点 **「导出确认文件」** 把 `batch-approval.json` 发给 AI。
2. **第 2 次停下（全部建库完成）**：AI 递给你《03_批量建库报告》汇总结果。你在回复里直接告诉 AI 要发布哪几个达标项目（或在 `reports/publish-selection.csv` 把「发布」列填 `是`），AI 预览确认后一键传上共享盘并清理本机临时空间。

> **中途想安全暂停 / 下次续跑怎么办？**  
> 随时对 AI 说 `用 $batch-kb 安全暂停工作区 <批量工作区路径>`（或在工作区根目录新建一个名叫 `STOP` 的空文件），当前一步落盘后即停；下次删掉 `STOP` 后说：`用 $batch-kb 继续推进工作区 <批量工作区路径>`，直接从硬盘断点接着跑。

---

## 底层 CLI 命令速查（供 Agent 在后台执行）

> 优化师不需要自己敲命令；Agent 在后台按顺序调用以下脚本（`prep` 已自动串联缺失的 `estimate`，`build` 已自动串联生成 `report`）：

1. **初始化（支持任意目录结构 `--csv`）**：
   - `python batch_kb.py init --work-root <工作区> --raw-root <资料根目录>`（或 `--csv projects.csv`，可选 `--storage-profile <storage-profile.json>`）
   - 环境检查：`python batch_kb.py doctor --work-root <工作区>`
2. **一并完成预估 + 批量初筛 + 阶段 1 预检 → 输出离线勾选页**：
   - `python batch_kb.py prep --work-root <工作区> --submitted-by "<你的名字>"`（自动先生成 `reports/01_建库预估总表.*`，再跑初筛与阶段 1 预检并输出 `reports/批次确认与D类勾选页.html`；也可按需单独重跑 `python batch_kb.py estimate --work-root <工作区>`）
3. **批量建库 + 自动出统一报告**：
   - `python batch_kb.py build --work-root <工作区> --approval <batch-approval.json>`（完成后自动生成 `reports/03_批量建库报告.md` 与 `reports/publish-selection.csv`；也可随时单独执行 `python batch_kb.py report --work-root <工作区>`）
4. **自选达标库发布共享目录 & 清理本机临时空间**：
   - 预览：`python batch_kb.py release --work-root <工作区> --from-selection --dry-run`（或 `--projects P-001,P-002`）
   - 正式发布：`python batch_kb.py release --work-root <工作区> --from-selection`（已有同项目库时需明确授权或 `--force-merge` 走 `publish_vault.py` 合并归档）
   - 清理本机临时文件：`python batch_kb.py cleanup --work-root <工作区>`（仅删已发布项目的 `run/` 与 `_working/`，保留正式初筛包与知识库）
   - 查看实时总览：`python batch_kb.py status --work-root <工作区>`

---

## 核心规则（Agent 必须遵守）

- **绝不跳过初筛，绝不修改客户原文件**：所有项目必须先跑 `prepare-seo-knowledge-materials` 并通过 `verify_package.py` 校验，再进 `compile-enterprise-knowledge`。
- **批准绑定确认内容摘要**：离线 HTML 勾选页导出的 `batch-approval.json` 必须与当前批次的阶段 1 计划摘要一致；如果重跑了阶段 1，必须重新确认后再建库，严禁把旧批准套到新计划上。
- **极速版默认全读画册和 PPT**：通过 MinerU 或 Reducto 读出全部可用资料并捞回选定的 D 类文件，照常跑阶段 4 自动消化待办，只跳过阶段 3（逐页对照原图挑错）和阶段 4 的两份离线 HTML 网页；后续随时可用 `kb_next.py resume-full` 补全。
- **极速版写文章：写具体，但交付前核对**：型号、参数照常具体写，不因为未看图核对就含糊带过；交付前对照《极速版交付前核对清单》（仅列含型号、规格、标准或数字的句子），直接点开每条后面的提取稿链接核对原图即可。
- **先落本机、达标再上共享盘、并规范化 UNC 链接**：`build` 只产出到本机待发布库；只有优化师确认达标并通过 `release` 才进共享目录。共享映射盘符（如 `K:`）会自动按 `storage-profile.json` 规范化为标准 UNC 路径（如 `\\<共享服务器地址>\<共享目录>\...`），保证所有同事都能点开原件。
- **严禁直接覆盖共享老库**：共享目标已有旧库时，一律走 `publish_vault.py` 合并归档与跨电脑写锁，保护人工填过的审核台账与外部公共知识。
