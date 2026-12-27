# BotOrd · 有序

[在线项目手册](https://goxf.github.io/BotOrd/) · [运行流程图](https://goxf.github.io/BotOrd/flow.html) · [功能模块](botord/README.md) · [接入](onboarding.md) · [恢复源码](botord/UPGRADE.md)

**[下载 BotOrd · Windows x64](https://github.com/GOXF/BotOrd/releases/latest/download/BotOrd-windows-x64.zip)** · [版本与校验值](https://github.com/GOXF/BotOrd/releases/latest)

Windows 用户请完整解压 `BotOrd-windows-x64.zip`，双击 `BotOrd.cmd`。历史版本请按对应发行说明核对附件名称和校验值。

成品包已含 Rust 程序，不需要安装 Python、Node 或 Rust。任务、提醒和 SQLite 账本都在本机。在线手册是静态页面，不能读取或修改本机任务。

**从旧版升级**：先退出所有工作台，备份原账本所在的整个数据目录，再把程序解压到新目录。仅有旧账本时，BotOrd 会在原位置继续使用，不移动、删除或覆盖它。若新旧目录都有账本，程序会停止打开，须先分别备份并确认。新旧程序不要同时打开；若看不到原任务，先停止写入，核对系统账号和账本位置。

## 第一次运行

**已有可信的本平台可执行文件**：Windows 双击 `botord.exe`，或在终端运行 `botord.exe local`。日常工作台只需这个文件。接入、规则审计和打包命令还需要完整源码目录，不能只复制程序。

**只有源码**：使用稳定版 Rust 工具链和本机 C 编译器（Windows：MSVC Build Tools 与 Windows SDK）。仓库默认离线；首次构建缺缓存时，只在允许联网的机器执行第一行准备锁定依赖。

~~~powershell
cargo --config net.offline=false fetch --locked
cargo build --workspace --release --locked --offline --target-dir target
.\target\release\botord.exe self-test
~~~

`self-test` 只使用内存，不打开现有账本。验证后双击 **BotOrd.cmd**；它优先使用本目录 `target\release\botord.exe`，缺少时才尝试按锁文件离线构建。**切换分支或更新源码后必须重新构建**，不要沿用上次的可执行文件。Linux 在仓库根目录运行 `./target/release/botord local`，下文的 `.\BotOrd.cmd` 可替换为 `./target/release/botord`。

## 直接使用本机版

保留启动窗口，浏览器显示 BotOrd 深色工作台。无需填写验收表。

1. **任务 → ＋ 任务**：输入内容，可选象限、截止日期和一个提醒。点「添加」。
2. 点任务 → **编辑**：改名、改期、清空日期，或用「＋ 加提醒」设置多个时间，最后点「保存」。同名任务的原文要能区分。
3. **日程 → 今天 / 接下来的一次性安排**：查看截止日、过期任务和提醒。点任一行回到原任务；「后台 → 推送明细 → 任务待办」也能点开提醒详情。按北京时间显示，**只在页面里看，不弹系统消息，不连接任何发送渠道**。标完成后停掉提醒，取消完成后需重新设置。
4. 提示「已保存到本机」后点右上角「退出」。下次再双击打开。只是关掉标签页不会关闭启动窗口，可用窗口里显示的本机地址重新进入。多窗口内容冲突时，旧页不能覆盖新页；复制改动后刷新。

页面开着时，到了提醒时间或跨过午夜，会在下一次日程刷新时更新（正常约 30 秒，切回页面时也会检查）。昨天确认但没完成的计划优先列为待核对，不会自动改期。午夜仍在写的自问留在原日期，选「今天」再写新一天。

**工作台的其他入口**

- **更多 → 项目协作 → 做事规则 → 接手项目 · 开场白**：复制给新对话。把「」填成「BotOrd」会直接核对本机项目；留空先列项目等你选。对方没有技能就展开「完整步骤」。不装插件，不需要服务器。
- **库 → 资料库 → 项目资料**：离线搜索 27 份项目文档与 1 份[通知设计参考](references/items/teamai-cli.md)。按标题、文件名或标签筛选，例如 `Tencent 事件订阅`。展开条目可看项目内的文件位置。
- **后台 → 推送明细 → 任务待办 → 点提醒 → 查看原任务**：按任务编号直接打开，改过名或显示同名也不用搜索。展开 **任务记录**，可按版本核对名称、截止日、计划、改期原因、标完成或取消完成。新记录按北京时间显示；旧记录没有可靠时间时只列版本。这里不是通知送达记录。
- **任务 → 选一条任务 → 计划与依赖**：记录项目名称、负责人、优先级、预计分钟、承诺、依赖和下一步。这里的项目和负责人是本机标签，不授权、不派工。可保存草稿，也可明确确认或取消计划。
- **日程 → 今天 → 今日计划**：输入可用分钟重算，按日期、项目、负责人筛选。默认每天 480 分钟，可单独保存当天容量。重算不会改任务；确认改期时写明原因。截止日、计划日和提醒彼此独立。「项目协作 → 现在卡在哪」只列本机待核对项，外部状态未知。「任务更新」按这条任务的版本显示北京时间；旧版本没有可靠时间时显示「未知」。保存其他任务、容量或个人自问不会刷新这条任务的时间。
- **任务详情 → 管理提醒**：添加每天或每周的时间，按所选时区计算、按北京时间显示。可暂停、恢复、稍后 10 分钟或取消。每条任务最多 20 个提醒。**后台 → 推送明细 → 通知订阅**可保存六类事件的渠道偏好和免打扰时段；只记偏好，不连接渠道，不隐藏日程，不产生送达回执。
- **任务 → 今年主线**可编辑方向。**日程 → 自问**可填写近七天的个人记录，点别处保存。下方「项目复盘」按北京时间对照当天的确认计划、标完成、取消完成和手动标记。临时完成的任务也会出现。点任务名可核对原记录，标完成不等于已核实交付。复盘不读取个人自问或聊天。采纳建议才建明日待办，重复采纳不会重复建单。当天为同一任务补记其他复核原因后，点「查看原待办」即可；新增标记不会自动采纳。

没有现有账本时，首次打开为空。新账本默认保存在 `%LOCALAPPDATA%\BotOrd\local.db`；没有设置 `LOCALAPPDATA` 时使用 `~/.local/share/BotOrd/local.db`。已有旧账本的用户请保留原目录，不要按新路径手动搬迁。程序不会扫描或导入外部数据。账本是普通 SQLite 文件，不是加密保险箱；不要放入代码仓库或分享。备份前先退出全部本机版窗口，再复制整个数据目录。恢复时先保留现有副本。只监听 127.0.0.1 的临时端口，不要转发地址。外部服务未连接。外链、在线队列和真实推送不启用。个人自问与任务在同一个本机文件中分开存放；七天是页面回看范围，不是自动删除期限。

## 局域网和服务器访问

除了本机的 `local`，`botord serve 地址:端口` 提供固定地址，可收藏，必须先用 `botord passwd` 设置访问密码。局域网用 `0.0.0.0:8790`，服务器用 `127.0.0.1:8790` 加 HTTPS 反向代理。详见[访问方式](botord/ACCESS.md)。

## 给下一个 AI 接手（只读）

在仓库根目录执行 `.\BotOrd.cmd init BotOrd`，或去掉项目名先看编号。再运行 `.\BotOrd.cmd audit --fp`。命令只显示规则和所选资料的摘要，不能代替阅读，也不会打开任务账本或执行外部项目代码。

[短开场白](templates/OPENING-SHORT.md) · [完整步骤](templates/OPENING.md) · [多个本机项目](onboarding.md) · [接手记录](handoff/state.md)。用 `.\BotOrd.cmd init-publish ../BotOrd-start` 向新目录导出纯文本和技能，见[用法](skills.md)。不要携带数据。

## 合成预览（不保存）

~~~powershell
$view = Join-Path $env:TEMP ("BotOrd-" + [guid]::NewGuid() + ".html")
.\BotOrd.cmd preview $view
~~~

打开生成的 HTML，右上角标有「预览 · 不保存」。它和本机版共用工作台模板、深色主题和字体。预览不派工、不发消息，不是日常记录入口。旧 HTML 不会随程序更新。

## 本地检查

在仓库根目录完成上面的工作区构建后运行：

~~~powershell
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked --offline --target-dir target -- -D warnings
cargo test --workspace --locked --offline --target-dir target -- --include-ignored
.\BotOrd.cmd demo
.\BotOrd.cmd compat audit
.\BotOrd.cmd privacy-check
~~~

`--include-ignored` 会运行需要 `target/release/botord-core` 的执行端测试，只安装到一次性的临时目录。`demo` 使用临时账本模拟改期与中断对账：原时点 0 次，延期后 1 次，完成后 0 次，真实发送 0 次。`compat audit` 只检查内置的服务与入口清单，不安装任何单元。隐私检查只报告位置和类别，是启发式检查，发布前仍须复核提交范围和历史。

浏览器检查可选，需要已有 Node.js、playwright-core 和 Chromium；必要时用 `BOTORD_CHROMIUM` 指定路径。日常使用不需要它们。以下测试使用合成数据，不要传入个人页面。

~~~powershell
node tests/desktop-browser.cjs
node tests/clock-browser.cjs
node tests/links-browser.cjs
node tests/live-browser.cjs $view
$trial = Join-Path $env:TEMP ("BotOrd-trial-" + [guid]::NewGuid() + ".html")
.\BotOrd.cmd trial $trial
node tests/trial-browser.cjs $trial
~~~

**交给复核人**：`.\BotOrd.cmd compat pending REVISION NEW_DIRECTORY` 在仓库外新目录生成 W22、W24 两份空表。REVISION 为已独立核实的完整小写提交号。自动化成绩、其他版本的回报和空表均不是人工验收。只在获准环境保管填好的记录。

## 代码和数据各放哪里

| 路径 | 用途 |
| --- | --- |
| app/src/、app/rules/ | Rust 本机服务、账本、规则、通知、离线回放和受控宿主接口 |
| core/src/ | 共用决策库和独立 JSON 行工具；工作台直接调用库，不启动子进程 |
| app/ui/、botord/ | 工作台、样式、浏览器交互和模块文档 |
| compat/ | 入口与服务核对清单、工作台内嵌字体；不含生产脚本和机器配置 |
| baseline/、app/tests/、tests/ | 选择器对照、Rust 集成测试及可选浏览器测试 |

- [离线核对范围](compat/README.md) · [通知设计参考](references/README.md) · [离线核对](baseline/README.md)。
- 项目源码与发行包以 [GOXF/BotOrd](https://github.com/GOXF/BotOrd) 为准。手册仅提供静态说明，不会连接本机账本。
- 本机项目标签不代表共享授权；此版本未自动开通多机同步、真实机器或外部通知。切换须另外核实单写、接收回执和回退条件。

## 项目名称与保留名

**BotOrd · 有序** 是项目主名称，写作 BotOrd，以免误读为 bo-tord。Bot 指机器人；Ord 取自 `order`，让人联想到“秩序”和“指令”，不是正式译名，也可能被理解为订单或序数。设计目标是由你安排任务的轻重缓急、指定 AI；如果执行中断，先核实原执行是否停止，再决定谁来接手。

**BotRows**（`botrows`）是独立保留名，可以指“一排排机器人”，也可留给未来的“执行清单”。Rows 也有“争吵”的意思，用“执行清单”能说明这里指的是多行记录。它不是已上线的模块，也不代表另一套调度系统。

例如，未来的执行清单可以一行显示一条任务，分列项目、执行者、最近进展、证据和 PR，方便查看或批量处理。任务 `T-001` 换人接手时，更新“执行者”一列即可，不换行、不换编号、不重复建单。
