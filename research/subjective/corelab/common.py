"""历史时点、参数字典与输入身份。研究中所有回报和阈值显式区分小数和百分点。"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from config.v7 import research_allowed
from research.subjective.core_data import DATA as DATA
from research.subjective.core_data import END, OUT, START, digest
from research.subjective.core_data import RAW_AUX as RAW_AUX

PROTOCOL = Path(__file__).resolve().parents[1] / "CORE_PROTOCOL.md"
CLASS_START = "20211213"
TRAIN_END = "20241231"
SELECT_END = "20251231"
PERIODS = {
    "train": (START, TRAIN_END),
    "select": ("20250101", SELECT_END),
    "review": ("20260101", END),
    "long": (START, END),
    "short": ("20261008", END),
}
PRIMARY = ("sw", "fine")
FOCUS = ("frozen", "balanced", "annual", "friday")
CHECK = (*FOCUS, "wave")
EVENT = ("三日急涨", "十日强势", "三十日趋势", "回撤确认")
# 位标志允许同股在同一段同时担任四种角色。
NAMES = ("龙头", "中军", "弹性", "小弟")
ROLE = ("全部", *NAMES, "龙头或中军", "弹性或小弟", "同段多角色", "120日重复")
AGE = ((0, 4), (5, 20), (21, 60), (61, 250), (0, 60))
ENTRY = (
    "不限",
    "突破20日",
    "五日强势",
    "趋势回踩",
    "重回MA5",
    "五日超跌",
    "单日急跌",
    "低位转阳",
    "板块再起",
    "逆板块抗跌",
    "年高一半",
    "年高三分之一",
    "缩量整理",
    "放量收强",
)
RANK = ("大成交额", "五日强", "五日弱", "低波动", "二十日强", "放量比")
MARKET = ("不限", "上证不低于MA20", "上涨占比≤25%", "上涨占比≤40%")
DAY = ("每日", "周一", "周二", "周三", "周四", "周五")
LIMIT = ("涨停上界", "昨收102%封顶", "昨收100%封顶")
COOL = ("卖后可再选", "隔20日", "只买一次")
EXIT = (
    "固定1日",
    "固定3日",
    "固定5日",
    "固定10日",
    "固定20日",
    "固定60日",
    "跌破MA5或20日",
    "盈7亏5或10日",
    "固定2日",
    "固定7日",
    "固定40日",
    "固定120日",
    "固定250日",
    "回撤8或30日",
    "盈15亏8或30日",
    "板块涨10或120日",
    "板块涨15或250日",
    "不主动退出",
)
EXPIRY = np.array(
    [1, 3, 5, 10, 20, 60, 20, 10, 2, 7, 40, 120, 250, 30, 30, 120, 250, 0], np.int32
)
BOOK = ("event", "role", "age", "entry", "rank", "market")
RULE = (*BOOK, "day", "limit", "cool", "slots", "exit")
BASE_SIZES = tuple(map(len, (EVENT, ROLE, AGE, ENTRY, RANK, MARKET)))
SLOTS = (1, 3, 5, 10, 20)
BASIC_SLOTS = (1, 3, 10)
DICT = dict(
    zip(
        RULE,
        (
            EVENT,
            ROLE,
            tuple(f"{a}–{b}日" for a, b in AGE),
            ENTRY,
            RANK,
            MARKET,
            DAY,
            LIMIT,
            COOL,
            None,
            EXIT,
        ),
        strict=True,
    )
)


def describe(rule):
    return {k: v[int(rule[k])] if v else int(rule[k]) for k, v in DICT.items()}


def read(path):
    return json.loads(Path(path).read_bytes())


def save(path, obj):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".part")

    def cast(x):
        if isinstance(x, np.generic):
            return x.item()
        raise TypeError(type(x))

    tmp.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False, default=cast),
        encoding="utf8",
    )
    tmp.replace(path)


def period(days, start, end):
    if not research_allowed(end, "tuning")[0] or not START <= start < end <= END:
        raise ValueError("不可用于研究的日期")
    i, j = np.searchsorted(days, start), np.searchsorted(days, end, side="right")
    if j - i < 2 or i < 60 or days[j - 1] > end:
        raise ValueError("研究期或预热不足")
    duration = (
        date.fromisoformat(str(days[j - 1])) - date.fromisoformat(str(days[i]))
    ).days
    return int(i), int(j), duration / 365.2425


def load_panel(until, verify=True):
    if until > END or not research_allowed(until, "tuning")[0]:
        raise ValueError("不能读取封存期")
    path = OUT / "prices.npz"
    if verify and digest(path) != read(OUT / "prices.json")["npz_sha256"]:
        raise ValueError("行情缓存指纹不符")
    with np.load(path, allow_pickle=False) as z:
        n = int(np.searchsorted(z["days"], until, side="right"))
        p = SimpleNamespace(
            **{
                k: (z[k] if k in ("codes", "listed") else z[k][:n].copy())
                for k in z.files
            }
        )
    p.pos = {d: k for k, d in enumerate(p.days)}
    p.col = {c: j for j, c in enumerate(p.codes)}
    p.weekday = pd.to_datetime(p.days, format="%Y%m%d").weekday.to_numpy(np.int8) + 1
    p.years = p.days.astype(np.int32) // 10000
    return reprice(p)


def reprice(p):
    """从每个交易日当时的原价和因子构建可比价格，不以末日价格为锚。"""
    n = len(p.days)
    p.adj = p.close * p.factor
    p.aopen = p.open * p.factor
    p.mark = pd.DataFrame(p.adj).ffill().to_numpy()
    p.suitable = p.valid & p.seasoned
    p.available = p.suitable & np.isfinite(p.adj) & (p.amount > 0)
    p.ret = np.full_like(p.mark, np.nan)
    p.ret[1:] = p.mark[1:] / p.mark[:-1] - 1
    # 无名额限制的主板等权参照，权重由此前收盘确定。退市日剩余价值归零。
    p.ret[p.delisted] = -1.0
    prior = np.zeros_like(p.suitable)
    prior[1:] = p.suitable[:-1] & np.isfinite(p.mark[:-1])
    mask = prior & np.isfinite(p.ret)
    p.market = np.ones(n, dtype=float)
    p.market[1:] = 1 + np.sum(np.where(mask, p.ret, 0.0), axis=1)[1:] / np.maximum(
        1, mask.sum(axis=1)[1:]
    )
    p.market = np.cumprod(p.market)
    return p


def text_digest(path, *, crlf=False):
    """Git 检出仅改变文本换行时仍可校验。协议采用最初登记的 CRLF 字节，源码统一 LF。"""
    data = Path(path).read_bytes().replace(b"\r\n", b"\n")
    if crlf:
        data = data.replace(b"\n", b"\r\n")
    return hashlib.sha256(data).hexdigest()


def schema():
    return dict(
        **{k: v or SLOTS for k, v in DICT.items()},
        price_hash=read(OUT / "prices.json")["npz_sha256"],
        protocol=text_digest(PROTOCOL, crlf=True),
        periods=PERIODS,
        units="金额千元，市值万元，收益百分数",
    )
