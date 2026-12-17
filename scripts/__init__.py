"""命令兼容与项目工具。业务代码分别由 online 和 research 维护。

scripts/README.md 的分档描述静态引用线索，不能证明脚本正在执行或可安全删除。
当前选股入口见 online.a21337.cli。config.v7.SCHEDULE 仅为归档，修改入口或说明后重建索引。
"""

# 旧命令与正式实现同名。索引与隔离检查都从这个表定位源码，不在此导入业务模块。
COMMAND_PACKAGES = {
    "quant_v7": "online.p01",
    "pick_v7": "online.p01",
    "exit_v7": "online.p01",
    "check_sell_v7": "online.p01",
    "v7_fill": "online.p01",
    "v7_reconcile": "online.p01",
    "v7_shadow_daily": "online.p01",
    "v7_shadow_account": "online.p01",
    "huimaqiang_scan": "research.huimaqiang",
    "weibo_intraday_scan": "research.blogger",
    "blogger_common": "research.blogger",
}
