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


class TushareAdapter(BaseAdapter):
    name = "tushare"

    def __init__(self):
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
        out: list[ChannelStatus] = []

        # 1. 政策新闻：新闻联播
        def _cctv():
            return self.pro.cctv_news(date="20260929")
        try:
            df, ms = self._timed(_cctv)
            out.append(ChannelStatus(
                self.name, "policy_news", len(df) > 0, ms, len(df),
                note="cctv_news 新闻联播文字稿（22:30更新）",
            ))
        except Exception as e:  # noqa: BLE001
            out.append(ChannelStatus(self.name, "policy_news", False, 0, 0, str(e)[:200]))

        # 2. 宏观长篇通讯
        def _major():
            return self.pro.major_news(start_date="2026-09-29 00:00:00",
                                       end_date="2026-09-30 12:00:00")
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
            return self.pro.limit_list_d(trade_date="20260929", limit_type="U")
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
            return self.pro.kpl_list(trade_date="20260929", tag="涨停")
        try:
            df, ms = self._timed(_kpl)
            out.append(ChannelStatus(
                self.name, "theme_tags", len(df) > 0, ms, len(df),
                note="kpl_list 含 theme 题材标签 + lu_desc 涨停原因",
            ))
        except Exception as e:  # noqa: BLE001
            out.append(ChannelStatus(self.name, "theme_tags", False, 0, 0, str(e)[:200]))

        # 5. 交易日历（基准日校验，必须项）
        def _cal():
            return self.pro.trade_cal(exchange="SSE", start_date="20260920",
                                      end_date="20261015")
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

    def resolve_base_date(self, today: str) -> str:
        """用 trade_cal 解析"最近完成交易日"。

        ★ 关键口径：绝不能用 PandaData get_last_trade_date（它返回"今天"）。
        这里返回 <= 指定日期 的最近一个交易日。
        """
        df = self.pro.trade_cal(exchange="SSE", start_date="20260101", end_date=today)
        opens = sorted(df[df["is_open"] == 1]["cal_date"].astype(str).tolist())
        return opens[-1] if opens else today

    def prev_trade_date(self, date: str) -> str | None:
        """返回严格早于 date 的最近一个交易日（用于盘中数据未结算时回退）。"""
        try:
            df = self.pro.trade_cal(exchange="SSE", start_date="20260101", end_date=date)
            opens = sorted(d for d in df[df["is_open"] == 1]["cal_date"].astype(str)
                           if d < date)
            return opens[-1] if opens else None
        except Exception:  # noqa: BLE001
            return None
