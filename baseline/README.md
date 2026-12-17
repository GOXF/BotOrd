# BotOrd · 离线基线与兼容检查

下列检查使用 BotOrd 合成输入，不接入 GitHub、通知或真实执行端。先按[构建说明](../README.md)构建工作区。示例中的 `botord` 和 `botord-baseline` 指 `target/release/` 下的平台可执行文件。

| 对照 | 原生命令 | 核对范围 |
| --- | --- | --- |
| W01 | `botord-baseline` 或 `botord-baseline --stream` | 固定合成时钟、排序、已记录项与 48 小时边界。保留对已完成项的排序反例，不用于实际通知。 |
| W02 | `cargo test -p botord --test ci --test adapters --offline --locked --target-dir target` | 卡顿意图、回执、历史恢复、合并只读判断、单写与去重；没有真实网络端口。 |
| W03 | `botord rules inventory`、`botord audit --fp --all` | 27 个公开来源、旧名、模板与生成关系。受限项目只登记约定名称，不读取私有目录。 |
| 接入 | `botord init BotOrd`、`botord mcp-rules --check` | 文件指纹、选中项目、旧路径、只读入口。 |
| 工作台与服务 | `botord compat audit`、`botord demo` | 只核对固定输入或运行合成样本，不启动外部服务或定时器。 |

## 保留项目定制

`botord rules preview PREVIOUS SOURCE PROJECT NEW_DIRECTORY` 读取上次下发、新版和项目副本。新目录不得在任何输入目录内。校验旧锚点与相对链接，生成 `legacy/`、`before/`、`restore.json`；有定制冲突的原文保留在 `legacy/`，差异在 `review/`。输出含项目副本，只能保存在允许的私有空间。

`botord rules restore PREVIEW MANIFEST_SHA256 NEW_DIRECTORY` 用预览时独立留存的清单摘要验证全部成员，将原字节还原到**另一新目录**，不覆盖项目、预览或后来改动。未提交的定制不得用于公开打包。

## 本地认领

仅在受控的仓库外临时目录显式设置 `BOTORD_CLAIM_DIR`。`botord claim - 关键词 --who 持有人 --task 任务` 独占创建占位；`botord claim --list` 不显示代次凭据。续期、释放使用 `claim --renew 文件名` 或 `claim --release 文件名`，同时提供 `--who`、`--task`、`--generation`。旧代次不得更新新占位。认领回执不要提交到代码仓库。

**版本边界**：记录核对时的 BotOrd 提交号和平台。Rust 测试与可选浏览器测试只对本次构建有效，不代表已经接入真实机器。
