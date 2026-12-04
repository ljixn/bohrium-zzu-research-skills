# 02 文献翻译：可续译长文与段—句对齐版

## 目标与边界

本 Skill 由当前 Agent 阅读真实材料并完成翻译，脚本不调用外部翻译模型，也不生成预制答案。
优化主线是**长文分段与断点续译**，辅以全篇术语版本管理、段—句级原文定位和双通道核验。
它适用于科研正文、标题、摘要、图注、表头、公式及任务明确要求翻译的其他内容。

## 一次完整调用

所有官方运行命令均以安装目录 `/skills/weekly-skill` 为准，可从任意当前目录执行。

1. 准备真实输入：

   ```bash
   python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
   ```

2. PDF 需要栏序候选和页面预览时，将路径替换为 manifest 中的实际 PDF：

   ```bash
   python /skills/weekly-skill/scripts/pdf_layout.py --pdf /input/paper.pdf --manifest /app/work/material_manifest.json --work-dir /app/work --output /app/output
   ```

   Agent 必须查看真实页面预览，在 `layout_review.json` 中逐页登记完整块序及必要的原文校正，然后应用复核：

   ```bash
   python /skills/weekly-skill/scripts/pdf_layout.py --apply-review /app/work/layout_review.json --manifest /app/work/material_manifest.json --work-dir /app/work --output /app/output
   ```

   必需 PDF 块若仍未完成该复核，审计不会允许成功定稿。

3. 建立确定性分段计划：

   ```bash
   python /skills/weekly-skill/scripts/translation_plan.py plan --manifest /app/work/material_manifest.json --work-dir /app/work
   ```

4. Agent 按 `translation_plan.json` 逐批读取 `batches/batch_NNN.json`，维护
   `coverage.json` 和 `glossary.json`，把实际译文及逐段语义复核写入
   `translations/batch_NNN.json`。前后上下文只用于理解，不重复翻译。

5. 每批后可合并 checkpoint；缺少批次时返回 1 并保存 `partial` 草稿：

   ```bash
   python /skills/weekly-skill/scripts/translation_plan.py merge --manifest /app/work/material_manifest.json --work-dir /app/work --source-language English --target-language Chinese
   ```

6. 多单元结果还需完成全文顺序与跨段连贯性回读，并按 `SKILL.md` 写入 `global_review.json`。
   完整翻译后审计并定稿：

   ```bash
   python /skills/weekly-skill/scripts/translation_audit.py --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --coverage-json /app/work/coverage.json --output /app/output --finalize
   ```

中间保存部分成果时在审计命令中增加 `--allow-partial`。部分结果仍返回非零状态，不能宣称完成。
详细批次 JSON、语义复核字段、术语变体和译文新增数字的例外格式见 `SKILL.md`。

## 主要产物

| 文件 | 内容 |
|---|---|
| `result.json` | 真实 `case_id`、当前案例契约字段、状态、证据和不确定性 |
| `translation.md` | 可编辑双语文本，保留块、单元、段号、页码和源句定位 |
| `glossary.csv` | 术语来源、译名、实际出现次数、一致次数及获批变体 |
| `coverage.json` | 每个源块的翻译、排除或未解决状态及任务依据 |
| `translation_review.json` | 机械错误、待复核项、逐段 Agent 语义记录和实测指标 |
| `validation.json` / `run_log.txt` | 本地契约与证据校验结果、运行限制 |

术语变更后，可用旧词表生成受影响单元候选清单：

```bash
python /skills/weekly-skill/scripts/translation_plan.py glossary-impact --work-dir /app/work --previous-glossary /app/work/glossary.previous.json
```

版本变化会使旧 checkpoint 失效；只有完成全篇复核后才能更新各批次的 `glossary_version`。

## 可核验指标与对照

审计直接计算源块覆盖率、术语出现次数与一致率、待复核项数量，不估算语义质量。
对同一案例的两次真实运行，可比较：

```bash
python /skills/weekly-skill/scripts/translation_compare.py --baseline /path/baseline/translation_review.json --candidate /path/candidate/translation_review.json --output /app/work/translation_ab.json
```

可选 stats JSON 只接收真实记录：`wall_seconds`、`model_requests`、`input_tokens`、`output_tokens`、
`manual_corrections`、`human_relation_accuracy` 和 `human_factual_accuracy`。缺失数据不补造；
机械一致性不等于语义正确，对照结果也不是官方得分。

## 最小接口示意（虚构，非正式案例）

输入原文块为 `"The control remained unchanged."`，实际任务要求英译中并保留双语对照。
Agent 在批次 checkpoint 中给出译文“对照组保持不变。”，完成意义、否定、限定、指代和逻辑关系复核。
合并器恢复原块 ID、精确偏移和源句 ID；审计通过后，`translation.md` 同时显示原文与译文，
`result.json` 使用当前案例的真实契约字段。该示例仅说明接口，不是任何固定案例的答案。

## 依赖与限制

- 通用准备、计划、合并和审计仅需 Python 3.10+ 标准库。
- PDF 坐标与预览分别需要 `pdftotext -bbox-layout` 和 `pdftoppm`；脚本不会静默安装依赖。
- PDF 栏序、跨栏、公式和页眉页脚均为候选。跨页续接只标记并携带上下文，不自动合并。
- 脚本不执行 OCR、视觉判断或表格语义还原；空白/稀疏文字层必须调用实际 OCR 工具或标记未解决。
- Agent 的 `pass` 记录是语义复核声明，脚本只能检查其完整性，不能替代人工或模型回读。
- 官方模型请求、时间与固定案例表现须以平台真实轨迹为准；本目录不包含正式案例、白板或预生成答案。
