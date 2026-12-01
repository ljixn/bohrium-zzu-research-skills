# 02 文献翻译：第三版

## 这版做什么

让当前 Agent 真正阅读原文并完成翻译，而不是只使用 `case.json` 里已有的译文。
脚本负责两件事：整理真实材料、检查 Agent 草稿的来源与输出格式；脚本本身不会翻译，
也不会联网调用模型。没有完成语义草稿时会如实输出失败状态，而不是返回示例答案。

## 在官方 Agent 中怎样运行

在此 Skill 目录执行：

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

然后按 `SKILL.md` 读取 `/app/work/material_manifest.json`、原文和 `/input/task.md`，
先确认真实 `output_contract`，再逐段翻译、维护术语表、核对数字与引用，写入
`/app/work/semantic_draft.json`。最后执行：

```bash
python /skills/weekly-skill/scripts/translation_audit.py --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --coverage-json /app/work/coverage.json --output /app/output --finalize
```

`prepare` 不是“一键翻译”。中间必须由 Agent 做语义工作。最终得到
`result.json`、`validation.json`、`run_log.txt`、完整双语 `translation.md` 和 `translation_review.json`。

第三版审计会阻止漏段、重复段、空译文、源文不符、数字/公式/单位/URL/DOI 缺漏被当作完整翻译。本次覆盖 Unicode 负号、上下标、希腊/数学符号、定界及普通等式、°C/℃ 和常见 Unicode 单位，也会拒绝译文新增数字或数字上下标。正常引用本地化与“Figure→图”只是人工核对警告。术语表目标译名未覆盖所有实际出现位置时是阻断错误；如确需变体，必须在 `variant_blocks` 中逐个填写真实块 ID 和已复核的理由，不能用无来源的豁免绕过检查。`cat` 不会误匹配 `Catalyst`，中文术语仍按连续短语匹配。若契约字段不叫 `segments`，通过 `--segments-json /app/work/segments.json` 提供同一对齐数组，不修改官方字段。缺漏时使用 `--allow-partial` 保存并标记部分完成，不能宣称成功。

审计直接读取契约声明的 `glossary` / `terminology` / `terminology_table` / `bilingual_terminology` / `term_mapping` 等术语字段，也支持等长的 `english_terms` + `chinese_terms` 或 `source_terms` + `target_terms`；条目中可使用 `english_term`、`source_term`、`chinese_term`、`target_term` 等别名。机械重写 `translation_review.json` 时会保留草稿或原 Agent 审核中的 `semantic_checks`。草稿、segments 或 coverage JSON 缺失/损坏会返回 2、写失败审核，并使旧的最终成功状态失效；不会 traceback 后保留假成功。

若任务明确排除了参考文献或某些辅助字段，用 `/app/work/coverage.json` 对**所有**源块逐项登记 `translate` / `excluded` / `unresolved`；排除项必须写明 `reason` 和实际 `task_basis`，并在审计命令中增加 `--coverage-json /app/work/coverage.json`。工具会把同一清单保存为 `/app/output/coverage.json`，供最终门控和交付复核。不要删改原 manifest 或把术语表误当成正文漏译。完整草稿必须提供 Agent 实际填写的非空 `semantic_checks`，机械审计不会代做语义判断。

## 相比第一版的改动

- 提供明确的草稿入口与最终校验，不再要求手工覆盖 `result.json`。
- 保留真实段号、来源文件和页码；不另造示例 `case_id`。
- 术语覆盖标题、正文、图注和结论；核对数字、单位、公式、否定与引用。
- 遇到扫描件、错序、缺字、语言混杂时，记录未解决项，不假装已识别。

## 最小接口示意（虚构，非正式答案）

输入：`case.json` 含 `case_id`，正文块为 `"The control remained unchanged."`，`task.md` 要求完整双语翻译。Agent 建立该块与输出段落的对应，译文示意为“对照组保持不变。”，并保留源块 ID。`result.json` 使用真实 `output_contract` 字段，`translation.md` 含源文/译文，`translation_review.json` 记录覆盖、术语、数字和否定的实际检查。这里只展示接口，不是任何正式案例内容。

## 依赖与边界

Python 3.10+ 标准库即可运行接口和测试。PDF 优先调用环境中已有的
`pdftotext`，或使用已安装的 `pypdf`/`fitz`；脚本不会偷偷安装依赖。
OCR、栏序、图片公式和复杂表格必须由 Agent 按 `environment/resources.yaml`
提供的工具渲染核验。共用 `common/` 模块必须随此 Skill 保留。
