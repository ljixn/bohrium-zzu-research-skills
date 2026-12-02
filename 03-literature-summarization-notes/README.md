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
`reviewed`，随后写入 `/app/work/semantic_draft.json`。若真实 `output_contract`
与规范笔记字段不同，将同一语义内容另存为 `/app/work/notes_content.json`，并在
下一步使用 `--notes`。契约中的规范字段名会自动确定检查范围；若使用通用 `notes`
字段且只聚焦某一方向，须在语义草稿和分离笔记顶层写入相同的 `notes_scope`，其值
只能是 `chapter_summaries`、`paper_card`、`knowledge_points`、`review_and_reuse`
的非空子集。

```bash
python /skills/weekly-skill/scripts/notes_workflow.py render \
  --manifest /app/work/material_manifest.json \
  --draft /app/work/semantic_draft.json \
  --outline /app/work/notes_outline.json \
  --output /app/output
```

渲染后，Agent 必须重读笔记、索引和原论文，完成
`/app/output/notes_review.json` 中记录的章节覆盖、字段、锚点、数字与限定词、
冲突及复用审查。只有实际完成后才将审查状态改为 `review_complete`。内容变化
后必须重新渲染并复核，不能手改哈希。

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
- `notes.md`：按论文章节顺序排列的可编辑笔记。
- `notes_index.json`：同一语义内容的可检索形式及规范化来源锚点。
- `notes_review.json`：Agent 实际语义复核及文件哈希。
- `notes_gate.json`：来源、内容、索引和审查的一致性检查。
- `validation.json`、`run_log.txt`：本地终态、错误和警告。

完整成功必须同时具备主笔记、索引和审查记录。仅交付 supporting JSON 不能替代
`notes.md`；材料缺失、无法判断、处理失败和内容冲突应分别记录。开发回归测试位于
项目 `tests/test_notes_workflow.py` 及构建集成测试中，不包含在干净提交目录内。
