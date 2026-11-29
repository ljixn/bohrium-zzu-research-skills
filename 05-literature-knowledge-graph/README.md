# 05 文献知识图谱：第三版

## 关键改动

第一版依赖固定模型/数据集词表和样例问答，本版删除这种做法：Agent 必须从当前论文识别
实体、判断别名与关系方向，并保留原始 `source_id`、`paragraph_id`、文件和引文。
没有证据的共现关系不能直接进入正式图谱；不会自动追加 SQuAD、BERT 或 paper2 的问题。

## 使用顺序

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

Agent 读取 `/input/task.md`、清单和真实论文，确认实际 `output_contract`，完成实体识别、
跨文献对齐、关系审查、真实查询和必要增量更新，写 `/app/work/semantic_draft.json`。
然后将图和每项独立论文证据写入 `/app/work/graph.json`，至少三个声明式查询写入
`/app/work/queries.json`，执行 `python /skills/weekly-skill/scripts/graph_tools.py audit --graph /app/work/graph.json --queries /app/work/queries.json --manifest /app/work/material_manifest.json --output /app/output`。
支持 `filter`、`traverse`、`path`，真实结果保存到 `query_results.json`；工具检查唯一 ID、
端点/方向、证据、跨篇合并及计数并生成 `graph_review.json`，但不证明语义正确。最后执行：

```bash
python /skills/weekly-skill/scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

最终得到 `result.json`、`graph.json`、`query_results.json`、`graph_review.json`、`validation.json`、`run_log.txt`。准备步骤不会自动生成图谱，
没有草稿会如实失败。没有新增材料时只能报告“未执行更新”，不能模拟新增关系。

## 自测范围

`examples/` 是虚构 JATS 接口示例，不是比赛材料或预制答案。
`tests/test_workflow.py` 验证 JATS 原段落 ID 保留、真实查询和增量材料不被替换、
伪造来源被拒绝、多个 case 不会被静默丢弃。

```bash
python tests/test_workflow.py
```

## 依赖与验证边界

Python 3.10+ 标准库，必须保留共用 `common/`。共用校验检查证据锚点和声明字段，
图端点、唯一 ID、计数与语义正确性由 Agent 按 `SKILL.md` 再检查，并写出真实
`graph_review.json`，不能把未做的检查标为通过。本地测试通过不代表
官方隐藏案例、查询质量或得分已经验证。PDF/OCR 工具从运行环境读取，不私自安装。
