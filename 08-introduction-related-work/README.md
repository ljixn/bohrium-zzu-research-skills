# 08 引言与相关工作写作

## 这版解决什么

先建立“哪句话由哪段材料支持”的证据表，再写引言与相关工作。支持 `[1]` 数字引用和 `(Li et al., 2024)`、`Li et al. (2024)` 作者—年份引用，要求按方法路线或问题分组比较，而不是逐篇拼接摘要。贡献必须能回到当前稿件的实际方法或实验，不能凭流畅文风编出研究空白和论文。

## 使用步骤

在本题目录执行，Python 3.10+，无需安装第三方包：

```powershell
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

Agent 读取真实任务、输出契约和 `/app/work/source_blocks.json`，完成证据映射、写作和引用核对，写入 `/app/work/semantic_draft.json`，再执行：

```powershell
python /skills/weekly-skill/scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

`SKILL.md` 给出没有官方字段时的草稿示例；这些示例字段不是官方 schema。若案例提供 `output_contract`，以它为准。

先建立 `/app/work/claim_ledger.json`：`references` 把数字或作者—年份引用绑定到实际题名、作者、年份及逐字元数据来源；空文献库如实为 `[]`。比较矩阵逐篇给出问题、方法、数据、假设、评价和局限六个维度，每格都带证据，或标为 `not_reported` 并说明实际查阅范围；每行另有 `manuscript_excerpt`，逐字指向保存稿中包含该引用的实际比较句。成稿中每个外部工作、比较、空白和贡献论断都记录实际短引、引用及来源证据。

贡献前在 ledger 顶层声明 `current_manuscript.block_ids`，可用实际 `source_files`/`document_ids` 进一步限定。贡献的 `source_locator` 必须等于一个 `source_role: current_manuscript` 证据块 ID，不能用“Section 99”、另一篇论文或元数据块代替，并须链接其回应的空白编号。若空白没有任何直接的 `external_work`/`comparison` 依据，而只来自 synthesis/limitation，必须明确填写 `limitation_label`、具体 `evidence_limitations` 和 `evidence_status: bounded_author_synthesis`；不得标成外部或全领域已证明。保存完整稿后执行：

```bash
python /skills/weekly-skill/scripts/writing_review.py --manuscript /app/output/manuscript.md --ledger /app/work/claim_ledger.json --source-blocks /app/work/source_blocks.json --output /app/output/writing_review.json
```

这能阻止缺六维比较矩阵或保存稿链接、伪造原文短引、无边界综合空白、引用不在成稿/文献表中以及贡献错绑来源，但不能替代 Agent 对引用语义、主题比较质量和覆盖完整性的人工复核。

## 会得到什么

- `result.json`：引言、相关工作、研究空白、贡献与引用覆盖（或官方指定字段）。
- `validation.json`：来源 ID、引文逐字匹配、case ID 和声明字段检查。
- `run_log.txt`：此次运行的记录。
- 完整可编辑 `manuscript.md`（或指定格式）和 `citation_audit.json`（引用、空白与贡献证据）。

本地检查只能证明证据引文存在，不能证明论断逻辑正确、文献覆盖完整或官方评分通过。正式运行仍需 Agent 逐条语义复核。本版未使用隐藏案例、未获得官方分数。

## 最小接口示意（完全虚构，非正式答案或评测结果）

`/input/case.json`：

```json
{
  "case_id": "fiction-intro-01",
  "document_id": "current-toy",
  "text": "We introduce ToyMethod and evaluate it on ToyData. Table 1 reports 2% error.",
  "papers": [{"document_id": "prior-toy", "text": "Toy Baseline by A. Li (2024) assumes clean labels and evaluates only on CleanData; it does not address noisy labels."}]
}
```

`/input/task.md` 为 `Write a short evidence-bound introduction and related-work passage using [1].` 本例中 prepare 生成当前稿块 `case.text#B1` 和先前工作块 `case.papers.1.text#B1`（实际运行必须读取而不是盲抄）。ledger 至少声明：

```json
{
  "current_manuscript": {"block_ids": ["case.text#B1"], "document_ids": ["current-toy"]},
  "references": [{"citation": "[1]", "title": "Toy Baseline", "authors": ["A. Li"], "year": "2024", "metadata_evidence": [{"block_id": "case.papers.1.text#B1", "quote": "Toy Baseline by A. Li (2024)"}]}],
  "claims": [{"claim_type": "external_work", "manuscript_excerpt": "Toy Baseline assumes clean labels [1].", "citation": "[1]", "evidence": [{"block_id": "case.papers.1.text#B1", "quote": "assumes clean labels"}]}],
  "comparison_matrix": [{"citation": "[1]", "manuscript_excerpt": "Toy Baseline evaluates on CleanData, whereas ToyMethod uses ToyData [1].", "dimensions": {"problem": {"value": "Noisy labels are unaddressed", "evidence": [{"block_id": "case.papers.1.text#B1", "quote": "does not address noisy labels"}]}, "method": {"value": "Toy Baseline", "evidence": [{"block_id": "case.papers.1.text#B1", "quote": "Toy Baseline"}]}, "data": {"value": "CleanData", "evidence": [{"block_id": "case.papers.1.text#B1", "quote": "CleanData"}]}, "assumptions": {"value": "Clean labels", "evidence": [{"block_id": "case.papers.1.text#B1", "quote": "assumes clean labels"}]}, "evaluation": {"value": "CleanData only", "evidence": [{"block_id": "case.papers.1.text#B1", "quote": "evaluates only on CleanData"}]}, "limitations": {"value": "No noisy-label setting", "evidence": [{"block_id": "case.papers.1.text#B1", "quote": "does not address noisy labels"}]}}}]
}
```

实际 ledger 还要补全与保存稿一致的研究空白、贡献和 `gap_claim_indices`；六维矩阵不能只保留此处片段而省略其他论断。调用：

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
python /skills/weekly-skill/scripts/writing_review.py --manuscript /app/output/manuscript.md --ledger /app/work/claim_ledger.json --source-blocks /app/work/source_blocks.json --output /app/output/writing_review.json
python /skills/weekly-skill/scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

示意 `/app/output/manuscript.md`：

```text
Toy Baseline assumes clean labels [1].

Toy Baseline evaluates on CleanData, whereas ToyMethod uses ToyData [1].

Within this supplied comparison, noisy-label evaluation remains unaddressed; this is not a literature-wide novelty claim.

We introduce ToyMethod and evaluate it on ToyData.
```

示意 `citation_audit.json` 含 `case_id: fiction-intro-01`、上述逐字证据、空白边界和指向 `case.text#B1` 的贡献证据；`result.json` 按真实契约给出内容。没有真实引文、完整 ledger 或保存稿复核时不得把状态写成 success。缺乏某句话不证明领域空白。
