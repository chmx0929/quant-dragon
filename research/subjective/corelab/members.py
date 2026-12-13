"""历史分类在下一个交易日进入指数。绝不按今天的名单补历史。"""

from __future__ import annotations

import gzip
import hashlib
import json
import pickle
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np

from datahub.freeze import sha1_of_json_file
from datahub.v7_pit import signal_day
from research.theme_intraday.core_filter import excluded

from .common import CLASS_START, DATA, RAW_AUX, digest, read


@dataclass
class Group:
    code: str
    name: str
    start: int
    cols: np.ndarray
    mask: np.ndarray


def index_tape(p, tape, label):
    """压缩到实际出现过的证券列。列身份不参与排名，排序使用全市场证券代码。"""
    for g, (code, name) in enumerate(label):
        rows, cols = np.nonzero(tape == g)
        if not rows.size:
            continue
        start, jj = int(rows.min()), np.unique(cols)
        yield Group(code, name, start, jj, tape[start:, jj] == g)


def sw(p, meta):
    folder = RAW_AUX / "sw2"
    catalog = read(folder / "catalog.json")
    label = sorted(catalog.items())
    tape = np.full(p.valid.shape, -1, dtype=np.int16)
    hashes = {}
    for g, (code, name) in enumerate(label):
        path = folder / f"{code}.json"
        data = read(path)
        hashes[code] = digest(path)
        if data["code"] != code or data["name"] != name or not data["members"]:
            raise ValueError(f"申万行业输入错误 {code}")
        for c, first, last in data["members"]:
            if c not in p.col or (last and last < CLASS_START):
                continue
            if not first or (last and last < first):
                raise ValueError("无效的申万成分区间")
            # out_date 当日仍在旧行业，次日更换。统一滞后一个交易日才用。
            first_idx = int(np.searchsorted(p.days, max(first, CLASS_START))) + 1
            stop = (
                int(np.searchsorted(p.days, last, side="right")) + 1
                if last
                else len(tape)
            )
            dest = tape[first_idx:stop, p.col[c]]
            if (dest != -1).any():
                raise ValueError(f"申万成分重叠 {code} {c}")
            dest[:] = g
    meta.update(files=hashes, codes=len(label))
    return check_tape(p, tape, label, meta)


def fine(p, meta):
    years = DATA / "v7_membership" / "fine"
    tape = np.full(p.valid.shape, -1, dtype=np.int16)
    label, ids = [], {}
    h = hashlib.sha256()
    for i in range(p.pos[CLASS_START], len(p.days) - 1):
        d = p.days[i]
        path = years / f"{d}.json.gz"
        h.update(path.read_bytes())
        with gzip.open(path, "rt", encoding="utf8") as f:
            raw = json.load(f)
        cur = raw["assignments"]
        if (
            raw["effective"] != d
            or raw["source"] != "Tushare.bak_basic"
            or len(cur) < 4000
            or not 95 <= len(set(cur.values())) <= 130
        ):
            raise ValueError(f"逐日分类不完整 {d}")
        for c, v in cur.items():
            if c not in p.col or not v:
                continue
            if v not in ids:
                ids[v] = len(label)
                label.append((v, v))
            tape[i + 1, p.col[c]] = ids[v]
    meta.update(codes=len(label), sha256_chronological=h.hexdigest())
    return check_tape(p, tape, label, meta)


def check_tape(p, tape, label, meta):
    mask = (p.days >= "20220104")[:, None] & p.available
    assigned = (tape >= 0) & mask
    if (assigned.sum(axis=1) < 0.90 * mask.sum(axis=1)).any():
        raise ValueError("行业覆盖率低于九成，先排查原始数据")
    meta.update(
        covered=int(assigned.sum()),
        available=int(mask.sum()),
        missing=int((mask & (tape < 0)).sum()),
    )
    return index_tape(p, tape, label)


def observations(p, meta):
    """仅用归档时已有成员。20:45 后入档的观测从下一个交易日的收盘起可用。"""
    zone = ZoneInfo("Asia/Shanghai")
    updates = defaultdict(list)
    evidence = []

    def add(path, stamp, values):
        if not stamp or len(stamp.strip()) < 16:
            return
        dt = datetime.fromisoformat(stamp)
        actual = (
            dt.astimezone(zone) if dt.tzinfo else dt.replace(tzinfo=zone)
        ).isoformat()
        day = signal_day(stamp, "20:45:00")
        if day > p.days[-1]:
            return
        i = int(np.searchsorted(p.days, day)) + 1
        evidence.append((path.name, actual, day, digest(path)))
        for code, name, typ, members in values:
            if not code or not code.startswith(("881", "884", "885", "886")):
                continue
            if excluded(name, code, {code: typ}):
                continue
            cols = set()
            for member in members:
                c = member["code"] if isinstance(member, dict) else member
                if c in p.col:
                    cols.add(p.col[c])
            updates[code].append((i, actual, name, tuple(sorted(cols))))

    snapshots = DATA / "member_snapshots"
    for path in sorted(snapshots.glob("ths_????????.json")):
        obj = read(path)
        fp = path.with_suffix(".json.fingerprint")
        if fp.is_file() and sha1_of_json_file(path) != read(fp)["sha1"]:
            raise ValueError(f"概念快照被改写 {path.name}")
        add(
            path,
            obj.get("generated_at"),
            ((v["code"], name, "", v["members"]) for name, v in obj["themes"].items()),
        )
    for path in sorted((DATA / "theme_map").glob("ths_members_????????.pkl")):
        day = path.stem[-8:]
        proof = snapshots / "v7_verified" / f"{day}.json"
        witness = path.with_name(f"market_theme_heat_{day}.json")
        if not proof.exists() or not witness.exists():
            continue
        a, b = read(proof), read(witness)
        if (
            b["date"] != day
            or a["observed_at"] != b["generated_at"]
            or a["source_sha256"] != digest(path)
        ):
            raise ValueError("无法核验批量概念观测")
        with path.open("rb") as f:
            records = pickle.load(f)
        add(
            path,
            b["generated_at"],
            (
                (c, v["name"], v.get("type", ""), v["members"])
                for c, v in records.items()
            ),
        )
    for path in sorted((snapshots / "v7").glob("????????.json")):
        obj = read(path)
        add(
            path,
            obj["observed_at"],
            (
                (c, k, "", obj["members"][k])
                for k, c in obj["concept_codes"].items()
                if obj["sources"].get(k) == "ths_member"
            ),
        )
    meta.update(files=evidence, codes=len(updates))
    for code in sorted(updates):
        history = sorted(updates[code])
        start = history[0][0]
        jj = np.asarray(
            sorted(
                set(
                    j
                    for i, stamp, name, cols in history
                    if i < len(p.days)
                    for j in cols
                )
            ),
            dtype=int,
        )
        if len(jj) < 6:
            continue
        mask = np.zeros((len(p.days) - start, len(jj)), bool)
        for i, stamp, name, cols in history:
            if i < len(p.days):
                mask[i - start :] = np.isin(jj, cols)
        yield Group(code, history[0][2], start, jj, mask)


SOURCES = dict(sw=sw, fine=fine, ths=observations)
