---
name: batch-kb
description: 面向优化师的批量建库助手（自动串联 prepare-seo-knowledge-materials 与 compile-enterprise-knowledge）。适合一次处理多个客户项目：开跑前评估资料规模/预计用时/Token/本机空间、一键批量初筛与阶段1预检、生成离线《批次确认与D类勾选页.html》、按磁盘断点自动批量建库（极速版全读画册与PPT、照常自动消化待办，仅跳过逐页看图挑错和双确认网页）、输出统一报告，以及自选达标库安全发布到共享目录并规范化共享链接。
---

# 批量建库助手（优化师端）

把分散在个人电脑里的多个客户项目资料，按统一质检门槛批量建成企业知识库，再挑选达标的知识库一键上传到共享目录。

## 什么时候用它？

- **1–2 个项目**：直接用 `prepare-seo-knowledge-materials` + `compile-enterprise-knowledge` 单跑即可，不用开批量。
- **3 个及以上项目**：使用本 Skill（`batch-kb`），只需填一次项目目录、勾一次确认网页，AI 会在后台自动串联“初筛 → 预检 → 建库 → 出报告 → 挑库上传共享盘”。

## 配套依赖与一键安装 / 更新（不用一个一个装）

本 Skill 会在后台调用另外两个 Skill，只需在首次使用或需要更新时，直接复制下方这段发给 AI 一口气装好 / 更新到最新版：

```text
帮我一口气安装或更新「批量建库 3 件套」Skill 到我的本地 skills 目录（只管安装和更新，先不要跑任何项目）：
1. https://github.com/anaisyli/batch-kb
2. https://github.com/anaisyli/prepare-seo-knowledge-materials
3. https://github.com/anaisyli/compile-enterprise-knowledge

逐个处理：如果本机还没装就克隆/下载进去；如果已经是 git 仓库就 git pull --ff-only；如果是以前直接下载的文件夹（非 git）就从对应 GitHub 仓库拉取最新版覆盖更新。完成后汇报 3 个 Skill 各自的状态；若离线或某一项失败，提醒我即可。
```

> 建议同时安装 Python 3.10+、`pymupdf`、`pypdf`（以及旧版 Office 所需的 LibreOffice），并配置本机 MinerU / Reducto API 环境变量（**绝不要把 Key/Token 粘贴进聊天框**）。

---

## 优化师日常 5 段直接复制 Prompt（不用记命令）

把下面 `<...>` 换成你的实际目录和名字，直接发给 AI 即可：

### 第 1 步：扫描项目并生成《建库预估总表》（不花 Token）

```text
用 $batch-kb 初始化批量工作区 `<批量工作区路径>`，原始资料在 `<资料根目录路径>`（如果各项目文件夹命名不规则，请先帮我按我提供的路径列表生成导入清单 CSV）。
先做只读体检和开跑前预估，生成《01_建库预估总表》，告诉我每个项目大概有多少文件、多少页画册/PPT、预计时间和大致 Token 范围，以及我电脑剩余空间够不够。不要调用任何付费 API 或开始建库。
开始前先检查本机 batch-kb、prepare-seo-knowledge-materials、compile-enterprise-knowledge 是否为 GitHub 最新版并按需更新；若有更新请重读对应 SKILL.md 再执行；若离线则提醒我一声后用现有版本继续。
```

### 第 2 步：一键串联初筛 + 阶段 1 预检，出离线勾选网页

```text
使用 $batch-kb 对工作区 `<批量工作区路径>` 执行批量初筛和阶段 1 预检（提交人：<你的名字>）。
要求：
1. 自动保留我的资料范围确认声明，绝不改动原始文件；
2. 遇到单个项目缺失、报错或需要我确认时，自动记入断点并跳过，继续把其他能跑的项目先筛完预检；
3. 全部预检完成后生成离线《批次确认与D类勾选页.html》，把网页路径发给我（不要直接开始建库）。
```

> AI 跑完后，双击打开生成的 `reports/批次确认与D类勾选页.html`：
> - 勾选每个项目走 **极速版**（推荐默认：读全画册/PPT + 自动消化待办，只跳过人工逐页看图挑错和双网页）或 **完整版**；
> - 批量勾选被分到 D 类的文件哪些要 **捞回保留**、哪些 **排除**；
> - 点网页里的 **「导出确认文件」**，保存 `batch-approval.json`。

### 第 3 步：读取 `batch-approval.json` 批量建库 + 出统一报告

```text
使用 $batch-kb 读取我导出的确认文件 `<batch-approval.json 路径>`，对工作区 `<批量工作区路径>` 执行批量建库（先建到本机待发布库，不要直接动共享盘）。
遇到需要人工干预或失败的项目就停下那一个、记好原因并继续跑完其余项目。跑完后生成统一的《03_批量建库报告》和《publish-selection.csv》，给我汇报每个项目的完成情况、实际耗时/Token 和达标建议。
```

### 第 4 步：自选达标库发布到共享目录 & 清理本机空间

先打开 `reports/publish-selection.csv`，把你认可达标的项目那一行的 **「发布」** 列改成 `是`（也可以直接在话术里点名哪几个项目号），然后发：

```text
使用 $batch-kb 从 `<批量工作区路径>` 的 publish-selection.csv 读取我标记为“是”的达标项目（共享存储配置在 `<storage-profile.json 路径或共享服务器路径>`）：
1. 先用 --dry-run 预览即将发布的目标目录和规范化后的共享原件链接，发我确认；
2. 我确认后再正式发布到共享目录，并校验断链数为 0；
3. 发布成功后，把已发布项目的本机临时运行目录（run/ 与 _working/）清理掉释放硬盘空间。
```

### 第 5 步：随时安全暂停 / 断点续跑

- **中途想暂停（比如快下班或想让电脑休息）**：直接在聊天里说 `用 $batch-kb 安全暂停工作区 <批量工作区路径>`（或在 `<批量工作区路径>` 根目录下新建一个名叫 `STOP` 的空文件），正在跑的那一步落盘后会自动优雅停下。
- **下次继续**：删掉 `STOP` 文件（如果有），然后说：
  ```text
  用 $batch-kb 继续推进工作区 `<批量工作区路径>`，只看已有断点继续跑未完成的任务，并先汇报当前状态。
  ```

---

## 底层 CLI 命令速查（供 Agent 在后台执行）

> 非编程背景的优化师**不需要自己敲下面这些命令**——发上面第 1–5 步的白话 Prompt，AI 会在后台自动按序调用：

1. **初始化 & 环境体检**：
   - `python batch_kb.py init --work-root <工作区> --raw-root <资料根目录>`（命名不规则时改用 `--csv projects.csv`，支持 `--storage-profile <storage-profile.json>`）
   - `python batch_kb.py doctor --work-root <工作区>`
2. **开跑前估算（不花 Token）**：
   - `python batch_kb.py estimate --work-root <工作区>` → 输出 `reports/01_建库预估总表.md/.csv/.json`
3. **一键串联初筛 + 阶段 1 预检**：
   - `python batch_kb.py prep --work-root <工作区> --submitted-by "<你的名字>"`（可选 `--projects P-001,P-002`、`--workers N`、`--dry-run`）
   - 完成后输出 `reports/批次确认与D类勾选页.html`（打开确认后导出 `batch-approval.json`）。
4. **批量建库 & 出统一报告**：
   - `python batch_kb.py build --work-root <工作区> --approval <batch-approval.json>`（中途新建空文件 `STOP` 可安全停下，重跑自动续跑）
   - `python batch_kb.py report --work-root <工作区>` → 输出 `reports/03_批量建库报告.md` 与 `reports/publish-selection.csv`
5. **自选达标库发布共享目录 & 清理本机临时空间**：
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
