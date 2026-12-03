// 量化看盘 QuantBox — 量化 Tab：quant-dragon 今日/策略/健康/台账/回测
import { h, useEffect, useRef, useState } from "./react.js";
import { API, api, describeError, fmt, fmtPct } from "./core.js";

const SEG = [
	{ key: "today", label: "今日" },
	{ key: "screen", label: "选股" },
	{ key: "strategy", label: "策略" },
	{ key: "health", label: "健康" },
	{ key: "ledger", label: "台账" },
	{ key: "backtest", label: "回测" },
];

function Card({ label, value, tone }) {
	return h("div", { style: { flex: "1 1 120px", minWidth: 110, padding: "10px 12px", background: "var(--dsw-alias-bg-base,#fff)", border: "1px solid var(--dsw-alias-border-l1,#eef0f3)", borderRadius: 10 } }, [
		h("div", { key: "l", style: { fontSize: 11, color: "var(--dsw-alias-label-secondary,#7c8290)" } }, label),
		h("div", { key: "v", style: { fontSize: 21, fontWeight: 800, marginTop: 3, color: tone || "inherit", fontVariantNumeric: "tabular-nums" } }, value),
	]);
}

function Picks({ pick, onOpen }) {
	const raw = pick.orders && Array.isArray(pick.orders.rows) && pick.orders.rows.length
		? pick.orders.rows
		: (Array.isArray(pick.buy_recommendations) ? pick.buy_recommendations : []);
	if (!raw.length) return h("div", { className: "lkb-status" }, pick.skip_reason || "今日 0 推荐（range 日或题材闸门未通过）");
	return h("div", { style: { overflowX: "auto" } }, h("table", { className: "lkb-table", style: { width: "100%", borderCollapse: "collapse", fontSize: 12.5 } }, [
		h("thead", { key: "h" }, h("tr", null, ["代码", "名称", "题材", "阶段", "预测超额"].map((x, i) => h("th", { key: i, style: { textAlign: i === 4 ? "right" : "left", padding: "7px 8px", borderBottom: "1px solid var(--dsw-alias-border-l1,#eef0f3)" } }, x)))),
		h("tbody", { key: "b" }, raw.map((r) => {
			const code = r.ts_code || r.code || "";
			return h("tr", { key: code, style: { cursor: "pointer" }, onClick: () => onOpen && onOpen(code, r.name) }, [
				h("td", { key: "c", style: { padding: "7px 8px", fontFamily: "ui-monospace, monospace" } }, code),
				h("td", { key: "n", style: { padding: "7px 8px" } }, r.name || ""),
				h("td", { key: "t", style: { padding: "7px 8px" } }, r.theme || ""),
				h("td", { key: "s", style: { padding: "7px 8px" } }, r.stage || "—"),
				h("td", { key: "x", style: { padding: "7px 8px", textAlign: "right" } }, r.excess_score === null || r.excess_score === undefined ? "—" : fmt(r.excess_score * 100, 1) + "%"),
			]);
		})),
	]));
}

function Backtest() {
	const [form, setForm] = useState({ start: "2025-01-01", end: "", top_n: "3", hold_days: "3", stop_pct: "0", capital: "100" });
	const [job, setJob] = useState(null);
	const [error, setError] = useState("");
	const timer = useRef(null);
	const set = (k) => (e) => setForm((f) => Object.assign({}, f, { [k]: e.target.value }));
	useEffect(() => () => { if (timer.current) clearInterval(timer.current); }, []);
	useEffect(() => {
		if (!job || job.status !== "running" || !job.id) return undefined;
		const t = setInterval(async () => {
			try {
				const r = await fetch("/api/quantdragon/backtest/" + job.id);
				const b = await r.json();
				if (b.ok && b.job) setJob(b.job);
				else if (b.error) setError(String(b.error));
			} catch (e) { /* keep polling */ }
		}, 1000);
		return () => clearInterval(t);
	}, [job && job.id, job && job.status]);
	const run = async () => {
		setError("");
		setJob({ id: "", status: "running" });
		try {
			const body = {
				start: form.start.replace(/-/g, ""),
				end: form.end ? form.end.replace(/-/g, "") : "",
				top_n: Number(form.top_n) || 3,
				hold_days: Number(form.hold_days) || 3,
				stop_pct: Number(form.stop_pct) || 0,
				initial_capital: (Number(form.capital) || 100) * 10000,
			};
			const r = await fetch("/api/quantdragon/backtest", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
			const b = await r.json();
			if (!r.ok || b.ok === false) throw new Error(b.error || ("HTTP " + r.status));
			setJob({ id: b.job_id, status: "running" });
		} catch (e) {
			setJob(null);
			setError(String((e && e.message) || e));
		}
	};
	const res = job && job.status === "done" ? job.result : null;
	const m = res && res.metrics ? res.metrics : null;
	return h("div", null, [
		h("div", { key: "f", style: { display: "flex", flexWrap: "wrap", gap: 8, alignItems: "end" } }, [
			[["start", "开始"], ["end", "结束"], ["top_n", "每日只数"], ["hold_days", "持有"], ["stop_pct", "止损%"], ["capital", "本金(万)"]].map(([k, label]) =>
				h("label", { key: k, style: { fontSize: 11, color: "var(--dsw-alias-label-secondary,#7c8290)" } }, [
					h("div", { key: "l" }, label),
					h("input", { key: "i", type: k === "start" || k === "end" ? "date" : "number", value: form[k], onChange: set(k), style: { display: "block", marginTop: 3, width: k === "start" || k === "end" ? 130 : 76, padding: "5px 7px", borderRadius: 7, border: "1px solid var(--dsw-alias-border-l1,#dcdfe5)", background: "var(--dsw-alias-bg-base,#fff)" } }),
				])),
			h("button", { key: "run", type: "button", onClick: run, disabled: job && job.status === "running", style: { height: 30, padding: "0 14px", border: 0, borderRadius: 8, background: "#4c6ef5", color: "#fff", fontWeight: 600, cursor: "pointer" } }, job && job.status === "running" ? "运行中…" : "运行回测"),
		]),
		error ? h("div", { key: "e", className: "lkb-error", style: { marginTop: 8 } }, error) : null,
		m ? h("div", { key: "r", style: { marginTop: 10 } }, [
			h("div", { key: "cards", style: { display: "flex", gap: 8, flexWrap: "wrap" } }, [
				h(Card, { key: "t", label: "总收益", value: fmtPct(m.total_return_pct), tone: (m.total_return_pct || 0) >= 0 ? "#e03131" : "#0f9d6e" }),
				h(Card, { key: "d", label: "最大回撤", value: fmtPct(m.mdd_pct), tone: "#0f9d6e" }),
				h(Card, { key: "w", label: "胜率", value: fmt(m.win_rate_pct, 1) + "%" }),
				h(Card, { key: "n", label: "笔数", value: String(m.n_trades || 0) }),
			]),
			h("div", { key: "note", className: "lkb-status", style: { marginTop: 8 } }, "回测结果来自 quant-backend 的同一 Python 引擎；完整月度/逐笔在返回 JSON 中。"),
		]) : null,
	]);
}

function LocalScreen({ onOpen }) {
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState("");
	const [data, setData] = useState(null);
	const run = async () => {
		setBusy(true); setError(""); setData(null);
		try {
			const body = {
				universe: "main", exclude_st: true, exclude_limit_up: true,
				min_amount_yi: 2, min_turnover: 2, max_turnover: 15,
				min_circ_mv_yi: 30, min_vol_ratio: 1.2, min_dist_ma20: -3,
				max_mom20: 20, min_pct: -1, max_pct: 7, top_n: 10,
			};
			const r = await fetch("/api/quantdragon/screen", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
			const b = await r.json();
			if (!r.ok || b.ok === false) throw new Error(b.error || ("HTTP " + r.status));
			setData(b);
		} catch (e) { setError(String((e && e.message) || e)); }
		finally { setBusy(false); }
	};
	const picks = data && Array.isArray(data.picks) ? data.picks : [];
	return h("div", null, [
		h("div", { key: "h", style: { display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" } }, [
			h("button", { key: "b", type: "button", onClick: run, disabled: busy, style: { padding: "7px 14px", borderRadius: 8, border: 0, background: "#4c6ef5", color: "#fff", fontWeight: 600, cursor: "pointer" } }, busy ? "跑本地面板…" : "跑 8 条低吸"),
			h("span", { key: "n", className: "lkb-status" }, "本地 marketx 最新交易日；主板、非 ST、未涨停；EOD，不是实时。"),
		]),
		error ? h("div", { key: "e", className: "lkb-error", style: { marginTop: 8 } }, error) : null,
		data ? h("div", { key: "r", style: { marginTop: 10 } }, [
			h("div", { key: "m", className: "lkb-status" }, "数据日 " + (data.date || "—") + " · 候选 " + (data.candidates ?? "—") + " 只 · 返回 " + picks.length + " 只"),
			picks.length ? h("div", { key: "t", style: { overflowX: "auto", marginTop: 6 } },
				h("table", { className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
					h("thead", { key: "h" }, h("tr", null, ["代码", "名称", "收盘", "涨幅", "成交额", "换手", "量比", "距MA20"].map((x, i) => h("th", { key: i, style: { textAlign: i > 1 ? "right" : "left", padding: "6px 8px" } }, x)))),
					h("tbody", { key: "b" }, picks.map((p) => {
						const code = p.ts_code || p.code || "";
						return h("tr", { key: code, style: { cursor: "pointer" }, onClick: () => onOpen && onOpen(code, p.name) }, [
							h("td", { key: "c", style: { padding: "6px 8px", fontFamily: "ui-monospace, monospace" } }, code),
							h("td", { key: "n", style: { padding: "6px 8px" } }, p.name || ""),
							h("td", { key: "p", style: { padding: "6px 8px", textAlign: "right" } }, fmt(p.close)),
							h("td", { key: "x", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(p.pct_chg)),
							h("td", { key: "a", style: { padding: "6px 8px", textAlign: "right" } }, fmt(p.amount_yi, 2) + "亿"),
							h("td", { key: "t", style: { padding: "6px 8px", textAlign: "right" } }, fmt(p.turnover, 1) + "%"),
							h("td", { key: "v", style: { padding: "6px 8px", textAlign: "right" } }, fmt(p.vol_ratio, 2)),
							h("td", { key: "d", style: { padding: "6px 8px", textAlign: "right" } }, fmt(p.dist_ma20, 1) + "%"),
						]);
					})),
				])
			) : h("div", { key: "e2", className: "lkb-status" }, "最新交易日没有符合条件的股票。"),
			(data.warnings || []).length ? h("div", { key: "w", className: "lkb-status", style: { marginTop: 6 } }, data.warnings.join("；")) : null,
		]) : null,
	]);
}

function Schemes({ onOpen }) {
	const [data, setData] = useState(null);
	const [health, setHealth] = useState(null);
	const [backtest, setBacktest] = useState(null);
	const [portfolio, setPortfolio] = useState(null);
	const [firstLimit, setFirstLimit] = useState(null);
	const [regime, setRegime] = useState(null);
	const [showAllFirst, setShowAllFirst] = useState(false);
	const [active, setActive] = useState("low_absorb");
	const [error, setError] = useState("");
	const [refreshing, setRefreshing] = useState(false);
	const [refreshStep, setRefreshStep] = useState("");
	const STEP_LABEL = { local_system: "本地系统选股", schemes: "策略方案", first_limit: "首板概率", health: "健康检查", starting: "启动" };
	useEffect(() => {
		let alive = true;
		Promise.all([api("/api/quantbox/quant/schemes", { timeoutMs: 30000 }),
			api("/api/quantbox/data-health", { timeoutMs: 10000 }).catch(() => null),
			api("/api/quantbox/quant/scheme-backtest", { timeoutMs: 10000 }).catch(() => null),
			api("/api/quantbox/quant/portfolio", { timeoutMs: 10000 }).catch(() => null),
			api("/api/quantbox/quant/first-limit", { timeoutMs: 10000 }).catch(() => null),
			api("/api/quantbox/quant/regime", { timeoutMs: 10000 }).catch(() => null)])
			.then(([d, h, b, pf, fl, rg]) => { if (alive) { setData(d); setHealth(h); setBacktest(b); setPortfolio(pf); setFirstLimit(fl); setRegime(rg); setError(""); } })
			.catch((e) => { if (alive) setError(describeError(e)); });
		return () => { alive = false; };
	}, []);
	const refresh = async () => {
		setRefreshing(true); setError(""); setRefreshStep("启动");
		try {
			const r = await fetch("/api/quantbox/quant/schemes/refresh", { method: "POST", headers: { "content-type": "application/json" }, body: "{}" });
			const payload = await r.json();
			if (!r.ok || payload.ok === false) throw new Error(payload.error || ("HTTP " + r.status));
			let st = null;
			for (let i = 0; i < 900; i++) {
				await new Promise((resolve) => setTimeout(resolve, 3000));
				st = await api("/api/quantbox/quant/schemes/refresh-status", { timeoutMs: 10000 }).catch(() => null);
				if (!st || st.state === "idle") continue;
				setRefreshStep(STEP_LABEL[st.step] || st.step || "");
				if (st.state === "done" || st.state === "failed") break;
			}
			if (!st || st.state !== "done") {
				const bad = (st && (st.steps || []).find((x) => !x.ok)) || {};
				throw new Error("刷新失败：" + (bad.error || bad.tail || (st && st.error) || "超时或未完成"));
			}
			const [d, h, bt, pf, fl, rg] = await Promise.all([api("/api/quantbox/quant/schemes", { timeoutMs: 30000 }),
				api("/api/quantbox/data-health", { timeoutMs: 10000 }).catch(() => null),
				api("/api/quantbox/quant/scheme-backtest", { timeoutMs: 10000 }).catch(() => null),
				api("/api/quantbox/quant/portfolio", { timeoutMs: 10000 }).catch(() => null),
				api("/api/quantbox/quant/first-limit", { timeoutMs: 10000 }).catch(() => null),
				api("/api/quantbox/quant/regime", { timeoutMs: 10000 }).catch(() => null)]);
			setData(d); setHealth(h); setBacktest(bt); setPortfolio(pf); setFirstLimit(fl); setRegime(rg);
		} catch (e) { setError(describeError(e)); }
		finally { setRefreshing(false); setRefreshStep(""); }
	};
	if (error) return h("div", { className: "lkb-error" }, error);
	if (!data) return h("div", { className: "lkb-status" }, "读取五方案快照…");
	const schemes = data.schemes || {};
	const keys = Object.keys(schemes);
	const cur = schemes[active] || schemes[keys[0]] || {};
	const picks = Array.isArray(cur.picks) ? cur.picks : [];
	const MASTER_COLS = [["code","代码"],["name","名称"],["industry","行业"],["pct","涨幅"],["mom20","20日动量"],["roe_rank","ROE分位"],["pe","PE"],["masters","命中大佬"],["score","综合分"]];
	const cols = {
		low_absorb: [["code","代码"],["name","名称"],["close","收盘"],["pct","涨幅"],["amount_yi","成交额"],["turnover","换手"],["vol_ratio","量比"],["dist_ma20","距MA20"],["score","评分"]],
		chase: [["code","代码"],["name","名称"],["close","收盘"],["pct","涨幅"],["amount_yi","成交额"],["vol_ratio","量比"],["ma5","MA5"],["ma20","MA20"],["score","评分"]],
		limit_board: [["code","代码"],["name","名称"],["industry","行业"],["pct","涨幅"],["limit_times","板数"],["open_times","开板"],["fd_amount_yi","封单亿"],["amount_yi","成交亿"],["score","评分"]],
		news: [["code","代码"],["name","名称"],["theme","题材"],["news_count","新闻数"],["sentiment","情绪"],["pct","涨幅"],["score","评分"]],
		local_system: [["code","代码"],["name","名称"],["theme","题材"],["stage","阶段"],["score","评分"]],
		masters_value: MASTER_COLS,
		masters_trend: MASTER_COLS,
		masters_emotion: MASTER_COLS,
	}[active] || [["code","代码"],["name","名称"]];
	const fmtCell = (r, k) => {
		const v = r[k];
		if (v === null || v === void 0) return "—";
		if (k === "pct" || k === "dist_ma20") return fmtPct(v);
		if (k === "score") return fmt(v, 1);
		if (k === "amount_yi" || k === "fd_amount_yi") return fmt(v, 2) + "亿";
		if (k === "turnover") return fmt(v, 1) + "%";
		if (typeof v === "number") return fmt(v, 2);
		return String(v);
	};
	return h("div", null, [
		portfolio && Array.isArray(portfolio.picks) && portfolio.picks.length ? h("div", { key: "pf", className: "lkb-card", style: { padding: "8px 10px", marginBottom: 8 } }, [
			h("div", { key: "t", style: { fontWeight: 700, fontSize: 12.5, marginBottom: 4 } }, "今日组合 · 数据 " + (portfolio.date || "—") + " → 目标 " + (portfolio.target_trade_date || data.target_trade_date || "—") + " · 3 仓参考 · 按方案评分合并，未通过独立回测"),
			h("div", { key: "r", style: { display: "flex", gap: 8, flexWrap: "wrap" } }, portfolio.picks.map((p) => h("span", { key: p.code, style: { padding: "3px 8px", borderRadius: 6, background: "var(--dsw-alias-bg-layer-1,#f2f3f5)", cursor: "pointer", fontSize: 11.5 }, onClick: () => onOpen && onOpen(p.code, p.name) }, p.name + " · " + p.scheme + " · " + fmt(p.score, 1)))),
		]) : null,
		regime ? h("div", { key: "rg", className: "lkb-card", style: { padding: "8px 10px", marginBottom: 8 } }, [
			h("div", { key: "t", style: { fontWeight: 700, fontSize: 12.5, marginBottom: 3 } }, "稳健低吸（研究候选）· 数据 " + (regime.date || "—") + " → 目标 " + (regime.target_trade_date || data.target_trade_date || "—")),
			regime.trade ? h("div", { key: "s", style: { fontSize: 11.5 } }, "今日信号：" + regime.trade.name + "（" + regime.trade.code + "）· " + (regime.trade.rank_reason || "")) : h("div", { key: "s", style: { fontSize: 11.5, color: "#b26a00" } }, "regime 关闭：breadth " + fmt((regime.regime && regime.regime.breadth) * 100, 1) + "% / 5日 " + fmtPct(regime.regime && regime.regime.mkt5_pct) + " · 空仓"),
			h("div", { key: "m", className: "lkb-status", style: { marginTop: 4 } }, "2024-2026 OOS " + fmtPct(regime.stats && regime.stats.oos_top1_pct) + " / MDD " + fmtPct(regime.stats && regime.stats.oos_mdd_pct) + " · 2026 " + fmtPct(regime.stats && regime.stats.holdout_top1_pct) + " vs 基准 " + fmtPct(regime.stats && regime.stats.benchmark_2026_pct) + " · 研究候选，非实盘"),
			regime.warning ? h("div", { key: "w", className: "lkb-status", style: { marginTop: 3, color: "#b26a00" } }, regime.warning) : null,
		]) : null,
		firstLimit && Array.isArray(firstLimit.predictions) && firstLimit.predictions.length ? h("div", { key: "fl", className: "lkb-card", style: { padding: "8px 10px", marginBottom: 8 } }, [
			h("div", { key: "h", style: { display: "flex", alignItems: "center", gap: 8, marginBottom: 4 } }, [
				h("span", { key: "t", style: { fontWeight: 700, fontSize: 12.5 } }, "首板概率 · " + (firstLimit.date || "—") + " → " + (firstLimit.next_trade_date || "下一交易日")),
				h("button", { key: "a", type: "button", onClick: () => setShowAllFirst((v) => !v), style: { marginLeft: "auto", fontSize: 11, padding: "2px 7px", borderRadius: 5, border: "1px solid var(--dsw-alias-border-l1,#dcdfe5)", background: "transparent", cursor: "pointer" } }, showAllFirst ? "收起" : "查看全部"),
			]),
			h("div", { key: "r", style: { display: "flex", gap: 6, flexWrap: "wrap" } }, firstLimit.predictions.slice(0, 10).map((p) => h("span", { key: p.code, style: { padding: "3px 8px", borderRadius: 6, background: "var(--dsw-alias-bg-layer-1,#f2f3f5)", cursor: "pointer", fontSize: 11.5 }, onClick: () => onOpen && onOpen(p.code, p.name) }, p.name + " " + (Number(p.prob) * 100).toFixed(1) + "%"))),
			showAllFirst ? h("div", { key: "tb", style: { overflowX: "auto", marginTop: 6 } }, h("table", { className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
				h("thead", { key: "h" }, h("tr", null, [["代码",""],["名称",""],["概率",""],["涨幅",""],["成交亿",""],["换手",""],["板别",""]].map(([x], i) => h("th", { key: i, style: { textAlign: i > 1 ? "right" : "left", padding: "5px 7px" } }, x)))),
				h("tbody", { key: "b" }, firstLimit.predictions.map((p) => h("tr", { key: p.code, style: { cursor: "pointer" }, onClick: () => onOpen && onOpen(p.code, p.name) }, [
					h("td", { key: "c", style: { padding: "5px 7px" } }, p.code),
					h("td", { key: "n", style: { padding: "5px 7px" } }, p.name),
					h("td", { key: "p", style: { padding: "5px 7px", textAlign: "right" } }, (Number(p.prob) * 100).toFixed(1) + "%"),
					h("td", { key: "g", style: { padding: "5px 7px", textAlign: "right" } }, fmtPct(p.pct)),
					h("td", { key: "a", style: { padding: "5px 7px", textAlign: "right" } }, fmt(p.amount_yi, 2) + "亿"),
					h("td", { key: "t", style: { padding: "5px 7px", textAlign: "right" } }, fmt(p.turnover, 1) + "%"),
					h("td", { key: "b", style: { padding: "5px 7px", textAlign: "right" } }, p.board || "—"),
				]))),
			])) : null,
			h("div", { key: "n", className: "lkb-status", style: { marginTop: 4 } }, "当前交易日未涨停，预测下一交易日首次涨停；AUC " + fmt(firstLimit.valid_auc, 3) + " / Top50精度 " + fmt(firstLimit.valid_top50 && firstLimit.valid_top50.precision, 2) + "% / 基准 " + fmt(firstLimit.valid_top50 && firstLimit.valid_top50.base_rate_pct, 2) + "% · 事件策略 Top1 −79.4%/Top3 −95.6%，概率不是交易信号。"),
		]) : null,
		h("div", { key: "pills", style: { display: "flex", gap: 4, flexWrap: "wrap", marginBottom: 8 } },
			keys.map((k) => h("button", { key: k, type: "button", onClick: () => setActive(k), style: { padding: "6px 11px", borderRadius: 8, border: "1px solid " + (active === k ? "#4c6ef5" : "var(--dsw-alias-border-l1,#dcdfe5)"), background: active === k ? "#eef2ff" : "transparent", color: active === k ? "#3b5bdb" : "inherit", fontWeight: active === k ? 700 : 500, cursor: "pointer" } }, schemes[k].label || k)),
			h("button", { key: "refresh", type: "button", onClick: refresh, disabled: refreshing, style: { marginLeft: "auto", padding: "6px 11px", borderRadius: 8, border: "1px solid var(--dsw-alias-border-l1,#dcdfe5)", background: "transparent", cursor: "pointer" } }, refreshing ? ("刷新中：" + (refreshStep || "启动") + "…") : "刷新全部数据")),
		h("div", { key: "meta", className: "lkb-status" }, (cur.desc || "") + " · 数据 " + (cur.date || data.market_date || "—") + " → 目标 " + (cur.target_trade_date || data.target_trade_date || "—") + (cur.candidates != null ? " · 候选 " + cur.candidates : "") + (cur.sort_rule ? " · 排序 " + cur.sort_rule : "") + (health ? " · 健康 " + (health.latest_trade_date || "—") + ((health.stale || []).length ? "（stale: " + health.stale.join(",") + "）" : "（全部最新）") : "")),
		backtest && backtest.schemes && backtest.schemes[active] && backtest.schemes[active].ok ? h("div", { key: "bt", className: "lkb-status", style: { marginTop: 4 } },
			"回测 " + (backtest.period || []).join("~") + "：年化 " + fmtPct(backtest.schemes[active].ann_pct) + " · 回撤 " + fmtPct(backtest.schemes[active].mdd_pct) + " · 胜率 " + (backtest.schemes[active].win_pct == null ? "—" : fmt(backtest.schemes[active].win_pct, 1) + "%") + " · IC " + (backtest.schemes[active].top1_ic == null ? "—" : fmt(backtest.schemes[active].top1_ic, 3)) + " · Top-Bottom " + (backtest.schemes[active].top_minus_bottom_pct == null ? "—" : fmtPct(backtest.schemes[active].top_minus_bottom_pct))) : null,
		backtest && backtest.schemes && backtest.schemes[active] && backtest.schemes[active].ok && backtest.schemes[active].sample_short ? h("div", { key: "bts", className: "lkb-status", style: { marginTop: 3, color: "#b26a00" } }, "样本短：仅 " + (backtest.schemes[active].period || []).join("~") + " / " + (backtest.schemes[active].n_news_days || "?") + " 个新闻日，不能外推。") : null,
		backtest && backtest.schemes && backtest.schemes[active] && backtest.schemes[active].ok && backtest.schemes[active].total_pct < 0 ? h("div", { key: "btw", className: "lkb-status", style: { marginTop: 3, color: "#c92a2a" } }, "⚠ 该方案历史回测为负（" + fmtPct(backtest.schemes[active].total_pct) + "），评分只代表排序，不是已验证的 alpha。") : null,
		picks.length ? h("div", { key: "table", style: { overflowX: "auto", marginTop: 6 } }, h("table", { className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
			h("thead", { key: "h" }, h("tr", null, cols.map(([, label], i) => h("th", { key: i, style: { textAlign: i > 1 ? "right" : "left", padding: "6px 8px" } }, label)))),
			h("tbody", { key: "b" }, picks.map((r, ri) => h("tr", { key: (r.code || "") + ri, style: { cursor: "pointer" }, title: r.rank_reason || "", onClick: () => onOpen && onOpen(r.code, r.name) }, cols.map(([k], ci) => h("td", { key: ci, style: { padding: "6px 8px", textAlign: ci > 1 ? "right" : "left" } }, fmtCell(r, k)))))),
		])) : h("div", { key: "empty", className: "lkb-status" }, "本方案今天没有符合条件的标的。"),
		(cur.warnings || []).length ? h("div", { key: "w", className: "lkb-status", style: { marginTop: 6 } }, cur.warnings.join("；")) : null,
		h("div", { key: "note", className: "lkb-status", style: { marginTop: 6 } }, "数据由 scripts/export_quantbox_schemes.py 生成；EOD 快照，不是实时买入信号。"),
	]);
}

export function QuantTab({ onOpen }) {
	const [data, setData] = useState(null);
	const [ledger, setLedger] = useState(null);
	const [error, setError] = useState("");
	const [sub, setSub] = useState("today");
	useEffect(() => {
		let alive = true;
		Promise.all([api("/api/quantdragon/summary", { timeoutMs: 30000 }), api(API.quantLedger, { timeoutMs: 30000 }).catch(() => null)])
			.then(([d, l]) => { if (alive) { setData(d); setLedger(l); setError(""); } })
			.catch((e) => { if (alive) setError(describeError(e)); });
		return () => { alive = false; };
	}, []);
	if (error) return h("div", { className: "lkb-error" }, error);
	if (!data) return h("div", { className: "lkb-status" }, "读取量化产物…");
	const pick = data.pick || {};
	const health = data.health || {};
	const strategy = data.strategy || {};
	const layers = Array.isArray(strategy.layers) ? strategy.layers : [];
	const bm = health.benchmarks || {};
	const hc = (health.total || 0) >= 0 ? "#e03131" : "#0f9d6e";

	const seg = h("div", { key: "seg", className: "lkb-seg", style: { display: "flex", gap: 3, padding: 3, borderRadius: 10, background: "var(--dsw-alias-bg-layer-1,#f1f3f6)", marginBottom: 10, width: "fit-content" } },
		SEG.map((s) => h("button", { key: s.key, type: "button", "data-active": sub === s.key ? "true" : "false", onClick: () => setSub(s.key), className: "lkb-segBtn", style: { border: 0, borderRadius: 8, padding: "6px 12px", fontSize: 12, cursor: "pointer", background: sub === s.key ? "#fff" : "transparent", color: sub === s.key ? "#3b5bdb" : "inherit", fontWeight: sub === s.key ? 700 : 500 } }, s.label)));

	const body = sub === "screen"
		? h(Schemes, { key: "ls", onOpen })
		: sub === "strategy"
		? h("div", { key: "st" }, layers.map((l, i) => h("div", { key: l.id || i, style: { padding: "8px 0", borderBottom: "1px solid var(--dsw-alias-border-l1,#eef0f3)" } }, [
			h("div", { key: "h", style: { fontWeight: 700, fontSize: 12.5 } }, (i + 1) + ". " + (l.name || l.id || "") + (l.status === "live" ? "" : " · " + (l.status || ""))),
			h("div", { key: "s", style: { fontSize: 11.5, color: "var(--dsw-alias-label-secondary,#7c8290)", margin: "2px 0 4px" } }, l.summary || ""),
			h("div", { key: "r", style: { display: "flex", flexWrap: "wrap", gap: 4 } }, (l.rules || []).map((r, j) => h("span", { key: j, style: { fontSize: 10.5, padding: "2px 6px", borderRadius: 5, background: "var(--dsw-alias-bg-layer-1,#f2f3f5)" } }, (r.k || r.name || "") + "=" + (r.v || r.value || "")))),
		])))
		: sub === "health"
			? h("div", { key: "he" }, [
				h("div", { key: "cards", style: { display: "flex", gap: 8, flexWrap: "wrap" } }, [
					h(Card, { key: "t", label: "区间累计", value: fmtPct(health.total), tone: hc }),
					h(Card, { key: "c", label: "CAGR", value: fmtPct(health.cagr) }),
					h(Card, { key: "m", label: "最大回撤", value: fmtPct(health.mdd), tone: "#0f9d6e" }),
					h(Card, { key: "r", label: "滚动 12M", value: fmtPct(health.roll12) }),
					h(Card, { key: "w", label: "胜率 / 笔数", value: (health.win == null ? "—" : fmt(health.win, 1) + "%") + " / " + (health.n_trades ?? "—") }),
				]),
				h("div", { key: "p", className: "lkb-status", style: { marginTop: 8 } }, "区间 " + ((health.period || []).join(" ~ ")) + " · " + (health.label || "")),
				h("div", { key: "bm", style: { marginTop: 10, overflowX: "auto" } }, h("table", { className: "lkb-table", style: { width: "100%", borderCollapse: "collapse", fontSize: 12 } }, [
					h("thead", { key: "h" }, h("tr", null, ["基准", "区间", "CAGR", "滚动12M", "MDD"].map((x, i) => h("th", { key: i, style: { textAlign: i ? "right" : "left", padding: "6px 8px" } }, x)))),
					h("tbody", { key: "b" }, Object.keys(bm).map((k) => h("tr", { key: k }, [
						h("td", { key: "n", style: { padding: "6px 8px" } }, k),
						h("td", { key: "t", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(bm[k].total)),
						h("td", { key: "c", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(bm[k].cagr)),
						h("td", { key: "r", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(bm[k].roll12)),
						h("td", { key: "m", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(bm[k].mdd)),
					]))),
				])),
				h("div", { key: "n", className: "lkb-status", style: { marginTop: 8 } }, "模拟回测，不是实盘；口径见 docs/CONSISTENCY_AUDIT.md。"),
			])
			: sub === "ledger"
				? h("div", { key: "le" }, [
					h("div", { key: "c", className: "lkb-status" }, "持仓 " + ((ledger && ledger.counts && ledger.counts.positions) || 0) + " · 已平 " + ((ledger && ledger.counts && ledger.counts.closed) || 0)),
					(ledger && ledger.positions && ledger.positions.length)
						? h("div", { key: "p", style: { overflowX: "auto" } }, h("table", { className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
							h("thead", { key: "h" }, h("tr", null, ["代码", "名称", "入场", "现价", "浮动", "止损", "规则"].map((x, i) => h("th", { key: i, style: { textAlign: i > 2 ? "right" : "left", padding: "6px 8px" } }, x)))),
							h("tbody", { key: "b" }, ledger.positions.map((p) => h("tr", { key: p.code }, [
								h("td", { key: "c", style: { padding: "6px 8px" } }, p.code),
								h("td", { key: "n", style: { padding: "6px 8px" } }, p.name || ""),
								h("td", { key: "e", style: { padding: "6px 8px" } }, fmt(p.entry)),
								h("td", { key: "l", style: { padding: "6px 8px" } }, fmt(p.last)),
								h("td", { key: "f", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(p.float_ret == null ? null : p.float_ret * 100)),
								h("td", { key: "s", style: { padding: "6px 8px", textAlign: "right" } }, p.sl == null ? "不设" : fmt(p.sl)),
								h("td", { key: "r", style: { padding: "6px 8px" } }, p.rule || ""),
							]))),
						]))
						: h("div", { key: "empty", className: "lkb-status" }, "暂无持仓；新仓按顶部推荐 + 3 仓 × 10 万参考口径记录。"),
				])
				: sub === "backtest"
					? h(Backtest, { key: "bt" })
					: h("div", { key: "today" }, [
						h("div", { key: "cards", style: { display: "flex", gap: 8, flexWrap: "wrap" } }, [
							h(Card, { key: "n", label: "今日推荐", value: String(pick.daily_top_n ?? 0) + " 只" }),
							h(Card, { key: "t", label: "策略累计", value: fmtPct(health.total), tone: hc }),
							h(Card, { key: "m", label: "最大回撤", value: fmtPct(health.mdd), tone: "#0f9d6e" }),
							h(Card, { key: "f", label: "题材数", value: String(pick.theme_count ?? "—") }),
						]),
						h("div", { key: "meta", className: "lkb-status", style: { marginTop: 8 } }, "基准日 " + (pick.as_of || pick.date || "—") + " · " + (pick.data_mode || "") + " · " + (pick.moment_cn || "") + (pick.skip_reason ? " · " + pick.skip_reason : "")),
						h("div", { key: "p", style: { marginTop: 10 } }, h(Picks, { pick, onOpen })),
						h("div", { key: "act", style: { marginTop: 10, display: "flex", gap: 8 } }, [
							h("button", { key: "plan", type: "button", onClick: () => window.open("/api/quantdragon/playbook?date=" + (pick.as_of || ""), "_blank"), style: { padding: "6px 12px", borderRadius: 8, border: "1px solid #4c6ef5", background: "#fff", color: "#3b5bdb", cursor: "pointer" } }, "打开计划书"),
							h("span", { key: "n", className: "lkb-status" }, "完整策略/信号回测接口仍在 quant-backend。"),
						]),
					]);

	return h("div", { className: "lkb-stack" }, [seg, body]);
}