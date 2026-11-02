# -*- coding: utf-8 -*-
"""通道注册表与全局体检。"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from .adapters.base import ChannelStatus
from .adapters.mcp_adapters import ALL_ADAPTERS

REGISTRY = {a.name: a for a in ALL_ADAPTERS}


def probe_all(live_mcp: bool = True) -> list[ChannelStatus]:
    """对所有通道做体检。

    参数
    ----
    live_mcp : 是否对 MCP 通道做真实调用（Python 无法直接调 MCP，
               故这里的 MCP 通道返回的是**声明式状态**，
               真实连通性由 Agent 在会话中复核）。
               ★ 当前实现**未使用**该参数（历史遗留签名，保留以免破坏调用方）——
                 行为恒等于「MCP 只报声明式状态」。
    """
    out: list[ChannelStatus] = []
    for a in ALL_ADAPTERS:
        try:
            out.extend(a.probe())
        except Exception as e:  # noqa: BLE001
            out.append(ChannelStatus(a.name, "probe", False, 0, 0, str(e)[:200]))
    return out


def save_report(statuses: list[ChannelStatus], path: Path | None = None) -> Path:
    """把体检结果写成 JSON 报告（默认 `logs/connector_health_<时间戳>.json`）。

    返回实际写入路径。内容是「一次运行一个文件」，不做覆盖 —— 便于对照两次体检
    之间哪个通道退化了；`total/ok/fail` 是**本次**状态的计数，不跨运行累加。
    """
    root = Path(__file__).resolve().parent.parent
    path = path or (root / "logs" / f"connector_health_{datetime.now():%Y%m%d_%H%M%S}.json")
    payload = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "total": len(statuses),
        "ok": sum(1 for s in statuses if s.ok),
        "fail": sum(1 for s in statuses if not s.ok),
        "items": [s.to_dict() for s in statuses],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    st = probe_all()
    p = save_report(st)
    ok = sum(1 for s in st if s.ok)
    print(f"体检完成：{ok}/{len(st)} 通过")
    for s in st:
        flag = "OK  " if s.ok else "FAIL"
        print(f"  [{flag}] {s.channel:12s} {s.capability:18s} n={s.sample_count:<4} {s.note or s.error}")
    print(f"报告：{p}")
