# 10 LaTeX 写作与编译（第二版）

## 改进

第一版只把源码放入临时 `main.tex`，容易丢失 `.bib`、图片、模板和子文件。第二版把整个工程复制到工作区，识别真实入口，检查缺图与未解析引用，按需要执行 BibTeX/Biber 和多轮编译，最终保留可编辑源码、真实日志、PDF 与预览。

依赖 Python 3.10+ 标准库，以及环境中声明的真实 TeX 引擎、参考文献工具和 PDF 渲染器；脚本不会安装或伪造编译器。主流程先运行 `python scripts/run.py prepare --input /input --work-dir /app/work`，再调用下面的工程工具，修改后重新编译，最后用 `python scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output`。

## 使用

```bash
python scripts/latex_project.py --source <真实工程目录> --work-dir <工作目录> --output <输出目录>
```

`compilation_report.json` 记录实际编译器、版本、命令、源码 SHA-256 和成功状态。只有每条必要命令成功且确实在入口对应目录产生非空 PDF，`compiled` 才是 `true`。没安装 TeX Live 时明确报告 `compiler_unavailable`。XeLaTeX 模板需选择相应引擎；嵌套入口、缺失 BibTeX/Biber 和预览失败均不会被算作真实编译通过。

完整答题仍需 Agent 按 `SKILL.md` 修改源码、阅读报错、检查 PDF，再经过共用 `prepare → semantic_draft → finalize` 流程。没有真实官方隐藏案例，本包不声称已经获得比赛分数。

## 安全

LaTeX 编译不是绝对安全的文本处理。不要启用 `--shell-escape`，先在沙箱检查不受信任工程的 `\write18`、外部路径与未知宏包。模拟编译器只用于本地分支测试，不能冒充 TeX Live 的真实编译证据。

## 最小接口示意（虚构，非正式答案）

输入包含 `case.json`、任务和 `source/main.tex`（引用 `sections/method.tex` 与 `refs.bib`）。用 `--source <实际工程> --entry source/main.tex` 调用，保留多文件结构。示意结果为 `result.json`、`source/`、真实编译日志和 `compilation_report.json`；只有真实生成非空 PDF 才另附 PDF 和逐页 PNG。没有编译器时状态为 `compiler_unavailable`，不声称编译成功。
