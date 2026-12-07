# batch-kb：优化师批量建库工作台

面向优化师的确定性批量建库助手：当手头有 **3 个及以上客户项目** 需要把电脑里的原始资料集中做成企业知识库时，自动串联 [`prepare-seo-knowledge-materials`](https://github.com/anaisyli/prepare-seo-knowledge-materials) 与 [`compile-enterprise-knowledge`](https://github.com/anaisyli/compile-enterprise-knowledge)。

优化师只需要发 **1 句开工 Prompt**，中途只需在离线网页勾 **1 次** 确认；后面 **建库 → 达标库自动上传共享目录 → 自动清理本机临时文件 → 输出成功/失败报告** 全自动跑完。

> 全部基于 Python 3.10+ 标准库编写，无第三方包依赖，兼容 Windows 与 Linux，不绑定特定存储硬件。

---

## 一口气安装 / 更新（3 件套）

无需一个一个下载仓库，直接把下面这段发给 AI（Codex / Claude Code / WorkBuddy）即可一口气装好或更新到最新版：

```text
帮我一口气安装或更新「批量建库 3 件套」Skill 到我的本地 skills 目录（只管安装和更新，先不要跑任何项目）：
1. batch-kb：https://github.com/anaisyli/batch-kb
2. prepare-seo-knowledge-materials：https://github.com/anaisyli/prepare-seo-knowledge-materials
3. compile-enterprise-knowledge：https://github.com/anaisyli/compile-enterprise-knowledge

逐个处理：如果本机还没装就克隆/下载进去；如果已经是 git 仓库就 git pull --ff-only；如果是以前直接下载的文件夹（非 git）就从对应 GitHub 仓库拉取最新版覆盖更新。完成后汇报 3 个 Skill 各自的状态；若离线或某一项失败，提醒我即可。
```

---

## 一键开工 Prompt（直接复制发给 AI，全程只停 1 次）

把下面 `<...>` 换成你的实际目录、名字和共享目录（如果本机已有 Python 3.10+、`pymupdf`、`pypdf`、LibreOffice 与 MinerU/Reducto 环境变量即可直接开跑；**绝不要把 Key/Token 粘贴进聊天框**）：

```text
使用 $batch-kb 帮我批量处理这批客户项目的知识库建设：
- 批量工作区：`<批量工作区路径>`
- 原始资料目录：`<资料根目录路径>`（若项目文件夹命名不规则，请先帮我整理成导入清单 CSV）
- 提交人：`<你的名字>`
- 共享目标目录 / 存储配置：`<storage-profile.json 路径或共享服务器路径>`

请按以下两步自动推进（不要改动客户原文件）：
1. 开始前先一口气检查并按需更新下面 3 个 Skill（若是 git 仓库就 git pull --ff-only，否则从各自 GitHub 仓库拉取最新版覆盖；有更新就重读对应 SKILL.md；若离线则提醒我一声后按现有版本继续）：
   - batch-kb：https://github.com/anaisyli/batch-kb
   - prepare-seo-knowledge-materials：https://github.com/anaisyli/prepare-seo-knowledge-materials
   - compile-enterprise-knowledge：https://github.com/anaisyli/compile-enterprise-knowledge
2. 自动完成初始化、批量初筛（自动写入我的资料范围确认声明）以及阶段 1 预检，单个项目卡住时记录断点并跳过继续其余项目；把离线《批次确认与D类勾选页.html》路径发给我，在这里停下等我勾选。
3. 等我发回导出的 `batch-approval.json` 后，开启 `--auto-release` 自动批量建库（遇卡跳过并保留断点）：
   - 建库达标且校验无断链的项目，直接自动规范化链接发布到共享目录，并清理已发布项目的本机临时文件释放硬盘空间；
   - 未达标、建库失败或被发布规则拦截的项目保留在本地不动；
   - 全部结束后给我一份简明的《批量建库与发布报告》，直接写清楚哪些项目已成功发布、哪些失败或卡住及具体原因。
```

### 发完上面这 1 句后，你只需要做 1 次操作

1. **在离线勾选页选 1 次**：AI 递给你 `批次确认与D类勾选页.html`，双击打开选好各项目走 **极速版（默认）** 或 **完整版**、批量勾选 D 类去留，点导出 `batch-approval.json` 发回给 AI。
2. **直接看最终成功/失败报告**：AI 自动跑完建库后，达标库自动上传共享目录并自动清理本机临时文件，最后把《03_批量建库报告.md》里的成功与失败结果汇总给你。

> **中途想安全暂停 / 下次续跑怎么办？**  
> 随时对 AI 说 `用 $batch-kb 安全暂停工作区 <批量工作区路径>`（或在工作区根目录新建一个名叫 `STOP` 的空文件），当前一步落盘后即停；下次删掉 `STOP` 后说：`用 $batch-kb 继续推进工作区 <批量工作区路径>`，直接从硬盘断点接着跑。

---

## 核心文件说明

- [batch_kb.py](batch_kb.py)：主命令行入口（`init` / `doctor` / `prep` / `build --auto-release` / `release` / `cleanup` / `report` / `status`，可选 `estimate`）
- [confirm_page.py](confirm_page.py)：D 类文件自动分组（系统垃圾、压缩包、同目录批量素材、独立文档）与单文件离线 HTML 确认页生成器
- [storage_utils.py](storage_utils.py)：共享存储配置抽象（`storage-profile.json`）、映射盘符转规范 UNC 地址、跨平台写锁与进程树清理
- [estimator.py](estimator.py)：可选的只读文件扫描与复杂度预估工具
- [SKILL.md](SKILL.md)：Agent 执行规则与后台 CLI 规范（人类可直接复制的 Prompt 集中放在本 README 上方）
- [tests/test_batch_kb.py](tests/test_batch_kb.py)：端到端自动化单元测试

---

## 共享存储配置示例（`storage-profile.json`）

在工作区根目录放置 `storage-profile.json`（或通过 `--storage-profile` 指定），即可把团队当前的共享目录与本机映射盘符解耦，方便日后无缝迁移到 NAS、对象存储或新服务器：

```json
{
  "shared_vault_root": "\\\\fileserver\\kb-share\\01_Obsidian知识库",
  "shared_package_root": "\\\\fileserver\\kb-share\\02_初筛包归档",
  "drive_mappings": {
    "K:": "\\\\fileserver\\kb-share"
  },
  "max_reducto_pages_per_batch": 500,
  "max_reducto_pages_per_project": 200
}
```

即使优化师本机工作区里填了 `K:\02_初筛包归档`，自动发布到共享目录时也会自动将其规范化为 `\\fileserver\kb-share\02_初筛包归档\...` 写入知识库链接，保证团队成员无论在自己电脑上映射成哪个盘符（或直接访问 UNC 路径）都能直接点开原件。

---

## 本地运行自动化测试

```bash
python -m unittest discover -s tests -v
```
