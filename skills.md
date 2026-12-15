# aiw-init 的使用与交付

短开场白负责告诉接手者怎么开始；[完整步骤](templates/OPENING.md)才是第 0–5 步的正本。技能只在前面拼接[技能头](templates/OPENING-SKILL-HEAD.md)，不是另一份流程。

在 RunNorm 根目录运行 `python -B -X utf8 bin/init-publish.py ../RunNorm-start`。目标必须是源码外、父目录已存在的新目录。导出后核对：
- OPENING-SHORT.md：发给能读 RunNorm 项目的 AI；在「」里填项目名或留空。
- init.txt：不能加载技能时直接阅读的完整步骤。
- skills/aiw-init/SKILL.md：支持文件技能的平台可手工导入；去掉头部和空行后与 init.txt 逐字节相同。

不自动安装、不改机器设置、不发布到网络。模板或规则不完整就停止，修复来源后换新目录重试。首次使用和更新后都应重新比对当前规则，不采信旧技能中的状态。
