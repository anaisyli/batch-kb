# batch-kb：优化师批量建库工作台

面向优化师的确定性批量建库助手：当手头有 **3 个及以上客户项目** 需要把电脑里的原始资料集中做成企业知识库时，自动串联 [`prepare-seo-knowledge-materials`](https://github.com/anaisyli/prepare-seo-knowledge-materials) 与 [`compile-enterprise-knowledge`](https://github.com/anaisyli/compile-enterprise-knowledge)，一次提交、按硬盘断点续跑、遇到需要人工处理的项目跳过并继续其他项目，最后挑选达标的知识库安全发布到团队共享目录。

> 全部基于 Python 3.10+ 标准库编写，无第三方包依赖，兼容 Windows 与 Linux，不绑定特定存储硬件。

---

## 一口气安装 / 更新（3 件套）

无需一个一个下载仓库，直接把下面这段发给 AI（Codex / Claude Code / WorkBuddy）即可一口气装好或更新到最新版：

```text
帮我一口气安装或更新「批量建库 3 件套」Skill 到我的本地 skills 目录（只管安装和更新，先不要跑任何项目）：
1. https://github.com/anaisyli/batch-kb
2. https://github.com/anaisyli/prepare-seo-knowledge-materials
3. https://github.com/anaisyli/compile-enterprise-knowledge

逐个处理：如果本机还没装就克隆/下载进去；如果已经是 git 仓库就 git pull --ff-only；如果是以前直接下载的文件夹（非 git）就从对应 GitHub 仓库拉取最新版覆盖更新。完成后汇报 3 个 Skill 各自的状态；若离线或某一项失败，提醒我即可。
```

---

## 优化师 4 步日常工作流

1. **初始化与开跑前预估（不花 Token）**：扫描本地杂乱目录，先看每个项目的体量、画册/PPT 页数、预计用时、大致 Token 范围与本机可用硬盘空间。
2. **一键批量初筛 + 阶段 1 预检 → 网页一次性勾选**：自动串行或小并发完成所有项目的合规初筛与阶段 1 分流，汇总成一张离线 HTML 网页《批次确认与D类勾选页》，把成批 D 类文件分组展示，勾好 **极速版 / 完整版** 和 D 类去留后导出 `batch-approval.json`。
3. **自动批量建库（断点续跑 + 统一报告）**：读取 `batch-approval.json` 跑完各项目建库（默认落在本机待发布区），遇到断网/暂停（工作区放一个空文件 `STOP`）或个别项目需人处理时自动保留断点并跑完其余项目；结束后生成《03_批量建库报告》与《publish-selection.csv》。
4. **挑出达标库发布共享盘 & 清理本机临时文件**：只在 `publish-selection.csv` 把认可的项目标为 `是`，`release` 会自动拿跨电脑写锁、规范化共享路径里的原件链接、检查断链数为 0 后再合并入共享库；最后 `cleanup` 释放本机临时运行空间。

> 优化师直接复制到 AI 对话框即可使用的完整白话 Prompt，请见 [SKILL.md](SKILL.md)。

---

## 核心文件说明

- [batch_kb.py](batch_kb.py)：主命令行入口（`init` / `doctor` / `estimate` / `prep` / `build` / `report` / `release` / `cleanup` / `status`）
- [estimator.py](estimator.py)：只读文件扫描与复杂度/页数/耗时/Token/空间预估，输出通俗易懂的 `01_建库预估总表.md/.csv/.json`
- [confirm_page.py](confirm_page.py)：D 类文件自动分组（系统垃圾、压缩包、同目录批量素材、独立文档）与单文件离线 HTML 确认页生成器
- [storage_utils.py](storage_utils.py)：共享存储配置抽象（`storage-profile.json`）、映射盘符转规范 UNC 地址、跨平台写锁与进程树清理
- [SKILL.md](SKILL.md)：Skill 入口文档，含优化师可直接复制的 5 段日常 Prompt 与后台命令速查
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
