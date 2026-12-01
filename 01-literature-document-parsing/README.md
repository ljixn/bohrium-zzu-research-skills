# 01 文献文档解析（第三版）

## 解决什么

第一版主要读取 `case.json` 中的现成文本，无法真正读取外部 PDF，还会按字数估算页码。第二版改为：先列出真实材料，再读取 PDF、记录原页码和区块坐标、生成页面 PNG，要求 Agent 检查双栏与扫描页后输出结果。

`pdf_inspect.py` 的坐标和双栏候选使用 PyMuPDF（`fitz`）；本机没有安装它时会如实提示，不会声称已经识别。PNG 渲染使用环境已有的 `pdftoppm`。官方评测环境应优先读取 `environment/resources.yaml`，使用赛事提供的 PDF/OCR 工具。

第三版新增 `scripts/pdf_workflow.py`：保留真实页码、坐标、跨栏标题与左右栏候选顺序、重复页眉页脚候选、表格与上下标/公式候选；真实页图保存到最终 `/app/output/previews`，不再只留在临时目录。所有候选都必须由 Agent 对照页图复核，不能宣称自动完成 OCR、表格语义或公式还原。

本次补强了来源一致性与失败保留：enrich 前同时核对当前 PDF、提取报告和 manifest 的 SHA-256，声明了来源版本时也拒绝不一致；不得手改哈希绕过。只有真实 PNG 才列入预览。依赖、渲染或 enrich 失败时，`parsing_review.json` 明确失败/限制，已有源文本仍保存在可编辑 `document.md`；没有文本时该文件明确标为部分产物，不伪造 OCR 或视觉核验。

## 一次完整运行

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
# Agent 阅读 task.md、真实 PDF 和材料，按 SKILL.md 写 /app/work/semantic_draft.json
python /skills/weekly-skill/scripts/pdf_workflow.py --pdf <manifest中的实际PDF> --manifest /app/work/material_manifest.json --work-dir /app/work --output /app/output
python /skills/weekly-skill/scripts/run.py finalize --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --output /app/output
```

`prepare` 只是准备工作，不是完成答题。`finalize` 会验证 `case_id`、真实来源块 ID、证据引文和草稿结构；不验证“科学内容是否理解正确”，这需要 Agent 对照原文与页面预览检查。缺少草稿时会明确写出失败结果，不会使用示例答案补齐。

## 文件

- `SKILL.md`：官方 Agent 的英文执行手册。
- `scripts/pdf_inspect.py`：可选 PDF 坐标提取、双栏候选和页面预览工具。
- `scripts/pdf_workflow.py`：跨栏候选、坐标、表格/公式候选与真实页面 PNG 主流程。
- `scripts/run.py`：调用共用准备/校验工具。
- `common/`：随本 Skill 一起提交的独立公共代码副本。

限制：没有保证支持所有 PDF 字体、任意多栏、复杂合并单元格或 OCR 纠错；必须查看实际页面，并诚实标注无法还原的区域。

## 最小接口示意（虚构，非正式答案）

输入：`case.json` 含 `case_id` 和 `paper.pdf` 路径，`task.md` 指定需要解析的结构。调用上述 `prepare → pdf_workflow → Agent 逐页核验并写 semantic_draft.json → finalize`。示意结果包括 `result.json`（区块含真实页码和 bbox）、完整 `document.md`、`parsing_review.json` 及实际生成的页面 PNG。任何无法读取的页面必须标为 `partial` 并列出原因。
