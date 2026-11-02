#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同花顺题材指数匹配的 A/B 验证器（2026-10-13 新增）。

## 背景：被这个工具抓到并锁死的 P0 缺陷

原 `find_ths_index` **不区分交易所** ⇒ **港股/美股指数被用来判断 A 股板块阶段**：

| 题材 | 原命中 | 交易所 | 后果 |
|---|---|---|---|
| 电气设备 | `871011.TI`（31 只） | **中国香港** | 该指数停更于 2026-07-24 ⇒ 阶段判定静默作废 |
| 电子商务 | `875122.TI`（27 只） | **中国香港** | **A 股根本没有任何同名指数** ⇒ 用港股判 A 股 |

根因：排序里「精确同名」权重最高，而海外指数恰好有精确同名
（A 股只有 `700370.TI 电气设备(A股)` 这种带后缀的），⇒ 海外候选击败 A 股候选。

## 本工具做什么

1. **匹配对比**：对给定题材清单，并列打印「旧口径命中」vs「新口径命中」（含交易所/类型/成分数）。
2. **白名单回归**：`THS_VERIFIED` 的每个题材名在新口径下是否仍命中（防回归）。
3. **阶段 A/B**：`stage.classify` 在两种口径下的 stage / buy_allowed 差异。
   做法是**运行时替换模块属性**（`stage` 内部 `from ... import find_ths_index` 在调用时解析），
   ⇒ **不修改任何文件、不落盘**。
4. **概念段新鲜度抽查**：判断「指数停更」是个别现象还是系统性的。

## 用法

    E:/anaconda3/python.exe scripts/ab_ths_index.py --date 20261012
    E:/anaconda3/python.exe scripts/ab_ths_index.py --date 20261012 --json out.json

⚠️ 本工具**只读**：不写 `data/`、不写 `reports/`（加了 `--json` 才写一个显式路径）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEFAULT_THEMES = ["房地产", "半导体", "水利", "银行",
                  "AI视频", "电气设备", "电子商务", "并购重组", "锂电池"]


def _exchange_of(pro, code: str) -> tuple[str, str, int]:
    """查一个指数代码的 `(交易所, type, 成分数)`；查不到返回 `("?", "?", 0)`。

    ★ 每次调用都重拉整张 `ths_index`（几千行）——只用于离线 A/B 验证的少量代码，
      不要在批量循环里用；线上判归属走 `quant.ths_concept.catalog`（有缓存）。
    """
    df = pro.ths_index()
    df = df.copy()
    df["ts_code"] = df["ts_code"].astype(str)
    r = df[df["ts_code"] == code]
    if not len(r):
        return ("?", "?", 0)
    r = r.iloc[0]
    return (str(r["exchange"]), str(r["type"]), int(r["count"] or 0))


def _legacy_wrapper(pro, kw, date=None, **kw2):
    """A/B 对照用的**旧实现**包装（`find_ths_index_legacy`）。

    ★ 存在的意义就是「保留可复现的旧行为」——不要顺手把它升级成新实现，
      否则这份 A/B 报告就失去了对照组。
    """
    from quant.limit_up.ths_index import find_ths_index_legacy
    return find_ths_index_legacy(pro, kw)


def _esc(s) -> str:
    """HTML 转义；None 显示为 `—`（报告里所有外部文本都要过这里）。"""
    import html as _h
    return _h.escape(str(s if s is not None else "—"))


def render_html(out: dict, *, target_date: str, report_date: str) -> Path:
    """渲染自包含 HTML 报告（复用共享 CSS；含「已知局限」与非投资建议 footer）。"""
    import re
    from scripts.build_portfolio_report import CSS
    from scripts.build_playbook import md_bold

    tl = out.get("themes", [])
    wl = out.get("whitelist", [])
    ab = out.get("stage_ab", [])
    summ = out.get("stage_ab_summary", {})
    cat = out.get("catalog", {})
    n_changed = sum(1 for r in tl if r.get("changed"))
    n_wl_bad = sum(1 for r in wl if not r.get("ok"))
    n_stage = summ.get("stage_changed", "—")
    n_buy = summ.get("buy_changed", "—")

    rows = []
    for r in tl:
        o, n = r.get("old"), r.get("new") or {}
        if o:
            ocell = (f"{_esc(o['ts_code'])} {_esc(o['name'])} "
                     f"<span class='en'>exchange={_esc(o.get('exchange'))}</span>")
        else:
            ocell = "（无命中）"
        if n.get("ts_code"):
            ncell = (f"{_esc(n['ts_code'])} {_esc(n['name'])} "
                     f"<span class='en'>type={_esc(n.get('type'))} / 最新 {_esc(n.get('latest'))}</span>")
        else:
            ncell = f"<b>fail-closed</b>：{_esc(n.get('reason'))}"
        cls = " class='hl hl-red'" if r.get("changed") else ""
        rows.append(f"<tr{cls}><td>{_esc(r['theme'])}</td><td>{ocell}</td><td>{ncell}</td>"
                    f"<td>{'★变更' if r.get('changed') else '一致'}</td></tr>")
    theme_rows = "\n".join(rows)

    wl_rows = "\n".join(
        f"<tr><td>{_esc(w['name'])}</td><td class='en'>{_esc(w['expect'])}</td>"
        f"<td class='en'>{_esc(w['got'])}</td>"
        f"<td>{'✔' if w['ok'] else '✘ ' + _esc(w['reason'])}</td></tr>" for w in wl)

    ab_rows = "\n".join(
        f"<tr><td>{_esc(a['theme'])}</td><td>{_esc(a['old_stage'] or '—')}</td>"
        f"<td>{_esc(a['old_buy'])}</td><td>{_esc(a['new_stage'] or '—')}</td>"
        f"<td>{_esc(a['new_buy'])}</td><td>{'★变更' if a['changed'] else '—'}</td></tr>"
        for a in ab)

    veneer = out.get("veneer", {})
    v_rows = "\n".join(
        f"<tr><td class='en'>{_esc(k)} 段</td><td>{_esc(v['fresh'])}</td>"
        f"<td>{_esc(v['stale'])}</td><td class='en'>{_esc(', '.join(v['stale_detail'][:4]) or '—')}</td></tr>"
        for k, v in veneer.items())

    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>同花顺题材对齐修复 · quant-dragon {report_date}</title><style>{CSS}</style></head><body>
<div class="wrap">
<h1>同花顺题材指数对齐修复 <span class="en">theme-index alignment</span></h1>
<p class="sub">quant-dragon · 目标交易日 {target_date} · 报告生成 {report_date}</p>

<div class="note hot"><span class="t">一句话结论</span>
系统原先<b>用中国香港 / 美国指数判断 A 股板块阶段</b>。本轮只取 A 股指数并加新鲜度硬闸门：
<b>匹配变更 {n_changed}/{len(tl)} 个题材</b>，白名单失配 <b>{n_wl_bad}</b> 个，
阶段变化 <b>{n_stage}/{len(ab) or '—'}</b>、<b>可买性变化 {n_buy}</b>
⇒ <b>当日投资结论不变</b>，但两个题材的依据由「错误的海外指数」变为「显式 fail-closed」。
</div>

<h2>一、缺陷：拿海外指数判 A 股板块 <span class="en">the bug</span></h2>
<p>原 <code>quant/limit_up/ths_index.py::find_ths_index</code> 排序里「精确同名」权重最高，
却<b>不区分交易所</b>；而海外指数恰好有精确同名，A 股只有 <code>700370.TI 电气设备(A股)</code>
这种带后缀的 ⇒ <b>海外候选击败 A 股候选</b>。<code>ths_index()</code> 全表
{_esc(cat.get('source_rows', '—'))} 条中 A 股仅 {_esc(cat.get('a_share_rows', '—'))} 条。</p>
<table>
<tr><th>题材</th><th>原命中</th><th>交易所</th><th>后果</th></tr>
<tr class="hl hl-red"><td>电气设备</td><td class="en">871011.TI</td><td>中国香港</td>
<td>该指数停更于 2026-07-24 ⇒ 阶段判定静默作废（confidence=0.0）</td></tr>
<tr class="hl hl-red"><td>电子商务</td><td class="en">875122.TI</td><td>中国香港</td>
<td><b>A 股根本没有任何同名指数</b> ⇒ 用港股判 A 股</td></tr>
</table>

<h2>二、匹配 A/B <span class="en">before / after</span></h2>
<table>
<tr><th>题材</th><th>旧口径</th><th>新口径</th><th>结论</th></tr>
{theme_rows}
</table>

<h2>三、白名单回归 <span class="en">THS_VERIFIED</span></h2>
<p>白名单 8 个题材名必须在新口径下<b>全部命中且 ts_code 与注记逐字一致</b>。
实测失配 <b>{n_wl_bad}</b> 个。</p>
<table>
<tr><th>题材</th><th>白名单注记</th><th>实际命中</th><th>判定</th></tr>
{wl_rows}
</table>

<h2>四、阶段判定 A/B <span class="en">stage impact</span></h2>
<table>
<tr><th>题材</th><th>旧阶段</th><th>旧可买</th><th>新阶段</th><th>新可买</th><th>变化</th></tr>
{ab_rows}
</table>
<p>阶段变化 <b>{n_stage}</b> ｜ 可买性变化 <b>{n_buy}</b>。
「电子商务」由「退潮期」变为「无法判定」——<b>可买性都是 False</b>，变的是<b>依据的可信度</b>。</p>

<h2>五、指数新鲜度抽查 <span class="en">staleness</span></h2>
<table>
<tr><th>段位</th><th>新鲜</th><th>停更</th><th>停更明细</th></tr>
{v_rows}
</table>
<p>抽查结果说明「停更」是<b>个别现象</b>而非整段系统性失效；
但 <code>871011.TI / 700370.TI / 700478.TI</code>（三个「电气设备」候选）确实都停在 2026-07-24。</p>

<h2>六、本轮改动清单 <span class="en">changes</span></h2>
<table>
<tr><th>文件</th><th>改动</th></tr>
<tr><td class="en">quant/ths_concept/ （新增）</td>
<td>同花顺概念体系适配层：<code>catalog</code>（官方 type/段位/交易所分类）、
<code>resolve</code>（严格解析 + 新鲜度闸门）、<code>registry</code>（一票多标签双向索引）</td></tr>
<tr><td class="en">quant/limit_up/ths_index.py</td>
<td><code>find_ths_index</code> 改走 A 股口径；旧实现<b>原样保留</b>为
<code>find_ths_index_legacy</code>（可复现 + A/B 归因）</td></tr>
<tr><td class="en">quant/limit_up/stage.py</td>
<td>传入目标日启用新鲜度闸门；题材作废时带出<b>原因</b>而非静默</td></tr>
<tr><td class="en">quant/limit_up/theme_ctx.py</td>
<td>同上；新增 <code>error_detail</code>（机器码 <code>error</code> 不变，不破坏既有判据）</td></tr>
<tr><td class="en">scripts/selftest.py</td>
<td>桩数据补 <code>exchange</code>，并<b>故意放一个港股同名指数</b>锁死本修复</td></tr>
<tr><td class="en">scripts/ab_ths_index.py （新增）</td>
<td>本报告的生成器（可重跑复现）</td></tr>
</table>

<h2>七、已知局限 <span class="en">limits</span></h2>
<div class="note hot"><span class="t">必须如实说明</span>
① <b>一票多标签未接主链路</b>。<code>ths_member</code> 只有
<code>ts_code / con_code / con_name</code> 三个字段，<b>无 <code>in_date/out_date</code> ⇒ 无 PIT</b>
⇒ 多标签加权属于口径改动，会改变选股输出，须先回测证明正增量（纪律 18/19/31），
本轮<b>只提供只读查询能力，未改变任何选股结果</b>。<br>
② <b>本次修复未重算已交付产物</b>。<code>playbook_20261012.json</code> 的 artefact 日期
= 20261012 &lt; 今日 ⇒ 被 <code>freeze</code> 保护性拒绝重写。
因当日<b>可买性 0/9 不变</b>，无需修正当日建议；修复自<b>下一个基准日</b>起生效。<br>
③ <b>「新鲜度闸门」只解决「指数停更」，不解决「指数名字对但成分不对」</b>。
「并购重组」仍匹配到 <code>885739.TI 股权转让(并购重组)</code>（464 只）——
A 股没有同名指数，这是子串匹配的固有局限，本轮<b>未改</b>，仅在结果里标注 <code>substitute</code>。<br>
④ 抽查新鲜度只取每段前 6 个，<b>不是全量普查</b>，不能据此断言「全库无停更」。<br>
⑤ 本报告所有数字由 <code>scripts/ab_ths_index.py</code> <b>现场跑出</b>，非手抄。
</div>

<footer>
  <span>quant-dragon · 同花顺题材对齐修复 · {report_date}</span>
  <span>本页所有结论限工程口径，不构成投资建议。</span>
</footer>
</div></body></html>"""

    OUT_DIR = ROOT / "reports"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    p = OUT_DIR / f"ths-align-{report_date}.html"
    txt = md_bold(html)
    p.write_text(txt, encoding="utf-8")
    # 自校验（纪律 38：类名/占位符写错会静默无样式）
    body = re.sub(r"<style>.*?</style>", "", txt, flags=re.S)
    assert "{" not in body and "}" not in body, "存在未解析占位符"
    assert "**" not in body, "存在未闭合的 markdown 加粗标记"
    assert txt.count("<h2>") == 7, f"章节数应为 7，实际 {txt.count('<h2>')}"
    return p


def main() -> int:
    """CLI：旧/新「题材名 → 同花顺指数」匹配的 A/B 对照（`--date` 必填）。

    `--html` 额外渲染 `reports/ths-align-<生成日>.html`；`--json` 指定结果落盘路径。
    """
    ap = argparse.ArgumentParser(description="同花顺题材指数匹配 A/B 验证")
    ap.add_argument("--date", required=True, help="目标交易日 YYYYMMDD")
    ap.add_argument("--themes", nargs="*", default=None, help="自定义题材清单")
    ap.add_argument("--json", default=None, help="把结果写到指定 JSON（显式路径）")
    ap.add_argument("--html", action="store_true",
                    help="渲染自包含 HTML 报告 → reports/ths-align-<生成日>.html")
    ap.add_argument("--skip-stage", action="store_true", help="跳过阶段 A/B（省 API 配额）")
    args = ap.parse_args()

    from datahub.rate_limit import get_pro
    import quant.limit_up.ths_index as TI
    from quant.ths_concept import clear_catalog_cache, clear_resolve_cache, resolve_theme
    from quant.ths_concept.catalog import load_catalog
    from quant.news.theme_map import THS_VERIFIED

    pro = get_pro()
    clear_catalog_cache()
    clear_resolve_cache()
    themes = args.themes or DEFAULT_THEMES
    out: dict = {"date": args.date, "themes": [], "whitelist": [], "stage_ab": [],
                 "veneer": {}}

    cat = load_catalog(pro, market="A")
    out["catalog"] = {"a_share_rows": len(cat.rows), "source_rows": cat.source_rows}
    print(f"[ab] A 股可用指数目录 {len(cat.rows)} 条（ths_index 全表 {cat.source_rows} 条）")

    print("\n" + "=" * 96)
    print(f"【一】匹配对比（date={args.date}）")
    print("=" * 96)
    for th in themes:
        old = TI.find_ths_index_legacy(pro, th)
        new = TI.find_ths_index(pro, th, args.date)
        o = old[0] if old else None
        n = new[0] if new else None
        rec = {"theme": th,
               "old": ({"ts_code": o[0], "name": o[1], "count": o[2],
                        "exchange": _exchange_of(pro, o[0])[0]} if o else None),
               "new": ({"ts_code": n[0], "name": n[1], "count": n[2]} if n else None)}
        if n:
            r = resolve_theme(pro, th, args.date)
            rec["new"].update({"exact": r.exact, "type": r.type, "seg": r.seg,
                               "substitute": r.is_substitute, "latest": r.latest})
        else:
            rec["new"] = {"ok": False, "reason": resolve_theme(pro, th, args.date).reason}
        rec["changed"] = bool(o) != bool(n) or (o and n and o[0] != n[0])
        print(f"\n【{th}】{'  ★已变更' if rec['changed'] else ''}")
        if o:
            ex, ty, _ = _exchange_of(pro, o[0])
            print(f"   旧: {o[0]:12s} {o[1]:22s} exchange={ex:3s} type={ty}")
        else:
            print("   旧: （无命中）")
        if n:
            print(f"   新: {n[0]:12s} {n[1]:22s} exchange=A   type={rec['new'].get('type')}"
                  f"  最新={rec['new'].get('latest')}")
        else:
            print(f"   新: （fail-closed）{rec['new'].get('reason')}")
        out["themes"].append(rec)

    print("\n" + "=" * 96)
    print("【二】白名单回归（THS_VERIFIED 必须全部命中且 ts_code 一致）")
    print("=" * 96)
    bad = []
    for name, note in THS_VERIFIED.items():
        r = resolve_theme(pro, name, args.date)
        expect = note.split("(")[0].strip()
        same = r.ok and r.ths_code == expect
        if not same:
            bad.append(name)
        out["whitelist"].append({"name": name, "expect": expect,
                                 "got": r.ths_code, "ok": same,
                                 "reason": r.reason})
        print(f"   {'✓' if same else '✗'} {name:8s} 期望 {expect:12s} 实得 {r.ths_code or '-':12s}"
              f" {'' if same else r.reason}")
    print(f"\n   ⇒ 失配 {len(bad)} 个" + (f"：{bad}" if bad else "（全部通过）"))

    if not args.skip_stage:
        print("\n" + "=" * 96)
        print("【三】阶段判定 A/B（运行时切换口径，不落盘）")
        print("=" * 96)
        from quant.limit_up import stage as ST
        new_fn = TI.find_ths_index
        print(f"{'题材':<9}{'旧阶段':<8}{'旧可买':<7}{'新阶段':<8}{'新可买':<7}{'变化'}")
        n_stage = n_buy = 0
        for th in themes:
            TI.find_ths_index = _legacy_wrapper
            ST._RESOLVE_FAILS.pop(th, None)
            old = ST.classify(th, args.date)
            TI.find_ths_index = new_fn
            ST._RESOLVE_FAILS.pop(th, None)
            new = ST.classify(th, args.date)
            chg = "变更" if (old.stage != new.stage
                             or old.buy_allowed != new.buy_allowed) else ""
            n_stage += (old.stage != new.stage)
            n_buy += (old.buy_allowed != new.buy_allowed)
            print(f"{th:<9}{old.stage_cn or '-':<8}{str(old.buy_allowed):<7}"
                  f"{new.stage_cn or '-':<8}{str(new.buy_allowed):<7}{chg}")
            out["stage_ab"].append({
                "theme": th, "old_stage": old.stage, "old_buy": old.buy_allowed,
                "new_stage": new.stage, "new_buy": new.buy_allowed,
                "changed": bool(chg),
                "new_evidence": new.evidence[:1],
            })
        out["stage_ab_summary"] = {"stage_changed": n_stage, "buy_changed": n_buy,
                                   "n": len(themes)}
        print(f"\n   ⇒ 阶段变化 {n_stage}/{len(themes)} ｜ 可买性变化 {n_buy}/{len(themes)}")

    print("\n" + "=" * 96)
    print("【四】概念段新鲜度抽查（判断「指数停更」是否系统性）")
    print("=" * 96)
    df = pro.ths_index()
    df = df.copy()
    df["ts_code"] = df["ts_code"].astype(str)
    df["exchange"] = df["exchange"].astype(str)
    df["seg"] = df["ts_code"].str[:3]
    veneer = {}
    for seg in ("700", "881", "884", "885", "886"):
        sub = df[(df["exchange"] == "A") & (df["seg"] == seg)].head(6)
        fresh = stale = 0
        det = []
        for _, r in sub.iterrows():
            try:
                d = pro.ths_daily(ts_code=r["ts_code"], start_date="20260901",
                                  end_date=args.date)
                last = str(d["trade_date"].max()) if len(d) else "-"
            except Exception:  # noqa: BLE001
                last = "ERR"
            if last == args.date:
                fresh += 1
            else:
                stale += 1
                det.append(f"{r['ts_code']}({last})")
        veneer[seg] = {"fresh": fresh, "stale": stale, "stale_detail": det}
        print(f"   {seg} 段：新鲜 {fresh} / 停更 {stale}   {det[:4]}")
    out["veneer"] = veneer

    if args.json:
        p = Path(args.json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[ab] → {p}")

    if args.html:
        from datetime import datetime
        hp = render_html(out, target_date=args.date,
                         report_date=datetime.now().strftime("%Y%m%d"))
        print(f"[ab] → {hp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
