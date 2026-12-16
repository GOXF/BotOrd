# 最小检查

- 接入文案或规则：在已构建目录执行 `.\RunNorm.cmd mcp-rules --check` 和 `cargo test -p runnorm --test intake --locked --offline --target-dir target`。核对目录、导出、旧路径与撤权。
- 任务、提醒、页面或恢复包：按[本机验证](../CI.md)构建整个工作区，并运行包含临时执行端安装的完整离线套件。
- 页面改动：已有 Node.js、playwright-core 和 Chromium 时运行 `node tests/links-browser.cjs`、`node tests/clock-browser.cjs`、`node tests/desktop-browser.cjs`。只用合成账本。

缺依赖写明未测项。日常接手不需要跑全部 CI，不要把测试回执写成真实交付。
