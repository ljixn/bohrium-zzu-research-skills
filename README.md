# Bohrium ZZU Research Skills

本仓库公开玻尔高校挑战赛第三版的九个科研 Skill。每个目录均为可独立提交的 UTF-8 文本资源，含 `SKILL.md`、使用说明和必要的 Python 辅助脚本。

## 作品目录

| 题目 | 作品 |
|---|---|
| 01 文献文档解析 | `01-literature-document-parsing/` |
| 02 文献翻译 | `02-literature-translation/` |
| 04 Nanopublication | `04-nanopublication/` |
| 05 文献知识图谱构建 | `05-literature-knowledge-graph/` |
| 06 学术语言润色 | `06-academic-language-polishing/` |
| 07 参考文献与引用管理 | `07-reference-citation-management/` |
| 08 引言与相关工作写作 | `08-introduction-related-work/` |
| 09 方法与实验章节写作 | `09-methods-experiments/` |
| 10 LaTeX 写作与编译 | `10-latex-writing-compilation/` |

## 使用

进入一个作品目录，阅读其 `README.md` 与 `SKILL.md`。公共工作流为：读取真实 `/input/case.json`、`task.md` 和 `output_contract`，用 `scripts/run.py prepare` 整理材料，由 Agent 完成实际语义工作并写草稿，再用 `finalize` 生成并校验 `/app/output/result.json`。

Python 3.10+ 标准库支持公共脚本。PDF/OCR、Office 渲染和 LaTeX 编译依赖各运行环境在 `environment/resources.yaml` 中声明的实际工具；缺失时必须报告限制，不能用模拟结果替代真实结果。

本仓库不包含正式测试答案、赛事隐藏材料、提交 ZIP、账号凭据或会话轨迹。README 中的最小示例均为虚构接口示意，不代表官方得分或正式案例输出。
