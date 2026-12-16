# 参与开发 · RunNorm

面向维护者和接手的 AI。日常使用见 [README](README.md)。

## 给下一个 AI 接手（只读）

在仓库根目录执行 `.\RunNorm.cmd init RunNorm`，或去掉项目名先看编号。再运行 `.\RunNorm.cmd audit --fp`。命令只显示规则和所选资料的摘要，不能代替阅读，也不会打开任务账本或执行外部项目代码。

[短开场白](templates/OPENING-SHORT.md) · [完整步骤](templates/OPENING.md) · [多个本机项目](onboarding.md) · [接手记录](handoff/state.md)。用 `.\RunNorm.cmd init-publish ../RunNorm-start` 向新目录导出纯文本和技能，见[用法](skills.md)。不要携带数据。

## 合成预览（不保存）

~~~powershell
$view = Join-Path $env:TEMP ("RunNorm-" + [guid]::NewGuid() + ".html")
.\RunNorm.cmd preview $view
~~~

打开生成的 HTML，右上角标有「预览 · 不保存」。它和本机版共用工作台模板、深色主题和字体。预览不派工、不发消息，不是日常记录入口。旧 HTML 不会随程序更新。

## 本地检查

在仓库根目录按 [README](README.md#第一次运行) 完成工作区构建后运行：

~~~powershell
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked --offline --target-dir target -- -D warnings
cargo test --workspace --locked --offline --target-dir target -- --include-ignored
.\RunNorm.cmd demo
.\RunNorm.cmd compat audit
.\RunNorm.cmd privacy-check
~~~

`--include-ignored` 会运行需要 `target/release/runnorm-core` 的执行端测试，只安装到一次性的临时目录。`demo` 使用临时账本模拟改期与中断对账：原时点 0 次，延期后 1 次，完成后 0 次，真实发送 0 次。`compat audit` 只检查内置的服务与入口清单，不安装任何单元。隐私检查只报告位置和类别，是启发式检查，发布前仍须复核提交范围和历史。

浏览器检查可选，需要已有 Node.js、playwright-core 和 Chromium；必要时用 `RUNNORM_CHROMIUM` 指定路径。日常使用不需要它们。以下测试使用合成数据，不要传入个人页面。

~~~powershell
node tests/desktop-browser.cjs
node tests/clock-browser.cjs
node tests/links-browser.cjs
node tests/live-browser.cjs $view
$trial = Join-Path $env:TEMP ("RunNorm-trial-" + [guid]::NewGuid() + ".html")
.\RunNorm.cmd trial $trial
node tests/trial-browser.cjs $trial
~~~

**交给复核人**：`.\RunNorm.cmd compat pending REVISION NEW_DIRECTORY` 在仓库外新目录生成 W22、W24 两份空表。REVISION 为已独立核实的完整小写提交号。自动化成绩、其他版本的回报和空表均不是人工验收。只在获准环境保管填好的记录。

## 代码和数据各放哪里

| 路径 | 用途 |
| --- | --- |
| app/src/、app/rules/ | Rust 本机服务、账本、规则、通知、离线回放和受控宿主接口 |
| core/src/ | 共用决策库和独立 JSON 行工具；工作台直接调用库，不启动子进程 |
| app/ui/、runnorm/ | 工作台、样式、浏览器交互和模块文档 |
| compat/ | 入口与服务核对清单、工作台内嵌字体；不含生产脚本和机器配置 |
| baseline/、app/tests/、tests/ | 选择器对照、Rust 集成测试及可选浏览器测试 |

- [离线核对范围](compat/README.md) · [通知设计参考](references/README.md) · [离线核对](baseline/README.md)。
- 项目源码与发行包以 [GOXF/RunNorm](https://github.com/GOXF/RunNorm) 为准。手册仅提供静态说明，不会连接本机账本。
- 本机项目标签不代表共享授权；此版本未自动开通多机同步、真实机器或外部通知。切换须另外核实单写、接收回执和回退条件。
