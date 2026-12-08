# batch-kb：优化师批量建库工作台

面向优化师的确定性批量建库助手：当手头有 **3 个及以上客户项目** 需要把电脑里的原始资料集中做成企业知识库时，自动串联 [`prepare-seo-knowledge-materials`](https://github.com/anaisyli/prepare-seo-knowledge-materials) 与 [`compile-enterprise-knowledge`](https://github.com/anaisyli/compile-enterprise-knowledge)。

优化师只需要填 **资料在哪 / 传到哪 / 叫什么名字**（外加可选的项目表/官网），发 **1 句开工 Prompt**：
- **本机临时工作区**由 AI 自动选在本机硬盘创建；
- **原始资料目录**由你决定放哪：**推荐提前在共享盘自己建好一个 `原始文件` 文件夹把资料集中放进去**，再把路径填进来（工具只读不改动，不会帮你自动建或上传 `原始文件`）；如果先**放自己电脑里**跑也可以，工具同样只会在共享盘上传建好的 `01_Obsidian知识库` 和 `02_初筛包归档`；
- 共享盘里的 **`01_Obsidian知识库`**、**`02_初筛包归档`** 和 **`03_批量建库记录`** 不用提前手工建，如果共享盘还是空的，工具会在运行和发布时**自动建好**（批次网页和汇总报告统一归档到 `03_批量建库记录/`，单项目的客户确认页/内部决策页则统一存进各项目知识库的 `05_数据与审核/10_确认网页与反馈/`）；
- 中途只在离线网页勾 **1 次** 确认，后面 **建库 → 达标库自动传共享盘 → 自动同步报告进共享盘 → 自动清本机临时文件 → 输出成功/失败报告** 全部自动完成。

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

## 一键开工 Prompt（直接复制发给 AI，只填 3–4 行、全程只停 1 次）

把下面 `<...>` 换成你的实际情况直接发给 AI（**绝不要把 API Key/Token 粘贴进聊天框**）：

```text
使用 $batch-kb 帮我批量整理并建库：
- 原始资料在哪：<放着多个客户资料文件夹的总目录；放自己电脑里、或提前放在共享盘自建的「原始文件」文件夹里都行>
- 建好传到哪里：<共享盘根目录，如 \\共享服务器\共享目录；若你电脑映射成了盘符可补一句“我的 K: 盘对应这个地址”>
- 我的名字：<你的名字>
- 项目官网：<有现成项目表路径就填路径；没有或表里空着就不用填，你自己在预检时先从文件里找、再去网上找，最后放到确认页里让我一起确认>

请按以下方式自动帮我处理（临时工作区由你在我电脑本机本地硬盘自动选一个目录即可，不要改动客户原文件；共享盘里的 01_Obsidian知识库、02_初筛包归档 和 03_批量建库记录 由你自动建好，不要额外上传原始文件）：
1. 开始前先一口气检查并按需更新下面 3 个 Skill（若是 git 仓库就 git pull --ff-only，否则从各自 GitHub 仓库拉取最新版覆盖；有更新就重读对应 SKILL.md；若离线则提醒我一声后按现有版本继续）：
   - batch-kb：https://github.com/anaisyli/batch-kb
   - prepare-seo-knowledge-materials：https://github.com/anaisyli/prepare-seo-knowledge-materials
   - compile-enterprise-knowledge：https://github.com/anaisyli/compile-enterprise-knowledge
2. 自动把这些客户项目批量初筛并预检完（文件夹命名不规则或有项目表时自动整理导入清单，自动记录我的资料范围确认，没填官网的项目先从文件里找、再去网上搜并核对佐证，单个卡住跳过继续跑其余项目），把离线《批次确认与D类勾选页.html》同步一份到共享盘的 03_批量建库记录 并把路径发给我，在这里停下等我勾选（项目官网也在确认页里一并确认）。
3. 等我发回导出的 `batch-approval.json` 后，开启 `--auto-release` 自动批量建库（遇卡跳过并保留断点）：
   - 建库达标且无断链的项目，直接自动传到上面共享盘的 01_Obsidian知识库 和 02_初筛包归档（自动把映射盘符修成全团队都能点开的共享链接），并自动清掉我电脑里的临时文件释放硬盘空间；
   - 未达标、建库失败或会覆盖较新共享库的项目保留在本地不动；
   - 全部结束后自动把 `batch-approval.json` 和《批量建库与发布报告》同步存进共享盘 `03_批量建库记录` 的同一批次文件夹里，并给我一份简明汇报，写清楚哪些已成功发布、哪些失败及具体原因。
```

### 发完上面这 1 句后，平时怎么操作？

1. **原始资料放哪怎么选？**
   - **放共享盘里集中存（推荐）**：最开始先自己在共享盘里建一个 **`原始文件`** 文件夹并放好各客户资料，再把它的路径填到 `原始资料在哪`；工具只读不改，不会帮你自动创建或上传 `原始文件`。
   - **放自己电脑里**：把本机资料总目录填到 `原始资料在哪` 即可；`02_初筛包归档` 里会自动带上全部有效原件的完整备份，平时点“打开原件”和专员后续维护同样够用。
2. **只勾 1 次网页**：AI 递给你《批次确认与D类勾选页.html》，双击打开选好各项目走 **极速版（默认）** 或 **完整版**、批量勾选 D 类去留，点导出 `batch-approval.json` 发回给 AI；之后就不用管了，直接等最终成功/失败报告。
3. **跑了一半要下班 / 电脑要关机怎么办？**
   直接对 AI 说：**“先暂停，等手头这一步做完就停”**（已经跑完的项目进度全都存在本机硬盘里，不会白跑）。
4. **第二天回来（或断网后）想接着跑怎么办？**
   新开对话直接发一句：**“用 `$batch-kb` 继续跑我上次没跑完的那批项目”**，AI 会自动跳过已完成的项目，接着把剩下的跑完。

---

## 核心文件说明

- [batch_kb.py](batch_kb.py)：主命令行入口（自动选择本机工作区、支持 `--shared-root` 全空共享盘自动建目录、支持 `build --auto-release`）
- [confirm_page.py](confirm_page.py)：D 类文件自动分组（系统垃圾、压缩包、同目录批量素材、独立文档）与单文件离线 HTML 确认页生成器
- [storage_utils.py](storage_utils.py)：共享存储配置抽象（`storage-profile.json`）、映射盘符转规范 UNC 地址、跨平台写锁与进程树清理
- [estimator.py](estimator.py)：可选的只读文件扫描与复杂度预估工具
- [SKILL.md](SKILL.md)：Agent 执行规则与后台 CLI 规范（人类可直接复制的 Prompt 集中放在本 README 上方）
- [tests/test_batch_kb.py](tests/test_batch_kb.py)：端到端自动化单元测试

---

## 共享存储配置说明（`storage-profile.json`，由 AI 自动生成）

优化师在 Prompt 里只要填一个共享盘根目录，AI 就会在后台自动生成并保存 `storage-profile.json`（长这样）：

```json
{
  "shared_vault_root": "\\\\fileserver\\kb-share\\01_Obsidian知识库",
  "shared_package_root": "\\\\fileserver\\kb-share\\02_初筛包归档",
  "shared_batch_reports_root": "\\\\fileserver\\kb-share\\03_批量建库记录",
  "drive_mappings": {
    "K:": "\\\\fileserver\\kb-share"
  },
  "max_reducto_pages_per_batch": 500,
  "max_reducto_pages_per_project": 200
}
```

即使优化师本机工作区或环境里把共享目录映射成了 `K:` 盘，发布到共享目录时也会自动规范化为 `\\fileserver\kb-share\02_初筛包归档\...` 写入知识库链接，保证全团队同事无论有没有映射盘符，都能直接点开原件。盘符先按 `drive_mappings` 转换，查不到再问 Windows；两样都查不到时，如果共享根目录本身写的是盘符（如 `K:\01_Obsidian知识库`），就用可选的 `"canonical_unc_prefix": "\\\\fileserver\\kb-share"` 代替这个盘符。

---

## 本地运行自动化测试

```bash
python -m unittest discover -s tests -v
```
