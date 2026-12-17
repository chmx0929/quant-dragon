# -*- coding: utf-8 -*-
"""历史数据和独立面板的统一适配层。

probe_all 按当前配置检查通道。可用性取决于本机连接和授权，过往探测不能代表现状。
正式 A21337 任务的行情与风险输入见 online/a21337/provider.py 及 docs/DATA_MANIFEST.md。
"""
from .adapters.base import ChannelStatus, Record
from .registry import REGISTRY, probe_all

__all__ = ["ChannelStatus", "Record", "REGISTRY", "probe_all"]
