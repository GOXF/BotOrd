# RunNorm · 有序

独立本地开发版。用合成数据复演任务、日程、提醒、通知订阅与复盘，不需要原仓库、GitHub 或后台服务。

## 先看页面

在项目根目录打开 PowerShell。需要 Python 3.10+、Rust 工具链和 Cargo.lock 中已缓存的依赖；无需登录。首次使用先构建：

~~~powershell
cargo build --release --offline --locked --target-dir target -p runnorm-core
$view = Join-Path $env:TEMP ("RunNorm-" + [guid]::NewGuid() + ".html")
python -B -X utf8 -m runnorm preview $view
~~~

打开命令输出中的 HTML 文件。首页看「今日」→ 查看阻塞原因和证据；到「后台 → 推送明细」选择六类事件的接收渠道，试用跨夜免打扰、查看模拟回执。**预览不保存、不派工、不发消息**，刷新即可重置。

## 本地检查

~~~powershell
python -B -X utf8 -m runnorm demo
python -B -X utf8 check.py
~~~

第一条用临时账本模拟一次提醒延期与任务完成。原时点 0 次，延期后 1 次，完成后 0 次，真实发送 0 次。第二条在本项目 target 目录构建，运行 Rust 测试、原页回放、单元模板核对及 Python 场景测试。Windows 场景还需要本机的 Git for Windows 与 Windows PowerShell。依赖缺失会停止，不自动联网安装。

运行 `python -B -X utf8 baseline/bench.py` 对照新旧提醒选择器，或 `python -B -X utf8 baseline/rules_preview.py` 演练规则更新和还原。[结果怎样读](baseline/README.md)。独立版只有本地测试，不把原仓 CI 记录当成新版验收。

**独立版盲测**：把上面的 `preview` 换成 `trial`，用另一个新文件名生成。只使用这一版输出的卷号；旧版试卷须在对应版本单独复算，不能沿用到新版本。原仓 #201 的试卷和答卷不适用于独立版；自动化结果不算真人签收。

**交给复核人**：在完整项目或其源码解压目录运行 `python -B -X utf8 baseline/compat.py pending REVISION NEW_DIRECTORY`。把参数换成独立核对过的 40 位候选提交号及项目外的新目录。生成 W22 验收、W24 旧入口两份空表，无需原仓和网络；不会覆盖旧目录。空表不代表验收，已填记录只留在获准环境。

## 代码和数据各放哪里

| 路径 | 用途 |
| --- | --- |
| core/ | Rust 决策核心，负责调度、任务、健康检查和路由 |
| runnorm/ | Python 本地账本、任务、提醒与通知、兼容页面、验收与回退逻辑 |
| compat/199/ | 固定的原控制台公开源码与模板片段，作为只读输入 |
| baseline/、bin/ | 离线回放、核对与兼容辅助模块，不是启动服务的入口 |
| tests/ | 使用临时目录、模拟端口及合成数据的独立测试 |

- [模块说明与原工单对应](runnorm/README.md) · [兼容来源和边界](compat/README.md) · [通知设计参考](references/README.md)。
- 原 ai-workflow 继续负责现有工作流。历史、工单、PR、测试分支留在原仓。本项目无远端、无部署流程、无真实数据。旧系统的规则主本、接入配置、审批和历史记录不随代码迁移。
- 真实运行仍只允许一个写入方、一个提醒发送出口。独立项目不代表已切换；测试通过也不代表完成现场验收。
