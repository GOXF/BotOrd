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
- 待做（第二阶段）：后台任务与推送清单、站点登录条目与用法、项目×机器、带宽/流量配额/重置日/订单号、云账号、分流规则、服务商工单链接、SSH 公钥对应机器、CI 编译机负载、其他机器的定时任务与备份；待办区改为可编辑。
