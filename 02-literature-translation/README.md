# 02 文献翻译：第二版

## 这版做什么

让当前 Agent 真正阅读原文并完成翻译，而不是只使用 `case.json` 里已有的译文。
脚本负责两件事：整理真实材料、检查 Agent 草稿的来源与输出格式；脚本本身不会翻译，
也不会联网调用模型。没有完成语义草稿时会如实输出失败状态，而不是返回示例答案。

## 在官方 Agent 中怎样运行

在此 Skill 目录执行：

```bash
python scripts/run.py prepare --input /input --work-dir /app/work
```

然后按 `SKILL.md` 读取 `/app/work/material_manifest.json`、原文和 `/input/task.md`，
先确认真实 `output_contract`，再逐段翻译、维护术语表、核对数字与引用，写入
`/app/work/semantic_draft.json`。最后执行：

```bash
python scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

`prepare` 不是“一键翻译”。中间必须由 Agent 做语义工作。最终得到
`result.json`、`validation.json`、`run_log.txt`、完整双语 `translation.md` 和 `translation_review.json`。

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
