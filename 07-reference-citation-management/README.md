# 07 参考文献与引用管理

面向真实稿件和文献库的引用审计与修订工作流：建立正文引用、文献条目双清单，再依证据匹配、去重、改号和转换格式，交付同步的可编辑稿及参考文献表。

## 环境与调用

需要 Python 3.10+，公共辅助代码仅使用标准库。在本题目录执行：

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

读取实际 `/input/case.json`、`/input/task.md`、`output_contract`、稿件、文献库和 `environment/resources.yaml`，再按需运行保守候选工具：

```bash
python /skills/weekly-skill/scripts/reference_tools.py audit --text /input/manuscript.md --output /app/work/citation_audit.json
python /skills/weekly-skill/scripts/reference_tools.py bib --input /input/library.bib --output /app/work/bibliography.json
python /skills/weekly-skill/scripts/reference_tools.py jats --input /input/article.xml --output /app/work/references.json
```

这些路径仅表示命令参数，应替换为本案例的真实文件。官方运行时使用 `/skills/weekly-skill/scripts/...`。工具支持数字/作者—年份候选、BibTeX、JATS 和 RIS 字段抽取，也支持已核实数字引用的多引用/区间原子改号。RIS 支持多作者、续行、缺失字段警告和标准结束标记；`duplicates --input <条目.json>` 给出 DOI/题名年份候选及版本冲突核对项，不会自动删除条目。

对已核实的结构化条目，`reference_tools.py convert --input <条目.json> --format ris|apa7|gbt7714-2015 --output /app/work/conversions.json` 提供保守字段映射。缺作者、题名、年份、RIS 类型或需语种决定的作者截断时逐条标为未解决；不能把映射结果冒充外部真实性或完整风格校验。**不自动转换 EndNote、CNKI，也不自动宣称 GB/T 7714、APA、IEEE 条目已权威校验**。未知字段不能补造。

将修订稿写入 `/app/output/revised_manuscript.<原格式扩展名>`，并**始终**写入同步的 `/app/output/revised_references.<要求格式>`。将实际引用清单、匹配/去重依据、改号映射、缺失字段及双向一致性检查写入 `/app/output/citation_review.json`。纯文本改号可用：

```bash
python /skills/weekly-skill/scripts/citation_sync.py renumber --manuscript <真实稿件> --mapping <已核实改号表.json> --excluded <非引用方括号分类.json> --references <真实文献表> --revised-manuscript /app/output/revised_manuscript.md --revised-references /app/output/revised_references.md --output /app/work/sync_review.json
```

工具不区分科学引用与数据方括号，因此必须由 Agent 先分类；排除项提供候选的 `start`、`end`、`marker` 和 `reason`，避免把向量或数据方括号改掉。文献表只对条目标签改号，不误改条目正文中的数字。保存后运行 `citation_sync.py audit-sync --manuscript <原稿> --excluded <同一分类.json> --revised-manuscript /app/output/revised_manuscript.md --revised-references /app/output/revised_references.md --output /app/output/bidirectional_review.json`，检测缺失条目、孤立条目、重复和乱序标签；作者—年份、Word 域和脚注仍须格式感知的另行复核。默认只接受正文已引文献表；任务要求保留未引用条目时使用 `--bibliography-policy preserve-reviewed-orphans --orphan-review <决策.json>`，逐条记录编号、`retained_uncited`/`unresolved` 和理由，绝不静默删除。最后运行：

```bash
python /skills/weekly-skill/scripts/run.py finalize --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --output /app/output
```

## 字段与产物

- `case_id`：原输入标识，缺失时为 `null`，不得自造。
- `result`：优先包含原 `output_contract` 的全部要求字段；无契约时才采用 `SKILL.md` 的透明候选结构。
- `contract_fields`：真实契约要求的顶层字段；不要把文档中的示例名称当官方 schema。
- `evidence`：来源块、逐字短引与支持的匹配、去重或修改。
- `status`、`uncertainties`、`change_log`：实际状态、缺失/冲突和逐步变化，按契约指定位置显式映射，否则保留在 `citation_review.json`。
- 默认输出：可编辑修订稿、任务要求的同步文献表、`citation_review.json`、`result.json`、`validation.json` 和 `run_log.txt`。

## 最小接口示意（虚构，非正式案例或评测结果）

输入 `/input/case.json`：

```json
{"case_id":"demo-citation","output_contract":{"required":["case_id","citation_audit","revised_artifact"]},"text":"Prior work is relevant [2].\n\nReferences\n[1] Another Work. 2020.\n[2] Example Study. 2024."}
```

输入 `/input/task.md`：`Audit the numeric citation and preserve the manuscript.` 先调用 `prepare` 和 `reference_tools.py audit`，Agent 核对候选后写入 `/app/work/semantic_draft.json`：

```json
{"case_id":"demo-citation","status":"success","contract_fields":["case_id","citation_audit","revised_artifact"],"result":{"citation_audit":[{"marker":"[2]","reference_key":"R2","disposition":"matched_original_entry_2"}],"revised_artifact":"revised_manuscript.md"},"evidence":[{"block_id":"<prepare 生成的真实块ID>","quote":"Prior work is relevant [2].","supports":"citation_audit[0]"}],"uncertainties":[],"change_log":[{"action":"audit without renumbering"}]}
```

将全文保存为 `/app/output/revised_manuscript.md`，完成复核后调用 `finalize`。示意输出：

```json
{"case_id":"demo-citation","citation_audit":[{"marker":"[2]","reference_key":"R2","disposition":"matched_original_entry_2"}],"revised_artifact":"revised_manuscript.md"}
```

数字候选不自动等于正确匹配；实际案例还需完成其声明的全部格式、去重、改号与来源核验任务。

## 适用范围与限制

支持论断级引用插入、正文—文献一致性、编号联动、可解释去重和基于已有字段的格式转换。新增或保留引用须记录支持该论断的原文证据；主题相近不等于支持论断，不足时标为待确认。不同版本、预印本/正式版或同名作者不能仅凭相似性强制合并。外部 DOI 核验仅在任务允许时使用并记录；损坏文件、缺字段、冲突、无匹配及不支持的格式均须明确标注。Word 上标和脚注需真实文档工具检查，不可由纯文本猜测。本版本新增覆盖/改号/格式候选的本地测试，但不代表官方固定案例表现。
