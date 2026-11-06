#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 端到端冒烟测试（P1-F，2026-10-01）—— 补上「单元级自检」抓不到的跨模块缺陷。

为什么需要
----------
`scripts/selftest.py` 有 300+ 项，但**全是单元级**（函数输入→输出）。
它抓不到这类问题：`theme_pick` 与 `build_playbook` 对同一个题材的状态判断不一致、
候选池与下单清单的标的集合对不上、价位字段在跨模块传递中被置 None。
本次审计已经实际发生过「阶段表说不可买、候选池却标推荐」的自相矛盾。

本脚本做什么
------------
用**冻结在磁盘上的真实产物**（`reports/theme_pick_<date>.json` + `reports/playbook_<date>.json`）
做端到端一致性断言，并**离线重算** `build_orders` 与冻结结果逐位比对（确定性锁）。
**完全不联网** —— 只读磁盘产物，可在 CI / 任意机器复跑。

用法
----
    E:/anaconda3/python.exe scripts/smoke.py                 # 自动取最新的一组产物
    E:/anaconda3/python.exe scripts/smoke.py --date 20260930
退出码：0 = 全通过；1 = 有失败项。
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import REPORT_DIR  # noqa: E402
from scripts.build_playbook import build_orders  # noqa: E402

_RESULTS: list[tuple[bool, str, str]] = []


def chk(name: str, ok: bool, detail: str = "") -> None:
    _RESULTS.append((bool(ok), name, detail))


def theme_parts(theme: object) -> list[str]:
    """把**复合题材名**拆成单题材。

    ★ 为什么会有复合名：`engine/theme_pick.py` 按 `ts_code` 去重时，刻意把同一只票
      归属的多个题材合并展示（`"/".join(...)`），例如「水利/东数西算」。
      ⇒ 任何「拿 `theme` 去查 `themes` 字典」的代码都**必须先拆**，
        否则查不到会静默返回 None（2026-10-12 实测把「两个题材都可买」
        误判成「来自非可买题材」，受害样本 002212.SZ / 603236.SH）。
    """
    return [t for t in str(theme or "").split("/") if t]


def all_theme_parts_buyable(theme: object, pick_themes: dict) -> bool:
    """复合题材名的**每一段**都已知且 `buy_allowed=True` 才算可买。"""
    parts = theme_parts(theme)
    return bool(parts) and all(
        (pick_themes.get(t) or {}).get("buy_allowed") for t in parts)


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _is_pos(x) -> bool:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v > 0


def run(date: str) -> None:
    tp_path = REPORT_DIR / f"theme_pick_{date}.json"
    pb_path = REPORT_DIR / f"playbook_{date}.json"
    pick = _load(tp_path)
    pb = _load(pb_path)

    # ---------- ① 产物存在 ----------
    chk(f"存在 theme_pick_{date}.json", pick is not None, str(tp_path.name))
    chk(f"存在 playbook_{date}.json", pb is not None, str(pb_path.name))
    if pick is None or pb is None:
        return

    pick_themes = pick.get("themes") or {}
    recs = pick.get("buy_recommendations") or []
    watch = pick.get("watch_only") or []
    gate = pb.get("gate") or {}
    orders = pb.get("orders") or {}
    rows = orders.get("rows") or []
    dropped = orders.get("dropped") or []
    gthemes = {t["theme"]: t for t in (orders.get("themes") or [])}

    # ---------- ② theme_pick 自身 ----------
    chk("theme_pick 有题材", len(pick_themes) > 0, f"{len(pick_themes)} 个")
    chk("theme_pick 的 buy_recommendations 无 None 代码",
        all(r.get("ts_code") for r in recs), "")
    rec_codes = {r["ts_code"] for r in recs}

    # ★ watch_only 是**异构列表**（2026-10-01 实测发现，本脚本首次运行即被它绊倒）：
    #   个股级条目带 ts_code；题材级条目**没有** ts_code，只有 reason，
    #   语义是「该题材阶段不适合买入 ⇒ 不推荐任何个股」。
    #   写成 {r["ts_code"] for r in watch} 会 KeyError —— 这正是要防的集成缺陷。
    w_stock = [r for r in watch if r.get("ts_code")]
    w_theme = [r for r in watch if not r.get("ts_code")]
    chk("watch_only 无 ts_code 的条目必为题材级且带 reason",
        all(r.get("theme") and r.get("reason") for r in w_theme),
        f"{len(w_stock)} 个股级 + {len(w_theme)} 题材级")
    chk("watch_only 个股级条目无 None 代码",
        all(r.get("ts_code") for r in w_stock), "")
    watch_codes = {r["ts_code"] for r in w_stock}
    chk("推荐池与观察池不重叠", not (rec_codes & watch_codes),
        f"重叠 {len(rec_codes & watch_codes)} 只")

    # ★ 2026-10-12 修正（**误报**，当日自动化实测暴露）：
    #   `theme_pick` 会把**同一只票归属的多个题材**合并成复合名 ——
    #   `theme_pick.py` 按 ts_code 去重时刻意写成 `"/".join(...)`，如「水利/东数西算」。
    #   原判据拿整串去查 `pick_themes` 字典，查不到返回 None ⇒
    #   把「两个题材**都可买**」误判成「来自非可买题材」。
    #   实测受害样本：002212.SZ 天融信 / 603236.SH 移远通信（均属水利 ∧ 东数西算）。
    #   ⇒ 正确判据见**模块级** `theme_parts()` / `all_theme_parts_buyable()`
    #     （提到模块级是为了让 `selftest` 能**行为化**回归，而不是只锁代码写法）。
    def _all_buyable(theme: object) -> bool:
        return all_theme_parts_buyable(theme, pick_themes)

    # ★ 题材级观察条目的 stage 必为不可买（否则该给个股，而不是只写 reason）
    bad_w_theme = [r["theme"] for r in w_theme if _all_buyable(r.get("theme"))]
    chk("★题材级观察条目的题材必须 buy_allowed=False", not bad_w_theme,
        f"{bad_w_theme[:5]}")

    # ★ 跨模块一致性：所有推荐票必须来自 buy_allowed=True 的题材（复合名逐段校验）
    bad_theme = [r["ts_code"] for r in recs if not _all_buyable(r.get("theme"))]
    chk("★推荐票全部来自 buy_allowed=True 的题材（复合题材名逐段校验）",
        not bad_theme, f"{bad_theme[:5]}")

    # ---------- ③ playbook 结构 ----------
    chk("playbook 有 gate", bool(gate), gate.get("tier", ""))
    chk("playbook 有 orders.rows", isinstance(rows, list), f"{len(rows)} 条")
    chk("orders.themes 与 gate 对得上", len(gthemes) > 0, f"{len(gthemes)} 个题材")
    chk("★orders.themes 与 theme_pick.themes 题材集合一致",
        set(gthemes) == set(pick_themes),
        f"多 {sorted(set(gthemes) - set(pick_themes))[:5]} / "
        f"少 {sorted(set(pick_themes) - set(gthemes))[:5]}")
    chk("★buy_allowed 标记跨模块一致",
        all(t["buy_allowed"] == bool((pick_themes.get(t["theme"]) or {}).get("buy_allowed"))
            for t in gthemes.values()), "")

    # ---------- ④ ★ 价位不变量（跨模块传递的核心风险）----------
    bad_px = []
    for r in rows:
        lo, hi = r.get("buy_low"), r.get("buy_high")
        st, tp = r.get("stop_loss"), r.get("take_profit_1")
        if not (_is_pos(lo) and _is_pos(hi) and _is_pos(st) and _is_pos(tp)):
            bad_px.append((r.get("ts_code"), "非正/NaN"))
        elif not (st < lo <= hi < tp):
            bad_px.append((r.get("ts_code"),
                           f"排序错 stop={st} lo={lo} hi={hi} tp={tp}"))
    chk("★每条订单价位有序且为正（stop < buy_low ≤ buy_high < tp）",
        not bad_px, f"{bad_px[:3]}")

    chk("订单无 None 代码/名称",
        all(r.get("ts_code") and r.get("name") for r in rows), "")

    # ---------- ⑤ 跨模块集合一致性 ----------
    chk("★订单 ⊆ theme_pick 推荐池", {r["ts_code"] for r in rows} <= rec_codes,
        f"越界 {sorted({r['ts_code'] for r in rows} - rec_codes)[:5]}")
    chk("订单 ⊆ 可买题材",
        all(gthemes.get(r.get("theme"), {}).get("buy_allowed") for r in rows),
        f"违规 {[r['ts_code'] for r in rows if not gthemes.get(r.get('theme'), {}).get('buy_allowed')][:5]}")
    # ★ 不可买题材的候选个股必须全部进 dropped（不得静默泄漏成订单）。
    #   注意：原写法「不在 rows 里的题材必须 buy_allowed=False」**是错的** ——
    #   buy_allowed 题材的候选若未过可下单闸门，同样不会出现在 rows 里，
    #   该断言会在任何「可买题材但候选全被闸门拦下」的正常日子误报。
    nb_codes = {p["ts_code"] for t in gthemes.values() if not t["buy_allowed"]
                for p in (pick_themes.get(t["theme"], {}).get("picks") or [])}
    dd_codes = {d.get("ts_code") for d in dropped}
    chk("★不可买题材的候选全部被丢弃（无泄漏）",
        nb_codes <= dd_codes, f"泄漏 {sorted(nb_codes - dd_codes)[:5]}")
    chk("订单票不重复", len({r["ts_code"] for r in rows}) == len(rows), f"{len(rows)} 条")
    # ★ 2026-10-26 撤销「多题材优先」，排序回到纯止损距离（README §25.10）。
    # ★★ 2026-11-06 再变更：止损距离升序实测样本外第 1 名 −0.92%（12 键里最差）
    #   ⇒ 改为「距 MA20 升序」，由 config.strategy.POOL_SORT 决定。
    from config.strategy import POOL_SORT as _PST
    def _ordkey(x):
        cm = x.get("cand_metrics") or {}
        if _PST == "ma20_dist":
            return (abs(float(cm.get("dist_ma20_pct") or 99.0)), str(x.get("ts_code")))
        if _PST == "amt_desc":
            return (-float(cm.get("amount_yi") or 0), str(x.get("ts_code")))
        if _PST == "pct_desc":
            return (-float(cm.get("pct_chg") or 0), str(x.get("ts_code")))
        return (float(x.get("risk_pct") or 0), str(x.get("ts_code")))
    chk(f"★订单按 POOL_SORT={_PST} 确定性升序",
        rows == sorted(rows, key=_ordkey), "")
    chk("★清单规模与并发上限对齐（见下方 budget 断言）",
        len(rows) <= int(gate.get("max_pos") or 10 ** 9)
        or bool((pb.get("budget") or {}).get("over_max_pos")),
        f"{len(rows)} vs {gate.get('max_pos')}（超发则须由 budget 显式标注并按优先级截断）")
    chk("被丢弃的票不得同时出现在订单里",
        not ({d.get("ts_code") for d in dropped} & {r["ts_code"] for r in rows}), "")

    # ---------- ⑤b ★ 预算对齐（本脚本首次运行即抓到的交付缺陷）----------
    # 缺陷：默认 --capital 0 下 orders.rows 的 w_pct 恒为 0，
    #       render() 于是输出「清单合计 0% → 未触顶 → 按清单全下」，
    #       而同一份报告头部写着「最多并发 10 笔」、清单却有 13 行。
    #       修复见 scripts/build_playbook.py::compute_budget。
    bgt = pb.get("budget") or {}
    chk("★playbook 含 budget 预算对齐块", bool(bgt),
        "" if bgt else "缺 budget（旧产物，请重跑 scripts/build_playbook.py）")
    if bgt:
        mp = int(bgt.get("max_pos") or 0)
        n = len(rows)
        # ⚠ 不可写成 `int(bgt.get("n_candidates") or -1)`：falsy-zero 缺陷 ——
        #   合法的 0（当日无任何可下单标的）会被 `or` 读成 -1 ⇒ 必然假红。
        #   缺字段（None）仍须判红，故用显式 None 检查。
        _nc = bgt.get("n_candidates")
        chk("★budget.n_candidates 与实际订单数一致",
            _nc is not None and int(_nc) == n, f"{_nc} vs {n}")
        chk("★budget 的 max_pos/cap_pct 与 gate 一致",
            mp == int(gate.get("max_pos") or 0)
            and abs(float(bgt.get("cap_pct") or 0) - float(gate.get("cap_pct") or 0)) < 1e-9,
            f"budget={mp}/{bgt.get('cap_pct')} gate={gate.get('max_pos')}/{gate.get('cap_pct')}")
        chk("★超并发上限时已按优先级截断到 max_pos（清单不得静默超发）",
            (not bgt.get("over_max_pos")) or int(bgt.get("keep_n") or 0) == mp,
            f"over={bgt.get('over_max_pos')} keep_n={bgt.get('keep_n')} max_pos={mp}")
        chk("★截断后目标权重 ≤ 档位总仓位上限",
            not bgt.get("over_cap_pct"),
            f"keep_target_w={bgt.get('keep_target_w_pct')}% vs cap={bgt.get('cap_pct')}%")
        chk("★budget 的 keep/drop 划分与订单行一一对应",
            sorted(list(bgt.get("keep_codes") or []) + list(bgt.get("drop_codes") or []))
            == sorted(r["ts_code"] for r in rows), "")

    # ---------- ⑥ ★ 确定性锁：离线重算 build_orders 与冻结结果逐位一致 ----------
    try:
        rebuilt = build_orders(pick, gate, float(pb.get("capital") or 0))
        rrows = rebuilt.get("rows") or []
        keys = ("ts_code", "theme", "buy_low", "buy_high", "stop_loss",
                "take_profit_1", "risk_pct", "reward_pct", "w_target_pct")
        same = (len(rrows) == len(rows)) and all(
            a.get(k) == b.get(k) for a, b in zip(rrows, rows) for k in keys)
        chk("★离线重算 build_orders 与冻结产物逐位一致（确定性）", same,
            f"重算 {len(rrows)} vs 冻结 {len(rows)}")
    except Exception as e:  # noqa: BLE001
        chk("★离线重算 build_orders 与冻结产物逐位一致（确定性）", False,
            f"{type(e).__name__}: {e}")

    # ---------- ⑦ 无未解析占位符（模板被改坏的常见症状）----------
    html = REPORT_DIR / f"playbook-{date}.html"
    if html.exists():
        txt = html.read_text(encoding="utf-8")
        # 8 = 当前模板的章节数；用 >=6 而不是 ==8，避免加/删章节时误报，
        # 只有模板被彻底改坏（章节塌成 0~1 个）才拦。
        chk("playbook HTML 无未解析占位符",
            txt.count("<h2>") >= 6 and "{date}" not in txt,
            f"<h2>×{txt.count('<h2>')}")
        chk("playbook HTML 无 None/nan 字面量泄漏",
            ">None<" not in txt and ">nan<" not in txt, "")
        # ★ 锁住 2026-10-01 修掉的缺陷：超并发上限时不得再宣称「未触顶 → 按清单全下」
        if bgt.get("over_max_pos"):
            chk("★超并发上限时报告已明示截断（且无「未触顶」误述）",
                "超并发上限·放弃" in txt and "未触顶" not in txt,
                f"放弃标记 {'有' if '超并发上限·放弃' in txt else '无'}"
                f"／未触顶 {'有' if '未触顶' in txt else '无'}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser(description="端到端冒烟测试（离线，读冻结产物）")
    ap.add_argument("--date", default=None)
    args = ap.parse_args()

    if args.date:
        date = args.date
    else:
        # ★ 只认 `theme_pick_<8位数字>.json`。此前直接取 `stem`，
        #   任何伴随文件（指纹 sidecar / 备份件）都会被当成一个「日期」——
        #   2026-10-03 实测：加了指纹 sidecar 后冒烟取到的是
        #   `theme_pick_20260930.json.fingerprint`，整轮断言全部对空跑。
        cands = sorted(s for s in
                       (p.stem.replace("theme_pick_", "") for p in
                        REPORT_DIR.glob("theme_pick_*.json"))
                       if len(s) == 8 and s.isdigit())
        if not cands:
            print("[smoke] reports/ 下没有 theme_pick_*.json", file=sys.stderr)
            return 1
        date = cands[-1]
        # ★ 2026-10-26（盘中实测）：`pick` 的 `as_of` 在盘中 = **今天**，
        #   而 `build_playbook` 用的是「最近已完成交易日」（今天还没收盘，计划书
        #   必须基于完整收盘数据）⇒ `playbook_<今天>.json` **本来就不存在**。
        #   这不是缺陷，是盘中必然的产物日期错配；若照旧取最大日期，会误报
        #   「存在 playbook_<今天> 失败」并把整轮断言在 2 项内中断。
        #   ⇒ 退到「theme_pick 与 playbook 都齐全的最近日期」再校验。
        _paired = [s for s in cands
                   if (REPORT_DIR / f"playbook_{s}.json").exists()]
        if _paired and date not in _paired:
            print(f"[smoke] 注意：{date} 无配套 playbook"
                  f"（盘中 pick 用今天、计划书基于最近已完成交易日）"
                  f"⇒ 本次校验改用配对齐全的 {_paired[-1]}")
            date = _paired[-1]
    print(f"[smoke] 端到端冒烟：{date}\n")

    run(date)
    failed = [r for r in _RESULTS if not r[0]]
    for ok, name, extra in _RESULTS:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({extra})" if extra else ""))
    print(f"\n合计 {len(_RESULTS)} 项，通过 {len(_RESULTS) - len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
