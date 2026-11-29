# 09 方法与实验章节写作（第二版）

## 这版解决什么

从实验记录、配置、日志、CSV/TSV、Markdown 或 LaTeX 表格中整理可复现章节。参数名和数据集名不再由固定词表决定；每个值都带来源和适用范围，避免把某次实验的硬件、学习率或数据划分错用到另一组。缺随机种子、版本、对照结果等会明确追问，而不是为通顺补数字。

## 使用步骤

在本题目录执行，Python 3.10+，只依赖标准库：

```powershell
python scripts/run.py prepare --input /input --work-dir /app/work
```

Agent 阅读 `/input/task.md`、`/app/work/material_manifest.json`、`/app/work/source_blocks.json`，按真实输出契约写入 `/app/work/semantic_draft.json`，再执行：

```powershell
python scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

无官方 schema 时，`SKILL.md` 中提供候选草稿结构；它不是官方字段声明。

## 输出与验证边界

- 正式结果：`result.json`；本地检查：`validation.json`；过程记录：`run_log.txt`。
- 始终另存完整可编辑 `methods.md`、`experiments.md`、`parameter_table.csv`（或指定格式）和 `reproducibility_audit.json` 到 `/app/output`。
- 脚本检查输入 ID、来源指针、引文原文和已声明必填字段；Agent 负责数值语境、表格归属、条件冲突、写作与可复现性审核。

这些检查不等于重新跑过实验，也不证明官方隐藏案例通过。本版没有使用正式测试集或声称获得比赛分数。

## 最小接口示意（虚构，非正式答案）

输入 `case.json` 含 `case_id` 和配置路径；配置仅写 `threshold: 0.4`，实验记录未给随机种子。Agent 记录该任意参数名、值、适用范围和来源行，不补造优化器或种子。示意输出含完整方法/实验稿、参数表、契约结果和复现审查，并明确提出“使用了哪个随机种子？”。这是纯虚构接口说明，不是正式实验结论。
