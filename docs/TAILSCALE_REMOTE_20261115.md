# Tailscale 远程接入（2026-11-15）

## 已完成

- Tailscale 1.104.7 已安装，服务运行
- 已登录 chmx0929@
- 主机名 quant-dragon
- Tailscale IPv4 100.110.195.49
- MagicDNS quant-dragon.tail531a3c.ts.net
- Tailscale Serve 443 → http://127.0.0.1:63401
- Tailscale Serve 8443 → http://127.0.0.1:8766（登录桥）

## 远程访问步骤

1. 手机/电脑安装 Tailscale 并登录同一个 tailnet
2. 先打开登录桥：

https://quant-dragon.tail531a3c.ts.net:8443/

3. 它会设置 tailnet 域名的 DSH cookie 并跳转：

https://quant-dragon.tail531a3c.ts.net/

4. 之后直接打开 443 地址即可

## 验证

本机通过 tailnet TLS 验证：

- 8443 登录桥 302
- 443 DSH 200

## 登录桥

scripts/tailscale_auth_bridge.py

- 监听 127.0.0.1:8766
- 读取 ~/.dsh/.credentials.yaml
- 生成 tailnet 域名 cookie（含 :443 备选）
- Domain=.tail531a3c.ts.net, Secure, HttpOnly, SameSite=Lax
- 有效期 30 天

## 重启后

Tailscale Serve 配置持久化；但 Python 登录桥是后台进程，重启后不会自动启动。需要重新运行：

E:/anaconda3/python.exe scripts/tailscale_auth_bridge.py

如需要，可加开机自启任务。

## 安全

- 仅 tailnet，不使用 Funnel
- 8443 登录桥只对 tailnet 可见
- 建议 tailnet ACL 只允许自己的设备
- 不要把 63401 暴露到公网
