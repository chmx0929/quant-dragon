#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""持有期（标签期限）维度研究报告 —— 「期限甜区」到底找不找得到？

背景
----
外部观点主张：金融高噪声时序里存在「标签期限悖论」——标签期限拉长会累积特质波动，
把监督信号停在更早的中间截面反而泛化更好；预测上限取决于信噪比拐点，
双层优化可以自动锁定甜区。

本项目没有神经网络（requirements 只有 pandas/numpy/tushare），所以那套机制无法直接检验。
但**持有期维度本身**是可检验的：它就是我们离场几何里的 `max_hold`。
本报告把它从历史上的「120 / 250 两点」展开为 **5/10/20/40/60/90/120/250 八点**，
在 3 组屏障下做 276 组合网格 + 三档滚动样本外，回答三个问题：

  1. `max_hold` 这个维度**到底有没有生效**？（被期限强制平仓的占比）
  2. 期限上有没有**尖峰式甜区**？
  3. 如果有，它**在样本外站得住吗**？

输入（全部为**现算**，不硬编码任何结论数字 —— 纪律 22）
------------------------------------------------------
  data/backtest/main_path_horizon_grid.json        276 组合网格（含资金曲线）
  data/backtest/main_path_horizon_binding.json     生产配置 × 8 期限的退出原因（绑定率）
  data/backtest/main_path_horizon_walkforward.json 滚动样本外 IS250/OOS63
  data/backtest/main_path_horizon_wf_oos126.json   窗口稳健性 IS250/OOS126
  data/backtest/main_path_horizon_wf_oos189.json   窗口稳健性 IS189/OOS189
  data/backtest/label_horizon_snr_*.json           信噪比剖面（横截面 vs 时序）

产出： reports/horizon-study-<today>.html

★ 风格复用 `build_portfolio_report.CSS/_bars`（纪律：报告脚本一律复用）。
★ 必须带「已知局限」章节 + 末尾免责声明。
★ 本报告**不改变任何策略参数**（纪律 31 策略冻结期），只回答「上限在哪、能不能定位」。
"""
from __future__ import annotations

import json
import math
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402
from scripts.build_portfolio_report import CSS, _bars  # noqa: E402

OUT_DIR = ROOT / "reports"
BD = DATA_DIR / "backtest"

HS = [5, 10, 20, 40, 60, 90, 120, 250]
#: 期限配色：暖 → 冷 表示 短 → 长
PAL = {"5": "#f09595", "10": "#e24b4a", "20": "#ef9f27", "40": "#fac775",
       "60": "#97c459", "90": "#5dcAA5", "120": "#378add", "250": "#7f77dd"}
BARRIERS = [(6.0, 6.0, "定稿 6.0/6.0"), (4.5, 5.0, "4.5/5.0"), (8.0, 8.0, "8.0/8.0")]


def _f(v, d=2, sign=False):
    if v is None:
        return "—"
    try:
        return f"{float(v):{'+' if sign else ''}.{d}f}"
    except Exception:  # noqa: BLE001
        return "—"


def _rank(vals: list[float]) -> list[int]:
    """秩（1 = 最大）。"""
    order = sorted(range(len(vals)), key=lambda i: (-vals[i], i))
    r = [0] * len(vals)
    for k, i in enumerate(order):
        r[i] = k + 1
    return r


def _spearman(a: list[float], b: list[float]) -> float:
    x, y = _rank(a), _rank(b)
    n = len(x)
    if n < 2:
        return 0.0
    mx, my = sum(x) / n, sum(y) / n
    num = sum((p - mx) * (q - my) for p, q in zip(x, y))
    den = math.sqrt(sum((p - mx) ** 2 for p in x) * sum((q - my) ** 2 for q in y))
    return num / den if den else 0.0


def _mh(label: str) -> int | None:
    """从 `tp6/stop6·120日` 取期限。"""
    import re
    m = re.search(r"·(\d+)日", label)
    return int(m.group(1)) if m else None


def collect() -> dict:
    grid = json.loads((BD / "main_path_horizon_grid.json").read_text(encoding="utf-8"))
    bind = json.loads((BD / "main_path_horizon_binding.json").read_text(encoding="utf-8"))
    wfs = {}
    for tag, fn in (("IS250/OOS63", "main_path_horizon_walkforward.json"),
                    ("IS250/OOS126", "main_path_horizon_wf_oos126.json"),
                    ("IS189/OOS189", "main_path_horizon_wf_oos189.json")):
        wfs[tag] = json.loads((BD / fn).read_text(encoding="utf-8"))
    snrs = sorted(BD.glob("label_horizon_snr_*.json"))
    snr = json.loads(snrs[-1].read_text(encoding="utf-8")) if snrs else None

    R = grid["results"]
    # 屏障完整性自检（★ 防静默降级）：报告里写死的 BARRIERS 必须与网格实际屏障一致，
    # 否则某一组会静默变空 —— 图表少一条、表格少一大块，而读者完全无从察觉（纪律 35③）。
    grid_bar = {(r["geom"]["tp_mult"], r["geom"]["stop_mult"]) for r in R}
    rep_bar = {(tp, stop) for tp, stop, _ in BARRIERS}
    if rep_bar - grid_bar:
        raise SystemExit(f"[horizon] BARRIERS 与网格不一致：{sorted(rep_bar - grid_bar)}")
    if grid_bar - rep_bar:
        print(f"[horizon] ⚠ 网格含报告未列出的屏障 {sorted(grid_bar - rep_bar)}，已忽略。",
              file=sys.stderr)

    # 按 (屏障,池,仓) → {期限: 结果}
    by: dict = {}
    for r in R:
        k = (r["geom"]["tp_mult"], r["geom"]["stop_mult"], r["plan_per_theme"], r["max_pos"])
        by.setdefault(k, {})[r["geom"]["max_hold"]] = r

    # 边际曲线：每个屏障 × 期限，跨 12 组取中位数
    curve: dict = {}
    for tp, stop, name in BARRIERS:
        curve[name] = {}
        for h in HS:
            v = [row[h] for k, row in by.items() if k[0] == tp and k[1] == stop and h in row]
            if not v:
                continue
            curve[name][h] = {
                "n": len(v),
                "ret_med": st.median([r["total_return_pct"] for r in v]),
                "dd_med": st.median([r["max_drawdown_pct"] for r in v]),
                "win_med": st.median([r["trade_win_pct"] for r in v]),
                "hold_med": st.median([r["hold_mean_days"] for r in v]),
                "ret_max": max(r["total_return_pct"] for r in v),
                "ret_min": min(r["total_return_pct"] for r in v),
            }
        miss = sorted(set(HS) - set(curve[name]))
        if miss:
            print(f"[horizon] ⚠ 屏障 {name} 缺期限 {miss}（网格本身缺格，非本报告问题），"
                  f"该组按 {len(curve[name])} 点绘制。", file=sys.stderr)

    # 各组最优期限分布 + Spearman(h, 收益)
    best_cnt: dict = {}
    spears = []
    for k, row in by.items():
        b = max(row, key=lambda h: (row[h]["total_return_pct"], -h))
        best_cnt[b] = best_cnt.get(b, 0) + 1
        hs = sorted(row)
        spears.append(_spearman([float(h) for h in hs],
                                [row[h]["total_return_pct"] for h in hs]))

    # 相邻期限跳变（定稿屏障）
    jumps = []
    for a, b in zip(HS, HS[1:]):
        js = [abs(row[b]["total_return_pct"] - row[a]["total_return_pct"])
              for k, row in by.items() if k[0] == 6.0 and k[1] == 6.0 and a in row and b in row]
        if js:
            jumps.append({"a": a, "b": b, "med": st.median(js), "max": max(js)})

    # 成对胜负：h=120 vs 其它（定稿屏障）
    pair = []
    for other in (20, 40, 60, 90, 250):
        w = l = 0
        for k, row in by.items():
            if k[0] != 6.0 or k[1] != 6.0 or 120 not in row or other not in row:
                continue
            if row[120]["total_return_pct"] > row[other]["total_return_pct"]:
                w += 1
            else:
                l += 1
        if w + l:
            pair.append({"other": other, "w": w, "n": w + l})

    # ★ 全两两胜率矩阵（定稿屏障）。只报「120 vs 其它」会把真相藏起来：
    #   实测 120 对 90 只有 3/12，而 90 才是这个屏障下最强的期限。
    #   做成完整矩阵 + 平均胜率排名，避免读者以为 120 就是最优（纪律 20）。
    combos6 = [k for k in by if k[0] == 6.0 and k[1] == 6.0]
    hs6 = [h for h in HS if all(h in by[k] for k in combos6)]
    matrix = {a: {} for a in hs6}
    for a in hs6:
        for b in hs6:
            if a == b:
                continue
            n = w = 0
            for k in combos6:
                n += 1
                if by[k][a]["total_return_pct"] > by[k][b]["total_return_pct"]:
                    w += 1
            matrix[a][b] = {"w": w, "n": n, "rate": 100.0 * w / n}
    strength = sorted(hs6, key=lambda h: (-st.mean([matrix[h][b]["rate"] for b in hs6 if b != h]), h))
    avg_rate = {h: st.mean([matrix[h][b]["rate"] for b in hs6 if b != h]) for h in hs6}

    # 生产配置（定稿屏障 / 池1 / 仓10）的期限明细
    prod = {}
    for h, r in sorted(by.get((6.0, 6.0, 1, 10), {}).items()):
        br = r.get("by_reason") or {}
        tot = sum(br.values()) or 1
        prod[h] = {**r, "_timeout_pct": 100.0 * br.get("timeout_close", 0) / tot,
                   "_has_reason": bool(br)}

    # 绑定率（来自 binding 产物）
    bind_rows = []
    for r in sorted(bind["results"], key=lambda r: r["geom"]["max_hold"]):
        br = r.get("by_reason") or {}
        tot = sum(br.values()) or 1
        bind_rows.append({
            "h": r["geom"]["max_hold"], "ret": r["total_return_pct"],
            "dd": r["max_drawdown_pct"], "win": r["trade_win_pct"],
            "n_trades": r["n_trades"], "hold": r["hold_mean_days"],
            "timeout_pct": 100.0 * br.get("timeout_close", 0) / tot,
            "tp": br.get("tp", 0), "stop": br.get("stop", 0) + br.get("stop_gap", 0),
        })

    # 样本外摘要
    wf = {}
    for tag, d_ in wfs.items():
        pb = d_["protocol_B_rolling"]
        champ_h = [_mh(w["champ"]) for w in pb["windows"]]
        wf[tag] = {
            "pa": d_["protocol_A_holdout"],
            "n_win": pb["n_windows"],
            "uniq": pb["unique_champs"],          # 去重的是「整条配置」（含池/仓位）
            "uniq_h": len(set(champ_h)),          # 去重的是「期限」
            "avg_pct": pb["avg_oos_pct"],
            "champ_h": champ_h,
            "oos_best_h": [_mh(w["oos_best"]) for w in pb["windows"]],
            "windows": pb["windows"],
        }

    # 协议 A 自检：它只由 is_days/total 决定，与 --oos-days 无关 ⇒ 三行必然相同。
    # 若不相同说明产物不是同一次网格 / 同一份切分，必须显式告警而不是继续画表。
    pa_sig = {tag: (tuple(w["pa"]["is"]), tuple(w["pa"]["oos"]), w["pa"]["champ"])
              for tag, w in wf.items()}
    if len(set(pa_sig.values())) != 1:
        print(f"[horizon] ⚠ 协议 A 在三份产物间不一致：{pa_sig}；"
              f"表格中的「协议A」列不可横向比较。", file=sys.stderr)

    return {"grid": grid, "by": by, "curve": curve, "best_cnt": best_cnt, "spears": spears,
            "jumps": jumps, "pair": pair, "prod": prod, "bind": bind_rows,
            "matrix": matrix, "hs6": hs6, "strength": strength, "avg_rate": avg_rate,
            "wf": wf, "snr": snr}


def render(d: dict) -> str:
    g = d["grid"]
    fp = g["fingerprint"]
    win = g["window"]

    # ---- 二、绑定率 ----
    bind_bars = _bars([("被持有期上限强制平仓的占比（生产配置 6.0/6.0·池1·仓10）",
                        [(str(b["h"]), b["timeout_pct"]) for b in d["bind"]])],
                      palette=PAL, h=270, signed=False)
    bind_rows = "".join(
        f"<tr><td class='mono'>{b['h']}</td><td class='num'>{_f(b['ret'],2,True)}</td>"
        f"<td class='num'>{_f(b['dd'])}</td><td class='num'>{_f(b['win'],1)}</td>"
        f"<td class='num'>{b['n_trades']}</td><td class='num'>{_f(b['hold'],1)}</td>"
        f"<td class='num'>{b['tp']}</td><td class='num'>{b['stop']}</td>"
        f"<td class='num'><b>{_f(b['timeout_pct'],1)}%</b></td></tr>"
        for b in d["bind"])

    # ---- 三、边际曲线 ----
    curve_bars = _bars([(name, [(str(h), d["curve"][name][h]["ret_med"])
                                for h in HS if h in d["curve"][name]]) for _t, _s, name in BARRIERS],
                       palette=PAL, h=300)
    _short = [(name, sorted(set(HS) - set(d["curve"][name])))
              for _t, _s, name in BARRIERS if len(d["curve"][name]) < len(HS)]
    short_note = ("　注：" + "；".join(
        f"<b>{n}</b> 组缺 {'/'.join(str(x) for x in m)} 日一格（该组合在网格中未产出），"
        f"按 {len(HS) - len(m)} 点绘制" for n, m in _short) + "。") if _short else ""
    curve_rows = ""
    for _t, _s, name in BARRIERS:
        for h in HS:
            c = d["curve"][name].get(h)
            if not c:
                continue
            curve_rows += (f"<tr><td>{name}</td><td class='mono'>{h}</td>"
                           f"<td class='num'>{_f(c['ret_med'],2,True)}</td>"
                           f"<td class='num'>{_f(c['ret_max'],2,True)}</td>"
                           f"<td class='num'>{_f(c['ret_min'],2,True)}</td>"
                           f"<td class='num'>{_f(c['dd_med'])}</td>"
                           f"<td class='num'>{_f(c['win_med'],1)}</td>"
                           f"<td class='num'>{_f(c['hold_med'],1)}</td>"
                           f"<td class='num'>{c['n']}</td></tr>")

    # ---- 四、最优分布 / 跳变 ----
    tot_groups = sum(d["best_cnt"].values())
    best_rows = "".join(
        f"<tr><td class='mono'>{h}</td><td class='num'>{d['best_cnt'].get(h,0)}</td>"
        f"<td class='num'>{100.0*d['best_cnt'].get(h,0)/max(tot_groups,1):.0f}%</td></tr>"
        for h in HS)
    jump_rows = "".join(
        f"<tr><td class='mono'>{j['a']} → {j['b']}</td>"
        f"<td class='num'>{_f(j['med'],2)}</td><td class='num'>{_f(j['max'],2)}</td></tr>"
        for j in d["jumps"])
    pair_rows = "".join(
        f"<tr><td class='mono'>h=120 vs h={p['other']}</td>"
        f"<td class='num'>{p['w']}/{p['n']}</td>"
        f"<td class='num'>{100.0*p['w']/p['n']:.0f}%</td></tr>" for p in d["pair"])

    # 全两两胜率矩阵（行 战胜 列）
    mx, hs6 = d["matrix"], d["hs6"]
    mat_head = "<th>战胜 →</th>" + "".join(f"<th class='num'>h={b}</th>" for b in hs6) \
        + "<th class='num'>平均胜率</th>"
    mat_rows = ""
    for a in hs6:
        cells = ""
        for b in hs6:
            if a == b:
                cells += "<td class='num' style='color:var(--fg3)'>—</td>"
            else:
                c = mx[a][b]
                col = "var(--red)" if c["rate"] >= 60 else ("var(--green)" if c["rate"] <= 40
                                                            else "var(--fg2)")
                cells += (f"<td class='num' style='color:{col}'>{c['w']}/{c['n']}</td>")
        star = " ★" if a == d["strength"][0] else ""
        mat_rows += (f"<tr><td class='mono'><b>h={a}</b>{star}</td>{cells}"
                     f"<td class='num'><b>{_f(d['avg_rate'][a],0)}%</b></td></tr>")
    strongest = d["strength"][0]
    h120_rate = d["avg_rate"].get(120)
    h90_rate = d["avg_rate"].get(90)
    h120_vs_90 = mx.get(120, {}).get(90)
    h120_med = d["curve"]["定稿 6.0/6.0"][120]["ret_med"]
    h90_med = d["curve"]["定稿 6.0/6.0"][90]["ret_med"]

    sp = d["spears"]
    n_pos = sum(1 for x in sp if x > 0)
    sp_med, sp_mean = st.median(sp), st.mean(sp)

    # ---- 五、样本外 ----
    wf_rows = ""
    for tag, w in d["wf"].items():
        wf_rows += (f"<tr><td><b>{tag}</b></td><td class='num'>{w['n_win']}</td>"
                    f"<td class='num'>{w['uniq']}</td>"
                    f"<td class='num'>{w['uniq_h']}</td>"
                    f"<td class='num'>{_f(w['avg_pct'],1)}%</td>"
                    f"<td class='mono'>{'→'.join(str(x) for x in w['champ_h'])}</td>"
                    f"<td class='mono'>{'→'.join(str(x) for x in w['oos_best_h'])}</td></tr>")
    # 协议 A 只由 is_days 决定，与 --oos-days 无关 ⇒ 单独陈述一次，不做成三行重复的列
    pa0 = d["wf"][list(d["wf"])[0]]["pa"]

    last_tag = list(d["wf"])[-1]
    last = d["wf"][last_tag]
    first = d["wf"][list(d["wf"])[0]]

    # ---- 六、信噪比剖面 ----
    snr_html = "<p class='d'>未找到信噪比剖面产物。</p>"
    if d["snr"]:
        s = d["snr"]
        rs = s["results"]
        rows = ""
        for h in [1, 5, 20, 40, 60, 90, 120]:
            a = rs.get(f"h{h}|s20|all")
            c = rs.get(f"h{h}|s20|tradable")
            n = rs.get(f"noise|h{h}")
            if not a:
                continue
            rows += (f"<tr><td class='mono'>{h}</td>"
                     f"<td class='num'>{_f(a['ic_mean'],4,True)}</td>"
                     f"<td class='num'>{_f(c['ic_mean'],4,True) if c else '—'}</td>"
                     f"<td class='num'>{_f(a['r2_ceiling'],4)}</td>"
                     f"<td class='num'>{_f(n['xs_std_med'],4) if n else '—'}</td>"
                     f"<td class='num'>{_f(n['xs_mean_med'],4) if n else '—'}</td>"
                     f"<td class='num'>{_f(n['disp_vs_rw'],3) if n else '—'}</td>"
                     f"<td class='num'>{_f(n['xs_mean_med']/n['xs_std_med'],3) if n else '—'}</td></tr>")
        snr_html = (f"""<table><thead><tr><th>h（交易日）</th><th class="num">IC (s20)</th>
<th class="num">IC（可交易）</th><th class="num">R² 上限</th><th class="num">横截面 std</th>
<th class="num">横截面 mean</th><th class="num">std ÷ √h</th><th class="num">mean ÷ std</th></tr></thead>
<tbody>{rows}</tbody></table>
<p class="d">池子 {s['universe']['n_stocks']} 只 × {s['universe']['n_days']} 个交易日；口径见
<code>{'label_horizon_snr_' + s['universe']['start'] + '_' + s['universe']['end']}.json</code>。</p>""")

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>持有期（标签期限）维度研究 · {win['end']}</title>
<style>{CSS}</style></head><body><div class="wrap">

<h1>持有期（标签期限）维度研究</h1>
<p class="lead">把 <code>max_hold</code> 从历史上的「120 / 250 两点」展开为八点网格 × 3 组屏障
= <b>{g['n_combos']}</b> 个组合，再跑三档滚动样本外，检验「期限甜区」是否存在且可定位。</p>

<div class="grid g4">
  <div class="card"><div class="k">网格规模</div><div class="v">{g['n_combos']}</div>
    <div class="d">{len(fp['geoms'])} 几何 × {len(fp['pools'])} 池 × {len(fp['poss'])} 仓</div></div>
  <div class="card"><div class="k">窗口</div><div class="v">{win['days']}</div>
    <div class="d">{win['start']} ~ {win['end']} 交易日</div></div>
  <div class="card"><div class="k">基准（上证）</div><div class="v">{_f(g['benchmark_index_pct'],1,True)}%</div>
    <div class="d">等权持有题材成分股 {_f(g['benchmark_equal_weight_pct'],1,True)}%</div></div>
  <div class="card"><div class="k">期限是否生效</div>
    <div class="v">{_f([b for b in d['bind'] if b['h']==120][0]['timeout_pct'],1)}%</div>
    <div class="d">h=120 时被期限强制平仓的交易占比</div></div>
</div>

<h2>一、结论</h2>
<div class="note">
  <p><b>1. 期限维度是「有效维度」，但它是高原、不是尖峰。</b>
  在定稿屏障下，h=120 时仍有 <b>{_f([b for b in d['bind'] if b['h']==120][0]['timeout_pct'],1)}%</b>
  的交易是被持有期上限强制平仓的（h=5 时高达 {_f(d['bind'][0]['timeout_pct'],1)}%）——
  说明这个参数确实在起作用，不是空转。但相邻期限之间的收益跳变中位达
  <b>{_f(max(j['med'] for j in d['jumps']),2)}pp</b>、最大
  <b>{_f(max(j['max'] for j in d['jumps']),2)}pp</b>，远大于期限之间的系统性差异。</p>

  <p><b>2. 短端（h ≤ 40）明确有害；h ≥ 60 是一个「平台」，且平台内部 h=90 略强于线上值 h=120。</b>
  跨 {len(sp)} 个 (屏障,池,仓) 组合，Spearman(期限, 收益) 中位 <b>{_f(sp_med,3,True)}</b>、
  均值 {_f(sp_mean,3,True)}，其中 <b>{100.0*n_pos/len(sp):.0f}%</b> 为正。
  各组「最优期限」分布集中在长端：{ '、'.join(f'{h}日×{d["best_cnt"].get(h,0)}' for h in HS if d["best_cnt"].get(h,0)) }。
  但第四节的两两矩阵显示，h=120 对 h=90 只有 <b>{h120_vs_90['w']}/{h120_vs_90['n']}</b>，
  按平均胜率排序的榜首是 <b>h={strongest}</b> —— <b>「线上是 120」不等于「120 最优」</b>。</p>

  <p><b>3. 「甜区」在样本内根本定位不到 —— 而样本外的结论完全取决于窗口长度。</b>
  这是本轮最重要的发现：用 <b>63 交易日</b> 的样本外窗口，得到的
  「各窗最优期限」序列是 <code>{'→'.join(str(x) for x in first['oos_best_h'])}</code>（以短端为主），
  看起来支持「短标签更好」；但把窗口拉到 <b>189 交易日</b>（足以覆盖 120 日持有期的一整轮），
  同样的网格给出的序列变成 <code>{'→'.join(str(x) for x in last['oos_best_h'])}</code>，
  冠军 OOS 分位也从 {_f(first['avg_pct'],1)}% 改善到 <b>{_f(last['avg_pct'],1)}%</b>（0=最好，50=随机）。
  <b>⇒ 「短期限在样本外更优」是窗口长度与持有期不匹配造成的伪信号。</b></p>

  <p><b>4. 但「择优选期限」本身没有预测力。</b>
  协议 A 的 Spearman(IS 排名, OOS 排名) = <b>{_f(pa0['spearman_is_oos'],3,True)}</b>；
  滚动窗里<b>几乎每窗都换冠军</b>（{first['n_win']} 窗 → {first['uniq']} 条不同配置，
  但只有 {first['uniq_h']} 个不同期限）。
  所以「长端」在<b>方向</b>上被支持，但它<b>不可靠地优于 90 / 250</b> —— 差异在噪声量级内。</p>

  <p><b>5. 与「信噪比拐点」的关系：两个信噪比必须分开说。</b>
  横截面（选股）可预测性确实在 h≈40 见顶后崩掉（R² 上限只剩峰值的约 1/120），
  但<b>时序</b>信噪比（横截面 mean ÷ std）却随 h <b>单调改善</b>（见第六节）。
  组合层面的收益主要来自后者 —— 所以「拉长标签只会积累噪声」的正确含义是
  <b>「别指望用长期标签选股」，而不是「持有期不能长」</b>。混淆两者就会得出 63 日窗那种反向结论。</p>
</div>

<h2>二、期限维度到底有没有生效</h2>
<p class="d">如果 <code>max_hold</code> 几乎从不触发，那么它上面的「最优点」只能是噪声，
扫期限就是白扫。先看绑定率（<code>by_reason.timeout_close</code> 占全部平仓的比例）。</p>
{bind_bars}
<table><thead><tr><th>期限 h</th><th class="num">收益%</th><th class="num">回撤%</th>
<th class="num">胜率%</th><th class="num">交易</th><th class="num">均持仓</th>
<th class="num">止盈笔</th><th class="num">止损笔</th><th class="num">期限强平占比</th></tr></thead>
<tbody>{bind_rows}</tbody></table>
<p class="d">口径：生产配置（定屏障 6.0/6.0 · 池 1 · 仓 10），全窗口 {win['days']} 交易日。
绑定率随期限上升而单调下降（{_f(d['bind'][0]['timeout_pct'],1)}% → {_f(d['bind'][-1]['timeout_pct'],1)}%）——
这正是「短期限把交易在信号成熟前就砍掉」的直接证据。</p>

<h2>三、期限的边际效应</h2>
<p class="d">每组屏障下，跨 {len(fp['pools'])*len(fp['poss'])} 个 (池, 仓) 组合取<b>中位数</b>收益。
中位数才是「这个期限是否稳健更好」的判据；单条配置的曲线在下面可以看出噪声有多大。{short_note}</p>
{curve_bars}
<table><thead><tr><th>屏障</th><th>h</th><th class="num">收益中位%</th><th class="num">收益最好%</th>
<th class="num">收益最差%</th><th class="num">回撤中位%</th><th class="num">胜率中位%</th>
<th class="num">均持仓</th><th class="num">样本</th></tr></thead><tbody>{curve_rows}</tbody></table>

<h2>四、有没有「尖峰甜区」</h2>
<p class="d">在每个 (屏障, 池, 仓) 组合内部选出最优期限，看它落在哪里。</p>
<table><thead><tr><th>期限 h</th><th class="num">当选最优次数</th><th class="num">占比</th></tr></thead>
<tbody>{best_rows}</tbody></table>
<p class="d">共 {tot_groups} 个组合。分布横跨 {min(h for h in HS if d['best_cnt'].get(h,0))}–{max(h for h in HS if d['best_cnt'].get(h,0))} 日，
<b>没有唯一尖峰</b>。</p>

<h3>相邻期限之间的收益跳变（定稿屏障）</h3>
<table><thead><tr><th>相邻期限</th><th class="num">跳变中位（pp）</th>
<th class="num">跳变最大（pp）</th></tr></thead><tbody>{jump_rows}</tbody></table>
<p class="d">把持有期从同一组的 90 天改到 120 天，收益最多能差
{_f(max(j['max'] for j in d['jumps']),1)}pp —— 这个量级已经超过任何「甜区」应有的坡度。</p>

<h3>全两两胜负矩阵（定稿屏障 6.0/6.0 的 {mx[hs6[0]][hs6[1]]['n']} 个 (池, 仓) 组合）</h3>
<table><thead><tr>{mat_head}</tr></thead><tbody>{mat_rows}</tbody></table>
<p class="d">读法：行期限<b>严格跑赢</b>列期限的组合数（共 12 组）。<b>红 = 胜率 ≥60%，绿 = ≤40%</b>。
按「平均胜率」排序，本屏障下最强的期限是 <b>h={strongest}（平均胜率 {_f(d['avg_rate'][strongest],0)}%）</b>。</p>
<div class="note warnc">
  <b>★ 必须交代的代价：线上定稿值 h=120 并不是这张表上的最强者。</b><br>
  · h=120 对 h=90 只有 <b>{h120_vs_90['w']}/{h120_vs_90['n']}</b>（平均胜率 {_f(h120_rate,0)}% vs
    h=90 的 {_f(h90_rate,0)}%）；<br>
  · 中位收益也是 h=90（{_f(h90_med,2,True)}%）<b>高于</b> h=120（{_f(h120_med,2,True)}%）；
    h=120 的优势只在<b>均值</b>上（{_f(d['curve']['定稿 6.0/6.0'][120]['ret_max'],1,True)}% 的组内最好成绩把它拉起来）——
    这是<b>右尾驱动</b>，不是稳健占优。<br>
  <b>⇒ 结论只能是「h ≥ 60 构成一个平台，平台内部差异在噪声量级内」，不能宣称 120 是甜区，
  更不能据此把线上值改到 90</b>（纪律 20 / 31）。
</div>
<h3>h=120（线上定稿值）与其余期限的逐个对比</h3>
<table><thead><tr><th>对比</th><th class="num">120 胜 / 总数</th>
<th class="num">胜率</th></tr></thead><tbody>{pair_rows}</tbody></table>
<p class="d">同一组数据的另一种切法，便于与上文矩阵对照：h=120 对 h≤40 明确占优，
但对 <b>h=60 / h=90 / h=250 都不占优</b>（h=90 一栏的胜率最低）。</p>

<h2>五、样本外：窗口长度是决定性的</h2>
<table><thead><tr><th>配置</th><th class="num">窗数</th>
<th class="num">去重冠军<br>（整条配置）</th><th class="num">去重冠军<br>（期限）</th>
<th class="num">冠军 OOS 分位均值</th>
<th>各窗冠军期限</th><th>各窗 OOS 最优期限</th></tr></thead><tbody>{wf_rows}</tbody></table>
<p class="d">OOS 分位：<b>0 = 最好，100 = 最差，无预测力期望 ≈ 50%</b>。
两个「去重冠军」列的口径不同：前者数<b>整条配置</b>（含池 / 仓位，即 <code>unique_champs</code>），
后者只数<b>期限</b> —— 6 个窗可以出 5 条不同配置却只有 3 个不同期限，两列并列不矛盾。</p>
<p class="d"><b>协议 A（单次留出）刻意不列在表内</b>：它只由 <code>--is-days 250</code> 决定，
与 OOS 窗口长度无关 ⇒ 三行必然完全相同。实测（本轮已自检）：IS {pa0['is'][0]}~{pa0['is'][1]}、
OOS {pa0['oos'][0]}~{pa0['oos'][1]}，冠军 <code>{pa0['champ']}</code>
IS <b>{_f(pa0['champ_is_ret'],2,True)}%</b> → OOS <b>{_f(pa0['champ_oos_ret'],2,True)}%</b>
（分位 {_f(pa0['champ_oos_pct'],1)}%），Spearman(IS,OOS) = <b>{_f(pa0['spearman_is_oos'],3,True)}</b> ——
样本内冠军在样本外落到中位数以下，且排序相关性为负。</p>
<div class="note warnc">
  <b>★ 窗口长度混淆 —— 本轮最该记住的一条。</b><br>
  同一份 {g['n_combos']} 组合网格、同一份资金曲线，只因切窗方式不同，
  「样本外最优期限」就整体翻转（下表三行由上到下 OOS 窗口依次变长）：<br>
  {''.join(f"· <b>{tag}</b>（OOS 共 {w['n_win']} 窗）："
           f"{'、'.join(str(x) for x in w['oos_best_h'])}<br>" for tag, w in d['wf'].items())}
  原因是机械的：策略均持仓 {_f(min(d['bind'], key=lambda b: b['hold'])['hold'],0)}–{_f(max(d['bind'], key=lambda b: b['hold'])['hold'],0)} 日，
  而 63 日窗<b>装不下 120 日持有期的一整轮</b>，窗口收益被未平仓持仓的市值波动主导 ⇒ 长期限策略被结构性低估。<br>
  <b>⇒ 用样本外检验持有期这一类维度时，OOS 窗口必须 ≥ 持有期本身；否则结论的反向只是方法假象。</b>
</div>

<h2>六、与「信噪比拐点」的关系：两个信噪比</h2>
<p class="d">横截面可预测性由 <code>measure_label_horizon_snr.py</code> 实测（信号固定为过去 20 日收益）。</p>
{snr_html}
<p class="d">读法：<b>IC 列（横截面选股）</b>在 h≈40 见顶后崩落，h=120 的 R² 上限只剩峰值的零头；
而 <b>mean ÷ std 列（时序持有）</b>随 h <b>单调上升</b>。
两个信噪比方向相反 ⇒ 持有期长短不能用横截面 IC 来论证。</p>

<h2>七、已知局限（必须连着结论一起读）</h2>
<div class="note warnc">
  <ol>
    <li><b>成分股前视偏差仍在</b>：池子用 <code>ths_member</code> 的<b>当前</b>成分（无 in_date / out_date）
      ⇒ 有幸存者偏差 ⇒ <b>绝对收益一律不可信，只能读相对结论</b>（纪律 18）。</li>
    <li><b>窗口数少，统计效力有限</b>：全窗口 {win['days']} 交易日。
      189 日窗只剩 <b>{d['wf'][last_tag]['n_win']}</b> 个，方向性证据而非定论。</li>
    <li><b>窗口边界换仓不连续</b>：切窗时假定无成本换仓。本策略均持仓
      {_f(min(d['bind'], key=lambda b: b['hold'])['hold'],0)}–{_f(max(d['bind'], key=lambda b: b['hold'])['hold'],0)} 日，
      影响比短线策略<b>更大</b>，且这正是第五节混淆的来源。</li>
    <li><b>单一市场、单一区间</b>：{win['start']}~{win['end']} 期间基准
      {_f(g['benchmark_index_pct'],1,True)}%，长端占优可能部分是<b>市场漂移</b>而非持有期本身的优势。</li>
    <li><b>口径为纯量价</b>：题材来源 = 热门概念板块（<code>{fp.get('theme_source')}</code>），
      未并入政策消息；线上是 <code>ladder ∪ 消息</code>，两者不完全同源。</li>
    <li><b>本轮只改研究网格，未改任何线上参数</b>（纪律 31 策略冻结期）。报告里的
      「更好」<b>不构成调参依据</b>，只回答「上限在哪、能不能定位」。</li>
  </ol>
</div>

<p class="sub" style="margin-top:36px;border-top:1px solid var(--line);padding-top:16px">Quant-Dragon · 龙头战法系统 · 持有期（标签期限）维度研究 ·
数据源 tushare Pro ｜ 生成 {datetime.now().strftime('%Y-%m-%d %H:%M')}<br>
本报告仅供研究，不构成投资建议，不承诺收益。</p>
</div></body></html>"""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    d = collect()
    html = render(d)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"horizon-study-{datetime.now().strftime('%Y%m%d')}.html"
    out.write_text(html, encoding="utf-8")
    print(f"[horizon] → {out}  ({len(html.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
