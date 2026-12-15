# 最小检查

- 接入文案或规则：运行 `python -B -X utf8 bin/mcp-rules.py --check` 和 `python -B -X utf8 tests/test_onboarding.py`，分别看目录完整性和接手行为。
- 任务、提醒、页面或恢复包：在完整源码根目录按[本机验证](../CI.md)离线构建并运行 `python -B -X utf8 check.py`。这会使用临时账本。
- 变更触及原页导航时，再按 README 的浏览器前提运行 `node tests/links-browser.cjs`。

缺依赖写明哪项未测。一次初始化不需要构建 Rust、跑全部 CI 或启动网页。
