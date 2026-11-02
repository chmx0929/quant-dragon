# -*- coding: utf-8 -*-
"""日线历史统一取数层 —— 用「一次多票」替代「逐票调用」。

问题
----
quant/screen/candidate.py 与 scripts/low_absorb.py 会对**每只题材成分股**单独调
`pro.daily(ts_code=...)`：一个 200 只成分的题材 ≈ 200 次请求（480 次/分钟限流下约 25 秒），
而 engine/theme_pick.py 一个题材要跑两条路径（低吸 + 强势股），量级再翻一倍。

做法（按请求数择低）
--------------------
1. **多票合并**：tushare 支持 `ts_code="a,b,c"`，代码切 50 只一批 → `ceil(N/50)` 次请求。
   200 只成分从 200 次降到 4 次。
2. **按交易日**：`pro.daily(trade_date=d)` 一次拿回全市场，D 个交易日 = D 次请求。
   仅当 `ceil(N/50) > D` 时才更划算（A 股全市场 5400 只 / 50 = 108 批，故只在
   超长窗口下才会走到这条分支，作为兜底保留）。
3. **进程内 memo + 磁盘缓存**：同一进程的多个题材共享；跨进程复用
   `data/daily/<code>.json`（与 quant/gate/ma_timing.py 原有缓存**同路径同格式**，
   且写盘时按 trade_date 取并集，缓存只会变大不会变小）。

对外只有一个入口：
    load_history(pro, codes, start, end) -> {code: [按 trade_date 升序的原始记录]}
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DAILY_DIR  # noqa: E402

# 单次 ts_code 批量上限。量价模块已验证 60 只可用，取 50 留余量。
CHUNK = 50

# 规范化后的字段顺序（与 data/daily/*.json 既有 200 个缓存文件完全一致）
_FIELDS = ("ts_code", "trade_date", "open", "high", "low", "close",
           "pre_close", "change", "pct_chg", "vol", "amount")

_mem: dict[str, list[dict]] = {}          # code -> rows（进程内缓存）
_days_mem: dict[tuple[str, str], list[str]] = {}

# ---------------- 数据质量校验配置 ----------------
# 主板涨跌停理论幅度 ±10%，加上 ST/复牌等边界情况留余量。
# ★ 注意：此规则**不适用于次新股上市初期**（首日无涨跌幅限制，
#   实测 001221 首日 +418%、603382 首日 +387% 均为真实行情）。
#   故校验只对「上市满 _NEW_STOCK_GRACE 个交易日之后」的行生效。
_MAX_ABS_PCT = 11.0
_NEW_STOCK_GRACE = 5      # 上市后前 5 个交易日豁免涨跌幅校验

# 校验统计（进程级），供调用方/自检读取
_QC_STATS = {"checked": 0, "rejected": 0, "samples": []}

# ★ 写盘失败统计（进程级）。原实现是 `except Exception: pass` —— 磁盘满 / 权限 /
#   路径含非法字符时**完全静默**，调用方以为缓存已落盘，实际每次都要重取，
#   而且「缓存命中率骤降」这个信号在日志里看不到。现在计数 + 打 stderr。
_DISK_FAILS = {"count": 0, "samples": []}


def _qc_reason(r: dict, idx: int | None = None) -> str | None:
    """返回不合格原因；合格返回 None。

    校验项（任一不通过即剔除）：
    1. trade_date 为 8 位数字串
    2. open / high / low / close 均为正数（0 与负数都是坏值）
    3. low <= min(open, close) <= max(open, close) <= high（OHLC 关系自洽）
    4. 单日涨跌幅在 ±_MAX_ABS_PCT 内 —— **仅当 idx >= _NEW_STOCK_GRACE 时检查**

    ★ idx 的含义：该行在「按日期升序的序列」中的位置。
      idx < _NEW_STOCK_GRACE 说明处于上市初期，次新股首日无涨跌幅限制
      （实测 001221 首日 +418%、603382 首日 +387% 都是真实行情）。
      若不豁免，会把新股上市首日数据全部误删 —— 而这些票恰恰可能出现在题材里。
      idx=None 时（脱离序列的单行校验）默认豁免，宁可放过不可错杀。

    ★ 为什么必须做：坏值一旦写进 data/daily/*.json 就会被长期复用，
      ATR / 支撑位 / 买区全部基于它计算，而系统不会报错 ——
      只会给出一个"看起来正常"的错误价格。
    """
    d = r.get("trade_date") or ""
    if not (len(d) == 8 and d.isdigit()):
        return "trade_date 非法"

    o, h, l, c = r.get("open"), r.get("high"), r.get("low"), r.get("close")
    if None in (o, h, l, c):
        return "OHLC 存在空值"
    if c <= 0 or o <= 0 or h <= 0 or l <= 0:
        return f"存在非正价格 (o={o} h={h} l={l} c={c})"
    if not (l <= min(o, c) <= max(o, c) <= h):
        return f"OHLC 关系矛盾 (o={o} h={h} l={l} c={c})"

    pct = r.get("pct_chg")
    if pct is not None and idx is not None and idx >= _NEW_STOCK_GRACE:
        if abs(float(pct)) > _MAX_ABS_PCT:
            return f"涨跌幅超限 ({pct}%)"
    return None


def _filter_rows(rows: list[dict], code: str = "", where: str = "") -> list[dict]:
    """过滤不合格行，并记录统计（最多保留 5 个样本供排查）。

    ★ 先按日期升序再校验：`idx` 用于判断是否处于上市初期（次新股豁免涨跌幅）。
      输入未排序时会先复制一份排序，不修改调用方的列表。
    """
    ordered = sorted(rows, key=lambda r: str(r.get("trade_date") or ""))
    good: list[dict] = []
    for i, r in enumerate(ordered):
        _QC_STATS["checked"] += 1
        reason = _qc_reason(r, idx=i)
        if reason is None:
            good.append(r)
            continue
        _QC_STATS["rejected"] += 1
        if len(_QC_STATS["samples"]) < 5:
            _QC_STATS["samples"].append(
                (code, str(r.get("trade_date") or "?"), reason))
        print(f"[qc] 剔除脏数据 {code} {r.get('trade_date')} @{where}: {reason}",
              file=sys.stderr)
    return good


def qc_stats() -> dict:
    """校验统计快照（供 selftest / 巡检使用）。"""
    return {"checked": _QC_STATS["checked"], "rejected": _QC_STATS["rejected"],
            "samples": list(_QC_STATS["samples"])}


def qc_reset() -> None:
    """清零校验统计（仅供测试；线上不要调用，否则会抹掉巡检看到的剔除计数）。"""
    _QC_STATS.update({"checked": 0, "rejected": 0, "samples": []})


def _qc_keep(r: dict, where: str, idx: int | None = None) -> bool:
    """接口返回路径上的单行校验：合格返回 True，否则记统计并返回 False。

    ★ 接口路径传 idx=None（豁免涨跌幅校验）：此处是「按票分组累积」，
      接口返回顺序不保证按日期升序，无法可靠判断某行是否为「上市首日」。
      若在此处做涨跌幅校验，会误删次新股首日数据。
      结构性校验（正数、OHLC 关系）不依赖顺序，照常执行。
      涨跌幅校验在 `_write_disk`（持有完整排序序列）处完成。
    """
    _QC_STATS["checked"] += 1
    reason = _qc_reason(r, idx=idx)
    if reason is None:
        return True
    _QC_STATS["rejected"] += 1
    if len(_QC_STATS["samples"]) < 5:
        _QC_STATS["samples"].append((r["ts_code"], r["trade_date"], reason))
    print(f"[qc] 剔除脏数据 {r['ts_code']} {r['trade_date']} @{where}: {reason}",
          file=sys.stderr)
    return False


def _norm_record(rec: dict) -> dict:
    """把 tushare 的 numpy 标量转成原生 Python 类型，保证 json.dumps 可用。"""
    out = {"ts_code": str(rec.get("ts_code") or ""),
           "trade_date": str(rec.get("trade_date") or "")}
    for k in _FIELDS[2:]:
        try:
            out[k] = float(rec.get(k))
        except (TypeError, ValueError):
            out[k] = 0.0
    return out


def _cache_path(code: str) -> Path:
    """单票磁盘缓存路径：`data/daily/<600000_SH>.json`（点号换成下划线）。

    与 `quant/gate/ma_timing.py` 的历史缓存**同路径同格式**，故两个模块可以互相
    复用对方的缓存；改名或改目录会让既有缓存全部失效（回测数字不变，但首次会变慢）。
    """
    return DAILY_DIR / f"{code.replace('.', '_')}.json"


def _read_disk(code: str) -> list[dict]:
    """读单票磁盘缓存；文件不存在/损坏/非列表一律返回 `[]`（不抛异常）。

    返回的是**已通过 QC 的行**（见 `_filter_rows`），排序与磁盘一致（升序）。
    ★ 注意：读盘返回空 ≠ 该票没有历史 —— 也可能是缓存损坏后静默降级，
      调用方会因此再走一次接口（慢但结果正确）。
    """
    p = _cache_path(code)
    if not p.exists():
        return []
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    rows = [r for r in rows if isinstance(r, dict) and r.get("trade_date")] if rows else []
    # ★ 读盘时也要校验：历史缓存可能在本校验上线前就已写入坏值，
    #   不清洗的话它们仍会被加载进内存并参与计算。
    return _filter_rows(rows, code, where="read")


def _write_disk(code: str, rows: list[dict]) -> None:
    """把该票**全量**序列写回缓存（落盘前再过一次 QC，失败只计数 + stderr，不抛）。

    ★ 写的是并集后的完整序列，不是本次增量 ⇒ 多次调用不会让缓存变小。
    ★ 失败不抛异常：单只票缓存写不进去不该中断整轮选股，但必须打日志，
      否则「缓存命中率骤降」在日志里无迹可寻（表现为莫名其妙变慢）。
    """
    try:
        DAILY_DIR.mkdir(parents=True, exist_ok=True)
        # ★ 落盘前最后一道闸：确保写入的永远只有合格数据。
        #   这是"坏数据静默固化"的根治点 —— 一旦脏值进了缓存，
        #   此后所有报告都会基于它计算，且没有任何地方会发现。
        clean = _filter_rows(rows, code, where="write")
        if len(clean) != len(rows):
            print(f"[qc] {code} 落盘前剔除 {len(rows) - len(clean)} 行脏数据",
                  file=sys.stderr)
        _cache_path(code).write_text(json.dumps(clean, ensure_ascii=False),
                                     encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        # ★ 不再静默：写盘失败必须可见（磁盘满/权限/非法路径），否则缓存命中率
        #   下降这一信号在日志里完全缺失，表现为「莫名其妙变慢」而无从排查。
        _DISK_FAILS["count"] += 1
        if len(_DISK_FAILS["samples"]) < 5:
            _DISK_FAILS["samples"].append((code, f"{type(e).__name__}: {e}"))
        print(f"[history] 写盘失败 {code}: {type(e).__name__}: {str(e)[:100]}", file=sys.stderr)


def _merge(old: list[dict], new: list[dict]) -> list[dict]:
    """按 trade_date 取并集（新数据覆盖旧数据），返回升序结果。"""
    by = {str(r["trade_date"]): r for r in old}
    for r in new:
        by[str(r["trade_date"])] = r
    return [by[d] for d in sorted(by)]


def _covers(rows: list[dict], start: str, end: str) -> bool:
    """缓存是否已覆盖 [start, end]：首行 <= start 且末行 >= end（行必须升序）。

    用「首尾包住」判断而不是逐日核对 —— 中间缺一两天（停牌/接口漏行）也算命中，
    这是刻意的取舍：逐日核对会强制每次全量重取，代价远大于少量缺口。
    """
    return bool(rows) and rows[0]["trade_date"] <= start and rows[-1]["trade_date"] >= end


def trade_days(pro, start: str, end: str) -> list[str]:
    """交易日列表（进程内缓存 + 限流器缓存）。"""
    key = (start, end)
    if key in _days_mem:
        return _days_mem[key]
    try:
        cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
        days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    except Exception:  # noqa: BLE001
        days = []
    _days_mem[key] = days
    return days


def _fetch_multi(pro, codes: list[str], start: str, end: str) -> dict[str, list[dict]]:
    """按「多票合并」取数：每 CHUNK(50) 只拼成一次 `pro.daily(ts_code="a,b,c")`。

    单批失败只跳过该批（打 stderr），不影响其它批；返回值按 code 分组、组内按
    trade_date 升序，且已过接口侧 QC（`_qc_keep`，不做涨跌幅校验）。
    """
    out: dict[str, list[dict]] = {}
    for i in range(0, len(codes), CHUNK):
        chunk = codes[i:i + CHUNK]
        try:
            df = pro.daily(ts_code=",".join(chunk), start_date=start, end_date=end)
        except Exception as e:  # noqa: BLE001
            print(f"[history] 批量日线失败({len(chunk)} 只): {str(e)[:80]}", file=sys.stderr)
            continue
        for rec in (df.to_dict("records") if len(df) else []):
            r = _norm_record(rec)
            if r["ts_code"] and _qc_keep(r, "fetch_multi"):
                out.setdefault(r["ts_code"], []).append(r)
    for rows in out.values():
        rows.sort(key=lambda r: r["trade_date"])
    return out


def _fetch_by_day(pro, days: list[str], wanted: set[str]) -> dict[str, list[dict]]:
    """按「交易日」取数：逐个交易日拉全市场，只保留 `wanted` 里的票。

    请求数 = 交易日数 D，与标的数 N 无关 ⇒ 只在 `ceil(N/50) > D` 时才划算，
    由 `load_history` 负责择低。同样逐日 catch，单日失败只跳过该日。
    """
    out: dict[str, list[dict]] = {}
    for d in days:
        try:
            df = pro.daily(trade_date=d)
        except Exception as e:  # noqa: BLE001
            print(f"[history] {d} 全市场日线失败: {str(e)[:80]}", file=sys.stderr)
            continue
        for rec in (df.to_dict("records") if len(df) else []):
            c = str(rec.get("ts_code") or "")
            if c in wanted:
                r = _norm_record(rec)
                if _qc_keep(r, "fetch_by_day"):
                    out.setdefault(c, []).append(r)
    for rows in out.values():
        rows.sort(key=lambda r: r["trade_date"])
    return out


def _with_overlay(result: dict[str, list[dict]], end: str) -> dict[str, list[dict]]:
    """把「当日实时合成 bar」追加到每只票序列的**尾部**（2026-10-13 新增）。

    为什么必须在这一层做
    -------------------
    本模块是 `candidate` / `scripts/low_absorb.py` / `quant/screen/levels.py`
    的**唯一取数漏斗**，而它们给 `end` 传的都是「当前基准日」。盘中官方还没有
    当日 bar，若不叠加，`compute_levels` 看到的最后一根就是**昨天** ——
    「基于最新数据的选股推荐」就无从谈起，只能退回「盘前推荐 + 盘中预览」双轨。

    ★ 三条自我约束
      1. **只加在返回值上**：不写 `_mem`、不写 `data/daily/*.json` ⇒ 磁盘缓存永远
         只有官方数据，回测与跨进程复现不受影响。
      2. **只做兜底**：末尾已是当日（官方已发布）则什么都不做。
      3. **不通过涨跌幅 QC**：`_filter_rows` 只作用于官方数据；合成 bar 只保证
         OHLC 结构自洽（20% 涨跌幅的创业板/科创板票会被 ±11% 规则误剔）。
    """
    try:
        from datahub import realtime
    except Exception:  # noqa: BLE001
        return result
    if not realtime.is_active() or str(end) != realtime.today():
        return result
    n = 0
    miss = 0
    for c in list(result):
        bar = realtime.today_bar(c)
        if not bar:
            # ★ 2026-11-02 审计 B4：快照缺票原先是静默 continue，
            #   于是同一张推荐表里一部分票是 T 日盘中价、另一部分是 T-1 收盘价，
            #   而报告逐行没有任何区别标记。保留降级，但计数 + 留痕。
            miss += 1
            continue
        rows = result[c]
        if rows and str(rows[-1].get("trade_date")) >= str(bar["trade_date"]):
            continue                      # 官方当日 bar 已在 ⇒ 不叠加
        result[c] = list(rows) + [bar]
        n += 1
    if n:
        print(f"[history] 已叠加当日实时合成 bar：{n} 只（{realtime.today()}，"
              f"仅内存、不落盘）", file=sys.stderr)
    if miss:
        from datahub.degrade import note
        note("daily_history.overlay", "快照缺票，该票价位基于 T-1（同表混口径）",
             missing=miss, overlaid=n, date=str(end))
        print(f"[history] ⚠ 快照缺 {miss} 只 ⇒ 这些票的价位基于 T-1，"
              f"与同表其它票不同源", file=sys.stderr)
    return result


def load_history(pro, codes, start: str, end: str,
                 persist: bool = True) -> dict[str, list[dict]]:
    """取多只票在 [start, end] 的日线，返回 {code: [升序原始记录]}。

    缺失的票不会被跳过 —— 值为空列表，调用方自行判断。

    ★ 若 `datahub.realtime` 叠加层已启用、且 `end == 今日`，返回值尾部会多一根
      **当日未完成 bar**（见 `_with_overlay`）；该 bar 不落盘、不进回测。
    """
    start, end = str(start), str(end)
    want = [str(c) for c in codes]
    result: dict[str, list[dict]] = {}
    todo: list[str] = []

    for c in want:
        rows = _mem.get(c)
        if rows is None:
            rows = _read_disk(c)
            _mem[c] = rows
        if _covers(rows, start, end):
            result[c] = [r for r in rows if start <= r["trade_date"] <= end]
        else:
            todo.append(c)

    if not todo:
        return _with_overlay(result, end)

    n_chunks = math.ceil(len(todo) / CHUNK)
    fetched: dict[str, list[dict]]
    days: list[str] = []
    if n_chunks > 5:                       # 只有批量足够大才值得多算一次交易日历
        days = trade_days(pro, start, end)
    if days and len(days) < n_chunks:
        fetched = _fetch_by_day(pro, days, set(todo))
    else:
        fetched = _fetch_multi(pro, todo, start, end)

    _fails_before = _DISK_FAILS["count"]
    for c in todo:
        rows = _merge(_mem.get(c) or [], fetched.get(c, []))
        _mem[c] = rows
        if rows and persist:
            _write_disk(c, rows)
        result[c] = [r for r in rows if start <= r["trade_date"] <= end]

    # ★ 本次调用若出现写盘失败，明确汇总一行 —— 让「缓存没生效」可见，
    #   而不是让下游把「每次都要重取」误当成正常的慢。
    _new_fails = _DISK_FAILS["count"] - _fails_before
    if _new_fails:
        print(f"[history] 本次 {len(todo)} 只中有 {_new_fails} 只写盘失败"
              f"（累计 {_DISK_FAILS['count']}）—— 缓存不会跨进程生效", file=sys.stderr)

    return _with_overlay(result, end)


def load_one(pro, code: str, start: str, end: str,
             persist: bool = True) -> list[dict]:
    """单票便捷入口。"""
    return load_history(pro, [code], start, end, persist=persist).get(str(code), [])


def disk_failures() -> dict:
    """返回（进程级）日线缓存写盘失败统计：`{"count": int, "samples": [...]}`。

    调用方（报告生成 / 冒烟测试）可据此判断「缓存是否真的在生效」，
    而不是只看「文件存在 + 条数相等」（README 纪律 10 的精神）。
    """
    return {"count": _DISK_FAILS["count"], "samples": list(_DISK_FAILS["samples"])}


def clear_memory() -> None:
    """清空进程内缓存（测试用）。"""
    _mem.clear()
    _days_mem.clear()
