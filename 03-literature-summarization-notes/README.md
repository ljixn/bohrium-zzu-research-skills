# 03 文献总结与结构化笔记

本 Skill 将真实论文整理为章节对齐摘要、论文卡片、可检索知识点和可编辑
Markdown 笔记。Agent 负责语义阅读与复核；脚本仅准备来源候选、检查锚点并渲染
Agent 已写内容，不生成固定科研答案。

本版本在附件所标第二版语义草稿流程上增加独立打包入口、来源绑定章节大纲、
`notes.md`／`notes_index.json` 同态渲染，以及跨文件哈希和语义审查门控。

## 环境与运行路径

需要 Python 3.10+；公共模块已嵌入 `common/`，不依赖作者个人路径。官方运行时
安装位置为 `/skills/weekly-skill`，输入为 `/input/case.json` 和 `task.md`，工作
目录为 `/app/work`，交付目录为 `/app/output`。PDF 提取、渲染和 OCR 工具以实际
`environment/resources.yaml` 为准；未实际运行的工具不能记为已完成。

## 调用顺序

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

Agent 阅读实际材料，复核 `/app/work/notes_outline.json` 并将其状态改为
`reviewed`，随后写入 `/app/work/semantic_draft.json`。JATS/XML 大纲保留 `sec/title`
源顺序、层级和 `section_id`；普通文本/PDF 的 numbered、常见命名、Markdown/TeX
标题仅为 `candidate`，不表示已恢复双栏阅读顺序。`unassigned_blocks` 以
`block_id/status/reason` 记录 `frontmatter`、`references`、`excluded`、`unresolved`
或 `requires_review` 处置，旧 `unassigned_block_ids` 同步保留。v1 完整成功前不得
遗留 `requires_review`，且每项必须有原因。

PDF 在 `pdftotext` 不可用、失败或返回空文本时依次尝试 `pypdf`、`fitz`。材料的
`needs_ocr`、`parse_status`、`text_quality` 明示空文本状态；抽取文本仍是候选，
不代表已做视觉检查或 OCR。

若真实 `output_contract`
与规范笔记字段不同，将同一语义内容另存为 `/app/work/notes_content.json`，并在
下一步使用 `--notes`。契约中的规范字段名会自动确定检查范围；若使用通用 `notes`
字段且只聚焦某一方向，须在语义草稿和分离笔记顶层写入相同的 `notes_scope`，其值
只能是 `chapter_summaries`、`paper_card`、`knowledge_points`、`review_and_reuse`
的非空子集。

可选论断证据链模式在语义草稿顶层声明
`"claim_evidence_version": "claim-evidence/v1"`，并在 canonical result/content
增加 `claims`。每项 claim 必须含 `claim_id`、`target`、`text`、`statement_type`
（`reported`/`agent_synthesis`/`conflict`/`unresolved`）、`conditions`（可为 null）
和 `evidence_ids`。v1 的每条 evidence 必须有唯一 `evidence_id`、真实 `block_id`、
原文 `quote` 和 `supports`；`supports` 是目标路径或 `claim:<id>` 字符串，也可为
字符串数组。claim 与 evidence 的正反链接必须一致。

完整 v1 成功要求每个 `chapter_summaries[i]`、`knowledge_points[i]` 及每个非空
paper card 核心字段（含非空 `unresolved_questions`）都有对应 claim，且每个 claim
有证据。空字段仍按 unresolved/uncertainties 规则处理，不要求补造论断。目标采用
`paper_card.data`、`chapter_summaries[1]`、`knowledge_points[1]` 等 canonical
路径。未声明版本字段的旧 draft 不启用这些新增要求。

v1 渲染还会在 `notes_review.json` 写入两份**仅供 Agent 复核**的机械产物：

- `coverage_matrix`：每个章节、paper card 字段和知识点的 `target`、关联
  `claim_ids`、`coverage` 状态（`covered`／`missing_claim`／
  `empty_field_no_claim_required`）、无证据 claim 列表，以及
  `unassigned_disposition`（未分配块总数、按处置状态计数、`requires_review`
  块 ID）。`coverage_matrix_sha256` 绑定其内容，渲染后不得手改。
- `semantic_audit_candidates`：逐 claim 抽取 `claim_text`、`conditions` 及关联
  evidence quote 中的数值／百分数／科学计数、常见单位、英文与中文否定／情态／
  限定词候选，并列出 `claim_tokens_not_found_in_evidence` 与
  `evidence_tokens_not_found_in_claim`。每项都带
  `requires_agent_review: true` 和 `automatic_verdict:
  none_candidate_hints_only`：token 差异只是提示，**不是自动判错**，拼写数字、
  同义改写和合理条件都可能解释差异，必须由 Agent 对照原文判断。

v1 的 `notes_review.json` 另含 `claim_reviews` 数组，由 Agent 逐论断填写，每项为
`claim_id`、`status`（`reviewed`／`issue_retained`）、`evidence_fit`
（`supported`／`partial`／`unsupported`）、`numeric_qualifier_checked`（bool）、
`conditions_checked`（bool）和 `issues` 数组。当 v1 语义草稿声明
`status=success` 时，finalize 要求每个 claim 恰好一条 review，无缺失、重复或未知
ID，且全部 `status=reviewed`、`evidence_fit=supported`、两个 checked 均为 true；
缺失、重复、未知 ID 或 `issue_retained` 保留真实问题则降级为 partial，
`claim_reviews` 结构损坏（非数组、非对象项、缺 `claim_id`、`issues` 非数组）为
fatal。未声明版本字段的 legacy draft 不启用该门槛。

### 知识点字段、候选审计与检索

`knowledge_points` 保留原有 `id/category/content/source_blocks`，v1 可选用下表字段；
旧 `category`（例如 `method_condition`）无需改名，新笔记推荐 `concept`、`variable`、
`method`、`condition`、`finding`、`limitation`、`conflict`、`other`。

| 字段 | 类型与含义 |
| --- | --- |
| `canonical_term` | 非空字符串；Agent 选定的规范术语，不改写原文事实 |
| `aliases` | 非空字符串数组；术语别名 |
| `abbreviations` | 非空字符串数组；缩写 |
| `conditions` | 字符串或 null；知识点成立条件 |
| `conflicts_with` | 非空字符串数组；必须引用当前笔记中真实 KP id |

`notes_index.json` 的 `knowledge_point_audit` 列出规范化 content 相同、共享规范
术语/别名/缩写的 `duplicate_candidates`，以及显式 `conflicts_with` 形成的
`conflict_candidates`。这些仅供复核，**不会自动合并、删除或判定冲突**。`term_index`
按大小写归一和空白折叠将规范术语/别名/缩写映射到 KP IDs，并保留原词与字段来源；
finalize 会拒绝与当前 content 不一致的 stale 索引。

检索只读取已渲染索引，不生成新科研内容：

```bash
python /skills/weekly-skill/scripts/notes_workflow.py search \
  --index /app/output/notes_index.json --query "self-attention" --limit 50
```

`--index` 必需；`--query` 可搜索 KP 的 content/规范术语/别名/缩写、claim text、章节
标题/summary/key_points，采用大小写归一子串匹配。`--category`、`--claim-id`、
`--chapter-id`、`--source-file` 为大小写归一精确过滤，可组合使用；query 与这些过滤
至少提供一个，`--limit` 默认 50 且必须为正整数。输出 JSON 数组含 `type/id/text`、
KP category 或 claim target、`evidence_ids`、源块及索引中已有定位。无结果输出 `[]`
并退出 0；非法 index、limit 或缺少过滤条件退出 2。

开发公平对照工具在候选包外的 `../benchmark/`：`protocol.md` 规定同论文、同提取
文本、同模型/解码/预算和至少 3 次重复，`compare.py` 仅计算结构指标与实际 metadata
差值，`assessment_template.json` 供真实人工记录。语义正确性、锚点适配和官方分数
不能由该脚本推断；正式干净包不包含 `benchmark/`、`tests/`、`runs/`。

```bash
python /skills/weekly-skill/scripts/notes_workflow.py render \
  --manifest /app/work/material_manifest.json \
  --draft /app/work/semantic_draft.json \
  --outline /app/work/notes_outline.json \
  --output /app/output
```

渲染后，Agent 必须重读笔记、索引和原论文，完成
`/app/output/notes_review.json` 中记录的章节覆盖、字段、锚点、数字与限定词、
冲突及复用审查，并按上文逐论断填写 `claim_reviews`。只有实际完成后才将审查状态
改为 `review_complete`。内容变化后必须重新渲染并复核，不能手改哈希。

### 长文分批与断点合并

单次上下文容纳不了长材料时，先在大纲 `status=reviewed` 且 case／源哈希匹配的
前提下生成分批计划（默认每批最多 12 个源块，同一章节可拆成多批，批次按大纲与
源顺序确定性排列，块 ID 不重复）：

```bash
python /skills/weekly-skill/scripts/notes_workflow.py batches \
  --manifest /app/work/material_manifest.json \
  --outline /app/work/notes_outline.json \
  --work-dir /app/work --max-blocks 12
```

该命令写 `/app/work/notes_batches/batch_plan.json` 与 `batch_001.json` 等文件，
每批包含 `case_id`、`source_blocks_sha256`、`outline_sha256`、`batch_id`、章节
元数据和该批**完整源块文本**；它不生成任何科研摘要内容。Agent 逐批阅读并写同目录
下的 `batch_NNN.shard.json`，分片需携带匹配的 case／源／大纲哈希与 `batch_id`，
正文放在 `result.chapter_summaries`、`result.claims`（可选
`result.knowledge_points`），顶层可带 `evidence`、`uncertainties`、`change_log`。

随后把分片确定性地拼进已有完整 semantic draft 骨架：

```bash
python /skills/weekly-skill/scripts/notes_workflow.py merge-shards \
  --skeleton /app/work/semantic_draft.json \
  --batch-plan /app/work/notes_batches/batch_plan.json \
  --output /app/work/semantic_draft.merged.json
```

合并只负责拼接：保留骨架的 `paper_card`、`review_and_reuse`、`notes_scope`、
`contract_fields`、`claim_evidence_version` 与输出契约字段，按 plan 顺序合并全局与
分片的 claims／evidence／knowledge points／chapter summaries，并检查
`chapter_id`／`claim_id`／`evidence_id`／知识点 id 重复及 case／哈希／batch_id
不匹配（这些是 fatal，不写出产物）。缺分片时仍输出已完成的真实内容，但强制
`status=partial` 并在 `uncertainties` 记录 `missing_batch_ids`；分片齐全时保留骨架
原状态，**不会自动升为 success**。合并后仍必须执行 render、真实的 Agent 复核
（含逐 claim `claim_reviews`）与 finalize。若官方输出契约与骨架形状不同，请以
canonical draft（含 `result.chapter_summaries` 等规范字段）做合并，再按契约手工
适配输出字段，或直接用 `--notes` 提供同语义的 canonical 文件；不得伪造兼容或
跳过复核。

### 约 900 秒预算下的推荐顺序

当运行窗口有限（例如 900 秒、内部模型请求不超过 24 次）时，按以下顺序保留真实
进度而不是追求一次性完美：

1. `run.py prepare` 后立即写一个诚实的 `status=partial` checkpoint 草稿，先
   `render` + `finalize` 保住可交付状态；
2. `notes_workflow.py batches` 生成源分批，按批次读取长材料并写分片；
3. `merge-shards` 汇总进骨架，得到合并后的 semantic draft；
4. 对合并后的 draft 先执行 `render`，再重读原文完成逐 claim 复核，把
   `claim_reviews`／审查标记如实写入本次生成的 `notes_review.json`，最后 `finalize`；
5. 时间不足时保留 partial 与具体缺口（含 `missing_batch_ids`），不伪造复核或
   success。

```bash
python /skills/weekly-skill/scripts/run.py finalize \
  --work-dir /app/work \
  --draft /app/work/semantic_draft.json \
  --output /app/output
```

退出码：0 表示本地完整校验通过，1 表示保留真实部分结果，2 表示校验或运行
失败。退出码不代表官方得分或科学正确性证明。

## 最小调用示例（完全虚构，不是正式案例）

示意输入 `/input/case.json`：

```json
{
  "case_id": "synthetic-notes-01",
  "chapters": [
    {
      "title": "Methods",
      "paragraphs": [
        {"id": "m1", "text": "We studied 24 samples under dry conditions."}
      ]
    }
  ]
}
```

Agent 按上述命令准备并复核大纲后，形成的**示意**语义内容片段为：

```json
{
  "case_id": "synthetic-notes-01",
  "status": "partial",
  "result": {
    "chapter_summaries": [
      {
        "chapter_id": "case.chapters.1",
        "chapter_title": "Methods",
        "summary": "The study used 24 samples under dry conditions.",
        "source_blocks": ["case.chapters.1.paragraphs.1.text#B1"]
      }
    ],
    "paper_card": {
      "research_question": null,
      "data": "24 samples under dry conditions",
      "methods": "Not reported in the excerpt",
      "findings": null,
      "limitations": null,
      "unresolved_questions": null
    },
    "knowledge_points": [],
    "review_and_reuse": {
      "coverage": "Only the supplied Methods paragraph",
      "unresolved_fields": ["research_question", "findings", "limitations"],
      "reuse": "Use only as a methods-condition record; obtain the full paper before synthesis."
    }
  },
  "evidence": [
    {
      "block_id": "case.chapters.1.paragraphs.1.text#B1",
      "quote": "24 samples under dry conditions",
      "supports": "chapter_summaries[1]"
    }
  ],
  "uncertainties": [
    {"field": "paper_card.research_question", "reason": "Not reported in the supplied excerpt."}
  ],
  "change_log": []
}
```

渲染并保留 partial 后，`notes.md` 的对应**示意输出**为：

```markdown
### case.chapters.1 — Methods

The study used 24 samples under dry conditions.

- Source: `case.chapters.1.paragraphs.1.text#B1`
```

该示例仅说明接口；真实运行必须读取平台提供的完整材料并重新生成所有语义内容。

## 输出与自查

- `result.json`：当前 case、真实契约字段、状态、证据和不确定性。
- `notes.md`：按论文章节顺序排列的可编辑笔记；v1 增加可读的 Claims and evidence 段。
- `notes_index.json`：同一语义内容的可检索形式及规范化来源锚点；v1 同时保存完整 claims 和 evidence。
- `notes_review.json`：Agent 实际语义复核及文件哈希；v1 另含 `coverage_matrix`、
  `semantic_audit_candidates`（仅提示）和 Agent 填写的 `claim_reviews`。
- `notes_gate.json`：来源、内容、索引和审查的一致性检查。
- `notes_batches/`：可选长文分批产物（`batch_plan.json`、`batch_NNN.json` 与 Agent
  写入的 `batch_NNN.shard.json`）；`merge-shards` 的输出仍是 semantic draft。
- `validation.json`、`run_log.txt`：本地终态、错误和警告。

完整成功必须同时具备主笔记、索引和审查记录。仅交付 supporting JSON 不能替代
`notes.md`；材料缺失、无法判断、处理失败和内容冲突应分别记录。开发回归测试位于
项目 `tests/test_notes_workflow.py` 及构建集成测试中，不包含在干净提交目录内。
