"""把大参数表转换为本地浏览器可分列读取的数据包。主页面不预取大表。"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.subjective.corelab.common import DICT

from .accounts import AXES, CORE
from .model import ROOT, Book, close, digest, load_json

FORMAT = 1
SPECS = {
    "core-all": (
        "core",
        "全部 11 维组合",
        [
            CORE + "/" + n
            for n in ("comparison.parquet", "wave_comparison.parquet", "pooled.json")
        ],
        "全期、2026 重启、47 日重启按两个行业来源分别列示。通过只指合表历史筛选，含事后选参。"
        "不预设最低样本量。请同时查看成交数、胜率及回撤。零费用。",
    ),
    "joint-all": (
        "core",
        "弹性股次日退出 · 星期与参数联合",
        [CORE + "/joint.parquet", CORE + "/joint_summary.csv"],
        "固定弹性股、3 仓、持有 1 日。周一到周五指收盘信号日。各星期有 59,049 种参数，分别列示连续全期及 2026 空仓重启。"
        "阈值单位见列名，成交额比为当日除以前期均值。事后压力试验，零费用。",
    ),
    "front-all": (
        "p01",
        "V7 边界穷举",
        [
            "reports/v7_frontier/exhaustive.jsonl.gz",
            "reports/v7_frontier/exhaustive.json",
        ],
        "旧版买点七维与退出组合。静态成分可能含前视。净收益和净胜率按原表，缺回撤及逐日路径。",
    ),
    "ma-all": (
        "p01",
        "V7 均线联合",
        ["reports/v7_ma_joint/joint.csv.gz", "reports/v7_ma_joint/summary.json"],
        "历史均线联合试验。买点与卖点沿用原始参数 ID。存在选参和成分偏差，不能替代标准时点回放。",
    ),
    "risk-all": (
        "p01",
        "V7 固定买点风控网格",
        [
            "reports/v7_factorial/fixed_entry_risk/scores.npz",
            "reports/v7_factorial/fixed_entry_risk/summary.json",
        ],
        "固定旧版买点。止损、止盈、回撤和期限为 0 时关闭。由归档净对数收益还原复利。历史研究含事后名单。",
    ),
}
SECTIONS = {"full": "全期", "train": "训练", "2025": "2025", "2026": "2026"}


def textcat(series):
    return pd.Categorical(series)


def core_columns(inputs):
    meta = load_json(inputs[2])
    names = list(AXES)
    values = {
        "closed": "已结",
        "win": "胜率%",
        "total": "累计%",
        "dd": "回撤%",
        "open": "未结",
        "entry_days": "入场日数",
        "2026_closed": "2026 已结",
        "2026_win": "2026 胜率%",
        "2026_total": "2026 累计%",
        "short_closed": "47 日已结",
        "short_win": "47 日胜率%",
        "short_total": "47 日累计%",
    }
    measures = {
        source + "_" + k: label + v
        for source, label in (("sw", "申万"), ("fine", "细分"))
        for k, v in values.items()
    }
    cols = (
        names
        + ["qualified", "checks", "floor_total", "floor_win", "peak_dd"]
        + list(measures)
    )
    a, b = [pd.read_parquet(ROOT / file, columns=cols) for file in inputs[:2]]
    df = pd.concat([a, b], ignore_index=True)
    assert_count = len(df)
    close(assert_count, meta["count"])
    close(int(df.qualified.sum()), meta["qualified"])
    wave = np.arange(len(df)) >= len(a)
    yield "范围", textcat(np.where(wave, "等待下一轮", "主搜索"))
    yield "历史筛选", textcat(np.where(df.qualified, "通过", "未通过"))
    for key, title in AXES.items():
        if key == "slots":
            c = textcat(df[key])
        elif key == "exit":
            original = dict(enumerate(DICT[key]))
            waiting = {
                3: "下一轮或10日",
                4: "下一轮或20日",
                5: "下一轮或60日",
                11: "下一轮或120日",
                12: "下一轮或250日",
                17: "只等下一轮",
            }
            c = textcat(
                pd.concat(
                    [a[key].map(original), b[key].map(waiting)], ignore_index=True
                )
            )
        else:
            c = pd.Categorical.from_codes(
                df[key].to_numpy(), categories=list(DICT[key])
            )
        yield title, c
    for name, title in [
        ("floor_total", "较低累计%"),
        ("floor_win", "较低胜率%"),
        ("peak_dd", "较大回撤%"),
        ("checks", "通过项数"),
        *measures.items(),
    ]:
        yield title, df[name].to_numpy()


def joint_columns(inputs):
    frame = pd.read_parquet(ROOT / inputs[0])
    summary = pd.read_csv(ROOT / inputs[1])
    for r in summary.itertuples():
        sample = frame[frame.day == r.day]
        close(len(sample), r.count, "星期参数条数")
        mask = (sample["sw_" + r.period + "_total"] > 0) & (
            sample["fine_" + r.period + "_total"] > 0
        )
        close(int(mask.sum()), r.positive, "两行业均为正")
        for key in ("sw", "fine"):
            prefix = key + "_" + r.period + "_"
            close(
                sample[prefix + "total"].median(),
                getattr(r, key + "_median"),
                "星期收益中位数",
            )
            mask &= sample[prefix + "win"] >= 55
        close(int(mask.sum()), r.positive_and_win55, "两行业均正且胜率达标")
    close(len(frame), summary["count"].sum() / 2, "星期网格规模")
    yield (
        "收盘信号日",
        pd.Categorical.from_codes(
            frame.day.to_numpy() - 1, categories=["周" + name for name in "一二三四五"]
        ),
    )
    for key, title in [
        ("n", "板块窗口日"),
        ("rise", "板块涨幅下限%"),
        ("edge", "领先市场百分点"),
        ("spacing", "确认间隔日"),
        ("vol", "波动率窗口日"),
        ("amount_days", "平均成交额窗口日"),
        ("amount_ratio", "成交额比上限"),
        ("move", "5 日绝对涨幅上限%"),
        ("sse_ma", "上证均线日"),
        ("cap_bp", "开盘上限占昨收%"),
    ]:
        multiplier = {"move": 100, "cap_bp": 0.01}.get(key, 1)
        yield title, textcat((frame[key] * multiplier).round(6))
    for period, part in (("long", ""), ("review", "2026 ")):
        for key, label in (("sw", "申万"), ("fine", "细分")):
            for field, title in [
                ("closed", "已结"),
                ("win", "胜率%"),
                ("total", "累计%"),
                ("dd", "回撤%"),
                ("open", "未结"),
                ("wins", "盈利笔数"),
            ]:
                yield label + part + title, frame[f"{key}_{period}_{field}"].to_numpy()


def numeric_columns(frame, sections):
    for k in sections:
        for suffix, name in [
            ("n", "已结"),
            ("win", "胜率%"),
            ("net", "累计%"),
            ("wins", "赢笔"),
        ]:
            c = k + "_" + suffix
            if c in frame:
                yield SECTIONS[k] + name, frame[c].to_numpy()


def frontier_columns(inputs):
    info = load_json(inputs[1])
    with gzip.open(ROOT / inputs[0], "rt", encoding="utf-8") as fd:
        rows = [json.loads(line) for line in fd]
    close(len(rows), info["counts"]["enumerated"])
    for i, name in enumerate(
        [
            "突破涨幅下限%",
            "成交额倍数",
            "尾盘上限%",
            "最低成交额",
            "涨停家数",
            "板块五日下限%",
            "情绪下限",
        ]
    ):
        values = [r["levels"][i] for r in rows]
        if set(values) != set(list(info["levels"].values())[i]):
            raise ValueError("V7 边界参数顺序与归档不符")
        yield name, textcat(values)
    yield "退出", textcat([r["exit"] for r in rows])
    yield from numeric_columns(pd.json_normalize(rows, sep="_"), ["full", "train"])


def ma_columns(inputs):
    frame = pd.read_csv(ROOT / inputs[0])
    for field, label in (("buy", "买点"), ("sell", "卖点")):
        yield label, textcat(frame[field])
    close(
        len(frame),
        load_json(inputs[1])["number_buy"] * load_json(inputs[1])["number_sell"],
    )
    yield from numeric_columns(frame, SECTIONS)


def risk_columns(inputs):
    with np.load(ROOT / inputs[0], allow_pickle=False) as z:
        cfg, regular, scores = z["risk_configs"], z["regular_profiles"], z["scores"]
        labels = list(z["periods"])
        if list(z["metrics"]) != ["net_log_return", "closed", "wins"]:
            raise ValueError("V7 风控档案列定义变化")
    summary = load_json(inputs[1])
    close(len(cfg) * len(regular), summary["num_configs"])
    yield "常规卖点", textcat(np.tile(regular, len(cfg)))
    for i, h in enumerate(["止损%", "止盈%", "回撤%", "持有日"]):
        yield h, textcat(np.repeat(cfg[:, i], len(regular)))
    for p, title in SECTIONS.items():
        log_ret, n, wins = scores[:, :, labels.index(p)].reshape(-1, 3).T
        ret = 100 * np.expm1(log_ret)
        win = np.divide(wins * 100, n, out=np.full_like(n, np.nan), where=n > 0)
        for arm in summary["roles"].values():
            idx = np.flatnonzero(np.all(cfg == list(arm["risk"].values()), axis=1))[
                0
            ] * len(regular)
            i = idx + list(regular).index(arm["ordinary"])
            close(ret[i], arm["periods"][p]["net"], "固定风控收益", 0.0002)
        yield title + "已结", n
        yield title + "胜率%", win
        yield title + "累计%", ret
        yield title + "赢笔", wins


PRODUCERS = {
    "core-all": core_columns,
    "joint-all": joint_columns,
    "ma-all": ma_columns,
    "risk-all": risk_columns,
    "front-all": frontier_columns,
}


def encode_col(name, column):
    """类别保存字典和编号。数值列取小数点后四位，空值由全列专用哨兵表示。"""
    header = {"name": name}
    if isinstance(column, pd.Categorical):
        if np.any(column.codes < 0):
            raise ValueError(f"未知参数 {name}")
        if len(column.categories) > 65536:
            raise ValueError(f"类别过多 {name}")
        data = column.codes.astype("<u1" if len(column.categories) <= 256 else "<u2")
        header["values"] = column.categories.tolist()
    else:
        values = np.asarray(column, dtype=float)
        valid = values[np.isfinite(values)]
        if np.isinf(values).any():
            raise ValueError(f"非有限数 {name}")
        if (
            len(valid)
            and np.all(valid >= 0)
            and valid.max() < 65535
            and np.all(valid == np.floor(valid))
        ):
            data = np.nan_to_num(values, nan=65535.0).astype("<u2")
            header.update(missing=65535, scale=1)
        elif (
            len(valid)
            and np.all(valid == np.floor(valid))
            and valid.min() > -2147483648
            and valid.max() <= 2147483647
        ):
            # 百万级原始行号和名次保留整数。乘 10000 会溢出 32 位。
            data = np.nan_to_num(values, nan=-2147483648.0).astype("<i4")
            header.update(missing=-2147483648, scale=1)
        else:
            bound = np.max(np.abs(valid), initial=0.0)
            if bound * 10000 >= 2147483647:
                raise ValueError(f"参数范围过大 {name}")
            data = np.nan_to_num(np.rint(values * 10000), nan=-2147483648.0).astype(
                "<i4"
            )
            header.update(missing=-2147483648, scale=10000)
    header["dtype"] = data.dtype.str[-2:]
    buf = data.tobytes()
    header["check"] = hashlib.sha256(buf).hexdigest()
    return header, base64.b64encode(gzip.compress(buf, compresslevel=2, mtime=0))


def build_pack(key, folder, custom=None):
    """相同来源复用可验证的现有数据包。输出名含版本指纹，避免混用两次构建。"""
    if custom is None:
        group, title, files, note = SPECS[key]
        producer = PRODUCERS[key]
    else:
        group, title, files, note, producer = custom
    hashes = {p: digest(p) for p in files}
    for p in (
        "research/dashboard/packs.py",
        "research/dashboard/accounts.py",
        "research/subjective/corelab/common.py",
    ):
        hashes[p] = digest(p)
    sig = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()[:16]
    name = f"{key}-{sig}"
    target, index = folder / (name + ".js"), folder / (name + ".json")
    if target.exists() and index.exists():
        meta = json.loads(index.read_text("utf8"))
        if (
            meta.get("input_hashes") == hashes
            and meta.get("name") == name
            and meta.get("sha256") == file_digest(target)
        ):
            return meta
    tmp = target.with_suffix(".js.part")
    columns = []
    count = None
    try:
        with tmp.open("wb") as f:
            for i, (title_col, column) in enumerate(producer(files)):
                if count is None:
                    count = len(column)
                close(len(column), count, "大表列长")
                info, encoded = encode_col(title_col, column)
                columns.append(info)
                f.write(f"QDColumn('{name}',{i},'".encode() + encoded + b"');\n")
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    meta = dict(
        key=key,
        name=name,
        title=title,
        group=group,
        source=files,
        version=FORMAT,
        columns=columns,
        count=count,
        bytes=target.stat().st_size,
        sha256=file_digest(target),
        note=note,
        input_hashes=hashes,
    )
    index.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf8")
    return meta


def file_digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def add(book: Book, folder: Path):
    from .role_packs import specifications

    folder.mkdir(exist_ok=True, parents=True)
    packs = []
    extra = specifications()
    for key in (*SPECS, *extra):
        meta = build_pack(key, folder, extra.get(key))
        book.links(meta["source"])
        packs.append(meta)
        print(
            f"参数包 {meta['title']} · {meta['count']:,} 行 · {meta['bytes'] / 2**20:.1f} MiB",
            flush=True,
        )
    return packs
