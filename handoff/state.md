# BotOrd · 本机接手记录

- Rust 本机版以 [Releases](https://github.com/GOXF/BotOrd/releases) 的标签和提交号为准。按对应版本的实际附件名下载并核对校验值；历史包使用随包说明中的启动器。当前源码先按 README 构建，用 `botord self-test` 做纯内存检查。发布不代表用户已换版或生产服务已切换。
- 已有：本机工作台的任务、改期、日程、提醒和本地保存。提醒仅在页面显示，通知订阅只保存偏好。启动器会打开当前用户的本机账本，接入核对不需要启动它。
- 本次接手：从「项目协作 → 做事规则」复制开场白，或运行 `.\BotOrd.cmd init BotOrd`。重新核对本地提交、工作区与规则总指纹。解压版没有 Git 元数据，不能据此判断线上版本。
- 待核：真实设备、外部通知回执和多人协作须在授权环境中分别验证。本机离线检查不代替这些验收。
- 下一步：说明你确实读过什么、目前还有哪些缺口，然后等待用户需求。不要自动迁移旧数据、发布、联网或接管运行。

## 全貌页（2026-12-27 Hark，PR #21）
- 线上：2026-12-27 15:53 北京起 app.botord.com 跑默认分支 codex/runnorm-local（1fd44fe，#21 合并，带入原叠放 PR #15–#20，已关闭）；默认分支 = 线上。CI：.github/workflows/ci.yml（GitHub 自带机器，先 release 构建再 cargo test + self-test）。
- 入口 `/overview`（登录后 303 到 `#p19`）。「全貌」中心 10 页：#p19 机器、#p20 线路、#p25 订阅与节点、#p21 监控、#p22 域名、#p23 账号与凭据、#p24 服务商与到期、#p26 待办、#p27 备份、#p28 定时任务。旧 #p8 设备、#p9 探针、#p10 VPS 监控 已并入（自动转到 #p19 / #p21），从导航去掉。
- 数据：后端 GET `__overview` 读服务器 root 定时写的脱敏清单副本（`BOTORD_OVERVIEW`，默认 /var/lib/botord-feed/overview.json）+ 现有设备/探针实时数据；只含库条目名，不含任何钥匙。POST `__overview/edit`（用途/备注/到期/服务商后台链接，写回登记表，root 中转写前备份）、`__overview/refresh`（触发重新生成清单）都经 `sudo -n` root 中转（`BOTORD_OVERVIEW_CTL`）。中转与定时单元在服务器上，不在仓库，说明见服务器私密目录。
- 前端：`app/ui/overview.js`（由 ui::console() 注入 console.html 的 @@OVERVIEW@@）。密码库条目按前缀「MCP/」「SSH/」分栏，不写死旧条目名。
- 冒烟测试：`tests/ui/overview_smoke.py`（Playwright，按 data-testid）。
- 第二阶段（PR #23，hark/overview-p2）：新页 #p29 后台任务与推送（jobs、push_channels 链路与 24h 成败）、#p30 站点、#p31 项目×机器、#p32 CI（编译机忙闲）；云账号与 SSH 公钥并入 #p23，控制台/工单链接并入 #p24，分流并入 #p25；定时任务与备份按机器分组；机器卡加带宽/流量配额/重置日/订单号/角色（machines[] 优先，其次 machine_extra）。全站搜索覆盖新块；缺块/缺字段显示「暂无」。新渲染在 `app/ui/overview2.js`（与 overview.js 一起注入 @@OVERVIEW@@）。
- 机器卡 MCP 库条目：优先读清单的 `vault_mcp`；没有时按条目名第二段（整段或其中的词，如「开发机 DESKTOP-…」）对机器 id/名字/别名，不看第三段（「经某机中转」之类说明）。
- 待办可编辑：POST `__overview/todo`（同 edit 的鉴权/同源/JSON 检查，`overview::valid_todo` 形状检查）→ `sudo -n botord-overview todo`；协议 add{file,text} / done|undone{id} / edit{id,text}，text 一行 ≤300 字。回包的 todo（含 edit 后的新 id）就地替换。`todos[].editable===false` 或没有 id 的只读；`gh.mark` 为 merged/stale 时显示标记和 PR 链接。
- `/overview` 不再 303：直接出工作台，浏览器保留 `#p20` 等锚点，没有锚点时前端补 `#p19`。未登录时仍先去登录页，登录后回首页（登录页 CSP 不允许脚本，锚点不随登录保留）。
- 合成数据：`tests/fixtures/overview-p2.json`、`overview-empty.json`、`vault-catalog.json`；冒烟 `BOTORD_FIXTURE=p2|empty`（见 tests/ui/overview_smoke.py 文件头）。

## 定时页（2026-12-28 Hark，PR #27，未合并）
- 控制中心 #p33「定时」：登记任务表（机器、做什么、当前频率北京人话、下次运行、上次结果、落地位置）+ 只读区（资产清单里的各机定时器/后台任务与清单内部采集，去掉登记过的与系统定时器）+ 修改记录。
- 只有服务器定时登记表里的任务能改，且只改频率；预设 `interval{minutes}` / `hourly{minute}` / `daily{time}` / `weekly{days[1..7],time}` / `custom{expr}`，时间一律北京。登记表与清单只在服务器，不进仓库。
- 接口（鉴权同其他接口；POST 需同源 `Origin` + `Content-Type: application/json`）：`GET __sched` → `{ok,tasks[],readonly[],history[],read_at}`；`POST __sched/set {id,freq}`；`POST __sched/undo {id}`（撤销该任务最近一次修改，当前值仍等于那次改后的值才行）。set/undo 回包是整份新数据 + `result{ok,rolled_back,next,detail}`。
- 读写走与 #24/#26 同一个 root 中转（`sudo -n <中转> sched|sched-set|sched-undo`）：中转再校验、加锁、改前快照、写（systemd 写 drop-in 覆盖并 daemon-reload/restart；cron 只改那一行五个时间字段；Windows 计划任务经桥）、读回（systemd 比对 Timers* + 实读 NextElapse；cron 比对那一行，下次运行按表达式算并注明）、读回不对自动写回快照并标红、每次写审计（谁/何时/旧值/新值/结果）。Rust 侧只做形状校验（`app/src/sched.rs`），前端 `app/ui/sched.js`。
- 冒烟：`tests/ui/sched_smoke.py`（合成夹具 `tests/fixtures/sched-registry.json`、`sched-inventory.json`、`sched-world.json`；中转要按上面协议回包；给 `BOTORD_SCHED_PVSTATE` 时顺带验读回失败自动回滚）。
