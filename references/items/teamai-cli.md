---
title: Tencent/teamai-cli
url: https://github.com/Tencent/teamai-cli
type: 项目
license: MIT
seen: 2026-12-14
tags: [工作流, 事件订阅]
status: 借鉴
snapshot: https://github.com/Tencent/teamai-cli/blob/db06e4554447a24fcbe2ccf8b8589ef2aed4d51d/src/webhook.ts
---

## 摘要
- 团队工作流与事件筛选的设计参考。

## 借鉴了
- 按事件筛选接收渠道。RunNorm 在原推送明细上增加订阅与免打扰，保留原提醒和发送记录。

## 没借鉴
- 不引入第二套发送服务，不用外部仓库作为本项目运行时依赖。
