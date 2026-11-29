# 10 LaTeX 写作与编译（第三版）

## 改进

第三版保留整个工程，安全处理真实 `{path,content}` 内联文件，拒绝穿越、绝对/盘符路径、符号链接及超限文件。工具发现 `environment/resources.yaml` 和 `PATH` 中的编译/渲染程序，支持显式引擎、嵌套入口与 BibTeX/Biber 路径；每轮移除旧 PDF，记录源码和 PDF 哈希、全部返回码与根因分类，始终保留可编辑源码和复现说明。

依赖 Python 3.10+ 标准库，以及环境中声明的真实 TeX 引擎、参考文献工具和 PDF 渲染器；脚本不会安装或伪造编译器。主流程先运行 `python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work`，再调用下面的工程工具，修改后重新编译，最后用 `python /skills/weekly-skill/scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output`。

## 使用

```bash
python /skills/weekly-skill/scripts/latex_project.py --source <真实工程目录> --work-dir /app/work/latex --output /app/output --resources <实际resources.yaml> --entry <声明入口> --engine <指定引擎>
```

`compilation_report.json` 记录实际编译器、版本、命令、源码/PDF SHA-256、渲染状态和成功状态。只有每条必要命令成功且确实在入口对应目录新产生非空 PDF，`compiled` 才是 `true`。没安装 TeX Live 时明确报告 `compiler_unavailable`。Agent 必须实际查看逐页 PNG 后才可填写 `visual_review` 和 `visual_inspection_performed`。

完整答题仍需 Agent 按 `SKILL.md` 修改源码、阅读报错、检查 PDF，再经过共用 `prepare → semantic_draft → finalize` 流程。本机没有 TeX 引擎；控制流测试用明确标注的模拟编译器，只证明状态分支，不是实际 LaTeX 编译证据。

## 安全

LaTeX 编译不是绝对安全的文本处理。不要启用 `--shell-escape`，先在沙箱检查不受信任工程的 `\write18`、外部路径与未知宏包。模拟编译器只用于本地分支测试，不能冒充 TeX Live 的真实编译证据。

## 最小接口示意（虚构，非正式答案）

输入包含 `case.json`、任务和 `source/main.tex`（引用 `sections/method.tex` 与 `refs.bib`）。用 `--source <实际工程> --entry source/main.tex` 调用，保留多文件结构。示意结果为 `result.json`、`source/`、真实编译日志和 `compilation_report.json`；只有真实生成非空 PDF 才另附 PDF 和逐页 PNG。没有编译器时状态为 `compiler_unavailable`，不声称编译成功。
