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
支持 `filter`、`traverse`、`path`，真实结果保存到 `query_results.json`；缺失/null 字段不会匹配
`contains`。工具检查唯一 ID、端点/方向、每项论文/段落/文件证据、跨篇合并及计数并生成
`graph_review.json`。接受的合并必须在合并记录中逐成员覆盖其 `source_id + paragraph_id + source_file`，
跨篇合并不接受单篇证据或“同名”理由；本轮要求接受合并具有稳定标识符、明确缩写、明确等价或上下文等价依据。审查还会列出两篇独立文档各自的接受项覆盖，缺一篇时只能保留 partial。查询可按 `evidence.source_id` 等锚点过滤，结果明确区分 answered、empty 和 no_path，并拒绝重复查询 ID；工具仍不证明语义正确。最后执行：

```bash
python /skills/weekly-skill/scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

最终得到 `result.json`、`graph.json`、`query_results.json`、`graph_review.json`、`validation.json`、`run_log.txt`。准备步骤不会自动生成图谱，
没有草稿会如实失败。没有新增材料时只能报告“未执行更新”，不能模拟新增关系。

## 自测范围

本地测试使用临时虚构 JATS 数据，不是比赛材料、正式结果或预制答案。
`tests/test_workflow.py` 验证 JATS 原段落 ID 保留和共用流程；`tests/test_graph_tools.py` 与
`tests/test_remaining_graph.py` 验证真实查询产物、方向、null contains、逐成员跨篇合并证据及负例。

```bash
python -m unittest -v tests.test_workflow tests.test_graph_tools tests.test_remaining_graph
```

## 依赖与验证边界

Python 3.10+ 标准库，必须保留共用 `common/`。共用校验检查证据锚点和声明字段，
图端点、唯一 ID、计数与语义正确性由 Agent 按 `SKILL.md` 再检查，并写出真实
`graph_review.json`，不能把未做的检查标为通过。本地测试通过不代表
官方隐藏案例、查询质量或得分已经验证。PDF/OCR 工具从运行环境读取，不私自安装。
