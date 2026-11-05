# -*- coding: utf-8 -*-
"""回测缓存层 —— 统一的**写盘 / 读盘 / 体检 / 清理**。

背景（2026-10-01 第三轮工程审计 P1-2）
=====================================

1. **写盘失败被静默吞掉**。4 个回测脚本（`backtest_ab_tx` / `backtest_ab_v2` /
   `backtest_portfolio` / `backtest_plan_portfolio`）各自写了一份：

       try:
           with cache_f.open("wb") as f: pickle.dump(out, f)
       except Exception:
           pass          # ← 磁盘满 / 权限 / 长路径全部无声无息

   后果：表现为「下次跑又要重新拉 400MB 行情」，但没有一行日志能指向这里。
   统一到 `dump_pickle()` 后，失败会打 stderr 并计数，可被巡检读走。

2. **缓存体积失控且是单点浪费**。实测 `data/backtest/cache/` = 1.3GB，其中
   `marketx_{start}_{end}.pkl` **单文件 395MB**（A 股全市场 × 543 交易日 × 9 字段）。
   而 `days[0]/days[-1]` 只差一天就会多存一份等大的副本 ——
   于是 `marketx_20240102_20260929.pkl` 与 `marketx_20240102_20260930.pkl`
   同时躺在那里，合计 790MB。`prune_cache()` 按「窗口族」只保留最近 N 份。

★ 口径提醒：本目录下的文件全部是**可重建的派生物**（`.gitignore` 已声明），
  删除后重跑回测即可恢复，**不会影响任何交付物**。
  但清理默认 dry-run，必须显式确认才真删。
"""
from __future__ import annotations

import pickle
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402

#: 回测缓存的统一落点（此前 4 个脚本各自用 `RESULT_DIR / "cache"` 拼，值相同）
CACHE_DIR = DATA_DIR / "backtest" / "cache"

#: 写盘失败计数（进程级），供巡检 / 冒烟读取
_DUMP_FAILS = {"count": 0, "samples": []}

#: 「窗口键控」缓存 —— 名字里带 `_YYYYMMDD_YYYYMMDD`，窗口挪一天就多一份，
#: 且单份极大（`marketx_*` 约 395MB）。默认只清理这几族。
#: `plan_*` / `portfolio_themes_*` 按**参数**键控、单份仅几 MB 且会被复用，
#: 不参与默认清理（误删会让几何扫参白跑一遍）。
WINDOW_KEYED_PREFIXES = ("marketx_", "market_", "limits_")

_DATE_PAIR = re.compile(r"_(\d{8})_(\d{8})")


def _date_key(name: str) -> tuple[str, str]:
    """从文件名里取 (start, end)；取不到返回 ("", "")。"""
    m = _DATE_PAIR.search(name)
    return (m.group(1), m.group(2)) if m else ("", "")


def group_key(name: str) -> str:
    """把文件名归到「族」：`marketx_20240102_20260930.pkl` → `marketx`。

    无 `_YYYYMMDD_YYYYMMDD` 段时退化为去掉扩展名的整个文件名
    （即「参数键控」文件各自独立成族，默认不会被清理）。
    """
    m = _DATE_PAIR.search(name)
    return name[:m.start()] if m else Path(name).stem


def dump_pickle(path: Path, obj, tag: str = "cache") -> bool:
    """写 pickle 缓存；**失败不静默**（打 stderr + 计数），返回是否成功。

    ★ 不抛异常是刻意的：缓存写失败不应让整轮回测崩掉（数据在内存里仍可用），
      但必须留下痕迹 —— 这正是原实现 `except: pass` 的问题所在。
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as f:
            pickle.dump(obj, f)
        return True
    except Exception as e:  # noqa: BLE001
        _DUMP_FAILS["count"] += 1
        if len(_DUMP_FAILS["samples"]) < 5:
            _DUMP_FAILS["samples"].append((path.name, f"{type(e).__name__}: {e}"))
        print(f"[{tag}] 缓存写盘失败 {path.name}: {type(e).__name__}: {str(e)[:120]}"
              f"（不影响本次结果，但下次仍要重算）", file=sys.stderr)
        return False


def load_pickle(path: Path, tag: str = "cache"):
    """读 pickle 缓存；不存在 / 损坏时返回 None（并打 stderr 说明原因）。"""
    if not path.exists():
        return None
    try:
        with path.open("rb") as f:
            return pickle.load(f)
    except Exception as e:  # noqa: BLE001
        print(f"[{tag}] 缓存读盘失败（按未命中处理）{path.name}: "
              f"{type(e).__name__}: {str(e)[:120]}", file=sys.stderr)
        return None


def dump_failures() -> dict:
    """写盘失败统计快照。"""
    return {"count": _DUMP_FAILS["count"], "samples": list(_DUMP_FAILS["samples"])}


def prune_reset() -> None:
    """清零写盘失败统计（**仅供测试**；线上调用会抹掉巡检要看的信号）。"""
    _DUMP_FAILS.update({"count": 0, "samples": []})


def cache_report(cache_dir: Path | None = None) -> dict:
    """体检缓存目录：总量 / 文件数 / 按族聚合 / 最大的若干文件。"""
    d = cache_dir or CACHE_DIR
    if not d.exists():
        return {"dir": str(d), "exists": False, "total_bytes": 0, "files": 0,
                "groups": {}, "top": []}
    groups: dict[str, dict] = {}
    entries: list[tuple[int, str]] = []
    total = 0
    for p in sorted(d.iterdir()):
        if not p.is_file():
            continue
        try:
            sz = p.stat().st_size
        except OSError:
            continue
        total += sz
        entries.append((sz, p.name))
        g = groups.setdefault(group_key(p.name), {"files": 0, "bytes": 0})
        g["files"] += 1
        g["bytes"] += sz
    entries.sort(reverse=True)
    return {"dir": str(d), "exists": True, "total_bytes": total, "files": len(entries),
            "groups": {k: v for k, v in sorted(groups.items(),
                                              key=lambda kv: -kv[1]["bytes"])},
            "top": entries[:10]}


def prune_plan(cache_dir: Path | None = None, keep: int = 1,
               prefixes: tuple[str, ...] = WINDOW_KEYED_PREFIXES) -> dict:
    """算出「要保留哪些 / 要删哪些」，**不执行任何删除**。

    规则：对每个族（默认只处理 `WINDOW_KEYED_PREFIXES` 命中的窗口键控族），
    按 `(end 降序, start 升序)` 排序后保留**最新 keep 份**，其余列为待删。

    ★ 排序键为什么是 `(end↓, start↑)` 而不是单纯的日期元组升序：
      缓存名是 `marketx_{start}_{end}.pkl`，
        `marketx_20240102_20260930.pkl`（1 年 9 个月的宽窗口，395MB）
        `marketx_20260901_20260930.pkl`（1 个月的窄窗口，1MB）
      若按 `(start, end)` 升序取最后一份，会**保留窄窗口、删掉宽窗口** ——
      恰好把最有价值的缓存丢掉、留下没用的那个。改为「终点最新优先，
      同终点取窗口更宽者」，符合「下次回测大概率用最新且完整的那段」。
    `keep <= 0` 表示该族全删。名字里没有日期对的族跳过（无法判定新旧）。
    """
    d = cache_dir or CACHE_DIR
    fams: dict[str, list[tuple[tuple[str, str], Path]]] = {}
    for p in sorted(d.glob("*.pkl")) if d.exists() else []:
        key = group_key(p.name)
        if prefixes and not any(p.name.startswith(pre) for pre in prefixes):
            continue
        dk = _date_key(p.name)
        if dk == ("", ""):
            continue
        fams.setdefault(key, []).append((dk, p))
    out: dict = {"dir": str(d), "keep": keep, "families": {}, "delete": []}
    for key, items in sorted(fams.items()):
        # 两趟稳定排序：先 start 升序，再 end 降序 ⇒ 同 end 内保留 start 更早（更宽）的。
        items.sort(key=lambda t: t[0][0])
        items.sort(key=lambda t: t[0][1], reverse=True)
        keep_set = set() if keep <= 0 else {p for _, p in items[:keep]}
        del_items = [p for _, p in items if p not in keep_set]
        out["families"][key] = {
            "total": len(items),
            "keep": [p.name for _, p in items[:keep]] if keep > 0 else [],
            "delete_n": len(del_items),
            "delete_bytes": sum(p.stat().st_size for p in del_items if p.exists()),
        }
        out["delete"].extend(del_items)
    return out


def prune_cache(cache_dir: Path | None = None, keep: int = 1,
                prefixes: tuple[str, ...] = WINDOW_KEYED_PREFIXES,
                dry_run: bool = True) -> dict:
    """按 `prune_plan` 清理缓存。默认 `dry_run=True`（只报告不删）。"""
    plan = prune_plan(cache_dir, keep=keep, prefixes=prefixes)
    freed = 0
    deleted: list[str] = []
    if not dry_run:
        for p in plan["delete"]:
            try:
                sz = p.stat().st_size
                p.unlink()
                freed += sz
                deleted.append(p.name)
            except OSError as e:  # noqa: PERF203
                print(f"[cache] 删除失败 {p.name}: {e}", file=sys.stderr)
    plan["dry_run"] = dry_run
    plan["deleted"] = deleted
    plan["freed_bytes"] = freed
    return plan
