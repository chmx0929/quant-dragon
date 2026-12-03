#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build stock <-> industry/THS board/concept taxonomy for the detail window.

Cache: data/plugin/quantbox_ths_members_cache.json
Output: data/plugin/quantbox_taxonomy.json
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tushare as ts  # noqa: E402
from config.settings import tushare_token  # noqa: E402

PLUGIN = ROOT / "data" / "plugin"
CACHE = PLUGIN / "quantbox_ths_members_cache.json"
OUT = PLUGIN / "quantbox_taxonomy.json"


def read(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def main() -> int:
    pro = ts.pro_api(tushare_token())
    rank_doc = read(PLUGIN / "quantbox_rank.json", {})
    rank = rank_doc.get("rows") or []
    concept_doc = read(PLUGIN / "quantbox_concepts.json", {})
    concepts = concept_doc.get("rows") or []
    if len(concepts) < 100:
        # ★ 2026-12-03：export_panel_v7.py 会用「v7 多头概念」把同一个
        #   quantbox_concepts.json 覆盖成十几行，而 taxonomy 需要完整概念表。
        #   每日链路跑完 panel 后 taxonomy 永远重建不了（旧代码直接 return 2）。
        #   这里自愈：先用完整导出器重建概念快照，再继续。
        print(f"[taxonomy] concepts rows={len(concepts)}，先重建完整概念快照", file=sys.stderr)
        try:
            subprocess.run([sys.executable, str(ROOT / "scripts" / "export_quantbox_concepts.py")],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600)
        except Exception as _e:  # noqa: BLE001
            print(f"[taxonomy] 重建概念快照失败：{type(_e).__name__}", file=sys.stderr)
        concept_doc = read(PLUGIN / "quantbox_concepts.json", {})
        concepts = concept_doc.get("rows") or []
        if len(concepts) < 100:
            print(f"[taxonomy] 概念快照仍不足（{len(concepts)}），保留现有 taxonomy", file=sys.stderr)
            return 2
    quotes = {str(r.get("code")): r for r in rank if r.get("code")}
    basic = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name,industry")
    bmap = {str(r["ts_code"]): {"name": str(r.get("name") or ""), "industry": str(r.get("industry") or "")}
            for _, r in basic.iterrows()}
    # type map
    idx = pro.ths_index()
    types = {str(r["ts_code"]): str(r.get("type") or "") for _, r in idx.iterrows()}
    # board metadata
    boards = {}
    code_to_meta = {}
    for r in concepts:
        key = "ths:" + str(r.get("code"))
        alias = str(r.get("code") or "").startswith("alias:")
        base = str(r.get("aliasOf") or "") if alias else ""
        typ = "concept" if types.get(str(r.get("code")), "N") == "N" else "sector"
        meta = {"key": key, "code": str(r.get("code")), "name": str(r.get("name") or ""),
                "type": typ, "changePct": r.get("changePct"), "n": int(r.get("n") or 0),
                "alias": alias, "aliasOf": base}
        boards[key] = meta
        code_to_meta[key] = meta
    # members cache
    cache = read(CACHE, {"fetched_at": "", "boards": {}})
    members = cache.get("boards") or {}
    base_codes = [k[4:] for k, m in boards.items() if not m["alias"] and k[4:] and not k[4:].startswith("alias:")]
    todo = [c for c in dict.fromkeys(base_codes) if c not in members]
    print(f"[taxonomy] boards={len(boards)} cached={len(members)} todo={len(todo)}", flush=True)
    for i, code in enumerate(todo, 1):
        for attempt in range(3):
            try:
                df = pro.ths_member(ts_code=code)
                members[code] = [{"code": str(r["con_code"]), "name": str(r["con_name"])}
                                 for _, r in df.iterrows()]
                break
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                if "频率" in msg or "每天" in msg:
                    print(f"[taxonomy] rate limit at {code}: {msg[:80]}", file=sys.stderr)
                    CACHE.write_text(json.dumps({"fetched_at": datetime.now().isoformat(timespec="seconds"),
                                                 "boards": members}, ensure_ascii=False), encoding="utf-8")
                    return 3
                if attempt == 2:
                    print(f"[taxonomy] {code} failed: {msg[:80]}", file=sys.stderr)
                    members[code] = []
                else:
                    time.sleep(1.5 * (attempt + 1))
        if i % 50 == 0:
            CACHE.write_text(json.dumps({"fetched_at": datetime.now().isoformat(timespec="seconds"),
                                         "boards": members}, ensure_ascii=False), encoding="utf-8")
            print(f"[taxonomy] fetched {i}/{len(todo)}", flush=True)
        time.sleep(0.12)
    CACHE.write_text(json.dumps({"fetched_at": datetime.now().isoformat(timespec="seconds"),
                                 "boards": members}, ensure_ascii=False), encoding="utf-8")
    # attach members, resolve aliases
    for key, meta in boards.items():
        code = meta["code"]
        if meta["alias"]:
            base = str(meta["aliasOf"] or "")
            src = next((k for k, m in boards.items() if m["name"] == base and not m["alias"]), "")
            meta["_members"] = members.get(str(boards[src]["code"]), []) if src else []
        else:
            meta["_members"] = members.get(code, [])
    # industry boards
    ind_members = {}
    for code, q in quotes.items():
        b = bmap.get(code)
        ind = str((b.get("industry") if b is not None else "") or "").strip()
        if not ind:
            continue
        ind_members.setdefault(ind, []).append(code)
    for ind, codes in ind_members.items():
        pcts = [float(quotes[c].get("changePct")) for c in codes if quotes[c].get("changePct") is not None]
        key = "ind:" + ind
        boards[key] = {"key": key, "code": key, "name": ind, "type": "industry",
                       "changePct": round(sum(pcts) / len(pcts), 3) if pcts else None,
                       "n": len(codes), "alias": False, "aliasOf": "", "_members": [{"code": c, "name": (bmap.get(c) or {}).get("name") or (quotes[c].get("name") or "")} for c in codes]}
    # member quotes + reverse
    stock = {}
    for key, meta in boards.items():
        rows = []
        for m in meta.get("_members") or []:
            c = m.get("code")
            q = quotes.get(c) or {}
            rows.append({"code": c, "name": m.get("name") or q.get("name") or "",
                         "price": q.get("price"), "changePct": q.get("changePct"),
                         "amount": q.get("amount"), "turnoverRate": q.get("turnoverRate")})
        rows.sort(key=lambda r: -(r.get("changePct") if r.get("changePct") is not None else -9e9))
        meta["members"] = rows
        meta.pop("_members", None)
        meta["n"] = len(rows)
        for r in rows:
            c = r.get("code")
            if not c:
                continue
            stock.setdefault(c, {"industry": None, "sectors": [], "concepts": []})
            if meta["type"] == "concept" and not meta["alias"]:
                stock[c]["concepts"].append(key)
            elif meta["type"] == "sector" and not meta["alias"]:
                stock[c]["sectors"].append(key)
            elif meta["type"] == "industry":
                stock[c]["industry"] = key
    # trim member rows in stock profile
    profile = {}
    for c, s in stock.items():
        def meta_list(keys):
            out = []
            for k in keys:
                m = boards.get(k)
                if not m: continue
                out.append({x: m.get(x) for x in ("key", "code", "name", "type", "changePct", "n")})
            out.sort(key=lambda x: -(x.get("changePct") if x.get("changePct") is not None else -9e9))
            return out
        profile[c] = {"industry": (boards.get(s["industry"]) or {}).get("key"),
                      "sectors": meta_list(s["sectors"]),
                      "concepts": meta_list(s["concepts"])}
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "date": rank_doc.get("date") or "",
           "concept_date": concept_doc.get("trade_date") or "",
           "boards": boards, "stocks": profile}
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[taxonomy] {len(boards)} boards, {len(profile)} stocks -> {OUT} ({OUT.stat().st_size/1e6:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
