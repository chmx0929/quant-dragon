// 量化看盘 QuantBox — 客户端 bundle 源码：博主页（微博/知乎/B站/贴吧语料与博主推荐）
// 由 build.mjs 打包进 lib/client.js（npm run build）；不要手改产物。
//
// 数据全部来自仓库里已采集好的 artifacts/，不是实时抓取；页面只做汇总展示：
//   ① 各平台语料规模  ② 微博博主胜率榜  ③ 微博每日共识票
//   ④ B站热门视频  ⑤ 知乎高赞  ⑥ 跨平台高频关键词
import { h, useEffect, useState } from "./react.js";
import { API, api, describeError, fmt, fmtPct } from "./core.js";

const card = (key, children, style) =>
	h("div", { key, className: "lkb-card", style: Object.assign({ padding: "10px 12px", marginBottom: 8 }, style || {}) }, children);
const title = (key, text, note) =>
	h("div", { key, style: { display: "flex", alignItems: "baseline", gap: 8, marginBottom: 6 } }, [
		h("div", { key: "t", style: { fontSize: 12.5, fontWeight: 700 } }, text),
		note ? h("span", { key: "n", className: "lkb-status" }, note) : null,
	]);
const pct = (v) => (typeof v === "number" && Number.isFinite(v) ? fmtPct(v) : "—");
const num = (v) => (typeof v === "number" && Number.isFinite(v) ? fmt(v) : "—");
const link = (href, text) =>
	h("a", { href, target: "_blank", rel: "noreferrer", style: { color: "var(--dsw-alias-brand-primary,#4d6bfe)", textDecoration: "none" } }, text);

/** 微博三组表现（全部 / 个人 / 媒体）。 */
function WeiboStats({ stats }) {
	const groups = [
		["全部", stats.all], ["个人博主", stats.personal], ["媒体账号", stats.media],
	].filter(([, v]) => v && typeof v === "object");
	if (groups.length === 0) return null;
	return h("div", { style: { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(190px,1fr))", gap: 8 } },
		groups.map(([label, v]) =>
			h("div", { key: label, style: { border: "1px solid var(--dsw-alias-border-l1,#e5e7eb)", borderRadius: 8, padding: "8px 10px" } }, [
				h("div", { key: "l", style: { fontSize: 11.5, opacity: 0.7, marginBottom: 4 } }, label + " · " + (v.n ?? "—") + " 条可评估"),
				h("div", { key: "w", style: { fontSize: 15, fontWeight: 700 } }, "胜率 " + pct(v.win)),
				h("div", { key: "m", className: "lkb-status" }, "均值 " + pct(v.mean) + " · 扣成本 " + pct(v.mean_net)),
			]))
	);
}

export function BloggersTab({ onOpen }) {
	const [data, setData] = useState(null);
	const [err, setErr] = useState("");
	useEffect(() => {
		let alive = true;
		api(API.bloggers)
			.then((d) => { if (alive) setData(d); })
			.catch((e) => { if (alive) setErr(describeError(e)); });
		return () => { alive = false; };
	}, []);

	if (err !== "") return h("div", { className: "lkb-error" }, err);
	if (data === null) return h("div", { className: "lkb-emptyState" }, "正在汇总微博 / 知乎 / B站 / 贴吧语料…");

	const platforms = data.platforms || [];
	const weibo = data.weibo || {};
	const bloggers = data.bloggers || [];
	const consensus = data.consensus_daily || [];
	const bili = data.bili || [];
	const zhihu = data.zhihu || [];
	const keywords = data.keywords || [];

	return h("div", { style: { display: "flex", flexDirection: "column" } }, [
		card("head", [
			h("div", { key: "row", style: { display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap" } }, [
				h("span", { key: "t", style: { fontSize: 14, fontWeight: 700 } }, "博主 · 跨平台经验与推荐"),
				h("span", { key: "u", className: "lkb-status" }, data.updated_at ? "语料更新 " + data.updated_at.slice(0, 16).replace("T", " ") : ""),
				h("span", { key: "d", className: "lkb-status" }, (data.total_docs || 0).toLocaleString("en-US") + " 篇跨平台语料"),
			]),
			h("div", { key: "n", className: "lkb-status", style: { marginTop: 4 } },
				"只做汇总：微博看博主胜率与共识票，B站/知乎看方法论；贴吧正文被反爬，暂不可用。"),
		]),

		card("platforms", [
			title("t", "平台覆盖"),
			h("div", { key: "g", style: { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(180px,1fr))", gap: 8 } },
				platforms.map((p) =>
					h("div", { key: p.key, style: { border: "1px solid var(--dsw-alias-border-l1,#e5e7eb)", borderRadius: 8, padding: "8px 10px" } }, [
						h("div", { key: "n", style: { fontSize: 13, fontWeight: 700 } }, p.name),
						h("div", { key: "d", style: { fontSize: 18, fontWeight: 700, margin: "2px 0" } },
							(p.docs || 0).toLocaleString("en-US") + " " + (p.unit || "")),
						h("div", { key: "x", className: "lkb-status", style: { lineHeight: 1.5 } }, p.note || ""),
					])))
		]),

		card("weibo", [
			title("t", "微博 · 推荐表现", "下一交易日开盘买、次日开盘卖，扣 0.369% 成本"),
			h(WeiboStats, { stats: weibo }),
			consensus.length > 0 ? h("div", { key: "cs", style: { marginTop: 8 } }, [
				h("div", { key: "l", className: "lkb-status", style: { marginBottom: 4 } }, "同一只票被几位博主同时提到（共识强度）"),
				h("table", { key: "t", className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
					h("thead", { key: "h" }, h("tr", null, ["提及人数", "样本", "胜率", "均值"].map((x) => h("th", { key: x }, x)))),
					h("tbody", { key: "b" }, (weibo.consensus_stats || []).map((r) =>
						h("tr", { key: r.count }, [h("td", { key: 0 }, r.count + " 人"), h("td", { key: 1 }, num(r.n)), h("td", { key: 2 }, pct(r.win)), h("td", { key: 3 }, pct(r.mean))]))),
				]),
			]) : null,
		]),

		bloggers.length > 0 ? card("kol", [
			title("t", "微博 · 博主胜率榜", "n≥8 的博主，按样本数排序"),
			h("table", { key: "t", className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
				h("thead", { key: "h" }, h("tr", null, ["博主", "类型", "样本", "胜率", "均值", "扣成本"].map((x) => h("th", { key: x }, x)))),
				h("tbody", { key: "b" }, bloggers.map((b) =>
					h("tr", { key: b.name }, [
						h("td", { key: 0 }, b.name),
						h("td", { key: 1 }, b.personal ? "个人" : "媒体"),
						h("td", { key: 2 }, num(b.n)),
						h("td", { key: 3 }, pct(b.win)),
						h("td", { key: 4 }, pct(b.mean)),
						h("td", { key: 5 }, pct(b.meanNet)),
					]))),
			]),
		]) : null,

		consensus.length > 0 ? card("daily", [
			title("t", "微博 · 每日共识票", "点股票名直接打开 K 线"),
			h("table", { key: "t", className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
				h("thead", { key: "h" }, h("tr", null, ["日期", "股票", "提及博主数", "博主"].map((x) => h("th", { key: x }, x)))),
				h("tbody", { key: "b" }, consensus.map((r, i) =>
					h("tr", { key: r.date + r.code + i }, [
						h("td", { key: 0 }, r.date),
						h("td", { key: 1 }, [
							h("span", { key: "n", className: "lkb-name", style: { cursor: onOpen ? "pointer" : "default" }, onClick: () => onOpen && onOpen(r.code, r.name) }, r.name || r.code),
							h("span", { key: "c", className: "lkb-code" }, " " + r.code),
						]),
						h("td", { key: 2 }, r.count + " 人"),
						h("td", { key: 3, style: { opacity: 0.75 } }, (r.bloggers || []).join("、")),
					]))),
			]),
		]) : null,

		bili.length > 0 ? card("bili", [
			title("t", "B 站 · 热门视频", "按播放量排序；仅作方法论参考"),
			h("div", { key: "l", style: { display: "flex", flexDirection: "column", gap: 6 } }, bili.map((v, i) =>
				h("div", { key: i, style: { display: "flex", gap: 8, alignItems: "baseline" } }, [
					h("span", { key: "p", className: "lkb-status", style: { minWidth: 54 } }, (v.play || 0).toLocaleString("en-US") + " 播"),
					h("span", { key: "t", style: { flex: 1, minWidth: 0 } }, link(v.url, v.title || v.url)),
					h("span", { key: "a", className: "lkb-status" }, v.author + (v.date ? " · " + v.date : "")),
				])))
		]) : null,

		zhihu.length > 0 ? card("zhihu", [
			title("t", "知乎 · 高赞长文", "按赞同数排序"),
			h("div", { key: "l", style: { display: "flex", flexDirection: "column", gap: 8 } }, zhihu.map((z, i) =>
				h("div", { key: i }, [
					h("div", { key: "h", style: { display: "flex", gap: 8, alignItems: "baseline" } }, [
						h("span", { key: "v", className: "lkb-status", style: { minWidth: 54 } }, (z.votes || 0) + " 赞"),
						h("span", { key: "q", style: { flex: 1, minWidth: 0, fontWeight: 600 } }, link(z.url, z.question || "（无标题）")),
						h("span", { key: "a", className: "lkb-status" }, z.author),
					]),
					h("div", { key: "e", className: "lkb-status", style: { marginLeft: 62, lineHeight: 1.5 } }, z.excerpt || ""),
				])))
		]) : null,

		keywords.length > 0 ? card("kw", [
			title("t", "跨平台高频关键词", "按出现文档数；只代表讨论热度，不是收益证据"),
			h("div", { key: "c", className: "lkb-chipRow" }, keywords.map((k) =>
				h("span", { key: k.word, className: "lkb-chip", title: k.count + " 篇" }, k.word + " " + k.count))),
		]) : null,
	]);
}
