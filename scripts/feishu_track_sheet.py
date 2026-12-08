#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""推荐追踪表 v2：按「盘前/盘中」区分买入价语义，写本地 XLSX + 飞书表格。

买入价语义（用户 2026-11-16 定义）：
  - 盘前推荐（08:05 / 非交易日）：买入价 = 建仓日（下一交易日）**开盘价**
  - 盘中推荐（intraday）：买入价 = **推荐时获取的实时价**（pick 产物里订单行的 last_close 字段）
  - 当前价 = 最新实时价（已平仓则显示退出价）

状态：待建仓（建仓日未到）/ 持仓 / 已平仓（建仓日 + 3 个交易日后开盘退出）。
去重：同一 (基准日, 代码) 只保留**最早**一次推荐（对应系统「以盘前首次推送为准」）。

用法：
  python scripts/feishu_track_sheet.py            # 只生成本地 XLSX
  python scripts/feishu_track_sheet.py --update   # 同时写入飞书表格（config/feishu_sheet.json）
  python scripts/feishu_track_sheet.py --create   # 首次建飞书表格
"""
from __future__ import annotations

import json
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"
PICK_DIR = ROOT / "data" / "live"
OUT_DIR = ROOT / "data" / "track"
FEISHU_CFG = ROOT / "config" / "feishu_sheet.json"
DSH_CFG = Path("C:/Users/chmx0/.dsh/profiles/desktop/cordis.patch.yml")
HOLD_DAYS = 3
MAX_PICKS = 60

#: ★ 2026-11-18（用户口径）：追踪表**只保留盘前推荐**。
#:   盘中/盘后重跑不再进表（它们的买入价是快照价，与「盘前开盘价」口径不同，
#:   混在一起会让统计无法对齐）。
ONLY_PREOPEN = True
#: 起始建仓日：早于此日的历史记录不再展示（用户口径：只保留 11-17 起的盘前推荐）。
KEEP_FROM_ENTRY = "20261117"

HEADER = ["推荐时间", "推荐类型", "基准日", "建仓日", "代码", "名称", "题材", "推荐依据（新闻/梯队）",
          "买入价", "买入价来源", "现价", "浮动%", "持有交易日", "状态", "退出日", "退出价", "实现%"]

#: 把题材来源与新闻样本压成一行，便于在表里直接看「凭什么推它」（2026-11-17 用户要求）。
BASIS_MAX = 150


def basis_text(m):
    """题材 dict → 一行人类可读的依据。缺字段一律降级为空串，不编造。"""
    if not m:
        return ""
    src = str(m.get("source") or "")
    try:
        nc = int(m.get("news_count") or 0)
        ns = int(m.get("news_strong") or 0)
    except (TypeError, ValueError):
        nc = ns = 0
    samples = [str(x).strip().replace("\n", " ") for x in (m.get("samples") or []) if str(x).strip()]
    if samples:
        txt = "；".join(s[:52] for s in samples[:2])
        return (txt + "（%s·%d条/强%d）" % (src or "消息", nc, ns))[:BASIS_MAX]
    if src == "市场题材":
        return ("市场题材·概念涨幅 %s%%（成分 %s）" % (m.get("market_pct"), m.get("market_members")))[:BASIS_MAX]
    if src in ("涨停梯队", "实时涨停"):
        return ("%s（无舆情）" % src)[:BASIS_MAX]
    return (src or "")[:BASIS_MAX]

TYPE_CN = {"preopen": "盘前", "intraday": "盘中", "closed": "盘后",
           "non_trading": "盘前(非交易日)"}
#: 同一 (基准日, 代码) 有多份产物时，代表记录按这个优先级取：
#: 盘前（正式推送）> 盘前(非交易日预演) > 盘中 > 盘后（前一晚的探索性重跑）。
#: 否则 11-10 08:09 的盘前推送会被 11-09 22:15 的盘后重跑顶掉，看起来「没有盘前推荐」。
TYPE_PRIORITY = {"preopen": 0, "non_trading": 1, "intraday": 2, "closed": 3}


def _num(v, d=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def trade_days():
    try:
        import tushare as ts
        from config.settings import tushare_token
        pro = ts.pro_api(tushare_token())
        cal = pro.trade_cal(exchange="SSE", start_date="20250901", end_date="20261231")
        days = sorted(str(x) for x in cal[cal["is_open"] == 1]["cal_date"])
        if days:
            return days
        # ★ 2026-11-18：Tushare **配额用尽时返回空表**（不抛异常），旧实现会返回空日历
        #   ⇒ 持有天数/退出日全算错。空表时回落到本地行情缓存的日期。
        print("[track] ⚠ 交易日历接口返回空 ⇒ 用本地行情缓存日期兜底", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[track] ⚠ 交易日历取数失败（{type(e).__name__}）⇒ 用本地缓存兜底",
              file=sys.stderr)
    mkt = _market()
    days = sorted(mkt)
    # ★ 2026-11-18：接口不可用时，用**实时快照的 quote_ts** 确认今天是否真的开过盘
    #   （缓存只到昨天；不补今天 ⇒ 今天的建仓/退出全算错）。
    today = datetime.now().strftime("%Y%m%d")
    if days and today > days[-1]:
        try:
            from datahub.realtime import fetch_quotes
            q, _ = fetch_quotes(["000001.SH"])
            ts = str((next(iter(q.values())) or {}).get("quote_ts") or "")
            if ts[:8] == today:
                days.append(today)
        except Exception as e:  # noqa: BLE001
            print(f"[track] ⚠ 无法用实时快照确认今日是否交易日（{type(e).__name__}）",
                  file=sys.stderr)
    return days


_MKT = None


def _market():
    global _MKT
    if _MKT is None:
        import pickle
        _MKT = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    return _MKT


def next_td(days, after):
    for d in days:
        if d > after:
            return d
    return ""


def td_index(days, d):
    try:
        return days.index(d)
    except ValueError:
        return -1


def load_records():
    # ★ 2026-11-17：同一 as_of 的盘前/盘后运行可能因「新闻仍在写入」而多次出结果
    #   （实测 11-16 21:58 / 22:25 / 22:37 三次跑出 江苏有线 / 海立股份 / TCL智家，
    #    对应 news_rows 2992 / 3098 / 3133 —— 数据不是同一份）。
    #   这里只保留「输入最完整」的那一次（news_rows 最大；并列取最晚生成），
    #   盘中运行不参与该过滤：不同时刻的盘中快照本就允许并存。
    files = sorted(PICK_DIR.glob("pick_*.json"))
    files = [f for f in files if f.name.split("_")[1].isdigit() and "intent" not in f.name]
    files = files[-MAX_PICKS:]
    loaded = []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = ((d.get("action") or {}).get("orders") or {}).get("rows") or []
        if not rows:
            continue
        ts = (d.get("result") or {}).get("theme_source") or {}
        loaded.append((f, str(((d.get("regime") or {}).get("moment")) or ""),
                       str(d.get("as_of") or ""), str(d.get("generated_at") or ""),
                       int(ts.get("news_rows") or 0), rows))
    sealed = {}
    for item in loaded:
        if item[1] in ("preopen", "closed"):
            cur = sealed.get(item[2])
            if cur is None or (item[4], item[3]) > (cur[4], cur[3]):
                sealed[item[2]] = item
    keep = {f.name for f in files}
    drop = []
    for item in loaded:
        if item[1] in ("preopen", "closed") and sealed.get(item[2]) is not item:
            keep.discard(item[0].name)
            drop.append(item[0].name)
    if drop:
        print("[track] 跳过「输入未定稿」的同日重跑:", "、".join(drop))
    files = [f for f in files if f.name in keep]
    recs = {}
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = ((d.get("action") or {}).get("orders") or {}).get("rows") or []
        if not rows:
            continue
        moment = str(((d.get("regime") or {}).get("moment")) or "")
        as_of = str(d.get("as_of") or "")
        gen = str(d.get("generated_at") or "")
        for r in rows:
            code = str(r.get("ts_code") or "")
            if not code:
                continue
            key = (as_of, code)
            _meta = ((d.get("theme_meta") or {}).get("by_theme") or {}).get(str(r.get("theme") or "")) or {}
            rec = {"file": f.name, "as_of": as_of, "gen": gen, "moment": moment,
                   "code": code, "name": r.get("name") or "", "theme": r.get("theme") or "",
                   "basis": basis_text(_meta),
                   "quote_price": _num(r.get("last_close")), "hold_days": r.get("hold_days") or HOLD_DAYS}
            old = recs.get(key)
            rank = (TYPE_PRIORITY.get(moment, 9), gen)
            if old is None or rank < old["rank"]:
                rec["rank"] = rank
                recs[key] = rec
    return sorted(recs.values(), key=lambda x: (x["gen"], x["code"]))


def _ledger_entries() -> dict:
    """台账里的 (代码, 建仓日) → 真实建仓价。

    ★ 2026-11-18：行情缓存是**复权价**，与当日真实成交价不同（TCL智家 8.43 vs 8.39），
    以台账（按下单当日开盘价记录）为准，保证表与台账一致。
    """
    p = ROOT / "data" / "live" / "track_state.json"
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for grp in ("positions", "closed"):
        for it in st.get(grp) or []:
            try:
                out[(str(it.get("code")), str(it.get("entry_date")))] = float(it.get("entry"))
            except (TypeError, ValueError):
                continue
    return out


def _market_started() -> bool:
    """当日是否已开盘（09:30 之后）。开盘前实时快照仍是昨日数据，不能当今日价用。"""
    now = datetime.now()
    return (now.hour, now.minute) >= (9, 30)


def live_quotes(codes):
    if not codes:
        return {}
    try:
        from datahub.realtime import fetch_quotes
        got, fails = fetch_quotes(sorted(set(codes)))
        print("[track] 实时行情", len(got), "/", len(set(codes)), "失败", fails)
        return got
    except Exception as e:  # noqa: BLE001
        print("[track] 实时行情不可用:", type(e).__name__, e, file=sys.stderr)
        return {}


def build_rows():
    days = trade_days()
    mkt = _market()
    recs = load_records()
    today = datetime.now().strftime("%Y%m%d")
    open_days = [d for d in days if d <= today]
    today_td = open_days[-1] if open_days else today
    # ★ 2026-11-23：同一 (基准日, 建仓日) 只保留**优先级最高**的那次运行。
    #   实测 11-20 这天出现两条：11-22 21:03（周日空档预演，非交易日）+ 11-23 09:01（盘前），
    #   两只不同股票。口径是「以盘前首推为准」，空档预演只作参考 ⇒ 表格里不该出现两个。
    _best_rank: dict = {}
    for _r in recs:
        if _r["moment"] in ("intraday",):
            continue
        _ed = (_r["gen"] or "")[:10].replace("-", "") if _r["moment"] == "intraday" else \
            next_td(days, _r["as_of"]) if _r["as_of"] else ""
        _rank = TYPE_PRIORITY.get(_r["moment"], 9)
        _key = (_r["as_of"], _ed)
        if _key not in _best_rank or _rank < _best_rank[_key]:
            _best_rank[_key] = _rank
    quotes = live_quotes([r["code"] for r in recs])
    out = []
    for r in recs:
        if ONLY_PREOPEN and r["moment"] not in ("preopen", "non_trading"):
            continue
        typ = TYPE_CN.get(r["moment"], r["moment"] or "未知")
        gen_day = (r["gen"] or "")[:10].replace("-", "")
        if r["moment"] == "intraday":
            entry_date = gen_day or r["as_of"]
            buy = r["quote_price"]
            src = "盘中快照价"
        else:
            entry_date = next_td(days, r["as_of"]) if r["as_of"] else ""
            buy, src = None, "开盘价"
            if entry_date and entry_date <= today_td:
                q = quotes.get(r["code"]) or {}
                if entry_date == today_td and not _market_started():
                    # ★ 2026-11-18 修：开盘前（<09:30）腾讯快照仍是**昨日**的 OHLC，
                    #   原实现把昨日开盘价当成今日建仓价（实测恒为科技显示 19.19/+4.38%，
                    #   其实那是 11-17 的数据）。未开盘 ⇒ 不写买入价，状态按「待建仓」。
                    buy = None
                elif entry_date == today_td and q.get("open"):
                    buy = _num(q.get("open"))
                else:
                    bar = (mkt.get(entry_date) or {}).get(r["code"]) or {}
                    buy = _num(bar.get("open"))
            elif r["moment"] == "non_trading":
                src = "开盘价"
        # 同一 (基准日, 建仓日)：只留优先级最高的那次运行（盘前 > 空档预演 > 盘后）
        _rank = TYPE_PRIORITY.get(r["moment"], 9)
        if r["moment"] != "intraday" and _rank > _best_rank.get((r["as_of"], entry_date), _rank):
            continue
        if KEEP_FROM_ENTRY and entry_date and entry_date < KEEP_FROM_ENTRY:
            continue
        # 台账里的建仓价优先（复权缓存价 ≠ 当日实际成交价）
        _led = _ledger_entries().get((r["code"], entry_date))
        if _led:
            buy = _led
        q = quotes.get(r["code"]) or {}
        live = _num(q.get("price"))
        exit_date, exit_px = "", None
        if entry_date:
            i0 = td_index(days, entry_date)
            if i0 >= 0 and i0 + HOLD_DAYS < len(days):
                cand = days[i0 + HOLD_DAYS]
                if cand <= today_td:
                    exit_date = cand
                    if cand == today_td:
                        # 当天开盘已过：用实时快照的 open（当日开盘价是确定值）
                        exit_px = _num((quotes.get(r["code"]) or {}).get("open"))
                    if not exit_px:
                        bar = (mkt.get(cand) or {}).get(r["code"]) or {}
                        exit_px = _num(bar.get("open"))
        _not_started = bool(entry_date == today_td and not _market_started())
        if not entry_date or entry_date > today_td or _not_started:
            status = "待建仓"
        elif exit_date:
            status = "已平仓"
        else:
            status = "持仓"
        px = (None if status == "待建仓" else
              (exit_px if status == "已平仓" else (live if live else buy)))
        chg = ((px / buy - 1) * 100) if (px and buy) else None
        held = HOLD_DAYS if status == "已平仓" else 0
        if status != "已平仓" and entry_date and entry_date <= today_td:
            i0, i1 = td_index(days, entry_date), td_index(days, today_td)
            held = max(0, i1 - i0 + 1) if i0 >= 0 and i1 >= 0 else 0
        out.append({"gen": r["gen"], "type": typ, "as_of": r["as_of"], "entry_date": entry_date,
                    "code": r["code"], "name": r["name"], "theme": r["theme"],
                    "basis": r.get("basis") or "",
                    "buy": (round(buy, 3) if buy else None), "src": src,
                    "price": (round(px, 3) if px else None),
                    "chg": (round(chg, 2) if chg is not None else None),
                    "held": held, "status": status, "exit_date": exit_date,
                    "exit": (round(exit_px, 3) if exit_px else None),
                    "realized": (round((exit_px / buy - 1) * 100, 2) if (exit_px and buy) else None)})
    out.sort(key=lambda x: (x["gen"], x["code"]), reverse=True)
    return out


def write_xlsx(rows):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    out = OUT_DIR / ("leader_track_" + ts + ".xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "推荐追踪"
    ws.append(HEADER)
    for c in range(1, len(HEADER) + 1):
        cell = ws.cell(row=1, column=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="3B5BDB")
        cell.alignment = Alignment(horizontal="center")
    for r in rows:
        ws.append([r["gen"], r["type"], r["as_of"], r["entry_date"], r["code"], r["name"],
                   r["theme"], r["basis"], r["buy"], r["src"], r["price"], r["chg"], r["held"],
                   r["status"], r["exit_date"], r["exit"], r["realized"]])
    for col, width in enumerate([20, 10, 11, 11, 11, 12, 12, 46, 9, 12, 9, 9, 11, 10, 11, 9, 9], 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = "A2"
    wb.save(out)
    return out


def _app_creds():
    import re
    txt = DSH_CFG.read_text(encoding="utf-8")
    pat = r"(cli_[a-z0-9]+):\s*\n\s*name:[^\n]*\n\s*appSecret:\s*(\S+)"
    m = re.search(pat, txt)
    return (m.group(1), m.group(2)) if m else (None, None)


def _api(url, payload=None, token=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except ValueError:
            return e.code, {}


def tenant_token():
    app_id, secret = _app_creds()
    st, res = _api("https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
                   {"app_id": app_id, "app_secret": secret})
    return res.get("tenant_access_token")


def push_values(token, cfg, rows):
    url = ("https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/"
           + cfg["spreadsheet_token"] + "/values_batch_update")
    values = [HEADER] + [[r["gen"], r["type"], r["as_of"], r["entry_date"], r["code"], r["name"],
                          r["theme"], r["basis"], r["buy"], r["src"], r["price"], r["chg"], r["held"],
                          r["status"], r["exit_date"], r["exit"], r["realized"]] for r in rows]
    n = max(len(values), 60)
    # ★ 必须把「历史遗留行」擦掉：只写前 k 行时，旧版本留下的行会残留在下面，
    #   列数变化后还会错位（实测 v1 的 14 列行残留成 16 列，看起来像持有天数算错）。
    values = values + [[""] * len(HEADER) for _ in range(n - len(values))]
    payload = {"valueRanges": [{"range": cfg["sheet_id"] + "!A1:Q" + str(n), "values": values}]}
    st, res = _api(url, payload, token)
    # 更新时间戳单独写一格：写失败不应影响主表数据
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        _api(url, {"valueRanges": [{"range": cfg["sheet_id"] + "!R1:R1",
                                   "values": [["更新于 " + stamp]]}]}, token)
    except Exception as e:  # noqa: BLE001
        print("[track] 更新时间戳失败:", type(e).__name__, file=sys.stderr)
    return st, res


def _sheet_ids(token, spreadsheet_token):
    """列出表格里真实存在的 sheet_id。飞书在页签被删除后仍接受用旧 id 的写入请求，
    只是回 90215 sheetId not found —— 只有主动查一次才能提前发现。"""
    st, q = _api("https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/"
                 + spreadsheet_token + "/sheets/query", None, token)
    if (q or {}).get("code") != 0:
        return None
    return [s.get("sheet_id") for s in ((q.get("data") or {}).get("sheets") or [])]


def main():
    mode = "xlsx"
    if "--create" in sys.argv:
        mode = "create"
    elif "--update" in sys.argv:
        mode = "update"
    rows = build_rows()
    out = write_xlsx(rows)
    print("本地表:", out, "行数:", len(rows))
    for r in rows[:10]:
        print(" ", r["gen"][:16], r["type"], r["code"], r["name"], r["status"],
              "买", r["buy"], r["src"], "现", r["price"],
              ("%+.2f%%" % r["chg"]) if r["chg"] is not None else "")
    if mode == "xlsx":
        return 0
    token = tenant_token()
    if not token:
        print("飞书鉴权失败", file=sys.stderr)
        return 3
    if mode == "create" and not FEISHU_CFG.exists():
        st, res = _api("https://open.feishu.cn/open-apis/sheets/v3/spreadsheets",
                       {"title": "龙头量化·推荐追踪"}, token)
        if res.get("code") != 0:
            print("建表失败:", res.get("code"), str(res.get("msg"))[:200])
            return 4
        sp = res["data"]["spreadsheet"]
        cfg = {"spreadsheet_token": sp["spreadsheet_token"], "url": sp.get("url") or ""}
        st, q = _api("https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/"
                     + cfg["spreadsheet_token"] + "/sheets/query", None, token)
        sheets = ((q.get("data") or {}).get("sheets") or [])
        cfg["sheet_id"] = sheets[0].get("sheet_id") if sheets else ""
        FEISHU_CFG.parent.mkdir(parents=True, exist_ok=True)
        FEISHU_CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        print("已建表:", cfg["url"])
    cfg = json.loads(FEISHU_CFG.read_text(encoding="utf-8"))

    # ★ 2026-12-08 审计（F2）：config 里的 sheet_id 指向的页签已不存在。
    #   原因：2026-12-06 把飞书表格合并成 6 个页签时，旧的「龙头追踪」页签被删，
    #   但 config/feishu_sheet.json 没跟着改，Windows 每 5 分钟任务照旧写入
    #   ⇒ 每 5 分钟返回 90215 sheetId not found、退出码 5，而没人看得见。
    _ids = _sheet_ids(token, cfg["spreadsheet_token"])
    if _ids is None:
        print("[track] ✗ 无法列出页签（飞书 API 返回异常），本轮不写表", file=sys.stderr)
        return 5
    if cfg.get("sheet_id") not in _ids:
        _msg = (f"config 的 sheet_id={cfg.get('sheet_id')!r} 在表格 `{cfg['spreadsheet_token']}` 中不存在"
                f"（现有 {len(_ids)} 个页签：{', '.join(_ids)}）；该页签很可能在表格合并时被删除。")
        if mode == "create":
            # 重建到**独立**表格，不往已合并的 6 页签主表里塞第 7 个页签
            st, res = _api("https://open.feishu.cn/open-apis/sheets/v3/spreadsheets",
                           {"title": "龙头量化·推荐追踪"}, token)
            if res.get("code") != 0:
                print(f"[track] ✗ {_msg}", file=sys.stderr)
                print("         重建独立表也失败:", res.get("code"), str(res.get("msg"))[:160],
                      file=sys.stderr)
                return 4
            sp = res["data"]["spreadsheet"]
            ncfg = {"spreadsheet_token": sp["spreadsheet_token"], "url": sp.get("url") or ""}
            _nids = _sheet_ids(token, ncfg["spreadsheet_token"]) or []
            ncfg["sheet_id"] = _nids[0] if _nids else ""
            FEISHU_CFG.write_text(json.dumps(ncfg, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[track] 已重建独立追踪表：{ncfg['url']}（sheet_id={ncfg['sheet_id']}）")
            cfg = ncfg
        else:
            print(f"[track] ✗ {_msg}", file=sys.stderr)
            print("[track]   处置二选一："
                  "① 重建独立追踪表 `python scripts/feishu_track_sheet.py --create`；"
                  "② 该功能是旧代次的盘前推荐追踪，已不在现行 6 页签结构内 ⇒ 直接停用该定时任务。",
                  file=sys.stderr)
            return 5

    st, res = push_values(token, cfg, rows)
    print("写表:", st, res.get("code"), str(res.get("msg"))[:160], cfg.get("url"))
    return 0 if res.get("code") == 0 else 5


if __name__ == "__main__":
    raise SystemExit(main())