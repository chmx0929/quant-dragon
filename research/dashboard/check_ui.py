"""本机可选的浏览器回归。需要 Playwright 和 Edge，完全离线，不触发项目任务。"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

from .model import OUT
from .catalog import RETIRED

VERIFY_ALL = r"""
async () => {
  const check=(assertion, label)=>{if(!assertion)throw new Error(label);};
  const equal=(x,y)=>(x==null&&y==null)||(finite(x)&&finite(y)&&Math.abs(x-y)<1e-6);
  const tags=[...Object.values(presets), ...Object.values(homeChoices).flat(), ...Object.values(COMPS).flatMap(c=>c[1])];
  check(tags.every(k=>byId.has(k)),"预设索引");
  check(Object.values(starts).every(k=>tableMap.has(k)),"参数入口");
  check(uniq(profiles.map(p=>p.id)).length===profiles.length,"回放 id");
  check(uniq(dataTables.map(t=>t.id)).length===dataTables.length,"参数表 id");
  let count=0, rows=0, trades=0, aggregate=0;
  for(const p of profiles) {
    const t=await unpack(p.id), m=summarize({p,t},p.start,p.end);
    count++;trades+=t.rows.length;if(p.aggregate)aggregate++;
    for(const [key,field] of Object.entries({total:"total",n:"n",win:"win",dd:"dd",mean:"avg",open:"open"})){
      check(equal(m[field],p.metrics[key]),p.id+" "+key+" "+m[field]+" / "+p.metrics[key]);
    }
    if(!m.line){
      check(m.total===null&&m.dd===null&&m.line===null,"事件出现账户曲线 "+p.id);
      continue;
    }
    const years=uniq(m.days.map(d=>d.slice(0,4)));
    const periods=years.map(y=>{
      const days=m.days.filter(d=>d.startsWith(y));return summarize({p,t},days[0],days.at(-1));
    });
    const multiple=periods.reduce((v,item)=>v*(1+item.total/100),1);
    check(equal(100*(multiple-1),m.total),p.id+" 分年复合");
    if(!p.aggregate)check(periods.reduce((n,r)=>n+r.n,0)===p.metrics.n,p.id+" 分年已结");
    else if(years.length>1)check(periods.every(r=>r.win===null&&r.n===null),p.id+" 汇总伪造逐笔");
    if(t.realized)check(equal(m.total,summarize({p,t},p.start,p.end,true).total),p.id+" H01 平仓");
  }
  for(const t of DB.tables){
    const d=await unpack(t.id);
    check(d.rows.length===t.count&&d.rows.every(r=>r.length===t.columns.length),t.id+" 参数数据");
    if(d.ids)check(d.ids.every(v=>!v||byId.has(v))&&d.ids.length===t.count,t.id+" 链接");
    rows+=t.count;
  }
  // 切片截止日不能偷看退出日，区间最初的浮亏也必须计入回撤。
  const r=["1","a","20260105","20260108",6,"T","","盈利",1,1.06,"后验说明",null,"09:30","09:30"];
  const x={p:{start:"20260105",end:"20260108",mode:"nav"},t:{rows:[r],dates:["20260105","20260106","20260107","20260108"],nav:[1,.9,.95,1.06]}};
  const part=summarize(x,"20260106","20260107");
  check(equal(part.total,-5)&&equal(part.dd,10)&&part.open===1&&!part.n,"区间盯市");
  check(part.rows[0][9]==null&&!part.rows[0][10]&&!part.rows[0][3],"区间隐藏未来卖价");
  x.p.mode="event";
  S.asof=true;check(!summarize(x,"20260105","20260107").n,"事件截至期末");
  S.asof=false;check(summarize(x,"20260105","20260107").n===1,"按入场归属事件");
  check(csvCell("=1+2").startsWith("\"'")&&csvCell(-3)==='"-3"',"导出文本处理");
  return {views:count,aggregates:aggregate,trades,tables:DB.tables.length,rows};
}
"""


def check_download(page, selector, expected):
    with page.expect_download() as saved:
        page.locator(selector).first.click()
    with saved.value.path().open(encoding="utf-8-sig", newline="") as f:
        header, *rows = csv.reader(f)
    assert len(rows) == expected and all(len(r) == len(header) for r in rows)
    return header, rows


def interaction(page):
    def action(op, v=None):
        sel = f'[data-do="{op}"]' + (f'[data-v="{v}"]' if v is not None else "")
        page.locator(sel).first.click()

    def tab(name):
        page.locator(f'nav [data-v="{name}"]').click()

    def wait(expr):
        page.wait_for_function(expr)

    def numeric(expr, n):
        wait(f"({expr}) === {n}")

    assert page.locator(".home-card").count() == 6
    assert page.locator(".online-area .home-card").count() == 1
    assert page.locator(".research-area .home-card").count() == 2
    assert not page.locator("#feature-hmq").is_visible()
    selected = page.locator("#home-p01").input_value()
    if page.evaluate("byId.has(liveRoleId)"):
        assert selected == "lab-cond-peer-12-4-19-1-full"
        metrics = page.locator("#feature-p01 .home-metrics").inner_text().replace(",", "")
        assert "1255.99%" in metrics and "56.25%" in metrics and "21.62%" in metrics
    else:
        assert selected == "p01-standard"
    assert page.locator("#home-core").input_value() == "core-balanced-fine-long"
    if page.locator("#same-cost").count():
        assert page.locator("#same-cost tbody tr").count() == 8
        assert "288.09%" in page.locator("#same-cost").inner_text()
        action("uniform", "last47")
        assert "-1.10%" in page.locator("#same-cost").inner_text()
        action("uniform", "full")
    action("compare-home")
    wait(f"current?.compare && current.main.p.id==='{selected}'")
    assert page.evaluate("S.choice.join(',')") == selected + ",core-balanced-fine-long"
    tab("home")
    page.locator("#retired-research summary").click()
    page.select_option("#home-hmq", "hmq-moderate")
    wait(
        "document.querySelector('#feature-hmq .home-metrics').textContent.includes('111')"
    )
    action("compare-home")
    wait(f"current?.compare && current.main.p.id==='{selected}'")
    assert page.evaluate("[current.from,current.to,current.dates.length]") == [
        "20220104",
        "20261204",
        1192,
    ]
    assert page.evaluate("S.choice.includes('hmq-moderate')")
    action("compare-preset", "pair")
    numeric("current.compareData?.values.length", 3)
    check_download(page, '[data-do="export-compare"]', 3)
    action("compare-search")
    page.fill("#quick", "H01 原规则")
    action("compare-add", "hmq-base")
    numeric("current.compareData?.values.length", 4)
    action("compare-remove", "hmq-base")
    numeric("current.compareData?.values.length", 3)
    tab("study")
    page.wait_for_selector(".peer-check")
    numeric("current.main.n", 114)
    action("period", "47")
    numeric("current.dates.length", 47)
    action("period", "2025")
    page.wait_for_selector("#peers-data tbody tr")
    action("peers-compare")
    wait(
        "current.compare && current.from.startsWith('2025') && current.to==='20251231'"
    )
    page.go_back()
    wait("!current.compare && current.from.startsWith('2025')")
    action("period", "all")
    numeric("current.dates.length", 1192)
    action("metric", "values")
    page.uncheck("#benchmark")
    page.reload()
    page.wait_for_selector("#plot svg")
    assert page.evaluate("S.chart==='values' && !S.index")
    page.locator("#plot svg").focus()
    page.keyboard.press("ArrowLeft")
    page.wait_for_selector("#tip:visible")
    page.keyboard.press("Escape")
    bounds = page.locator("#plot svg").bounding_box()
    x, y, w = bounds["x"], bounds["y"], bounds["width"]
    page.mouse.move(x + w * 0.35, y + 35)
    page.mouse.down()
    page.mouse.move(x + w * 0.6, y + 35, steps=6)
    page.mouse.up()
    wait("current.dates.length > 150 && current.dates.length < 600")
    action("period", "all")
    page.select_option("#result-filter", "win")
    numeric("current.filtered.length", 47)
    h, r = check_download(page, '[data-do="export-trades"]', 47)
    assert all(float(row[h.index("已结收益%")]) > 0 for row in r)
    page.fill("#trade-q", r[0][h.index("代码")])
    action("trade-open", "0")
    page.wait_for_selector("dialog[open] .trade-info")
    action("trade-focus")
    wait("current.dates.length<100")
    action("group", "hmq")
    numeric("current.main.n", 13)
    page.select_option("#choose-strategy", "hmq-open-baseline")
    wait("current.main.p.id==='hmq-open-baseline'")
    d = page.evaluate("current.main.dd")
    action("settle", "realized")
    wait("current.main.mode==='settled'")
    assert page.evaluate("current.main.dd") < d
    action("group", "core")
    numeric("current.main.n", 312)
    page.wait_for_selector("#trial-data tr.active")
    assert "75.612%" in page.inner_text("#trial-data tr.active")
    page.locator("#plot svg").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("dialog[open].day-report")
    assert "原账户现金" in page.inner_text("#overlay")
    action("modal-close")
    page.evaluate("dayReport(current.dates.indexOf('20220406'))")
    assert "0 / 3" in page.inner_text("#overlay")
    assert "97.63%" in page.inner_text("#overlay")
    page.locator('[data-do="day-shift"]').last.click()
    assert "2022-04-07" in page.inner_text("#overlay")
    action("modal-close")
    h, r = check_download(page, '[data-do="export-curve"]', 1197)
    assert sum(int(float(row[h.index("当日卖出")])) for row in r) == 312
    assert page.evaluate("current.main.done.every(t=>t[9]>0)")
    page.select_option("#trial-key", "wait")
    page.select_option("#trial-period", "short")
    wait("document.querySelector('#trial-data tr.active').innerText.includes('1.953%')")
    page.select_option("#choose-period", "short")
    numeric("current.main.n", 6)
    assert page.evaluate("current.dates.length") == 47
    page.select_option("#choose-source", "fine")
    wait("current.main.p.source==='fine'")
    action("group", "theme")
    numeric("current.main.n", 13)
    page.locator("#plot svg").click()
    assert "已结事件" in page.inner_text("#overlay")
    action("modal-close")
    page.check("#event-asof")
    action("group", "blog")
    numeric("current.main.n", 470)
    numeric("current.main.open", 28)
    tab("compare")
    action("compare-preset", "blog")
    wait("current.compare&&current.event")
    check_download(page, '[data-do="export-compare"]', 5)
    tab("library")
    action("lib-type", "retired")
    numeric("libItems.length", len(RETIRED))
    assert "旧选股、因子" in page.locator("#workspace").inner_text()
    page.keyboard.press("/")
    page.fill("#quick", "D02 低市值与广度")
    action("open", "d02-verify-breadth-10")
    numeric("current.main.n", 106)
    action("files", "d02-verify-breadth-10")
    assert page.locator("#overlay a").count() > 0
    action("modal-close")
    action("group", "archive")
    wait("current.main.p.aggregate")
    action("period", "2026")
    assert page.evaluate("current.main.n===null && current.main.win===null")
    tab("grids")
    action("grid-group", "hmq")
    wait("G.loaded&&G.key==='hmq-check'")
    page.select_option("#eq-1", label="双倍滑点")
    numeric("G.total", 6)
    check_download(page, '[data-do="grid-export"]', 6)
    action("grid-detail", "0")
    page.wait_for_selector("#overlay .grid-info")
    page.locator('#overlay [data-do="open"]').first.click()
    wait("current.main.p.id==='hmq-base-double_slippage'")
    print("交互、区间、原档与 CSV 均通过", flush=True)


def role_comparison(page):
    """核对联动全期、空仓重启的来源，以及独立的分钟事件展示。"""
    page.locator('nav [data-v="home"]').click()
    page.wait_for_selector(".home-card")
    if not page.evaluate("Boolean(COMPS.roles)"):
        return
    card = page.locator("#role-cost")
    assert (
        card.locator('table[aria-label="角色与 P01 同费比较"] tbody tr').count() == 10
    )
    assert card.locator("#role-original tbody tr").count() == 6
    card.locator("#role-original summary").click()
    assert "143.72%" in card.locator("#role-original").inner_text()
    card.locator("#role-original summary").click()
    assert "1,255.99%" in card.inner_text() or "1255.99%" in card.inner_text()
    assert "813.93%" in card.inner_text()
    assert "1069.85%" in card.inner_text().replace(",", "")
    for preset, size, expected in [
        ("rolereview", 25, "198.29%"),
        ("roleshort", 2, "1.54%"),
        ("roles", 99, "813.93%"),
    ]:
        card.locator('[data-do="role-period"][data-v="' + preset + '"]').click()
        assert expected in card.inner_text()
        sample = (
            "reset-review"
            if preset == "rolereview"
            else "reset-short"
            if preset == "roleshort"
            else "full"
        )
        assert (
            card.locator(
                '#role-original button[data-v="lab-orig-peer-0-4-19-' + sample + '"]'
            ).count()
            == 1
        )
        card.locator('[data-do="role-compare"]').click()
        page.wait_for_function(
            "id=>current?.compare && current.all?.length===5 && "
            "current.all[3].p.id===COMPS[id][1][3]",
            arg=preset,
        )
        assert page.evaluate("current.summarized[3].n") == size
        page.locator('nav [data-v="home"]').click()
        card.wait_for()
    card.locator('[data-do="grid-open"][data-v="role-grid"]').click()
    page.wait_for_function("G.loaded && G.key==='role-grid' && G.total===20832")
    for key, size in [
        ("role-risk", 60),
        ("role-extra", 29568),
        ("role-extra-time", 192),
        ("role-decision", 90),
        ("role-fixed", 72),
        ("role-shuffle", 8),
        ("role-dependence", 608),
        ("role-search", 72),
        ("role-decisions", 1022),
        ("role-switches", 256),
        ("role-effects", 26),
        ("role-opportunity", 2352),
        ("role-sameday", 32),
        ("role-axes", 1120),
        ("role-sells", 192),
        ("role-local", 13104),
    ]:
        page.locator('nav [data-v="home"]').click()
        if key in {
            "role-decision",
            "role-fixed",
            "role-shuffle",
            "role-dependence",
            "role-search",
            "role-decisions",
            "role-switches",
            "role-effects",
        }:
            details = card.locator("#role-evidence")
            if not details.evaluate("node=>node.open"):
                details.locator("summary").click()
        card.locator('[data-do="grid-open"][data-v="' + key + '"]').click()
        page.wait_for_function(
            "x=>G.loaded && G.key===x[0] && G.total===x[1]",
            arg=[key, size],
        )
        if key == "role-extra":
            for column, label in enumerate(
                [
                    "价格联动",
                    "12 同群强优先",
                    "4 避弹性或小弟弱",
                    "19 跟随弱替代普通卖点，保留回撤与到期",
                ]
            ):
                page.select_option("#eq-" + str(column), label=label)
            page.wait_for_function("G.key==='role-extra' && G.total===1")
            assert page.evaluate(
                "G.rows[0][4]===96 && Math.abs(G.rows[0][6]-1255.99)<0.0051"
            )
            check_download(page, '[data-do="grid-export"]', 1)
    for column, label in enumerate(
        ["价格联动", "5.5", "9.5", "3", "跟随弱替代普通卖点，保留回撤与到期"]
    ):
        page.select_option("#eq-" + str(column), label=label)
    page.wait_for_function("G.key==='role-local' && G.total===1")
    assert page.evaluate("G.rows[0][5]===99 && Math.abs(G.rows[0][7]-813.93)<0.0051")
    check_download(page, '[data-do="grid-export"]', 1)
    page.locator('nav [data-v="home"]').click()
    card.locator('[data-do="grid-open"][data-v="role-comparison"]').click()
    page.wait_for_function("G.loaded && G.key==='role-comparison' && G.total>60")
    page.locator('[data-do="grid-detail"][data-v="0"]').first.click()
    page.locator('#overlay [data-do="open"]').first.click()
    page.wait_for_function("!current.compare && !!current.main")
    page.locator('nav [data-v="compare"]').click()
    for key in ("roleslots", "rolefilters", "roleoriginal", "roleextra", "roletriple"):
        page.locator('[data-do="compare-preset"][data-v="' + key + '"]').click()
        page.wait_for_function(
            "id=>current?.compare && current.all?.[4]?.p.id===COMPS[id][1][4]",
            arg=key,
        )
        check_download(page, '[data-do="export-compare"]', 5)
    if page.evaluate('byId.has("multirole-observed-confirm")'):
        page.evaluate("navigate('study',{id:'multirole-observed-confirm'})")
        page.wait_for_function("current?.main?.p.id==='multirole-observed-confirm'")
        assert page.evaluate("current.main.n===266 && current.main.total===null")
    page.evaluate("navigate('study',{id:'lab-lower-peer-550-19-full'})")
    page.wait_for_function("current?.main?.p.id==='lab-lower-peer-550-19-full'")
    assert page.evaluate("current.main.n===99")
    check_download(page, '[data-do="export-trades"]', 99)
    print("角色联动、重启窗口与成交导出均通过", flush=True)


def packs(page):
    for key, count in page.evaluate("DB.packs.map(t=>[t.key,t.count])"):
        page.evaluate("id=>navigate('grids',{table:id})", key)
        page.locator('[data-do="grid-load"]').click()
        page.wait_for_selector("#grid-data tbody tr")
        assert page.evaluate("G.total") == count
        print(f"{key} · {count:,} 行", flush=True)
        page.locator('[data-do="grid-page"][data-v="1"]').first.click()
        page.wait_for_function("G.done===G.seq && G.begin>0")
        if key == "joint-all":
            page.select_option("#eq-0", label="周五")
            page.wait_for_function("G.done===G.seq && G.total===59049")
        if key == "role-combos":
            for col, label in enumerate(
                [
                    "P01 标准门",
                    "价格联动",
                    "1–120",
                    "0 原排序",
                    "25 ≤9.5%且开盘低于+3%",
                    "19 跟随弱替代普通卖点，保留回撤与到期",
                ]
            ):
                page.select_option("#eq-" + str(col), label=label)
            page.wait_for_function("G.done===G.seq && G.total===1")
            assert page.evaluate(
                "G.rows[0][6]===88 && Math.abs(G.rows[0][8]-383.65)<0.0051"
            )
            check_download(page, '[data-do="grid-export"]', 1)
        if key == "role-selection":
            page.select_option("#eq-0", label="冻结项")
            page.wait_for_function("G.done===G.seq && G.total===1")
            assert page.evaluate("G.rows[0].at(-1)===395573 && G.rows[0].at(-2)===1")
        if key in ("role-history-base", "role-history-safety"):
            page.select_option("#eq-0", label="事后示例")
            page.wait_for_function("G.done===G.seq && G.total===1")
            if key.endswith("-safety"):
                assert page.evaluate(
                    "G.rows[0][12]===154 && Math.abs(G.rows[0][14]-144.95)<0.0051 && G.rows[0].at(-1)===51744"
                )
            else:
                assert page.evaluate(
                    "G.rows[0][12]===157 && G.rows[0].at(-1)===1080744"
                )
        if key != "core-all":
            continue
        page.select_option("#eq-1", label="通过")
        page.wait_for_function("G.done===G.seq && G.total===1964")
        page.select_option("#eq-12", label="下一轮或10日")
        page.wait_for_function("G.done===G.seq && G.total===38")
        header, rows = check_download(page, '[data-do="grid-export"]', 38)
        assert all(row[header.index("收盘卖点")] == "下一轮或10日" for row in rows)
        page.locator('[data-do="grid-reset"]').click()
        page.locator('[data-do="grid-sample"]').click()
        page.select_option("#grid-sort", label="较低胜率%")
        page.wait_for_function("G.done===G.seq && G.total>0")
        assert page.evaluate("G.rows.every((r,i)=>!i||r[G.sort]<=G.rows[i-1][G.sort])")
        assert page.evaluate("G.rows.every(r=>r[17]>=30&&r[29]>=30)")
        page.fill("#high-0", "29")
        page.wait_for_function("G.done===G.seq&&G.total===0")
    page.locator('nav [data-v="home"]').click()
    assert page.evaluate("wkr===null && loader===null")


def small_screen(page):
    page.set_viewport_size({"width": 390, "height": 844})
    for tab, selector in [
        ("home", ".home-card"),
        ("study", ".kpi"),
        ("compare", ".chosen"),
        ("grids", "#grid-data"),
        ("library", "#lib-count"),
    ]:
        page.locator(f'nav [data-v="{tab}"]').click()
        page.wait_for_selector(selector)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), tab
    print("390 像素视口五页通过", flush=True)


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--channel", default="msedge", choices=["msedge", "chrome", "chromium"]
    )
    parser.add_argument("--skip-packs", action="store_true", help="跳过按需加载的大表")
    parser.add_argument("--html", type=Path, default=OUT / "dashboard.html")
    args = parser.parse_args()
    path = args.html.resolve(strict=True)
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel, headless=True)
        try:
            page = browser.new_page(
                offline=True,
                viewport={"width": 1366, "height": 940},
                accept_downloads=True,
            )
            page.set_default_timeout(18000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on(
                "request",
                lambda r: errors.append("外连 " + r.url)
                if r.url.startswith(("https:", "http:"))
                else None,
            )
            page.on(
                "console",
                lambda m: errors.append(m.text[:180]) if m.type == "error" else None,
            )
            page.goto(path.as_uri())
            page.wait_for_selector(".home-card")
            print(page.evaluate(VERIFY_ALL), flush=True)
            interaction(page)
            role_comparison(page)
            if not args.skip_packs:
                page.set_default_timeout(60000)
                packs(page)
            small_screen(page)
            assert not errors, errors[:5]
        finally:
            browser.close()
    print("浏览器离线回归通过")


if __name__ == "__main__":
    main()
