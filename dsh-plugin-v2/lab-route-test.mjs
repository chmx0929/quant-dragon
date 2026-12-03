// lab 路由冒烟测试：策略页点「选股/回测」时，POST /api/quantdragon/lab/* 必须
// 有响应 —— 这里专门钉死 2026-12-02 那个「请求体被读两次 → 永久挂起」的坑。
//
// 做法：直接把 quant-backend 的路由表拿下来，用假 req/res 打一次 POST。python
// 指向一个不存在的解释器，让 spawn 立刻失败 —— 断言的是「几秒内一定有 HTTP
// 响应」，而不是「python 算得对」。老代码在这里会一直等到客户端超时。
import { EventEmitter } from "node:events";
import { join } from "node:path";
import { tmpdir } from "node:os";

process.env.QUANT_DRAGON_PY = join(tmpdir(), "definitely-not-a-python.exe");
const { makeRoutes } = await import("./lib/quant-backend.js");

let fail = 0;
const check = (name, ok, note) => {
	if (!ok) fail++;
	console.log((ok ? "PASS" : "FAIL") + "  " + name + (note === void 0 || note === "" ? "" : "  — " + note));
};

function makeReq(body, url, method) {
	const req = new EventEmitter();
	req.method = method;
	req.url = url;
	req.headers = { host: "127.0.0.1:57078", "content-type": "application/json" };
	req.socket = { remoteAddress: "127.0.0.1" };
	req.destroy = () => {};
	process.nextTick(() => {
		if (body !== void 0) req.emit("data", Buffer.from(body, "utf8"));
		req.emit("end");
	});
	return req;
}
function makeRes() {
	return {
		status: null,
		body: "",
		writeHead(status) {
			this.status = status;
		},
		end(text) {
			this.body = String(text === void 0 ? "" : text);
		},
	};
}

const route = makeRoutes(process.cwd(), {}).find((r) => r.path === "/api/quantdragon");
check("找到 /api/quantdragon 路由", route !== void 0 && typeof route.handler === "function");

async function call(url, method, body, timeoutMs) {
	const req = makeReq(body, url, method);
	const res = makeRes();
	const started = Date.now();
	let timer = null;
	const timeout = new Promise((resolve) => {
		timer = setTimeout(() => resolve("timeout"), timeoutMs);
	});
	const result = await Promise.race([Promise.resolve(route.handler(req, res)).then(() => "done"), timeout]);
	clearTimeout(timer);
	return { result, status: res.status, body: res.body, ms: Date.now() - started };
}

// 1) 正常 POST：老代码会挂死在这里（readBody 第二次等待 'end'）。
const screen = await call("/api/quantdragon/lab/screen", "POST", JSON.stringify({ pct_min: 6, pct_max: 99 }), 8000);
check("POST lab/screen 有响应（不再挂起）", screen.result === "done", "耗时 " + screen.ms + "ms");
check("POST lab/screen 返回 JSON 错误而不是空响应", screen.status === 500 && screen.body.includes("无法启动 Python"), screen.status + " " + screen.body.slice(0, 120));
check("POST lab/screen 在 8 秒内返回", screen.ms < 8000, screen.ms + "ms");

// 2) 回测走同一条分支。
const bt = await call("/api/quantdragon/lab/backtest", "POST", JSON.stringify({ pct_min: 6 }), 8000);
check("POST lab/backtest 有响应", bt.result === "done" && bt.status === 500, bt.status + " " + bt.body.slice(0, 80));

// 3) 坏 JSON 立刻 400（读体失败不能变成挂起）。
const bad = await call("/api/quantdragon/lab/screen", "POST", "{oops", 5000);
check("坏 JSON 立刻 400", bad.result === "done" && bad.status === 400, bad.status + " " + bad.body.slice(0, 80));

// 4) GET 不是这条路由的方法：仍应是 404 而不是卡住。
const get = await call("/api/quantdragon/lab/screen", "GET", void 0, 5000);
check("GET lab/screen 返回 404", get.result === "done" && get.status === 404, get.status + " " + get.body.slice(0, 80));

console.log(fail === 0 ? "\n✅ lab 路由不再挂起" : "\n❌ " + fail + " 项失败");
process.exit(fail === 0 ? 0 : 1);
