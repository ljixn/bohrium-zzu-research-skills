# 01 文献文档解析（多栏与结构复核优化版）

## 目标

将真实科研 PDF 转换为可编辑、可定位、可复核的正文与结构结果，重点改善多栏阅读顺序、段落和章节重建、表格单元格归属、公式上下标保留及扫描页按需 OCR。脚本不生成固定科研答案，正式案例的语义判断和页面复核由运行中的 Agent 完成。

## 本版改动

- 以文本坐标和实际栏间空白检测一至三栏，不再只按页面中点划分；通栏元素按版面带进入阅读顺序。
- 合并同基线的相邻 PDF 文本片段，避免编号与标题、行首与后续文字被误切；栏间大间隔保持分离。
- 将文本行重建为段落，保留原始 block ID、页码和 bbox；支持带理由的跨页合并及逐页来源区域。
- 使用按文本长度加权的正文字号、粗体 flags 和整行粗体信号识别标题，降低图内小字与行内粗体造成的误报。
- 生成章节树，区分题注、脚注、参考文献和前置元数据候选。
- 表格保留表头、单元格坐标、行列和几何跨度，输出 HTML；续表只生成复核候选，不自动合并。旋转文字主导的图网格和低结构片段保留原始文本，不再作为已确认的表格正文跳过。
- 公式保留原始 spans、上下标角色和公式编号，并提供高分辨率局部图。
- 对无文字层或图像主导页面调用 Tesseract-compatible OCR，记录引擎、语言、分辨率和坐标；重叠的文本层/OCR 重复块会被去除并留痕。
- `reviewed_layout.json` 统一驱动 `document.md`、manifest、表格 HTML 和 `parsing_review.json`，避免复核后不同产物互相矛盾。
- 最终校验绑定真实 `output_contract`、case ID、PDF/正文/复核稿哈希、逐页可解码 PNG、覆盖计数及表格/公式/OCR 复核状态。

## 依赖与边界

必需运行能力为 Python 3.10+、PyMuPDF 和真实 PDF 渲染工具。PyMuPDF 不可用时，不得声称完成坐标提取。OCR 为按需可选能力，`--ocr-tool` 必须指向实际存在且兼容 Tesseract TSV 输出的可执行文件；其他 OCR 接口不能直接假定为兼容。

表格合并结构、跨页续表、公式 LaTeX 和 OCR 文本都需复核。当前实现不是通用版面分析系统，也不保证处理任意旋转、复杂嵌套表头、损坏字体或所有自然语言。无法读取的区域必须保留为部分完成或不确定性。

## 一次完整运行

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
python /skills/weekly-skill/scripts/pdf_workflow.py --pdf <manifest中的实际PDF> --manifest /app/work/material_manifest.json --work-dir /app/work --output /app/output
# 若确实需要 OCR，且环境提供兼容后端：
python /skills/weekly-skill/scripts/pdf_workflow.py --pdf <实际PDF> --manifest /app/work/material_manifest.json --work-dir /app/work --output /app/output --ocr --ocr-tool <实际可执行文件> --ocr-language eng
# Agent 查看 pdf_layout.json、全部页面和局部图，编写 layout_review.json 后：
python /skills/weekly-skill/scripts/pdf_workflow.py --pdf <实际PDF> --manifest /app/work/material_manifest.json --work-dir /app/work --output /app/output --review /app/work/layout_review.json
# Agent 按真实 output_contract 编写 semantic_draft.json：
python /skills/weekly-skill/scripts/run.py finalize --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --output /app/output
```

使用 OCR 的复核运行也必须保留相同的 `--ocr` 参数，确保复核对象与候选对象一致。合法修改通过更新 `layout_review.json` 或 `semantic_draft.json` 后重跑完成，不直接修改最终产物规避校验。

## 文件

- `SKILL.md`：Agent 执行流程、review 接口和成功边界。
- `scripts/pdf_workflow.py`：版面、结构、预览、OCR、复核和证据主流程。
- `scripts/pdf_inspect.py`：保留的轻量坐标探查工具；主流程优先使用 `pdf_workflow.py`。
- `scripts/run.py`：真实输入准备与最终校验入口。
- `common/`：随本 Skill 独立打包的公共实现。
- `task_gate.json`：最终必需产物与成功复核条件。

## 最小接口示意（虚构，非正式案例）

输入为一份含 `case_id` 和 PDF 的目录。上述流程生成 `document.md`、`result.json`、`validation.json`、`parsing_review.json`、`reviewed_layout.json`、逐页 PNG，以及检测到的表格 HTML。每个正文段落指向原始 block，每个表格单元格和公式也可作为证据来源。未完成的页面、OCR、表格或公式复核使结果保持 `partial`，不会自动变成 `success`。

## 验证范围

开发测试和 A/B 报告位于本提交目录之外。当前 34 项回归覆盖合成版面、真实合成 PDF 和完整复核/终态流程；另对公开的 [BERT 论文](https://arxiv.org/pdf/1810.04805.pdf)（16 页双栏）和 [Attention Is All You Need](https://arxiv.org/pdf/1706.03762)（15 页）完成候选提取与定向视觉检查。两份共 31 页均生成有效 PNG，无脚本警告；BERT 的标题/段落边界和 Transformer 的注意力图网格已据此修正。公开 PDF 烟测没有人工金标，不包含官方固定案例，也不构成解析准确率或官方提分证明。

本机未安装 Tesseract；OCR 测试覆盖不可用路径和明确标注为控制流的替代后端，不代表真实 OCR 识别准确率。正式提交前仍需同步有效的 `GITHUB_URL.txt` 目标并匿名核验公开作品与候选版本一致。
