#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""旧题材选股流程。仅供历史面板。正式选股见 online/a21337/model.py。

以下记录原流程的设计背景，保留给历史复核和兼容工具。

（2026-10-13 用户指示：「把纪律都去掉，我不要盘前推荐+盘中预览，而是每次运行都是
一套完整的基于最新舆情和数据的选股推荐」）

一、它替代了什么
----------------
此前是**双轨**：

  · 盘前（09:00 定时任务）：`theme_pick` + `build_playbook` —— 用**上一交易日收盘**数据；
  · 盘中：另开临时脚本（`live_today` / `nowcast_intraday`）—— 口径与回测不同源。

双轨的根因只有一个：**日频四源盘中都不发布**（`daily` / `limit_list_d` / `kpl_list` /
`ths_daily`），而题材阶段依赖 `ths_daily` 的新鲜度闸门 ⇒ 盘中跑主链路会 fail-closed
全剔、拿不到结论，于是被迫另开一条。现在由 `datahub/realtime.py` 的**实时叠加层**
把这个缺口补上（合成当日未完成 bar，官方数据一出自动退场）⇒ 主链路
**盘中/收盘跑的是同一份代码**，双轨没有必要，予以取消。

二、时点与数据模式（自动判定，无需人肉切换）
------------------------------------------
    时刻（上海，固定 UTC+8）        基准日 as_of        数据模式
    非交易日                        最近已完成交易日     官方（收盘）
    交易日 09:15 之前               上一交易日           官方
    交易日 09:15–16:30              今日                实时叠加（官方一出即退回）
    交易日 16:30 之后               今日                官方

三、题材发现 = 涨停梯队（最近一期） ∪ 最新舆情
--------------------------------------------
  · 梯队：读 `data/limit_up/ladder_<最近一期 ≤ as_of>.json`
          （盘中当日梯队尚未生成 ⇒ 自动回退到最近一期，并在产物里写明落后几天）
  · 舆情：读 `data/news/news_<最近一期 ≤ as_of>.jsonl`（盘中当日舆情已由 09:00 抓取）
  · 题材名展开为**全部标签**（一股可多题材），并逐个钉定到唯一 A 股同花顺指数
  ⇒ 顺序：**消息题材优先**（按强信号条数），再补梯队题材 —— 与 `theme_pick` 同序。

四、个股与买卖点：完全复用既有实现
--------------------------------
    stage.classify → candidate.screen / low_absorb.find_low_absorb → levels.plan
  ⇒ 与回测**同源**（这不是纪律，是算术：两份实现必然漂移）。

五、纪律（2026-10-13 用户明确取消门禁）
------------------------------------
用户已要求取消「纪律」作为**门禁/阻断**：不再因「已封存」「基准日未推进」「题材
未绑定」等条件拒绝出结果，而是**一律出结果 + 把该说的话写在产物里**。
保留的只有**事实性要求**（不是门禁）：
  · 数字一律**现算**，取不到就显示「—」，绝不回退旧数字；
  · 口径/时点/降级**如实标注**（`regime` 块、`unresolved_themes`、`caveats`）；
  · 不把「非回测口径的盘中合成 bar」说成回测口径。

用法
----
    E:/anaconda3/python.exe -m engine.pick                 # 自动时点，出完整推荐
    E:/anaconda3/python.exe -m engine.pick --date 20261013 # 指定基准日
    E:/anaconda3/python.exe -m engine.pick --no-overlay    # 关掉实时叠加（对照用）
    E:/anaconda3/python.exe -m engine.pick --print-only    # 只打印不落盘

产物
----
    reports/pick-<as_of>.html        自包含报告（本次运行）
    reports/pick-latest.html         同上，固定名（永远是最新一次运行）
    data/live/pick_<as_of>_<HHMM>.json   结构化结果（每次新文件，不覆盖）
    reports/theme_pick_<as_of>.json  既有口径产物（下游 build_playbook/settle/smoke 读它）
**stdout 额外打印一段 Markdown 表格**（可下单清单 + 挂单池 + 未通过 + 免责），
供定时任务推送**原样粘贴**（2026-10-13 用户指示「推送也按这个表格格式」）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config.settings as _settings_mod  # noqa: E402
from config.settings import LIMIT_UP_DIR, NEWS_DIR, REPORT_DIR, DATA_DIR  # noqa: E402
from config.strategy import EXEC_STOP_PCT as _ESP  # noqa: E402
from config.strategy import (MARKET_THEME_MIN_MEMBERS,  # noqa: E402
                             MARKET_THEME_MIN_PCT, MARKET_THEME_TOP_K)
from datahub import realtime  # noqa: E402
from engine.theme_pick import (  # noqa: E402
    _canon, expand_ladder_themes, run as pick_run, split_theme_names,
)

LIVE_DIR = DATA_DIR / "live"
SHANGHAI = timezone(timedelta(hours=8))

#: 允许的题材数上限（消息题材 + 梯队题材合并后）
#  ★ 2026-11-02 审计 B1：原名 MAX_THEMES 与 datahub/llm_classify.py 的同名常量语义不同
#    （那边是"每条舆情保留几个题材"=3，这边是"一轮选股最多几个题材"=12），
#    同名不同义会让「改了不生效」的排查指向错误的文件。
MAX_THEMES_PER_PICK = 12

CAVEATS = [
    "本产物是**风险预算**，不是收益预测：买区/止损/止盈均由技术位 + ATR 算出，"
    "不构成「股价会到某价位」的判断。",
    "★ 盘中口径提示：计算所用的最后一根 K 线在盘中是**未完成 bar**（由实时行情合成）。"
    "回测与线上共用同一份几何代码，但回测用的是收盘 bar ⇒ 盘中价位与回测**不同源**。"
    "官方当日数据发布后，同一命令会自动切回官方口径。",
    "梯队标签取自**最近一期**梯队快照（盘中当日梯队尚未生成）；"
    "「今日新涨停」的票可能因此没有题材标签 —— 不代表没有题材。"
    "官方 `limit_list_d` 的 U 名单**不含 ST**，本入口推算涨停同样排除 ST。",
    "本系统不做「预测明天涨多少」。全部结论建立在「题材阶段 + 量价结构 + 风险预算」"
    "之上；题材名未能绑定到 A 股同花顺指数者，本次无板块数据可判，已在表内标注。",
    "本报告由程序自动生成，不构成投资建议；据此操作，风险自担。",
]


# ---------------------------------------------------------------- 时点 / 基准日


def allow_force_for(as_of: str, today: str) -> bool:
    """跨日是否允许覆写已交付的推荐（2026-11-03 从内联表达式提取为可测函数）。

    ★ 规则（用户 2026-10-30 定稿）：只有 `as_of >= today`（**同一天内**重算）才允许 force；
      `as_of < today`（盘前跑 T-1、或事后回补历史）一律走冻结保护 ——
      用户按当日名单真实下单，事后重算会改掉他的决策依据，复盘即失真。

    为什么单独成函数：此前这条规则是 run() 里的一行内联表达式，selftest 只能靠
    **搜索源码文本**来锁，改个变量名或换行就误报、真把逻辑写反反而可能漏报。
    提取后可直接断言行为（见 selftest `_exec_path_checks`）。
    """
    return str(as_of or "") >= str(today or "")


def resolve_context(now: datetime | None = None, pro=None) -> dict:
    """判定「现在该用哪个基准日、哪种数据模式」（纯 IO 壳，不含选股逻辑）。

    `pro` 可注入（便于离线断言交易日历相关分支，不必联网）。
    """
    import datahub.rate_limit as rl
    pro = pro if pro is not None else rl.get_pro()
    today = realtime.today_str(now)
    moment = realtime.market_moment(now)
    trading = realtime.is_trading_day(pro, today)
    prev = realtime.prev_trading_day(pro, today)

    if not trading:
        # ★ 非交易日（周末 / 节假日）：as_of = **含今天在内的**最近交易日。
        #   不能用上面的 `prev`：`prev_trading_day()` 语义是「严格早于今天」，
        #   在非交易日的今天上取 [-2] 会**多退一天** —— 2026-10-24（周六 00:05）
        #   实测：`prev` 给 20261022（周四），正确答案是 20261023（周五），
        #   于是整条链路用隔天数据出结论、产物文件名也跟着错位。
        completed = realtime.latest_completed_trading_day(pro, today) or prev
        return {"as_of": completed, "regime": "non_trading", "trading_day": False,
                "moment": moment, "today": today, "overlay": False}
    if moment in realtime.OVERLAY_MOMENTS:
        return {"as_of": today, "regime": moment, "trading_day": True,
                "moment": moment, "today": today, "overlay": True}
    if moment == "closed":
        return {"as_of": today, "regime": moment, "trading_day": True,
                "moment": moment, "today": today, "overlay": False}
    # preopen
    return {"as_of": prev, "regime": moment, "trading_day": True,
            "moment": moment, "today": today, "overlay": False}


# ★★ 2026-10-21：题材指数日线的「新鲜度探针」。
#   为什么需要它（用户当天实测踩到）：`market_moment` 是**纯钟点判据**，16:30 后即判 `closed`、
#   走官方口径；但 `ths_daily`（题材指数）通常 **19~20 点**才更新，`limit_list_d` 更晚。
#   于是收盘后（如 17:04）直接跑 CLI，题材阶段**全部判不出** ⇒ 整条链路 fail-closed ⇒
#   静默给出「0 推荐」，而用户会误读成「今天没好票」。
#   实测证据（20261021 17:04）：`daily` 5568 条已更新、`ths_daily` 最新仅 20261020、
#   `limit_list_d` 当日 0 条 ⇒ 必须显式提示，而不是沉默。
# ★ 探针代码必须**实测有效**：885001.TI 在本账户下取不到数据（2026-10-21 实测），
#   所以改成「多候选依次尝试，取第一个能取到的」。用宽基/大概念指数，避免冷门指数当天无数据。
#
# ⚠⚠ **已知缺陷：单探针会误报「全部未更新」**（2026-10-21 20:28 实测，务必按此读结论）
#   `ths_daily` 是**按指数分批更新**的，同一时刻可能只有一部分指数到当日。实测当晚：
#     已更新 → 885572 水利 / 886085 AI眼镜 / 881121 半导体 / 881157 证券 / 881153 房地产 / 885431 新能源车
#     未更新 → 885517 机器人概念 / 886108 AI应用 / 885543 家用电器
#   而本函数取「第一个能取到的探针」就停 ⇒ 恰好撞上未更新的 885517
#   ⇒ 输出「题材指数日线未更新、本次结果大概率为 0 推荐」，**但实际跑出 5 只推荐**。
#   ⇒ 因此本函数的告警只能读作「**可能有题材被剔**」，**不能**读作「今天没好票」。
#   ⇒ 判「能否开跑」必须以**实际推荐数**为准；若要做硬闸门，须按题材实际用到的指数逐个判
#     （或改成多探针取最新值的**最大值**），不要把本函数的 ok 当全局可用性。
INDEX_PROBES = ("885517.TI", "881121.TI", "885431.TI")


def check_theme_freshness(codes: list[str], as_of: str, pro=None) -> tuple[int, str]:
    """按**本次实际用到的题材指数**判断新鲜度，返回 (滞后个数, 见到的最大日期)。

    ★ 2026-11-03 实测坑：`check_index_freshness` 只探固定的 `INDEX_PROBES`，
      而 `ths_daily` 是**按指数分批更新**的 —— 探针那天更新了、本次题材用的指数还没更新，
      就会「探针 ok + 题材全部未匹配 ⇒ 0 推荐」且**不报警**（当晚 20:07 实测：
      返回 0 只、页面写"官方数据已可用"，用户会误以为是策略结论）。
    """
    day = re.sub(r"\D", "", str(as_of))[:8]
    if len(day) != 8 or not codes:
        return 0, ""
    try:
        import datahub.rate_limit as _rl
        _pro = pro if pro is not None else _rl.get_pro()
    except Exception:  # noqa: BLE001
        return 0, ""
    stale, latest = 0, ""
    for _c in codes:
        try:
            df = _pro.ths_daily(ts_code=_c, start_date=day, end_date=day)
        except Exception as _e:  # noqa: BLE001
            # 探针失败不静默：按「未更新」计，同时留痕（区分"数据没到"与"接口报错"）
            from datahub.degrade import note as _note
            _note("pick.theme_freshness", "题材指数探针失败（按未更新计）",
                  ts_code=_c, error=type(_e).__name__)
            stale += 1
            continue
        if df is not None and len(df):
            continue
        stale += 1
        if not latest:
            try:
                import datetime as _dt2
                _start = (_dt2.datetime.strptime(day, "%Y%m%d")
                          - _dt2.timedelta(days=120)).strftime("%Y%m%d")
                _b = _pro.ths_daily(ts_code=_c, start_date=_start, end_date=day)
                if _b is not None and len(_b):
                    latest = str(_b["trade_date"].max())
            except Exception as _e2:  # noqa: BLE001
                from datahub.degrade import note as _note2
                _note2("pick.theme_freshness", "取最新交易日失败（日期留空）",
                       ts_code=_c, error=type(_e2).__name__)
    return stale, latest


def check_index_freshness(as_of: str, pro=None) -> dict:
    """检查 `as_of` 当日的题材指数日线是否已更新。

    返回 `{"ok": bool, "latest": str|None, "as_of": str, "probe": str, "note": str}`。
    ⚠️ **探针本身失败时按 `ok=True` 处理**（宁可漏报，不可把数据源抖动误判成「未更新」
    而误导用户放弃当次运行）。
    """
    day = re.sub(r"\D", "", str(as_of))[:8]
    out = {"ok": True, "latest": None, "as_of": day,
           "probe": None, "note": ""}
    if len(day) != 8:
        out["note"] = f"日期格式异常（{as_of}），跳过新鲜度检查"
        return out
    try:
        import datahub.rate_limit as _rl
        _pro = pro if pro is not None else _rl.get_pro()
        start = (datetime.strptime(day, "%Y%m%d")
                 - timedelta(days=10)).strftime("%Y%m%d")
        latest, probe = None, None
        for _code in INDEX_PROBES:
            try:
                df = _pro.ths_daily(ts_code=_code, start_date=start, end_date=day)
            except Exception:  # noqa: BLE001
                continue
            if df is not None and len(df):
                latest, probe = max(str(x) for x in df["trade_date"]), _code
                break
        out["probe"] = probe
        if latest is None:
            out.update(ok=True, note="所有探针均无数据（按通过处理）")
            return out
        out["latest"] = latest
        out["ok"] = (latest == day)
        if not out["ok"]:
            out["note"] = (f"题材指数日线未更新（最新 {latest} < {day}）"
                           f"⇒ 阶段判定会 fail-closed")
        return out
    except Exception as e:  # noqa: BLE001
        out["note"] = f"新鲜度探针失败（按通过处理）: {type(e).__name__}"
        return out


def latest_ladder_date(as_of: str) -> str:
    """`data/limit_up/` 中 ≤ as_of 的最近一期梯队日期（无则空串）。"""
    best = ""
    for p in sorted(LIMIT_UP_DIR.glob("ladder_*.json")):
        m = re.fullmatch(r"ladder_(\d{8})\.json", p.name)
        if m and m.group(1) <= str(as_of) and m.group(1) > best:
            best = m.group(1)
    return best


def latest_news_date(as_of: str) -> str:
    """`data/news/` 中 ≤ as_of 的最近一期舆情日期（兼容 8 位与 ISO 命名）。"""
    best = ""
    for p in sorted(NEWS_DIR.glob("news_*.jsonl")):
        m = re.fullmatch(r"news_(\d{8}|\d{4}-\d{2}-\d{2})\.jsonl", p.name)
        if not m:
            continue
        d = m.group(1).replace("-", "")
        if d <= str(as_of) and d > best:
            best = d
    return best


def _days_between(a: str, b: str) -> int:
    """两个 8 位日期相隔的天数；任一不可解析返回 **-1**（不是 0，0 会被当成「同一天」）."""
    try:
        return (datetime.strptime(b, "%Y%m%d") - datetime.strptime(a, "%Y%m%d")).days
    except ValueError:
        return -1


# ---------------------------------------------------------------- 舆情新鲜度

def news_paths(date: str) -> list[Path]:
    """某日舆情文件的候选路径。★ **舆情文件名是 ISO**（`news_2026-10-14.jsonl`），
    但历史上也出现过 8 位命名 ⇒ 两种都认，避免「命名格式不同 ⇒ 误判缺失 ⇒ 重复抓取」。"""
    d = str(date)
    return [NEWS_DIR / f"news_{d[:4]}-{d[4:6]}-{d[6:]}.jsonl",
            NEWS_DIR / f"news_{d}.jsonl"]


def has_news(date: str) -> bool:
    """某日舆情是否已落盘。"""
    return any(p.exists() for p in news_paths(date))


def ensure_today_news(as_of: str, *, now: datetime | None = None,
                      fetch: bool = True, refresh: bool = False,
                      min_interval_min: int = 10) -> dict:
    """确保 `as_of` **当日**的舆情文件存在；`refresh=True` 时**当日已存在也做增量刷新**。

    ★ 为什么需要它（2026-10-14 实测暴露的真问题）：
      `resolve_themes()` 的注释假设「当日舆情是有的」，但**每日 09:00 的定时任务跑的是
      `--date <基准日>`**，而基准日 = 最近*完成*交易日 = **昨天** ⇒ **今天的舆情从来没被抓过**。
      于是盘中跑 `engine.pick`（as_of = 今天）时，`latest_news_date()` 会**静默回退到昨天**，
      而用户看到的字眼是「最新舆情」。⇒ 这里显式补齐，并把「补抓 / 仍缺失」的事实
      **一路带到产物（`news_fetch`）与推送正文**，不再静默。

    ★★ 2026-10-17 新增 `refresh`（R8 会诊 P0-Track2 落地）：
      原实现只要当日文件存在就 `mode="already"` 直接返回 ⇒ **盘中重跑永不刷新**，
      同一天 10:48/11:04/14:32 三轮跑的是**第一次抓到的同一份舆情**（2026-10-16 实测：
      三轮 `news_matched_rows` 全是 0，靠人工跑 pipeline 才拿到 2650 行）。
      现在允许**增量刷新**：走 `quant.news.pipeline` 的 `frozen_append_lines`
      （**同日追加去重、跨日拒绝**）⇒ 只增加新 `dedup_key`，**不改写任何历史行**。

    ⚠️ **隔离边界（R8 硬约束）**：刷新只改变「进 `resolve_themes()` 的新闻输入」，
      **不触碰任何几何参数**（ATR 倍数 / 买区上下沿 / 风险预算 / 止损止盈全在 `levels.py`，此处不引用）。
      因此「刷新导致清单变化」只可能来自题材池变化，不可能来自价位口径变化。

    ⚠️ **不碰历史**：`as_of != today` ⇒ 直接返回、绝不抓取（历史回跑必须可复现）。
    ⚠️ 间隔保护：同一份文件在 `min_interval_min` 分钟内刚刷新过 ⇒ 不重复联网（限流代价）。
    """
    today = realtime.today_str(now)
    out = {"date": str(as_of), "today": today, "needed": False, "fetched": False,
           "ok": True, "mode": "skip", "detail": "",
           "before": -1, "after": -1, "appended": -1, "refreshed_at": None}
    if str(as_of) != today:
        out["detail"] = f"非当日（as_of={as_of} ≠ today={today}）⇒ 不抓取"
        return out

    # ★ 2026-10-21 修：`cur` 只在「当日文件已存在」分支赋值，
    #   当日缺失时会走到后面 `if cur is not None` 抛 UnboundLocalError。
    #   盘前调用原本因 `as_of != today` 提前 return 才没暴露。
    cur: Path | None = None

    # ★ 存在性判据**必须**走 `has_news()`（它是 selftest 的 mock 注入点；
    #   改用 `_news_file()` 会让测试绕开 mock 直接联网抓取 —— 2026-10-17 实测踩坑）。
    if has_news(str(as_of)):
        cur = _news_file(str(as_of))
        out["before"] = out["after"] = _count_lines(cur)
        if not refresh:
            out.update(mode="already", detail="当日舆情已就位")
            return out
        if not fetch:
            out.update(mode="already", detail="当日舆情已就位（已禁用刷新）")
            return out
        try:
            age_min = (time.time() - cur.stat().st_mtime) / 60.0
        except OSError:
            age_min = None
        if age_min is not None and age_min < min_interval_min:
            out.update(mode="already",
                       detail=f"当日舆情 {age_min:.0f} 分钟前刚刷新（< {min_interval_min} 分钟，"
                              f"不重复联网）")
            return out
    else:
        out["needed"] = True
        if not fetch:
            out.update(mode="disabled", ok=False,
                       detail="当日舆情缺失，但已禁用自动补抓（--no-fetch-news）")
            return out

    cmd = [sys.executable, "-m", "quant.news.pipeline",
           "--mode", "live", "--date", str(as_of)]
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=900)
    except Exception as e:  # noqa: BLE001
        out.update(mode="error", ok=False,
                   detail=f"补抓异常 {type(e).__name__}: {str(e)[:80]}")
        return out
    after = _news_file(str(as_of))
    out["after"] = _count_lines(after)
    if after is not None:
        if out["before"] >= 0 and out["after"] >= 0:
            out["appended"] = out["after"] - out["before"]
        stamp = datetime.now(SHANGHAI).isoformat(timespec="seconds")
        if cur is not None:
            out.update(mode="refreshed", fetched=True, ok=True, refreshed_at=stamp,
                       detail=f"当日舆情已增量刷新（{out['before']} → {out['after']} 行）")
        else:
            out.update(mode="fetched", fetched=True, ok=True, refreshed_at=stamp,
                       detail="当日舆情已自动补抓")
    else:
        out.update(mode="failed", fetched=False, ok=False,
                   detail=f"补抓未产出文件（退出码 {r.returncode}）"
                          + (f"；stderr 尾：{r.stderr.strip()[-120:]}" if r.stderr else ""))
    return out


def _news_file(date: str) -> Path | None:
    """某日舆情文件（先 ISO 后 8 位）；不存在返回 None。"""
    for p in news_paths(date):
        if p.exists():
            return p
    return None


def _count_lines(p: Path | None) -> int:
    """文件行数。取不到返回 **-1**（不用 0 冒充 —— 「缺失 vs 取 0」必须可分）。"""
    if p is None:
        return -1
    try:
        with p.open("rb") as fh:
            return sum(1 for _ in fh)
    except Exception:  # noqa: BLE001
        return -1


# ---------------------------------------------------------------- 题材发现


def read_ladders(date: str) -> list[dict]:
    """读 `data/limit_up/ladder_<date>.json` 的 `ladders` 段；文件缺失/损坏返回 `[]`。

    ★ 盘中当日梯队文件还没生成 ⇒ 返回空是**正常**，调用方须自行回退到实时推算
      （见 `_ladder_overview`），不能把空当成「今天没有涨停」。
    """
    p = LIMIT_UP_DIR / f"ladder_{date}.json"
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("ladders") or []
    except Exception:  # noqa: BLE001
        return []


def resolve_themes(as_of: str, *, ladder_top: int = 8, news_top: int = 2,
                   verify_news: bool = True,
                   llm_judge: bool = False,
                   extra_news_date: str | None = None) -> tuple[list[str], dict]:
    """解析本次要处理的题材清单（**消息优先，梯队补充**），并标注来源与确认路径。

    与 `engine.theme_pick.resolve_themes` 的差别只有一个：两个来源各自允许
    **不同的日期**（盘中当日梯队不存在，必须回退到最近一期；而当日舆情是有的）。
    排序、来源标注、强/弱信号分层规则与 `theme_pick` 完全一致。
    """
    from quant.news.theme_map import build_map as build_news_map
    from quant.news.theme_map import pinned_ts_code

    ld_date = latest_ladder_date(as_of)
    nw_date = latest_news_date(as_of)
    # ★★ 2026-10-21（用户要求「每次执行都拉最新舆情」）：
    #   盘前跑的 `as_of` 是**前一交易日**（今天还没收盘），但舆情可以有**今天早上**的。
    #   原先只读 `latest_news_date(as_of)` ⇒ 今早的政策消息**永远用不上**，
    #   而自动化偏偏已经把今日舆情抓下来了（落盘 `news_<today>.jsonl`）—— 抓了白抓。
    #   现在把「as_of 那天的」与「今日增量」**合并**（count/strong 相加、samples 拼接），
    #   而不是替换：今早的消息往往只有几条，直接替换会把题材池砍掉。
    #   ⚠️ 仍然**不碰任何价位几何** —— 只改"处理哪些题材"，不改买区/止损/止盈。
    _dates: list[str] = []
    for _d in (nw_date, extra_news_date):
        if _d and str(_d) not in _dates:
            _dates.append(str(_d))

    ld_themes = [_canon(t) for t in
                 expand_ladder_themes(read_ladders(ld_date), top=ladder_top,
                                      multi=True)] if ld_date else []
    _seen: set[str] = set()
    ld_themes = [t for t in ld_themes if not (t in _seen or _seen.add(t))]

    # ★ 2026-10-19（用户指示「标注来源和逻辑」）：记录每个题材**首次出现的梯队组序**，
    #   供推送「题材来源与逻辑」表做可审计标注。**纯展示用，不参与任何判定**。
    _grp: dict[str, tuple[int, str]] = {}
    for _gi, _g in enumerate(read_ladders(ld_date) if ld_date else []):
        for _nm in split_theme_names(_g.get("theme") or ""):
            _nm = _canon(_nm)
            if _nm and _nm not in _grp:
                _grp[_nm] = (_gi, str(_g.get("theme") or ""))

    nm: dict = {}
    # ★ LLM 缓存（跨日合并，同一新闻只调一次 LLM，省 token）
    _llm_cache: dict = {}
    for _d in _dates:
        try:
            _one = build_news_map(_d, verify=verify_news, llm_only=True,
                                  llm_judge=llm_judge, llm_cache=_llm_cache)
        except Exception as e:  # noqa: BLE001
            print(f"[pick] ⚠ 舆情映射失败（{_d}: {type(e).__name__}: {str(e)[:60]}）"
                  f"—— 跳过该日", file=sys.stderr)
            continue
        if not nm:
            nm = _one
            continue
        # 合并：同题材计数相加、强信号相加、取最大分、样本拼接
        _th = nm.setdefault("themes", {})
        for _t, _v in (_one.get("themes") or {}).items():
            if _t not in _th:
                _th[_t] = dict(_v)
                continue
            _g = _th[_t]
            _g["count"] = int(_g.get("count") or 0) + int(_v.get("count") or 0)
            _g["strong"] = int(_g.get("strong") or 0) + int(_v.get("strong") or 0)
            _g["max_score"] = max(float(_g.get("max_score") or 0),
                                  float(_v.get("max_score") or 0))
            _smp = list(_g.get("samples") or []) + list(_v.get("samples") or [])
            _g["samples"] = _smp[:8]
        nm["news_file_rows"] = int(nm.get("news_file_rows") or 0) + int(
            _one.get("news_file_rows") or 0)
        nm["matched_rows"] = int(nm.get("matched_rows") or 0) + int(
            _one.get("matched_rows") or 0)
        nm["all_themes"] = sorted(nm.get("themes", {}).keys())
        nm["strong_themes"] = [t for t, d in nm["themes"].items()
                               if int(d.get("strong") or 0) > 0]
        nm.setdefault("unresolved", []).extend(_one.get("unresolved") or [])
        # ★ 方案 C：LLM 兜底发现（跨日合并，只展示、未回测）
        nm.setdefault("llm_discovered", []).extend(_one.get("llm_discovered") or [])
        # ★ 交叉验证（跨日合并，只提示）
        nm.setdefault("llm_crosscheck", []).extend(_one.get("llm_crosscheck") or [])
    if _dates:
        nm.setdefault("dates_merged", _dates)

    # ★★ 2026-11-02（方案 B，用户定稿）：**LLM 分类直接进题材池**，替代关键词判定。
    #   用户原话：「LLM 参与选股替代用关键词吧，相比于能不能回测，我更在意分的对不对，
    #   分错了误导。」实测关键词当天 4 条分歧错 3 条（燃气轮机→保险、半导体→元宇宙、
    #   小米汽车→保险），LLM 全部判对。
    #
    #   落地三约束：
    #     1. 置信度 ≥0.50 进池、≥0.70 记 strong
    #     2. **题材名必须能映射到同花顺指数**（概念 N + 行业 I），映射不上直接丢弃并记 diag
    #        —— 否则「有题材、零成分股」（实测 燃气轮机/具身智能 在 395 个概念指数里都不存在）
    #     3. 环境变量 `LLM_CLASSIFY=0` 可关闭（排查时用）
    #
    #   失败/超时 ⇒ 只用关键词结果（不打断主流程）。
    if str(__import__("os").environ.get("LLM_CLASSIFY", "1")) != "0" and _dates:
        try:
            from datahub import llm_classify as _LC
            _added: dict[str, dict] = {}
            _diags: list[dict] = []
            for _d in _dates:
                _th, _dg = _LC.enrich_news(_d)
                _diags.append(_dg)
                for _k, _v in (_th or {}).items():
                    _c = _added.setdefault(_k, {"count": 0, "strong": 0,
                                                "samples": [], "source": "llm"})
                    _c["count"] += int(_v.get("count") or 0)
                    _c["strong"] += int(_v.get("strong") or 0)
                    for _sm in (_v.get("samples") or [])[:3]:
                        if _sm not in _c["samples"] and len(_c["samples"]) < 3:
                            _c["samples"].append(_sm)
            _th_all = nm.setdefault("themes", {})
            for _k, _v in _added.items():
                # 关键词已有该题材 ⇒ 累加（LLM 补强）；否则新建。
                # ★ 必须补齐下游要求的全部字段（max_score/labels/tools/by_label/ths_code/
                #   ths_verified），否则 `news_lookup[t]["max_score"]` 直接 KeyError（实测 11-02）。
                _cur = _th_all.setdefault(_k, {
                    "count": 0, "strong": 0, "samples": [],
                    "max_score": 0, "labels": [], "tools": [], "by_label": {},
                    "ths_code": "", "ths_verified": False,
                })
                _cur.setdefault("max_score", _v["strong"] or _v["count"])
                _cur.setdefault("labels", [])
                _cur.setdefault("tools", [])
                _cur.setdefault("by_label", {})
                _cur.setdefault("ths_code", "")
                _cur.setdefault("ths_verified", False)
                _cur["count"] = int(_cur.get("count") or 0) + _v["count"]
                _cur["strong"] = int(_cur.get("strong") or 0) + _v["strong"]
                _cur["source"] = ("llm+kw" if _cur.get("samples") else "llm")
                for _sm in _v["samples"]:
                    if len(_cur.setdefault("samples", [])) < 8 and _sm not in _cur["samples"]:
                        _cur["samples"].append(_sm)
            nm["all_themes"] = sorted(_th_all.keys())
            nm["strong_themes"] = [t for t, d in _th_all.items()
                                   if int(d.get("strong") or 0) > 0]
            nm["llm_classify"] = {"added": len(_added), "diag": _diags}
        except Exception as _e:  # noqa: BLE001
            nm["llm_classify"] = {"error": type(_e).__name__}
            import sys as _sys
            print("[pick] ⚠ LLM 分类失败（%s）⇒ 回落纯关键词" % type(_e).__name__,
                  file=_sys.stderr)
    news_lookup = {_canon(k): v for k, v in (nm.get("themes") or {}).items()}
    news_themes: list[str] = []
    for t in (_canon(x) for x in news_lookup):
        if t not in news_themes:
            news_themes.append(t)
    # ★★ 2026-11-17：**原实现直接取 dict 插入顺序的前 N**（= LLM 并发完成的先后顺序），
    #   既不是条数、也不是新闻重要性 —— 实测 11-16 21:58 / 22:25 / 22:37 三次跑出三个
    #   完全不同的题材池头部（集成电路封测… / 粤港澳大湾区… / CPO…），同一天给出三只票。
    #   这里改为**按 (条数降序, 题材名) 确定性排序**再截断，至少做到可解释、可复现；
    #   「按 LLM 影响力排序」见 datahub/llm_impact.py 与 scripts/research_news_impact.py，
    #   需先做 20 日 A/B 再切换，不在此处默认启用。
    news_themes.sort(key=lambda t: (-int((news_lookup.get(t) or {}).get("count") or 0), t))
    strong_themes = {_canon(t) for t in (nm.get("strong_themes") or [])}

    meta: dict[str, dict] = {}
    ordered: list[str] = []
    for t in news_themes[:news_top]:
        if t in ordered:
            continue
        ordered.append(t)
        d = news_lookup[t]
        meta[t] = {
            "source": "消息",
            "route": "消息-强信号" if t in strong_themes else "消息-弱信号",
            "news_count": d["count"], "news_strong": d["strong"],
            "news_max_score": d["max_score"],
            "news_labels": d["labels"], "news_tools": d["tools"],
            "news_by_label": {k: v for k, v in (d.get("by_label") or {}).items()},
            "samples": d.get("strong_samples") or d.get("samples") or [],
            "ths_code": d.get("ths_code", ""),
            "ths_verified": bool(d.get("ths_verified", False)),
        }
    for t in ld_themes:
        if t in meta:
            meta[t]["source"] = "消息+涨停梯队"
            continue
        meta[t] = {"source": "涨停梯队", "route": "涨停梯队",
                   "news_count": 0, "news_strong": 0,
                   "ths_code": pinned_ts_code(t), "ths_verified": False}
        if t not in ordered:
            ordered.append(t)

    # ★ 2026-11-03（用户口径）：**盘中把「实时涨停题材」并入题材池**。
    #   盘中没有 `ladder_<today>.json`（官方当日涨停名单未发布）⇒ 梯队侧回退到最近一期
    #   （实测 `ladder_stale_days=1`）。若某题材**当日才首次涨停**、舆情也没覆盖，
    #   就会整块漏出题材池。`live_theme_ladder()` 用「实时涨停名单 + 静态成分反查」
    #   算出当日有涨停的题材，原先只作参考、不进选股闸门。
    #   此处**仅在实时层活跃（盘中）时**并入，优先级排在官方梯队之后（不改变既有顺序），
    #   并在 `theme_source` 里单列 `live_ladder_themes`，便于事后归因。
    _live_th: list[str] = []
    if realtime.is_active():
        try:
            for _it in (live_theme_ladder().get("themes") or []):
                _t0 = _canon((_it or {}).get("theme") or "")
                if _t0 and _t0 not in _live_th:
                    _live_th.append(_t0)
        except Exception as _e:  # noqa: BLE001
            from datahub.degrade import note as _note
            _note("pick.resolve_themes", "实时涨停题材并入失败，退回「官方梯队+舆情」",
                  error=type(_e).__name__)
    for t in _live_th:
        if t in meta:
            meta[t]["live_ladder"] = True
            continue
        meta[t] = {"source": "实时涨停", "route": "实时涨停",
                   "news_count": 0, "news_strong": 0,
                   "ths_code": pinned_ts_code(t), "ths_verified": False,
                   "live_ladder": True}
        if t not in ordered:
            ordered.append(t)

    # ★ 2026-11-16（用户定）：并入「全市场题材」Top-K。
    #   背景：线上题材池只有 ~12 个（消息 + 梯队），而全市场有 700+ 同花顺概念；
    #   用户要求把市场题材接入后再看。这里只**追加**题材名与 ths_code，
    #   不改已有题材顺序，也不改任何价位几何。
    _mt_k = int(os.environ.get("MARKET_THEME_TOP_K", MARKET_THEME_TOP_K) or 0)
    _market_themes: list[dict] = []
    if _mt_k > 0:
        try:
            from quant.theme_market import top_market_themes
            _market_themes = top_market_themes(
                Path(__file__).resolve().parent.parent / "data" / "plugin" / "quantbox_concepts.json",
                _mt_k, exclude=set(meta), min_pct=MARKET_THEME_MIN_PCT,
                min_members=MARKET_THEME_MIN_MEMBERS)
        except Exception as _e:  # noqa: BLE001
            from datahub.degrade import note as _note
            _note("pick.market_themes", "市场题材并入失败", error=type(_e).__name__)
        for _x in _market_themes:
            _t = _canon(_x["theme"])
            if not _t or _t in meta:
                continue
            meta[_t] = {"source": "市场题材", "route": "市场题材",
                        "news_count": 0, "news_strong": 0,
                        "ths_code": _x["ths_code"], "ths_verified": False,
                        "market_pct": _x["pct"], "market_members": _x["members"]}
            ordered.append(_t)
        if _market_themes:
            print("[pick] 并入市场题材 %d 个：%s" % (
                len(_market_themes),
                "、".join("%s(%+.1f%%)" % (x["theme"], x["pct"]) for x in _market_themes)),
                file=sys.stderr)

    # ★ 2026-11-17（研究用，默认不影响生产）：手动注入题材，
    #   用于验证「如果某条新闻没被条数排序挤掉，会推荐什么」。
    #   例：PICK_EXTRA_THEMES=光刻机,光刻胶 python -m engine.pick --date 20261116 --print-only
    _extra_th = [t.strip() for t in str(os.environ.get("PICK_EXTRA_THEMES") or "").split(",") if t.strip()]
    for _t0 in _extra_th:
        _t = _canon(_t0)
        if not _t or _t in meta:
            continue
        meta[_t] = {"source": "手动注入", "route": "手动注入",
                    "news_count": 0, "news_strong": 0,
                    "ths_code": pinned_ts_code(_t), "ths_verified": False}
        ordered.append(_t)
    if _extra_th:
        print("[pick] 手动注入题材：%s（研究用）" % "、".join(_extra_th), file=sys.stderr)

    # 统一补「梯队组序」（消息题材若同时出现在梯队里也标注——双来源可追溯）
    for _t in meta:
        _g0 = _grp.get(_t) or (None, "")
        meta[_t]["ladder_group"] = _g0[0]
        meta[_t]["ladder_group_label"] = _g0[1]

    diag = {
        "source": "both",
        "ladder_date": ld_date,
        "news_date": nw_date,
        "ladder_stale_days": _days_between(ld_date, as_of) if ld_date else -1,
        "news_stale_days": _days_between(nw_date, as_of) if nw_date else -1,
        "ladder_themes": ld_themes,
        "live_ladder_themes": _live_th,
        "news_themes": news_themes,
        "market_themes": _market_themes,
        "news_strong_themes": sorted(strong_themes),
        "news_unresolved": nm.get("unresolved") or [],
        "news_verified": bool(verify_news),
        "news_rows": nm.get("news_file_rows", 0),
        "news_policy_positive": nm.get("policy_positive", 0),
        "news_matched_rows": nm.get("matched_rows", 0),
        # ★ 2026-10-21：本次题材发现实际用了哪几天的舆情（盘前恒为 [基准日, 今日]）
        "news_dates_merged": list(nm.get("dates_merged") or []),
        # ★ 方案 C（2026-10-23）：LLM 兜底发现（只展示、未回测、不进选股闸门）
        "llm_discovered": nm.get("llm_discovered") or [],
        # ★ 交叉验证（2026-10-23）：关键词已分类消息的 LLM 复核（一致/分歧，只提示）
        "llm_crosscheck": nm.get("llm_crosscheck") or [],
        "llm_judge": bool(llm_judge),
    }
    # 市场题材追加在队尾：默认上限 12 会把它整段截掉；实时涨停题材也会占扩展槽，
    # 因此上限 = 12 + 实时涨停数 + 市场题材数（仅在启用时放宽，默认行为不变）。
    _cap = (MAX_THEMES_PER_PICK + len(_live_th)
            + (len(_market_themes) if _mt_k > 0 else 0) + len(_extra_th))
    return ordered[:_cap], {"by_theme": meta, **diag}


# ---------------------------------------------------------------- 挂单池与仓位


def _live_overview() -> dict:
    """用**实时推算**的涨停名单合成「当日情绪总览」（盘中没有 ladder 文件可用）。"""
    st = realtime.state()
    if not st:
        return {}
    from collections import Counter
    rows = [r for r in st.limit_rows() if r["limit"] == "U"]
    c = Counter(int(r["limit_times"]) for r in rows)
    return {"total_limit_up": len(rows),
            "max_boards": max(c) if c else 0,
            "board_distribution": {str(k): c[k] for k in sorted(c)},
            "source": "realtime_overlay"}


def live_theme_ladder() -> dict:
    """盘中**近似**题材梯队：实时涨停名单 + 静态成分反向匹配。

    ★ 定位（2026-10-23）：只作盘中「早看到今天哪些题材在动」的**参考**，**不参与选股闸门**。
      题材归属集合 = 40 回测核心池（离线）+ THS_VERIFIED **128** 个消息映射题材（联网 ths_member）。
      ★ 2026-10-26 校正：注释原写「26 个」，实际 THS_VERIFIED 已有 128 个（DOMAIN_MAP 升级后
        未同步）—— 过时注释会让人误判覆盖范围（本次即被问「是不是只支持 5 个题材」）。
      ★ 输出题材数 = **当天有涨停股的题材数**，不是归属池大小：涨停股本就不多
        （今日 32 只），自然只落在少数几个题材里。
      ★ 去重（2026-10-23 用户洞察）：一股多题材 ≠ 所有标签都被激活。按题材粗涨停家数降序
        贪心认领，每只涨停股只归到「当前最强、且它属于」的一个题材（行情激活的那个标签）。
      局限（必须如实标注）：
        · 板块强度代理 = 粗涨停家数，成分宽的题材（如国企改革 1468 只）会偏「吸票」。
        · 仍可能漏掉两套池子之外的题材（如「汽车零部件」）。
        · 收盘后以官方 ladder（limit_list_d + kpl_list 结算）为准。
    返回 {"ok", "total", "themes":[{theme,limit_count,max_boards,dragon}],
          "unmatched", "source"}；未启用实时层时 ok=False。
    """
    st = realtime.state()
    if not st:
        return {"ok": False}
    rows = [r for r in st.limit_rows() if r["limit"] == "U"]
    if not rows:
        return {"ok": True, "total": 0, "themes": [], "unmatched": 0,
                "source": "realtime_approx"}
    # 40 题材池（离线缓存）→ code → themes 反向索引 + theme → members 正向（供中军）
    import pickle
    pool_path = DATA_DIR / "backtest" / "cache" / "portfolio_themes_40.pkl"
    code2themes: dict[str, list[str]] = {}
    theme2members: dict[str, set[str]] = {}
    try:
        with pool_path.open("rb") as fh:
            pool = pickle.load(fh)
        for theme, codes in pool.items():
            _t = str(theme)
            theme2members[_t] = set(str(c) for c in codes)
            for c in codes:
                code2themes.setdefault(str(c), []).append(_t)
    except Exception:  # noqa: BLE001
        return {"ok": False}

    # ★ 扩充（2026-10-23，数量 2026-10-26 校正为 128）：追加 THS_VERIFIED 消息映射题材（军工/机器人/商业航天等
    #   40 池没有的），用 realtime 按需拉 ths_member（联网，盘中约 +8s）。失败只降级
    #   （保留 40 池结果）、不中断。
    try:
        from quant.news.theme_map import THS_VERIFIED
        for name, info in THS_VERIFIED.items():
            _code = info.get("ts_code")
            if not _code:
                continue
            _mem = [str(c) for c in st.members_of(_code)]
            theme2members[str(name)] = set(_mem)
            for c in _mem:
                code2themes.setdefault(c, []).append(str(name))
    except Exception as e:  # noqa: BLE001
        print(f"[pick] ⚠ 盘中题材扩充失败（{type(e).__name__}: {str(e)[:60]}），"
              f"仅用 40 池归属", file=sys.stderr)

    # 去重（同一 code 同一题材只留一次，保序）
    for _c in code2themes:
        _seen: list[str] = []
        for _t in code2themes[_c]:
            if _t not in _seen:
                _seen.append(_t)
        code2themes[_c] = _seen

    # ★ 粗统计：每题材的静态归属涨停股（允许重复，仅用于「板块强度」排序）
    raw: dict[str, list[dict]] = {}
    unmatched = 0
    for r in rows:
        code = str(r["ts_code"])
        ths = code2themes.get(code) or []
        if not ths:
            unmatched += 1
            continue
        for t in ths:
            raw.setdefault(t, []).append(r)

    # ★ 贪心去重（2026-10-23 用户洞察）：
    #   一股多题材 ≠ 所有标签都被本次行情激活。按「题材粗涨停家数」降序（梯队强度代理），
    #   最强的题材优先「认领」它的涨停股 ⇒ 每只涨停股只归到「当前最强、且它属于」的那
    #   一个题材。★ 只统计**涨停股**（不涨停的跟风「垃圾股」天然被排除），不碰板块整体涨幅。
    assigned: set[str] = set()
    agg: dict[str, dict] = {}
    for theme in sorted(raw, key=lambda t: (-len(raw[t]), t)):
        for r in raw[theme]:
            code = str(r["ts_code"])
            if code in assigned:
                continue
            assigned.add(code)
            d = agg.setdefault(theme, {"count": 0, "boards": [],
                                       "dragon": "", "dragon_lt": -1, "stocks": []})
            d["count"] += 1
            lt = int(r.get("limit_times") or 1)
            d["boards"].append(lt)
            # ★ 2026-11-05（用户要求「梯队数据盘中用实时行情构建」）：
            #   原实现只留 count/dragon/boards，逐票明细被丢弃 ⇒ 报告只能显示"落后 1 天"的
            #   T-1 梯队。这里把票留下来，供 daily_panorama 合成盘中梯队表。
            d["stocks"].append({
                "ts_code": code, "name": r.get("name") or code, "boards": lt,
                "pct_chg": r.get("pct_chg"), "amount_yi": round(float(r.get("amount") or 0) / 1e5, 2),
                "float_mv_yi": round(float(r.get("float_mv") or 0) / 1e4, 1),
            })
            if lt > d["dragon_lt"]:
                d["dragon_lt"] = lt
                d["dragon"] = r.get("name") or code
    themes = []
    for t, d in agg.items():
        bs = sorted(d["boards"], reverse=True)
        mx = bs[0] if bs else 0
        second = bs[1] if len(bs) > 1 else 0
        n_first = sum(1 for b in bs if b == 1)
        themes.append({"theme": t, "limit_count": d["count"], "max_boards": mx,
                       "second_boards": second, "first_board_count": n_first,
                       "dragon": d["dragon"],
                       "rows": sorted(d.get("stocks") or [],
                                      key=lambda z: (-int(z.get("boards") or 1),
                                                     str(z.get("name") or "")))})
    themes.sort(key=lambda x: (-x["limit_count"], -x["max_boards"], x["theme"]))

    # ★ 中军（2026-10-23）：对每个激活题材，从成分股里筛「流通市值大+成交额大」的压舱石。
    #   中军 = 不涨停的权重票（机构/大资金承接），与「龙头」（游资连板）互补。
    #   复用 zhongjun.py 口径（score_zhongjun + zhongjun_verdict），排除不涨停的跟风垃圾股。
    try:
        from quant.limit_up.zhongjun import find_zhongjun, zhongjun_verdict
        _limit_codes = {str(r["ts_code"]) for r in rows}
        for t in themes:
            _mems = theme2members.get(t["theme"]) or set()
            _tm = []
            for _c in _mems:
                _q = st.quotes.get(_c)
                if not _q:
                    continue
                try:
                    _fv = float(_q.get("circ_mv_yi") or 0) * 1e8   # 亿 → 元
                    _amt = float(_q.get("amount_wan") or 0) * 1e4  # 万元 → 元
                    _pct = float(_q.get("pct_chg") or 0)
                    _tor = float(_q.get("turnover") or 0)
                except (TypeError, ValueError):
                    continue
                _tm.append({"ts_code": _c, "name": st.name_of(_c),
                            "float_mv": _fv, "amount": _amt,
                            "pct_chg": _pct, "turnover_rate": _tor})
            _cands = find_zhongjun(_tm, _limit_codes, top_n=2)
            _ver = zhongjun_verdict(_cands)
            t["zhongjun"] = {"state": _ver["state"], "top": _ver.get("top")}
    except Exception as e:  # noqa: BLE001
        print(f"[pick] ⚠ 盘中中军识别失败（{type(e).__name__}: {str(e)[:60]}），跳过",
              file=sys.stderr)

    return {"ok": True, "total": len(rows), "themes": themes,
            "unmatched": unmatched, "source": "realtime_approx"}


def ladder_stats_for(as_of: str) -> dict:
    """当日 / 前一交易日的涨停梯队概览。

    ★ 与 `build_playbook._ladder_stats(date)` 的差别：盘中**当日梯队文件尚未生成**，
      此时用实时推算的涨停名单合成 `today` 总览（并在产物里标注来源），
      否则环境闸门会因 `today={}` 而失去两条判据（静默偏向激进档）。
    """
    def _ov(p: Path) -> dict:
        """读梯队文件的 `overview` 段；读不到返回 `{}`（调用方会回退到实时推算）。"""
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("overview") or {}
        except Exception as e:  # noqa: BLE001
            # ★ 2026-11-02 审计 B4：这里返回 {} 会让环境闸门失去两条判据，
            #   而判据缺失的方向是"静默偏向激进档"（仓位从 10 笔变 20 笔）。
            #   保留降级行为（不阻断），但必须留痕。
            from datahub.degrade import note
            note("pick._ov", "梯队 overview 读取失败，环境闸门少两条判据",
                 path=str(p), error=type(e).__name__)
            return {}

    today, src = {}, ""
    tp = LIMIT_UP_DIR / f"ladder_{as_of}.json"
    if tp.exists():
        today, src = _ov(tp), f"ladder_{as_of}"
    elif realtime.is_active():
        today, src = _live_overview(), "realtime"
    prevs = [p for p in sorted(LIMIT_UP_DIR.glob("ladder_*.json"))
             if re.fullmatch(r"ladder_(\d{8})\.json", p.name) and p.name[7:15] < str(as_of)]
    return {"today": today, "today_source": src,
            "prev": _ov(prevs[-1]) if prevs else {},
            "prev_date": prevs[-1].name[7:15] if prevs else ""}


def build_action(pick: dict, *, capital: float = 0.0, per_theme: int = 1) -> dict:
    """把推荐清单变成**可执行的挂单池 + 仓位**（复用 `build_playbook` 的实现）。

    ★ 口径沿用定稿值：`per_theme=1`（每题材 1 只）、候选宇宙 = **低吸路径**
      （回测 `build_plans` 的 `ok` 池只含未涨停放量股，「强势股/涨停身位」不在其中）
      ⇒ 故挂单池可能比「可下单推荐」短，两者都列出来，不互相冒充。
    ★ `capital=0`（默认）表示**不考虑本金**：只给价位、风险距离与目标权重，
      不算股数金额。要股数就传 `--capital 100000`。
    """
    from scripts.build_playbook import (build_orders, compute_budget, env_gate,
                                        _index_env, _next_trade_gap)
    res = pick.get("result") or {}
    if not res:
        return {"skipped": "no_result"}
    as_of = pick["as_of"]
    env = _index_env(as_of)
    gap = _next_trade_gap(as_of)
    lad = ladder_stats_for(as_of)
    gate = env_gate(env, lad, gap)

    # ★ 2026-11-12：主力资金流一票否决（Tushare moneyflow，市值相对口径）。
    #   实测「赛伍技术」量价/超额都排第一，但 5 日主力净流出 6410 万 —— 典型出货。
    #   Ridge 只吃量价，看不到「谁在卖」，这一层补上。
    # ★ 2026-11-14（用户口径）：否决点从「截断后的 1 只」**前移到候选进池前** ——
    #   以前首选被否 ⇒ 当日 0 推荐；现在先剔除被否的票，`build_orders` 自然顺延第 2 名。
    #   代价：要对「可能进池」的候选逐只查一次资金流（约 5~10 只/日），不再只查 1~3 只。
    _veto: set[str] = set()
    _flow_meta: dict = {}
    try:
        from quant.flow.moneyflow import flow_veto_candidates
        _veto, _flow_meta = flow_veto_candidates(res, as_of)
    except Exception as _e:  # noqa: BLE001
        print(f"[pick] ⚠ 资金流过滤跳过（{type(_e).__name__}: {str(_e)[:80]}）",
              file=sys.stderr)
    if _flow_meta.get("vetoed"):
        _desc = "、".join(f"{d['ts_code']} {d['ratio_pct']:+.2f}%"
                          for d in _flow_meta["vetoed"])
        print(f"[pick] 资金流剔除（5日主力净流出 > 流通市值 "
              f"{_flow_meta.get('threshold_pct')}%）：{_desc} ⇒ 顺延下一名",
              file=sys.stderr)
    if _flow_meta.get("unknown"):
        print(f"[pick] ⚠ 资金流数据缺失 {_flow_meta['unknown']} 只（未否决，需人工核对）",
              file=sys.stderr)
    orders = build_orders(res, env, capital, per_theme=per_theme,
                          include_strong=False, exclude=_veto)
    # ★ 2026-11-16（用户口径）：盘中推荐要能用**当下价**成交，而不是只写「次日开盘」。
    #   注意：回测验证过的执行口径仍是 T+1 开盘；盘中即时买入**未单独回测**，
    #   所以这里只**追加**字段（不改 entry），让推送/追踪表能按快照价执行并如实标注。
    _mom = str(((pick.get("regime") or {}).get("moment")) or "")
    if _mom == "intraday":
        _qts = str(((pick.get("regime") or {}).get("realtime") or {}).get("quote_ts") or "")
        for _r in orders.get("rows") or []:
            _px = _r.get("last_close")
            if isinstance(_px, (int, float)) and _px > 0:
                _r["intraday_entry"] = {
                    "price": float(_px), "quote_ts": _qts,
                    "note": "盘中即时价（未回测口径；回测执行仍为次日开盘）"}
    orders["flow_veto"] = _flow_meta
    if _veto and not orders.get("rows"):
        orders["skip_reason"] = ((orders.get("skip_reason") or "无候选")
                                 + f"；其中 {len(_veto)} 只被资金流一票否决")
    budget = compute_budget(gate, orders, capital)
    from config.production import CONTRACT, CONTRACT_HASH
    return {
        "capital": capital, "per_theme": per_theme,
        # ★ 2026-11-16：执行层也必须带契约，否则 action 与 result 脱节。
        "strategy_id": CONTRACT["strategy_id"],
        "contract_hash": CONTRACT_HASH,
        "production_contract": CONTRACT,
        "env": env, "gap": gap,
        "ladder_today_source": ((lad.get("today") or {}).get("source")
                                or lad.get("today_source", "")),
        "ladder_prev_date": lad.get("prev_date", ""),
        "gate": {k: v for k, v in gate.items() if k != "env"},
        "orders": orders, "budget": budget,
    }


# ---------------------------------------------------------------- 主流程


def needs_today_news(explicit_as_of, as_of, today) -> bool:
    """实盘盘前跑：是否要**额外**把「今天」的舆情并进题材发现（纯函数，便于断言）。

    为什么需要它（2026-10-24 再次确认的用户口径：「就是要重算，用最新舆情和行情」）

    盘前 09:00 的 `as_of` 必然是**上一交易日**（今天还没收盘，物理约束）。若只读
    `latest_news_date(as_of)`，今早的政策消息**永远用不上**；而自动化偏偏已经把今日
    舆情抓下来了（`news_<today>.jsonl`）——抓了白抓。

    ★ 与 `ensure_today_news()` 里「`as_of != today` ⇒ 不抓」**不矛盾**，两者管的事不同：
      - 前者：`as_of` **那一天**的文件要不要补抓 / 刷新（历史文件，跨日不碰）；
      - 本函数：要不要**额外读今天的新文件**并与 `as_of` 的合并（只增不减）。
    ★ 只有**显式传 `as_of`**（= 历史回跑）才两者都不做 —— 保证历史复现不被新数据污染。
    """
    return explicit_as_of is None and str(today) != str(as_of)


def run(as_of: str | None = None, *, now: datetime | None = None,
        overlay: bool = True, ladder_top: int = 5, news_top: int = 5,
        top: int = 3, with_intraday: bool = False,
        capital: float = 0.0, per_theme: int | None = None, pro=None,
        fetch_news: bool = True, refresh_news: bool = True,
        strict_universe: bool = True,
        llm_judge: bool = True) -> dict:
    """跑一次完整选股。返回一份自包含的结果字典（含 `regime` 与 `result`）。

    ★★ 2026-10-21（用户要求「每次执行都拉最新舆情和行情」）：
      - **行情**：盘前 `as_of` 必然是前一交易日（今天没收盘，物理约束）；
        但盘中/盘后 `as_of = today`，且盘中走实时合成 bar ⇒ 已是「能拿到的最新」。
      - **舆情**：盘前 **额外抓「今日」舆情并合并进题材发现**（此前只读 as_of 那天，
        今早的政策消息用不上，而自动化又已经把今日舆情抓下来了 ⇒ 抓了白抓）。
      - **可复现性**：只有「不给 `as_of`」才视为实盘跑；显式传 `as_of` 一律按历史回跑处理
        （不抓今日、不合并）⇒ 历史复现不受影响。
    """
    _explicit_as_of = as_of          # ★ 保存：区分「实盘跑」与「历史回跑」
    # ★ 每题材只数：None ⇒ 取 build_playbook 的常量，**线上只认一个真源**。
    #   此前本处与 build_playbook 各写一个默认值（1 / 2），改一个不生效。
    if per_theme is None:
        from scripts.build_playbook import DEFAULT_PLAN_PER_THEME as _DPT
        per_theme = _DPT
    ctx = resolve_context(now, pro=pro)
    if as_of:
        ctx = {**ctx, "as_of": str(as_of), "as_of_source": "用户指定",
               "overlay": ctx["overlay"] and str(as_of) == ctx["today"]}
    else:
        ctx["as_of_source"] = "自动判定"

    overlay_ok = False
    if overlay and ctx.get("overlay"):
        overlay_ok = realtime.enable(now=now)
    else:
        realtime.disable()

    as_of = ctx["as_of"]
    # ★ 顺序铁律：**必须先补齐当日舆情，再解析题材**。
    #   `resolve_themes()` 内部按 `latest_news_date(as_of)` 取文件，当日缺失会**静默回退上一期**
    #   （2026-10-14 实测踩坑：盘中推荐用着昨天的舆情，字面却写「最新舆情」）。
    news_fetch = ensure_today_news(as_of, now=now, fetch=fetch_news,
                                   refresh=refresh_news)
    # ★★ 盘前实盘跑：`as_of` 是前一交易日，但舆情可以拉到「今天」。
    #   判据用「用户没显式传 as_of」——显式传参一律按历史回跑，绝不抓今日（保证可复现）。
    _today = ctx.get("today") or as_of
    extra_news_date: str | None = None
    news_today: dict = {}
    if needs_today_news(_explicit_as_of, as_of, _today):
        news_today = ensure_today_news(_today, now=now, fetch=fetch_news,
                                       refresh=refresh_news)
        if news_today.get("ok") and has_news(str(_today)):
            extra_news_date = str(_today)
            print(f"[pick] ✓ 舆情合并：{as_of}（基准日）+ {extra_news_date}"
                  f"（今日增量）⇒ 题材发现用两天的消息", file=sys.stderr)
        elif news_today.get("needed") and not news_today.get("ok"):
            print(f"[pick] ⚠ 今日舆情未取到（{news_today.get('detail')}）"
                  f"⇒ 题材发现仅用 {as_of} 的舆情", file=sys.stderr)
    if news_fetch["mode"] == "fetched":
        print(f"[pick] ✓ 当日舆情缺失 ⇒ 已自动补抓 {news_fetch['date']}"
              f"（未改动任何历史舆情文件）", file=sys.stderr)
    elif news_fetch["mode"] == "refreshed":
        print(f"[pick] ✓ 当日舆情已增量刷新 {news_fetch['before']} → {news_fetch['after']} 行"
              f"（追加去重，跨日拒绝；仅影响题材池，不动任何价位几何）", file=sys.stderr)
    elif news_fetch["needed"] and not news_fetch["ok"]:
        print(f"[pick] ⚠ {news_fetch['detail']}", file=sys.stderr)
    # ★★ 数据新鲜度前置检查：指数日线没更新时**显式提示**，不出「0 推荐」的哑谜。
    data_fresh = check_index_freshness(as_of, pro=pro)
    if not data_fresh["ok"]:
        print(f"[pick] ⚠ {as_of} {data_fresh.get('note')}"
              f"（探针 {data_fresh.get('probe')}，最新 {data_fresh.get('latest')}）",
              file=sys.stderr)
        print("[pick] ⚠ 本次结果大概率为 0 推荐，**这不是策略结论**；"
              "请 19:30 后重跑（ths_daily 约 19~20 点更新、limit_list_d 更晚）",
              file=sys.stderr)

    themes, meta = resolve_themes(as_of, ladder_top=ladder_top, news_top=news_top,
                                  llm_judge=llm_judge,
                                  extra_news_date=extra_news_date)

    # ★ 2026-11-12：消息类「伪热点」门槛。
    #   实测 11-12「免税店」只因一条「珠免集团并购停牌」进池（强信号 1、涨停 0 家），
    #   属事件驱动而非资金认可 —— 要求：消息类题材必须 strong>=2，否则剔除。
    _fake = [t for t in themes
             if (meta.get(t) or {}).get("source") == "消息"
             and int((meta.get(t) or {}).get("news_strong") or 0) < 2]
    if _fake:
        themes = [t for t in themes if t not in _fake]
        print(f"[pick] 剔除消息类伪热点（强信号<2）：{'、'.join(_fake)}", file=sys.stderr)
    print(f"[pick] 基准日 {as_of}（{ctx.get('as_of_source', '?')}）· 时点 "
          f"{realtime.MOMENT_CN.get(ctx['regime'], ctx['regime'])}· 数据模式 "
          f"{'实时叠加' if overlay_ok else '官方'} · 题材 {len(themes)} 个",
          file=sys.stderr)

    # ★★ 2026-11-03：官方口径下再按**本次实际用到的题材指数**判一次新鲜度。
    #   `ths_daily` 按指数分批更新，固定探针 ok ≠ 本次题材指数就绪；不判这一层会出现
    #   「0 推荐 + 页面显示官方数据已可用」的假绿灯（当晚 20:07 实测）。
    if themes and not overlay_ok:
        try:
            _bt = (meta or {}).get("by_theme") or {}
            _codes = [str((v or {}).get("ths_code") or "") for v in _bt.values()]
            _codes = [c for c in _codes if c]
            if _codes:
                _stale, _latest = check_theme_freshness(_codes, as_of, pro)
                data_fresh["themes_stale"] = _stale
                data_fresh["themes_total"] = len(_codes)
                if _stale >= len(_codes):
                    data_fresh["ok"] = False
                    data_fresh["note"] = (
                        f"题材指数未更新：{len(_codes)} 个全部落后于 {as_of}"
                        f"（最新 {_latest or '—'}）⇒ **0 推荐是数据未就绪，不是策略结论**")
                    print(f"[pick] ⚠ {data_fresh['note']}；建议 21:00 后重跑",
                          file=sys.stderr)
                elif _stale:
                    print(f"[pick] ⚠ {_stale}/{len(_codes)} 个题材指数未更新到 {as_of}"
                          f"（最新 {_latest or '—'}）⇒ 这些题材大概率 0 候选",
                          file=sys.stderr)
        except Exception as _e:  # noqa: BLE001
            from datahub.degrade import note as _note
            _note("pick.theme_freshness", "题材指数新鲜度检查失败", error=type(_e).__name__)

    result: dict = {}
    if themes:
        result = pick_run(as_of, themes, top_candidates=top, theme_meta=meta,
                          strong_relax=False, with_intraday=with_intraday)
    else:
        print("[pick] ⚠ 无可处理题材（梯队与舆情都没给出题材）—— 仍出报告，"
              "但推荐为空", file=sys.stderr)

    # ★★ 2026-10-17（R9 全会共识项）：**回测覆盖率标记**（fail-closed 不变量）。
    #   回测 `scripts/backtest_plan_portfolio.py:215/234` 对涨停股**硬拒**
    #   （`if c in lim: continue` / `lv.is_limit_up ⇒ continue`），
    #   而线上 `quant/screen/levels.py:371-381` 对涨停股走「次日溢价（打板）」分支
    #   （买区 = last*1.01 ~ min(last*1.04, last+1ATR)，**下沿高于现价**）。
    #   ⇒ **线上近一半可下单条目走的是回测从未采样的分支**（2026-10-13~16 实测 39/87 = 44.8%）。
    #   这里只**标注、不改任何推荐**（不改策略逻辑、不调参，符合 R8 边界）；
    #   要只保留「回测覆盖」口径时，加 `--strict-backtest-universe`。
    cov = mark_unbacked(result.get("buy_recommendations") or [])
    if strict_universe and cov["n_unbacked"]:
        keep, moved = [], []
        for it in result.get("buy_recommendations") or []:
            (moved if it.get("unbacked_route") else keep).append(it)
        for it in moved:
            it["watch_reason"] = "回测未覆盖（次日溢价/打板分支，涨停股不进回测 plan）"
        result["buy_recommendations"] = keep
        result["watch_only"] = list(result.get("watch_only") or []) + moved
        cov = {**cov, "strict": True, "moved_to_watch": len(moved)}
        print(f"[pick] ⚠ --strict-backtest-universe：{len(moved)} 条「次日溢价」分支已移入观望"
              f"（该分支回测从未采样）", file=sys.stderr)
    result["backtest_coverage"] = cov

    # ★ 隔夜外盘信号（2026-10-23）：读昨夜外盘，落盘供报告展示（只提示、不改买区/选股）
    try:
        from quant.news.overnight_global import overnight_signal
        overnight = overnight_signal()
    except Exception as e:  # noqa: BLE001
        overnight = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:60]}"}

    out = {
        "kind": "unified_pick", "schema": 1,
        "generated_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
        "as_of": as_of,
        "as_of_source": ctx.get("as_of_source", "?"),
        "regime": {
            "moment": ctx["regime"],
            "moment_cn": realtime.MOMENT_CN.get(ctx["regime"], ctx["regime"]),
            "trading_day": ctx["trading_day"],
            "today": ctx["today"],
            "data_mode": "realtime_overlay" if overlay_ok else "official",
            "overlay_requested": bool(overlay),
            "realtime": realtime.info() if overlay_ok else {"enabled": False},
        },
        "news_fetch": news_fetch,
        # ★ 数据新鲜度（指数日线是否已更新）；False 时「0 推荐」不代表「没好票」
        "data_freshness": data_fresh,
        # ★ 2026-11-14：DATA_PENDING_DATE 透传（None/空串 = 未回退）。
        #   该标志由 latest_trade_date() 在「今日已收盘但日线未发布」时写入。
        "data_pending_date": str(_settings_mod.DATA_PENDING_DATE or ""),
        # ★ 盘前跑时「今日舆情」的抓取结果与合并事实（历史回跑恒为空）
        "news_fetch_today": news_today,
        "news_dates_used": list((meta or {}).get("news_dates_merged") or []),
        # ★ 2026-10-19：**保留 by_theme**（每题材来源/证据，供推送「题材来源与逻辑」表
        #   与 HTML 题材层视图读取）。此前误剔，导致 `_fmt_theme_rows` 的 by_theme 分支恒为空。
        "theme_meta": meta,
        # ★ 盘中近似题材梯队（2026-10-23）：overlay 时实时算一次并落盘，供推送/报告读取
        #   （daily_panorama 不回显 engine.pick 的 stdout，故必须落盘进 JSON 才能透传）。
        "live_theme_ladder": live_theme_ladder() if overlay_ok else None,
        # ★ 隔夜外盘信号（2026-10-23）：落盘供报告展示
        "overnight": overnight,
        "themes": themes,
        "result": result,
        "caveats": CAVEATS,
    }
    # ★ 2026-11-20：输入指纹（新闻行数/梯队日期/行情缓存/概念快照/题材集合）。
    #   同一 as_of 两次运行的指纹不同 ⇒ 输入在变，结果不同是必然的；
    #   指纹相同却结果不同才是 bug。见 datahub/input_fingerprint.py。
    try:
        from datahub.input_fingerprint import collect as _fp_collect
        out["input_fingerprint"] = _fp_collect(
            as_of=as_of,
            news_date=str(((meta or {}).get("news_date")) or ""),
            news_rows=int(((meta or {}).get("news_rows")) or 0),
            ladder_date=str(((meta or {}).get("ladder_date")) or ""),
            data_latest=str((data_fresh or {}).get("latest") or ""),
            themes=themes,
        )
    except Exception as _e:  # noqa: BLE001
        from datahub.degrade import note as _note
        _note("pick.input_fingerprint", "输入指纹生成失败", error=type(_e).__name__)
    try:
        out["action"] = build_action(out, capital=capital, per_theme=per_theme)
        out["action_failed"] = False
    except Exception as e:  # noqa: BLE001
        print(f"[pick] ⚠ 挂单池/仓位计算失败（{type(e).__name__}: {str(e)[:80]}）"
              f"—— 推荐清单不受影响", file=sys.stderr)
        out["action"] = {"error": f"{type(e).__name__}: {e}"}
        # ★ 2026-11-14：必须留显式标记。否则下游读到空 orders 只会以为「今天没票」，
        #   data_freshness.ok 仍为 True ⇒ 空清单照常播报（与「坏了但看起来正常」同类）。
        out["action_failed"] = True
    # ★ 2026-11-03：把时点状态固化进产物本身。
    #   此前 `moment`/`overlay` 只存在于 `ctx`，而 `_write()` 是独立函数、由 main() 调用
    #   ⇒ params 侧引用 ctx 直接 NameError，被 except 吞成一行警告，
    #   表现为"报告正常、theme_pick 悄悄不更新"（端到端实跑才发现）。
    out["moment"] = ctx.get("moment")
    out["overlay"] = bool(ctx.get("overlay"))
    return out


def _fmt_theme_rows(pick: dict) -> list[dict]:
    """题材层视图（现算，不读旧产物）。"""
    res = pick.get("result") or {}
    tmeta = (pick.get("theme_meta") or {}).get("by_theme") or {}
    rows = []
    for th in (pick.get("themes") or []):
        b = (res.get("themes") or {}).get(th) or {}
        m = b.get("metrics") or {}
        tm = tmeta.get(th) or {}
        rows.append({
            "theme": th,
            "source": b.get("theme_source") or tm.get("source", "?"),
            "route": b.get("confirm_route") or tm.get("route", "?"),
            "stage": b.get("stage_cn") or "—",
            "buy_allowed": bool(b.get("buy_allowed")),
            "limit_count": m.get("limit_count", 0),
            "max_boards": m.get("max_boards", 0),
            "vol_ratio": m.get("vol_ratio_5v20", 0),
            "ths_code": b.get("ths_code") or (res.get("theme_index") or {})
            .get(th, {}).get("ths_code", ""),
            "ths_binding": b.get("ths_binding") or "",
            "binding_failed": bool(b.get("binding_failed")),
            "news_count": b.get("news_count", tm.get("news_count", 0)),
            "news_strong": b.get("news_strong", tm.get("news_strong", 0)),
            "note": b.get("note", ""),
            "evidence": b.get("evidence") or [],
        })
    return rows


def brief(pick: dict) -> str:
    """终端人读摘要（选股推荐的多行文本版），**只用于终端/stderr 诊断**。

    ★ 交付与推送一律用 `md_tables()` / `render()`：`brief` 的排版会随终端宽度变形，
      且列序没有锁死。
    """
    res = pick.get("result") or {}
    rg = pick["regime"]
    L = ["", "=" * 76,
         f"统一选股推荐   基准日 {pick['as_of']}   时点 {rg['moment_cn']}"
         f"   数据模式 {'实时叠加' if rg['data_mode'] == 'realtime_overlay' else '官方'}",
         "=" * 76]
    rt = rg.get("realtime") or {}
    if rt.get("enabled"):
        L.append(f"· 实时快照：{rt.get('n_quotes')}/{rt.get('n_universe')} 只，"
                 f"行情时间 {rt.get('quote_ts') or '—'}（上一交易日 {rt.get('prev_date')}）")
    else:
        L.append("· 数据口径：官方收盘数据（叠加层未启用）")
    tm = pick.get("theme_meta") or {}
    if tm:
        L.append(f"· 题材来源：梯队 {tm.get('ladder_date') or '—'}"
                 f"（落后 {tm.get('ladder_stale_days')} 天·自然日） ∪ 舆情 "
                 f"{tm.get('news_date') or '—'}（落后 {tm.get('news_stale_days')} 天）"
                 f"；舆情命中 {tm.get('news_matched_rows', 0)} 行 / "
                 f"政策正面 {tm.get('news_policy_positive', 0)} 条")
    for r in _fmt_theme_rows(pick):
        flag = "可买" if r["buy_allowed"] else "不可买"
        L.append(f"\n【{r['theme']}】{r['stage']}  {flag}  "
                 f"涨停{r['limit_count']}家/最高{r['max_boards']}板/量比{r['vol_ratio']}  "
                 f"⟨{r['source']} / {r['route']}⟩ 指数:{r['ths_code'] or '未绑定'}")
        if r["note"]:
            L.append(f"   ⚠ {r['note']}")
        if r["binding_failed"]:
            L.append(f"   ⚠ 题材名未绑定 A 股同花顺指数（{r['ths_binding']}）"
                     f"⇒ 本次无板块数据可判")

    buy = res.get("buy_recommendations") or []
    try:
        from config.strategy import SHORT_HOLD_DAYS as _DISPLAY_HOLD
    except ImportError:
        _DISPLAY_HOLD = 2
    L.append(f"\n{'—' * 76}")
    # ★ 2026-11-06：降级为「候选」—— 实测每题材 3 只（本清单）远差于每题材 1 只（挂单池）
    L.append(f"★ 可下单候选 {len(buy)} 只（⚠ 候选池，不是买入清单；执行看「挂单池」）：")
    if not buy:
        L.append("  （无）—— 这本身是有效结论：题材阶段或风险预算不满足。")
    for it in buy:
        L.append(f"  {it['name']}({it['ts_code']})  【{it['theme']}】{it['theme_stage']}"
                 f"  现价 {it['last_close']}")
        _sp = (round(float(it["last_close"]) * (1 - _ESP / 100), 2)
               if it.get("last_close") and _ESP > 0 else None)
        L.append(f"      次日开盘买  持 {_DISPLAY_HOLD} 日（第 {_DISPLAY_HOLD} 日开盘卖）  止损 {_sp if _sp is not None else '不设'}  止盈 不设")
        L.append(f"      路径 {it['route']}  ·  {it['verdict']}")
    watch = res.get("watch_only") or []
    L.append(f"\n★ 观望（不可下单 / 阶段不符）{len(watch)} 条 —— 明细见 HTML。")

    act = pick.get("action") or {}
    if act.get("orders"):
        g, o, b = act["gate"], act["orders"], act["budget"]
        tier_cn = {"attack": "进攻", "neutral": "中性", "defend": "防守"}.get(g["tier"], "?")
        L.append(f"\n★ 挂单池（定稿口径：每题材 {act['per_theme']} 只 · 低吸路径 · "
                 f"环境档位 {tier_cn}；最多并发 {g['max_pos']} 笔 / 总仓位上限 "
                 f"{g['cap_pct']:.0f}%）  当日梯队来源 {act.get('ladder_today_source') or '—'}")
        if not o["rows"]:
            L.append("  （空）—— 低吸路径本日无候选（强势股/涨停身位不在回测宇宙内，"
                     "故不进挂单池）。")
        for r in o["rows"]:
            _sp2 = (round(float(r["last_close"]) * (1 - _ESP / 100), 2)
                    if r.get("last_close") and _ESP > 0 else None)
            L.append(f"  {r['name']}({r['ts_code']})  次日开盘买  持 {_DISPLAY_HOLD} 日  "
                     f"止损 {_sp2 if _sp2 is not None else '不设'}  止盈 不设（第 {_DISPLAY_HOLD} 日开盘卖）"
                     f"  目标权重 {r['w_target_pct']}%")
        L.append(f"  清单 {b['n_candidates']} 只 → 截断后 {b['keep_n']} 只"
                 f"（超并发上限放弃 {b['drop_n']} 只）；"
                 f"目标权重合计 {b['keep_target_w_pct']}% / 上限 {b['cap_pct']:.0f}%")
    elif act.get("skipped"):
        L.append(f"\n★ 挂单池：未生成（{act['skipped']}）")
    elif act.get("error"):
        L.append(f"\n★ 挂单池：计算失败（{act['error']}）")

    un = res.get("unresolved_themes") or []
    if un:
        L.append(f"\n★ 题材名未绑定 A 股指数 {len(un)} 个（本次无板块数据可判）：")
        for u in un:
            L.append(f"  · {u['theme']}：{u['reason']}")
    L.append(f"\n{'—' * 76}")
    for c in CAVEATS:
        L.append(f"· {c}")
    return "\n".join(L)


# ---------------------------------------------------------------- 推送表格（Markdown）
#
# ★ 2026-10-13 用户指示：「以后每次定时任务的推送也按这个表格格式推送吧」
#   ⇒ 表格**由代码生成**、不靠人复述：定时任务把本函数输出**原样粘贴**即可，
#     格式不会随每次汇报的口头描述漂移。列名与顺序是**对外约定**，
#     改它们等于改推送格式 ⇒ 已由 `selftest._pick_checks()` 锁死。

# ★ 2026-10-16 用户指示：推送表格统一为下方 10 列样式（加序号与「在买区?」，
#   数值统一 2 位小数；标的写作「名称 (代码)」）——**包括 9:00 定时任务的推送**。
MD_COLS = ("#", "标的", "题材·阶段", "现价", "买区", "止损", "止盈",
           "止损距离", "路径", "在买区?")
MD_ORDER_COLS = ("标的", "题材", "挂单价", "止损", "止盈", "目标权重", "止损距离")

# ---- 「在买区?」展示判定（2026-10-16 新增；**只影响推送展示、不进任何交易口径**）----
#: 上沿容差：现价 ≤ 上沿×1.005 仍算「容差内」（沿用 live_today 时代的既有容差口径）。
ZONE_TOL_HIGH = 1.005
#: 「贴容差界」追加缓冲：刚超出容差界（≤0.1%）记「贴容差界」（本轮新增的展示缓冲）。
ZONE_TOL_EDGE = 1.001


def _f2(x) -> str:
    """数值 → 2 位小数字符串；取不到 → 「—」（纪律：取不到写「—」，不静默回退）。"""
    try:
        return f"{float(x):.2f}"
    except (TypeError, ValueError):
        return "—"


def _pct(x) -> str:
    """百分比（数值）→ 2 位小数 + %；取不到 → 「—」。"""
    if x is None:
        return "—"
    try:
        return f"{float(x):.2f}%"
    except (TypeError, ValueError):
        return "—"


def _is_unbacked(it: dict) -> bool:
    """该条是否走「次日溢价（打板）」分支 ⇒ **回测从未采样**。

    机器可判代理：`buy_low > last_close`（买区下沿高于现价 ⇒ 只能次日溢价追）。
    与 `quant/screen/levels.py:371-381` 的涨停分支几何一致，**不依赖 route 字符串**
    （回测产物里根本没有 route 字段，按 route 匹配会 fail-open）。
    """
    try:
        return float(it["buy_low"]) > float(it["last_close"]) * 1.0005
    except (KeyError, TypeError, ValueError):
        return False


def mark_unbacked(items: list[dict]) -> dict:
    """给每条推荐打 `unbacked_route` 标记，并返回覆盖率归因块。

    ★ 为什么需要（R9 全会共识项）：回测 `backtest_plan_portfolio.py:215/234` 对涨停股硬拒，
      而线上 `levels.py:371` 对涨停股走「次日溢价」分支 ⇒ 该分支**期望收益无任何回测依据**。
      2026-10-13~16 实测：可下单条目 **39/87 = 44.8%** 属于该分支（route 全为「强势股(含涨停身位)」）。
    ★ 只标注、不筛选（不改策略逻辑、不调参）。
    """
    from collections import Counter
    n = 0
    routes = Counter()
    for it in items:
        ub = _is_unbacked(it)
        it["unbacked_route"] = ub
        if ub:
            n += 1
            routes[str(it.get("route") or "—")] += 1
    return {"n_total": len(items), "n_unbacked": n,
            "pct_unbacked": round(n / len(items) * 100, 1) if items else 0.0,
            "unbacked_routes": dict(routes),
            "note": "「次日溢价（打板）」分支在回测中被硬拒（涨停股不进 plan）"
                    "⇒ 其期望收益无回测依据；该计数必须与本文件同步落盘以便逐位对账"}


def _zone_state(px, lo, hi) -> str:
    """现价相对买区 [lo, hi] 的展示状态（推送表格「在买区?」列）。

    五档（价格自低到高）：低于下沿 / ✅ 在买区 / 容差内 ✅ / 贴容差界 / 高于上沿。
    ★ 仅展示用：不参与任何买卖闸门（阶段/风险预算照旧在上游判定）。
    """
    if px is None or lo is None or hi is None:
        return "—"
    px, lo, hi = float(px), float(lo), float(hi)
    if px < lo:
        return "低于下沿"
    if px <= hi:
        return "✅ 在买区"
    if px <= hi * ZONE_TOL_HIGH:
        return "容差内 ✅"
    if px <= hi * ZONE_TOL_HIGH * ZONE_TOL_EDGE:
        return "贴容差界"
    return "高于上沿"

#: 免责声明（**原文照抄**，不得改写）。写在表格内 ⇒ 只要推送带表格就必然带上它。
DISCLAIMER = ("回测绝对收益含成分股前视偏差（题材当前成分中约 2.5% 的股票在回测起点后"
              "才上市，构成可证明的前视偏差下界），不可当作实盘预期；可信的是规程本身"
              "（价位怎么定、止损放哪、买多少、什么情况不买）。本内容不构成投资建议。")


def _md(cells: list) -> str:
    """一行 Markdown 表格。★ 单元格内的 `|` 必须转义，否则会**多出一列**、
    整个表格在渲染端塌掉（这是 Markdown 表格最常见的静默坏法）。"""
    return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"


def _md_table(cols: tuple, rows: list[list]) -> list[str]:
    """拼一张 Markdown 表（表头 + 分隔行 + 数据行），逐行都过 `_md()` 转义。"""
    out = [_md(list(cols)), _md(["---"] * len(cols))]
    out += [_md(r) for r in rows]
    return out


def md_tables(pick: dict) -> str:
    """把结论渲染成**可直接粘贴推送的 Markdown 表格**（定时任务推送口径）。

    结构固定三块 + 免责：可下单推荐表 / 挂单池表 / 未通过统计 / 已知局限。
    空结果**不输出残缺表格**，而是明确写「（无）」—— 空清单本身是有效结论。
    """
    res = pick.get("result") or {}
    rg = pick["regime"]
    rt = rg.get("realtime") or {}
    overlay = rg["data_mode"] == "realtime_overlay"
    buy = res.get("buy_recommendations") or []
    try:
        from config.strategy import SHORT_HOLD_DAYS as _DISPLAY_HOLD
    except ImportError:
        _DISPLAY_HOLD = 2
    watch = res.get("watch_only") or []
    act = pick.get("action") or {}
    tm = pick.get("theme_meta") or {}

    L: list[str] = []
    mode = (f"实时叠加（快照 {rt.get('n_quotes')}/{rt.get('n_universe')}，"
            f"行情时间 {rt.get('quote_ts') or '—'}）" if overlay else "官方收盘")
    L.append(f"**统一选股推荐** 基准日 {pick['as_of']} · 时点 {rg['moment_cn']} · "
             f"数据模式 {mode}")
    L.append(f"题材来源：梯队 {tm.get('ladder_date') or '—'}"
             f"（落后 {tm.get('ladder_stale_days')} 天·自然日） ∪ 舆情 "
             f"{tm.get('news_date') or '—'}（落后 {tm.get('news_stale_days')} 天）")
    # ★ 盘中近似题材梯队（2026-10-23）：实时涨停名单 + 40池+26题材静态成分反向匹配，
    #   贪心去重（每只涨停股只归最强题材）+ 龙头/梯队/中军。只作盘中参考、**不参与选股**。
    if overlay:
        _ll = pick.get("live_theme_ladder") or {}
        if _ll.get("ok") and _ll.get("themes"):
            _ths = "、".join(
                f"{t['theme']}({t['limit_count']}家/最高{t['max_boards']}板"
                f"{'/' + t['dragon'] if t.get('dragon') else ''})"
                for t in _ll["themes"][:8])
            _tail = f"；未匹配 {_ll.get('unmatched')} 只" if _ll.get("unmatched") else ""
            L.append(f"盘中近似题材梯队（静态归属·仅参考、不参与选股）：{_ths}{_tail}")
    # ★ 2026-10-17（R8 P0-Track2）：当日舆情**增量刷新**必须显式可见 ——
    #   否则用户无法区分「这次跑的是最新舆情」还是「今天第一次抓到的那份」。
    _nfr = pick.get("news_fetch") or {}
    if _nfr.get("mode") == "refreshed":
        _ap = _nfr.get("appended")
        L.append(f"舆情刷新：**{_nfr.get('before')} → {_nfr.get('after')} 行**"
                 f"（增量 {('+' + str(_ap)) if isinstance(_ap, int) and _ap >= 0 else '—'} 条，"
                 f"同日追加去重 · 跨日拒绝）")
    elif _nfr.get("mode") == "already" and _nfr.get("before", -1) >= 0:
        L.append(f"舆情刷新：当日文件已就位（{_nfr.get('before')} 行），本次未重新抓取"
                 f"（{_nfr.get('detail') or '间隔保护'}）")
    # ★ 舆情落后于基准日 ⇒ **必须显眼告警**：「最新舆情」不是自动来的 ——
    #   engine.pick 只读已落盘文件，当日没抓过就会用上一期（2026-10-14 实测踩坑）。
    _nsd = tm.get("news_stale_days")
    if isinstance(_nsd, int) and _nsd > 0:
        _nf = pick.get("news_fetch") or {}
        _why = {"failed": "已尝试自动补抓但未成功",
                "disabled": "已禁用自动补抓（--no-fetch-news）",
                "error": "自动补抓异常"}.get(
                    _nf.get("mode"), "该期舆情未被抓取")
        L.append(f"> ⚠ **本次舆情落后 {_nsd} 天**（{_why}）⇒ 题材发现用的是**上一期**舆情、"
                 f"不是当日。要当日舆情请先跑 "
                 f"`python -m quant.news.pipeline --mode live --date {pick['as_of']}`。")
    L.append("")

    # ★ 2026-10-17（芒格终稿）：**推荐数与可挂单数必须分开显示**。
    #   挂单层 `build_playbook.py:352-367` 默认 `include_strong=False`，强势股整条 drop
    #   ⇒ 把两者混在一个「可下单」标题里，就是让用户以为系统会下它不会下的单。
    _cov = res.get("backtest_coverage") or {}
    _moved = int(_cov.get("moved_to_watch") or 0)
    _n_gate = sum(1 for it in buy if str(it.get("route", "")).startswith("低吸"))
    if _moved:
        # strict 模式（默认）：表里只剩回测覆盖过的条目，移走的那批必须显式交代，
        # 否则用户只会看到「推荐变少了」，不知道少的是什么、为什么少。
        L.append(f"**一、可下单候选（{len(buy)} 只 · ⚠ 候选池，不是买入清单）** —— 题材阶段 ✔ "
                 f"+ 风险预算 ✔ + **回测覆盖 ✔**")
        L.append("")
        L.append(f"> ⓘ 另有 **{_moved} 条**「次日溢价（打板）」候选**未列入上表**，已移入观望 ——"
                 f" 该分支买区整条在收盘价之上、只能由向上跳空成交，而回测对涨停股**双重硬拒**"
                 f"（`backtest_plan_portfolio.py:215-216` 与 `:234`）⇒ **期望收益无任何依据**。"
                 f"要一并显示它们：加 `--no-strict-backtest-universe`。")
        L.append("")
    elif _n_gate == len(buy):
        L.append(f"**一、可下单候选（{len(buy)} 只 · ⚠ 候选池，不是买入清单）** —— 题材阶段 ✔ + 风险预算 ✔")
    else:
        L.append(f"**一、推荐 {len(buy)} 只（其中可挂单 {_n_gate} 只）** —— "
                 f"题材阶段 ✔ + 风险预算 ✔")
    L.append("")
    if buy:
        rows = []
        for _i, it in enumerate(buy, 1):
            m = it.get("metrics") or {}
            rows.append([
                _i,
                f"{it['name']} ({it['ts_code']})",
                f"{it['theme']}·{it['theme_stage']}",
                _f2(it["last_close"]),
                f"{_f2(it['buy_low'])}~{_f2(it['buy_high'])}",
                _f2(it["stop_loss"]), _f2(it["take_profit_1"]),
                _pct(m.get("risk_pct")),
                # ★ 2026-10-17（芒格终稿）：路径列必须区分「挂单层会不会下」——
                #   `build_playbook.py:352-367` 默认 `include_strong=False`，强势股整条 drop
                #   ⇒ 标「可下单」但挂单层永不执行的条目，必须显式写「非挂单」。
                ("低吸" if str(it.get("route", "")).startswith("低吸")
                 else ("强势股·非挂单" if it.get("unbacked_route") else "强势股")),
                _zone_state(it["last_close"], it["buy_low"], it["buy_high"]),
            ])
        L += _md_table(MD_COLS, rows)
    else:
        L.append("（无）—— 题材阶段或风险预算不满足；空清单本身是有效结论。")
    L.append("")

    pr = act.get("per_theme")
    if act.get("orders") and pr is not None:
        g = act["gate"]
        o = act["orders"]
        b = act["budget"]
        tier_cn = {"attack": "进攻", "neutral": "中性",
                   "defend": "防守"}.get(g.get("tier"), "?")
        L.append(f"**二、挂单池（定稿口径：每题材 {pr} 只 · 低吸路径 · 环境档位 {tier_cn}，"
                 f"上限 {g.get('max_pos')} 笔 / {g.get('cap_pct'):.0f}%）**")
        L.append("")
        if o.get("rows"):
            rows = [[f"{r['name']} ({r['ts_code']})", r["theme"], r["buy_high"],
                     r["stop_loss"], r["take_profit_1"],
                     f"{r['w_target_pct']}%", f"{r['risk_pct']}%"]
                    for r in o["rows"]]
            L += _md_table(MD_ORDER_COLS, rows)
            L.append("")
            L.append(f"清单 {b['n_candidates']} 只 → 按止损距离升序截断至 "
                     f"**{b['keep_n']}** 只（超并发上限放弃 {b['drop_n']} 只）；"
                     f"目标权重合计 **{b['keep_target_w_pct']}%** / 上限 "
                     f"{b['cap_pct']:.0f}%"
                     + ("。" if b.get("capital_considered")
                        else "（默认不考虑本金：只给价位与目标权重，加 `--capital N` 出股数）。"))
        else:
            L.append("（空）—— 低吸路径本日无候选；「强势股/涨停身位」不在回测宇宙内，"
                     "故不进挂单池（见上表可下单清单）。")
        L.append("")

    # ★ 2026-10-19（用户指示「方案1：标注来源和逻辑」）：题材来源与判定依据（**纯展示**，
    #   不改任何口径；数据全部来自本轮已生成的 theme_meta / result，不额外联网）。
    #   消息题材 → 舆情条数/标签/关键词/样本标题；梯队题材 → 梯队组序与原始组标签。
    _ths = pick.get("themes") or []
    _by = tm.get("by_theme") or {}
    if _ths:
        rows = []
        for th in _ths:
            b = (res.get("themes") or {}).get(th) or {}
            e = _by.get(th) or {}
            m = b.get("metrics") or {}
            src = b.get("theme_source") or e.get("source") or "—"
            route = b.get("confirm_route") or e.get("route") or ""
            ev = ""
            if "消息" in src:
                _n = e.get("news_count", 0)
                _ns = e.get("news_strong", 0)
                _lb = "、".join((e.get("news_labels") or [])[:3]) or "—"
                _tl = "、".join((e.get("news_tools") or [])[:3]) or "—"
                _smp = ((e.get("samples") or [""])[0] or "")[:26]
                ev = f"舆情 {_n} 条（强 {_ns}）· {_lb} · {_tl}"
                if _smp:
                    ev += f" ·「{_smp}…」"
            _gi = e.get("ladder_group")
            _gl = e.get("ladder_group_label") or ""
            if _gi is not None:
                ev = (ev + "；" if ev else "") + f"梯队第 {_gi} 组「{_gl}」展开"
            idx = b.get("ths_code") or e.get("ths_code") or "—"
            basis = (f"指数 {idx} · 涨停 {m.get('limit_count', 0)} 家 / 最高 "
                     f"{m.get('max_boards', 0)} 板 / 前日 {m.get('prev_limit_count', 0)} 家")
            if src == route or not route:
                src_txt = src
            elif route.startswith(src):
                src_txt = route
            else:
                src_txt = f"{src}·{route}"
            rows.append([th, b.get("stage_cn") or "—", src_txt, ev or "—", basis])
        L.append(f"**三、题材来源与逻辑（{len(rows)} 个）**")
        L.append("")
        L += _md_table(("题材", "阶段", "来源", "证据", "判定依据"), rows)
        L.append("")

    un = res.get("unresolved_themes") or []
    # ★ strict 模式下 watch 里混入了「回测未覆盖」的条目 —— 不能再统称「题材阶段不符」，
    #   否则用户会把「我们没有它的证据」误读成「它的题材阶段不合格」。两者性质完全不同。
    _n_unb_watch = sum(1 for it in watch
                       if str(it.get("watch_reason") or "").startswith("回测未覆盖"))
    _pass_desc = (f"**未通过**：题材阶段不符或不满足风险预算 "
                  f"{len(watch) - _n_unb_watch} 条（明细见报告）")
    if _n_unb_watch:
        _pass_desc += (f"；另 **{_n_unb_watch} 条**因「回测未覆盖（次日溢价）」移入观望"
                       f" —— 它们不是不合格，是**我们没有它的证据**")
    L.append(_pass_desc + "；"
             + (f"题材名未绑定 A 股同花顺指数 {len(un)} 个："
                f"{'、'.join(u['theme'] for u in un)}。" if un else "题材名全部绑定成功。"))
    if watch:
        L.append("")
        L.append("_未通过清单（题材 · 阶段 · 原因）_")
        L.append("")
        # ★ 未绑定 A 股指数的题材，其 `theme_stage` 为空 ⇒ 上游模板会渲染成
        #   「板块处于「」」这种坏文案（阶段是空串）。这里在**渲染层**改写，
        #   不动 theme_pick 的口径（纪律：不得为「更好看」改上游判据）。
        un_names = {u.get("theme") for u in un if u.get("theme")}
        rows = []
        for it in watch[:20]:
            th = it.get("theme") or "—"
            st = it.get("theme_stage") or ""
            rs = it.get("reason") or it.get("verdict") or ""
            if not st and th in un_names:
                st = "—"
                rs = "题材名未绑定 A 股同花顺指数，未能判定阶段 ⇒ 不参与选股"
            rows.append([th, st or "—", it.get("name") or "—", rs[:40]])
        L += _md_table(("题材", "阶段", "标的", "原因"), rows)
        if len(watch) > 20:
            L.append(f"… 其余 {len(watch) - 20} 条见报告。")
    # ★ 方案 C（2026-10-23）：LLM 兜底发现的题材（只提示、未回测、不参与选股）
    _llm = (pick.get("theme_meta") or {}).get("llm_discovered") or []
    if _llm:
        L.append("")
        L.append("**★ LLM 兜底发现（未回测，仅提示，不参与选股）**")
        for _x in _llm[:6]:
            _sugs = "、".join(
                f"{s.get('theme')}({int(round((s.get('conf') or 0) * 100))}%)"
                for s in (_x.get("suggested") or []))
            L.append(f"- `{_x.get('title') or '—'}` → {_sugs}")
        if len(_llm) > 6:
            L.append(f"… 其余 {len(_llm) - 6} 条见报告。")
    # ★ 交叉验证（2026-10-23）：关键词已分类消息的 LLM 复核，只提示「分歧」的
    _cc = (pick.get("theme_meta") or {}).get("llm_crosscheck") or []
    _diff = [x for x in _cc if not x.get("agree")]
    if _diff:
        L.append("")
        L.append("**⚠ 关键词与 LLM 判断分歧（仅提示，不改变关键词分类）**")
        for _x in _diff[:6]:
            _kw = "、".join(_x.get("keyword_themes") or [])
            _ll = "、".join(s.get("theme") for s in (_x.get("llm_suggested") or []))
            L.append(f"- `{_x.get('title') or '—'}` 关键词归「{_kw}」，LLM 认为「{_ll}」")
        if len(_diff) > 6:
            L.append(f"… 其余 {len(_diff) - 6} 条见报告。")
    L.append("")
    L.append(f"**已知局限**：{'；'.join(CAVEATS[:2])}")
    L.append("")
    L.append(f"> {DISCLAIMER}")
    return "\n".join(L)


# ---------------------------------------------------------------- HTML 报告

CSS = """
:root{--bg:#0f1216;--fg:#e8edf3;--mut:#9aa7b4;--line:#26303c;--card:#171d24;
--ok:#3ddc97;--warn:#ffb454;--bad:#ff6b6b;--accent:#5aa9ff;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.65 "Segoe UI","Microsoft YaHei",system-ui,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:26px 20px 60px}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:16px;margin:30px 0 10px;padding-left:9px;border-left:3px solid var(--accent)}
.sub{color:var(--mut);font-size:13px;margin-bottom:18px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:13px 15px}
.k{color:var(--mut);font-size:12px;letter-spacing:.4px}
.v{font-size:20px;font-weight:600;margin:3px 0 2px}
.d{color:var(--mut);font-size:12px;line-height:1.5}
table{width:100%;border-collapse:collapse;background:var(--card);
border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{padding:8px 10px;text-align:right;border-bottom:1px solid var(--line);font-size:13px}
th{background:#1d252e;color:var(--mut);font-weight:600;font-size:12px}
th:first-child,td:first-child{text-align:left}
tr:last-child td{border-bottom:none}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;
border:1px solid var(--line)}
.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}
.mut{color:var(--mut)}
.note{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--warn);
border-radius:8px;padding:11px 14px;margin:10px 0;font-size:13px;color:var(--mut)}
.note b{color:var(--fg)}
.foot{margin-top:34px;padding-top:14px;border-top:1px solid var(--line);
color:var(--mut);font-size:12px}
code{background:#1d252e;padding:1px 5px;border-radius:4px;font-size:12px}
"""


def _esc(x) -> str:
    """HTML 转义；None 显示为 `—`。★ 所有插入 HTML 的外部文本都必须过这里。"""
    return (str(x if x is not None else "—")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _aux_panel(pick: dict, overlay: bool) -> str:
    """盘中全景面板：外盘信号 + 盘中近似题材梯队（龙头/梯队/中军）+ LLM 兜底/交叉验证。"""
    parts = []

    # 1. 隔夜外盘信号
    ov = pick.get("overnight") or {}
    if ov.get("ok") and ov.get("note"):
        parts.append(
            '<h2>盘中全景 · 隔夜外盘信号</h2>'
            '<div class="note"><b>🌐</b> ' + _esc(ov["note"]) + '</div>')

    # 2. 盘中近似题材梯队（含龙头/中军）
    ll = pick.get("live_theme_ladder") or {}
    if overlay and ll.get("ok") and ll.get("themes"):
        rows = []
        for t in ll["themes"][:12]:
            zj = t.get("zhongjun") or {}
            if zj.get("state") and zj.get("state") != "无中军":
                top = zj.get("top") or {}
                pct = top.get("pct_chg")
                pct_txt = f" {pct:+.1f}%" if isinstance(pct, (int, float)) else ""
                zj_txt = _esc(zj["state"]) + " " + _esc(top.get("name") or "—") + pct_txt
            else:
                zj_txt = '<span class="mut">无中军</span>'
            rows.append(
                f'<tr><td>{_esc(t["theme"])}</td><td>{t["limit_count"]}</td>'
                f'<td>{t["max_boards"]} 板</td><td>{_esc(t.get("dragon") or "—")}</td>'
                f'<td>{zj_txt}</td></tr>')
        parts.append(
            '<h2>盘中全景 · 盘中近似题材梯队（实时涨停拼合，仅参考）</h2>'
            '<table><thead><tr><th>题材</th><th>涨停家数</th><th>最高板</th>'
            '<th>龙头</th><th>中军</th></tr></thead><tbody>'
            + "".join(rows) + '</tbody></table>'
            '<div class="mut" style="font-size:12px;margin-top:4px">'
            '静态成分贪心去重（每涨停股只归最强题材 = 行情激活的标签）；收盘后以官方 ladder 为准。</div>')

    # 3. LLM 兜底发现
    llm = (pick.get("theme_meta") or {}).get("llm_discovered") or []
    if llm:
        items = []
        for x in llm[:6]:
            sugg = "、".join(
                f'{_esc(s.get("theme"))}({int(round((s.get("conf") or 0) * 100))}%)'
                for s in (x.get("suggested") or []))
            items.append('<li>' + _esc(x.get("title") or "—") + ' → ' + sugg + '</li>')
        parts.append('<h2>盘中全景 · LLM 兜底发现（未回测，仅提示）</h2><ul>'
                     + "".join(items) + '</ul>')

    # 4. LLM 交叉验证分歧
    cc = (pick.get("theme_meta") or {}).get("llm_crosscheck") or []
    diff = [x for x in cc if not x.get("agree")]
    if diff:
        items = []
        for x in diff[:6]:
            kw = "、".join(x.get("keyword_themes") or [])
            llm_nm = "、".join(s.get("theme") for s in (x.get("llm_suggested") or []))
            items.append('<li>' + _esc(x.get("title") or "—") + '：关键词「'
                         + _esc(kw) + '」 vs LLM「' + _esc(llm_nm) + '」</li>')
        parts.append('<h2>盘中全景 · 关键词与 LLM 判断分歧（仅提示，不改变分类）</h2><ul>'
                     + "".join(items) + '</ul>')

    return "".join(parts) if parts else ""


def render(pick: dict) -> str:
    """渲染自包含 HTML 交付件（`reports/pick-latest.html` 的正文）。

    结构：顶部决策卡 → 数据口径与新鲜度告警 → 题材表 → 可下单清单 → 挂单池与仓位
    → 盘中全景（外盘/梯队/LLM 分歧）→ 免责声明。
    ★ **零外部依赖**（CSS 全内联）：报告要能离线双击打开；除 Chart 类库外不引外链。
    ★ 数据新鲜度不达标时在**顶部**告警，而不是只在终端 —— 用户通常只看报告。
    """
    res = pick.get("result") or {}
    rg = pick["regime"]
    rt = rg.get("realtime") or {}
    trows = _fmt_theme_rows(pick)
    buy = res.get("buy_recommendations") or []
    try:
        from config.strategy import SHORT_HOLD_DAYS as _DISPLAY_HOLD
    except ImportError:
        _DISPLAY_HOLD = 2
    watch = res.get("watch_only") or []
    tm = pick.get("theme_meta") or {}
    overlay = rg["data_mode"] == "realtime_overlay"
    # ★ 2026-10-21：数据未更新时在报告顶部显式告警（用户不一定看终端）
    _fr = pick.get("data_freshness") or {}
    fresh_bar = ""
    if _fr and _fr.get("ok") is False:
        _note = _esc(str(_fr.get("note") or ""))
        _probe = _esc(str(_fr.get("probe") or "-"))
        _latest = _esc(str(_fr.get("latest") or "-"))
        fresh_bar = (
            '<div style="background:#fff7e6;border:1px solid #ffd591;'
            'border-left:5px solid #fa8c16;padding:12px 16px;border-radius:8px;'
            'margin:0 0 18px;color:#874d00;font-size:14px;line-height:1.7">'
            '<b>⚠️ 数据未更新，本次结果不可用于决策</b><br>'
            + _note + '（探针 ' + _probe + '，最新 ' + _latest + '）。<br>'
            '本次「0 推荐」<b>不是策略结论</b>，而是题材阶段判定缺少输入。'
            '请 <b>19:30 之后</b>重跑（题材指数日线约 19~20 点更新，涨停名单更晚）。'
            '</div>')

    cards = "".join(
        f'<div class="card"><div class="k">{_esc(k)}</div>'
        f'<div class="v">{_esc(v)}</div><div class="d">{_esc(d)}</div></div>'
        for k, v, d in [
            ("基准日", pick["as_of"], f'时点：{rg["moment_cn"]}'
             f'（{pick.get("as_of_source", "?")}）'),
            ("数据模式", "实时叠加" if overlay else "官方收盘",
             (f'快照 {rt.get("n_quotes")}/{rt.get("n_universe")} 只，'
              f'行情时间 {rt.get("quote_ts") or "—"}' if overlay
              else "官方日频数据可用，未使用合成 bar")),
            ("可下单标的", f'{len(buy)} 只',
             f'过「风险预算」（阶段闸门已关闭，阶段只展示）；观望 {len(watch)} 条'),
            ("题材", f'{len(trows)} 个',
             f'梯队 {tm.get("ladder_date") or "—"} ∪ 舆情 {tm.get("news_date") or "—"}'),
        ])

    def _trow(r: dict) -> str:
        """题材表的一行（10 列固定列序，`未绑定指数` 用徽标而不是空白说明）。"""
        cls = "ok" if r["buy_allowed"] else "mut"
        return (f'<tr><td>{_esc(r["theme"])}'
                f'{" <span class=\"pill bad\">未绑定指数</span>" if r["binding_failed"] else ""}'
                f'</td><td>{_esc(r["source"])}</td><td>{_esc(r["route"])}</td>'
                f'<td class="{cls}">{_esc(r["stage"])}</td>'
                f'<td>{"是" if r["buy_allowed"] else "否"}</td>'
                f'<td>{_esc(r["limit_count"])}</td><td>{_esc(r["max_boards"])}</td>'
                f'<td>{_esc(r["vol_ratio"])}</td>'
                f'<td>{_esc(r["ths_code"] or "—")}</td>'
                f'<td>{_esc(r["news_count"])}'
                f'{"（强 " + str(r["news_strong"]) + "）" if r["news_strong"] else ""}</td></tr>')

    tbody = "".join(_trow(r) for r in trows) or \
        '<tr><td colspan="10" class="mut">本次无题材</td></tr>'

    def _bcard(it: dict) -> str:
        """一只可下单标的的卡片：标的 / 买区·止损·止盈 / 入选原因 / 确认路径 / 买入触发。"""
        # ★ 卡片式：每只候选完整展示「标的/价位/入选原因/买入触发」（2026-10-23）
        m = it.get("metrics") or {}
        reason = _esc(it.get("candidate_reason") or "—")
        route_note = ""
        cr = it.get("confirm_route") or ""
        if cr:
            route_note = _esc(cr) + ("·强信号" if it.get("news_strong") else "")
        trig = _esc((it.get("entry_trigger") or "").replace("；", "； "))
        return (
            '<div class="card" style="margin:8px 0">'
            f'<div style="font-size:15px"><b>{_esc(it["name"])}</b> '
            f'<span class="mut">{_esc(it["ts_code"])}</span> · <b>{_esc(it["theme"])}</b>'
            f' · {_esc(it["theme_stage"])} · 现价 {_esc(it["last_close"])}</div>'
            f'<div style="margin:6px 0">'
            f'<span class="ok">买区 <b>{_esc(it["buy_low"])} ~ {_esc(it["buy_high"])}</b></span> · '
            f'<span class="bad">止损 {_esc(it["stop_loss"])}</span> · '
            f'<span class="ok">止盈 {_esc(it["take_profit_1"])}</span> · '
            f'路径 {_esc(it["route"])} · 风险 {_esc(m.get("risk_pct"))}% / 止盈距离 '
            f'{_esc(m.get("reward_pct"))}%</div>'
            f'<div class="d" style="line-height:1.65"><b>入选原因</b>：{reason}'
            f'{"；确认路径 " + route_note if route_note else ""}</div>'
            f'<div class="d" style="line-height:1.65"><b>买入触发</b>：{trig}</div>'
            '</div>')

    bbody = "".join(_bcard(it) for it in buy) or \
        ('<div class="mut">无 —— 题材阶段或风险预算不满足。'
         '这本身是有效结论（不硬凑推荐）。</div>')

    def _wrow(it: dict) -> str:
        """观望表的一行（题材 / 阶段 / 名称 / 原因）；最多展示 60 条。"""
        return (f'<tr><td>{_esc(it.get("theme"))}</td>'
                f'<td>{_esc(it.get("theme_stage") or "—")}</td>'
                f'<td>{_esc(it.get("name") or "—")}</td>'
                f'<td>{_esc(it.get("reason") or it.get("verdict") or "")}</td></tr>')

    wbody = "".join(_wrow(it) for it in watch[:60]) or \
        '<tr><td colspan="4" class="mut">无</td></tr>'

    un = res.get("unresolved_themes") or []
    unote = ""
    if un:
        items = "".join(f'<li><code>{_esc(u["theme"])}</code>：{_esc(u["reason"])}</li>'
                        for u in un)
        unote = (f'<div class="note"><b>题材名未绑定 A 股同花顺指数（{len(un)} 个）</b>'
                 f' ⇒ 本次无板块数据可判、无候选。这不是「没有行情」，'
                 f'而是「A 股没有该题材的同花顺概念指数」。<ul>{items}</ul></div>')

    act = pick.get("action") or {}
    ahtml = ""
    ao, b = act.get("orders"), act.get("budget")
    if ao and b:
        g = act["gate"]
        tier_cn = {"attack": "进攻", "neutral": "中性", "defend": "防守"}.get(
            g.get("tier"), "?")
        checks = "".join(
            f'<li class="{"warn" if c["hit"] else "mut"}">{_esc(c["name"])}：'
            f'{"命中" if c["hit"] else "未命中"} —— {_esc(c["detail"])}</li>'
            for c in g.get("checks") or [])

        def _orow(r: dict) -> str:
            """挂单池的一行（10 列）：标的 / 题材·阶段 / 量能 / 买区 / 挂单价 / 止损 / 止盈 /
            止损距离 / 目标权重 / 来源·舆情。

            ★ 2026-10-26 用户要求「展示完整信息」：题材阶段、建议买入区间、舆情来源
              都要能直接看到，而不是只有题材名和价位。
            """
            _v = r.get("vol_ratio")
            _vtxt = f"{float(_v):.2f}x" if isinstance(_v, (int, float)) else "—"
            _nh = int(r.get("theme_hits") or 1)
            # ★ 多题材命中：把**具体是哪几个题材**列出来（2026-10-26 用户要求），
            #   只打 ×N 标记信息不够 —— 得知道另一条主线是什么，才能判断是否真共振。
            _tall = [str(x) for x in (r.get("themes_all") or [])]
            _others = [x for x in _tall if x != str(r.get("theme"))]
            _badge = (f' <span class="ok">×{_nh} 题材</span>' if _nh >= 2 else '')
            _extra = (f'<div class="ok" style="font-size:11px">同时属：'
                      f'{_esc("、".join(_others))}</div>' if _others else '')
            _stage = _esc(r.get("stage_cn") or "—")
            _src = str(r.get("theme_source") or "")
            _nc, _ns = int(r.get("news_count") or 0), int(r.get("news_strong") or 0)
            if "消息" in _src:
                _src_txt = f'{_esc(_src)}<br>{_nc} 条/强 {_ns}'
            else:
                _src_txt = _esc(_src or "—")
            _zone = f'{_esc(r.get("buy_low"))}~{_esc(r.get("buy_high"))}'
            return (f'<tr><td>{_esc(r["name"])}<br>'
                    f'<span class="mut">{_esc(r["ts_code"])}</span></td>'
                    f'<td>{_esc(r["theme"])}{_badge}'
                    f'<div class="mut" style="font-size:11px">{_stage}</div>{_extra}</td>'
                    f'<td class="mut">{_vtxt}</td>'
                    f'<td>{_zone}</td>'
                    f'<td class="ok">{_esc(r["buy_high"])}</td>'
                    f'<td class="bad">{_esc(r["stop_loss"])}</td>'
                    f'<td class="ok">{_esc(r["take_profit_1"])}</td>'
                    f'<td>{_esc(r["risk_pct"])}%</td>'
                    f'<td>{_esc(r["w_target_pct"])}%</td>'
                    f'<td class="mut" style="font-size:11px">{_src_txt}</td></tr>')

        orows = "".join(_orow(r) for r in ao["rows"]) or \
            ('<tr><td colspan="8" class="mut">空 —— 低吸路径本日无候选。'
             '「强势股（含涨停身位）」不在回测宇宙内，故不进挂单池（见上表可下单清单）。'
             '</td></tr>')
        cap_note = (f'清单 {b["n_candidates"]} 只 → 按止损距离升序截断至 '
                    f'<b>{b["keep_n"]}</b> 只（超并发上限放弃 {b["drop_n"]} 只）；'
                    f'目标权重合计 <b>{b["keep_target_w_pct"]}%</b> / 上限 '
                    f'<b>{b["cap_pct"]:.0f}%</b>。'
                    + ('' if b.get("capital_considered")
                       else ' 当前为<b>不考虑本金</b>口径（--capital 0）：只给价位与'
                            '目标权重，不输出股数与金额。'))
        ahtml = f"""<h2>四、挂单池与仓位（回测定稿口径）</h2>
<div class="note">环境档位 <b>{_esc(tier_cn)}</b>，最多并发 <b>{_esc(g.get("max_pos"))}</b> 笔、
总仓位上限 <b>{_esc(g.get("cap_pct"))}%</b>；每题材挂 <b>{_esc(act.get("per_theme"))}</b> 只、
候选宇宙 = <b>低吸路径</b>（与回测 <code>build_plans</code> 的 <code>ok</code> 池对齐）。
<b>组内排序 = 量能优先（当日额/前 5 日均额，越大越先）、量能相同再看组内位次</b>
（位次由 selector 低波动+贴近均线给出）；<b>全池排序 = 止损距离升序</b>
（＝同样的 1% 账户风险能放下更大仓位，是<b>资金效率</b>排序，不是收益预测）。
环境档位判据：<ul>{checks}</ul>
当日梯队总览来源：<code>{_esc(act.get("ladder_today_source") or "—")}</code>
（上一期 <code>{_esc(act.get("ladder_prev_date") or "—")}</code>）。
{_esc(cap_note)}</div>
<table><thead><tr><th>标的</th><th>题材 · 阶段</th><th>量能</th><th>买区</th>
<th>挂单价</th><th>止损</th><th>止盈</th><th>止损距离</th><th>目标权重</th>
<th>来源 · 舆情</th></tr></thead>
<tbody>{orows}</tbody></table>"""
        # ★ 同题材落选说明（2026-10-25，用户实测疑问驱动）
        #   "ABCD 4/4 的广联达为什么不在挂单池？" —— 根因是「每题材 1 只 + selector 组内位次」
        #   （selector = 低波动 vol20 + 贴近均线 bias20，**纯量价、不看基本面**），
        #   与硬条件 ABCD 完全无关。原先只给结果不给原因，读起来像遗漏 ⇒ 显式列出。
        _dgrp = [d for d in (ao.get("dropped") or [])
                 if "同题材" in str(d.get("drop_reason") or "")]
        if _dgrp:
            _drows = "".join(
                f'<tr><td>{_esc(d.get("name"))}<br>'
                f'<span class="mut">{_esc(d.get("ts_code"))}</span></td>'
                f'<td>{_esc(d.get("theme"))}</td>'
                f'<td>{_esc(d.get("last_close"))}</td>'
                f'<td class="mut">{_esc(d.get("drop_reason"))}</td></tr>'
                for d in _dgrp[:12])
            ahtml += (
                f'<h3 style="margin-top:24px">同题材落选说明（{len(_dgrp)} 只）</h3>'
                f'<div class="note">挂单池按「每题材 1 只」取 <b>selector 组内位次第 1</b>'
                f'（selector = 低波动 <code>vol20</code> + 贴近均线 <code>bias20</code>，'
                f'<b>纯量价、不看基本面</b>）。同题材的其它票<b>即使价位更优、'
                f'ABCD 硬条件更好，也不会进池</b> —— 这是与回测对齐的定稿口径，'
                f'不是遗漏。它们仍在「一、可下单清单」中，可自行判断。</div>'
                f'<table><thead><tr><th>标的</th><th>题材</th><th>现价</th>'
                f'<th>落选原因</th></tr></thead><tbody>{_drows}</tbody></table>')
    elif act.get("error"):
        ahtml = (f'<h2>四、挂单池与仓位</h2><div class="note">计算失败：'
                 f'{_esc(act["error"])}（推荐清单不受影响）</div>')

    stnotes = "".join(f'<li>{_esc(c)}</li>' for c in CAVEATS)
    src_note = ""
    if not overlay:
        src_note = ('<div class="note">本次<b>未使用</b>实时叠加层：行情侧为官方日频数据'
                    '（收盘后发布）。若在盘中运行，同一命令会改用实时行情合成当日 bar。'
                    '</div>')
    else:
        src_note = (f'<div class="note">本次使用<b>实时叠加层</b>：日频四源（daily / '
                    f'limit_list_d / kpl_list / ths_daily）盘中不发布，故用腾讯实时行情'
                    f'（快照 {_esc(rt.get("n_quotes"))} 只，行情时间 '
                    f'{_esc(rt.get("quote_ts") or "—")}）合成「当日未完成 bar」。'
                    f'<b>只做兜底</b>：官方当日数据一旦发布即自动退回官方口径。</div>')
    tsf = rt.get("intercepted") or {}
    inter = ("、".join(f"{k}×{v}" for k, v in sorted(tsf.items())) or "无")

    # ★ 2026-11-04（方案 B）：盘前重算版提示必须进 HTML（推送里已有，HTML 不能缺席，
    #   否则同一交付件两形态给出的"以哪版为准"不一致）。
    _ppm = pick.get("theme_pick_preopen") or {}
    if _ppm.get("authoritative"):
        _ppn = (str(_ppm.get("path") or "").replace("\\", "/").rsplit("/", 1) or [""])[-1]
        _fvn = (str(_ppm.get("first_version") or "").replace("\\", "/").rsplit("/", 1) or [""])[-1]
        src_note += (f'<div class="note"><b>⚠ 本次为盘前重算版</b>（含今日早间舆情）：'
                     f'口径产物另存 <code>{_esc(_ppn)}</code>，<b>执行以本版为准</b>；'
                     f'同信号日首版 <code>{_esc(_fvn)}</code> 按「跨日不覆写」保留。'
                     f'两份名单不一致属正常（消息更新后重算）。</div>')

    # ★ 盘中全景面板（2026-10-23）：外盘 + 盘中近似题材梯队 + LLM 兜底/交叉验证
    aux_html = _aux_panel(pick, overlay)

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>统一选股推荐 · {_esc(pick['as_of'])}</title>
<style>{CSS}</style></head>
<body><div class="wrap">
{fresh_bar}
<h1>统一选股推荐（每次运行 = 最新舆情 + 最新数据）</h1>
<div class="sub">基准日 <b>{_esc(pick['as_of'])}</b> ·
生成于 {_esc(pick.get('generated_at'))} ·
时点 <b>{_esc(rg['moment_cn'])}</b> ·
数据模式 <b>{'实时叠加' if overlay else '官方收盘'}</b></div>

<div class="grid">{cards}</div>
{src_note}
<div class="note">题材发现 = 涨停梯队（<code>{_esc(tm.get('ladder_date') or '—')}</code>，
落后 {_esc(tm.get('ladder_stale_days'))} 天·自然日） ∪ 最新舆情
（<code>{_esc(tm.get('news_date') or '—')}</code>，落后 {_esc(tm.get('news_stale_days'))} 天；
读入 {_esc(tm.get('news_rows'))} 行，政策正面 {_esc(tm.get('news_policy_positive'))} 条，
命中题材 {_esc(tm.get('news_matched_rows'))} 行）。<b>消息定方向，量价定个股</b>——
个股层不掺任何消息打分。叠加层本次拦截调用：{_esc(inter)}。</div>

<h2>一、可下单候选（⚠ 候选池，<b>不是买入清单</b>）</h2>
<div class="note bad" style="border-left:3px solid #dc2626">
<b>⚠ 这一节不是买入建议。</b>回测实测：每题材 1 只（挂单池）全窗口 +81.89% / 样本外 +15.91%，
而「每题材 3 只」（本清单口径）全窗口只有 +44.19% / 样本外 +5.23%（<b>−37.7pp</b>）。
同题材多买等于同一波行情押 3 倍。<b>执行请只看顶部「今日推荐」。</b>
<br>本清单保留的原因：它是挂单池的来源，用于核对「为什么选了这只、没选那只」。
</div>
<details><summary style="cursor:pointer;color:#8ab4f8;font-size:13px">
展开候选清单（{len(buy)} 只 · 仅供核对，不建议照单全买）</summary>
{bbody}
</details>
<div class="note">清单顺序 = <b>止损距离升序</b>（同样 1% 账户风险能放下更大仓位），
<b>不是</b>收益预测。「止损距离」即买入价到止损位的比例；越小代表同样风险预算能放的仓位越大。
盈亏比（rr）仅作展示 —— 挂单口径回测实测胜率随 rr 单调下降，故不作筛选键。</div>
{unote}

<h2>二、题材清单（阶段判定与来源）</h2>
<table><thead><tr><th>题材</th><th>来源</th><th>确认路径</th><th>阶段</th>
<th>可买</th><th>涨停家数</th><th>最高板</th><th>量比(5v20)</th>
<th>同花顺指数</th><th>舆情</th></tr></thead><tbody>{tbody}</tbody></table>

<h2>三、观望 / 不符合阶段（不推荐买入）</h2>
<table><thead><tr><th>题材</th><th>阶段</th><th>标的</th><th>原因</th></tr></thead>
<tbody>{wbody}</tbody></table>

{ahtml}

{aux_html}

<h2>五、已知局限</h2>
<ul>{stnotes}</ul>

<div class="foot">本报告由 quant-dragon 统一入口 <code>engine.pick</code> 自动生成 ·
数据源：tushare（官方日频）+ 腾讯行情 <code>qt.gtimg.cn</code>（盘中叠加） ·
<b>不构成投资建议</b></div>
</div></body></html>
"""



def latest_html_name(moment: str | None) -> str:
    """按运行时刻返回最新页文件名。

    - preopen：`pick-latest.html` = 当日执行权威版；
    - intraday/auction/closing：`pick-intraday-latest.html`，不覆盖权威版；
    - closed/其他：`pick-close-latest.html`（收盘复核版）。
    """
    m = str(moment or "")
    if m == "preopen":
        return "pick-latest.html"
    if m in ("auction", "intraday", "closing"):
        return "pick-intraday-latest.html"
    return "pick-close-latest.html"


def _write(pick: dict, print_only: bool = False,
           per_theme: int = 1, strict_universe: bool = True,
           moment: str | None = None, overlay: bool = False) -> dict:
    """落盘：报告 + 结构化 JSON（固定名 + 时间戳名）+ 既有口径产物。

    ★ 2026-11-03：`per_theme` / `strict_universe` 必须显式传入。
      此前 `_params` 直接引用 `run()` 里的局部变量 —— `_write` 是独立函数，
      根本看不到它们 ⇒ 每次写 `theme_pick` 都抛 NameError，被下面的
      `except Exception` 吞成一行 stderr 警告（2026-11-02 审计加 params 时埋的）。
      表现是"报告正常、口径产物悄悄不更新"，端到端实跑才发现。
    """
    stamp = datetime.now(SHANGHAI).strftime("%H%M")
    # ★★ 2026-11-04（方案 B，用户口径）：**盘前重算另存 `_preopen` 版**，并先打标记。
    #   背景：盘前 `as_of = T-1`，而 `theme_pick_<T-1>.json` 已在 T-1 晚间生成 ⇒
    #   跨日冻结必然拒绝覆写，「今早推送的名单」进不了口径产物。
    #   实测 11-04：昨晚 20:15 出 4 只，今早 08:23 合并 11-04 早间舆情（新闻 4468→6152）后
    #   题材池换掉 4 个、名单变 6 只且零重叠，而冻结档仍是昨晚 4 只 ⇒ 两形态不同源。
    #   做法：首版（不可变）+ 盘前版（同日可覆盖、标注 authoritative）+ 报告顶部提示。
    _as_of_s = str(pick.get("as_of") or "")
    _today_s = datetime.now(SHANGHAI).strftime("%Y%m%d")
    _is_preopen = str(moment or "").startswith("preopen")
    _preopen_path = None
    if _is_preopen and _as_of_s and _as_of_s < _today_s:
        _preopen_path = REPORT_DIR / f"theme_pick_{_as_of_s}_preopen.json"
        pick["theme_pick_preopen"] = {
            "path": str(_preopen_path), "authoritative": True,
            "first_version": str(REPORT_DIR / f"theme_pick_{_as_of_s}.json"),
            "note": "盘前重算版（含今日早间舆情）⇒ 执行以本版为准；同信号日首版保留不覆写"}
        try:
            from datahub.freeze import frozen_write_json as _fwj
            _fwj(_preopen_path, pick.get("result") or {}, label="theme_pick_preopen",
                 artifact_date=_as_of_s, force=True, indent=2,
                 extra={"params": {"per_theme": per_theme,
                                   "strict_universe": bool(strict_universe),
                                   "moment": moment, "overlay": bool(overlay)},
                        "authoritative": "preopen",
                        "supersedes_first_version": f"theme_pick_{_as_of_s}.json"})
            print(f"[pick] ↻ 盘前重算另存：{_preopen_path.name}"
                  f"（首版 theme_pick_{_as_of_s}.json 保留不覆写）⇒ 执行以 _preopen 版为准",
                  file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f"[pick] ⚠ 盘前版另存失败（{type(e).__name__}: {str(e)[:60]}）"
                  f"—— 推送可用，但口径产物仍为首版", file=sys.stderr)
            pick.pop("theme_pick_preopen", None)

    pick["artifact_role"] = ("preopen" if str(moment or "") == "preopen"
                             else ("intraday" if str(moment or "") in
                                   ("auction", "intraday", "closing") else "closed"))
    html = render(pick)
    paths = {
        "html": REPORT_DIR / f"pick-{pick['as_of']}.html",
        "html_latest": REPORT_DIR / latest_html_name(moment),
        "json": LIVE_DIR / f"pick_{pick['as_of']}_{stamp}.json",
        # ★ 同时产出**既有口径产物** `theme_pick_<as_of>.json`：下游
        #   `build_playbook` / `settle_playbook` / `snapshot_members` / `smoke`
        #   读的就是它。不另起一套格式 —— 否则「统一入口」会变成第三种口径。
        "theme_pick_json": REPORT_DIR / f"theme_pick_{pick['as_of']}.json",
    }
    if print_only:
        return {"written": False, "paths": {k: str(v) for k, v in paths.items()}}
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    # ★ 这几个产物是「本次运行的结论」，语义就是**永远代表最新一次** ⇒ 直接覆写。
    #   用户 2026-10-13 已明确取消「已封存件不许改写」的门禁；留档靠时间戳 JSON。
    paths["html"].write_text(html, encoding="utf-8")
    paths["html_latest"].write_text(html, encoding="utf-8")

    # ★ 2026-11-09：统一「回测 = 推送」口径（口径 A）：
    #   次日开盘价买入 → 持有 SHORT_HOLD_DAYS 个交易日 → 开盘卖出
    #   → 保护性止损 −8% → 不设止盈。
    #   口径 B（买区挂单 / ATR 止盈止损）从产物移除，避免与推送说法冲突。
    _br = (pick.get("result") or {}).get("buy_recommendations") or []
    _ord = ((pick.get("action") or {}).get("orders") or {}).get("rows") or []
    try:
        from config.strategy import EXEC_STOP_PCT as _EXEC_STOP, SHORT_HOLD_DAYS as _HD
    except ImportError:
        _HD = 3
        _EXEC_STOP = 0.0
    for _it in list(_br) + list(_ord):
        _close = _it.get("last_close")
        _it["entry"] = "next_open"
        _it["hold_days"] = _HD
        _it["stop_pct"] = -_EXEC_STOP
        _it["stop_price"] = (round(float(_close) * (1 - _EXEC_STOP / 100), 2)
                             if _close and _EXEC_STOP > 0 else None)
        _it["take_profit"] = None
        # 注：保留 buy_low/buy_high/stop_loss/take_profit_1 供 build_playbook
        #     与 panorama 内部计算；展示层一律读 entry/hold_days/stop_price。
    if _ord:
        _keep = {str(x.get("ts_code")) for x in _ord}
        _filtered = [x for x in _br if str(x.get("ts_code")) in _keep]
        pick["result"]["buy_recommendations"] = _filtered
    # ★ 2026-11-16：funnel 在 theme_pick 里先算（3 条），engine.pick 又按执行
    #   清单截到 1 条；不回来同步会让报告同时出现“可下单 3 / 执行 1”。
    _fn = pick["result"].get("funnel")
    if isinstance(_fn, dict):
        _fn["buy_recommendations"] = len(pick["result"].get("buy_recommendations") or [])
        _fn["execution_orders"] = len(_ord)
        _fn["candidates_pre_execution"] = len(_br)

    paths["json"].write_text(json.dumps(pick, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    # ★ 2026-11-03：**当日首次推送**留一份不可变凭证（`pick_intent_<as_of>.json`）。
    #   动机：跨日不得覆写（见下）会造成「推送=新算、theme_pick=旧档」，
    #   事后无法确认"用户当时看到的是哪一版"。`pick_<as_of>_<HHMM>.json` 存了全量，
    #   但一天可能有十几个文件；这里只留**第一份**，作为当日口径的锚，不覆盖。
    try:
        _intent = LIVE_DIR / f"pick_intent_{pick['as_of']}.json"
        if _intent.exists():
            print(f"[pick] 当日推送凭证已存在（{_intent.name}），保留首次不覆盖",
                  file=sys.stderr)
        else:
            _intent.write_text(json.dumps(pick, ensure_ascii=False, indent=2),
                               encoding="utf-8")
    except OSError as e:
        print(f"[pick] 推送凭证写失败（{type(e).__name__}），不影响本次结果",
              file=sys.stderr)
    try:
        from datahub.freeze import REFUSED_STATUSES, frozen_write_json
        # ★★ 2026-10-30（用户明确口径）：**跨日不得改写已交付的推荐**。
        #   用户按当日名单真实下单，事后重算会把他当时的决策依据改掉，复盘即失真。
        #   ⇒ 只有 `as_of == 今天`（同日重算）才 force；`as_of < 今天`（盘前跑 T-1）走冻结保护。
        #   ⚠ 与 2026-10-24「重算优先」的关系：那条针对的是**同一天内**多次重算（数据在变），
        #     不适用于跨日覆写历史档。
        _as_of_s = str(pick.get("as_of") or "")
        _today_s = datetime.now().strftime("%Y%m%d")
        _allow_force = allow_force_for(_as_of_s, _today_s)
        # ★ 2026-11-02 审计 B2：把"用哪套开关算的"写进 sidecar。
        #   此前 79 处冻结写入 **0 处**记录 params ⇒ 只能证明"内容没变"，
        #   无法回答"这份产物是哪套口径算出来的"（README Round 9 的"三套配置"教训）。
        from quant.screen import levels as _LV
        _params = {
            "stop_atr_mult": _LV.STOP_ATR_MULT,
            "max_risk_pct": _LV.MAX_RISK_PCT,
            "min_reward_pct": _LV.MIN_REWARD_PCT,
            "per_theme": per_theme,
            "max_themes_per_pick": MAX_THEMES_PER_PICK,
            "strict_universe": bool(strict_universe),
            "moment": moment,
            "overlay": bool(overlay),
        }
        _st, _det = frozen_write_json(paths["theme_pick_json"],
                                      pick.get("result") or {},
                                      label="theme_pick", artifact_date=pick["as_of"],
                                      force=_allow_force, indent=2,
                                      extra={"params": _params})
        if _st in REFUSED_STATUSES:
            print(f"[pick] ⛔ theme_pick_{pick['as_of']}.json 已存在且为历史日（as_of<Today）"
                  f"⇒ 保留原档不覆写（用户 2026-10-30 口径：按当时实际推荐，不重算）",
                  file=sys.stderr)
        elif str(_st) in ("overwritten", "forced") and _as_of_s >= _today_s:
            # 同日重算（as_of == 今天）：数据仍在变，允许覆写并说明（用户 2026-10-24 口径）。
            print(f"[pick] ↻ 同日重算：as_of={pick['as_of']}，"
                  f"已覆写 theme_pick_{pick['as_of']}.json；历史原文见 data/live/pick_*.json",
                  file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[pick] ⚠ 口径产物 theme_pick 写入失败（{type(e).__name__}: "
              f"{str(e)[:80]}）—— 报告不受影响", file=sys.stderr)
    return {"written": True, "paths": {k: str(v) for k, v in paths.items()}}


def main() -> int:
    """CLI：统一选股入口（线上唯一出口）。

    时点自动判定：非交易日/盘前 → 最近完成交易日 + 官方数据；
    09:15–16:30 → 今日 + 实时合成 bar；16:30 后 → 今日 + 官方数据。
    ★ stdout 只输出推送正文（表格本体），诊断信息全部走 stderr。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None,
                    help="基准日 YYYYMMDD；不传则自动判定（盘中=今日，收盘/非交易日=最近完成交易日）")
    ap.add_argument("--ladder-top", type=int, default=5, help="梯队题材最多取几个")
    ap.add_argument("--news-top", type=int, default=5, help="消息题材最多取几个")
    ap.add_argument("--top", type=int, default=3, help="每题材最多几只候选")
    ap.add_argument("--no-overlay", action="store_true",
                    help="关闭实时叠加层（只用官方日频数据；盘中会得不到当日数据）")
    ap.add_argument("--print-only", action="store_true", help="只打印，不落盘")
    ap.add_argument("--capital", type=float, default=0.0,
                    help="账户本金（元）。★ 默认 0 = **不考虑本金**：只给价位与目标权重，"
                         "不输出股数金额。传 100000 则给出股数与金额。")
    ap.add_argument("--per-theme", type=int, default=None,
                    help="每题材进挂单池几只。★ 不传则用 build_playbook 的 "
                         "DEFAULT_PLAN_PER_THEME（2026-10-26 起 = 2），"
                         "**保证线上与 build_playbook 同源** —— 两处各自写默认值是"
                         "「口径漂移」的经典来源（本处曾写死 1，把常量改成 2 也不生效）。")
    ap.add_argument("--no-fetch-news", action="store_true",
                    help="关闭「当日舆情缺失时自动补抓」。默认**开启** —— 定时任务 09:00 跑的是"
                         "基准日（= 昨天），当天的舆情从未被抓过，不补抓会让盘中推荐用上一期舆情"
                         "（2026-10-14 实测踩坑）。")
    ap.add_argument("--no-refresh-news", action="store_true",
                    help="关闭「当日舆情已存在时的**增量刷新**」。默认**开启** —— 原实现只要当日"
                         "文件存在就直接返回（mode=already），盘中重跑永不刷新 ⇒ 同一天多轮跑的是"
                         "第一次抓到的同一份舆情（2026-10-16 实测：三轮 news_matched_rows 全 0）。"
                         "刷新走 pipeline 的「同日追加去重、跨日拒绝」，只增加新 dedup_key。")
    ap.add_argument("--no-strict-backtest-universe", action="store_true",
                    help="关闭「只推荐回测覆盖过的分支」。默认**开启** —— 挂单层 "
                         "`build_playbook.py` 的 `include_strong=False` 本来就把「强势股(含涨停身位)」"
                         "整条剔除，若展示层仍把它标成「可下单」，就是在推荐系统不会下、"
                         "也从未被回测采样的单。开启后这些条目**移入观望**（不丢失，看得到）。")
    ap.add_argument("--no-llm-judge", action="store_true",
                    help="★ 关闭 LLM 兜底（默认**开启**）。关键词匹配不到的政策消息，默认用 LLM "
                         "判断利好哪个概念板块；结果只作发现/展示层（未回测、不进选股闸门），"
                         "落 `theme_meta.llm_discovered`。需配置 LLM_API_KEY（或 ~/.llm_api_key），"
                         "未配置则自动降级跳过。")
    args = ap.parse_args()

    pick = run(as_of=args.date, overlay=not args.no_overlay,
               ladder_top=args.ladder_top, news_top=args.news_top,
               top=args.top, with_intraday=False,
               capital=args.capital, per_theme=args.per_theme,
               fetch_news=not args.no_fetch_news,
               refresh_news=not args.no_refresh_news,
               strict_universe=not args.no_strict_backtest_universe,
               llm_judge=not args.no_llm_judge)
    print(brief(pick), file=sys.stderr)
    # ★ 推送表格走 **stdout**（与诊断信息分离）⇒ 定时任务可「原样粘贴」。
    #   ★ 铁律：**stdout 必须只有表格本体**，任何诊断行/路径行/空行都不得混入
    #     —— 否则定时任务粘贴时会把诊断噪音一起推给用户（2026-10-13 实测踩坑）。
    print(md_tables(pick), file=sys.stdout)
    paths = _write(pick, print_only=args.print_only,
                   per_theme=(pick.get("action") or {}).get("per_theme") or args.per_theme,
                   strict_universe=not args.no_strict_backtest_universe,
                   moment=pick.get("moment"), overlay=bool(pick.get("overlay")))
    if paths["written"]:
        print(f"[pick] → {paths['paths']['html']}", file=sys.stderr)
        print(f"[pick] → {paths['paths']['html_latest']}", file=sys.stderr)
        print(f"[pick] → {paths['paths']['json']}", file=sys.stderr)
    else:
        print("[pick] --print-only：未落盘", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
