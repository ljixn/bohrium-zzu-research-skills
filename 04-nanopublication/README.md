# 04 Nanopublication：第二版

## 解决什么

把论文中的科研结论拆成可以独立核验的断言，并为每条断言绑定真正支持它的原文证据、
位置与论文来源。Agent 负责语义拆解，脚本负责材料整理、真实引文检查和结果落盘。
不再因为句子含 `and` 或 `but` 就盲目切开。

## 官方 Agent 中的使用方式

```bash
python scripts/run.py prepare --input /input --work-dir /app/work
```

阅读 `/input/task.md`、材料清单和原文，确认实际 `output_contract`；按 `SKILL.md`
建立来源信息、原子断言和证据关系，写 `/app/work/semantic_draft.json`，最后：

```bash
python scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

输出 `result.json`、`validation.json`、`run_log.txt`。如果没有实际语义草稿，会给出
诚实的失败状态。直接证据与推论要分开，不能因 JSON 合法就声称断言正确。

## 最小接口示意（虚构，非正式答案）

输入 `case.json` 含 `case_id` 和指向 `paper.md` 的材料路径，正文只有“Method M reduced error in dataset D under condition C.”。Agent 可形成一个保留条件 C、样本 D 的候选断言，绑定该原文短引及块位置；结果包含断言、来源、置信度依据、状态和未决项，并另存 `assertion_review.json`。若原文只支持相关性，不得改为因果；若标识符未提供，不造 URI。此例仅说明调用接口，不是正式测试答案。

`README.md` 与 `SKILL.md` 共同给出字段含义、异常处理和复核方法；真实字段始终以当前 `output_contract` 为准。

## 边界

Python 3.10+ 标准库；必须保留共用的 `common/`。OCR 和 PDF 视觉核验使用运行环境
声明的工具。本版没有虚构可信 URI、签名或 RDF 验证成功；若正式任务要求特定序列化，
Agent 必须按实际契约生成并真实校验。没有执行官方评测，也没有分数结论。
