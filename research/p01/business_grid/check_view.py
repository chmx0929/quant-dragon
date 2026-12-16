"""只有生成看板时才需要 Playwright。验证本地独立文件的链接、交互和原始结果。"""

import argparse

import pandas as pd

from .settings import OUT, check, require, save


def verify(browser, stage, theme, width):
    file = OUT / ("index.html" if stage == "cross" else "fixed.html")
    page = browser.new_page(viewport=dict(width=width, height=950), color_scheme=theme)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on(
        "request",
        lambda r: errors.append(r.url)
        if r.url.startswith(("http:", "https:"))
        else None,
    )
    page.goto(file.as_uri())
    page.set_default_timeout(5000)

    def text(key):
        return page.locator("#" + key).inner_text()

    def click(tab):
        page.locator(f"[data-page={tab}]").click()
        require(page.locator("#" + tab).is_visible(), f"切换页面失败 {tab}")
        require(
            page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),
            f"布局横向溢出 {tab}",
        )

    def options(k):
        return page.locator("#" + k + " option").evaluate_all(
            "els=>els.map(x=>x.value)"
        )

    def choose(k, v):
        page.select_option("#" + k, value=v)

    click("overview")
    require(
        "+1,255.99%" in text("keyTable")
        and "-6.60%" in text("keyTable")
        and "51.05%" in text("keyTable"),
        "固定净值偏差",
    )
    require(
        page.locator("#plot svg").count() == 1
        and page.locator("#plot circle").count() == 6,
        "曲线丢失",
    )
    if width > 900:
        page.screenshot(path=str(OUT / f"{stage}_preview.png"))
    params = pd.read_csv(OUT / f"evaluation/{stage}/parameters.csv")
    for choice in options("pick"):
        choose("pick", choice)
        if choice != "fixed":
            for r in params[params.choice == choice].itertuples():
                value = f"{(r.equity - 1) * 100:,.2f}%"
                require(value in text("keyTable"), f"界面参数不符 {choice} {value}")
    choose("pick", "fixed")
    choose("period", "2023")
    require(text("readDay").startswith("2023-"), "年份没有变更")
    page.locator("#log").uncheck()
    page.locator("#cursor").press("Home")
    require(text("readDay").startswith("2023-01"), "滑块没有同步")
    page.click("#locate")
    click("proof")
    choose("proofMode", "joint_fin")
    page.fill("#query", "金地集团")
    require(
        "物业管理" in text("detail")
        and "6.62%" in text("detail")
        and "3 / 33" in text("detail"),
        "收入龙头举证失败",
    )
    page.fill("#query", "未命中字串")
    require("没有匹配" in text("detail"), "空筛选结果异常")
    page.fill("#query", "")
    page.locator("#trades [data-turn='1']").click()
    page.locator("#trades [data-row]").first.click()
    require("最晚公告" in text("detail"), "财报举证不可用")
    choose("reason", "已平仓")
    require("10 项" in text("removed"), "线上成交归因不全")
    click("selection")
    choose("strategy", "full")
    choose("origin", "joint_fin")
    require(
        "买点" in text("params") and "线上分类" in text("transfer"),
        "交叉参数缺少对应记录",
    )
    choose("walkRisk", "prior")
    require(
        "202.14%" in text("walk") and "25.62%" in text("robust")
        if stage == "grid"
        else "202.14%" in text("walk"),
        "滚动或同期配对偏差",
    )
    choose("walkRisk", "standard")
    choose("carry", "hold")
    require(
        "+879.96%" in text("walk") and "-27.22%" in text("walk"), "跨年持仓复算未对齐"
    )
    click("eligibility")
    choose("book", "long")
    require("60.10%" in text("newrisk") or "23.81%" in text("newrisk"), "停机口径缺失")
    page.fill("#conceptQuery", "西部大开发")
    require("追加排除" in text("taxonomy"), "非业务标签没有排除")
    page.fill("#conceptQuery", "")
    choose("statusFilter", "保留")
    require("323 项" in text("taxonomy"), "清洗数量错误")
    click("criteria")
    require(
        "-6.60%" in text("basis") and "480" in text("criteriaNote"),
        "业务条件默认设置未对齐",
    )
    choose("mainShare", "largest10")
    require(
        "-18.58%" in text("basis") and "-25.19%" in text("supplement"),
        "主营最大单项或补证不符",
    )
    choose("peerCount", "both")
    choose("changingAxis", "lead")
    require("仅第 1 名" in text("changeOne"), "收入名次切换失败")
    for k in options("criteriaChoice"):
        choose("criteriaChoice", k)
        require("线上原参数" in text("basis"), "少了原参数参照")
    page.click("#criteriaReset")
    require(
        "-6.60%" in text("basis") and "21 个交易日" in text("recentNote"),
        "无法返回主口径",
    )
    page.locator("#recentDays [data-turn='1']").click()
    require("8–14" in text("recentDays"), "近期核对不能翻页")
    click("additional")
    choose("suiteType", "historical")
    choose("suiteChoice", "train")
    choose("suiteSource", "joint_fin")
    require(
        "+11.52%" in text("suiteResults") and "买方" in text("suiteSpec"),
        "旧卖点时间切分不符",
    )
    for name in options("suiteType"):
        choose("suiteType", name)
        for k in options("suiteChoice"):
            choose("suiteChoice", k)
            require(
                "undefined" not in text("additional")
                and "NaN" not in text("additional")
                and "停开后" in text("suiteTransfer"),
                "扩展参数结果缺失",
            )
    click("execution")
    require("+88.08%" in text("cap") and "-15.36%" in text("cap"), "竞价量敏感性偏差")
    choose("liquidity", "all")
    choose("block", "40")
    choose("cost", "1")
    require("09:31" in text("delay"), "分钟数据未显示")
    click("notes")
    links = page.locator("#links a").evaluate_all(
        "els=>els.map(x=>x.getAttribute('href'))"
    )
    for val in links:
        path = (OUT / val).resolve()
        require(
            path.is_relative_to(OUT) and path.is_file() and path.stat().st_size > 0,
            "失效链接 " + val,
        )
    require(not errors, str(errors))
    page.close()
    return dict(stage=stage, width=width, theme=theme, links=len(links), errors=errors)


def main():
    from playwright.sync_api import sync_playwright

    cli = argparse.ArgumentParser()
    cli.add_argument("stage", choices=("grid", "cross"))
    args = cli.parse_args()
    check()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            results = []
            for width, theme in (
                (1280, "light"),
                (768, "dark"),
                (360, "light"),
                (320, "dark"),
            ):
                row = verify(browser, args.stage, theme, width)
                print(row, flush=True)
                results.append(row)
        finally:
            browser.close()
    save(f"qa_{args.stage}.json", results)


if __name__ == "__main__":
    main()
