# 飞书插件安装（2026-11-15）

## 已安装

- 包：dsh-plugin-feishu 0.7.2
- 来源：npm registry（pnpm supply-chain 校验通过）
- 安装位置：C:/Users/chmx0/.dsh/profiles/desktop
- 已加入 profile bundles：
  - @deepseek-ai/dsh-base
  - @deepseek-ai/dsh-web-app
  - dshmarket
  - dsh-leekbox
  - dsh-plugin-feishu
- 依赖已装：@larksuiteoapi/node-sdk、qrcode 等
- 插件模块可 import：Config/apply/inject/name

## 已配置

cordis.patch.yml 增加 feishu 覆盖：

- workdir: E:/quant-dragon
- agentPreset: ptc
- permissionPreset: workspace-write
- requireMentionInGroup: true

appId/appSecret 留空，等待飞书扫码创建应用。

## 启用步骤

1. 完全退出 DeepSeek Harness（托盘退出，不是只关窗口）
2. 重新打开
3. 左侧出现「飞书」图标
4. 点「扫码创建应用」
5. 用飞书手机 App 扫码确认
6. 应用自动创建并作为机器人加入
7. 在飞书里私聊机器人，发送：/whoami
8. 把返回的 open_id 填进 allowedOpenIds，限制只有你能用
9. 发送 /status、/new 测试

## 飞书应用权限

插件 README 要求：

- im:message
- im:message:send_as_bot
- im:chat:readonly
- im:message.p2p_msg:readonly
- contact:user.base:readonly（建议）

事件：

- im.message.receive_v1（长连接）
- card.action.trigger（长连接回调）

应用功能：启用机器人。

扫码创建流程会自动预填最小权限；仍需企业管理员审核发布。

## 安全

- 长连接出网，不需要公网回调
- 不开放 63401 到公网
- 默认 workspace-write + 工具审批；不要改成 danger-full-access
- allowedOpenIds 留空时任何能私聊机器人的人都能用；务必填自己的 open_id
- 一个飞书应用只能接一个 DSH 实例
- 插件是 MIT，社区维护；升级前看 release

## 回滚

已备份：

- package.json.before-feishu
- cordis.patch.yml.before-feishu
- pnpm-lock.yaml.before-feishu

恢复后重启 DSH 即可。

## 已知限制

- 需要重启 DSH 才会加载新 bundle
- 扫码建应用需要飞书企业/开发者权限
- 群聊默认必须 @ 机器人才响应
- 飞书 API 有频率限制

## 文档参考

- https://www.npmjs.com/package/dsh-plugin-feishu
- https://github.com/suveng/dsh-plugin-feishu
- https://dshplugin.online/plugins/suveng--dsh-plugin-feishu


## 实际绑定（2026-11-15 22:06）

- App ID：cli_aa730797de78dd1b
- 机器人名：Deepseek Harness
- 长连接状态：online
- workdir：E:/quant-dragon
- allowedOpenIds：ou_49afac12905e6c35770bf1be3fe3aa13
- 已发送测试消息，等待用户回复 /whoami 或 /status
- 配置热更新后日志确认 allowedOpenIds=1

注意：appSecret 只保存在 profile 配置中，未写入本文档；profile 文件 ACL 已限制到当前用户。
