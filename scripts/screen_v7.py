#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地 v7 选股（供 DSH 「量化看盘」插件调用）。

默认参数 = config/v7.py（放量突破、涨幅>6%、量比>1.2、行业5日强度≥1%、1仓…），
所有条件都可通过 JSON 入参覆盖，便于面板里逐项调整。

用法：
  python scripts/screen_v7.py --input in.json --output out.json
入参（都可缺省）：
  pct_min, pct_max, vol_ratio_min, mkt_max_yi, amt_min_wan,
  require_ma28(bool), sector_gate_pct, exclude_st(bool),
  type(B), max_pick(int), rank(sector|gain), as_of(YYYYMMDD)
"""
from __future__ import annotations
import argparse, json, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config import v7 as V7  # noqa: E402


def build_args(p: dict) -> list[str]:
    """UI 驱动：**只有勾选/填写的条件生效**，未提供的限制一律放宽（不再回退到 v7 默认全套）。"""
    strict = bool(p.get("strict", False))
    def pick(key, default_ui, default_cfg):
        if key in p and p[key] not in (None, ""):
            return p[key]
        return default_ui if strict else default_cfg

    pct_min = pick("pct_min", 0.0, V7.PCT_B)
    vol_min = pick("vol_ratio_min", 1.0, V7.VOL_B)
    require_ma28 = 1 if pick("require_ma28", False, bool(V7.ENTRY_MA28)) else 0
    align = 1 if pick("require_sector_bull", False, bool(V7.ALIGN_MODE)) else 0
    concept = 1 if pick("require_concept", False, bool(V7.CONCEPT_MODE)) else 0
    sec_gate = pick("sector_gate_pct", -99.0, V7.MIN_SEC_RET5)
    max_pick = int(pick("max_pick", 3, V7.MAX_POS))
    rank = str(pick("rank", "gain", V7.RANK))
    mkt_max = float(pick("mkt_max_yi", 1e9, V7.MAX_MV_YI))
    amt_min_wan = float(pick("amt_min_wan", 0.0, V7.MIN_AMT / 1e4))
    args = [
        "--types", str(p.get("type") or V7.TYPES),
        "--pct-b", str(pct_min),
        "--pct-max", str(p.get("pct_max", V7.PCT_MAX)),
        "--vol-b", str(vol_min),
        "--entry-ma28", str(require_ma28),
        "--align-mode", str(align),
        "--concept-mode", str(concept),
        "--min-sec-ret5", str(sec_gate),
        "--max-mv", str(mkt_max),
        "--min-amt", str(amt_min_wan * 1e4),
        "--max-pos", str(max(1, max_pick)),
        "--rank", rank,
        "--sector-rank", str(V7.SECTOR_RANK),
        "--top-sector", str(V7.TOP_SECTOR),
        # ★ 2026-12-05（D3）：`--stop-loss` 已从 pick_v7 删除（选股层不使用，纯空转参数）
    ]
    if p.get("as_of"):
        args += ["--end", str(p["as_of"])]
    return args


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    a = ap.parse_args()
    p = json.loads(Path(a.input).read_text(encoding="utf-8-sig") or "{}")
    cmd = [sys.executable, str(ROOT / "scripts" / "pick_v7.py")] + build_args(p)
    import os as _os
    _env = {**_os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600, env=_env)
    txt = (r.stdout or "").strip()
    start = txt.find("{")
    if r.returncode != 0 and start < 0:
        Path(a.output).write_text(json.dumps(
            {"ok": False, "error": (r.stderr or "")[-600:]}, ensure_ascii=False), encoding="utf-8")
        return 2
    # ★ 优先用 pick_v7 落盘的 JSON（UTF-8，含中文名），避免 stdout 在 Windows 控制台编码下乱码
    data = None
    _json_path = ROOT / "reports" / "pick_v7.json"
    if _json_path.exists():
        try:
            data = json.loads(_json_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            data = None
    if data is None:
        try:
            data = json.loads(txt[start:])
        except json.JSONDecodeError:
            data = {"ok": False, "error": "pick_v7 输出无法解析", "raw": txt[-400:]}
    cands = data.get("candidates") or []
    out = {
        "ok": True,
        "engine": "v7-local",
        "as_of": data.get("date"),
        "market": data.get("market"),
        "strict": bool(p.get("strict", False)),
        "conditions": {
            "type": p.get("type", V7.TYPES),
            "pct_min": p.get("pct_min", V7.PCT_B),
            "vol_ratio_min": p.get("vol_ratio_min", V7.VOL_B),
            "mkt_max_yi": p.get("mkt_max_yi", V7.MAX_MV / 1e8),
            "amt_min_wan": p.get("amt_min_wan", V7.MIN_AMT / 1e4),
            "sector_gate_pct": p.get("sector_gate_pct", V7.MIN_SEC_RET5),
            "rank": p.get("rank", V7.RANK),
            "max_pick": p.get("max_pick", V7.MAX_POS),
        },
        "count": len(cands),
        "picks": [
            {
                "ts_code": c.get("code"), "name": c.get("name"),
                "pct": c.get("pct"), "amt_yi": c.get("amt_yi"),
                "sector": c.get("sector"), "sector_5d": c.get("sector_5d"),
                "sector_etf": c.get("sector_etf"), "sector_etf_code": c.get("sector_etf_code"),
                "concepts": c.get("concepts"), "type": c.get("type"),
                "gain_since_low": c.get("gain_since_low"),
            }
            for c in cands
        ],
        "command": " ".join(cmd[1:]),
    }
    Path(a.output).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"count": out["count"], "as_of": out["as_of"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
