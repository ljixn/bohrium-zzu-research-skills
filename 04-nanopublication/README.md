# 04 Nanopublication：第三版

## 解决什么

把论文中的科研结论拆成可以独立核验的断言，并为每条断言绑定真正支持它的原文证据、
位置与论文来源。Agent 负责语义拆解，脚本负责材料整理、真实引文检查和结果落盘。
不再因为句子含 `and` 或 `but` 就盲目切开。

## 官方 Agent 中的使用方式

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

阅读 `/input/task.md`、材料清单和原文，确认实际 `output_contract`；按 `SKILL.md`
建立来源信息、原子断言和证据关系，写 `/app/work/semantic_draft.json`，最后：

```bash
python /skills/weekly-skill/scripts/nanopub_audit.py --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --output /app/output --finalize
```

输出 `result.json`、`validation.json`、`run_log.txt`。如果没有实际语义草稿，会给出
诚实的失败状态。直接证据与推论要分开，不能因 JSON 合法就声称断言正确。

第三版把断言 ID、证据 ID、原文短引、页/段/行定位、来源元数据、置信度理由和拒绝候选连接为可复用 JSON。审计实际写出 `assertion_review.json` 和 `nanopublications.json`；未知证据、伪造短引、空断言与缺失来源不会被静默接受。语义原子性和证据充分性仍由 Agent 复核，不伪造 RDF URI、签名或验证记录。契约采用其他字段时，用 `--assertions-json` 提供断言数组，并用 `--evidence-json`、`--provenance-json`、`--quality-json`、`--rejected-json` 提供其他需要审计的记录，保留官方字段名。

证据项推荐显式给出 `assertion_id`、`evidence_id`、`block_id`、逐字 `quote`、`relation`（`direct` / `indirect` / `inference` / `background`）与绑定依据。background-only 不能支撑已接受断言；只有间接/推论证据时必须标记 `support_type: "inference"` 或等价推论标记。断言需有完整 subject/predicate/object、显式 conditions/scope 和解释性 confidence rationale，裸分数或 high/low 不算理由。

provenance 必须含 `title`、`authors`、`year`、`doi`、`version`、`source_file` 六键；真正未报告才可置空。来源文件须覆盖被引证据文档，已有标题/作者元数据必须一致。多文档使用 `provenance.documents`，每个文件一条完整记录。跨来源冲突写入 `quality_check.conflicts`，包含真实断言/证据 ID 和原因；拒绝候选保留 statement/candidate 与 reason，部分导出也不会丢弃它们。

草稿或辅助审计 JSON 缺失/损坏时返回 2，写出失败的 review/export，并使旧的最终成功状态失效，而不是 traceback 后沿用成功。其他阻断错误即使使用 `--allow-partial` 也仍为非零退出，只能得到明确的 partial。

## 最小接口示意（虚构，非正式答案）

输入 `case.json` 含 `case_id` 和指向 `paper.md` 的材料路径，正文只有“Method M reduced error in dataset D under condition C.”。Agent 可形成一个保留条件 C、样本 D 的候选断言，绑定该原文短引及块位置；结果包含断言、来源、置信度依据、状态和未决项，并另存 `assertion_review.json`。若原文只支持相关性，不得改为因果；若标识符未提供，不造 URI。此例仅说明调用接口，不是正式测试答案。

`README.md` 与 `SKILL.md` 共同给出字段含义、异常处理和复核方法；真实字段始终以当前 `output_contract` 为准。

## 边界

Python 3.10+ 标准库；必须保留共用的 `common/`。OCR 和 PDF 视觉核验使用运行环境
声明的工具。本版没有虚构可信 URI、签名或 RDF 验证成功；若正式任务要求特定序列化，
Agent 必须按实际契约生成并真实校验。没有执行官方评测，也没有分数结论。
