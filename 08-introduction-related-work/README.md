# 08 引言与相关工作写作（第二版）

## 这版解决什么

先建立“哪句话由哪段材料支持”的证据表，再写引言与相关工作。支持 `[1]` 数字引用和 `(Li et al., 2024)`、`Li et al. (2024)` 作者—年份引用，要求按方法路线或问题分组比较，而不是逐篇拼接摘要。贡献必须能回到当前稿件的实际方法或实验，不能凭流畅文风编出研究空白和论文。

## 使用步骤

在本题目录执行，Python 3.10+，无需安装第三方包：

```powershell
python scripts/run.py prepare --input /input --work-dir /app/work
```

Agent 读取真实任务、输出契约和 `/app/work/source_blocks.json`，完成证据映射、写作和引用核对，写入 `/app/work/semantic_draft.json`，再执行：

```powershell
python scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

`SKILL.md` 给出没有官方字段时的草稿示例；这些示例字段不是官方 schema。若案例提供 `output_contract`，以它为准。

## 会得到什么

- `result.json`：引言、相关工作、研究空白、贡献与引用覆盖（或官方指定字段）。
- `validation.json`：来源 ID、引文逐字匹配、case ID 和声明字段检查。
- `run_log.txt`：此次运行的记录。
- 完整可编辑 `manuscript.md`（或指定格式）和 `citation_audit.json`（引用、空白与贡献证据）。

本地检查只能证明证据引文存在，不能证明论断逻辑正确、文献覆盖完整或官方评分通过。正式运行仍需 Agent 逐条语义复核。本版未使用隐藏案例、未获得官方分数。

## 最小接口示意（虚构，非正式答案）

输入：`case.json` 含 `case_id` 和当前稿件/相关文献路径，`task.md` 指定引言与相关工作。调用上述准备和完成命令；输出 `manuscript.md` 中的背景、比较、有限研究空白和贡献，`result.json` 按真实契约给出内容，`citation_audit.json` 将每个事实论断映射到原文短引与引用。示例不使用真实论文，也不表示缺乏某句话就证明领域空白。
