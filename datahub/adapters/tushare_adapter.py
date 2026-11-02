# -*- coding: utf-8 -*-
"""Tushare Pro 适配器 —— 政策新闻 + 涨停梯队主力数据源。

实测结论（2026-09-30）
---------------------
可用：
  cctv_news   新闻联播文字稿，每日 22:30 更新，9/29 返回 17 条（含"居民购房贷款贴息"）
  major_news  长篇通讯，每 2 小时，单次 800 条触顶
  limit_list_d 涨跌停，含 limit_times(连板数)/up_stat(N/M板)/first_time/open_times/float_mv
  kpl_list    开盘啦，含 theme(题材标签) + lu_desc(涨停原因) + status(连板状态)
  ths_hot     同花顺热榜
  stock_st    ST 名单（用于剔除）
  trade_cal   交易日历（**基准日必须用它确认，不要用 get_last_trade_date**）
不可用：
  无（2026-09-30 复核修正了上一轮的误判）
  ⚠️ news 快讯：**实为可用**！它是「滚动快讯」接口 —— 不传日期时返回最近约
     18 小时的 1500 条快讯（含 content 正文）；但按单日精确 start_date/end_date
     查询会返回 0 条（该接口只保留滚动窗口,不支持历史回溯）。
     因此正确用法：`pro.news()` 只取实时窗口，历史归档须每日定时抓取入库。
  ⚠️ pandas 在该接口返回的 content 可能为 None，需过滤。
"""
from __future__ import annotations

import datetime
import hashlib
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from .base import BaseAdapter, ChannelStatus, Record


def _stable_id(prefix: str, *parts: str) -> str:
    """跨进程稳定的 id —— 内置 hash() 每进程随机化，不能用于去重。"""
    payload = "|".join(str(p) for p in parts)
    return f"{prefix}_{hashlib.sha1(payload.encode('utf-8')).hexdigest()[:20]}"


#: 交易日历查询窗口的**回溯天数**（不是起始年份！）。
#  ★ 2026-10-06 审计修复：此处原为写死的 `start_date="20260101"`。
#    固定起点 + `end_date=today` + 取 `[-1]` ⇒ 跨年后返回集仍止于上一年末，
#    于是**每天都「成功」解析出一个固定的旧日期、全程不报错**（比返空更隐蔽）。
#    90 天足以跨过最长假期（春节/国庆 ≈ 8~9 天）+ 周末。
_CAL_LOOKBACK_DAYS = 90

#: 解析结果允许「距参照日最多多少天」—— 超出即视为窗口口径错误（见 `_assert_window`）。
_CAL_MAX_STALE_DAYS = 15

#: 体检探针用的**固定样本交易日**（2026-09-29，已结算）。
#  ★ 刻意**不**随当天移动：数据探针要验证的是「通道还能不能返回数据」，
#    若改用「最近一天」会在节假日/未结算时产生**误报**（探针变噪声）。
#    但必须**集中成一处**并显式声明 —— 否则散落的日期字面量会被误当成「业务窗口」。
PROBE_TRADE_DATE = "20260929"


def _cal_window(date: str, lookback_days: int = _CAL_LOOKBACK_DAYS) -> tuple[str, str]:
    """返回交易日历查询窗口 `(start_date, end_date)` —— 起点**随日期移动**。

    ★ 跨年不是特例：窗口由 `date` 反推，任何年份都只是「向前 90 天」。
      `date` 不可解析时退化为「当年 1 月 1 日」（保持旧行为，但会立刻被
      `_assert_window` 抓到 —— 不会静默）。
    """
    try:
        d = datetime.datetime.strptime(str(date), "%Y%m%d").date()
    except ValueError:
        return f"{str(date)[:4]}0101", str(date)
    return (d - datetime.timedelta(days=lookback_days)).strftime("%Y%m%d"), str(date)


def _assert_window(d: str, ref: str, allow_equal: bool = False,
                   max_stale_days: int = _CAL_MAX_STALE_DAYS) -> str:
    """输出级断言：解析出的交易日必须**贴近**参照日，否则显式失败。

    防的正是「窗口起点写死年份」那一族 bug —— 把「**静默返回旧日期**」
    变成「**立刻抛错**」。上界：`d` 不得晚于（或等于）`ref`；
    下界：`d` 距 `ref` 不得超过 `max_stale_days` 天。
    """
    try:
        dd = datetime.datetime.strptime(str(d), "%Y%m%d").date()
        rr = datetime.datetime.strptime(str(ref), "%Y%m%d").date()
    except ValueError:
        return d
    not_before = (dd > rr) if allow_equal else (dd >= rr)
    if not_before:
        raise ValueError(
            f"[trade_cal] 解析出的交易日 {d} 不早于参照日 {ref}（口径错误）")
    lag = (rr - dd).days
    if lag > max_stale_days:
        raise ValueError(
            f"[trade_cal] 解析出的交易日 {d} 距参照日 {ref} 已达 {lag} 天"
            f"（> {max_stale_days}）—— 交易日历窗口起点很可能写死了年份")
    return d


class TushareAdapter(BaseAdapter):
    """Tushare Pro 通道 —— 主链路唯一的数据源（情绪/题材标签/涨停梯队/交易日历）。

    与 MCP 通道的区别：它是**同步可调用**的，`probe()` 报的是本次真实调用结果，
    而不是声明式状态。因此本通道体检失败必须当故障处理（MCP 通道则只作参考）。
    """

    name = "tushare"

    def __init__(self):
        """只记占位，真正的 pro 在首次访问 `pro` 属性时才建立（延迟联网）。"""
        self._pro = None

    @property
    def pro(self):
        """★ 必须走 datahub.rate_limit.get_pro()。

        直接 `ts.pro_api()` 会**绕开限流器**（令牌桶 / 指数退避重试 / 缓存），
        而 engine/daily_run.py 这条主链路正是走本适配器的：
        前台跑 theme_pick、后台跑 daily_run 时极易撞上「频率超限(500次/分钟)」。
        """
        if self._pro is None:
            from datahub.rate_limit import get_pro
            self._pro = get_pro()
        return self._pro

    # ---------------- 体检 ----------------
    def probe(self) -> list[ChannelStatus]:
        """逐接口体检 6 项能力：政策新闻 / 宏观通讯 / 涨停梯队 / 题材标签 / 交易日历 / 快讯。

        ★ 每项**独立 try**：某一接口无权限或超时，只让该项显示 FAIL，其余照常报；
          整体永不抛异常 —— 体检工具本身不能成为故障源。
        ★ 样本日 `PROBE_TRADE_DATE` 是**固定历史日**，好处是结果可复现、不随盘后发布
          时点抖动；坏处是「接口当天挂了」也可能显示 OK（数据是老的）。
          判当天是否真的有数据要看 `check_freshness.py`，不是这里。
        """
        out: list[ChannelStatus] = []

        # 1. 政策新闻：新闻联播
        def _cctv():
            """新闻联播文字稿（22:30 更新）—— 政策方向的最上游文本。"""
            return self.pro.cctv_news(date=PROBE_TRADE_DATE)
        try:
            df, ms = self._timed(_cctv)
            out.append(ChannelStatus(
                self.name, "policy_news", len(df) > 0, ms, len(df),
                note=f"cctv_news 新闻联播文字稿（22:30更新；样本日 {PROBE_TRADE_DATE}）",
            ))
        except Exception as e:  # noqa: BLE001
            out.append(ChannelStatus(self.name, "policy_news", False, 0, 0, str(e)[:200]))

        # 2. 宏观长篇通讯
        def _major():
            """长篇通讯（每 2 小时一批、800 条触顶）—— 注意用**带时分秒**的时间串。"""
            _pd = f"{PROBE_TRADE_DATE[:4]}-{PROBE_TRADE_DATE[4:6]}-{PROBE_TRADE_DATE[6:]}"
            return self.pro.major_news(start_date=f"{_pd} 00:00:00",
                                       end_date=f"{_pd} 23:59:59")
        try:
            df, ms = self._timed(_major)
            out.append(ChannelStatus(
                self.name, "major_news", len(df) > 0, ms, len(df),
                note="major_news 长篇通讯（每2小时，800条触顶）",
            ))
        except Exception as e:  # noqa: BLE001
            out.append(ChannelStatus(self.name, "major_news", False, 0, 0, str(e)[:200]))

        # 3. 涨停梯队（龙头战法核心）
        def _limit():
            """涨停梯队（龙头战法核心输入），含连板数/封板时间/流通市值。"""
            return self.pro.limit_list_d(trade_date=PROBE_TRADE_DATE, limit_type="U")
        try:
            df, ms = self._timed(_limit)
            out.append(ChannelStatus(
                self.name, "limit_up_ladder", len(df) > 0, ms, len(df),
                note="limit_list_d 含 limit_times/up_stat/first_time/open_times/float_mv",
            ))
        except Exception as e:  # noqa: BLE001
            out.append(ChannelStatus(self.name, "limit_up_ladder", False, 0, 0, str(e)[:200]))

        # 4. 开盘啦题材标签
        def _kpl():
            """开盘啦题材标签 + 涨停原因（题材发现的另一条腿）。"""
            return self.pro.kpl_list(trade_date=PROBE_TRADE_DATE, tag="涨停")
        try:
            df, ms = self._timed(_kpl)
            out.append(ChannelStatus(
                self.name, "theme_tags", len(df) > 0, ms, len(df),
                note="kpl_list 含 theme 题材标签 + lu_desc 涨停原因",
            ))
        except Exception as e:  # noqa: BLE001
            out.append(ChannelStatus(self.name, "theme_tags", False, 0, 0, str(e)[:200]))

        # 5. 交易日历（基准日校验，必须项）
        # ★ 探针窗口同样**随当天移动**（不得写死年份），见 `_cal_window`。
        def _cal():
            """交易日历（基准日必须靠它确认；探针窗口随当天移动，不写死年份）。"""
            _s, _e = _cal_window(datetime.now().strftime("%Y%m%d"))
            return self.pro.trade_cal(exchange="SSE", start_date=_s, end_date=_e)
        try:
            df, ms = self._timed(_cal)
            out.append(ChannelStatus(
                self.name, "trade_cal", len(df) > 0, ms, len(df),
                note="★ 基准日必须用 trade_cal 确认，勿信 get_last_trade_date",
            ))
        except Exception as e:  # noqa: BLE001
            out.append(ChannelStatus(self.name, "trade_cal", False, 0, 0, str(e)[:200]))

        # 6. 实时滚动快讯（★ 修订：可用，但只能取滚动窗口）
        def _news():
            """滚动快讯（只能取当前窗口，不能回补；回补历史要用 `major_news`）。"""
            return self.pro.news()
        try:
            df, ms = self._timed(_news)
            rng = ""
            if len(df) and "datetime" in df.columns:
                rng = f"{df['datetime'].min()} ~ {df['datetime'].max()}"
            out.append(ChannelStatus(
                self.name, "flash_news", len(df) > 0, ms, len(df),
                note=f"news 滚动快讯窗口 {rng}；★只支持实时窗口，单日精确查询返回空",
            ))
        except Exception as e:  # noqa: BLE001
            out.append(ChannelStatus(self.name, "flash_news", False, 0, 0, str(e)[:200]))

        return out

    # ---------------- 能力实现 ----------------
    def fetch_policy_news(self, trade_date: str | None = None, **kw) -> list[Record]:
        """政策新闻：新闻联播 + 长篇通讯。"""
        recs: list[Record] = []
        if trade_date:
            try:
                df = self.pro.cctv_news(date=trade_date)
                for _, r in df.iterrows():
                    text = f"{r.get('title','')} {str(r.get('content',''))[:200]}"
                    recs.append(Record(
                        title=str(r.get("title", "")),
                        content=str(r.get("content", ""))[:5000],
                        publish_ts=f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]} 19:00:00",
                        source=self.name, media="新闻联播", category="policy",
                        sentiment=self.classify_sentiment(text),
                        raw_id=_stable_id("cctv", trade_date, str(r.get("title", ""))),
                    ))
            except Exception as e:  # noqa: BLE001
                print(f"[tushare] cctv_news 失败: {e}", file=sys.stderr)

        try:
            df = self.pro.major_news(start_date=f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]} 00:00:00",
                                     end_date=f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]} 23:59:59") \
                if trade_date else self.pro.major_news()
            for _, r in df.iterrows():
                recs.append(Record(
                    title=str(r.get("title", "")),
                    content=str(r.get("title", "")),
                    publish_ts=str(r.get("pub_time", "")),
                    source=self.name, media=str(r.get("src", "长篇通讯")),
                    url=str(r.get("url", "")), category="policy",
                    sentiment=self.classify_sentiment(str(r.get("title", ""))),
                    raw_id=_stable_id("major", str(r.get("url", "")), str(r.get("title", ""))),
                ))
        except Exception as e:  # noqa: BLE001
            print(f"[tushare] major_news 失败: {e}", file=sys.stderr)

        return recs

    def fetch_flash_news(self, limit: int = 1500, **kw) -> list[Record]:
        """实时滚动快讯（★ 修订：本接口可用）。

        注意：只能取滚动窗口（约最近 18h / 1500 条），不支持历史回溯。
        必须靠每日定时抓取来归档。
        """
        try:
            df = self.pro.news()
        except Exception as e:  # noqa: BLE001
            print(f"[tushare] news 失败: {e}", file=sys.stderr)
            return []
        recs: list[Record] = []
        if not len(df):
            return recs
        df = df.head(limit)
        for _, r in df.iterrows():
            content = str(r.get("content") or "")
            title = str(r.get("title") or "").strip()
            if not title:
                # 快讯常无标题，取正文前 40 字作标题
                title = content[:40].replace("\n", " ")
            if not title:
                continue
            ts_str = str(r.get("datetime") or "")
            recs.append(Record(
                title=title,
                content=content[:5000],
                publish_ts=ts_str,
                source=self.name, media="Tushare快讯", category="flash",
                sentiment=self.classify_sentiment(f"{title} {content[:200]}"),
                raw_id=_stable_id("tsnews", ts_str, title),
            ))
        return recs

    def fetch_limit_up(self, trade_date: str) -> list[dict[str, Any]]:
        """涨停梯队原始数据（对接龙头战法引擎）。"""
        try:
            df = self.pro.limit_list_d(trade_date=trade_date, limit_type="U")
            return df.to_dict("records") if len(df) else []
        except Exception as e:  # noqa: BLE001
            print(f"[tushare] limit_list_d 失败: {e}", file=sys.stderr)
            return []

    def fetch_kpl(self, trade_date: str) -> list[dict[str, Any]]:
        """开盘啦题材标签（含 theme / lu_desc）。"""
        rows: list[dict[str, Any]] = []
        for tag in ("涨停", "炸板"):
            try:
                df = self.pro.kpl_list(trade_date=trade_date, tag=tag)
                if len(df):
                    rows.extend(df.to_dict("records"))
            except Exception as e:  # noqa: BLE001
                print(f"[tushare] kpl_list({tag}) 失败: {e}", file=sys.stderr)
        return rows

    def get_st_codes(self, trade_date: str) -> set[str]:
        """当日 ST 名单（用于剔除）。"""
        try:
            df = self.pro.stock_st(trade_date=trade_date)
            return {str(c) for c in df["ts_code"]} if len(df) else set()
        except Exception as e:  # noqa: BLE001
            print(f"[tushare] stock_st 失败: {e}", file=sys.stderr)
            return set()

    def resolve_base_date(self, today: str, *, now=None) -> str:
        """用 trade_cal 解析"最近完成交易日"。

        ★ 关键口径：绝不能用 PandaData get_last_trade_date（它返回"今天"）。
        这里共用 settings 的北京时间收盘边界；日历不可用时显式失败。

        ★ 窗口起点随日期移动（统一解析器，回溯 90 天）——
          不得写死年份：固定起点 + `end_date=today` + `[-1]` 会在跨年后
          **静默返回一个固定的旧日期**。解析结果再过 `_assert_window` 显式校验。
        """
        from config.settings import latest_trade_date
        completed = latest_trade_date(today, lookback_days=_CAL_LOOKBACK_DAYS,
                                      now=now, calendar_provider=self.pro)
        if completed is None:
            raise RuntimeError("交易日历不可用，无法确定最近已完成交易日")
        return _assert_window(completed, today, allow_equal=True)

    def prev_trade_date(self, date: str) -> str | None:
        """返回严格早于 date 的最近一个交易日（用于盘中数据未结算时回退）。"""
        try:
            start, end = _cal_window(date)
            df = self.pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
            opens = sorted(d for d in df[df["is_open"] == 1]["cal_date"].astype(str)
                           if d < date)
            if not opens:
                return None
            return _assert_window(opens[-1], date, allow_equal=False)
        except ValueError:
            raise
        except Exception:  # noqa: BLE001
            return None
