# B站 cookies 获取与交付（安全说明）

## 重要

Cookie 等同于登录凭证。不要发到聊天、不要提交到 git、不要用主账号。

## 方式 A：浏览器扩展导出（推荐）

1. 桌面 Chrome/Edge 登录 bilibili.com
2. 安装开源扩展 Get cookies.txt LOCALLY
3. 在 bilibili.com 页面点扩展，导出 Netscape 格式
4. 保存为：

   C:/Users/chmx0/.dsh/secrets/bilibili_cookies.txt

5. 确认文件开头：

   # Netscape HTTP Cookie File

## 方式 B：DevTools 手工

1. 登录 bilibili.com
2. F12 -> Application -> Storage -> Cookies -> https://www.bilibili.com
3. 至少需要：
   - SESSDATA（HttpOnly）
   - bili_jct
   - DedeUserID
   - DedeUserID__ckMd5
4. 复制为 Netscape 格式，不要只存 SESSDATA

## 交付

- 不要粘贴到聊天
- 只放在本机：
  C:/Users/chmx0/.dsh/secrets/bilibili_cookies.txt
- 告诉我“已放好”，我只读该文件
- 用完可删除；建议用一次性账号
- 文件 ACL 只给当前用户

## 注意

- SESSDATA 过期后需重新导出
- B站有风控/验证码，cookies 不保证所有接口可用
- 不要高频抓取；遵守 B站条款
- 不要下载/再分发受版权保护的视频
- 只做内部研究摘要

## 本次是否需要

不需要。当前负对照使用的是雪球全文 + 公开搜索摘要，未使用B站 cookies。
