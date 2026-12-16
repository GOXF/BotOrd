# 本机版接入

从原页「AI 工作流 → 做事规则」复制[短开场白](templates/OPENING-SHORT.md)。只用一个项目时，把「」填为「RunNorm」即可。没有技能就读[完整步骤](templates/OPENING.md)。只拿到技能不会自动获得项目文件、Git 或写入权限。

## 在 RunNorm 根目录运行

1. `.\RunNorm.cmd init`：只列项目。留空让用户选，不读取其它项目。
2. `.\RunNorm.cmd init RunNorm`：核对指定项目。也可用编号 `1`。先按仓库 README 构建；之后不启动页面、不需要联网。Linux 用 `./target/release/runnorm` 替换启动器。
3. 按[通用规则](GLOBAL-RULES.md)读取项目的 README.md、AGENTS.md 和 handoff/state.md。命令只计算文件摘要，不显示项目正文、不替你理解交接。缺件、导出包没有 Git、没有基准时分别标为未核。
4. `.\RunNorm.cmd audit --fp`：与本次报告对照。指纹变化就加 `--all` 查明哪些文件变了，重读后再核。按[接入汇报](templates/reply.md)说清结果，等用户提出需求。

## 多个本机项目

默认只登记 RunNorm，不扫描磁盘、不读取旧清单。要增加项目，在源码外保管 UTF-8 JSON 对象，例如 `{"示例项目":"D:/Projects/Example"}`。只登记获准的本机绝对目录，不接受重名、纯数字名、上级路径或共享地址。清单和所核文件必须是普通文件，最大 1 MiB。

列出时用 `.\RunNorm.cmd init --projects ../projects.json`。选中时仍用同一份清单，例如 `.\RunNorm.cmd init 示例项目 --projects ../projects.json`。编号按清单顺序，清单有变先重列。外部项目只核三份资料，不运行其 Git 或代码。选错、读不到或有链接时停止，不能切回默认项目。

## 旧入口

`.\RunNorm.cmd list-projects` 列本机项目；`.\RunNorm.cmd audit --brief` 核本机规则；`.\RunNorm.cmd init-publish` 只导出到指定的新目录，见[技能说明](skills.md)。这些子命令替代原脚本，不执行服务器、GitHub 或机器检查。没有命令环境时见[平台说明](docs/platforms.md)。
