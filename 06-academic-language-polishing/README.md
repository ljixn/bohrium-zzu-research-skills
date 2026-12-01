# 06 学术语言润色

这是一个证据保持型润色 Skill：交付完整可编辑稿、逐处修改说明、术语决策和真实复核记录。Agent 负责语义工作，脚本不会用固定词表或自动替换冒充润色。

## 环境与调用

需要 Python 3.10+，辅助脚本仅使用标准库。在本题目录执行：

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

Agent 读取实际 `/input/case.json`、`/input/task.md`、稿件、术语表及 `output_contract`，阅读 `/app/work/material_manifest.json` 与 `source_blocks.json`，完成 `/app/work/semantic_draft.json`。若原稿只内嵌于 JSON，先用真实块 ID 生成不带 JSON 残余的原稿；多个块按源顺序重复 `--block-id`：

```bash
python /skills/weekly-skill/scripts/polishing_source.py --source-blocks /app/work/source_blocks.json --block-id case.text#B1 --output /app/work/original_manuscript.md
```

该命令只连接所选块的原始 `text`，另存 `.sources.json` 哈希与来源记录。把完整稿写入 `/app/output/polished_manuscript.<原格式扩展名>` 后再运行下述覆盖与机械检查。命令中的路径和 ID 应替换为本次真实值；发现受保护数字、公式或引用变化时会返回非零状态。机械检查后，Agent 将实际完成的术语、限定词、否定、因果、缩写、文体和双语质量复核写入 `/app/output/polishing_review.json`，不能把脚本未检查的语义项标成通过。

当前版本先写 `/app/work/coverage_ledger.json`：每行都有唯一显式 `coverage_id`、真实 `block_id`、`polished/unchanged/unresolved` 状态、完整真实原文和改文；逐处修改必须指向对应覆盖 ID，且原文和替换分别位于该行的 `source_excerpt`/`output_excerpt`，不能拿稿件别处的相同句子冒充。另附 `semantic_review`，逐项记录限定词/否定/因果、缩写与符号、目标文体、双语质量的实际复核（`reviewed`、`not_applicable` 或 `issues_found` 加说明）。保存完整稿后运行：

```bash
python /skills/weekly-skill/scripts/polishing_coverage.py --original /app/work/original_manuscript.md --polished /app/output/polished_manuscript.md --ledger /app/work/coverage_ledger.json --source-blocks /app/work/source_blocks.json --output /app/output/coverage_review.json
python /skills/weekly-skill/scripts/polishing_review.py --original /app/work/original_manuscript.md --polished /app/output/polished_manuscript.md --output /app/output/mechanical_review.json
python /skills/weekly-skill/scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

漏字、漏段、重复/缺失覆盖 ID、跨块错绑修改、标为润色却没有修改记录、术语冲突未解决、语义审查缺失都会使校验返回非零。必要的长句拆分和句子重排允许进行，但要在 ledger 中解释并逐句覆盖；真正未改的句子可标为 `unchanged`。受保护检查覆盖数字、常见数值单位、显式数字/作者—年份引用、LaTeX 交叉引用、行内/多行公式和常见科学标识符；不会把 `The 2024 dataset` 这类普通年份短语当成引用。所有匹配只用于发现风险，不代表语法或语义正确。成功完成前还必须有 `/app/output/polishing_review.json`：`status: review_complete`、实际回读标记、当前稿 SHA-256、空 `issues` 及 SKILL.md 列出的八项检查。缺失、过期或有问题的审查会让 finalization 保留为 partial 并非零退出，原稿和已保存部分产物不会被删除。

## 字段与产物

- `case_id`：原样复制输入标识，没有时为 `null`。
- `result`：按原 `output_contract` 精确填字段；没有契约时才采用 `SKILL.md` 中的透明候选结构。
- `contract_fields`：声明契约要求的顶层字段，不得因通用外层而漏字段。
- `evidence`：来源 `block_id`、原文短引及其支持的修改或决定。
- `status`、`uncertainties`、`change_log`：实际状态、待确认项和修改记录，显式映射进契约指定位置；没有对应字段时保留于审查文件。
- 默认输出：完整改稿、`coverage_review.json`、`mechanical_review.json`、`polishing_review.json`、`review_gate.json`、`result.json`、`validation.json`、`run_log.txt`；原始 `output_contract` 有要求时同时满足其产物要求。

## 最小接口示意（虚构，非正式案例或评测结果）

输入 `/input/case.json`：

```json
{"case_id":"demo-polish","output_contract":{"required":["case_id","polished_text","edits"]},"text":"The model may improves accuracy by 2%."}
```

输入 `/input/task.md`：`Polish the sentence while preserving its meaning.` 按上述方式调用 `prepare`，写入 `/app/work/semantic_draft.json`：

```json
{"case_id":"demo-polish","status":"success","contract_fields":["case_id","polished_text","edits"],"result":{"polished_text":"The model may improve accuracy by 2%.","edits":[{"coverage_id":"C1","original_text":"may improves","polished_text":"may improve","block_id":"<prepare 生成的真实块ID>","edit_type":"grammar","reason":"Correct the verb form after a modal."}]},"evidence":[{"block_id":"<同一真实块ID>","quote":"The model may improves accuracy by 2%.","supports":"grammar edit"}],"uncertainties":[],"change_log":[{"action":"grammar correction"}]}
```

将完整文字保存为 `/app/output/polished_manuscript.md`，完成复核后调用 `finalize`。示意输出：

```json
{"case_id":"demo-polish","polished_text":"The model may improve accuracy by 2%.","edits":[{"original_text":"may improves","polished_text":"may improve","block_id":"<真实块ID>","edit_type":"grammar","reason":"Correct the verb form after a modal."}]}
```

实际案例可能包含其他必填字段、Markdown/LaTeX、长文档或双语要求；不得复制此示意作为答案。

## 适用范围与失败处理

适用于语法、术语一致性、学术语体、最小编辑及中英文学术表达。纯内容问答不应触发全文改写。缺稿、乱码、术语表冲突或目标文体不明时保存诚实部分结果；机械检查报告非零状态时先核查受保护内容，不能宣称成功。公式和引文匹配不等于语义正确，术语表内部冲突保留并请求人工确认。本版本未运行官方固定案例，也不宣称已有官方成绩。
