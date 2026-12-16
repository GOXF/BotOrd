# 规则名称、路径与指纹

在 RunNorm 根目录运行 `.\RunNorm.cmd mcp-rules --check` 自检；这是读取本地目录的命令，不启动服务。接手时用默认无外部配置的独立环境，不连接已有受管端。

可按名或相对路径取同一份内容，例如 global-rules 与 GLOBAL-RULES.md、opening 与 templates/OPENING.md。短版是 opening-short，技能头是 opening-skill。runnorm-init 是拼好的技能，不是第 28 份规则。原有七个规则技能名保留。

受管端只看已经获准且实际送达的内容，缺项不能从本机目录补齐。服务未启用时直接看[接入步骤](../onboarding.md)。

## 原生连接

1. 默认用编译后的 `runnorm mcp-rules`，通过标准输入输出一行一条 JSON-RPC。可用 `list_rules`、`fingerprint`、`get_rule` 和 `ref_search`，不提供执行命令或写任务的工具。
2. 确实需要 HTTP 时，显式运行 `runnorm mcp-rules --http 127.0.0.1 0`，从启动终端读取本次端口和 `/mcp` 路径。只接受本机 Host 和同源浏览器请求。启动前须由宿主安全注入 `RUNNORM_MCP_TOKEN`；客户端须携带匹配的 Bearer 凭据，未配置时不启动 HTTP 服务。不要把令牌写在源码、日志或共享配置里。
3. 设定 `RUNNORM_RULE_ENDPOINT` 时还必须提供 `RUNNORM_RULE_LEDGER` 指向已有的授权账本。每次只读同一已送达版本；已撤权、账本损坏、缺版本时拒绝读取，不回退成本机材料，不提供本机资料搜索。`RUNNORM_ROOT` 只用于显式指定规则来源。

这些命令不负责连接生产机器，不启动后台同步器。使用浏览器或聊天接手时，不需要配置 MCP。
