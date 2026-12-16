# RunNorm · 本地验证

## 本机检查
在工作区根目录使用缓存的锁定依赖，输出只放本项目 target。新环境首次准备依赖见仓库 README。

~~~text
cargo build --workspace --release --locked --offline --target-dir target
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked --offline --target-dir target -- -D warnings
cargo test --workspace --locked --offline --target-dir target -- --include-ignored
~~~

- `--include-ignored` 需要上一步生成的原生执行端；测试只临时复制已核 SHA-256的本机核心，不注册真实机器。
- 本机预览不访问 GitHub，工作台测试只在临时回环端口运行，不向真实渠道发送通知。

## GitHub 检查
每个 PR 和主线推送由 `.github/workflows/check.yml` 在 GitHub 自带机器上跑同样四步（公开仓库默认用 GitHub 机器）；检查不绿不合并。

## 外部验收
- 缺少机器、权限或独立验收记录时保留未验证状态。离线通过不代表已上线。
- 连接外部环境前先确认当前写入方。禁止新旧两端同时写入或重复发送提醒。
