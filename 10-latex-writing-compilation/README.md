# 10 LaTeX 写作与编译（第三版）

## 本版能力

保留整个可编辑工程，安全处理真实 `{path,content}` 内联文件，拒绝穿越、绝对/盘符路径、符号链接及超限文件。工具发现 `environment/resources.yaml` 和 `PATH` 中的真实程序，支持显式引擎、嵌套入口、BibTeX/Biber、逐页 PNG、源码/PDF/PNG 哈希和完整返回码。

从工程根目录执行 `pdflatex sections/main.tex` 时，真实 TeX 把 `main.pdf/main.aux/main.bcf/main.log` 写在根目录；工具据此定位产物并在根目录运行参考文献工具，不再误查 `sections/main.*`。直接引擎使用辅助状态与最终日志判断收敛，受 `--max-passes`（默认 6）限制；早期轮次诊断存于 `pass_diagnostics`，最终未解决问题存于 `errors`。非零 BibTeX/Biber 不会被已有 PDF 掩盖。

自动引擎选择检查完整依赖图，即使使用 latexmk 也能从被包含的导言文件识别 XeLaTeX。latexmk 使用 `-norc` 且底层引擎显式 `-no-shell-escape`。biblatex 审计区分 biber/bibtex/bibtex8、现代引用命令和实际声明资源；越界依赖及 `\write18` 会在编译前拒绝。

## 使用

Python 3.10+ 标准库；真实编译需要环境中已有的 TeX 引擎、参考文献工具和 `pdftoppm`，脚本不会安装或伪造它们。

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
python /skills/weekly-skill/scripts/latex_project.py --source <真实工程目录> --work-dir /app/work/latex --output /app/output --resources <实际resources.yaml> --entry <声明入口> --engine <指定引擎>
# 修改后重复同一命令，最后：
python /skills/weekly-skill/scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

内联文件使用 `--inline-files /app/work/project_files.json --stage-dir /app/work/staged` 替代 `--source`，每次只接受实际 `{path,content}` 对象。source/work/output 必须两两不重叠且不嵌套。

## 清洁交付与复现

- `source/` 仅含真实构建前的可编辑输入；保留原始 `.bbl` 和 PDF 图片，排除生成的 aux/BCF/log/入口 PDF。`reproduce.md` 的命令可从该目录的干净副本重新构建。
- 每轮先移除旧 `paper.pdf`、PNG、日志和复现元数据；失败不会暴露旧成功产物。当前失败的报告/复现说明会如实标注失败。
- `compiled=true` 要求全部必要命令为 0、收敛、最终错误为空且根部新 PDF 具有 `%PDF-` 头。CLI：0=编译并渲染成功，2=编译/校验失败，3=无编译器，4=PDF 成功但渲染不可用/失败。
- `compilation_report.json` 记录实际版本、命令、哈希、当前 `.log`/`.blg` 和渲染状态。Agent 实际查看所有受影响页面后，才可另行记录视觉审查；工具始终保持 `visual_inspection_performed=false`。

完整答题仍需 Agent 按 `SKILL.md` 修改源码、阅读错误、审查 PDF 并完成语义草稿。模拟编译器仅用于明确标注的本地控制流测试，不是 LaTeX 编译证据。

## 本地测试

```bash
python -m unittest -v tests.test_latex_project tests.test_remaining_latex tests.test_latex_real_nested
```

前两项是静态/控制流测试；`test_latex_real_nested` 在工具存在时运行真实嵌套 BibTeX、清洁副本重建、Biber、latexmk/XeLaTeX、未解析引用和参考文献失败。当前开发环境已提供这些工具；缺少对应工具时真实测试明确跳过，不把跳过称为通过。
