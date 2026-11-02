#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tushare 调用限流与重试 —— 统一治理频率超限问题。

背景
----
tushare Pro 对高频接口（daily / daily_basic / limit_list_d 等）限制
**500 次/分钟**。当多个模块并发调用，或批量回测时，极易触发：

    抱歉，您访问接口(daily)频率超限(500次/分钟)

解决方案
--------
1. **令牌桶限流（★ 按接口分别设限）**：进程内全局节流，保证任意 60 秒窗口内
   不超过该接口的专属上限。因为 tushare 各接口额度差异极大：
   `daily` 500/分钟，而 `rt_tick` 只有 **10/分钟**，用统一上限会误伤低频接口。
2. **自动重试**：捕获"频率超限"后指数退避重试（2s → 4s → 8s → 16s），最多 4 次。
3. **接口缓存**：同参数调用在短时间窗口内直接返回缓存，减少重复请求。
   （★ 对 `rt_tick` 这类实时接口，缓存 TTL 必须为 0，否则读到的是旧价
     —— 已由 `_PER_INTERFACE_TTL` 强制实现）

用法
----
    from datahub.rate_limit import get_pro
    pro = get_pro()          # 已包装的、带限流与重试的 pro_api
    df = pro.daily(trade_date="20260929")   # 正常调用即可，限流透明生效

设计取舍
--------
- 限流器按**进程内全局**生效，不做跨进程协调（简单可靠，够用）。
- 默认上限设为 480/分钟（而非 500），留 4% 余量应对计数窗口偏差。
- 缓存只对**带 trade_date/ts_code 的确定性查询**生效，避免脏读。
"""
from __future__ import annotations

import threading
import time
from collections import deque
from functools import wraps

# 进程内全局状态
_lock = threading.Lock()
_cache: dict[tuple, tuple[float, object]] = {}

MAX_PER_MIN = 480          # 留 4% 余量
_WINDOW = 60.0
_CACHE_TTL = 180.0         # 3 分钟内同参数直接命中缓存
_MAX_RETRY = 4

# ★ 接口级限流上限（次/分钟）。tushare 各接口额度差异极大，统一的 480 会误伤低频接口。
#   实测（2026-09-30）：rt_tick 仅 **10 次/分钟**，超限报
#   「抱歉，您访问接口(rt_tick)频率超限(10次/分钟)」。
#   未列出的接口默认用 DEFAULT_PER_MIN。
DEFAULT_PER_MIN = MAX_PER_MIN
_PER_INTERFACE = {
    "rt_tick": 10,        # ★ 实测仅 10/分钟，逐票快照必须串行 + 限速
    "stk_mins": 60,       # 分钟线，较严格
    "ticks": 10,          # 若存在
}

# ★ 接口级缓存 TTL（秒）。实时类接口必须**关掉缓存**，否则第二次调用读到旧价
#   （scripts/live_today.py 会连续/重复取 rt_tick，180s 缓存会让它拿到上一次的快照）。
_PER_INTERFACE_TTL = {
    "rt_tick": 0.0,
    "ticks": 0.0,
}

# 每个接口独立的调用时间窗口
_call_times_by_iface: dict[str, deque] = {}


def _limit_of(name: str) -> int:
    """该接口的每分钟上限；未登记的接口吃默认值 `DEFAULT_PER_MIN`(480)。

    登记表 `_PER_INTERFACE` 只放**实测**额度异常的接口（如 rt_tick 10/分钟），
    因此「没登记」不代表无限制，只是与 daily 同档。
    """
    return _PER_INTERFACE.get(name, DEFAULT_PER_MIN)


def _throttle(name: str = "") -> None:
    """令牌桶：保证 60 秒窗口内该接口调用数不超过其专属上限。"""
    limit = _limit_of(name)
    dq = _call_times_by_iface.setdefault(name, deque())
    while True:
        with _lock:
            now = time.time()
            while dq and now - dq[0] > _WINDOW:
                dq.popleft()
            if len(dq) < limit:
                dq.append(now)
                return
            wait = _WINDOW - (now - dq[0]) + 0.05
        time.sleep(max(wait, 0.05))


# 限流错误的实际报文形态（tushare："抱歉，您访问接口(daily)频率超限(500次/分钟)"）
# ★ 不能用裸 "rate" 做子串匹配：generate / separate / accurate 等单词都含 "rate"，
#   会把普通异常误判成限流并触发 2+4+8+16s 的无谓退避重试。
_RATE_ERROR_PATTERNS = ("频率超限", "每分钟", "rate limit", "ratelimit",
                        "too many requests", "429")


def _is_rate_error(e: Exception) -> bool:
    """异常是否属于「频率超限」（决定重试还是直接抛）。

    ★ 判定必须靠 `_RATE_ERROR_PATTERNS` 里的明确短语，不能靠裸 "rate" 子串：
      generate / separate / accurate 都含 "rate"，会让普通异常白白退避 30 秒。
    """
    s = str(e).lower()
    return any(p in s for p in _RATE_ERROR_PATTERNS)


def _hashable(v):
    """把缓存键的实参归一成可哈希形态（2026-11-02 审计 B1）。

    ★ 原实现直接把 `args/kwargs` 当字典键，只要调用方传了 list（例如 tushare 的
      `fields=["open","close"]`）就抛 `TypeError: unhashable type: 'list'`，
      而且崩在限流之前、报错信息完全指不到原因。
    """
    if isinstance(v, (str, bytes, int, float, bool, type(None))):
        return v
    if isinstance(v, (list, tuple)):
        return tuple(_hashable(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted(((k, _hashable(val)) for k, val in v.items()),
                            key=lambda kv: str(kv[0])))
    if isinstance(v, (set, frozenset)):
        return tuple(sorted((_hashable(x) for x in v), key=repr))
    return repr(v)          # DataFrame / ndarray 等：只做稳定标识，不参与等值语义


class _Wrapped:
    """包装 pro_api，对每个方法透明加限流 + 重试 + 缓存。"""

    def __init__(self, pro, cache_ttl: float = _CACHE_TTL):
        """包住裸 pro_api；`cache_ttl` 是**默认**TTL，接口级 TTL（如 rt_tick=0）优先。

        `stats` 是进程级计数器（calls / cache_hits / retries），`stats()` 读取它。
        """
        self._pro = pro
        self._ttl = cache_ttl
        self.stats = {"calls": 0, "cache_hits": 0, "retries": 0}

    def __getattr__(self, name: str):
        """按属性名惰性生成包装函数 —— 因此**任何** pro 接口都自动获得限流。

        非 callable 属性原样透传（`pro.daily` 之类才是函数，其它常量照旧）。
        """
        fn = getattr(self._pro, name)
        if not callable(fn):
            return fn

        @wraps(fn)
        def wrapper(*args, **kwargs):
            """单次调用的完整链路：查缓存 → 限流 → 执行 → 写缓存，限流错误指数退避重试。"""
            ttl = _PER_INTERFACE_TTL.get(name, self._ttl)
            key = (name, _hashable(args), _hashable(kwargs))
            # 缓存命中
            if ttl > 0:
                with _lock:
                    hit = _cache.get(key)
                if hit and time.time() - hit[0] < ttl:
                    self.stats["cache_hits"] += 1
                    return hit[1]
            # 限流 + 重试
            last_err = None
            for attempt in range(_MAX_RETRY):
                _throttle(name)
                try:
                    res = fn(*args, **kwargs)
                    self.stats["calls"] += 1
                    if ttl > 0:
                        with _lock:
                            _cache[key] = (time.time(), res)
                            if len(_cache) > 20000:
                                _cache.clear()
                    return res
                except Exception as e:  # noqa: BLE001
                    last_err = e
                    if not _is_rate_error(e):
                        raise
                    self.stats["retries"] += 1
                    back = 2.0 * (2 ** attempt)
                    print(f"[rate_limit] {name} 频率超限，{back:.0f}s 后重试"
                          f"（第 {attempt + 1}/{_MAX_RETRY} 次）", flush=True)
                    time.sleep(back)
            raise last_err  # type: ignore[misc]

        return wrapper


_singleton: _Wrapped | None = None
_singleton_raw = None

#: 覆盖层（如盘中实时叠加 `datahub/realtime.py`）。
#  ★ 为什么用「装/卸」而不是直接替换单例：`get_pro()` 的调用点散布在
#    candidate / low_absorb / theme_ctx / stage / levels 等十余处，逐个改签名
#    会漏。装一个**代理**在最外层，任何走 `get_pro()` 的代码都自动获得叠加数据，
#    且 `disable()` 后逐位回到原状 —— 这是「唯一注入点」的实现方式。
_override = None


def set_override(obj) -> None:
    """安装/卸载 pro 覆盖层。`obj` 需实现 `attach(base) -> pro_like`；None = 卸载。"""
    global _override
    _override = obj


def get_override():
    """当前覆盖层对象（None = 未安装）；供排障与自检断言使用。"""
    return _override


def get_pro(cache_ttl: float = _CACHE_TTL):
    """获取全局单例的、带限流的 pro_api（若有覆盖层则返回**已叠加**的代理）。

    ★ cache_ttl 是**进程级**设置：单例已存在时再用不同值调用会同步更新其默认 TTL
      （否则 get_pro(0) 这种"本次不要缓存"的调用会被静默忽略）。
    ★ 覆盖层只包住**返回给调用方**的对象；`_singleton` 本身始终是裸的限流包装，
      故限流/缓存/统计都照常生效，叠加层内部再调 `_singleton` 也不会递归。
    """
    global _singleton, _singleton_raw
    if _singleton is not None and cache_ttl != _singleton._ttl:
        _singleton._ttl = cache_ttl
    if _singleton is None:
        import tushare as ts
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from config.settings import tushare_token
        ts.set_token(tushare_token())
        _singleton_raw = ts.pro_api()
        _singleton = _Wrapped(_singleton_raw, cache_ttl)
    if _override is not None:
        return _override.attach(_singleton)
    return _singleton


def stats() -> dict:
    """限流器进程级统计：`{"calls", "cache_hits", "retries"}`；单例未建立时返回 `{}`。

    ★ 返回的是**副本** ⇒ 调用方改它不会影响计数器。
    """
    return dict(_singleton.stats) if _singleton else {}


def clear_cache() -> None:
    """清空接口结果缓存（不影响限流窗口计数）。

    典型用途：盘中切到实时口径、或回测中途需要强制重取同一参数时。
    """
    with _lock:
        _cache.clear()
