# batch-kb：优化师批量建库工作台

面向优化师的确定性批量建库助手：当手头有 **3 个及以上客户项目** 需要把电脑里的原始资料集中做成企业知识库时，自动串联 [`prepare-seo-knowledge-materials`](https://github.com/anaisyli/prepare-seo-knowledge-materials) 与 [`compile-enterprise-knowledge`](https://github.com/anaisyli/compile-enterprise-knowledge)。

优化师只需要发 **1 句开工 Prompt**，AI 会自动完成“预估 → 初筛 → 阶段 1 预检”并递出勾选网页；你勾完导出确认文件，AI 再一路跑完建库并递出汇总报告；你挑出达标库，AI 一键规范链接上传共享目录并清理本机临时空间。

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

## 工作流一览（1 句开工，拍板 2 次）

1. **你发 1 句开工 Prompt**：AI 自动扫描项目并生成《01_建库预估总表》（不花付费 API），紧接着批量完成合规初筛 + 阶段 1 预检，把成批 D 类文件分组放到离线网页《批次确认与D类勾选页.html》里。
2. **第 1 次拍板（网页一次勾选）**：你在网页里选好各项目走 **极速版（默认）** 或 **完整版**、批量勾选 D 类去留，点导出 `batch-approval.json` 发回给 AI。
3. **第 2 次拍板（看报告挑达标库）**：AI 自动按磁盘断点建好各项目知识库（先落本机，遇卡跳过），输出《03_批量建库报告》与 `publish-selection.csv`；你确认要上线的达标库后，AI 自动拿跨电脑写锁、规范化共享 UNC 原件链接、检查断链为 0 后发布进共享目录，最后清理本机临时目录释放空间。

> 优化师直接复制到 AI 对话框即可使用的完整 **一键开工 Prompt**，请见 [SKILL.md](SKILL.md)。

---

## 核心文件说明

- [batch_kb.py](batch_kb.py)：主命令行入口（`prep` 已自动串联缺失的 `estimate`，`build` 已自动串联生成 `report`，也支持单独执行各子命令）
- [estimator.py](estimator.py)：只读文件扫描与复杂度/页数/耗时/Token/空间预估，输出通俗易懂的 `01_建库预估总表.md/.csv/.json`
- [confirm_page.py](confirm_page.py)：D 类文件自动分组（系统垃圾、压缩包、同目录批量素材、独立文档）与单文件离线 HTML 确认页生成器
- [storage_utils.py](storage_utils.py)：共享存储配置抽象（`storage-profile.json`）、映射盘符转规范 UNC 地址、跨平台写锁与进程树清理
- [SKILL.md](SKILL.md)：Skill 入口文档，含优化师可直接复制的 1 句式开工 Prompt 与后台命令速查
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

即使优化师本机工作区里填了 `K:\02_初筛包归档`，`release` 发布到共享目录时也会自动将其规范化为 `\\fileserver\kb-share\02_初筛包归档\...` 写入知识库链接，保证团队成员无论在自己电脑上映射成哪个盘符（或直接访问 UNC 路径）都能直接点开原件。

---

## 本地运行自动化测试

```bash
python -m unittest discover -s tests -v
```
