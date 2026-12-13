"""P01 的逐日行业口径。每一天算等权收益只用该日的行业成员。"""

from bisect import bisect_right
from collections import defaultdict

import numpy as np

from config import v7, roles_online as rule
from datahub import v7_pit
from datahub.fund_prices import load_industry_etfs
from engine import v7_members, v7_universe
from scripts.rebuild_tail30_cache import CACHE_PATH, tail30
from .roles_data import DATA, START, WARM, read


def before(history, day):
    stamps = sorted(history)
    k = bisect_right(stamps, day)
    return (stamps[k - 1], history[stamps[k - 1]]) if k else (None, {})


def vector(days, series, field, warm=None):
    """只对齐到已收盘日。预热段只取 2022 年前，避免把历史缓存的尾日当作最新日。"""
    values = dict(zip(series["dates"], series[field], strict=True))
    if warm and warm["code"] == series["code"]:
        values.update(
            (d, x) for d, x in zip(warm["dates"], warm[field], strict=True) if d < START
        )
    return np.array([values.get(d, np.nan) for d in days], dtype=float)


def bull(close, i):
    q = close[i - 56 : i]
    return bool(
        len(q) == 56
        and np.isfinite(q).all()
        and q[-7:].mean() > q[-28:].mean() > q.mean()
    )


class Sectors:
    def __init__(self, p):
        self.start = p.sector_start
        self.days = p.days[self.start :]
        self.industry = []
        self.metadata = []
        self.labels = {}
        # 每个交易日建立一次成员分配，行业收益不把后来的调入股票回填至历史。
        ids = np.full(p.all_pct.shape, -1, np.int16)
        for i, day in enumerate(self.days):
            mapping, doc = v7_pit.industry_for_signal(day)
            if not mapping:
                raise ValueError(f"{day} 缺少有效的逐日行业档案")
            self.metadata.append(doc)
            self.industry.append({c: mapping[c] for c in p.codes if c in mapping})
            pairs = [
                (p.all_col[c], self.labels.setdefault(name, len(self.labels)))
                for c, name in mapping.items()
                if c in p.all_col
            ]
            a, b = zip(*pairs, strict=True)
            ids[i, list(a)] = b
        self.sizes = []
        # 筛选时的行业人数与全市场当日行业归属相符，报价不足的一天不生成虚假指数。
        n = len(self.labels)
        pct = np.full((len(self.days), n), np.nan)
        amount = np.full_like(pct, np.nan)
        for i, row in enumerate(ids):
            keep = row >= 0
            self.sizes.append(np.bincount(row[keep], minlength=n))
            real = keep & np.isfinite(p.all_pct[i])
            denom = np.bincount(row[real], minlength=n)
            total = np.bincount(row[real], p.all_pct[i, real], minlength=n)
            np.divide(total, denom, out=pct[i], where=denom > 0)
            volume = np.bincount(
                row[keep], np.nan_to_num(p.all_amount[i, keep]), minlength=n
            )
            amount[i] = np.where(denom, volume * 1000, np.nan)
        self.fine = {}
        for name, k in self.labels.items():
            ret = pct[:, k] / 100
            level = np.cumprod(1 + np.nan_to_num(ret))
            level[~np.isfinite(ret)] = np.nan
            self.fine[name] = (level, ret, amount[:, k], None)
        self.proxies = v7_pit.proxy_history(
            v7_pit.PROXIES, self.days[-1], cutoff=rule.CUTOFF
        )
        self.etfs, self.etf_meta = load_industry_etfs(DATA / "etf/industry_etf.pkl")
        current = {v["code"]: v for v in self.etfs.values()}
        prefix = {v["code"]: v for v in read(WARM / "industry_etf.pkl").values()}
        self.funds = {}
        for code in {v for h in self.proxies.values() for v in h["mapping"].values()}:
            q = v7_pit.proxy_quote(code, current, v7_pit.PROXIES)
            if q and len(q["dates"]):
                close, change, amt = [
                    vector(self.days, q, f, prefix.get(code))
                    for f in ("close", "pct", "amount")
                ]
                self.funds[code] = (
                    min(q["dates"]),
                    (close, change / 100, amt, q.get("name", code)),
                )

    def context(self, t):
        i = t - self.start
        if i < v7.LOOKBACK_TDAYS:
            raise ValueError("行业预热不足")
        stamp, proxy = before(self.proxies, self.days[i])
        return dict(
            i=i,
            industries=self.industry[i],
            industry_doc=self.metadata[i],
            etf_as_of=stamp,
            etf_doc={k: v for k, v in proxy.items() if k != "mapping"},
            mapping=proxy.get("mapping", {}),
        )

    def signal(self, ctx, sector, market_bull):
        i = ctx["i"]
        if sector not in self.fine or self.sizes[i][self.labels[sector]] < 5:
            return None
        code = ctx["mapping"].get(sector)
        quote = self.fine[sector]
        if code in self.funds and self.funds[code][0] <= self.days[i]:
            quote = self.funds[code][1]
        else:
            code = None
        close, ret, amt, name = quote
        z = close[i - 60 : i]
        if (
            not (np.isfinite(z) & (z > 0)).all()
            or not close[i] > z[-7:].mean()
            or z[-10:].mean() < z[-30:].mean() < z.mean()
        ):
            return None
        if market_bull and not bull(close, i):
            return None
        r, a = ret[i - 20 : i], amt[i - 20 : i]
        if np.nansum(a[r > 0]) < np.nansum(a[r < 0]):
            return None
        first = i - v7.LOOKBACK_TDAYS
        low = first + int(np.argmin(np.cumprod(1 + np.nan_to_num(ret[first : i + 1]))))
        strength = float(np.prod(1 + ret[i - 5 : i]) - 1)
        return dict(
            low=low + self.start,
            strength=strength,
            sector_etf_code=code,
            sector_etf=name,
        )


def capitalizations(p, days):
    """单位为亿元。完整分区优先，当日增量也支持单日文件。"""
    root = DATA / "alt"
    latest = sorted(root.glob("basic_20220104-????????.pkl"))
    chosen = [latest[-1]] if latest else []
    needed = set(days)
    chosen += [
        f
        for f in sorted(root.glob("basic_daily_????????.pkl"))
        if f.stem[-8:] in needed
    ]
    out = {}
    for path in chosen:
        batch = read(path)
        for day in needed.intersection(batch):
            rows = batch[day]
            if len(rows) > len(out.get(day, {})):
                out[day] = {
                    c: float(v.get("total_mv") or 0) / 1e4 for c, v in rows.items()
                }
        del batch
    return out


class Market:
    def __init__(self, p, *, replay=False, fetch_tail=False):
        self.p = p
        self.sectors = Sectors(p)
        self.fetch_tail = fetch_tail
        self.tail = read(CACHE_PATH) if CACHE_PATH.is_file() else {}
        self.limits = read(DATA / "limit/limit_list.pkl")
        self.scores = v7_universe.daily_scores(DATA / "sentiment/series.pkl")
        self.mv = capitalizations(p, p.days[p.pos[START] :] if replay else [p.days[-1]])
        concepts = read(DATA / "ths/concept_daily.pkl")
        warm = read(WARM / "concept.pkl")
        self.history = v7_members.observed_updates(
            concepts, cutoff=rule.CUTOFF, through=p.days[-1]
        )
        self.concepts = {
            k: vector(p.days, v, "close", warm.get(k)) for k, v in concepts.items()
        }

    def tail_pct(self, day, code):
        key = f"{day}_{code}"
        value = self.tail.get(key)
        if value is None or not np.isfinite(value):
            value = tail30(day, code)
        if (value is None or not np.isfinite(value)) and self.fetch_tail:
            from scripts.fetch_tail30 import fetch_one

            value = fetch_one(day, code)
            if value is not None and np.isfinite(value):
                from scripts.rebuild_tail30_cache import update_cache

                update_cache(CACHE_PATH, {key: float(value)})
        return float(value) if value is not None and np.isfinite(value) else None

    def features(self, day):
        t = self.p.pos[day]
        score, ladder = self.scores.get(day), self.limits.get(day)
        mv = self.mv.get(day, {})
        if score is None or ladder is None or len(mv) < 1000:
            raise ValueError(f"{day} 情绪、涨停或总市值缺失")
        count = len({x["ts_code"] for x in ladder if x.get("ts_code")})
        stamp, members = before(self.history, day)
        names, rising = defaultdict(list), set()
        for name, codes in members.items():
            if name in self.concepts and len(codes) >= v7.CONCEPT_POOL_MIN_MEMBERS:
                if bull(self.concepts[name], t):
                    rising.add(name)
                for code in codes:
                    names[code].append(name)
        return dict(
            score=score,
            count=count,
            mv=mv,
            members=names,
            bullish=rising,
            stamp=stamp,
            bull=bull(self.p.index, t),
            sector=self.sectors.context(t),
        )
