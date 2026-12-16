# RunNorm · 离线核对资料

运行 `runnorm compat audit` 检查随包资源。程序只读取本机文件，不安装服务、启动定时器或访问网络。

- `routes.json`：工作台深链、命令、接口和服务的核对清单，以及两个需要独立登记的客户端分组。清单中的项目不代表服务已开启。
- `units.json`：15 个服务和定时器的公开指纹、时间约束。只用于核对独立证据，不含启动命令、机器名、账号、脚本或运行配置。加载、运行和启用状态须现场确认，不能由清单推断。
- `pulse/fonts/`：两款工作台内嵌字体；主题样式在 `app/ui/pulse.css`。工作台、预览和练习页不向外取字体。
- 工作台资料库列出 27 份项目内的规则与说明，另有一份[订阅设计参考](../references/items/teamai-cli.md)。索引不包含私人资料。入口、任务与试用验收见[模块说明](../runnorm/README.md)。

在完整源码目录中运行 `cargo test --locked --offline --target-dir target -p runnorm --test adapters --test desktop`，可复核模拟回执、接口及本机保存。真实渠道与机器须单独授权、单独验证。
