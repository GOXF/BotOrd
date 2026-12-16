# RunNorm 本地项目规则

- 这是独立项目，GitHub 仓库为 GOXF/RunNorm。保持本地提交；连接远端、上传、真实接入、合并、部署和切换均须另行明确授权。不要修改原 ai-workflow 工作区。
- 核心只用当前项目的 target。离线检查：先按 README 构建工作区，再运行 `cargo test --workspace --locked --offline --target-dir target -- --include-ignored`。浏览器只打开本机合成预览。缺少环境就记录未验证，不用演示代替签收。
- 不复制真实数据、私有配置、令牌、账本和已填验收表。compat/199 是固定测试输入，不运行其中的生产入口，不启用定时器或外部通道。
- 沿用提醒和回执机制，通知订阅只决定事件、渠道和免打扰。不增加第二个发送者。回执不明先对账，不重发。
