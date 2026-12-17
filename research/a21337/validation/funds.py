"""逐日分档成交额。缺数据停止研究复核，不使用今后的分档值补历史。"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from engine import a21337_flow as flow
from online.a21337 import provider as src


def fetch(pro, day):
    frames = []
    for name, keys in (("daily_basic", flow.BASIC), ("moneyflow", flow.FUNDS)):
        q = src.query(
            pro, name, ",".join(["ts_code", "trade_date", *keys]), trade_date=day
        )
        src.check(
            4400 <= len(q) < 6000
            and q.ts_code.is_unique
            and q.trade_date.eq(day).all(),
            day + " " + name + " 记录数量、代码或日期异常",
        )
        frames.append(q.set_index("ts_code")[keys])
    # 停牌股票的市值可能缺行，但资金流有全零记录。保存原始差异，派生时按成交额剔除。
    result = frames[0].join(frames[1], how="outer").sort_index()
    src.check(
        result["net_mf_amount"].notna().mean() > 0.95, day + " 分档成交额覆盖不足"
    )
    result["day"] = day
    return result


def load_day(pro, day, cache, cap):
    src.date(day)
    file = cache / "funds" / (day + ".parquet")
    manifest = file.with_suffix(".json")
    if manifest.exists():
        meta = json.loads(manifest.read_bytes())
        src.check(
            meta["day"] == day
            and file.is_file()
            and src.digest(file) == meta["sha256"],
            day + " 分档数据缓存校验失败",
        )
        frame = pd.read_parquet(file)
    else:
        src.check(pro is not None, day + " 离线回放缺少资金流快照")
        frame = fetch(pro, day)
    src.check(
        frame.index.is_unique
        and frame.day.eq(day).all()
        and np.array_equal(frame.total_mv, cap.reindex(frame.index), equal_nan=True),
        day + " 分档成交额与市值来源不一致",
    )
    if not manifest.exists():
        src.atomic(file, frame.to_parquet(index=True, compression="zstd"))
        meta = dict(day=day, sha256=src.digest(file))
        src.store(manifest, meta)
    return frame[flow.BASIC + flow.FUNDS], meta["sha256"]


def load(pro, cal, cache, caps, expected=None):
    days = cal["sessions"][-20:]
    src.check(
        len(days) == 20 and days == sorted(set(days)) and days[-1] == cal["day"],
        "资金流日期不足",
    )
    if expected is not None:
        src.check(set(expected) == set(days), "分档成交额快照日期不全")
    frames, hashes = {}, {}
    for d in days:
        frames[d], hashes[d] = load_day(pro, d, cache, caps[d])
        if expected is not None:
            src.check(expected[d] == hashes[d], d + " 分档成交额快照已变更")
    return frames, hashes


def features(frames, panel, bars):
    days = sorted(frames)
    src.check(len(days) == 20 and days[-1] == panel.day, "资金流交易日期越界或缺失")
    raw = np.stack(
        [frames[day].reindex(panel.codes).to_numpy(np.float32) for day in days]
    )
    x = np.stack(
        [flow.rows(f, b[:, 7].astype(np.float32)) for f, b in zip(raw, bars[-20:])]
    )
    return flow.now(x, panel.valid, panel.members)
