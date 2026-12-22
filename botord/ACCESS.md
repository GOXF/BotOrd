# 访问方式：本机、局域网、服务器

BotOrd 有三种打开方式，账本格式相同。

| 场景 | 命令 | 地址 | 密码 |
|---|---|---|---|
| 本机 | `botord local`（或双击启动器） | 每次启动随机端口和路径，只有本机能开 | 不需要 |
| 局域网 | `botord serve 0.0.0.0:8790` | `http://电脑的局域网IP:8790/`，可收藏 | 需要 |
| 服务器 | `botord serve 127.0.0.1:8790`，前面放 HTTPS 反向代理 | `https://你的地址/`，可收藏 | 需要 |

## 设置访问密码

`serve` 没有密码不会启动。运行 `botord passwd` 随机生成一个密码，只显示一次；想自己定就用 `botord passwd --stdin` 从标准输入读入（8 到 256 个字符）。改密码会让所有浏览器重新登录。账本目录里只保存加盐哈希（`access.json`），不保存明文。改密码后重启 `serve`。

浏览器打开地址会先进入 BotOrd 登录页，输入访问密码即可，登录状态保留一年，服务重启也不掉；登录页支持浏览器「保存密码」。账本目录的 `sessions.json` 只存会话的哈希。页面里的「退出」会注销当前浏览器。输错会等 1 秒再提示。脚本也可以用 HTTP Basic（用户名随意，密码为访问密码）。

## 局域网

在要常开的那台电脑上运行 `botord serve 0.0.0.0:8790`，同一网络的手机、电脑用 `http://它的IP:8790/` 打开。局域网内是 HTTP，密码以明文经过本地网络；不要把这个端口映射到公网。

## 服务器（Linux + systemd）

`serve` 只监听 127.0.0.1，由反向代理提供 HTTPS。示例服务：

```ini
[Unit]
Description=BotOrd shared workbench
After=network.target

[Service]
User=botord
WorkingDirectory=/opt/botord
ExecStart=/opt/botord/botord serve 127.0.0.1:8790
Restart=always

[Install]
WantedBy=multi-user.target
```

Caddy 示例（有域名时自动申请证书）：

```
botord.example.com {
    reverse_proxy 127.0.0.1:8790
}
```

共享地址下「退出」只注销登录，不停止服务；在服务器上停止服务才会关。云防火墙只需放行 HTTPS 端口，8790 不要对外开放。
