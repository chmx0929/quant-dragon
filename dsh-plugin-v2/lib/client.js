// 韭菜盒子 LeekBox — browser half. v0.19.5
//
// GENERATED FILE — 由 build.mjs 从 src/client/* 打包生成，请勿手改。
// 改代码去 src/client/，然后 npm run build。
window.__ModuleLoader__.load({
	id: "dsh-quantbox",
	factory: (require) => {
		var module = { exports: {} };
		var exports = module.exports;
var __create = Object.create;
var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __getProtoOf = Object.getPrototypeOf;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __export = (target, all) => {
  for (var name in all)
    __defProp(target, name, { get: all[name], enumerable: true });
};
var __copyProps = (to, from, except, desc) => {
  if (from && typeof from === "object" || typeof from === "function") {
    for (let key of __getOwnPropNames(from))
      if (!__hasOwnProp.call(to, key) && key !== except)
        __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
  }
  return to;
};
var __toESM = (mod, isNodeMode, target) => (target = mod != null ? __create(__getProtoOf(mod)) : {}, __copyProps(
  // If the importer is in node compatibility mode or this is not an ESM
  // file that has been converted to a CommonJS file using a Babel-
  // compatible transform (i.e. "__esModule" has not been set), then set
  // "default" to the CommonJS "module.exports" for node compatibility.
  isNodeMode || !mod || !mod.__esModule ? __defProp(target, "default", { value: mod, enumerable: true }) : target,
  mod
));
var __toCommonJS = (mod) => __copyProps(__defProp({}, "__esModule", { value: true }), mod);

// src/client/entry.js
var entry_exports = {};
__export(entry_exports, {
  apply: () => apply,
  inject: () => inject
});
module.exports = __toCommonJS(entry_exports);

// src/client/styles.js
var CSS = `
.lkb_entry{box-sizing:border-box;width:100%;height:36px;color:var(--dsw-alias-label-secondary);cursor:pointer;white-space:nowrap;background:0 0;border:none;border-radius:8px;align-items:center;gap:8px;padding:0 10px;font-size:13px;display:flex}
.lkb_entry:hover{background:var(--dsw-alias-interactive-bg-hover);color:var(--dsw-alias-label-primary)}
.lkb_entryIcon{flex:none;justify-content:center;align-items:center;width:24px;height:24px;display:inline-flex;font-size:16px;line-height:1}
.lkb_entryLabel{text-overflow:ellipsis;overflow:hidden}
[data-dsh-frame][data-sidebar-collapsed] .lkb_entry{border-radius:50%;justify-content:center;width:36px;height:36px;margin:0 auto 12px;padding:0}
[data-dsh-frame][data-sidebar-collapsed] .lkb_entryLabel{display:none}
.lkb_overlay{background:var(--dsw-alias-bg-mask-2,#080a1073);z-index:9999;font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;display:block;position:fixed;inset:0}
.lkb_card{background:var(--dsw-alias-bg-overlay,#fdfdfd);width:min(980px,94vw);max-width:min(980px,calc(100vw - 16px));height:min(640px,88vh);max-height:88vh;color:var(--dsw-alias-label-primary,#1c1e26);border-radius:14px;flex-direction:column;display:flex;overflow:hidden;box-shadow:0 20px 70px #00000059;position:fixed;z-index:10000;margin:0}
.lkb_head{background:var(--dsw-alias-bg-base,#fff);align-items:center;gap:12px;padding:12px 18px;display:flex;border-bottom:1px solid var(--dsw-alias-border-l1,#e8e9ed);cursor:grab;touch-action:none;user-select:none}
.lkb_head:active{cursor:grabbing}
.lkb_headTitle{margin:0;font-size:16px;font-weight:700;display:flex;align-items:center;gap:8px}
.lkb_headTitle .lkb-logo{font-size:18px}
.lkb_headSub{color:var(--dsw-alias-label-secondary,#8a8f9c);font-size:11px;font-weight:400}
.lkb_headRight{margin-left:auto;display:flex;align-items:center;gap:10px}
.lkb_mktStatus{font-size:11px;padding:3px 10px;border-radius:99px;background:var(--dsw-alias-bg-layer-1,#f2f3f5);color:var(--dsw-alias-label-secondary,#6b7280)}
.lkb_mktStatus[data-open="true"]{background:#ecfdf5;color:#0f7a50}
.lkb_mktStatus[data-open="false"]{background:#f2f3f5;color:#8a8f9c}
.lkb_close{cursor:pointer;background:0 0;border:none;color:var(--dsw-alias-label-secondary,#8a8f9c);font-size:20px;line-height:1;padding:4px 8px;border-radius:6px}
.lkb_close:hover{background:var(--dsw-alias-interactive-bg-hover,#f2f3f5);color:var(--dsw-alias-label-primary)}
.lkb_settingsBtn{cursor:pointer;background:0 0;border:none;color:var(--dsw-alias-label-secondary,#8a8f9c);font-size:15px;line-height:1;padding:5px 7px;border-radius:6px}
.lkb_settingsBtn:hover{background:var(--dsw-alias-interactive-bg-hover,#f2f3f5);color:var(--dsw-alias-label-primary)}
/* ---- 标签栏：大盘 / 行情 / 自选 / 选股 / 快讯 ----------------------------------
 * 分段控件(segmented control)：灰底浅槽 + 选中项浮起的白药丸，和选股页的 .lkb-seg
 * 保持同一套语言。外层 .lkb_tabBar 负责留白与横向滚动(375px 窄屏放得下 5 个)。 */
.lkb_tabBar{display:flex;align-items:center;gap:10px;padding:10px 16px;background:var(--dsw-alias-bg-base,#fff);border-bottom:1px solid var(--dsw-alias-border-l1,#e8e9ed);overflow-x:auto;overflow-y:hidden;scrollbar-width:none}
.lkb_tabBar::-webkit-scrollbar{display:none}
.lkb_tabTrack{display:inline-flex;align-items:center;gap:3px;flex:none;padding:3px;border-radius:13px;background:var(--dsw-alias-bg-layer-1,#f1f3f6);border:1px solid var(--dsw-alias-border-l1,#e6e8ee);box-shadow:inset 0 1px 2px #1018280a}
.lkb_tab{flex:none;height:32px;padding:0 13px;border:none;border-radius:10px;background:0 0;color:var(--dsw-alias-label-secondary,#7c8290);font-size:13px;font-weight:500;line-height:1;font-family:inherit;white-space:nowrap;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:6px;position:relative;transition:background .18s ease,color .18s ease,box-shadow .18s ease}
.lkb_tab:hover{background:#ffffffb3;color:var(--dsw-alias-label-primary,#1c1e26)}
.lkb_tab:active{background:#ffffff99}
.lkb_tab:focus-visible{outline:2px solid #4c6ef5;outline-offset:1px}
.lkb_tab[data-active="true"]{background:var(--dsw-alias-bg-base,#fff);color:#3b5bdb;font-weight:600;box-shadow:0 1px 2px #1018280f,0 2px 6px #3b5bdb26,0 0 0 1px #3b5bdb1f}
.lkb_tabIcon{flex:none;width:16px;height:16px;display:inline-flex;align-items:center;justify-content:center;color:currentColor;opacity:.82;transition:opacity .18s ease,color .18s ease}
.lkb_tabIcon svg{display:block;width:15px;height:15px}
.lkb_tab:hover .lkb_tabIcon{opacity:1}
.lkb_tab[data-active="true"] .lkb_tabIcon{color:#4c6ef5;opacity:1}
.lkb_tabBadge{flex:none;font-size:10px;font-weight:700;line-height:1;padding:2px 5px;border-radius:99px;background:#e2e5ec;color:var(--dsw-alias-label-secondary,#6b7280);font-variant-numeric:tabular-nums;transition:background .18s ease,color .18s ease}
.lkb_tab[data-active="true"] .lkb_tabBadge{background:#4c6ef5;color:#fff;box-shadow:0 1px 3px #4c6ef580}
@media (prefers-reduced-motion:reduce){.lkb_tab,.lkb_tabBadge,.lkb_tabIcon{transition:none}}
.lkb_body{padding:14px 18px 10px;overflow-y:auto;overflow-x:hidden;background:var(--dsw-alias-bg-layer-1,#f7f8fa);flex:1;scrollbar-gutter:stable}
.lkb_tabPanelIn{animation:lkb-tabPanelIn .16s ease-out}
@keyframes lkb-tabPanelIn{from{opacity:0}to{opacity:1}}
@media (prefers-reduced-motion:reduce){.lkb_tabPanelIn{animation:none}}
.lkb-stickyTop{position:sticky;top:-14px;z-index:8;background:var(--dsw-alias-bg-layer-1,#f7f8fa);margin:-14px -18px 10px;padding:10px 18px 6px;display:flex;flex-direction:column;gap:7px;box-shadow:0 10px 16px -14px #00000047;border-bottom:1px solid var(--dsw-alias-border-l1,#eceef1)}
.lkb-headRow{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.lkb-pills{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.lkb-pill{display:inline-flex;align-items:baseline;gap:5px;font-size:12px;padding:4px 11px;border-radius:99px;background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);color:var(--dsw-alias-label-secondary,#8a8f9c);white-space:nowrap}
.lkb-pill b{font-weight:700;font-variant-numeric:tabular-nums}
.lkb-pill .lkb-up{color:#e03131}
.lkb-pill .lkb-down{color:#0f9d6e}
.lkb-banner{display:flex;align-items:center;gap:6px;font-size:12px;padding:7px 12px;border-radius:10px;background:linear-gradient(90deg,#eef2ff,#f8faff);border:1px solid #d6defa;color:#4353a3;font-weight:600}
.lkb-banner .lkb-code{font-weight:500}
body[data-ds-dark-theme] .lkb-banner{background:#6378dc26;border-color:#6378dc55;color:#a5b4fc}
.lkb_foot{background:var(--dsw-alias-bg-base,#fff);border-top:1px solid var(--dsw-alias-border-l1,#e8e9ed);padding:8px 18px;color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:11px;display:flex;justify-content:space-between;gap:8px}
.lkb_card table{width:100%;border-collapse:collapse;font-size:12.5px;background:var(--dsw-alias-bg-base,#fff);border-radius:10px;overflow:hidden}
.lkb_card th{color:var(--dsw-alias-label-tertiary,#a2a7b3);text-align:right;font-weight:600;font-size:11px;letter-spacing:.05em;padding:8px 10px;border-bottom:1px solid var(--dsw-alias-border-l1,#e8e9ed);white-space:nowrap;position:sticky;top:0;background:var(--dsw-alias-bg-base,#fff)}
.lkb_card th:first-child,.lkb_card td:first-child{text-align:left}
.lkb_card td{padding:8px 10px;text-align:right;border-bottom:1px solid var(--dsw-alias-border-l1,#f2f3f5);white-space:nowrap;font-variant-numeric:tabular-nums}
.lkb_card tbody tr{cursor:pointer;transition:background .12s,box-shadow .12s;animation:lkb-rowIn .22s ease-out backwards}
.lkb_card tbody tr:hover{background:#f8f9fd;box-shadow:inset 2px 0 0 #4c6ef5}
@keyframes lkb-rowIn{from{opacity:0;transform:translateY(3px)}to{opacity:1;transform:none}}
.lkb_name{font-weight:600;color:var(--dsw-alias-label-primary)}
.lkb_code{color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:11px;margin-left:6px}
.lkb-up{color:#e03131}
.lkb-down{color:#0f9d6e}
/* ---- 报价板单元格(行情页) ---- */
.lkb-pct{display:inline-block;min-width:56px;text-align:center;font-weight:600;font-size:12px;padding:2px 7px;border-radius:6px;font-variant-numeric:tabular-nums;letter-spacing:.01em}
.lkb-pct.lkb-up{background:#e0313112;color:#d92d20}
.lkb-pct.lkb-down{background:#0f9d6e12;color:#0b8059}
.lkb-chipLabel{flex:none;font-size:10.5px;color:var(--dsw-alias-label-tertiary,#a2a7b3);letter-spacing:.06em;font-weight:600;align-self:center;margin-right:3px}
body[data-ds-dark-theme] .lkb-pct.lkb-up{background:#e0313130;color:#ff8787}
body[data-ds-dark-theme] .lkb-pct.lkb-down{background:#0f9d6e30;color:#63e6be}
	/* ---- 大盘页市场情绪温度计(分段弧形仪表 + 无框数据行) ---- */
	.lkb-thermo{display:flex;gap:4px;align-items:center;flex-wrap:wrap;background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:12px;padding:12px 16px;margin-bottom:12px}
	.lkb-gauge{flex:none;display:flex;flex-direction:column;align-items:center;gap:1px;min-width:196px}
	.lkb-gaugeScore{display:flex;align-items:baseline;gap:8px}
	.lkb-gaugeVal{font-size:32px;font-weight:800;line-height:1.05;font-variant-numeric:tabular-nums;letter-spacing:-.02em;color:var(--lkb-tier-fg,#1c1e26)}
	.lkb-gaugeTier{font-size:11px;font-weight:700;padding:2px 9px;border-radius:99px;background:var(--lkb-tier-bg,#f1f3f5);color:var(--lkb-tier-fg,#495057);white-space:nowrap;cursor:default}
	.lkb-thermoStats{flex:1;min-width:320px;display:flex;align-items:stretch;flex-wrap:wrap;row-gap:8px}
	.lkb-tStat{flex:1;min-width:104px;display:flex;flex-direction:column;justify-content:center;gap:4px;padding:6px 14px;border-left:1px solid var(--dsw-alias-border-l1,#eceef1)}
	.lkb-tStat:first-child{border-left:0;padding-left:4px}
	.lkb-tLabel{font-size:10.5px;color:var(--dsw-alias-label-tertiary,#a2a7b3);letter-spacing:.05em;white-space:nowrap}
	.lkb-tValue{font-size:21px;font-weight:700;line-height:1.1;font-variant-numeric:tabular-nums;color:var(--dsw-alias-label-primary,#1c1e26);white-space:nowrap}
	.lkb-tValue b{font-weight:700}
	.lkb-tValue i{font-style:normal;font-weight:400;font-size:14px;color:var(--dsw-alias-label-tertiary,#c0c4cc);margin:0 3px}
	.lkb-tBar{height:4px;border-radius:99px;background:#0f9d6e33;overflow:hidden;margin-top:1px}
	.lkb-tBarUp{height:100%;border-radius:99px;background:#e03131;transition:width .6s ease}
	body[data-ds-dark-theme] .lkb-thermo{background:#3a3a3c;border-color:#ffffff14}
	body[data-ds-dark-theme] .lkb-tStat{border-color:#ffffff0f}
	body[data-ds-dark-theme] .lkb-tBar{background:#0f9d6e45}
.lkb-star{cursor:pointer;background:0 0;border:none;font-size:14px;padding:2px 4px;opacity:.55}
.lkb-star:hover{opacity:1}
.lkb-star[data-on="true"]{opacity:1}
.lkb-searchWrap{position:relative;margin-bottom:12px}
.lkb-searchRow{display:flex;gap:8px;align-items:center;position:relative;z-index:31}
/* Opaque underlay: some DSH skins remap --dsw-alias-bg-base to a translucent
 * glass color (alpha can be 0), which would make the dropdown see-through.
 * Paint the alias over a solid base and flip the base in dark mode. */
.lkb-searchInput{background:linear-gradient(var(--dsw-alias-bg-base,#fff),var(--dsw-alias-bg-base,#fff)),#fff}
body[data-ds-dark-theme] .lkb-searchInput{background:linear-gradient(var(--dsw-alias-bg-base,#151517),var(--dsw-alias-bg-base,#151517)),#151517}
.lkb-input.lkb-searchInput{border-radius:10px;padding:8px 34px 8px 32px;font-size:13px}
.lkb-searchGlass{position:absolute;left:11px;top:50%;transform:translateY(-50%);color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:13px;pointer-events:none}
.lkb-searchClear{position:absolute;right:8px;top:50%;transform:translateY(-50%);cursor:pointer;background:var(--dsw-alias-bg-layer-1,#eef0f3);border:none;color:var(--dsw-alias-label-secondary,#8a8f9c);width:20px;height:20px;border-radius:50%;font-size:11px;line-height:1;display:inline-flex;align-items:center;justify-content:center;padding:0}
.lkb-searchClear:hover{background:var(--dsw-alias-interactive-bg-hover,#e2e5ea);color:var(--dsw-alias-label-primary)}
.lkb-srCard{position:absolute;top:calc(100% + 4px);left:0;right:0;z-index:30;background:linear-gradient(var(--dsw-alias-bg-base,#fff),var(--dsw-alias-bg-base,#fff)),#fff;border:1px solid var(--dsw-alias-border-l1,#e5e7ec);border-radius:12px;box-shadow:0 14px 40px #00000026;overflow:hidden}
body[data-ds-dark-theme] .lkb-srCard{background:linear-gradient(var(--dsw-alias-bg-base,#151517),var(--dsw-alias-bg-base,#151517)),#151517}
/* In-panel confirm dialog (lkbConfirm) — modal mask + card */
.lkb_confirmMask{position:fixed;inset:0;z-index:2147483646;background:var(--dsw-alias-bg-mask-1,#0000003d);display:flex;align-items:center;justify-content:center}
.lkb_confirmBox{min-width:260px;max-width:340px;background:linear-gradient(var(--dsw-alias-bg-base,#fff),var(--dsw-alias-bg-base,#fff)),#fff;border:1px solid var(--dsw-alias-border-l1,#e5e7ec);border-radius:12px;box-shadow:0 18px 50px #00000040;padding:16px}
body[data-ds-dark-theme] .lkb_confirmBox{background:linear-gradient(var(--dsw-alias-bg-base,#151517),var(--dsw-alias-bg-base,#151517)),#151517}
.lkb_confirmText{font-size:13px;line-height:1.6;color:var(--dsw-alias-label-primary,#17264a);white-space:pre-wrap;word-break:break-all}
.lkb_confirmBtns{display:flex;gap:8px;justify-content:flex-end;margin-top:14px}
.lkb-srMeta{display:flex;align-items:center;gap:8px;padding:8px 12px;border-bottom:1px solid var(--dsw-alias-border-l1,#eef0f3);font-size:11.5px;color:var(--dsw-alias-label-secondary,#8a8f9c)}
.lkb-srQuery{font-weight:600;color:var(--dsw-alias-label-primary,#1c1e26)}
.lkb-srNote{display:inline-flex;align-items:center;gap:6px}
.lkb-srClear{cursor:pointer;background:0 0;border:1px solid var(--dsw-alias-border-l1,#e3e5e9);color:var(--dsw-alias-label-secondary,#8a8f9c);border-radius:99px;padding:1px 10px;font-size:11px}
.lkb-srClear:hover{color:var(--dsw-alias-label-primary);border-color:var(--dsw-alias-label-tertiary,#b7bcc7)}
.lkb-srList{max-height:min(430px,52vh);overflow:auto;padding:4px 6px 6px}
.lkb-srItem{display:flex;align-items:center;gap:10px;padding:7px 8px;border-radius:9px;cursor:pointer}
.lkb-srItem:hover{background:var(--dsw-alias-interactive-bg-hover,#f2f3f5)}
.lkb-srItem + .lkb-srItem{margin-top:1px}
.lkb-srBadge{flex:none;width:40px;text-align:center;font-size:10px;font-weight:600;border-radius:6px;padding:2px 0;letter-spacing:.02em}
.lkb-srBadge.t-stock{background:#e8f6ee;color:#0f7a50}
.lkb-srBadge.t-etf{background:#eef2ff;color:#4353a3}
.lkb-srBadge.t-cb{background:#fff4e5;color:#b25e09}
.lkb-srBadge.t-lof{background:#f1f0fb;color:#6b5fa8}
body[data-ds-dark-theme] .lkb-srBadge.t-stock{background:#0f7a5030;color:#4ade80}
body[data-ds-dark-theme] .lkb-srBadge.t-etf{background:#4353a340;color:#a5b4fc}
body[data-ds-dark-theme] .lkb-srBadge.t-cb{background:#b25e0930;color:#fbbf24}
body[data-ds-dark-theme] .lkb-srBadge.t-lof{background:#6b5fa840;color:#c4b5fd}
.lkb-srId{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.lkb-srQuote{flex:none;display:inline-flex;align-items:baseline;gap:7px;font-variant-numeric:tabular-nums;text-align:right}
.lkb-srPrice{font-weight:600;font-size:12.5px}
.lkb-srPct{font-size:11.5px;min-width:52px}
.lkb-srQuote:not(.lkb-up):not(.lkb-down) .lkb-srPrice,.lkb-srQuote:not(.lkb-up):not(.lkb-down) .lkb-srPct{color:var(--dsw-alias-label-tertiary,#a2a7b3)}
.lkb-srStar{flex:none}
.lkb-srEmpty{color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:12px;padding:18px 14px;text-align:center;line-height:1.6}
.lkb-srSkeletons{padding:6px}
.lkb-srSkeleton{height:30px;border-radius:8px;background:linear-gradient(90deg,var(--dsw-alias-bg-layer-1,#f1f2f4) 25%,var(--dsw-alias-interactive-bg-hover,#e9ebef) 45%,var(--dsw-alias-bg-layer-1,#f1f2f4) 65%);background-size:280% 100%;animation:lkb-shimmer 1.2s infinite linear;margin:4px 2px}
@keyframes lkb-shimmer{0%{background-position:120% 0}100%{background-position:-120% 0}}
.lkb-input{box-sizing:border-box;background:var(--dsw-alias-bg-base,#fff);width:100%;color:var(--dsw-alias-label-primary,#1c1e26);border:1px solid var(--dsw-alias-border-l1,#d7dae0);border-radius:8px;padding:7px 12px;font-size:13px;outline:none}
.lkb-input:focus{border-color:#4c6ef5;box-shadow:0 0 0 3px #4c6ef520}
.lkb-chip{cursor:pointer;background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#dcdfe5);color:var(--dsw-alias-label-secondary,#5f6672);border-radius:99px;padding:3px 11px;font-size:12px;white-space:nowrap;font-variant-numeric:tabular-nums;transition:border-color .12s, background .12s, color .12s}
.lkb-chip:hover{border-color:#bac8ff;color:#364fc7}
.lkb-chip[data-active="true"]{background:#eef2ff;border-color:#91a4f5;color:#364fc7;font-weight:600}
.lkb-chipRow{display:flex;gap:5px;flex-wrap:wrap;margin-bottom:8px;align-items:center}
.lkb-empty{color:var(--dsw-alias-label-tertiary,#a2a7b3);text-align:center;padding:36px 0;font-size:13px}
.lkb-error{color:#d92d20;text-align:center;padding:16px;font-size:12.5px}
.lkb-status{color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:11.5px;padding:6px 2px;display:flex;gap:12px;align-items:center}
.lkb-btn{cursor:pointer;background:#111;color:#fff;border:1px solid transparent;border-radius:8px;padding:7px 16px;font-size:12.5px;white-space:nowrap}
.lkb-btn:hover{background:#2a2a2c}
.lkb-btnGhost{cursor:pointer;background:var(--dsw-alias-bg-base,#fff);color:var(--dsw-alias-label-primary);border:1px solid var(--dsw-alias-border-l1,#d7dae0);border-radius:8px;padding:7px 14px;font-size:12.5px;white-space:nowrap}
.lkb-btnGhost:hover{background:var(--dsw-alias-interactive-bg-hover,#f2f3f5)}
.lkb-btn:disabled,.lkb-btnGhost:disabled{opacity:.5;cursor:default}
.lkb-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(215px,1fr));gap:10px}
.lkb-indexCard{position:relative;background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:12px;padding:14px 16px;cursor:pointer;overflow:hidden;transition:border-color .15s, box-shadow .15s, transform .15s}
.lkb-indexCard::before{content:"";position:absolute;top:0;left:0;right:0;height:3px;background:var(--lkb-dir,#ced4da)}
.lkb-indexCard:hover{border-color:#bac8ff;box-shadow:0 4px 18px #4c6ef517;transform:translateY(-1px)}
.lkb-indexCardSkel{cursor:default;min-height:118px;pointer-events:none;background:linear-gradient(90deg,var(--dsw-alias-bg-layer-1,#f1f2f4) 25%,var(--dsw-alias-interactive-bg-hover,#e9ebef) 45%,var(--dsw-alias-bg-layer-1,#f1f2f4) 65%);background-size:280% 100%;animation:lkb-shimmer 1.2s infinite linear;border-color:transparent}
.lkb-indexCardSkel::before{display:none}
.lkb-indexCardSkel:hover{border-color:transparent;box-shadow:none;transform:none}
.lkb-indexName{font-size:13px;font-weight:600;display:flex;justify-content:space-between;align-items:center}
.lkb-indexName .lkb-tag{font-size:10px;color:var(--dsw-alias-label-tertiary,#a2a7b3);background:var(--dsw-alias-bg-layer-1,#f2f3f5);padding:2px 8px;border-radius:99px;font-weight:400}
.lkb-indexValue{font-size:24px;font-weight:700;margin:6px 0 2px;font-variant-numeric:tabular-nums}
.lkb-indexChange{font-size:13px;font-variant-numeric:tabular-nums;display:flex;align-items:center;gap:6px}
.lkb-indexArrow{font-size:11px;font-weight:700}
.lkb-indexMeta{color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:11px;margin-top:8px;display:flex;gap:10px}
.lkb-detailHead{display:flex;align-items:center;gap:10px;margin-bottom:12px}
.lkb-detailName{font-size:17px;font-weight:700}
.lkb-detailQuote{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:8px;background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:12px;padding:12px 14px;margin-bottom:12px}
.lkb-qItem .lkb-qLabel{color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:11px;margin-bottom:2px}
.lkb-qItem .lkb-qValue{font-size:14px;font-weight:600;font-variant-numeric:tabular-nums}
.lkb-chartBox{background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:12px;padding:12px 14px;margin-bottom:12px}
.lkb-chartTitle{font-size:12.5px;font-weight:600;color:var(--dsw-alias-label-secondary,#5f6672);display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
.lkb-periodRow{display:flex;gap:4px}
.lkb-period{font-size:11px;cursor:pointer;padding:2px 8px;border-radius:6px;color:var(--dsw-alias-label-secondary,#8a8f9c);background:0 0;border:1px solid transparent}
.lkb-period[data-active="true"]{background:#eef2ff;color:#4353a3;font-weight:600}
.lkb-newsItem{background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:10px;padding:10px 14px;margin-bottom:8px}
.lkb-newsMeta{display:flex;gap:8px;align-items:center;margin-bottom:5px;font-size:11px;color:var(--dsw-alias-label-tertiary,#a2a7b3)}
.lkb-newsTag{background:#eef2ff;color:#4353a3;border-radius:99px;padding:1px 8px;font-size:10px}
.lkb-newsText{font-size:12.8px;line-height:1.65;color:var(--dsw-alias-label-primary,#1c1e26)}
.lkb-newsStocks{margin-top:7px;display:flex;gap:6px;flex-wrap:wrap}
/* 快讯关联股票标签：白底细边药丸，名称主文案 + 等宽代码 + 箭头，悬停转主色 */
.lkb-newsStock{display:inline-flex;align-items:center;gap:5px;cursor:pointer;font:inherit;font-size:11.5px;line-height:1;padding:4px 9px 4px 11px;color:var(--dsw-alias-label-primary,#1c1e26);background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#d5d9e0);border-radius:99px;transition:border-color .15s, background .15s, box-shadow .15s}
.lkb-newsStockName{font-weight:600;white-space:nowrap}
.lkb-newsStockCode{font-size:10.5px;color:var(--dsw-alias-label-tertiary,#a2a7b3);font-variant-numeric:tabular-nums;letter-spacing:.02em;background:var(--dsw-alias-bg-layer-1,#f2f3f5);border-radius:99px;padding:2px 6px}
.lkb-newsStockArrow{flex:none;width:11px;height:11px;margin-left:2px;color:var(--dsw-alias-label-tertiary,#b6bcc6);transition:transform .15s, color .15s}
.lkb-newsStock:hover{border-color:#91a4f5;box-shadow:0 1px 4px #4c6ef52e;color:#364fc7}
.lkb-newsStock:hover .lkb-newsStockCode{background:#eef2ff;color:#5c7cfa}
.lkb-newsStock:hover .lkb-newsStockArrow{color:#4c6ef5;transform:translate(1px,-1px)}
.lkb-newsStock:active{transform:translateY(1px)}
.lkb-newsStock:focus-visible{outline:2px solid #4c6ef5;outline-offset:1px}
.lkb-filters{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px;background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:12px;padding:12px 14px;margin-bottom:12px}
.lkb-filter{display:flex;flex-direction:column;gap:4px}
.lkb-filter label{font-size:11px;color:var(--dsw-alias-label-tertiary,#a2a7b3)}
.lkb-pager{display:flex;justify-content:center;gap:8px;padding:10px 0}
.lkb-filterCard{background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:12px;padding:12px 14px;margin-bottom:10px}
.lkb-secTitle{font-size:12.5px;font-weight:600;color:var(--dsw-alias-label-secondary,#5f6672);margin-bottom:8px}
.lkb-sigGrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(152px,1fr));gap:6px}
.lkb-check{cursor:pointer;background:var(--dsw-alias-bg-layer-1,#f7f8fa);border:1px solid var(--dsw-alias-border-l1,#e3e5e9);color:var(--dsw-alias-label-secondary,#5f6672);border-radius:8px;padding:6px 10px;font-size:12px;display:flex;gap:6px;align-items:center;user-select:none}
.lkb-check input{margin:0;accent-color:#4c6ef5}
.lkb-check[data-on="true"]{background:#eef2ff;border-color:#c7d2fe;color:#4353a3;font-weight:600}
.lkb-runRow{display:flex;gap:10px;align-items:flex-end;margin-bottom:10px;flex-wrap:wrap}
.lkb-progressWrap{margin-bottom:10px}
.lkb-progress{height:5px;background:var(--dsw-alias-bg-layer-1,#eef0f3);border-radius:99px;overflow:hidden;margin-top:6px}
.lkb-progressBar{height:100%;background:#4c6ef5;transition:width .3s}
.lkb-score{display:inline-block;min-width:36px;text-align:center;font-weight:700;font-size:13px;padding:2px 6px;border-radius:6px;background:#eef2ff;color:#4353a3;font-variant-numeric:tabular-nums}
body[data-ds-dark-theme] .lkb_card,body[data-ds-dark-theme] .lkb_head,body[data-ds-dark-theme] .lkb_tabBar,body[data-ds-dark-theme] .lkb_foot{background:#2c2c2e}
body[data-ds-dark-theme] .lkb_body{background:#1e1e1e}
body[data-ds-dark-theme] .lkb_card table,body[data-ds-dark-theme] .lkb_indexCard,body[data-ds-dark-theme] .lkb_detailQuote,body[data-ds-dark-theme] .lkb_chartBox,body[data-ds-dark-theme] .lkb_newsItem,body[data-ds-dark-theme] .lkb_filters,body[data-ds-dark-theme] .lkb_input{background:#3a3a3c;border-color:#ffffff14}
body[data-ds-dark-theme] .lkb_card th{background:#3a3a3c;border-color:#ffffff0f}
body[data-ds-dark-theme] .lkb_card td{border-color:#ffffff0d}
body[data-ds-dark-theme] .lkb_card tbody tr:hover,body[data-ds-dark-theme] .lkb_close:hover,body[data-ds-dark-theme] .lkb-btnGhost:hover{background:#ffffff12}
body[data-ds-dark-theme] .lkb_card tbody tr:hover{box-shadow:inset 2px 0 0 #6378dc}
body[data-ds-dark-theme] .lkb-chip{background:#2c2c2e;border-color:#ffffff14;color:#c0c4cc}
body[data-ds-dark-theme] .lkb-chip:hover{border-color:#6378dc66;color:#dbe4ff}
body[data-ds-dark-theme] .lkb_tabTrack{background:#1b1b1d;border-color:#ffffff14;box-shadow:inset 0 1px 2px #00000080}
body[data-ds-dark-theme] .lkb_tab{color:#9a9aa2}
body[data-ds-dark-theme] .lkb_tab:hover{background:#ffffff14;color:#f1f1f2}
body[data-ds-dark-theme] .lkb_tab:active{background:#ffffff0a}
body[data-ds-dark-theme] .lkb_tab[data-active="true"]{background:#48484c;color:#dbe4ff;box-shadow:0 1px 3px #00000059,0 0 0 1px #a5b4fc2e}
body[data-ds-dark-theme] .lkb_tab[data-active="true"] .lkb_tabIcon{color:#a5b4fc}
body[data-ds-dark-theme] .lkb_tabBadge{background:#ffffff1f;color:#c0c4cc}
body[data-ds-dark-theme] .lkb_tab[data-active="true"] .lkb_tabBadge{background:#5c7cfa;color:#fff;box-shadow:0 1px 3px #5c7cfa80}
body[data-ds-dark-theme] .lkb-btn{color:#111827;background:#e5e5ea}
body[data-ds-dark-theme] .lkb-btn:hover{background:#d1d5db}
body[data-ds-dark-theme] .lkb-mktStatus[data-open="true"]{background:#30d15826;color:#30d158}
body[data-ds-dark-theme] .lkb-chip[data-active="true"],body[data-ds-dark-theme] .lkb-period[data-active="true"]{background:#6378dc38;color:#a5b4fc;border-color:#6378dc66}
body[data-ds-dark-theme] .lkb-newsTag{color:#a5b4fc;background:#6378dc38}
body[data-ds-dark-theme] .lkb-newsStock{color:#e6e6ea;background:#3a3a3c;border-color:#ffffff1f}
body[data-ds-dark-theme] .lkb-newsStock:hover{border-color:#6378dc66;color:#dbe4ff}
body[data-ds-dark-theme] .lkb-newsStockCode{background:#2c2c2e;color:#9a9aa2}
body[data-ds-dark-theme] .lkb-newsStock:hover .lkb-newsStockCode{background:#6378dc38;color:#a5b4fc}
body[data-ds-dark-theme] .lkb-newsStock:hover .lkb-newsStockArrow{color:#a5b4fc}
body[data-ds-dark-theme] .lkb-filterCard,body[data-ds-dark-theme] .lkb-check{background:#3a3a3c;border-color:#ffffff14}
body[data-ds-dark-theme] .lkb-check[data-on="true"],body[data-ds-dark-theme] .lkb-score{background:#6378dc38;color:#a5b4fc;border-color:#6378dc66}
body[data-ds-dark-theme] .lkb-progressBar{background:#6378dc}
.lkb-win{position:fixed;background:var(--dsw-alias-bg-overlay,#fdfdfd);color:var(--dsw-alias-label-primary,#1c1e26);border-radius:14px;width:min(760px,94vw);max-height:88vh;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 24px 80px #00000066;animation:lkb-pop .14s ease-out;font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
@keyframes lkb-pop{from{opacity:0;transform:scale(.97)}to{opacity:1;transform:none}}
.lkb-mktTag{flex:none;font-size:10px;color:var(--dsw-alias-label-secondary,#8a8f9c);background:var(--dsw-alias-bg-layer-1,#f2f3f5);padding:2px 8px;border-radius:99px;font-weight:500}
.lkb-hero{display:flex;gap:18px;align-items:stretch;flex-wrap:wrap;background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:12px;padding:12px 16px;margin-bottom:12px}
.lkb-heroMain{display:flex;flex-direction:column;justify-content:center;gap:2px;min-width:150px}
.lkb-heroPrice{font-size:32px;font-weight:800;line-height:1.1;font-variant-numeric:tabular-nums}
.lkb-heroSub{font-size:13.5px;font-weight:600;display:flex;gap:10px;font-variant-numeric:tabular-nums}
.lkb-heroMeta{color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:11px}
.lkb-heroGrid{flex:1;min-width:300px;display:grid;grid-template-columns:repeat(auto-fill,minmax(102px,1fr));gap:6px 16px;align-content:center}
.lkb-kTip{position:absolute;z-index:6;pointer-events:none;background:var(--dsw-alias-bg-overlay,#fdfdfd);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:10px;padding:7px 12px;box-shadow:0 8px 28px #00000033;display:grid;grid-template-columns:auto auto;gap:3px 12px;font-size:11.5px;line-height:1.25;color:var(--dsw-alias-label-secondary,#5f6672);font-variant-numeric:tabular-nums;white-space:nowrap}
.lkb-kTip .tipDate{grid-column:1/-1;font-weight:700;color:var(--dsw-alias-label-primary,#1c1e26);margin-bottom:2px}
.lkb-kTip b{font-weight:600;text-align:right;color:var(--dsw-alias-label-primary,#1c1e26)}
.lkb-kTip b.lkb-up{color:#e03131}
.lkb-kTip b.lkb-down{color:#0f9d6e}
.lkb-kTip .srRes{color:#e03131;font-weight:600}
.lkb-kTip .srSup{color:#0f9d6e;font-weight:600}
.lkb-kTip .ma5{color:#e8590c}
.lkb-kTip .ma10{color:#4263eb}
.lkb-kTip .ma20{color:#9c36b5}
body[data-ds-dark-theme] .lkb-kTip{background:#3a3a3c;border-color:#ffffff1f;box-shadow:0 8px 28px #00000066}
body[data-ds-dark-theme] .lkb-kTip b,body[data-ds-dark-theme] .lkb-kTip .tipDate{color:#f1f1f2}
.lkb-kwrap{position:relative}
.lkb-kaxis{position:relative;height:16px;margin-top:3px;font-size:10.5px;color:var(--dsw-alias-label-tertiary,#a2a7b3);font-variant-numeric:tabular-nums}
.lkb-kaxis span{position:absolute;top:0;transform:translateX(-50%);white-space:nowrap}
/* ---- 当日分时图(价格线+均价线+成交量,左右纵轴标签) ---- */
.lkb-maxis{position:absolute;inset:0;pointer-events:none;font-size:10px;line-height:1;font-variant-numeric:tabular-nums}
.lkb-maxL{position:absolute;left:2px;transform:translateY(-100%);color:var(--dsw-alias-label-tertiary,#a2a7b3)}
.lkb-maxR{position:absolute;right:2px;transform:translateY(-100%);color:var(--dsw-alias-label-tertiary,#a2a7b3)}
.lkb-maxR.lkb-up{color:#e03131}
.lkb-maxR.lkb-down{color:#0f9d6e}
/* ---- 资金流向柱状图 ---- */
.lkb-ffwrap{position:relative}
.lkb-ffaxis{position:relative;height:14px;margin-top:3px;font-size:10px;color:var(--dsw-alias-label-tertiary,#a2a7b3);font-variant-numeric:tabular-nums}
.lkb-ffaxis span{position:absolute;top:0;transform:translateX(-50%);white-space:nowrap}
.lkb-ffval{font-size:11.5px;color:var(--dsw-alias-label-secondary,#5f6672);font-variant-numeric:tabular-nums;min-height:16px;margin-top:2px}
.lkb-ffval b{font-weight:700}
/* ---- 自选股持仓单元格与汇总 ---- */
.lkb-posCell{cursor:pointer;border-bottom:1px dashed var(--dsw-alias-border-l1,#c9cdd4);padding:1px 2px}
.lkb-posCell:hover{color:var(--dsw-alias-label-primary);border-bottom-color:#4c6ef5}
.lkb-posEmpty{color:var(--dsw-alias-label-tertiary,#b7bcc7);font-size:11px}
.lkb-posSummary{display:flex;align-items:center;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--dsw-alias-label-secondary,#5f6672);background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:10px;padding:8px 12px;margin-bottom:10px;font-variant-numeric:tabular-nums}
.lkb-posSummary b{font-weight:700;color:var(--dsw-alias-label-primary,#1c1e26)}
.lkb-posSummary b.lkb-up{color:#e03131}
.lkb-posSummary b.lkb-down{color:#0f9d6e}
.lkb-posTag{font-weight:700;font-size:11px;padding:2px 9px;border-radius:99px;background:#eef2ff;color:#4353a3;white-space:nowrap}
body[data-ds-dark-theme] .lkb-posTag{background:#4353a340;color:#a5b4fc}
/* ---- 价格预警卡片与表单 ---- */
.lkb-alertCard{background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:10px;padding:8px 12px;margin-bottom:10px}
.lkb-alertHead{display:flex;align-items:baseline;gap:8px;margin-bottom:4px}
.lkb-alertTitle{font-size:12.5px;font-weight:700;color:var(--dsw-alias-label-primary,#1c1e26)}
.lkb-alertForm{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:6px 0;border-bottom:1px solid var(--dsw-alias-border-l1,#f2f3f5)}
.lkb-alertList{display:flex;flex-direction:column}
.lkb-alertItem{display:flex;align-items:center;gap:8px;padding:5px 0;border-bottom:1px solid var(--dsw-alias-border-l1,#f2f3f5);font-size:12px}
.lkb-alertItem:last-child{border-bottom:none}
.lkb-alertCond{color:#4353a3;font-weight:600;font-variant-numeric:tabular-nums;margin-left:auto}
body[data-ds-dark-theme] .lkb-alertCond{color:#a5b4fc}
.lkb-alertEmpty{color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:11.5px;padding:2px 0}
/* ---- 预警 toast(右下角,可叠 4 条) ---- */
.lkb-toasts{position:fixed;right:16px;bottom:16px;z-index:2147483647;display:flex;flex-direction:column;gap:8px;max-width:min(420px,86vw)}
.lkb-toast{cursor:pointer;background:linear-gradient(var(--dsw-alias-bg-base,#fff),var(--dsw-alias-bg-base,#fff)),#fff;border:1px solid #f0b37e;border-left:4px solid #f08c00;border-radius:10px;box-shadow:0 12px 40px #00000040;padding:10px 14px;font-size:12.5px;line-height:1.5;color:var(--dsw-alias-label-primary,#1c1e26);font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums;animation:lkb-rowIn .18s ease-out}
body[data-ds-dark-theme] .lkb-toast{background:linear-gradient(#3a3a3c,#3a3a3c),#3a3a3c;border-color:#f08c0066}
body[data-ds-dark-theme] .lkb-win{background:#2c2c2e;box-shadow:0 24px 80px #000000cc}
body[data-ds-dark-theme] .lkb-win .lkb_head{background:#2c2c2e}
body[data-ds-dark-theme] .lkb-hero{background:#3a3a3c;border-color:#ffffff14}
body[data-ds-dark-theme] .lkb-mktTag{background:#3a3a3c;color:#a2a7b3}
.lkb-srcBadge{flex:none;font-size:10px;padding:1px 8px;border-radius:99px;background:#eef2ff;color:#4353a3}
.lkb-newsFlag{flex:none;background:#e03131;color:#fff;border-radius:99px;padding:1px 8px;font-size:10px;font-weight:700}
.lkb-newsItem.lkb-newsImportant{border-color:#f3b0b0;background:#fff6f6;box-shadow:inset 3px 0 0 #e03131}
.lkb-newsImportant .lkb-newsText{font-weight:600}
body[data-ds-dark-theme] .lkb-newsImportant{background:#3a2626;border-color:#e0313166}
body[data-ds-dark-theme] .lkb-srcBadge{background:#6378dc38;color:#a5b4fc}
/* ---- screener ---- */
.lkb-sc{display:flex;flex-direction:column;gap:12px}
.lkb-scHead{display:flex;align-items:flex-end;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:2px 2px 0}
.lkb-scTitle{font-size:16px;font-weight:700;display:flex;align-items:center;gap:8px}
.lkb-scSub{color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:11.5px;margin-top:3px;font-weight:400}
.lkb-scCard{background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:14px;padding:14px 16px;display:flex;flex-direction:column;gap:13px}
.lkb-scDivider{height:1px;background:var(--dsw-alias-border-l1,#eceef1)}
.lkb-scRow{display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start}
.lkb-condBlock{display:flex;flex-direction:column;gap:7px}
.lkb-scFieldLabel{font-size:10.5px;color:var(--dsw-alias-label-tertiary,#a2a7b3);letter-spacing:.05em;font-weight:600}
.lkb-seg{display:inline-flex;background:var(--dsw-alias-bg-layer-1,#f2f3f5);border-radius:9px;padding:3px;gap:2px;width:max-content}
.lkb-segBtn{border:none;background:transparent;color:var(--dsw-alias-label-secondary,#6b7280);font-size:12px;padding:5px 12px;border-radius:7px;cursor:pointer;white-space:nowrap;transition:color .12s, background .12s}
.lkb-segBtn:hover{color:var(--dsw-alias-label-primary,#1c1e26)}
.lkb-segBtn[data-active="true"]{background:var(--dsw-alias-bg-base,#fff);color:#364fc7;font-weight:600;box-shadow:0 1px 3px #0000001f}
.lkb-scSelect{width:auto !important;min-width:132px;padding:6px 10px;font-size:12.5px}
.lkb-rangeGroup{display:flex;align-items:center;gap:6px}
.lkb-rangeGroup .lkb-input{width:78px;padding:6px 8px;font-size:12.5px;text-align:center}
.lkb-rangeTilde{color:#adb5bd;font-size:12px}
.lkb-unit{font-size:11.5px;color:var(--dsw-alias-label-secondary,#5f6672);white-space:nowrap}
.lkb-switch{cursor:pointer;display:inline-flex;align-items:center;gap:8px;font-size:12.5px;color:var(--dsw-alias-label-secondary,#495057);user-select:none;height:26px}
.lkb-switchTrack{flex:none;width:32px;height:18px;border-radius:99px;background:#ced4da;position:relative;transition:background .18s}
.lkb-switchTrack::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:#fff;transition:left .18s;box-shadow:0 1px 2px #00000040}
.lkb-switch[data-on="true"] .lkb-switchTrack{background:#4c6ef5}
.lkb-switch[data-on="true"] .lkb-switchTrack::after{left:16px}
.lkb-sigGroups{display:grid;grid-template-columns:repeat(auto-fit,minmax(215px,1fr));gap:10px}
/* ---- 事件驱动（时事热点）模式 ---- */
.lkb-eventBar{display:flex;align-items:center;gap:10px}
.lkb-eventBar .lkb-btnGhost{margin-left:auto}
.lkb-eventList{display:flex;flex-direction:column;gap:8px}
.lkb-eventItem{border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:11px;background:var(--dsw-alias-bg-base,#fff);overflow:hidden;transition:border-color .15s}
.lkb-eventItem:hover{border-color:#c7d2fe}
.lkb-eventHead{display:flex;align-items:center;gap:8px;padding:10px 12px;cursor:pointer;user-select:none}
.lkb-eventDot{flex:none;width:7px;height:7px;border-radius:50%;background:#cbd5e1}
.lkb-eventDot[data-hot="true"]{background:#e03131;box-shadow:0 0 0 3px #e0313122}
.lkb-eventText{flex:1;font-size:12.8px;line-height:1.55;color:var(--dsw-alias-label-primary,#1c1e26);min-width:0;overflow-wrap:break-word}
.lkb-eventMeta{flex:none;font-size:10.5px;color:var(--dsw-alias-label-tertiary,#a2a7b3);white-space:nowrap}
.lkb-eventBoard{flex:none;font-size:10px;color:#4353a3;background:#eef2ff;border-radius:99px;padding:1px 8px;white-space:nowrap}
body[data-ds-dark-theme] .lkb-eventBoard{color:#a5b4fc;background:#6378dc38}
.lkb-eventArrow{flex:none;color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:12px;transition:transform .15s}
.lkb-eventArrow[data-open="true"]{transform:rotate(180deg)}
.lkb-eventStocks{display:flex;flex-direction:column;gap:0;border-top:1px solid var(--dsw-alias-border-l1,#f0f1f4);padding:4px 0;animation:lkb-tabPanelIn .15s ease-out}
.lkb-eventStock{display:flex;align-items:center;gap:12px;padding:7px 14px;cursor:pointer;transition:background .12s}
.lkb-eventStock:hover{background:var(--dsw-alias-interactive-bg-hover,#f7f8fa)}
.lkb-eventStock .lkb-name{font-size:12.5px;font-weight:500;color:var(--dsw-alias-label-primary,#1c1e26);min-width:74px}
.lkb-eventStock .lkb-code{font-size:11px;color:var(--dsw-alias-label-tertiary,#a2a7b3)}
.lkb-eventPrice{min-width:64px;text-align:right;font-size:12.5px;font-variant-numeric:tabular-nums;margin-left:auto}
.lkb-eventPct{min-width:60px;text-align:right;font-size:12.5px;font-weight:600;font-variant-numeric:tabular-nums}
body[data-ds-dark-theme] .lkb-eventItem{background:#3a3a3c;border-color:#ffffff14}
body[data-ds-dark-theme] .lkb-eventStock:hover{background:#ffffff0f}
body[data-ds-dark-theme] .lkb-eventStocks{border-top-color:#ffffff14}
.lkb-sigGroup{border:1px solid var(--dsw-alias-border-l1,#eceef1);border-radius:11px;padding:10px 12px;background:var(--dsw-alias-bg-layer-1,#fafbfc)}
.lkb-sigGroupTitle{display:flex;justify-content:space-between;align-items:center;font-size:11.5px;font-weight:700;color:var(--dsw-alias-label-secondary,#5f6672);margin-bottom:8px}
.lkb-sigCount{font-size:10px;border-radius:99px;padding:1px 7px;background:var(--dsw-alias-bg-layer-1,#f1f3f5);color:var(--dsw-alias-label-tertiary,#868e96);font-variant-numeric:tabular-nums;font-weight:600}
.lkb-sigCount[data-n="true"]{background:#eef2ff;color:#4353a3}
.lkb-chip2{cursor:pointer;border:1px solid var(--dsw-alias-border-l1,#e3e5e9);background:var(--dsw-alias-bg-base,#fff);color:var(--dsw-alias-label-secondary,#495057);border-radius:8px;padding:5px 10px;font-size:12px;transition:border-color .12s, background .12s, color .12s;display:inline-flex;align-items:center;gap:6px}
.lkb-chip2:hover{border-color:#bac8ff;color:#364fc7}
.lkb-chip2[data-on="true"]{background:#eef2ff;border-color:#91a4f5;color:#364fc7;font-weight:600}
.lkb-chip2Dot{width:5px;height:5px;border-radius:50%;background:#ced4da;flex:none;transition:background .12s}
.lkb-chip2[data-on="true"] .lkb-chip2Dot{background:#4c6ef5}
.lkb-scActions{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.lkb-scoreInput{width:56px !important;text-align:center;padding:6px 8px !important}
.lkb-runBtn{cursor:pointer;border:none;border-radius:9px;padding:9px 24px;font-size:13px;font-weight:700;color:#fff;background:linear-gradient(135deg,#4c6ef5,#6741d9);box-shadow:0 2px 10px #4c6ef55c;transition:transform .1s, box-shadow .15s, filter .15s;letter-spacing:.02em}
.lkb-runBtn:hover{box-shadow:0 4px 16px #4c6ef573;filter:brightness(1.06)}
.lkb-runBtn:active{transform:translateY(1px)}
.lkb-runBtn:disabled{opacity:.55;cursor:default;transform:none}
.lkb-resCard{animation:lkb-pop .18s ease-out}
.lkb-resSummary{display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:12px;font-weight:600;color:var(--dsw-alias-label-primary,#343a40);padding:2px 2px 8px}
.lkb-rankNum{display:inline-block;width:22px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--dsw-alias-label-tertiary,#adb5bd)}
.lkb-rankNum[data-medal="1"]{color:#f08c00}
.lkb-rankNum[data-medal="2"]{color:#74a3d3}
.lkb-rankNum[data-medal="3"]{color:#c98a4b}
.lkb-scorePill{display:inline-block;min-width:36px;text-align:center;font-weight:700;font-size:12.5px;padding:3px 9px;border-radius:8px;font-variant-numeric:tabular-nums}
.lkb-scorePill[data-tier="0"]{background:#f1f3f5;color:#868e96}
.lkb-scorePill[data-tier="1"]{background:#edf2ff;color:#4263eb}
.lkb-scorePill[data-tier="2"]{background:#dbe4ff;color:#3b5bdb}
.lkb-scorePill[data-tier="3"]{background:#4c6ef5;color:#fff}
.lkb-signalTags{display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end;max-width:300px;margin-left:auto}
.lkb-signalTag{font-size:10.5px;color:#4353a3;background:#eef2ff;border-radius:6px;padding:2px 7px;white-space:nowrap}
.lkb-signalMore{font-size:10.5px;color:var(--dsw-alias-label-tertiary,#868e96);align-self:center}
.lkb-emptyState{text-align:center;padding:44px 0;color:var(--dsw-alias-label-tertiary,#a2a7b3);font-size:13px}
.lkb-emptyIcon{font-size:30px;margin-bottom:8px;opacity:.7}
body[data-ds-dark-theme] .lkb-scCard,body[data-ds-dark-theme] .lkb-sigGroup{background:#3a3a3c;border-color:#ffffff14}
body[data-ds-dark-theme] .lkb-seg{background:#242426}
body[data-ds-dark-theme] .lkb-segBtn[data-active="true"]{background:#ffffff1f;color:#dbe4ff;box-shadow:none}
body[data-ds-dark-theme] .lkb-chip2,body[data-ds-dark-theme] .lkb-switchTrack{background:#2c2c2e}
body[data-ds-dark-theme] .lkb-chip2{border-color:#ffffff14;color:#c0c4cc}
body[data-ds-dark-theme] .lkb-chip2:hover{border-color:#6378dc66;color:#dbe4ff}
body[data-ds-dark-theme] .lkb-chip2[data-on="true"]{background:#6378dc38;border-color:#6378dc66;color:#dbe4ff}
body[data-ds-dark-theme] .lkb-runBtn{background:linear-gradient(135deg,#5c7cfa,#7950f2)}
body[data-ds-dark-theme] .lkb-scorePill[data-tier="1"]{background:#6378dc38;color:#bac8ff}
body[data-ds-dark-theme] .lkb-scorePill[data-tier="2"]{background:#6378dc52;color:#dbe4ff}
body[data-ds-dark-theme] .lkb-scorePill[data-tier="3"]{background:#4c6ef5;color:#fff}
body[data-ds-dark-theme] .lkb-signalTag{background:#6378dc38;color:#dbe4ff}
/* ---- loading affordance ---- */
.lkb-spinner{flex:none;width:12px;height:12px;border:2px solid #dbe4ff;border-top-color:#4c6ef5;border-radius:50%;display:inline-block;animation:lkb-spin .7s linear infinite}
@keyframes lkb-spin{to{transform:rotate(360deg)}}
.lkb-loadbar{height:3px;border-radius:99px;background:#eef0f3;overflow:hidden;margin:6px 0 10px}
.lkb-loadbar::after{content:"";display:block;height:100%;width:38%;background:linear-gradient(90deg,#4c6ef5,#91a7ff);border-radius:99px;animation:lkb-slide 1.1s ease-in-out infinite}
@keyframes lkb-slide{0%{transform:translateX(-110%)}100%{transform:translateX(280%)}}
body[data-ds-dark-theme] .lkb-loadbar{background:#3a3a3c}
/* ---- AI 分析页 ---- */
.lkb-anCard{background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:12px;padding:14px 16px;margin-bottom:10px}
.lkb-anTitle{font-size:13px;font-weight:600;margin-bottom:10px}
.lkb-anField{display:flex;flex-direction:column;gap:5px;min-width:0}
.lkb-anFieldRow{display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap}
.lkb-anFieldRow .lkb-anField{flex:1;min-width:180px}
.lkb-anModelRow{display:flex;gap:8px;align-items:center}
.lkb-anModelRow .lkb-input{flex:1}
.lkb-anLabel{font-size:11.5px;color:var(--dsw-alias-label-secondary,#5f6672)}
.lkb-anResults{display:flex;flex-direction:column;gap:4px;margin-top:8px;max-height:230px;overflow:auto}
.lkb-anHit{display:flex;align-items:center;gap:10px;padding:7px 10px;border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:8px;cursor:pointer;font-size:12.5px}
.lkb-anHit:hover{border-color:#bac8ff}
.lkb-anPicked{display:flex;align-items:center;gap:10px;font-size:12.5px}
.lkb-anResultBar{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.lkb-anPct{font-variant-numeric:tabular-nums;min-width:52px;text-align:right}
.lkb-anResult{white-space:pre-wrap;word-break:break-word;font-size:13px;line-height:1.75;color:var(--dsw-alias-label-primary,#1c1e26);background:var(--dsw-alias-bg-layer-1,#f6f7f9);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:10px;padding:12px 14px;margin-top:6px}
.lkb-anAgo{flex:none;font-size:11px;color:var(--dsw-alias-label-tertiary,#a2a7b3);white-space:nowrap;font-variant-numeric:tabular-nums}
.lkb-anStage{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--dsw-alias-label-secondary,#5f6672);background:var(--dsw-alias-bg-layer-1,#f6f7f9);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:10px;padding:10px 14px;margin-top:10px}
.lkb-anData{display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin-top:7px}
.lkb-anDataItem{font-size:10.5px;padding:2px 8px;border-radius:99px;background:#e8f6ee;color:#0f7a50;white-space:nowrap;cursor:default}
.lkb-anDataItem[data-on="false"]{background:var(--dsw-alias-bg-layer-1,#f1f3f5);color:var(--dsw-alias-label-tertiary,#a2a7b3)}
.lkb-anDataNote{font-size:10.5px;color:var(--dsw-alias-label-tertiary,#a2a7b3);margin-left:2px}
body[data-ds-dark-theme] .lkb-anStage{background:#2c2c2e;border-color:#ffffff14}
body[data-ds-dark-theme] .lkb-anDataItem{background:#0f7a5033;color:#4ade80}
body[data-ds-dark-theme] .lkb-anDataItem[data-on="false"]{background:#ffffff12;color:#8a8f9c}
/* ---- AI 分析：多轮对话（首轮分析 + 追问）---- */
.lkb-anThread{display:flex;flex-direction:column;gap:10px;margin-top:10px}
.lkb-anReply{white-space:pre-wrap;word-break:break-word;font-size:13px;line-height:1.75;color:var(--dsw-alias-label-primary,#1c1e26);background:var(--dsw-alias-bg-layer-1,#f6f7f9);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:10px;padding:12px 14px}
.lkb-anReply:empty{display:none}
.lkb-anAsk{align-self:flex-end;max-width:82%;white-space:pre-wrap;word-break:break-word;font-size:12.5px;line-height:1.6;color:#fff;background:#4c6ef5;border-radius:12px 12px 3px 12px;padding:8px 13px}
.lkb-anAskRow{display:flex;gap:8px;align-items:center;margin-top:12px}
.lkb-anAskRow .lkb-input{flex:1}
.lkb-anWindowRow{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:10px}
.lkb-anWindowHint{font-size:11px;color:#b25e09}
body[data-ds-dark-theme] .lkb-anReply{background:#2c2c2e;border-color:#ffffff14}
body[data-ds-dark-theme] .lkb-anAsk{background:#5c7cfa;color:#fff}
body[data-ds-dark-theme] .lkb-anWindowHint{color:#fbbf24}
body[data-ds-dark-theme] .lkb-anCard{background:#3a3a3c;border-color:#ffffff14}
body[data-ds-dark-theme] .lkb-anResult{background:#2c2c2e;border-color:#ffffff14}
body[data-ds-dark-theme] .lkb-anHit{background:#2c2c2e;border-color:#ffffff14}
body[data-ds-dark-theme] .lkb-anHit:hover{border-color:#6378dc66}
/* ---- 全局设置弹窗 ---- */
.lkb_settingsMask{position:fixed;inset:0;z-index:30000000;background:rgba(15,17,21,.35);display:flex;align-items:center;justify-content:center;padding:16px}
.lkb_settingsBox{width:440px;max-width:100%;max-height:90vh;overflow:auto;background:var(--dsw-alias-bg-base,#fff);border:1px solid var(--dsw-alias-border-l1,#e8e9ed);border-radius:14px;box-shadow:0 18px 60px rgba(0,0,0,.25)}
.lkb-settingsHead{display:flex;align-items:center;justify-content:space-between;padding:14px 16px;border-bottom:1px solid var(--dsw-alias-border-l1,#e8e9ed)}
.lkb-settingsTitle{font-size:14px;font-weight:600}
.lkb-settingsBody{padding:16px}
.lkb-settingsSection{margin-bottom:12px}
.lkb-settingsSectionTitle{font-size:12px;font-weight:600;color:var(--dsw-alias-label-primary,#1c1e26);margin-bottom:8px}
.lkb-settingsDivider{height:1px;background:var(--dsw-alias-border-l1,#e8e9ed);margin:4px 0 12px}
.lkb-settingsActions{display:flex;align-items:center;gap:10px;margin-top:4px}
body[data-ds-dark-theme] .lkb_settingsMask{background:rgba(0,0,0,.5)}
body[data-ds-dark-theme] .lkb_settingsBox{background:#3a3a3c;border-color:#ffffff14}
`;
(function injectStyle() {
  if (typeof document === "undefined") return;
  if (document.getElementById("dsh-quantbox-style") !== null) return;
  const style = document.createElement("style");
  style.id = "dsh-quantbox-style";
  style.textContent = CSS;
  document.head.appendChild(style);
})();

// src/client/react.js
var React = __toESM(require("react"), 1);
var import_client = require("react-dom/client");
var h = React.createElement;
var useState2 = React.useState;
var useEffect2 = React.useEffect;
var useRef2 = React.useRef;
var useCallback2 = React.useCallback;

// src/client/core.js
var API = {
  indices: "/api/quantbox/indices",
  quote: "/api/quantbox/quote",
  kline: "/api/quantbox/kline",
  search: "/api/quantbox/search",
  calendar: "/api/quantbox/calendar",
  rank: "/api/quantbox/rank",
  sector: "/api/quantbox/sector",
  sentiment: "/api/quantbox/sentiment",
  fflow: "/api/quantbox/fflow",
  f10: "/api/quantbox/f10",
  longhu: "/api/quantbox/longhu",
  news: "/api/quantbox/news",
  watchlist: "/api/quantbox/watchlist",
  minute: "/api/quantbox/minute",
  alerts: "/api/quantbox/alerts",
  screener: "/api/quantbox/screener",
  screenerMeta: "/api/quantbox/screener/meta",
  screenerEvents: "/api/quantbox/screener/events",
  analysisConfig: "/api/quantbox/analysis/config",
  analysis: "/api/quantbox/analysis/analyze",
  analysisStream: "/api/quantbox/analysis/analyze/stream",
  analysisModels: "/api/quantbox/analysis/models",
  quantLedger: "/api/quantbox/quant/ledger",
  quantSummary: "/api/quantdragon/summary",
  // 策略实验室（大盘/板块/个股三层约束 → 本地 python 选股 / 回测）
  labScreen: "/api/quantdragon/lab/screen",
  labBacktest: "/api/quantdragon/lab/backtest",
  taxonomyStock: "/api/quantbox/taxonomy/stock",
  taxonomyBoard: "/api/quantbox/taxonomy/board",
  bloggers: "/api/quantbox/bloggers"
};
var ERR_FALLBACK = "数据获取失败，请稍后重试";
function describeError(e, fallback = ERR_FALLBACK) {
  const raw = e instanceof Error ? e.message : typeof e === "string" ? e : "";
  if (raw === "") return fallback;
  if (/[\u4e00-\u9fa5]/.test(raw)) return raw;
  if (/failed to fetch|networkerror|load failed|network request failed|fetch failed|err_/i.test(raw)) {
    return "网络连接失败，请检查网络后重试";
  }
  if (/abort|timeout|timed out/i.test(raw)) return "请求超时，请稍后重试";
  const http = /^HTTP (\d{3})$/.exec(raw);
  if (http !== null) return `服务返回异常（HTTP ${http[1]}）`;
  console.warn("[quantbox] 未翻译的错误文案:", raw);
  return fallback;
}
async function api(path, opts = {}) {
  const timeoutMs = opts.timeoutMs ?? 12e4;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let response;
  try {
    response = await fetch(path, {
      method: opts.method ?? "GET",
      headers: opts.body === void 0 ? void 0 : { "content-type": "application/json" },
      body: opts.body === void 0 ? void 0 : JSON.stringify(opts.body),
      signal: controller.signal
    });
  } catch (e) {
    if (e?.name === "AbortError") throw new Error("请求超时，请稍后重试");
    throw new Error(describeError(e, "网络连接失败，请检查网络后重试"));
  } finally {
    clearTimeout(timer);
  }
  let data;
  try {
    data = await response.json();
  } catch {
    data = void 0;
  }
  if (!response.ok) {
    const fromServer = typeof data === "object" && data !== null && typeof data.error === "string" ? data.error : "";
    const fallback = `服务返回异常（HTTP ${response.status}）`;
    throw new Error(fromServer === "" ? fallback : describeError(fromServer, fallback));
  }
  return data;
}
function fmt(n, digits = 2) {
  return n === null || n === void 0 || !Number.isFinite(n) ? "—" : Number(n).toFixed(digits);
}
function fmtPct(n) {
  if (n === null || n === void 0 || !Number.isFinite(n)) return "—";
  return (n > 0 ? "+" : "") + Number(n).toFixed(2) + "%";
}
function fmtSign(n, digits = 2) {
  if (n === null || n === void 0 || !Number.isFinite(n)) return "—";
  return (n > 0 ? "+" : "") + Number(n).toFixed(digits);
}
function fmtAmount(n) {
  if (n === null || n === void 0 || !Number.isFinite(n)) return "—";
  const abs = Math.abs(n);
  if (abs >= 1e8) return (n / 1e8).toFixed(2) + "亿";
  if (abs >= 1e4) return (n / 1e4).toFixed(2) + "万";
  return String(Math.round(n));
}
var fmtYi = (v) => {
  if (v === null || v === void 0 || !Number.isFinite(v)) return "—";
  const yi = v / 1e8;
  const sign = yi > 0 ? "+" : "";
  return sign + yi.toFixed(yi >= 100 ? 0 : yi >= 10 ? 1 : 2) + "亿";
};
function trend(n) {
  return n > 0 ? "lkb-up" : n < 0 ? "lkb-down" : "";
}
function cnMarket(market) {
  if (market === "SH") return "沪";
  if (market === "SZ") return "深";
  if (market === "BJ") return "北";
  return market ?? "";
}
function normCode(raw) {
  let c = String(raw ?? "").trim().toLowerCase();
  if (/^(sh|sz|bj)\d{5,6}$/.test(c)) return c;
  const d = c.replace(/\D/g, "");
  if (!/^\d{5,6}$/.test(d)) return c;
  if (d.startsWith("11")) return "sh" + d;
  if (/^92/.test(d)) return "bj" + d;
  if (/^[569]/.test(d)) return "sh" + d;
  if (/^[48]/.test(d)) return "bj" + d;
  return "sz" + d;
}
function isWatched(watchSet, code) {
  return watchSet.has(normCode(code));
}
var confirmState = null;
var confirmListeners = /* @__PURE__ */ new Set();
function lkbConfirm(text) {
  if (confirmState !== null) return Promise.resolve(false);
  return new Promise((resolve) => {
    confirmState = { text, resolve };
    confirmListeners.forEach((fn) => fn(confirmState));
  });
}
function closeConfirm(ok) {
  if (confirmState === null) return;
  const current = confirmState;
  confirmState = null;
  confirmListeners.forEach((fn) => fn(null));
  current.resolve(ok);
}
function ConfirmDialog({ text }) {
  useEffect2(() => {
    const onKey = (e) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        e.preventDefault();
        closeConfirm(false);
      } else if (e.key === "Enter") {
        e.stopPropagation();
        e.preventDefault();
        closeConfirm(true);
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);
  return h(
    "div",
    {
      className: "lkb_confirmMask",
      onMouseDown: (e) => e.stopPropagation(),
      onClick: (e) => {
        if (e.target !== e.currentTarget) return;
        closeConfirm(false);
      }
    },
    h(
      "div",
      { className: "lkb_confirmBox" },
      h("div", { className: "lkb_confirmText" }, text),
      h(
        "div",
        { className: "lkb_confirmBtns" },
        h("button", { className: "lkb-btnGhost", onClick: () => closeConfirm(false) }, "取消"),
        h("button", { className: "lkb-btn", onClick: () => closeConfirm(true) }, "确定")
      )
    )
  );
}
function openOnRow(e, onOpen, code, name) {
  if (e?.target?.closest?.("select,button,input,a")) return;
  onOpen(code, name);
}
function fmtVol(lots) {
  if (lots === null || lots === void 0 || !Number.isFinite(lots)) return "—";
  const abs = Math.abs(lots);
  if (abs >= 1e8) return (lots / 1e8).toFixed(2) + "亿手";
  if (abs >= 1e4) return Number((lots / 1e4).toFixed(2)) + "万手";
  return String(Math.round(lots)) + "手";
}
function fmtTime(s) {
  const t = String(s ?? "");
  return /^\d{14}$/.test(t) ? `${t.slice(4, 6)}-${t.slice(6, 8)} ${t.slice(8, 10)}:${t.slice(10, 12)}:${t.slice(12, 14)}` : t;
}
function useInterval(fn, ms, deps = []) {
  const ref = useRef2(fn);
  ref.current = fn;
  useEffect2(() => {
    if (ms === null) return;
    const run = () => {
      if (hidden()) return;
      try {
        ref.current();
      } catch {
      }
    };
    const timer = setInterval(run, ms);
    document.addEventListener("visibilitychange", run);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", run);
    };
  }, [ms, ...deps]);
}
var tradingCalendar = {
  tradingDays: null,
  from: "",
  // 日线覆盖窗口左边界
  to: "",
  // 日线覆盖窗口右边界（= 已发布的最新一根日线）
  today: "",
  // 服务端算这份快照时的"今天"（东八区）
  todayTrading: null,
  // 服务端对"今天是不是交易日"的结论；null = 还没定
  provisional: false,
  ready: false
};
var lastCalendarAt = 0;
var sessionListeners = /* @__PURE__ */ new Set();
var CALENDAR_TTL_MS = 30 * 60 * 1e3;
var CALENDAR_RETRY_MS = 20 * 1e3;
var CALENDAR_PROVISIONAL_MS = 60 * 1e3;
function cnParts(now = /* @__PURE__ */ new Date()) {
  const shifted = new Date(now.getTime() + 8 * 60 * 60 * 1e3);
  return {
    weekday: shifted.getUTCDay(),
    minutes: shifted.getUTCHours() * 60 + shifted.getUTCMinutes()
  };
}
function cnToday(now = /* @__PURE__ */ new Date()) {
  const shifted = new Date(now.getTime() + 8 * 60 * 60 * 1e3);
  const p = (n) => String(n).padStart(2, "0");
  return `${shifted.getUTCFullYear()}-${p(shifted.getUTCMonth() + 1)}-${p(shifted.getUTCDate())}`;
}
var hidden = () => typeof document !== "undefined" && document.visibilityState === "hidden";
function resolveDayTrading(input) {
  const days = input?.tradingDays;
  if (!Array.isArray(days) || days.length === 0) return null;
  const today = input.today;
  if (days.includes(today)) return true;
  const from = input.from;
  const to = input.to;
  if (typeof from === "string" && typeof to === "string" && from !== "" && to !== "" && today >= from && today <= to) return false;
  if (input.snapshotToday === today && typeof input.todayTrading === "boolean") return input.todayTrading;
  return null;
}
function marketSession(now = /* @__PURE__ */ new Date()) {
  const { weekday, minutes } = cnParts(now);
  const today = cnToday(now);
  const calendarSaysTrading = tradingCalendar.ready ? resolveDayTrading({
    tradingDays: tradingCalendar.tradingDays,
    from: tradingCalendar.from,
    to: tradingCalendar.to,
    today,
    snapshotToday: tradingCalendar.today,
    todayTrading: tradingCalendar.todayTrading
  }) : null;
  return classifySession(weekday, minutes, calendarSaysTrading);
}
function classifySession(weekday, minutes, tradingDay = null) {
  const isTradingDay = tradingDay === null ? weekday >= 1 && weekday <= 5 : tradingDay;
  let session;
  if (!isTradingDay) {
    session = tradingDay === null && (weekday === 0 || weekday === 6) ? "weekend" : "holiday";
  } else if (minutes >= 9 * 60 + 15 && minutes < 9 * 60 + 25) session = "auction";
  else if (minutes < 9 * 60 + 30) session = "preOpen";
  else if (minutes < 11 * 60 + 30) session = "open";
  else if (minutes < 13 * 60) session = "lunch";
  else if (minutes < 15 * 60) session = "open";
  else session = "closed";
  const label = { preOpen: "盘前", auction: "集合竞价", open: "交易中", lunch: "午间休市", closed: "已收盘", holiday: "休市" }[session];
  return { session, label, open: isTradingDay && session === "open", tradingDay: isTradingDay, calendarReady: tradingDay !== null };
}
function marketOpenLabel(now = /* @__PURE__ */ new Date()) {
  const s = marketSession(now);
  return { open: s.open, label: s.label, session: s.session, calendarReady: s.calendarReady };
}
function shouldPoll() {
  if (hidden()) return false;
  if (!marketSession().open) return false;
  return true;
}
function notifySession() {
  sessionListeners.forEach((fn) => {
    try {
      fn(false);
    } catch {
    }
  });
}
function markVisible() {
  if (hidden()) return;
  sessionListeners.forEach((fn) => {
    try {
      fn(true);
    } catch {
    }
  });
}
function refreshCalendar(force = false) {
  const now = Date.now();
  const wait = tradingCalendar.ready ? tradingCalendar.provisional ? CALENDAR_PROVISIONAL_MS : CALENDAR_TTL_MS : CALENDAR_RETRY_MS;
  if (!force && now - lastCalendarAt < wait) return Promise.resolve();
  lastCalendarAt = now;
  return api(API.calendar).then((d) => {
    const days = Array.isArray(d?.tradingDays) ? d.tradingDays : null;
    const ready = days !== null && days.length > 0;
    tradingCalendar = {
      tradingDays: ready ? days : null,
      from: ready && typeof d?.from === "string" ? d.from : "",
      to: ready && typeof d?.to === "string" ? d.to : "",
      today: ready && typeof d?.today === "string" ? d.today : "",
      todayTrading: typeof d?.todayTrading === "boolean" ? d.todayTrading : null,
      provisional: d?.provisional === true || d?.session?.provisional === true,
      ready
    };
    notifySession();
  }).catch(() => {
  });
}
function calendarHint() {
  if (tradingCalendar.ready !== true) return "交易日历尚未就绪：暂按周一~周五判断";
  const today = tradingCalendar.today === "" ? "今天" : tradingCalendar.today;
  if (tradingCalendar.provisional === true) return `${today}：今天的日线还没出，暂按工作日判断`;
  if (tradingCalendar.todayTrading === false) return `${today}：休市（交易日历 / 分时探测确认）`;
  return `${today}：交易日（交易日历 / 分时探测确认）`;
}
function startSessionClock() {
  if (typeof document === "undefined") return () => {
  };
  const onVisible = () => {
    if (!hidden()) markVisible();
  };
  document.addEventListener("visibilitychange", onVisible);
  document.addEventListener("focus", onVisible);
  refreshCalendar(true);
  const poll = setInterval(() => refreshCalendar(false), 60 * 1e3);
  return () => {
    document.removeEventListener("visibilitychange", onVisible);
    document.removeEventListener("focus", onVisible);
    clearInterval(poll);
    sessionListeners.clear();
  };
}
function useSessionClock(fn) {
  const ref = useRef2(fn);
  ref.current = fn;
  useEffect2(() => {
    const wrapped = (visible) => ref.current(visible === true);
    sessionListeners.add(wrapped);
    return () => sessionListeners.delete(wrapped);
  }, []);
}
function useTradingInterval(fn, ms, deps = []) {
  const ref = useRef2(fn);
  ref.current = fn;
  const refresh = useCallback2(() => {
    try {
      ref.current();
    } catch {
    }
  }, []);
  const onVisible = useCallback2(
    (visible) => {
      if (visible && marketSession().open) refresh();
    },
    [refresh]
  );
  useSessionClock(onVisible);
  useEffect2(() => {
    if (ms === null) return;
    const run = () => {
      if (!shouldPoll()) return;
      refresh();
    };
    const timer = setInterval(run, ms);
    document.addEventListener("visibilitychange", run);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", run);
    };
  }, [ms, refresh, ...deps]);
}
function nowTime() {
  const d = /* @__PURE__ */ new Date();
  const p = (x) => String(x).padStart(2, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
var toastListeners = /* @__PURE__ */ new Set();
var toastSeq = 0;
function pushToast(message) {
  toastSeq += 1;
  const toast = { id: `t${toastSeq}`, msg: message };
  for (const fn of toastListeners) {
    try {
      fn(toast);
    } catch {
    }
  }
  return toast.id;
}
function onToast(fn) {
  toastListeners.add(fn);
  return () => toastListeners.delete(fn);
}
function notifyFailure(what, sink = pushToast) {
  return (error) => {
    const reason = describeError(error);
    try {
      sink(`${what}失败：${reason}`);
    } catch {
    }
    return void 0;
  };
}
function ToastStack({ toasts, onDismiss }) {
  if (toasts.length === 0) return null;
  return h(
    "div",
    { className: "lkb-toasts", role: "status", "aria-live": "polite" },
    toasts.map(
      (t) => h("div", { key: t.id, className: "lkb-toast", title: "点击关闭", onClick: () => onDismiss(t.id) }, t.msg)
    )
  );
}
var analysisCfg = { configured: false, baseUrl: "", model: "", maskedKey: "", api: "openai" };
var analysisCfgListeners = /* @__PURE__ */ new Set();
function publishAnalysisConfig(next) {
  analysisCfg = next;
  for (const fn of analysisCfgListeners) {
    try {
      fn(analysisCfg);
    } catch {
    }
  }
}
function getAnalysisConfig() {
  return analysisCfg;
}
function onAnalysisConfig(fn) {
  analysisCfgListeners.add(fn);
  return () => analysisCfgListeners.delete(fn);
}
function loadAnalysisConfig() {
  return api(API.analysisConfig).then(
    (d) => publishAnalysisConfig({
      configured: d?.configured === true,
      baseUrl: d?.baseUrl ?? "",
      model: d?.model ?? "",
      maskedKey: d?.apiKey ?? "",
      api: d?.api === "anthropic" ? "anthropic" : d?.api === "responses" ? "responses" : "openai"
    })
  ).catch(() => {
  });
}
function saveAnalysisConfig(body) {
  return api(API.analysisConfig, { method: "POST", body }).then((d) => {
    publishAnalysisConfig({
      configured: d?.configured === true,
      baseUrl: d?.baseUrl ?? "",
      model: d?.model ?? "",
      maskedKey: d?.apiKey ?? "",
      api: d?.api === "anthropic" ? "anthropic" : d?.api === "responses" ? "responses" : "openai"
    });
    return d;
  });
}
function useAnalysisConfig() {
  const [cfg, setCfg] = useState2(analysisCfg);
  useEffect2(() => onAnalysisConfig(setCfg), []);
  return cfg;
}
var THEME_KEY = "quantbox-theme";
var themeListeners = /* @__PURE__ */ new Set();
var currentTheme = "system";
function applyTheme(theme) {
  if (typeof document === "undefined") return;
  const dark = theme === "dark" || theme === "system" && typeof window !== "undefined" && window.matchMedia !== void 0 && window.matchMedia("(prefers-color-scheme: dark)").matches;
  if (dark) document.body.setAttribute("data-ds-dark-theme", "");
  else document.body.removeAttribute("data-ds-dark-theme");
}
function getTheme() {
  return currentTheme;
}
function setTheme(theme) {
  currentTheme = theme === "light" || theme === "dark" ? theme : "system";
  try {
    localStorage.setItem(THEME_KEY, currentTheme);
  } catch {
  }
  applyTheme(currentTheme);
  for (const fn of themeListeners) {
    try {
      fn(currentTheme);
    } catch {
    }
  }
}
function startThemeClock() {
  if (typeof window === "undefined") return () => {
  };
  try {
    const stored = localStorage.getItem(THEME_KEY);
    currentTheme = stored === "light" || stored === "dark" ? stored : "system";
  } catch {
  }
  applyTheme(currentTheme);
  const mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  const onChange = () => {
    if (currentTheme === "system") applyTheme("system");
  };
  mq?.addEventListener?.("change", onChange);
  return () => mq?.removeEventListener?.("change", onChange);
}

// src/client/sentiment.js
var SENTI_TIERS = [
  { min: 80, label: "沸腾", icon: "🌋", fg: "#e03131", desc: "赚钱效应极致,情绪高潮后警惕退潮" },
  { min: 60, label: "偏热", icon: "🔥", fg: "#e8681a", desc: "做多氛围偏强,短线情绪活跃" },
  { min: 40, label: "中性", icon: "😐", fg: "#d9a406", desc: "多空均衡,资金观望" },
  { min: 20, label: "低迷", icon: "🌧️", fg: "#7cb342", desc: "亏钱效应显现,谨慎追高" },
  { min: 0, label: "冰点", icon: "❄️", fg: "#0f9d6e", desc: "情绪冰点,往往孕育反转" }
];
function sentiTier(score) {
  return SENTI_TIERS.find((t) => score >= t.min) ?? SENTI_TIERS[SENTI_TIERS.length - 1];
}
var thermoMap = (v, lo, hi) => Math.min(100, Math.max(0, (v - lo) / (hi - lo) * 100));
function sentiScore(s) {
  if (s === null || s === void 0 || typeof s !== "object") return null;
  const num2 = (v) => {
    const n = Number(v);
    return v === null || v === void 0 || v === "" || !Number.isFinite(n) ? null : n;
  };
  const up = num2(s.up);
  const down = num2(s.down);
  const limitUp = num2(s.limitUp);
  const broken = num2(s.broken);
  const maxBoard = num2(s.maxBoard);
  const parts = [];
  if (up !== null && down !== null && up + down > 0) parts.push([thermoMap(up / (up + down), 0.3, 0.7), 0.4]);
  if (limitUp !== null) parts.push([thermoMap(limitUp, 10, 110), 0.25]);
  if (limitUp !== null && broken !== null && limitUp + broken > 0) parts.push([thermoMap(limitUp / (limitUp + broken), 0.35, 0.9), 0.2]);
  if (maxBoard !== null && maxBoard > 0) parts.push([thermoMap(maxBoard, 1, 8), 0.15]);
  if (parts.length === 0) return null;
  const w = parts.reduce((acc, p) => acc + p[1], 0);
  return Math.round(parts.reduce((acc, p) => acc + p[0] * p[1], 0) / w);
}
function SentimentCard() {
  const [senti, setSenti] = useState2(null);
  const load = useCallback2(() => {
    api(API.sentiment).then((d) => {
      setSenti(d);
      try {
        localStorage.setItem("quantbox.sentiment", JSON.stringify(d));
      } catch {
      }
    }).catch(() => {
    });
  }, []);
  useEffect2(() => {
    try {
      const raw = localStorage.getItem("quantbox.sentiment");
      if (raw !== null) {
        const cached = JSON.parse(raw);
        if (cached && typeof cached === "object") setSenti(cached);
      }
    } catch {
    }
    load();
  }, [load]);
  useTradingInterval(load, 6e4);
  const num2 = (v) => v === null || v === void 0 || v === "" || !Number.isFinite(Number(v)) ? null : Number(v);
  const up = num2(senti?.up);
  const down = num2(senti?.down);
  const limitUp = num2(senti?.limitUp);
  const limitDown = num2(senti?.limitDown);
  const broken = num2(senti?.broken);
  const maxBoard = num2(senti?.maxBoard);
  const sealRate = limitUp !== null && broken !== null && limitUp + broken > 0 ? Math.round(limitUp / (limitUp + broken) * 100) : null;
  const score = sentiScore(senti);
  const tier = score === null ? null : sentiTier(score);
  const tierVars = tier === null ? null : { "--lkb-tier-fg": tier.fg, "--lkb-tier-bg": tier.fg + "14" };
  const dash = "—";
  const GX = 100;
  const GY = 94;
  const GR = 74;
  const segPath = (i) => {
    const a0 = (180 - i * 36 + 1.6) * Math.PI / 180;
    const a1 = (180 - (i + 1) * 36 - 1.6) * Math.PI / 180;
    const x0 = (GX + GR * Math.cos(a0)).toFixed(2);
    const y0 = (GY - GR * Math.sin(a0)).toFixed(2);
    const x1 = (GX + GR * Math.cos(a1)).toFixed(2);
    const y1 = (GY - GR * Math.sin(a1)).toFixed(2);
    return `M ${x0} ${y0} A ${GR} ${GR} 0 0 1 ${x1} ${y1}`;
  };
  const activeSeg = score === null ? -1 : score >= 80 ? 4 : score >= 60 ? 3 : score >= 40 ? 2 : score >= 20 ? 1 : 0;
  const fmtInt = (v) => v === null ? dash : Number(v).toLocaleString("en-US");
  const pairValue = (a, b, clsA, clsB) => h(
    "span",
    { className: "lkb-tValue" },
    h("b", { className: a !== null ? clsA : "" }, fmtInt(a)),
    h("i", null, "/"),
    h("b", { className: b !== null ? clsB : "" }, fmtInt(b))
  );
  const breadthBar = up !== null && down !== null && up + down > 0 ? Math.round(up / (up + down) * 1e3) / 10 : void 0;
  const cell = (label, valueNode, opts = {}) => h(
    "div",
    { className: "lkb-tStat", title: opts.title ?? label },
    h("span", { className: "lkb-tLabel" }, label),
    valueNode,
    opts.bar === void 0 ? null : h("div", { className: "lkb-tBar" }, h("div", { className: "lkb-tBarUp", style: { width: opts.bar + "%" } }))
  );
  return h(
    "div",
    null,
    h(
      "div",
      { className: "lkb-thermo", style: tierVars },
      h(
        "div",
        { className: "lkb-gauge" },
        h(
          "svg",
          { viewBox: "0 0 200 112", style: { width: 196, display: "block" } },
          [0, 1, 2, 3, 4].map(
            (i) => h("path", {
              key: "seg" + i,
              d: segPath(i),
              fill: "none",
              stroke: SENTI_TIERS[4 - i].fg,
              strokeWidth: activeSeg === i ? 11 : 8,
              opacity: score === null ? 0.28 : activeSeg === i ? 1 : 0.26,
              strokeLinecap: "butt",
              style: { transition: "opacity .3s, stroke-width .3s" }
            })
          ),
          h(
            "g",
            {
              style: {
                transform: `rotate(${(score ?? 0) * 1.8}deg)`,
                transformOrigin: `${GX}px ${GY}px`,
                transition: "transform .8s cubic-bezier(.22,1,.36,1), opacity .3s",
                opacity: score === null ? 0 : 1
              }
            },
            h("circle", { cx: GX - GR, cy: GY, r: 5.5, fill: tier !== null ? tier.fg : "#adb5bd", stroke: "var(--dsw-alias-bg-base,#fff)", strokeWidth: 2 })
          ),
          h("text", { x: GX - GR, y: GY + 13, textAnchor: "middle", fontSize: 8.5, fill: "var(--dsw-alias-label-tertiary,#a2a7b3)" }, "0"),
          h("text", { x: GX + GR, y: GY + 13, textAnchor: "middle", fontSize: 8.5, fill: "var(--dsw-alias-label-tertiary,#a2a7b3)" }, "100")
        ),
        h(
          "div",
          { className: "lkb-gaugeScore" },
          h("span", { className: "lkb-gaugeVal" }, score === null ? dash : score + "°"),
          tier === null ? h("span", { className: "lkb-gaugeTier" }, "数据获取中…") : h("span", { className: "lkb-gaugeTier", title: tier.desc }, tier.icon + " " + tier.label)
        )
      ),
      h(
        "div",
        { className: "lkb-thermoStats" },
        cell(
          "上涨 / 下跌",
          pairValue(up, down, "lkb-up", "lkb-down"),
          { bar: breadthBar, title: `上涨 ${up ?? dash} 家 / 下跌 ${down ?? dash} 家` }
        ),
        cell("涨停 / 跌停", pairValue(limitUp, limitDown, "lkb-up", "lkb-down"), { title: `涨停 ${limitUp ?? dash} 家 / 跌停 ${limitDown ?? dash} 家` }),
        cell("炸板", h("span", { className: "lkb-tValue" }, fmtInt(broken)), { title: "炸板:曾触及涨停后回落的家数" }),
        cell(
          "封板率",
          h("span", { className: "lkb-tValue" }, h("b", { className: sealRate === null ? "" : sealRate >= 70 ? "lkb-up" : sealRate < 50 ? "lkb-down" : "" }, sealRate === null ? dash : sealRate + "%")),
          { title: "封板率 = 涨停 / (涨停 + 炸板)" }
        ),
        cell("最高板", h("span", { className: "lkb-tValue" }, maxBoard !== null && maxBoard > 0 ? maxBoard + "板" : dash), { title: "当日最高连板数" })
      )
    )
  );
}

// src/client/indices-tab.js
function IndicesTab({ onOpen }) {
  const [indices, setIndices] = useState2([]);
  const [error, setError] = useState2("");
  const [ts, setTs] = useState2("");
  const [loading, setLoading] = useState2(true);
  const load = useCallback2(() => {
    api(API.indices).then((data) => {
      setIndices(data.indices ?? []);
      setTs(nowTime());
      setError("");
    }).catch((e) => setError(describeError(e))).finally(() => setLoading(false));
  }, []);
  useEffect2(() => {
    load();
  }, [load]);
  useTradingInterval(load, 3e4);
  const mkt = marketOpenLabel();
  return h(
    "div",
    null,
    h("div", { className: "lkb-status" }, h("span", null, `更新于 ${ts}`), h("span", null, mkt.label)),
    error === "" ? null : h("div", { className: "lkb-error" }, error),
    h(
      "div",
      { className: "lkb-grid" },
      loading && indices.length === 0 ? Array.from(
        { length: 4 },
        (_, i) => h("div", { className: "lkb-indexCard lkb-indexCardSkel", key: `skel-${i}` })
      ) : indices.map((q) => {
        const dir = q.change > 0 ? "up" : q.change < 0 ? "down" : "flat";
        const dirColor = dir === "up" ? "#e03131" : dir === "down" ? "#0f9d6e" : "#ced4da";
        const arrow = dir === "up" ? "▲" : dir === "down" ? "▼" : "—";
        return h(
          "div",
          { className: "lkb-indexCard", key: q.code, style: { "--lkb-dir": dirColor }, onClick: (e) => openOnRow(e, onOpen, q.code, q.name) },
          h(
            "div",
            { className: "lkb-indexName" },
            q.name,
            h("span", { className: "lkb-tag" }, cnMarket(q.market) + q.code.slice(2))
          ),
          h("div", { className: "lkb-indexValue " + trend(q.change) }, fmt(q.price)),
          h(
            "div",
            { className: "lkb-indexChange " + trend(q.change) },
            h("span", { className: "lkb-indexArrow" }, arrow),
            fmtPct(q.changePct),
            h("span", { className: "lkb-code", style: { marginLeft: 2 } }, fmtSign(q.change))
          ),
          h(
            "div",
            { className: "lkb-indexMeta" },
            h("span", null, `高 ${fmt(q.high)}`),
            h("span", null, `低 ${fmt(q.low)}`),
            h("span", null, `振幅 ${fmt(q.amplitude)}%`)
          )
        );
      })
    ),
    h("div", { className: "lkb-status", style: { marginTop: 10 } }, "点击指数卡片可弹出详情窗口（K线 · 前复权）"),
    h(SentimentCard, null)
  );
}

// src/client/star.js
function StarButton({ code, name, on, confirmText }) {
  return h(
    "button",
    {
      className: "lkb-star",
      "data-on": on ? "true" : "false",
      title: on ? "移出自选" : "加入自选",
      onClick: (e) => {
        e.stopPropagation();
        const proceed = on && confirmText ? lkbConfirm(confirmText) : Promise.resolve(true);
        proceed.then((ok) => {
          if (!ok) return;
          return api(API.watchlist + (on ? "/remove" : "/add"), { method: "POST", body: { code, name } }).then(() => {
            window.dispatchEvent(new Event("quantbox:watchlist-changed"));
          });
        }).catch(notifyFailure(on ? "移出自选" : "加入自选"));
      }
    },
    on ? "★" : "☆"
  );
}

// src/client/market-tab.js
function todayDateStr(now = /* @__PURE__ */ new Date()) {
  const p = (v) => String(v).padStart(2, "0");
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}
var RANK_CHOICES = [
  { key: "changepercent", label: "涨幅榜", order: "desc" },
  { key: "changepercent", label: "跌幅榜", order: "asc" },
  { key: "amount", label: "成交额榜", order: "desc" },
  { key: "turnoverratio", label: "换手率榜", order: "desc" },
  { key: "netflow", label: "主力净流入", order: "desc" }
];
var BOARD_MODES = [
  { key: "stocks", label: "📈 股票榜" },
  { key: "sector", label: "🗂 板块榜" },
  { key: "longhu", label: "🐉 龙虎榜" }
];
var POOL_CHOICES = [
  { key: "hs_a", label: "沪深A股" },
  { key: "main", label: "主板" },
  { key: "non_main", label: "非主板" },
  { key: "etf", label: "ETF/场内基金" },
  { key: "cb", label: "可转债" },
  { key: "lof", label: "LOF" }
];
var SEARCH_TYPE_META = {
  stock: { label: "股票", cls: "t-stock" },
  etf: { label: "ETF", cls: "t-etf" },
  cb: { label: "转债", cls: "t-cb" },
  lof: { label: "LOF", cls: "t-lof" },
  fund: { label: "基金", cls: "t-lof" }
};
function SearchResultsCard({ hits, loading, error, source, kw, watchSet, onOpen, onClear }) {
  return h(
    "div",
    {
      className: "lkb-srCard",
      // Keep focus in the input on mousedown: if focus left now, the
      // onBlur-close would unmount the card before the click lands.
      onMouseDown: (e) => e.preventDefault()
    },
    h(
      "div",
      { className: "lkb-srMeta" },
      h("span", { className: "lkb-srQuery" }, "“", kw, "”"),
      loading ? h("span", { className: "lkb-srNote" }, h("span", { className: "lkb-spinner" }), " 搜索中…") : hits.length > 0 ? h("span", { className: "lkb-srNote" }, `${hits.length} 个结果`, source === "smartbox" ? " · 拼音匹配" : "") : h("span", { className: "lkb-srNote" }, error ? "搜索失败，请重试" : "无匹配结果"),
      hits.length > 0 && !loading ? h("span", { style: { marginLeft: "auto" } }, h("button", { className: "lkb-srClear", onClick: onClear }, "清空")) : null
    ),
    loading && hits.length === 0 ? h("div", { className: "lkb-srSkeletons" }, Array.from({ length: 5 }, (_, i) => h("div", { key: i, className: "lkb-srSkeleton" }))) : null,
    !loading && error ? h("div", { className: "lkb-srEmpty" }, "⚠ 搜索服务暂时不可用，稍后再试") : null,
    !loading && !error && hits.length === 0 ? h("div", { className: "lkb-srEmpty" }, "没有找到匹配的股票 / ETF / 可转债。试试代码、名称关键字或拼音首字母（如 gzmt）") : null,
    hits.length > 0 ? h(
      "div",
      { className: "lkb-srList" },
      hits.map((s) => {
        const tm = SEARCH_TYPE_META[s.type] ?? SEARCH_TYPE_META.fund;
        const up = s.changePct !== null && s.changePct !== void 0 && Number.isFinite(Number(s.changePct)) ? trend(Number(s.changePct)) : "";
        return h(
          "div",
          {
            key: s.quoteId || s.code,
            className: "lkb-srItem",
            onClick: (e) => openOnRow(e, onOpen, s.code, s.name)
          },
          h("span", { className: "lkb-srBadge " + tm.cls }, tm.label),
          h(
            "span",
            { className: "lkb-srId" },
            h("span", { className: "lkb-name" }, s.name),
            h("span", { className: "lkb-code" }, cnMarket(s.market) + " " + s.code)
          ),
          h(
            "span",
            { className: "lkb-srQuote " + up },
            // No quote data (server cold-start / feed miss): show
            // nothing rather than "— —" placeholder dashes.
            s.price === null || s.price === void 0 ? null : h("span", { className: "lkb-srPrice" }, fmt(s.price)),
            s.changePct === null || s.changePct === void 0 || !Number.isFinite(Number(s.changePct)) ? null : h("span", { className: "lkb-srPct" }, fmtPct(s.changePct))
          ),
          h("span", { className: "lkb-srStar" }, h(StarButton, { code: s.code, name: s.name, on: isWatched(watchSet, s.code), confirmText: `确定将 ${s.name}（${s.code}）移出自选吗？` }))
        );
      })
    ) : null
  );
}
function MarketTab({ onOpen, watchCodes }) {
  const [kw, setKw] = useState2("");
  const [hits, setHits] = useState2([]);
  const [searchOpen, setSearchOpen] = useState2(false);
  const [searchLoading, setSearchLoading] = useState2(false);
  const [searchSource, setSearchSource] = useState2("");
  const [searchError, setSearchError] = useState2(false);
  const [rankKey, setRankKey] = useState2(0);
  const [rankOrder, setRankOrder] = useState2("desc");
  const [page, setPage] = useState2(1);
  const [pageSize, setPageSize] = useState2(30);
  const [total, setTotal] = useState2(0);
  const [rows, setRows] = useState2([]);
  const [loading, setLoading] = useState2(false);
  const [error, setError] = useState2("");
  const [mode, setMode] = useState2("stocks");
  const [pool, setPool] = useState2("hs_a");
  const [showZt, setShowZt] = useState2(false);
  const [ztBoard, setZtBoard] = useState2(null);
  const [sectorType, setSectorType] = useState2("industry");
  const [sectorSort, setSectorSort] = useState2("f3");
  const [sectorOrder, setSectorOrder] = useState2("desc");
  const [sectorPage, setSectorPage] = useState2(1);
  const [sectorPageSize, setSectorPageSize] = useState2(30);
  const [sectorRows, setSectorRows] = useState2([]);
  const [sectorTotal, setSectorTotal] = useState2(0);
  const [sectorLoading, setSectorLoading] = useState2(false);
  const [lhRows, setLhRows] = useState2([]);
  const [lhTotal, setLhTotal] = useState2(0);
  const [lhDate, setLhDate] = useState2("");
  const [lhQuery, setLhQuery] = useState2("");
  const [lhLoading, setLhLoading] = useState2(false);
  const [sentiment, setSentiment] = useState2(null);
  const debounceRef = useRef2(null);
  const searchSeq = useRef2(0);
  const rankSeq = useRef2(0);
  const sectorSeq = useRef2(0);
  const longhuSeq = useRef2(0);
  const watchSet = new Set(watchCodes ?? []);
  useEffect2(() => {
    clearTimeout(debounceRef.current);
    const k = kw.trim();
    if (k === "") {
      setHits([]);
      setSearchLoading(false);
      setSearchError(false);
      return;
    }
    const seq = ++searchSeq.current;
    setSearchLoading(true);
    setSearchError(false);
    debounceRef.current = setTimeout(() => {
      api(API.search + `?kw=${encodeURIComponent(k)}&count=20`).then((data) => {
        if (seq !== searchSeq.current) return;
        setHits(data.hits ?? []);
        setSearchSource(data.source ?? "");
      }).catch(() => {
        if (seq !== searchSeq.current) return;
        setHits([]);
        setSearchError(true);
      }).finally(() => {
        if (seq !== searchSeq.current) return;
        setSearchLoading(false);
      });
    }, 120);
    return () => clearTimeout(debounceRef.current);
  }, [kw]);
  const loadRank = useCallback2(() => {
    const seq = ++rankSeq.current;
    const choice = RANK_CHOICES[rankKey];
    setLoading(true);
    api(API.rank + `?sort=${choice.key}&order=${rankOrder}&page=${page}&size=${pageSize}&node=${pool}`).then((data) => {
      if (seq !== rankSeq.current) return;
      setRows(data.rows ?? []);
      setTotal(data.total ?? 0);
      setError("");
    }).catch((e) => {
      if (seq !== rankSeq.current) return;
      setError(describeError(e));
    }).finally(() => {
      if (seq !== rankSeq.current) return;
      setLoading(false);
    });
  }, [rankKey, rankOrder, page, pageSize, pool]);
  useEffect2(() => {
    loadRank();
  }, [loadRank]);
  const sortBy = (key) => {
    const idx = RANK_CHOICES.findIndex((c) => c.key === key);
    if (idx < 0) return;
    if (RANK_CHOICES[rankKey].key === key) setRankOrder((o) => o === "desc" ? "asc" : "desc");
    else {
      setRankKey(idx);
      setRankOrder(key === "changepercent" && idx === 1 ? "asc" : "desc");
    }
    setPage(1);
  };
  const sortArrow = (key) => RANK_CHOICES[rankKey].key === key ? rankOrder === "desc" ? " ↓" : " ↑" : "";
  const sortSector = (key) => {
    if (sectorSort === key) setSectorOrder((o) => o === "desc" ? "asc" : "desc");
    else {
      setSectorSort(key);
      setSectorOrder("desc");
    }
    setSectorPage(1);
  };
  const sectorArrow = (key) => sectorSort === key ? sectorOrder === "desc" ? " ↓" : " ↑" : "";
  const loadSector = useCallback2(() => {
    const seq = ++sectorSeq.current;
    setSectorLoading(true);
    api(API.sector + `?type=${sectorType}&sort=${sectorSort}&order=${sectorOrder}&page=${sectorPage}&size=${sectorPageSize}`).then((data) => {
      if (seq !== sectorSeq.current) return;
      setSectorRows(data.rows ?? []);
      setSectorTotal(data.total ?? 0);
    }).catch((e) => {
      if (seq !== sectorSeq.current) return;
      setError(describeError(e));
    }).finally(() => {
      if (seq !== sectorSeq.current) return;
      setSectorLoading(false);
    });
  }, [sectorType, sectorSort, sectorOrder, sectorPage, sectorPageSize]);
  useEffect2(() => {
    if (mode === "sector") loadSector();
  }, [mode, loadSector]);
  const loadLonghu = useCallback2(() => {
    const seq = ++longhuSeq.current;
    setLhLoading(true);
    api(API.longhu + `?date=${encodeURIComponent(lhQuery)}&page=1&size=30`).then((data) => {
      if (seq !== longhuSeq.current) return;
      setLhRows(data.rows ?? []);
      setLhTotal(data.total ?? 0);
      setLhDate(data.date ?? "");
    }).catch((e) => {
      if (seq !== longhuSeq.current) return;
      setError(describeError(e));
      setLhRows([]);
      setLhTotal(0);
      setLhDate("");
    }).finally(() => {
      if (seq !== longhuSeq.current) return;
      setLhLoading(false);
    });
  }, [lhQuery]);
  useEffect2(() => {
    if (mode === "longhu") loadLonghu();
  }, [mode, loadLonghu]);
  const loadSentiment = useCallback2(() => {
    api(API.sentiment).then((d) => {
      setSentiment(d);
      try {
        localStorage.setItem("quantbox.sentiment", JSON.stringify(d));
      } catch {
      }
    }).catch(() => {
    });
  }, []);
  useEffect2(() => {
    try {
      const raw = localStorage.getItem("quantbox.sentiment");
      if (raw !== null) {
        const cached = JSON.parse(raw);
        if (cached && typeof cached === "object") setSentiment(cached);
      }
    } catch {
    }
    loadSentiment();
  }, [loadSentiment]);
  useTradingInterval(() => {
    if (mode === "sector") loadSector();
    else if (mode === "longhu") loadLonghu();
    else loadRank();
    loadSentiment();
  }, 6e4);
  return h(
    "div",
    null,
    h(
      "div",
      { className: "lkb-stickyTop" },
      h(
        "div",
        { className: "lkb-searchWrap" },
        h(
          "div",
          { className: "lkb-searchRow" },
          h("span", { className: "lkb-searchGlass" }, "🔍"),
          h("input", { className: "lkb-input lkb-searchInput", placeholder: "搜索股票/ETF/转债：代码、名称或拼音首字母，如 600519、茅台、gzmt、510300", value: kw, onChange: (e) => {
            setKw(e.target.value);
            setSearchOpen(true);
          }, onFocus: () => {
            if (kw.trim() !== "") setSearchOpen(true);
          }, onKeyDown: (e) => {
            if (e.key === "Escape") {
              e.stopPropagation();
              if (kw !== "") {
                setKw("");
              } else {
                setSearchOpen(false);
                e.target.blur();
              }
            } else if (e.key === "Enter" && !e.nativeEvent.isComposing && hits.length > 0) {
              setSearchOpen(false);
              onOpen(hits[0].code, hits[0].name);
            }
          }, onBlur: (e) => {
            const wrap = e.currentTarget.closest(".lkb-searchWrap");
            if (wrap === null || !wrap.contains(e.relatedTarget)) setSearchOpen(false);
          } }),
          kw !== "" ? h("button", { className: "lkb-searchClear", title: "清空", onClick: () => setKw("") }, "✕") : null
        ),
        searchOpen && kw.trim() !== "" ? h(SearchResultsCard, {
          hits,
          loading: searchLoading,
          error: searchError,
          source: searchSource,
          kw: kw.trim(),
          watchSet,
          onOpen: (code, name) => {
            setSearchOpen(false);
            onOpen(code, name);
          },
          onClear: () => setKw("")
        }) : null
      ),
      h(
        "div",
        { className: "lkb-headRow" },
        h(
          "div",
          { className: "lkb-seg" },
          BOARD_MODES.map((m) => h("button", { key: m.key, className: "lkb-segBtn", "data-active": mode === m.key ? "true" : "false", onClick: () => setMode(m.key) }, m.label))
        )
      ),
      sentiment !== null && sentiment.maxBoard > 0 ? h(
        "div",
        { className: "lkb-chipRow", style: { marginTop: 6 } },
        h("span", { className: "lkb-chipLabel" }, "连板梯队"),
        (sentiment.ladder ?? []).map(
          (l) => h(
            "button",
            {
              key: l.board,
              className: "lkb-chip",
              "data-active": showZt && ztBoard === l.board ? "true" : "false",
              title: `点击查看 ${l.board} 连板的 ${l.count} 只个股`,
              onClick: () => {
                if (showZt && ztBoard === l.board) {
                  setShowZt(false);
                  setZtBoard(null);
                } else {
                  setZtBoard(l.board);
                  setShowZt(true);
                }
              }
            },
            l.board + "板",
            h("b", { className: "lkb-up", style: { marginLeft: 3 } }, l.count)
          )
        ),
        h("button", { className: "lkb-chip", "data-active": showZt && ztBoard === null ? "true" : "false", onClick: () => {
          setZtBoard(null);
          setShowZt(!showZt);
        } }, showZt ? "收起涨停池 ▲" : "全部涨停池 ▼")
      ) : null,
      showZt && (sentiment?.ztList ?? []).length > 0 ? h(
        "div",
        { className: "lkb-chartBox", style: { padding: 6, marginTop: 6, maxHeight: 240, overflowY: "auto" } },
        h(
          "div",
          { className: "lkb-status", style: { padding: "2px 8px 6px" } },
          ztBoard === null ? `全部涨停（${sentiment.ztList.length} 只）` : `${ztBoard} 连板（${(sentiment.ztList ?? []).filter((s) => s.board === ztBoard).length} 只）`
        ),
        (sentiment.ztList ?? []).filter((s) => ztBoard === null || s.board === ztBoard).map(
          (s) => h(
            "div",
            {
              key: s.code,
              style: { display: "flex", alignItems: "center", gap: 8, padding: "5px 8px", borderRadius: 8, cursor: "pointer" },
              onClick: (e) => openOnRow(e, onOpen, s.code, s.name)
            },
            h("span", { className: "lkb-name" }, s.name),
            h("span", { className: "lkb-code" }, s.code),
            h("span", { className: "lkb-pill", style: { padding: "1px 8px", fontSize: 10 } }, s.board + "板"),
            h("span", { className: "lkb-code", style: { marginLeft: "auto" } }, s.industry ?? "")
          )
        )
      ) : null,
      mode === "stocks" ? h(
        "div",
        null,
        h(
          "div",
          { className: "lkb-chipRow" },
          h("span", { className: "lkb-chipLabel" }, "市场"),
          POOL_CHOICES.map((p) => h("button", { key: p.key, className: "lkb-chip", "data-active": pool === p.key ? "true" : "false", onClick: () => {
            setPool(p.key);
            setPage(1);
          } }, p.label))
        ),
        h("div", { className: "lkb-chipRow" }, h("span", { className: "lkb-chipLabel" }, "榜单"), RANK_CHOICES.map((c, i) => h("button", { key: c.label, className: "lkb-chip", "data-active": rankKey === i ? "true" : "false", onClick: () => {
          setRankKey(i);
          setRankOrder(c.order);
          setPage(1);
        } }, c.label)), h("button", { className: "lkb-chip", title: "切换正排/倒排", onClick: () => setRankOrder((o) => o === "desc" ? "asc" : "desc") }, rankOrder === "desc" ? "↓ 倒排" : "↑ 正排"))
      ) : mode === "sector" ? h(
        "div",
        { className: "lkb-chipRow" },
        h("span", { className: "lkb-chipLabel" }, "板块"),
        h("button", { className: "lkb-chip", "data-active": sectorType === "industry" ? "true" : "false", onClick: () => {
          setSectorType("industry");
          setSectorPage(1);
        } }, "行业"),
        h("button", { className: "lkb-chip", "data-active": sectorType === "concept" ? "true" : "false", onClick: () => {
          setSectorType("concept");
          setSectorPage(1);
        } }, "概念"),
        h("span", { className: "lkb-chipLabel", style: { marginLeft: 8 } }, "排序"),
        h("button", { className: "lkb-chip", "data-active": sectorSort === "f3" ? "true" : "false", onClick: () => {
          setSectorSort("f3");
          setSectorPage(1);
        } }, "涨幅"),
        h("button", { className: "lkb-chip", "data-active": sectorSort === "f62" ? "true" : "false", onClick: () => {
          setSectorSort("f62");
          setSectorPage(1);
        } }, "主力净流入"),
        h("button", { className: "lkb-chip", title: "切换正排/倒排", onClick: () => setSectorOrder((o) => o === "desc" ? "asc" : "desc") }, sectorOrder === "desc" ? "↓ 倒排" : "↑ 正排")
      ) : null,
      mode === "longhu" ? h(
        "div",
        { className: "lkb-chipRow" },
        h("span", { className: "lkb-chipLabel" }, "查日期"),
        h("input", {
          type: "date",
          className: "lkb-input",
          style: { width: 138, padding: "3px 6px", fontSize: 11 },
          value: lhQuery,
          max: todayDateStr(),
          title: "选择要查看的龙虎榜日期（留空 = 最近已发布）",
          onChange: (e) => setLhQuery(e.target.value)
        }),
        lhQuery === "" ? null : h("button", { className: "lkb-chip", onClick: () => setLhQuery("") }, "回到最近"),
        lhDate === "" ? null : h("span", { className: "lkb-chipLabel", style: { marginLeft: 4 } }, `显示 ${lhDate}`)
      ) : null,
      mode === "longhu" && lhDate !== "" ? h(
        "div",
        { className: "lkb-banner" },
        "📅 龙虎榜数据日期 ",
        h("b", null, lhDate),
        // 请求的那天可能还没出榜（要盘后晚间才发布），服务端会往前找最近的
        // 已发布交易日 —— 这时必须说明"你要的那天没有，下面是 X 日"，否则
        // 用户会以为这就是他要的那天。
        lhQuery !== "" && lhQuery !== lhDate ? `（${lhQuery} 尚未发布，已回溯到最近交易日）` : "",
        " · 上榜 ",
        h("b", null, lhTotal),
        " 只（收盘后晚间更新）"
      ) : null,
      loading ? h(
        "div",
        { className: "lkb-status" },
        h("span", { className: "lkb-spinner" }),
        h("span", null, RANK_CHOICES[rankKey].label + " 请求中，请稍候…")
      ) : null,
      loading ? h("div", { className: "lkb-loadbar" }) : null,
      error === "" ? null : h("div", { className: "lkb-error" }, error)
    ),
    mode === "stocks" ? h(
      "table",
      null,
      h(
        "thead",
        null,
        h(
          "tr",
          null,
          h("th", { style: { width: 34, textAlign: "left" } }, "#"),
          h("th", null, "名称"),
          h("th", null, "现价"),
          h("th", { style: { cursor: "pointer", userSelect: "none" }, onClick: () => sortBy("changepercent"), title: "点击切换正排/倒排" }, "涨跌幅" + sortArrow("changepercent")),
          h("th", null, "涨跌额"),
          h("th", { style: { cursor: "pointer", userSelect: "none" }, onClick: () => sortBy("amount"), title: "点击切换正排/倒排" }, "成交额" + sortArrow("amount")),
          h("th", { style: { cursor: "pointer", userSelect: "none" }, onClick: () => sortBy("netflow"), title: "点击切换正排/倒排" }, "主力净流入" + sortArrow("netflow")),
          h("th", { style: { cursor: "pointer", userSelect: "none" }, onClick: () => sortBy("turnoverratio"), title: "点击切换正排/倒排" }, "换手" + sortArrow("turnoverratio")),
          h("th", null, "市盈率"),
          h("th", null, "")
        )
      ),
      h(
        "tbody",
        null,
        rows.map(
          (r, i) => h(
            "tr",
            { key: r.symbol, style: { animationDelay: Math.min(i * 12, 240) + "ms" }, onClick: (e) => openOnRow(e, onOpen, r.code, r.name) },
            h("td", null, h("span", { className: "lkb-rankNum", "data-medal": i < 3 ? String(i + 1) : void 0 }, String((page - 1) * pageSize + i + 1))),
            h("td", null, h("span", { className: "lkb-name" }, r.name), h("span", { className: "lkb-code" }, r.code)),
            h("td", null, fmt(r.price)),
            h("td", null, h("span", { className: "lkb-pct " + trend(r.changePct) }, fmtPct(r.changePct))),
            h("td", { className: trend(r.change) }, fmtSign(r.change)),
            h("td", null, fmtAmount(r.amount === null || r.amount === void 0 ? null : r.amount * 1e4)),
            h("td", { className: trend(r.netflow) }, fmtYi(r.netflow)),
            h("td", null, r.turnoverRate === null ? "—" : fmt(r.turnoverRate) + "%"),
            h("td", null, r.pe === null ? "—" : fmt(r.pe)),
            h("td", null, h(StarButton, { code: r.code, name: r.name, on: isWatched(watchSet, r.code), confirmText: `确定将 ${r.name}（${r.code}）移出自选吗？` }))
          )
        )
      )
    ) : mode === "sector" ? h(
      "table",
      null,
      h(
        "thead",
        null,
        h(
          "tr",
          null,
          h("th", null, "板块"),
          h("th", { style: { cursor: "pointer", userSelect: "none" }, onClick: () => sortSector("f3"), title: "点击切换正排/倒排" }, "涨跌幅" + sectorArrow("f3")),
          h("th", { style: { cursor: "pointer", userSelect: "none" }, onClick: () => sortSector("f62"), title: "点击切换正排/倒排" }, "主力净流入" + sectorArrow("f62")),
          h("th", null, "上涨/下跌"),
          h("th", null, "领涨股")
        )
      ),
      h(
        "tbody",
        null,
        sectorLoading ? h("tr", null, h("td", { colSpan: 5 }, "板块数据加载中…")) : sectorRows.map(
          (r, i) => h(
            "tr",
            { key: r.code, style: { animationDelay: Math.min(i * 12, 240) + "ms" } },
            h("td", null, h("span", { className: "lkb-name" }, r.name), h("span", { className: "lkb-code" }, r.code)),
            h("td", null, h("span", { className: "lkb-pct " + trend(r.changePct) }, fmtPct(r.changePct))),
            h("td", { className: trend(r.netInflow) }, fmtYi(r.netInflow)),
            h("td", null, h("span", { className: "lkb-up" }, r.upCount ?? "—"), " / ", h("span", { className: "lkb-down" }, r.downCount ?? "—")),
            h("td", null, r.leader === "" ? "—" : h("span", { className: "lkb-name" }, r.leader), r.leaderChangePct === null || r.leader === "" ? null : h("span", { className: "lkb-code" }, fmtPct(r.leaderChangePct)))
          )
        )
      )
    ) : mode === "longhu" ? h(
      "table",
      null,
      h(
        "thead",
        null,
        h(
          "tr",
          null,
          h("th", null, "名称"),
          h("th", null, "现价"),
          h("th", { style: { cursor: "pointer", userSelect: "none" }, onClick: () => sortSector("f3"), title: "点击切换正排/倒排" }, "涨跌幅" + sectorArrow("f3")),
          h("th", null, "龙虎榜净买额"),
          h("th", null, "上榜原因")
        )
      ),
      h(
        "tbody",
        null,
        lhLoading ? h("tr", null, h("td", { colSpan: 5 }, "龙虎榜加载中…")) : lhRows.map(
          (r, i) => h(
            "tr",
            { key: r.code + r.reason, style: { animationDelay: Math.min(i * 12, 240) + "ms" }, onClick: (e) => openOnRow(e, onOpen, r.code, r.name) },
            h("td", null, h("span", { className: "lkb-name" }, r.name), h("span", { className: "lkb-code" }, r.code)),
            h("td", null, fmt(r.close)),
            h("td", null, h("span", { className: "lkb-pct " + trend(r.changePct) }, fmtPct(r.changePct))),
            h("td", { className: trend(r.netAmt) }, fmtYi(r.netAmt)),
            h("td", { className: "lkb-code" }, r.reason)
          )
        )
      )
    ) : null,
    mode === "stocks" && total > 0 ? h(
      "div",
      { className: "lkb-pager", style: { flexWrap: "wrap" } },
      h("button", { className: "lkb-btnGhost", disabled: page <= 1 || loading, onClick: () => setPage(1) }, "« 首页"),
      h("button", { className: "lkb-btnGhost", disabled: page <= 1 || loading, onClick: () => setPage(page - 1) }, "‹ 上一页"),
      h("span", { className: "lkb-status", style: { alignSelf: "center" } }, `第 ${page} / ${Math.max(1, Math.ceil(total / pageSize))} 页 · 共 ${total} 只`),
      h("button", { className: "lkb-btnGhost", disabled: loading || page >= Math.ceil(total / pageSize), onClick: () => setPage(page + 1) }, "下一页 ›"),
      h("button", { className: "lkb-btnGhost", disabled: loading || page >= Math.ceil(total / pageSize), onClick: () => setPage(Math.max(1, Math.ceil(total / pageSize))) }, "末页 »"),
      h(
        "select",
        { className: "lkb-input", style: { width: 92, padding: "5px 8px", fontSize: 12 }, value: String(pageSize), onChange: (e) => {
          setPageSize(Number(e.target.value));
          setPage(1);
        } },
        h("option", { value: "30" }, "30 条/页"),
        h("option", { value: "50" }, "50 条/页"),
        h("option", { value: "100" }, "100 条/页")
      )
    ) : mode === "sector" && sectorTotal > 0 ? h(
      "div",
      { className: "lkb-pager", style: { flexWrap: "wrap" } },
      h("button", { className: "lkb-btnGhost", disabled: sectorPage <= 1 || sectorLoading, onClick: () => setSectorPage(1) }, "« 首页"),
      h("button", { className: "lkb-btnGhost", disabled: sectorPage <= 1 || sectorLoading, onClick: () => setSectorPage(sectorPage - 1) }, "‹ 上一页"),
      h("span", { className: "lkb-status", style: { alignSelf: "center" } }, `第 ${sectorPage} / ${Math.max(1, Math.ceil(sectorTotal / sectorPageSize))} 页 · 共 ${sectorTotal} 个（按 ${sectorSort === "f62" ? "主力净流入" : "涨跌幅"} 排序）`),
      h("button", { className: "lkb-btnGhost", disabled: sectorLoading || sectorPage >= Math.ceil(sectorTotal / sectorPageSize), onClick: () => setSectorPage(sectorPage + 1) }, "下一页 ›"),
      h("button", { className: "lkb-btnGhost", disabled: sectorLoading || sectorPage >= Math.ceil(sectorTotal / sectorPageSize), onClick: () => setSectorPage(Math.max(1, Math.ceil(sectorTotal / sectorPageSize))) }, "末页 »"),
      h(
        "select",
        { className: "lkb-input", style: { width: 92, padding: "5px 8px", fontSize: 12 }, value: String(sectorPageSize), onChange: (e) => {
          setSectorPageSize(Number(e.target.value));
          setSectorPage(1);
        } },
        h("option", { value: "30" }, "30 条/页"),
        h("option", { value: "50" }, "50 条/页"),
        h("option", { value: "100" }, "100 条/页")
      )
    ) : null
  );
}

// src/client/watchlist-tab.js
function downloadBlob(name, blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4e3);
}
function PositionCell({ value, placeholder, onSave }) {
  const [editing, setEditing] = useState2(false);
  const [draft, setDraft] = useState2("");
  const start = (e) => {
    e.stopPropagation();
    setDraft(value === null || value === void 0 ? "" : String(value));
    setEditing(true);
  };
  const commit = () => {
    const raw = draft.trim();
    if (raw === "") {
      setEditing(false);
      onSave(null);
      return;
    }
    const num2 = Number(raw);
    if (!Number.isFinite(num2)) {
      setEditing(false);
      return;
    }
    setEditing(false);
    onSave(num2);
  };
  if (!editing) {
    const empty = value === null || value === void 0 || value === "";
    return h(
      "span",
      { className: "lkb-posCell" + (empty ? " lkb-posEmpty" : ""), title: "点击设置", onClick: start },
      empty ? placeholder : String(value)
    );
  }
  return h("input", {
    className: "lkb-input",
    style: { width: 78, padding: "3px 6px", fontSize: 11 },
    value: draft,
    autoFocus: true,
    placeholder,
    onClick: (e) => e.stopPropagation(),
    onChange: (e) => setDraft(e.target.value),
    onKeyDown: (e) => {
      e.stopPropagation();
      if (e.key === "Enter") commit();
      else if (e.key === "Escape") setEditing(false);
    },
    onBlur: commit
  });
}
var ALERT_KIND_LABELS = { above: "价格涨到", below: "价格跌破", pctUp: "涨幅达到", pctDown: "跌幅达到" };
function alertLabel(a) {
  if (a.kind === "above") return `价格涨到 ${fmt(a.price)}`;
  if (a.kind === "below") return `价格跌破 ${fmt(a.price)}`;
  if (a.kind === "pctUp") return `涨幅达到 ${fmt(a.pct)}%`;
  return `跌幅达到 ${fmt(a.pct)}%`;
}
function notifyDesktop(title2, body) {
  try {
    if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
    new Notification(title2, { body, tag: "quantbox-alert" });
  } catch {
  }
}
function requestNotifyPermission() {
  try {
    if (typeof Notification !== "undefined" && Notification.permission === "default") {
      Promise.resolve(Notification.requestPermission()).catch(() => {
      });
    }
  } catch {
  }
}
function beep() {
  try {
    const Ctx = window.AudioContext ?? window.webkitAudioContext;
    if (Ctx === void 0) return;
    const ctx = new Ctx();
    const play = (at) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = 880;
      gain.gain.setValueAtTime(1e-3, at);
      gain.gain.exponentialRampToValueAtTime(0.18, at + 0.02);
      gain.gain.exponentialRampToValueAtTime(1e-3, at + 0.18);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(at);
      osc.stop(at + 0.2);
    };
    const t0 = ctx.currentTime;
    play(t0);
    play(t0 + 0.25);
    setTimeout(() => ctx.close().catch(() => {
    }), 900);
  } catch {
  }
}
function AlertForm({ code, name, onDone }) {
  const [kind, setKind] = useState2("above");
  const [val, setVal] = useState2("");
  const [err, setErr] = useState2("");
  const isPrice = kind === "above" || kind === "below";
  const submit = () => {
    const num2 = Number(val.trim());
    if (val.trim() === "" || !Number.isFinite(num2) || num2 <= 0) {
      setErr(isPrice ? "请输入大于 0 的目标价" : "请输入大于 0 的涨跌幅（%）");
      return;
    }
    const body = { code, name, kind };
    if (isPrice) body.price = num2;
    else body.pct = num2;
    api(API.alerts + "/add", { method: "POST", body }).then(() => {
      window.dispatchEvent(new Event("quantbox:alerts-changed"));
      onDone();
    }).catch((e) => setErr(describeError(e)));
  };
  return h(
    "div",
    { className: "lkb-alertForm" },
    h("span", { className: "lkb-name" }, name ?? code),
    h("span", { className: "lkb-code" }, code),
    h(
      "select",
      {
        className: "lkb-input",
        style: { width: 96, padding: "3px 6px", fontSize: 11 },
        value: kind,
        onClick: (e) => e.stopPropagation(),
        onChange: (e) => {
          setKind(e.target.value);
          setErr("");
        }
      },
      Object.entries(ALERT_KIND_LABELS).map(([k, label]) => h("option", { key: k, value: k }, label))
    ),
    h("input", {
      className: "lkb-input",
      style: { width: 90, padding: "3px 6px", fontSize: 11 },
      value: val,
      autoFocus: true,
      placeholder: isPrice ? "目标价" : "涨跌幅%",
      onClick: (e) => e.stopPropagation(),
      onChange: (e) => {
        setVal(e.target.value);
        setErr("");
      },
      onKeyDown: (e) => {
        e.stopPropagation();
        if (e.key === "Enter") submit();
      }
    }),
    h("button", { className: "lkb-btnGhost", onClick: submit }, "确定"),
    h("button", { className: "lkb-btnGhost", onClick: onDone }, "取消"),
    err === "" ? null : h("span", { className: "lkb-status" }, err)
  );
}
function AlertWatcher({ push }) {
  const alertsRef = useRef2([]);
  const notify = push ?? pushToast;
  const load = useCallback2(() => {
    api(API.alerts).then((d) => {
      alertsRef.current = d.alerts ?? [];
    }).catch(() => {
    });
  }, []);
  useEffect2(() => {
    load();
    window.addEventListener("quantbox:alerts-changed", load);
    return () => window.removeEventListener("quantbox:alerts-changed", load);
  }, [load]);
  useTradingInterval(
    () => {
      const list = alertsRef.current;
      if (list.length === 0) return;
      const codes = Array.from(new Set(list.map((a) => a.code)));
      const chunks = [];
      for (let i = 0; i < codes.length; i += 50) chunks.push(codes.slice(i, i + 50).join(","));
      Promise.all(chunks.map((c) => api(API.quote + `?codes=${c}`))).then((parts) => {
        const byCode = new Map(parts.flatMap((p) => p.quotes ?? []).map((q) => [q.code, q]));
        const fired = [];
        for (const a of list) {
          const qt = byCode.get(a.code);
          if (qt === void 0) continue;
          const px = qt.price;
          const pct2 = qt.changePct;
          const hit = a.kind === "above" ? px !== null && px !== void 0 && px >= a.price : a.kind === "below" ? px !== null && px !== void 0 && px <= a.price : a.kind === "pctUp" ? pct2 !== null && pct2 !== void 0 && pct2 >= a.pct : pct2 !== null && pct2 !== void 0 && pct2 <= -a.pct;
          if (hit) fired.push({ alert: a, quote: qt });
        }
        if (fired.length === 0) return;
        for (const { alert, quote } of fired) {
          api(API.alerts + "/remove", { method: "POST", body: { id: alert.id } }).catch(() => {
          });
          notify(`🔔 ${alertLabel(alert)} —— ${alert.name}(${alert.code}) 现价 ${fmt(quote.price)} / ${fmtPct(quote.changePct)}`);
          notifyDesktop(`价格预警：${alert.name}`, `${alertLabel(alert)} · 现价 ${fmt(quote.price)}`);
        }
        beep();
        alertsRef.current = alertsRef.current.filter((a) => !fired.some((f) => f.alert.id === a.id));
        window.dispatchEvent(new Event("quantbox:alerts-changed"));
      }).catch(() => {
      });
    },
    15e3,
    []
  );
  return null;
}
function mountAlertWatcher() {
  let root;
  let container;
  let unsubscribe = null;
  let toasts = [];
  const render = () => root?.render(h(ToastStack, { toasts, onDismiss: (id) => {
    toasts = toasts.filter((t) => t.id !== id);
    render();
  } }));
  container = document.createElement("div");
  container.dataset.dshLeekboxAlerts = "";
  container.dataset.dshPlugin = "quantbox";
  document.body.appendChild(container);
  root = (0, import_client.createRoot)(container);
  unsubscribe = onToast((toast) => {
    toasts = [...toasts.slice(-3), toast];
    render();
    setTimeout(() => {
      toasts = toasts.filter((t) => t.id !== toast.id);
      render();
    }, 1e4);
  });
  root.render(h(AlertWatcher, { push: pushToast }));
  return {
    dispose() {
      unsubscribe?.();
      unsubscribe = null;
      root?.unmount();
      root = void 0;
      container?.remove();
      container = void 0;
    }
  };
}
function WatchlistTab({ onOpen, bump }) {
  const [items, setItems] = useState2([]);
  const [quotes, setQuotes] = useState2([]);
  const [group, setGroup] = useState2("全部");
  const [error, setError] = useState2("");
  const [ioMsg, setIoMsg] = useState2("");
  const [alerts, setAlerts] = useState2([]);
  const [alertForm, setAlertForm] = useState2(null);
  const fileRef = useRef2(null);
  const importMode = useRef2("merge");
  const load = useCallback2(() => {
    api(API.watchlist).then(async (data) => {
      const list = data.watchlist ?? [];
      setItems(list);
      if (list.length === 0) return;
      const codes = list.map((e) => e.code);
      const chunks = [];
      for (let i = 0; i < codes.length; i += 50) chunks.push(codes.slice(i, i + 50).join(","));
      const parts = await Promise.all(chunks.map((c) => api(API.quote + `?codes=${c}`)));
      setQuotes(parts.flatMap((q) => q.quotes ?? []));
      setError("");
    }).catch((e) => setError(describeError(e)));
  }, []);
  useEffect2(() => {
    load();
  }, [load, bump]);
  useTradingInterval(load, 15e3);
  useEffect2(() => {
    if (ioMsg === "") return;
    const timer = setTimeout(() => setIoMsg(""), 8e3);
    return () => clearTimeout(timer);
  }, [ioMsg]);
  const loadAlerts = useCallback2(() => {
    api(API.alerts).then((d) => setAlerts(d.alerts ?? [])).catch(() => {
    });
  }, []);
  useEffect2(() => {
    loadAlerts();
    window.addEventListener("quantbox:alerts-changed", loadAlerts);
    return () => window.removeEventListener("quantbox:alerts-changed", loadAlerts);
  }, [loadAlerts]);
  const removeAlert = (id) => {
    api(API.alerts + "/remove", { method: "POST", body: { id } }).then(() => window.dispatchEvent(new Event("quantbox:alerts-changed"))).catch(notifyFailure("删除预警"));
  };
  const dateStamp = () => {
    const d = /* @__PURE__ */ new Date();
    return `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
  };
  const doExport = (format) => {
    fetch(`${API.watchlist}/export?format=${format}`).then((r) => r.ok ? r.blob() : Promise.reject(new Error(`HTTP ${r.status}`))).then((blob) => {
      downloadBlob(`quantbox-watchlist-${dateStamp()}.${format}`, blob);
      setIoMsg(`已导出 ${items.length} 只（${format.toUpperCase()}）`);
    }).catch((e) => setIoMsg(`导出失败：${describeError(e)}`));
  };
  const pickFile = (mode) => {
    const proceed = mode === "replace" && items.length > 0 ? lkbConfirm(`覆盖导入将清空现有 ${items.length} 只自选股，改用文件中的列表。确定继续吗？`) : Promise.resolve(true);
    proceed.then((ok) => {
      if (!ok) return;
      importMode.current = mode;
      fileRef.current?.click();
    });
  };
  const onImportFile = (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      api(`${API.watchlist}/import`, {
        method: "POST",
        body: { content: String(reader.result ?? ""), mode: importMode.current }
      }).then((d) => {
        const bad = (d.invalid ?? []).length;
        const base = d.mode === "replace" ? `覆盖导入完成：${d.replaced ?? 0} 只` : `导入完成：新增 ${d.added ?? 0}，跳过重复 ${d.skipped ?? 0}`;
        setIoMsg(bad > 0 ? `${base}，无效 ${bad}` : base);
        load();
      }).catch((err) => setIoMsg(`导入失败：${err.message}`));
    };
    reader.onerror = () => setIoMsg("导入失败：文件读取失败");
    reader.readAsText(file, "utf8");
  };
  const groups = ["全部", ...Array.from(new Set(items.map((e) => e.group || "默认")))];
  const shown = group === "全部" ? items : items.filter((e) => (e.group || "默认") === group);
  const byCode = new Map(quotes.map((q) => [q.code, q]));
  const savePosition = (it, patch) => {
    api(API.watchlist + "/add", { method: "POST", body: { code: it.code, ...patch } }).then((d) => {
      const entry = (d.watchlist ?? []).find((e) => e.code === it.code);
      setItems((prev) => prev.map((x) => x.code === it.code ? { ...x, qty: entry?.qty, cost: entry?.cost } : x));
    }).catch((e) => setIoMsg(describeError(e)));
  };
  const posRows = shown.filter((it) => Number(it.qty) > 0 && Number(it.cost) > 0);
  let posSummary = null;
  if (posRows.length > 0) {
    let mv = 0;
    let costSum = 0;
    for (const it of posRows) {
      const px = byCode.get(it.code)?.price;
      if (px === null || px === void 0 || !Number.isFinite(px)) continue;
      mv += px * Number(it.qty);
      costSum += Number(it.cost) * Number(it.qty);
    }
    const plSum = mv - costSum;
    const pctSum = costSum > 0 ? plSum / costSum * 100 : null;
    posSummary = h(
      "div",
      { className: "lkb-posSummary" },
      h("span", { className: "lkb-posTag" }, `持仓 ${posRows.length} 只`),
      h("span", null, "市值 ", h("b", null, fmtAmount(mv))),
      h("span", null, "成本 ", h("b", null, fmtAmount(costSum))),
      h("span", null, "浮动盈亏 ", h("b", { className: trend(plSum) }, fmtSign(plSum))),
      pctSum !== null ? h("span", null, "收益率 ", h("b", { className: trend(pctSum) }, fmtPct(pctSum))) : null
    );
  }
  const alertsCard = alerts.length === 0 && alertForm === null ? null : h(
    "div",
    { className: "lkb-alertCard" },
    h(
      "div",
      { className: "lkb-alertHead" },
      h("span", { className: "lkb-alertTitle" }, "🔔 价格预警"),
      h("span", { className: "lkb-code" }, `交易时段自动盯盘 · 触发后弹窗提醒并移除 · ${alerts.length} 条`)
    ),
    alertForm === null ? null : h(AlertForm, { code: alertForm.code, name: alertForm.name, onDone: () => setAlertForm(null) }),
    alerts.length === 0 ? h("div", { className: "lkb-alertEmpty" }, "暂无预警。点击表格行内 🔔 为自选股设置目标价或涨跌幅提醒。") : h(
      "div",
      { className: "lkb-alertList" },
      alerts.map(
        (a) => h(
          "div",
          { key: a.id, className: "lkb-alertItem" },
          h("span", { className: "lkb-name" }, a.name),
          h("span", { className: "lkb-code" }, a.code),
          h("span", { className: "lkb-alertCond" }, alertLabel(a)),
          h("button", { className: "lkb-star", title: "删除该预警", onClick: () => removeAlert(a.id) }, "✕")
        )
      )
    )
  );
  const ioRow = h(
    "div",
    { className: "lkb-chipRow", style: { justifyContent: "space-between", alignItems: "center" } },
    h(
      "div",
      { style: { display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" } },
      h("button", { className: "lkb-chip", title: "从 JSON / CSV / TXT 导入，与现有自选合并（跳过重复）", onClick: () => pickFile("merge") }, "📥 导入"),
      h("button", { className: "lkb-chip", title: "用文件中的列表替换现有自选（会先确认）", onClick: () => pickFile("replace") }, "覆盖导入"),
      h("button", { className: "lkb-chip", title: "导出为 JSON 备份（含分组，可再次导入）", onClick: () => doExport("json") }, "导出 JSON"),
      h("button", { className: "lkb-chip", title: "导出为 CSV（Excel / WPS 可直接打开）", onClick: () => doExport("csv") }, "导出 CSV")
    ),
    ioMsg === "" ? null : h("span", { className: "lkb-status" }, ioMsg)
  );
  const fileInput = h("input", {
    ref: fileRef,
    type: "file",
    accept: ".json,.csv,.txt,application/json,text/csv,text/plain",
    style: { display: "none" },
    onChange: onImportFile
  });
  if (error !== "") return h("div", { className: "lkb-error" }, error);
  if (items.length === 0)
    return h(
      "div",
      null,
      ioRow,
      fileInput,
      // 预警独立于自选存储:自选清空后残留的预警仍会触发,这里也要可见可删。
      alertsCard,
      h("div", { className: "lkb-empty" }, "自选股为空。去「行情」搜索或从榜单点击 ☆ 添加，也可以直接点击「导入」从文件恢复。")
    );
  return h(
    "div",
    null,
    ioRow,
    fileInput,
    h(
      "div",
      { className: "lkb-chipRow" },
      groups.map((g) => h("button", { key: g, className: "lkb-chip", "data-active": group === g ? "true" : "false", onClick: () => setGroup(g) }, g, h("span", { className: "lkb-code", style: { marginLeft: 4 } }, g === "全部" ? items.length : items.filter((e) => (e.group || "默认") === g).length)))
    ),
    posSummary,
    alertsCard,
    h(
      "table",
      null,
      h(
        "thead",
        null,
        h(
          "tr",
          null,
          h("th", null, "名称"),
          h("th", null, "现价"),
          h("th", null, "涨跌幅"),
          h("th", { title: "点击单元格设置持仓数量（股）" }, "持仓"),
          h("th", { title: "点击单元格设置成本价" }, "成本"),
          h("th", { title: "浮动盈亏（按现价与成本实时计算）" }, "盈亏"),
          h("th", null, "今开"),
          h("th", null, "最高/最低"),
          h("th", null, "成交额"),
          h("th", null, "换手"),
          h("th", null, "")
        )
      ),
      h(
        "tbody",
        null,
        shown.map((it) => {
          const q = byCode.get(it.code);
          const hasPos = Number(it.qty) > 0 && Number(it.cost) > 0;
          const px = q?.price;
          const pl = hasPos && px !== null && px !== void 0 && Number.isFinite(px) ? (px - Number(it.cost)) * Number(it.qty) : null;
          const plPct = hasPos && pl !== null ? pl / (Number(it.cost) * Number(it.qty)) * 100 : null;
          return h(
            "tr",
            { key: it.code, onClick: (e) => openOnRow(e, onOpen, it.code, it.name) },
            h("td", null, h("span", { className: "lkb-name" }, q?.name || it.name), h("span", { className: "lkb-code" }, it.code)),
            h("td", { className: trend(q?.change) }, fmt(q?.price)),
            h("td", { className: trend(q?.change) }, fmtPct(q?.changePct)),
            h(
              "td",
              { onClick: (e) => e.stopPropagation() },
              h(PositionCell, { value: it.qty, placeholder: "+股数", onSave: (v) => savePosition(it, { qty: v }) })
            ),
            h(
              "td",
              { onClick: (e) => e.stopPropagation() },
              h(PositionCell, { value: it.cost, placeholder: "+成本", onSave: (v) => savePosition(it, { cost: v }) })
            ),
            h(
              "td",
              { className: trend(pl) },
              pl === null ? "—" : h("span", null, fmtSign(pl), " ", h("span", { className: "lkb-code" }, fmtPct(plPct)))
            ),
            h("td", null, fmt(q?.open)),
            h("td", null, fmt(q?.high), " / ", fmt(q?.low)),
            h("td", null, q?.amount === null || q?.amount === void 0 ? "—" : fmtAmount((q.amount ?? 0) * 1e4)),
            h("td", null, q?.turnoverRate === null || q?.turnoverRate === void 0 ? "—" : fmt(q?.turnoverRate) + "%"),
            h(
              "td",
              null,
              h(
                "select",
                {
                  className: "lkb-input",
                  style: { width: 76, padding: "3px 6px", fontSize: 11 },
                  value: it.group || "默认",
                  // Stop the click here so the row's open-detail handler never sees it.
                  onClick: (e) => e.stopPropagation(),
                  onChange: (e) => {
                    const g = e.target.value;
                    api(API.watchlist + "/add", { method: "POST", body: { code: it.code, group: g } }).then(() => {
                      setItems((prev) => prev.map((x) => x.code === it.code ? { ...x, group: g } : x));
                    }).catch(notifyFailure("修改分组"));
                  }
                },
                ["默认", "短线", "长线", "观察"].map((g) => h("option", { key: g, value: g }, g))
              ),
              h("button", {
                className: "lkb-star",
                title: "设置价格预警",
                onClick: (e) => {
                  e.stopPropagation();
                  requestNotifyPermission();
                  setAlertForm({ code: it.code, name: q?.name || it.name });
                }
              }, "🔔"),
              h(StarButton, { code: it.code, name: it.name, on: true, confirmText: `确定将 ${it.name}（${it.code}）移出自选吗？` })
            )
          );
        })
      )
    )
  );
}

// src/client/news-tab.js
var NEWS_SOURCES = [
  { key: "all", label: "全部" },
  { key: "sina", label: "新浪" },
  { key: "em", label: "东财" },
  { key: "jin10", label: "金十" }
];
var NEWS_SOURCE_LABEL = { sina: "新浪", em: "东财", jin10: "金十" };
var newsTextKey = (s) => String(s ?? "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
function NewsTab({ onOpen }) {
  const [items, setItems] = useState2([]);
  const [page, setPage] = useState2(1);
  const [hasMore, setHasMore] = useState2(false);
  const [loading, setLoading] = useState2(false);
  const [src, setSrc] = useState2("all");
  const [error, setError] = useState2("");
  const newsLoadSeq = useRef2(0);
  const pageRef = useRef2(1);
  const loadThrough = useCallback2(async (lastPage, source) => {
    const seq = ++newsLoadSeq.current;
    setLoading(true);
    try {
      const collected = [];
      const seenId = /* @__PURE__ */ new Set();
      const seenText = /* @__PURE__ */ new Set();
      let totalPage = 1;
      for (let p = 1; p <= lastPage; p++) {
        const data = await api(API.news + `?source=${source}&page=${p}&size=30`);
        if (seq !== newsLoadSeq.current) return;
        for (const n of data.items ?? []) {
          const tk = newsTextKey(n.text);
          if (seenId.has(n.id) || seenText.has(tk)) continue;
          seenId.add(n.id);
          seenText.add(tk);
          collected.push(n);
        }
        totalPage = data.totalPage ?? 1;
      }
      if (seq !== newsLoadSeq.current) return;
      setItems(collected);
      setHasMore(lastPage < totalPage);
      setError("");
    } catch (e) {
      if (seq !== newsLoadSeq.current) return;
      setError(describeError(e));
    } finally {
      if (seq === newsLoadSeq.current) setLoading(false);
    }
  }, []);
  const load = useCallback2((p, append, source) => {
    const seq = ++newsLoadSeq.current;
    setLoading(true);
    api(API.news + `?source=${source}&page=${p}&size=30`).then((data) => {
      if (seq !== newsLoadSeq.current) return;
      const incoming = data.items ?? [];
      setItems((prev) => {
        if (!append) return incoming;
        const seenId = new Set(prev.map((n) => n.id));
        const seenText = new Set(prev.map((n) => newsTextKey(n.text)));
        return [
          ...prev,
          ...incoming.filter((n) => !seenId.has(n.id) && !seenText.has(newsTextKey(n.text)))
        ];
      });
      setHasMore(p < (data.totalPage ?? 1));
      setError("");
    }).catch((e) => {
      if (seq !== newsLoadSeq.current) return;
      setError(describeError(e));
    }).finally(() => {
      if (seq !== newsLoadSeq.current) return;
      setLoading(false);
    });
  }, []);
  useEffect2(() => {
    pageRef.current = 1;
    setPage(1);
    load(1, false, src);
  }, [load, src]);
  useInterval(() => loadThrough(pageRef.current, src), 6e4);
  const more = () => {
    if (loading) return;
    const next = page + 1;
    pageRef.current = next;
    setPage(next);
    load(next, true, src);
  };
  return h(
    "div",
    null,
    h(
      "div",
      { className: "lkb-chipRow" },
      NEWS_SOURCES.map(
        (c) => h(
          "button",
          { key: c.key, className: "lkb-chip", "data-active": src === c.key ? "true" : "false", onClick: () => setSrc(c.key) },
          c.label
        )
      )
    ),
    h("div", { className: "lkb-status" }, "7×24 财经快讯（新浪 · 东财 · 金十） · 每 60 秒自动刷新 · 红色为重要资讯"),
    error === "" ? null : h("div", { className: "lkb-error" }, error),
    items.map(
      (n) => h(
        "div",
        { className: "lkb-newsItem" + (n.important ? " lkb-newsImportant" : ""), key: n.id },
        h(
          "div",
          { className: "lkb-newsMeta" },
          h("span", null, n.time),
          h("span", { className: "lkb-srcBadge" }, NEWS_SOURCE_LABEL[n.source] ?? n.source ?? ""),
          n.important ? h("span", { className: "lkb-newsFlag" }, "重要") : null,
          (n.tags ?? []).map((t) => h("span", { className: "lkb-newsTag", key: t }, t))
        ),
        h("div", { className: "lkb-newsText" }, n.text),
        (n.stocks ?? []).length > 0 ? h(
          "div",
          { className: "lkb-newsStocks" },
          (n.stocks ?? []).map(
            (s) => h(
              "button",
              { key: s.code, className: "lkb-newsStock", type: "button", onClick: () => onOpen(s.code, s.name) },
              h("span", { className: "lkb-newsStockName" }, s.name),
              h("span", { className: "lkb-newsStockCode" }, s.code),
              h(
                "svg",
                {
                  className: "lkb-newsStockArrow",
                  viewBox: "0 0 24 24",
                  fill: "none",
                  stroke: "currentColor",
                  strokeWidth: 2,
                  strokeLinecap: "round",
                  strokeLinejoin: "round",
                  focusable: "false"
                },
                h("path", { d: "M7 17 17 7" }),
                h("path", { d: "M8 7h9v9" })
              )
            )
          )
        ) : null
      )
    ),
    loading && items.length === 0 ? h("div", { className: "lkb-empty" }, "加载中…") : null,
    hasMore ? h("div", { className: "lkb-pager" }, h("button", { className: "lkb-btnGhost", onClick: more, disabled: loading }, loading ? "加载中…" : "加载更多")) : null
  );
}

// src/client/analysis-tab.js
var SEARCH_DEBOUNCE_MS = 350;
var CACHE_PREFIX = "quantbox-analysis:";
var CACHE_MAX = 20;
var CACHE_TTL_MS = 30 * 24 * 60 * 60 * 1e3;
function readCache(code) {
  try {
    const raw = window.localStorage.getItem(CACHE_PREFIX + code);
    if (raw === null) return null;
    const v = JSON.parse(raw);
    if (!v) return null;
    const turns = Array.isArray(v.turns) ? v.turns.filter((t) => t && typeof t.text === "string" && t.text !== "").map((t) => ({ role: t.role === "user" ? "user" : "assistant", text: t.text })) : [];
    if (turns.length === 0) return null;
    return {
      turns,
      name: typeof v.name === "string" ? v.name : code,
      model: typeof v.model === "string" ? v.model : "",
      at: Number.isFinite(v.at) ? v.at : 0,
      price: Number.isFinite(v.price) ? v.price : null,
      changePct: Number.isFinite(v.changePct) ? v.changePct : null,
      data: v.data !== null && typeof v.data === "object" ? v.data : null,
      klineWindow: Number.isFinite(v.klineWindow) ? v.klineWindow : null
    };
  } catch {
    return null;
  }
}
function writeCache(code, value) {
  try {
    window.localStorage.setItem(CACHE_PREFIX + code, JSON.stringify(value));
    pruneCache(code);
  } catch {
  }
}
function pruneCache(keepCode) {
  const entries = [];
  for (let i = 0; i < window.localStorage.length; i++) {
    const k = window.localStorage.key(i);
    if (k === null || !k.startsWith(CACHE_PREFIX)) continue;
    let at = 0;
    try {
      at = Number(JSON.parse(window.localStorage.getItem(k) ?? "{}")?.at) || 0;
    } catch {
      at = 0;
    }
    entries.push({ key: k, code: k.slice(CACHE_PREFIX.length), at });
  }
  const now = Date.now();
  for (const e of entries) {
    if (e.code !== keepCode && now - e.at > CACHE_TTL_MS) {
      try {
        window.localStorage.removeItem(e.key);
      } catch {
      }
    }
  }
  const live = entries.filter((e) => e.code === keepCode || now - e.at <= CACHE_TTL_MS);
  if (live.length <= CACHE_MAX) return;
  live.filter((e) => e.code !== keepCode).sort((a, b) => a.at - b.at).slice(0, live.length - CACHE_MAX).forEach((e) => {
    try {
      window.localStorage.removeItem(e.key);
    } catch {
    }
  });
}
function agoText(at) {
  if (!Number.isFinite(at) || at <= 0) return "";
  const d = Date.now() - at;
  if (d < 6e4) return "刚刚";
  if (d < 36e5) return `${Math.floor(d / 6e4)} 分钟前`;
  if (d < 864e5) return `${Math.floor(d / 36e5)} 小时前`;
  return `${Math.floor(d / 864e5)} 天前`;
}
function stampText(at) {
  const d = new Date(Number.isFinite(at) && at > 0 ? at : Date.now());
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
var KLINE_WINDOWS = [
  { key: 60, label: "3 月" },
  { key: 120, label: "半年" },
  { key: 250, label: "1 年" }
];
var QUESTION_MAX = 1e3;
function AnalysisTab({ onOpen, configured, onOpenSettings }) {
  const [kw, setKw] = useState2("");
  const [hits, setHits] = useState2([]);
  const [searching, setSearching] = useState2(false);
  const [searchOpen, setSearchOpen] = useState2(false);
  const [picked, setPicked] = useState2(null);
  const [analyzing, setAnalyzing] = useState2(false);
  const [turns, setTurns] = useState2([]);
  const [anMeta, setAnMeta] = useState2(null);
  const [stage, setStage] = useState2("");
  const [error, setError] = useState2("");
  const [copied, setCopied] = useState2(false);
  const [klineWindow, setKlineWindow] = useState2(60);
  const [draft, setDraft] = useState2("");
  const searchSeq = useRef2(0);
  const boxRef = useRef2(null);
  const aborterRef = useRef2(null);
  const runningRef = useRef2(false);
  const runSeqRef = useRef2(0);
  const abortedRef = useRef2(false);
  const askRef = useRef2(null);
  const turnsRef = useRef2([]);
  turnsRef.current = turns;
  useEffect2(() => {
    const onDoc = (e) => {
      if (boxRef.current !== null && !boxRef.current.contains(e.target)) setSearchOpen(false);
    };
    document.addEventListener("pointerdown", onDoc);
    return () => document.removeEventListener("pointerdown", onDoc);
  }, []);
  useEffect2(
    () => () => {
      abortedRef.current = true;
      runSeqRef.current++;
      if (aborterRef.current !== null) {
        try {
          aborterRef.current.abort();
        } catch {
        }
        aborterRef.current = null;
      }
    },
    []
  );
  useEffect2(() => {
    const q = kw.trim();
    if (q === "") {
      setHits([]);
      setSearching(false);
      setSearchOpen(false);
      return;
    }
    const seq = ++searchSeq.current;
    setSearching(true);
    const timer = setTimeout(() => {
      api(API.search + `?kw=${encodeURIComponent(q)}&count=8`).then((d) => {
        if (seq !== searchSeq.current) return;
        setHits((d?.hits ?? []).filter((s) => /^(sh|sz|bj)\d{6}$/.test(normCode(s.code))));
        setSearchOpen(true);
      }).catch(() => {
        if (seq !== searchSeq.current) return;
        setHits([]);
      }).finally(() => {
        if (seq === searchSeq.current) setSearching(false);
      });
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [kw]);
  const pick = (s) => {
    const code = normCode(s.code);
    setPicked({ code, name: s.name, price: s.price, changePct: s.changePct });
    setKw(`${s.name} ${s.code}`);
    setSearchOpen(false);
    setError("");
    setDraft("");
    const cached = readCache(code);
    if (cached !== null) {
      setTurns(cached.turns);
      setAnMeta({
        name: cached.name,
        model: cached.model,
        at: cached.at,
        cached: true,
        data: cached.data,
        klineWindow: cached.klineWindow
      });
      if (KLINE_WINDOWS.some((w) => w.key === cached.klineWindow)) setKlineWindow(cached.klineWindow);
    } else {
      setTurns([]);
      setAnMeta(null);
    }
  };
  const streamInto = useCallback2(async (aborter, target, seq, question = "") => {
    const stale = () => seq !== void 0 && seq !== runSeqRef.current;
    const isFollowup = question !== "";
    setAnalyzing(true);
    setError("");
    setStage("");
    setTurns((prev) => isFollowup ? [...prev, { role: "user", text: question }, { role: "assistant", text: "" }] : [{ role: "assistant", text: "" }]);
    if (!isFollowup) setAnMeta(null);
    let acc = "";
    let meta = null;
    let sawDelta = false;
    const appendDelta = (text) => {
      setTurns((prev) => {
        if (prev.length === 0) return prev;
        const next = prev.slice();
        const lastIdx = next.length - 1;
        const last = next[lastIdx];
        if (last.role !== "assistant") return prev;
        next[lastIdx] = { role: "assistant", text: last.text + text };
        return next;
      });
    };
    try {
      const history = isFollowup ? turnsRef.current.filter((t) => t.text !== "").map((t) => ({ role: t.role, content: t.text })) : [];
      const payload = { code: target.code, name: target.name, klineWindow };
      if (isFollowup) {
        payload.question = question;
        payload.turns = history;
      }
      const response = await fetch(API.analysisStream, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(payload),
        signal: aborter.signal
      });
      if (!response.ok || response.body === null) {
        let msg = `服务返回异常（HTTP ${response.status}）`;
        try {
          const j = await response.json();
          if (typeof j?.error === "string") msg = j.error;
        } catch {
        }
        throw new Error(msg);
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      let eventName = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, idx);
          buf = buf.slice(idx + 1);
          const t = line.endsWith("\r") ? line.slice(0, -1) : line;
          if (t === "") {
            eventName = "";
            continue;
          }
          if (t.startsWith("event:")) {
            eventName = t.slice(6).trim();
            continue;
          }
          if (t.startsWith("data:")) {
            const payloadJson = t.slice(5).trim();
            let json = null;
            try {
              json = JSON.parse(payloadJson);
            } catch {
            }
            if (json === null) continue;
            if (eventName === "stage") {
              if (json.stage === "data" && !stale()) setStage("正在获取行情与资金数据…");
            } else if (eventName === "meta") {
              meta = { name: json.name, model: json.model };
              if (!stale()) {
                setStage("");
                setAnMeta((prev) => ({
                  name: json.name,
                  model: json.model,
                  at: Date.now(),
                  cached: false,
                  data: json.data !== null && typeof json.data === "object" ? json.data : null,
                  klineWindow: Number.isFinite(json.klineWindow) ? json.klineWindow : klineWindow
                }));
              }
            } else if (eventName === "delta") {
              const text = typeof json.text === "string" ? json.text : "";
              if (text === "") continue;
              if (stale()) continue;
              if (!sawDelta) {
                sawDelta = true;
                setStage("");
              }
              acc += text;
              appendDelta(text);
            } else if (eventName === "error") throw new Error(typeof json.error === "string" ? json.error : "分析失败，请稍后重试");
          }
        }
      }
      if (acc !== "" && !stale()) {
        const at = Date.now();
        const finalTurns = isFollowup ? [...turnsRef.current.filter((t) => t.text !== ""), { role: "user", text: question }, { role: "assistant", text: acc }] : [{ role: "assistant", text: acc }];
        writeCache(target.code, {
          turns: finalTurns,
          name: meta?.name ?? target.name,
          model: meta?.model ?? "",
          at,
          price: Number.isFinite(target.price) ? target.price : null,
          changePct: Number.isFinite(target.changePct) ? target.changePct : null,
          data: meta?.data ?? null,
          klineWindow
        });
        setStage("");
        setAnMeta((prev) => ({
          name: meta?.name ?? target.name,
          model: meta?.model ?? "",
          at,
          cached: false,
          data: prev?.data ?? null,
          klineWindow: prev?.klineWindow ?? klineWindow
        }));
      }
    } catch (e) {
      if (abortedRef.current || stale() || e?.name === "AbortError") {
        if (isFollowup && !stale()) setTurns((prev) => prev.length > 0 && prev[prev.length - 1].role === "assistant" && prev[prev.length - 1].text === "" ? prev.slice(0, -1) : prev);
        return;
      }
      setError(describeError(e));
      if (isFollowup) setTurns((prev) => prev.length > 0 && prev[prev.length - 1].role === "assistant" && prev[prev.length - 1].text === "" ? prev.slice(0, -1) : prev);
    } finally {
      if (aborterRef.current === aborter) aborterRef.current = null;
      if (!abortedRef.current && !stale()) setAnalyzing(false);
    }
  }, []);
  const run = useCallback2(async () => {
    if (picked === null || analyzing || runningRef.current) return;
    runningRef.current = true;
    const seq = ++runSeqRef.current;
    try {
      if (turns.length > 0 && !await lkbConfirm("重新生成会清空当前分析与追问记录，确定继续？")) return;
      if (aborterRef.current !== null) {
        try {
          aborterRef.current.abort();
        } catch {
        }
      }
      abortedRef.current = false;
      const aborter = new AbortController();
      aborterRef.current = aborter;
      await streamInto(aborter, picked, seq, "");
    } catch (e) {
      if (seq === runSeqRef.current) setError(describeError(e));
    } finally {
      if (seq === runSeqRef.current) runningRef.current = false;
    }
  }, [picked, analyzing, turns, streamInto]);
  const ask = useCallback2(async () => {
    const q = draft.trim();
    if (q === "" || picked === null || analyzing || runningRef.current) return;
    runningRef.current = true;
    const seq = ++runSeqRef.current;
    try {
      if (aborterRef.current !== null) {
        try {
          aborterRef.current.abort();
        } catch {
        }
      }
      abortedRef.current = false;
      const aborter = new AbortController();
      aborterRef.current = aborter;
      setDraft("");
      await streamInto(aborter, picked, seq, q);
    } catch (e) {
      if (seq === runSeqRef.current) setError(describeError(e));
    } finally {
      if (seq === runSeqRef.current) runningRef.current = false;
      if (!abortedRef.current && askRef.current !== null) {
        try {
          askRef.current.focus();
        } catch {
        }
      }
    }
  }, [draft, picked, analyzing, streamInto]);
  const stop = useCallback2(() => {
    abortedRef.current = true;
    runSeqRef.current++;
    if (aborterRef.current !== null) {
      try {
        aborterRef.current.abort();
      } catch {
      }
      aborterRef.current = null;
    }
    runningRef.current = false;
    setAnalyzing(false);
  }, []);
  const copy = useCallback2(() => {
    const body = turns.filter((t) => t.text !== "");
    if (body.length === 0) return;
    const head = [`【${anMeta?.name ?? picked?.name ?? ""} ${picked?.code ?? ""}】`.trim()];
    const line = [];
    if (Number.isFinite(picked?.price)) line.push(`现价 ${fmt(picked.price)}`);
    if (Number.isFinite(picked?.changePct)) line.push(fmtPct(picked.changePct));
    if (line.length > 0) head.push(line.join(" "));
    const tail = [];
    if (anMeta?.model) tail.push(`模型 ${anMeta.model}`);
    if (anMeta?.at) tail.push(stampText(anMeta.at));
    if (tail.length > 0) head.push(tail.join(" · "));
    const rendered = body.length === 1 && body[0].role === "assistant" ? body[0].text : body.map((t) => t.role === "user" ? `【追问】${t.text}` : `【回答】
${t.text}`).join("\n\n");
    const payload = `${head.join("\n")}

${rendered}`;
    const done = () => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    };
    const fallback = () => {
      const ta = document.createElement("textarea");
      ta.value = payload;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand("copy");
        done();
      } catch {
      }
      document.body.removeChild(ta);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(payload).then(done).catch(fallback);
    } else {
      fallback();
    }
  }, [turns, anMeta, picked]);
  return h(
    "div",
    null,
    h(
      "div",
      { className: "lkb-anCard" },
      h("div", { className: "lkb-anTitle" }, "🤖 个股分析"),
      h(
        "div",
        { className: "lkb-anField", ref: boxRef },
        h("div", { className: "lkb-anLabel" }, "输入代码 / 名称 / 拼音首字母搜索个股"),
        h("input", {
          className: "lkb-input",
          value: kw,
          onInput: (e) => setKw(e.target.value),
          onFocus: () => hits.length > 0 && setSearchOpen(true),
          placeholder: "如 600519 / 贵州茅台 / gzmt",
          spellcheck: "false"
        }),
        searching ? h("div", { className: "lkb-status", style: { marginTop: 6 } }, "搜索中…") : null,
        searchOpen && hits.length > 0 ? h(
          "div",
          { className: "lkb-anResults" },
          hits.map(
            (s) => h(
              "div",
              { key: s.code, className: "lkb-anHit", onClick: () => pick(s) },
              h("span", { className: "lkb-name", style: { flex: 1 } }, s.name),
              h("span", { className: "lkb-code" }, s.code),
              h("span", { className: "lkb-anPct " + trend(s.changePct) }, s.price === null || s.price === void 0 ? "—" : fmt(s.price)),
              h("span", { className: "lkb-anPct " + trend(s.changePct) }, s.changePct === null || s.changePct === void 0 ? "—" : fmtPct(s.changePct))
            )
          )
        ) : null
      ),
      picked === null ? h("div", { className: "lkb-empty" }, "先在搜索框里选一只股票，再点「开始分析」") : h(
        "div",
        { className: "lkb-anPicked" },
        h("span", { className: "lkb-name" }, picked.name),
        h("span", { className: "lkb-code" }, picked.code),
        picked.price !== null && picked.price !== void 0 ? h("span", { className: "lkb-anPct " + trend(picked.changePct) }, fmt(picked.price)) : null,
        picked.changePct !== null && picked.changePct !== void 0 ? h("span", { className: "lkb-anPct " + trend(picked.changePct) }, fmtPct(picked.changePct)) : null,
        h("span", { style: { flex: 1 } }),
        h("button", { className: "lkb-btnGhost", onClick: () => onOpen(picked.code, picked.name) }, "打开详情"),
        configured ? h(
          "button",
          { className: "lkb-btn", onClick: analyzing ? stop : run, disabled: false },
          analyzing ? "停止生成" : turns.length === 0 ? "开始分析" : "重新生成"
        ) : h("button", { className: "lkb-btn", onClick: onOpenSettings }, "去配置模型")
      ),
      // K 线窗口：影响喂给模型的日线根数（进而影响 MA60/MA120 与区间分位
      // 能否算出）。放在分析按钮下方，改完下次生成生效。
      picked === null ? null : h(
        "div",
        { className: "lkb-anWindowRow" },
        h("span", { className: "lkb-anLabel" }, "分析所用 K 线窗口"),
        h(
          "div",
          { className: "lkb-seg", role: "radiogroup", "aria-label": "K 线窗口" },
          KLINE_WINDOWS.map(
            (w) => h(
              "button",
              {
                key: w.key,
                type: "button",
                className: "lkb-segBtn",
                "data-active": klineWindow === w.key ? "true" : "false",
                // 已有结果时切换不会立即重算，明确告知用户需要重新生成，
                // 避免"我改了但结论没变"的困惑。
                title: turns.length > 0 ? `切换后需点「重新生成」才会生效` : `使用近 ${w.key} 个交易日日线`,
                onClick: () => setKlineWindow(w.key)
              },
              w.label
            )
          )
        ),
        turns.length > 0 && anMeta?.klineWindow !== null && anMeta?.klineWindow !== void 0 && anMeta.klineWindow !== klineWindow ? h("span", { className: "lkb-anWindowHint" }, "当前结果基于 " + (KLINE_WINDOWS.find((w) => w.key === anMeta.klineWindow)?.label ?? anMeta.klineWindow) + "，需重新生成") : null
      ),
      error === "" ? null : h("div", { className: "lkb-error", style: { marginTop: 10 } }, error),
      // 取数阶段反馈：服务端要打多个上游，这段时间没有任何输出，
      // 不给提示的话界面看起来像卡住了。
      analyzing && stage !== "" && turns.length === 0 ? h("div", { className: "lkb-anStage" }, h("span", { className: "lkb-spinner" }), h("span", null, stage)) : null,
      turns.length === 0 ? null : h(
        "div",
        null,
        // 对话区：首轮是分析正文，之后 user/assistant 交替。
        h(
          "div",
          { className: "lkb-anThread" },
          turns.map(
            (t, i) => t.role === "user" ? h("div", { key: i, className: "lkb-anAsk" }, t.text) : h("div", { key: i, className: "lkb-anReply" }, t.text)
          )
        ),
        h(
          "div",
          { className: "lkb-anResultBar" },
          h(
            "span",
            { className: "lkb-status", style: { flex: 1 } },
            `个股分析 · ${anMeta?.name ?? picked.name}${anMeta?.model ? " · " + anMeta.model : ""}`
          ),
          anMeta?.at ? h(
            "span",
            { className: "lkb-anAgo", title: stampText(anMeta.at) },
            `${anMeta.cached ? "缓存" : "生成于"} ${agoText(anMeta.at)}`
          ) : null,
          h("button", { className: "lkb-btnGhost", onClick: copy }, copied ? "已复制" : "复制"),
          analyzing ? h("button", { className: "lkb-btnGhost", onClick: stop }, "停止") : h("button", { className: "lkb-btnGhost", onClick: run, disabled: !configured }, "重新生成")
        ),
        // 数据齐备情况：让用户知道这次分析"看到了什么"，
        // 缺哪一项就知道哪部分结论不可靠。
        dataBadges(anMeta?.data)
      ),
      // 追问输入：只有已有分析、且已配置模型时才显示。
      turns.length === 0 || !configured ? null : h(
        "div",
        { className: "lkb-anAskRow" },
        h("input", {
          ref: askRef,
          className: "lkb-input",
          value: draft,
          maxLength: QUESTION_MAX,
          onInput: (e) => setDraft(e.target.value),
          // Enter 直接发送（中文输入法组合中的 Enter 不触发，
          // 否则拼音选词会被误当成提交）。
          onKeyDown: (e) => {
            if (e.key !== "Enter") return;
            if (e.nativeEvent?.isComposing === true || e.isComposing === true) return;
            e.preventDefault();
            ask();
          },
          placeholder: analyzing ? "生成中，可先点「停止」再追问…" : "追问，例如：它的负债率在行业里算高吗？",
          spellcheck: "false",
          disabled: analyzing
        }),
        h(
          "button",
          { className: "lkb-btn", onClick: analyzing ? stop : ask, disabled: !analyzing && draft.trim() === "" },
          analyzing ? "停止" : "追问"
        )
      )
    )
  );
}
var DATA_LABELS = [
  ["quote", "行情"],
  ["kline", "K线"],
  ["f10", "财报"],
  ["fflow", "资金流"],
  ["news", "新闻"],
  ["marketNews", "大盘新闻"],
  ["sectors", "板块"]
];
function dataBadges(flags) {
  if (flags === null || flags === void 0) return null;
  const known = DATA_LABELS.filter(([k]) => typeof flags[k] === "boolean");
  if (known.length === 0) return null;
  const missing = known.filter(([k]) => flags[k] !== true).map(([, label]) => label);
  return h(
    "div",
    { className: "lkb-anData" },
    known.map(
      ([k, label]) => h(
        "span",
        {
          key: k,
          className: "lkb-anDataItem",
          "data-on": flags[k] === true ? "true" : "false",
          title: flags[k] === true ? `${label}：已用于本次分析` : `${label}：本次未取到，相关结论可能不完整`
        },
        label
      )
    ),
    missing.length > 0 ? h("span", { className: "lkb-anDataNote" }, `缺 ${missing.join(" / ")}`) : null
  );
}

// src/client/quant-tab.js
var SEG = [
  { key: "today", label: "今日" },
  { key: "screen", label: "选股" },
  { key: "strategy", label: "策略" },
  { key: "health", label: "健康" },
  { key: "ledger", label: "台账" },
  { key: "backtest", label: "回测" }
];
function Card({ label, value, tone }) {
  return h("div", { style: { flex: "1 1 120px", minWidth: 110, padding: "10px 12px", background: "var(--dsw-alias-bg-base,#fff)", border: "1px solid var(--dsw-alias-border-l1,#eef0f3)", borderRadius: 10 } }, [
    h("div", { key: "l", style: { fontSize: 11, color: "var(--dsw-alias-label-secondary,#7c8290)" } }, label),
    h("div", { key: "v", style: { fontSize: 21, fontWeight: 800, marginTop: 3, color: tone || "inherit", fontVariantNumeric: "tabular-nums" } }, value)
  ]);
}
function Picks({ pick, onOpen }) {
  const raw = pick.orders && Array.isArray(pick.orders.rows) && pick.orders.rows.length ? pick.orders.rows : Array.isArray(pick.buy_recommendations) ? pick.buy_recommendations : [];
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
        h("td", { key: "x", style: { padding: "7px 8px", textAlign: "right" } }, r.excess_score === null || r.excess_score === void 0 ? "—" : fmt(r.excess_score * 100, 1) + "%")
      ]);
    }))
  ]));
}
function Backtest() {
  const [form, setForm] = useState2({ start: "2025-01-01", end: "", top_n: "3", hold_days: "3", stop_pct: "0", capital: "100" });
  const [job, setJob] = useState2(null);
  const [error, setError] = useState2("");
  const timer = useRef2(null);
  const set = (k) => (e) => setForm((f) => Object.assign({}, f, { [k]: e.target.value }));
  useEffect2(() => () => {
    if (timer.current) clearInterval(timer.current);
  }, []);
  useEffect2(() => {
    if (!job || job.status !== "running" || !job.id) return void 0;
    const t = setInterval(async () => {
      try {
        const r = await fetch("/api/quantdragon/backtest/" + job.id);
        const b = await r.json();
        if (b.ok && b.job) setJob(b.job);
        else if (b.error) setError(String(b.error));
      } catch (e) {
      }
    }, 1e3);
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
        initial_capital: (Number(form.capital) || 100) * 1e4
      };
      const r = await fetch("/api/quantdragon/backtest", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      const b = await r.json();
      if (!r.ok || b.ok === false) throw new Error(b.error || "HTTP " + r.status);
      setJob({ id: b.job_id, status: "running" });
    } catch (e) {
      setJob(null);
      setError(String(e && e.message || e));
    }
  };
  const res = job && job.status === "done" ? job.result : null;
  const m = res && res.metrics ? res.metrics : null;
  return h("div", null, [
    h("div", { key: "f", style: { display: "flex", flexWrap: "wrap", gap: 8, alignItems: "end" } }, [
      [["start", "开始"], ["end", "结束"], ["top_n", "每日只数"], ["hold_days", "持有"], ["stop_pct", "止损%"], ["capital", "本金(万)"]].map(([k, label]) => h("label", { key: k, style: { fontSize: 11, color: "var(--dsw-alias-label-secondary,#7c8290)" } }, [
        h("div", { key: "l" }, label),
        h("input", { key: "i", type: k === "start" || k === "end" ? "date" : "number", value: form[k], onChange: set(k), style: { display: "block", marginTop: 3, width: k === "start" || k === "end" ? 130 : 76, padding: "5px 7px", borderRadius: 7, border: "1px solid var(--dsw-alias-border-l1,#dcdfe5)", background: "var(--dsw-alias-bg-base,#fff)" } })
      ])),
      h("button", { key: "run", type: "button", onClick: run, disabled: job && job.status === "running", style: { height: 30, padding: "0 14px", border: 0, borderRadius: 8, background: "#4c6ef5", color: "#fff", fontWeight: 600, cursor: "pointer" } }, job && job.status === "running" ? "运行中…" : "运行回测")
    ]),
    error ? h("div", { key: "e", className: "lkb-error", style: { marginTop: 8 } }, error) : null,
    m ? h("div", { key: "r", style: { marginTop: 10 } }, [
      h("div", { key: "cards", style: { display: "flex", gap: 8, flexWrap: "wrap" } }, [
        h(Card, { key: "t", label: "总收益", value: fmtPct(m.total_return_pct), tone: (m.total_return_pct || 0) >= 0 ? "#e03131" : "#0f9d6e" }),
        h(Card, { key: "d", label: "最大回撤", value: fmtPct(m.mdd_pct), tone: "#0f9d6e" }),
        h(Card, { key: "w", label: "胜率", value: fmt(m.win_rate_pct, 1) + "%" }),
        h(Card, { key: "n", label: "笔数", value: String(m.n_trades || 0) })
      ]),
      h("div", { key: "note", className: "lkb-status", style: { marginTop: 8 } }, "回测结果来自 quant-backend 的同一 Python 引擎；完整月度/逐笔在返回 JSON 中。")
    ]) : null
  ]);
}
function Schemes({ onOpen }) {
  const [data, setData] = useState2(null);
  const [health, setHealth] = useState2(null);
  const [backtest, setBacktest] = useState2(null);
  const [portfolio, setPortfolio] = useState2(null);
  const [firstLimit, setFirstLimit] = useState2(null);
  const [regime, setRegime] = useState2(null);
  const [showAllFirst, setShowAllFirst] = useState2(false);
  const [active, setActive] = useState2("low_absorb");
  const [error, setError] = useState2("");
  const [refreshing, setRefreshing] = useState2(false);
  const [refreshStep, setRefreshStep] = useState2("");
  const STEP_LABEL = { local_system: "本地系统选股", schemes: "策略方案", first_limit: "首板概率", health: "健康检查", starting: "启动" };
  useEffect2(() => {
    let alive = true;
    Promise.all([
      api("/api/quantbox/quant/schemes", { timeoutMs: 3e4 }),
      api("/api/quantbox/data-health", { timeoutMs: 1e4 }).catch(() => null),
      api("/api/quantbox/quant/scheme-backtest", { timeoutMs: 1e4 }).catch(() => null),
      api("/api/quantbox/quant/portfolio", { timeoutMs: 1e4 }).catch(() => null),
      api("/api/quantbox/quant/first-limit", { timeoutMs: 1e4 }).catch(() => null),
      api("/api/quantbox/quant/regime", { timeoutMs: 1e4 }).catch(() => null)
    ]).then(([d, h2, b, pf, fl, rg]) => {
      if (alive) {
        setData(d);
        setHealth(h2);
        setBacktest(b);
        setPortfolio(pf);
        setFirstLimit(fl);
        setRegime(rg);
        setError("");
      }
    }).catch((e) => {
      if (alive) setError(describeError(e));
    });
    return () => {
      alive = false;
    };
  }, []);
  const refresh = async () => {
    setRefreshing(true);
    setError("");
    setRefreshStep("启动");
    try {
      const r = await fetch("/api/quantbox/quant/schemes/refresh", { method: "POST", headers: { "content-type": "application/json" }, body: "{}" });
      const payload = await r.json();
      if (!r.ok || payload.ok === false) throw new Error(payload.error || "HTTP " + r.status);
      let st = null;
      for (let i = 0; i < 900; i++) {
        await new Promise((resolve) => setTimeout(resolve, 3e3));
        st = await api("/api/quantbox/quant/schemes/refresh-status", { timeoutMs: 1e4 }).catch(() => null);
        if (!st || st.state === "idle") continue;
        setRefreshStep(STEP_LABEL[st.step] || st.step || "");
        if (st.state === "done" || st.state === "failed") break;
      }
      if (!st || st.state !== "done") {
        const bad = st && (st.steps || []).find((x) => !x.ok) || {};
        throw new Error("刷新失败：" + (bad.error || bad.tail || st && st.error || "超时或未完成"));
      }
      const [d, h2, bt, pf, fl, rg] = await Promise.all([
        api("/api/quantbox/quant/schemes", { timeoutMs: 3e4 }),
        api("/api/quantbox/data-health", { timeoutMs: 1e4 }).catch(() => null),
        api("/api/quantbox/quant/scheme-backtest", { timeoutMs: 1e4 }).catch(() => null),
        api("/api/quantbox/quant/portfolio", { timeoutMs: 1e4 }).catch(() => null),
        api("/api/quantbox/quant/first-limit", { timeoutMs: 1e4 }).catch(() => null),
        api("/api/quantbox/quant/regime", { timeoutMs: 1e4 }).catch(() => null)
      ]);
      setData(d);
      setHealth(h2);
      setBacktest(bt);
      setPortfolio(pf);
      setFirstLimit(fl);
      setRegime(rg);
    } catch (e) {
      setError(describeError(e));
    } finally {
      setRefreshing(false);
      setRefreshStep("");
    }
  };
  if (error) return h("div", { className: "lkb-error" }, error);
  if (!data) return h("div", { className: "lkb-status" }, "读取五方案快照…");
  const schemes = data.schemes || {};
  const keys = Object.keys(schemes);
  const cur = schemes[active] || schemes[keys[0]] || {};
  const picks = Array.isArray(cur.picks) ? cur.picks : [];
  const MASTER_COLS = [["code", "代码"], ["name", "名称"], ["industry", "行业"], ["pct", "涨幅"], ["mom20", "20日动量"], ["roe_rank", "ROE分位"], ["pe", "PE"], ["masters", "命中大佬"], ["score", "综合分"]];
  const cols = {
    low_absorb: [["code", "代码"], ["name", "名称"], ["close", "收盘"], ["pct", "涨幅"], ["amount_yi", "成交额"], ["turnover", "换手"], ["vol_ratio", "量比"], ["dist_ma20", "距MA20"], ["score", "评分"]],
    chase: [["code", "代码"], ["name", "名称"], ["close", "收盘"], ["pct", "涨幅"], ["amount_yi", "成交额"], ["vol_ratio", "量比"], ["ma5", "MA5"], ["ma20", "MA20"], ["score", "评分"]],
    limit_board: [["code", "代码"], ["name", "名称"], ["industry", "行业"], ["pct", "涨幅"], ["limit_times", "板数"], ["open_times", "开板"], ["fd_amount_yi", "封单亿"], ["amount_yi", "成交亿"], ["score", "评分"]],
    news: [["code", "代码"], ["name", "名称"], ["theme", "题材"], ["news_count", "新闻数"], ["sentiment", "情绪"], ["pct", "涨幅"], ["score", "评分"]],
    local_system: [["code", "代码"], ["name", "名称"], ["theme", "题材"], ["stage", "阶段"], ["score", "评分"]],
    masters_value: MASTER_COLS,
    masters_trend: MASTER_COLS,
    masters_emotion: MASTER_COLS
  }[active] || [["code", "代码"], ["name", "名称"]];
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
      h("div", { key: "r", style: { display: "flex", gap: 8, flexWrap: "wrap" } }, portfolio.picks.map((p) => h("span", { key: p.code, style: { padding: "3px 8px", borderRadius: 6, background: "var(--dsw-alias-bg-layer-1,#f2f3f5)", cursor: "pointer", fontSize: 11.5 }, onClick: () => onOpen && onOpen(p.code, p.name) }, p.name + " · " + p.scheme + " · " + fmt(p.score, 1))))
    ]) : null,
    regime ? h("div", { key: "rg", className: "lkb-card", style: { padding: "8px 10px", marginBottom: 8 } }, [
      h("div", { key: "t", style: { fontWeight: 700, fontSize: 12.5, marginBottom: 3 } }, "稳健低吸（研究候选）· 数据 " + (regime.date || "—") + " → 目标 " + (regime.target_trade_date || data.target_trade_date || "—")),
      regime.trade ? h("div", { key: "s", style: { fontSize: 11.5 } }, "今日信号：" + regime.trade.name + "（" + regime.trade.code + "）· " + (regime.trade.rank_reason || "")) : h("div", { key: "s", style: { fontSize: 11.5, color: "#b26a00" } }, "regime 关闭：breadth " + fmt((regime.regime && regime.regime.breadth) * 100, 1) + "% / 5日 " + fmtPct(regime.regime && regime.regime.mkt5_pct) + " · 空仓"),
      h("div", { key: "m", className: "lkb-status", style: { marginTop: 4 } }, "2024-2026 OOS " + fmtPct(regime.stats && regime.stats.oos_top1_pct) + " / MDD " + fmtPct(regime.stats && regime.stats.oos_mdd_pct) + " · 2026 " + fmtPct(regime.stats && regime.stats.holdout_top1_pct) + " vs 基准 " + fmtPct(regime.stats && regime.stats.benchmark_2026_pct) + " · 研究候选，非实盘"),
      regime.warning ? h("div", { key: "w", className: "lkb-status", style: { marginTop: 3, color: "#b26a00" } }, regime.warning) : null
    ]) : null,
    firstLimit && Array.isArray(firstLimit.predictions) && firstLimit.predictions.length ? h("div", { key: "fl", className: "lkb-card", style: { padding: "8px 10px", marginBottom: 8 } }, [
      h("div", { key: "h", style: { display: "flex", alignItems: "center", gap: 8, marginBottom: 4 } }, [
        h("span", { key: "t", style: { fontWeight: 700, fontSize: 12.5 } }, "首板概率 · " + (firstLimit.date || "—") + " → " + (firstLimit.next_trade_date || "下一交易日")),
        h("button", { key: "a", type: "button", onClick: () => setShowAllFirst((v) => !v), style: { marginLeft: "auto", fontSize: 11, padding: "2px 7px", borderRadius: 5, border: "1px solid var(--dsw-alias-border-l1,#dcdfe5)", background: "transparent", cursor: "pointer" } }, showAllFirst ? "收起" : "查看全部")
      ]),
      h("div", { key: "r", style: { display: "flex", gap: 6, flexWrap: "wrap" } }, firstLimit.predictions.slice(0, 10).map((p) => h("span", { key: p.code, style: { padding: "3px 8px", borderRadius: 6, background: "var(--dsw-alias-bg-layer-1,#f2f3f5)", cursor: "pointer", fontSize: 11.5 }, onClick: () => onOpen && onOpen(p.code, p.name) }, p.name + " " + (Number(p.prob) * 100).toFixed(1) + "%"))),
      showAllFirst ? h("div", { key: "tb", style: { overflowX: "auto", marginTop: 6 } }, h("table", { className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
        h("thead", { key: "h" }, h("tr", null, [["代码", ""], ["名称", ""], ["概率", ""], ["涨幅", ""], ["成交亿", ""], ["换手", ""], ["板别", ""]].map(([x], i) => h("th", { key: i, style: { textAlign: i > 1 ? "right" : "left", padding: "5px 7px" } }, x)))),
        h("tbody", { key: "b" }, firstLimit.predictions.map((p) => h("tr", { key: p.code, style: { cursor: "pointer" }, onClick: () => onOpen && onOpen(p.code, p.name) }, [
          h("td", { key: "c", style: { padding: "5px 7px" } }, p.code),
          h("td", { key: "n", style: { padding: "5px 7px" } }, p.name),
          h("td", { key: "p", style: { padding: "5px 7px", textAlign: "right" } }, (Number(p.prob) * 100).toFixed(1) + "%"),
          h("td", { key: "g", style: { padding: "5px 7px", textAlign: "right" } }, fmtPct(p.pct)),
          h("td", { key: "a", style: { padding: "5px 7px", textAlign: "right" } }, fmt(p.amount_yi, 2) + "亿"),
          h("td", { key: "t", style: { padding: "5px 7px", textAlign: "right" } }, fmt(p.turnover, 1) + "%"),
          h("td", { key: "b", style: { padding: "5px 7px", textAlign: "right" } }, p.board || "—")
        ])))
      ])) : null,
      h("div", { key: "n", className: "lkb-status", style: { marginTop: 4 } }, "当前交易日未涨停，预测下一交易日首次涨停；AUC " + fmt(firstLimit.valid_auc, 3) + " / Top50精度 " + fmt(firstLimit.valid_top50 && firstLimit.valid_top50.precision, 2) + "% / 基准 " + fmt(firstLimit.valid_top50 && firstLimit.valid_top50.base_rate_pct, 2) + "% · 事件策略 Top1 −79.4%/Top3 −95.6%，概率不是交易信号。")
    ]) : null,
    h(
      "div",
      { key: "pills", style: { display: "flex", gap: 4, flexWrap: "wrap", marginBottom: 8 } },
      keys.map((k) => h("button", { key: k, type: "button", onClick: () => setActive(k), style: { padding: "6px 11px", borderRadius: 8, border: "1px solid " + (active === k ? "#4c6ef5" : "var(--dsw-alias-border-l1,#dcdfe5)"), background: active === k ? "#eef2ff" : "transparent", color: active === k ? "#3b5bdb" : "inherit", fontWeight: active === k ? 700 : 500, cursor: "pointer" } }, schemes[k].label || k)),
      h("button", { key: "refresh", type: "button", onClick: refresh, disabled: refreshing, style: { marginLeft: "auto", padding: "6px 11px", borderRadius: 8, border: "1px solid var(--dsw-alias-border-l1,#dcdfe5)", background: "transparent", cursor: "pointer" } }, refreshing ? "刷新中：" + (refreshStep || "启动") + "…" : "刷新全部数据")
    ),
    h("div", { key: "meta", className: "lkb-status" }, (cur.desc || "") + " · 数据 " + (cur.date || data.market_date || "—") + " → 目标 " + (cur.target_trade_date || data.target_trade_date || "—") + (cur.candidates != null ? " · 候选 " + cur.candidates : "") + (cur.sort_rule ? " · 排序 " + cur.sort_rule : "") + (health ? " · 健康 " + (health.latest_trade_date || "—") + ((health.stale || []).length ? "（stale: " + health.stale.join(",") + "）" : "（全部最新）") : "")),
    backtest && backtest.schemes && backtest.schemes[active] && backtest.schemes[active].ok ? h(
      "div",
      { key: "bt", className: "lkb-status", style: { marginTop: 4 } },
      "回测 " + (backtest.period || []).join("~") + "：年化 " + fmtPct(backtest.schemes[active].ann_pct) + " · 回撤 " + fmtPct(backtest.schemes[active].mdd_pct) + " · 胜率 " + (backtest.schemes[active].win_pct == null ? "—" : fmt(backtest.schemes[active].win_pct, 1) + "%") + " · IC " + (backtest.schemes[active].top1_ic == null ? "—" : fmt(backtest.schemes[active].top1_ic, 3)) + " · Top-Bottom " + (backtest.schemes[active].top_minus_bottom_pct == null ? "—" : fmtPct(backtest.schemes[active].top_minus_bottom_pct))
    ) : null,
    backtest && backtest.schemes && backtest.schemes[active] && backtest.schemes[active].ok && backtest.schemes[active].sample_short ? h("div", { key: "bts", className: "lkb-status", style: { marginTop: 3, color: "#b26a00" } }, "样本短：仅 " + (backtest.schemes[active].period || []).join("~") + " / " + (backtest.schemes[active].n_news_days || "?") + " 个新闻日，不能外推。") : null,
    backtest && backtest.schemes && backtest.schemes[active] && backtest.schemes[active].ok && backtest.schemes[active].total_pct < 0 ? h("div", { key: "btw", className: "lkb-status", style: { marginTop: 3, color: "#c92a2a" } }, "⚠ 该方案历史回测为负（" + fmtPct(backtest.schemes[active].total_pct) + "），评分只代表排序，不是已验证的 alpha。") : null,
    picks.length ? h("div", { key: "table", style: { overflowX: "auto", marginTop: 6 } }, h("table", { className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
      h("thead", { key: "h" }, h("tr", null, cols.map(([, label], i) => h("th", { key: i, style: { textAlign: i > 1 ? "right" : "left", padding: "6px 8px" } }, label)))),
      h("tbody", { key: "b" }, picks.map((r, ri) => h("tr", { key: (r.code || "") + ri, style: { cursor: "pointer" }, title: r.rank_reason || "", onClick: () => onOpen && onOpen(r.code, r.name) }, cols.map(([k], ci) => h("td", { key: ci, style: { padding: "6px 8px", textAlign: ci > 1 ? "right" : "left" } }, fmtCell(r, k))))))
    ])) : h("div", { key: "empty", className: "lkb-status" }, "本方案今天没有符合条件的标的。"),
    (cur.warnings || []).length ? h("div", { key: "w", className: "lkb-status", style: { marginTop: 6 } }, cur.warnings.join("；")) : null,
    h("div", { key: "note", className: "lkb-status", style: { marginTop: 6 } }, "数据由 scripts/export_quantbox_schemes.py 生成；EOD 快照，不是实时买入信号。")
  ]);
}
function QuantTab({ onOpen }) {
  const [data, setData] = useState2(null);
  const [ledger, setLedger] = useState2(null);
  const [error, setError] = useState2("");
  const [sub, setSub] = useState2("today");
  useEffect2(() => {
    let alive = true;
    Promise.all([api("/api/quantdragon/summary", { timeoutMs: 3e4 }), api(API.quantLedger, { timeoutMs: 3e4 }).catch(() => null)]).then(([d, l]) => {
      if (alive) {
        setData(d);
        setLedger(l);
        setError("");
      }
    }).catch((e) => {
      if (alive) setError(describeError(e));
    });
    return () => {
      alive = false;
    };
  }, []);
  if (error) return h("div", { className: "lkb-error" }, error);
  if (!data) return h("div", { className: "lkb-status" }, "读取量化产物…");
  const pick = data.pick || {};
  const health = data.health || {};
  const strategy = data.strategy || {};
  const layers = Array.isArray(strategy.layers) ? strategy.layers : [];
  const bm = health.benchmarks || {};
  const hc = (health.total || 0) >= 0 ? "#e03131" : "#0f9d6e";
  const seg = h(
    "div",
    { key: "seg", className: "lkb-seg", style: { display: "flex", gap: 3, padding: 3, borderRadius: 10, background: "var(--dsw-alias-bg-layer-1,#f1f3f6)", marginBottom: 10, width: "fit-content" } },
    SEG.map((s) => h("button", { key: s.key, type: "button", "data-active": sub === s.key ? "true" : "false", onClick: () => setSub(s.key), className: "lkb-segBtn", style: { border: 0, borderRadius: 8, padding: "6px 12px", fontSize: 12, cursor: "pointer", background: sub === s.key ? "#fff" : "transparent", color: sub === s.key ? "#3b5bdb" : "inherit", fontWeight: sub === s.key ? 700 : 500 } }, s.label))
  );
  const body = sub === "screen" ? h(Schemes, { key: "ls", onOpen }) : sub === "strategy" ? h("div", { key: "st" }, layers.map((l, i) => h("div", { key: l.id || i, style: { padding: "8px 0", borderBottom: "1px solid var(--dsw-alias-border-l1,#eef0f3)" } }, [
    h("div", { key: "h", style: { fontWeight: 700, fontSize: 12.5 } }, i + 1 + ". " + (l.name || l.id || "") + (l.status === "live" ? "" : " · " + (l.status || ""))),
    h("div", { key: "s", style: { fontSize: 11.5, color: "var(--dsw-alias-label-secondary,#7c8290)", margin: "2px 0 4px" } }, l.summary || ""),
    h("div", { key: "r", style: { display: "flex", flexWrap: "wrap", gap: 4 } }, (l.rules || []).map((r, j) => h("span", { key: j, style: { fontSize: 10.5, padding: "2px 6px", borderRadius: 5, background: "var(--dsw-alias-bg-layer-1,#f2f3f5)" } }, (r.k || r.name || "") + "=" + (r.v || r.value || ""))))
  ]))) : sub === "health" ? h("div", { key: "he" }, [
    h("div", { key: "cards", style: { display: "flex", gap: 8, flexWrap: "wrap" } }, [
      h(Card, { key: "t", label: "区间累计", value: fmtPct(health.total), tone: hc }),
      h(Card, { key: "c", label: "CAGR", value: fmtPct(health.cagr) }),
      h(Card, { key: "m", label: "最大回撤", value: fmtPct(health.mdd), tone: "#0f9d6e" }),
      h(Card, { key: "r", label: "滚动 12M", value: fmtPct(health.roll12) }),
      h(Card, { key: "w", label: "胜率 / 笔数", value: (health.win == null ? "—" : fmt(health.win, 1) + "%") + " / " + (health.n_trades ?? "—") })
    ]),
    h("div", { key: "p", className: "lkb-status", style: { marginTop: 8 } }, "区间 " + (health.period || []).join(" ~ ") + " · " + (health.label || "")),
    h("div", { key: "bm", style: { marginTop: 10, overflowX: "auto" } }, h("table", { className: "lkb-table", style: { width: "100%", borderCollapse: "collapse", fontSize: 12 } }, [
      h("thead", { key: "h" }, h("tr", null, ["基准", "区间", "CAGR", "滚动12M", "MDD"].map((x, i) => h("th", { key: i, style: { textAlign: i ? "right" : "left", padding: "6px 8px" } }, x)))),
      h("tbody", { key: "b" }, Object.keys(bm).map((k) => h("tr", { key: k }, [
        h("td", { key: "n", style: { padding: "6px 8px" } }, k),
        h("td", { key: "t", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(bm[k].total)),
        h("td", { key: "c", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(bm[k].cagr)),
        h("td", { key: "r", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(bm[k].roll12)),
        h("td", { key: "m", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(bm[k].mdd))
      ])))
    ])),
    h("div", { key: "n", className: "lkb-status", style: { marginTop: 8 } }, "模拟回测，不是实盘；口径见 docs/CONSISTENCY_AUDIT.md。")
  ]) : sub === "ledger" ? h("div", { key: "le" }, [
    h("div", { key: "c", className: "lkb-status" }, "持仓 " + (ledger && ledger.counts && ledger.counts.positions || 0) + " · 已平 " + (ledger && ledger.counts && ledger.counts.closed || 0)),
    ledger && ledger.positions && ledger.positions.length ? h("div", { key: "p", style: { overflowX: "auto" } }, h("table", { className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
      h("thead", { key: "h" }, h("tr", null, ["代码", "名称", "入场", "现价", "浮动", "止损", "规则"].map((x, i) => h("th", { key: i, style: { textAlign: i > 2 ? "right" : "left", padding: "6px 8px" } }, x)))),
      h("tbody", { key: "b" }, ledger.positions.map((p) => h("tr", { key: p.code }, [
        h("td", { key: "c", style: { padding: "6px 8px" } }, p.code),
        h("td", { key: "n", style: { padding: "6px 8px" } }, p.name || ""),
        h("td", { key: "e", style: { padding: "6px 8px" } }, fmt(p.entry)),
        h("td", { key: "l", style: { padding: "6px 8px" } }, fmt(p.last)),
        h("td", { key: "f", style: { padding: "6px 8px", textAlign: "right" } }, fmtPct(p.float_ret == null ? null : p.float_ret * 100)),
        h("td", { key: "s", style: { padding: "6px 8px", textAlign: "right" } }, p.sl == null ? "不设" : fmt(p.sl)),
        h("td", { key: "r", style: { padding: "6px 8px" } }, p.rule || "")
      ])))
    ])) : h("div", { key: "empty", className: "lkb-status" }, "暂无持仓；新仓按顶部推荐 + 3 仓 × 10 万参考口径记录。")
  ]) : sub === "backtest" ? h(Backtest, { key: "bt" }) : h("div", { key: "today" }, [
    h("div", { key: "cards", style: { display: "flex", gap: 8, flexWrap: "wrap" } }, [
      h(Card, { key: "n", label: "今日推荐", value: String(pick.daily_top_n ?? 0) + " 只" }),
      h(Card, { key: "t", label: "策略累计", value: fmtPct(health.total), tone: hc }),
      h(Card, { key: "m", label: "最大回撤", value: fmtPct(health.mdd), tone: "#0f9d6e" }),
      h(Card, { key: "f", label: "题材数", value: String(pick.theme_count ?? "—") })
    ]),
    h("div", { key: "meta", className: "lkb-status", style: { marginTop: 8 } }, "基准日 " + (pick.as_of || pick.date || "—") + " · " + (pick.data_mode || "") + " · " + (pick.moment_cn || "") + (pick.skip_reason ? " · " + pick.skip_reason : "")),
    h("div", { key: "p", style: { marginTop: 10 } }, h(Picks, { pick, onOpen })),
    h("div", { key: "act", style: { marginTop: 10, display: "flex", gap: 8 } }, [
      h("button", { key: "plan", type: "button", onClick: () => window.open("/api/quantdragon/playbook?date=" + (pick.as_of || ""), "_blank"), style: { padding: "6px 12px", borderRadius: 8, border: "1px solid #4c6ef5", background: "#fff", color: "#3b5bdb", cursor: "pointer" } }, "打开计划书"),
      h("span", { key: "n", className: "lkb-status" }, "完整策略/信号回测接口仍在 quant-backend。")
    ])
  ]);
  return h("div", { className: "lkb-stack" }, [seg, body]);
}

// src/client/strategy-tab.js
var DEFAULT_FORM = {
  // ① 大盘 · 市场
  market_ma: "7",
  // 大盘闸门：上证收盘 ≥ MA_N 才开仓/出信号；0=不看大盘
  // 市场范围：勾选 = 排除。默认三块全排 + 排 ST，与 config/v7.py 的 EXCLUDE_PREFIX 一致。
  exclude_st: true,
  exclude_cyb: true,
  exclude_kcb: true,
  exclude_bj: true,
  min_list_days: "0",
  // 上市不足 N 个交易日的次新股不做；0=不限
  // 个股层：换手率区间 / 最小赔率（空 = 不限）
  turn_min: "",
  turn_max: "",
  min_rr: "",
  market_amt_min_yi: "0",
  // 上证成交额下限（亿元）；0=不限（大盘量能约束）
  // ② 板块
  sector_gate_pct: "3",
  // 行业近 5 日涨幅下限 %（实验表单预设，P01 关闭此项）
  align: true,
  // 牛市要求行业 ETF 多头排列
  concept: true,
  // 个股须属于至少一个概念多头
  rank: "insec",
  // 排序键：板块强度第一键 + 板块内当日涨幅最低优先（insec）
  sector_rank: "ret5",
  // 板块强度口径：近 5 日涨幅
  // ③ 个股
  ma: 7,
  // 突破用的短均线周期
  pct_min: "6",
  pct_max: "99",
  vol_min: "1.2",
  mkt_max: "800",
  amt_min: "5000",
  max_pick: 1,
  tail30_max: "0.5",
  // 信号日尾盘 30 分钟涨幅上限 %（-1=关闭，0.5 是实验预设）
  second_entry_days: "0",
  // 二次上车窗口（0=关闭，主系统已回退关闭）
  entry_ma28: true,
  // 突破日必须收在 MA28 上方（主系统硬性前提）
  as_of: ""
};
var PRESETS = [
  { key: "default", label: "默认", desc: "v7 收盘信号原口径：只做最强、1 仓", patch: {} },
  {
    key: "loose",
    label: "宽松",
    desc: "放宽涨幅/量比/市值与板块门槛，多出票",
    patch: { pct_min: "3", vol_min: "1.0", mkt_max: "1500", amt_min: "3000", sector_gate_pct: "0", max_pick: 3 }
  },
  {
    key: "strict",
    label: "严格",
    desc: "只留最强板块里的强票，单票单仓",
    patch: { pct_min: "7", vol_min: "1.5", mkt_max: "500", amt_min: "8000", sector_gate_pct: "2", max_pick: 1 }
  }
];
var MA_OPTS = [5, 7, 10, 20];
var TECH_OPTIONS = [
  ["macdGold", "MACD金叉"],
  ["kdjGold", "KDJ金叉"],
  ["rsiOversold", "RSI超卖<30"],
  ["aboveMa60", "站上MA60"],
  ["volumeSurge", "放量>2×"],
  ["newHigh60", "创60日新高"],
  ["upStreak", "连涨≥3"],
  ["bollBreak", "破布林上轨"]
];
var LAB_SELECTS = [
  { k: "entry_mode", label: "买入形态", opts: [["", "默认：放量突破"], ["breakout", "放量突破"], ["support", "回踩支撑"], ["pullback", "回调确认"]] },
  { k: "breakout_mode", label: "突破定义", opts: [["", "默认：上穿MA7"], ["ma7", "上穿MA7"], ["high20", "破20日高"], ["high60", "破60日高"]] },
  { k: "exit_mode", label: "卖出模式", opts: [["", "默认：全部"], ["all", "全部信号"], ["loose", "宽松"]] },
  { k: "concept_pool", label: "概念池", opts: [["", "默认：成员≥50"], ["ge50", "成员≥50"], ["all", "全部"], ["turn50", "换手前50"], ["bull30", "多头30"], ["top60", "前60"]] },
  { k: "bear_mode", label: "熊市模式", opts: [["", "默认：红利"], ["div", "只做红利"], ["bull", "只做多头"], ["both", "两者都做"]] },
  { k: "rr_veto", label: "赔率否决位置", opts: [["", "默认：换下一只"], ["candidate", "换下一只"], ["order", "当日空仓"]] }
];
var LAB_NUMS = [
  { k: "exit_ma56", label: "破MA56卖出(0/1)", ph: "0" },
  { k: "exit_false_break", label: "假突破止损(日)", ph: "0" },
  { k: "exit_resistance", label: "触压卖出(日)", ph: "0" },
  { k: "min_resonance", label: "概念共振 ≥N", ph: "0" },
  { k: "min_share_chg", label: "ETF份额5日变化 %", ph: "" },
  { k: "max_per_sec", label: "单板块最多 N 只", ph: "" },
  { k: "market_buf", label: "大盘缓冲 %", ph: "0" },
  { k: "etf_score", label: "ETF评分(0/1)", ph: "0" },
  { k: "market_ma28", label: "加MA28闸门(0/1)", ph: "0" }
];
var PANEL_STAGES = /* @__PURE__ */ new Set(["S6", "S7", "S10", "S11", "S12", "S13", "S14", "S15", "S16", "S17", "S18", "S19", "S20", "S21", "S23", "LAB_TECH", "LAB_TURN", "LAB_RR"]);
var NUM_ROW = { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(150px,1fr))", gap: "10px 12px" };
var PICK_OPTS = [1, 2, 3];
var UNIVERSE_CHIPS = [
  { k: "exclude_st", label: "排除 ST/退" },
  { k: "exclude_cyb", label: "排除创业板" },
  { k: "exclude_kcb", label: "排除科创板" },
  { k: "exclude_bj", label: "排除北交所" }
];
function numOf(v, fallback) {
  const s = String(v ?? "").trim();
  if (s === "") return fallback;
  const n = Number(s);
  return Number.isFinite(n) ? n : fallback;
}
function buildParams(form, tech, lab) {
  const params = {
    // 大盘闸门：均线周期可填，0 表示关闭（后端据此把回测切到 all-off）
    market_ma: numOf(form.market_ma, 0),
    market_gate: numOf(form.market_ma, 0) > 0 ? "on" : "off",
    // 市场范围：板块/ST 开关 + 次新过滤
    exclude_st: form.exclude_st ? 1 : 0,
    exclude_cyb: form.exclude_cyb ? 1 : 0,
    exclude_kcb: form.exclude_kcb ? 1 : 0,
    exclude_bj: form.exclude_bj ? 1 : 0,
    min_list_days: numOf(form.min_list_days, 0),
    market_amt_min_yi: numOf(form.market_amt_min_yi, 0),
    // 实验：技术信号（AND）+ 进阶参数（仅回测生效）
    // 换手率区间 / 最小赔率：留空则不下发（跟随引擎默认 = 不限）
    turn_min: String(form.turn_min ?? "").trim() === "" ? void 0 : numOf(form.turn_min, 0),
    turn_max: String(form.turn_max ?? "").trim() === "" ? void 0 : numOf(form.turn_max, 100),
    min_rr: numOf(form.min_rr, 0),
    tech: TECH_OPTIONS.filter(([k]) => tech && tech[k]).map(([k]) => k),
    lab: Object.assign({}, lab || {}),
    sector_gate_pct: numOf(form.sector_gate_pct, 3),
    rank: form.rank || "insec",
    sector_rank: form.sector_rank || "ret5",
    tail30_max: numOf(form.tail30_max, 0.5),
    second_entry_days: numOf(form.second_entry_days, 0),
    entry_ma28: form.entry_ma28 ? 1 : 0,
    align: form.align ? 1 : 0,
    concept: form.concept ? 1 : 0,
    ma_period: form.ma,
    pct_min: numOf(form.pct_min, 6),
    pct_max: numOf(form.pct_max, 99),
    vol_ratio_min: numOf(form.vol_min, 1.2),
    mkt_max_yi: numOf(form.mkt_max, 800),
    amt_min_wan: numOf(form.amt_min, 5e3),
    max_pick: form.max_pick
  };
  const asOf = String(form.as_of ?? "").trim();
  if (asOf !== "") params.as_of = asOf;
  return params;
}
function checkForm(form) {
  const asOf = String(form.as_of ?? "").trim();
  if (asOf !== "" && !/^\d{8}$/.test(asOf)) return "基准日要 8 位数字，例如 20261130；留空则取最新交易日";
  if (numOf(form.pct_min, null) === null || numOf(form.pct_max, null) === null) return "涨幅区间必须是数字";
  if (numOf(form.pct_min, 6) > numOf(form.pct_max, 99)) return "涨幅下限不能高于上限";
  const tmin = String(form.turn_min ?? "").trim();
  const tmax = String(form.turn_max ?? "").trim();
  if (tmin !== "" && tmax !== "" && Number(tmin) > Number(tmax)) return "换手率下限不能高于上限";
  if (numOf(form.min_rr, 0) < 0) return "最小赔率不能为负";
  return "";
}
function presetOf(form) {
  for (const p of PRESETS) {
    const base = { ...DEFAULT_FORM, ...p.patch };
    const same = Object.keys(DEFAULT_FORM).every((k) => String(form[k]) === String(base[k]));
    if (same) return p.key;
  }
  return "custom";
}
function changedCount(form) {
  return Object.keys(DEFAULT_FORM).filter((k) => String(form[k]) !== String(DEFAULT_FORM[k])).length;
}
function summaryText(form, techCount) {
  const parts = [
    "涨幅 " + (form.pct_min || "—") + "–" + (form.pct_max || "—") + "%",
    "量比 ≥" + (form.vol_min || "—"),
    "市值 ≤" + (form.mkt_max || "—") + "亿",
    "成交额 ≥" + (form.amt_min || "—") + "万",
    "板块5日 ≥" + (form.sector_gate_pct || "—") + "%",
    "MA" + form.ma + " 突破",
    form.rank === "insec" ? "板块内最强" : "排序 " + (form.rank || "sector"),
    form.max_pick + " 只"
  ];
  if (form.align) parts.push("ETF多头");
  if (form.concept) parts.push("概念多头");
  const maN = numOf(form.market_ma, 0);
  parts.push(maN > 0 ? "大盘≥MA" + maN : "不看大盘");
  const scope = [
    form.exclude_st && "除ST",
    form.exclude_cyb && "除创业",
    form.exclude_kcb && "除科创",
    form.exclude_bj && "除北交"
  ].filter(Boolean);
  parts.push(scope.length === 4 ? "仅主板" : scope.length === 0 ? "全市场" : scope.join("/"));
  const listDays = numOf(form.min_list_days, 0);
  if (listDays > 0) parts.push("上市≥" + listDays + "日");
  const mktAmt = numOf(form.market_amt_min_yi, 0);
  if (mktAmt > 0) parts.push("大盘成交额≥" + mktAmt + "亿");
  if (String(form.turn_min).trim() !== "" || String(form.turn_max).trim() !== "") {
    parts.push("换手 " + (form.turn_min || "0") + "–" + (form.turn_max || "∞") + "%");
  }
  const t30 = numOf(form.tail30_max, 0.5);
  if (t30 >= 0) parts.push("尾盘≤" + t30 + "%");
  const secEntry = numOf(form.second_entry_days, 0);
  if (secEntry > 0) parts.push("二次上车 " + secEntry + "日");
  const rrMin = numOf(form.min_rr, 0);
  if (rrMin > 0) parts.push("赔率≥" + rrMin);
  if (techCount > 0) parts.push("技术信号 " + techCount + " 项");
  return parts.join(" · ");
}
function Switch({ on, onClick, children }) {
  return h(
    "label",
    { className: "lkb-switch", "data-on": on ? "true" : "false", onClick, role: "switch", "aria-checked": on ? "true" : "false" },
    h("span", { className: "lkb-switchTrack" }),
    children
  );
}
function Seg({ value, options, onPick, labelOf }) {
  return h(
    "div",
    { className: "lkb-seg" },
    options.map(
      (v) => h(
        "button",
        { key: String(v), type: "button", className: "lkb-segBtn", "data-active": String(value) === String(v) ? "true" : "false", onClick: () => onPick(v) },
        labelOf ? labelOf(v) : String(v)
      )
    )
  );
}
function Layer({ title: title2, hint, children, style }) {
  return h("div", { className: "lkb-sigGroup", style: style || null }, [
    h("div", { key: "t", className: "lkb-sigGroupTitle" }, [h("span", { key: "l" }, title2), hint ? h("span", { key: "h", className: "lkb-sigCount" }, hint) : null]),
    h("div", { key: "b", style: { display: "flex", flexDirection: "column", gap: 10 } }, children)
  ]);
}
function Field({ label, title: title2, children }) {
  return h("div", { className: "lkb-condBlock" }, [
    h("div", { key: "l", className: "lkb-scFieldLabel", title: title2 || "" }, label),
    children
  ]);
}
function Kpi({ label, value, tone }) {
  return h("div", { style: { flex: "1 1 120px", minWidth: 110, padding: "10px 12px", background: "var(--dsw-alias-bg-base,#fff)", border: "1px solid var(--dsw-alias-border-l1,#eef0f3)", borderRadius: 10 } }, [
    h("div", { key: "l", style: { fontSize: 11, color: "var(--dsw-alias-label-secondary,#7c8290)" } }, label),
    h("div", { key: "v", style: { fontSize: 20, fontWeight: 800, marginTop: 3, color: tone || "inherit", fontVariantNumeric: "tabular-nums" } }, value)
  ]);
}
function FunnelCard({ funnel, gates }) {
  const stages = funnel && Array.isArray(funnel.stages) ? funnel.stages : [];
  const universe = funnel && funnel.universe || 0;
  const minCut = universe > 0 ? Math.max(1, Math.round(universe * 5e-3)) : 1;
  const tailStart = Math.max(0, stages.length - 3);
  const shown = (s, i) => s.cut >= minCut || i >= tailStart;
  const rows = stages.filter(shown);
  const small = stages.filter((s, i) => !shown(s, i));
  const smallCut = small.reduce((a, s) => a + s.cut, 0);
  const labelOf = (s) => String(s.label || s.stage || "");
  const num2 = (v) => v === null || v === void 0 ? "—" : String(v);
  const barPct = (remain) => Math.max(2, Math.round(remain / Math.max(1, universe) * 100)) + "%";
  const sharePct = (remain) => universe > 0 ? (remain / universe * 100).toFixed(1) + "%" : "—";
  return h("div", { className: "lkb-scCard", style: { marginTop: 10, padding: "10px 14px", gap: 6 } }, [
    h("div", { key: "h", className: "lkb-resSummary", style: { padding: "0 0 2px" } }, [
      h(
        "span",
        { key: "l" },
        universe > 0 ? "漏斗 · 入池 " + universe + " 只 → 逐层通过 → 最终 " + num2(funnel.survivors) + " 只" : "为什么 0 只"
      ),
      h("span", { key: "r", className: "lkb-status" }, funnel && funnel.date ? funnel.date + " · " + (funnel.market || "") : "大盘闸门")
    ]),
    (gates || []).map(
      (g) => h(
        "div",
        { key: "gate-" + (g.key || g.label), style: { fontSize: 11.5, padding: "5px 9px", borderRadius: 8, background: g.pass ? "#ebfbee" : "#fff5f5", color: g.pass ? "#2b8a3e" : "#c92a2a" } },
        (g.pass ? "✓ " : "✗ ") + (g.label || "大盘闸门") + " · " + (g.detail || "实际 " + num2(g.value)) + (g.pass ? "（通过）" : "（未达标 → 当日空仓）")
      )
    ),
    rows.length > 0 ? h(
      "div",
      { key: "legend", style: { fontSize: 10.5, color: "var(--dsw-alias-label-tertiary,#a2a7b3)", paddingTop: 1 } },
      "标「固定」的是策略内置条件（行业趋势、MA28、板块低点等），面板不开放；其余层对应上面的三层约束。"
    ) : null,
    rows.map(
      (s) => h("div", { key: s.stage || labelOf(s), style: { display: "flex", alignItems: "center", gap: 8, fontSize: 11.5 } }, [
        h("span", { key: "l", style: { width: 196, flex: "none", color: "var(--dsw-alias-label-secondary,#5f6672)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }, title: labelOf(s) }, labelOf(s)),
        PANEL_STAGES.has(s.stage) ? null : h("span", { key: "fx", title: "策略内置条件，面板不开放调节", style: { flex: "none", fontSize: 9.5, padding: "0 5px", borderRadius: 99, background: "var(--dsw-alias-bg-layer-1,#f1f3f5)", color: "var(--dsw-alias-label-tertiary,#a2a7b3)" } }, "固定"),
        h(
          "div",
          { key: "b", style: { flex: 1, height: 6, borderRadius: 99, background: "var(--dsw-alias-bg-layer-1,#eef0f3)", overflow: "hidden" } },
          h("div", { style: { width: barPct(s.remain), height: "100%", background: "linear-gradient(90deg,#4c6ef5,#6741d9)" } })
        ),
        h("span", { key: "c", style: { width: 84, textAlign: "right", fontWeight: 600, fontVariantNumeric: "tabular-nums" } }, num2(s.remain) + " 只通过"),
        h("span", { key: "r", style: { width: 52, textAlign: "right", color: "var(--dsw-alias-label-tertiary,#868e96)", fontVariantNumeric: "tabular-nums" } }, sharePct(s.remain))
      ])
    ),
    small.length > 0 ? h(
      "div",
      { key: "rest", style: { fontSize: 11, color: "var(--dsw-alias-label-tertiary,#868e96)" } },
      "另有 " + small.length + " 个小层合计再剔除 " + smallCut + " 只（每层 < 0.5% 全库）"
    ) : null
  ]);
}
function StrategyTab({ onOpen }) {
  const [form, setForm] = useState2(DEFAULT_FORM);
  const [job, setJob] = useState2(null);
  const [elapsed, setElapsed] = useState2(0);
  const [tech, setTech] = useState2({});
  const [lab, setLab] = useState2({});
  useEffect2(() => {
    if (job === null || job.status !== "running") return void 0;
    const started = job.startedAt;
    const tick = () => setElapsed(Math.floor((Date.now() - started) / 1e3));
    tick();
    const id = setInterval(tick, 1e3);
    return () => clearInterval(id);
  }, [job]);
  const setField = (k, v) => setForm((prev) => ({ ...prev, [k]: v }));
  const applyPreset = (key) => {
    const preset2 = PRESETS.find((p) => p.key === key);
    setForm({ ...DEFAULT_FORM, ...preset2 ? preset2.patch : {} });
  };
  const reset = () => {
    setForm(DEFAULT_FORM);
    setTech({});
    setLab({});
    setJob(null);
  };
  const running = job !== null && job.status === "running";
  const run = (kind) => {
    if (running) return;
    const bad = checkForm(form);
    if (bad !== "") {
      setJob({ kind, status: "error", error: bad });
      return;
    }
    const params = buildParams(form, tech, lab);
    const startedAt = Date.now();
    setElapsed(0);
    setJob({ kind, status: "running", startedAt });
    api(kind === "bt" ? API.labBacktest : API.labScreen, { method: "POST", body: params, timeoutMs: kind === "bt" ? 9e5 : 3e5 }).then((data) => setJob({ kind, status: "done", startedAt, data, at: Date.now() })).catch((e) => setJob({ kind, status: "error", startedAt, error: describeError(e) }));
  };
  const techCount = TECH_OPTIONS.filter(([k]) => tech[k]).length;
  const active = presetOf(form);
  const changed = changedCount(form);
  const preset = PRESETS.find((p) => p.key === active);
  const jobError = job !== null && job.status === "error" ? job.error : "";
  const result = job !== null && job.status === "done" ? job.data : null;
  const picks = result && Array.isArray(result.picks) ? result.picks : [];
  const gates = result ? Array.isArray(result.market_gates) ? result.market_gates : result.market_gate ? [result.market_gate] : [] : [];
  const byYear = result && result.by_year && typeof result.by_year === "object" ? result.by_year : {};
  const rangeInput = (k, placeholder) => h("input", { className: "lkb-input", value: form[k], inputMode: "decimal", placeholder, onChange: (e) => setField(k, e.target.value) });
  return h("div", { className: "lkb-sc" }, [
    // ---- 头部：标题 + 预设 ----
    h("div", { key: "head", className: "lkb-scHead" }, [
      h("div", { key: "t" }, [
        h("div", { key: "a", className: "lkb-scTitle" }, "🧭 策略实验室"),
        h("div", { key: "b", className: "lkb-scSub" }, "大盘 → 板块 → 个股 三层约束；插件内实验副本（lib/lab），不影响本地选股系统")
      ]),
      h("div", { key: "r", style: { display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" } }, [
        h("div", { key: "seg", className: "lkb-seg" }, PRESETS.map((p) => h("button", { key: p.key, type: "button", className: "lkb-segBtn", title: p.desc, "data-active": active === p.key ? "true" : "false", onClick: () => applyPreset(p.key) }, p.label))),
        h("span", { key: "n", className: "lkb-sigCount", "data-n": active === "custom" ? "true" : "false", title: "与默认口径不同的项数" }, active === "custom" ? "自定义 · 改 " + changed + " 项" : preset ? preset.desc : "")
      ])
    ]),
    // ---- 约束卡：三层一屏装下 ----
    h("div", { key: "card", className: "lkb-scCard" }, [
      h("div", { key: "sum", className: "lkb-status", style: { padding: "0 2px", flexWrap: "wrap" } }, [
        h("span", { key: "l", style: { color: "var(--dsw-alias-label-secondary,#5f6672)", fontWeight: 600 } }, "当前约束"),
        h("span", { key: "v" }, summaryText(form, techCount))
      ]),
      h("div", { key: "l12", className: "lkb-scRow", style: { gap: 12, alignItems: "stretch" } }, [
        h(Layer, { key: "mkt", title: "① 大盘 · 市场", hint: "做不做 / 做哪类", style: { flex: "1.4 1 420px", minWidth: 0 } }, [
          // 开关类放一组
          h(
            Field,
            { key: "scope", label: "市场范围（勾选 = 排除）", title: "取消勾选就把该板块放回股票池；默认与 config/v7.py 的 EXCLUDE_PREFIX 一致" },
            h(
              "div",
              { className: "lkb-sigGroups", style: { gridTemplateColumns: "repeat(auto-fit,minmax(104px,1fr))", gap: 6 } },
              UNIVERSE_CHIPS.map(
                (u) => h(
                  "button",
                  { key: u.k, type: "button", className: "lkb-chip2", "data-on": form[u.k] ? "true" : "false", "aria-pressed": form[u.k] ? "true" : "false", onClick: () => setField(u.k, !form[u.k]), style: { justifyContent: "center" } },
                  h("span", { className: "lkb-chip2Dot" }),
                  u.label
                )
              )
            )
          ),
          h("div", { key: "div1", className: "lkb-scDivider" }),
          // 填写类放一组（同一行，等宽对齐）
          h("div", { key: "nums", style: NUM_ROW }, [
            h(
              Field,
              { key: "gate", label: "大盘闸门（≥ MA N）", title: "上证收盘 ≥ 上证 MA_N 才开仓/出信号，跌破 MA_N 全部清仓；填 0 = 不看大盘。回测与选股都按这个周期判断。" },
              h(
                "div",
                { className: "lkb-rangeGroup" },
                h("span", { className: "lkb-unit" }, "MA"),
                h("input", { className: "lkb-input", value: form.market_ma, inputMode: "numeric", placeholder: "7", onChange: (ev) => setField("market_ma", ev.target.value.replace(/\D/g, "").slice(0, 3)) }),
                h("span", { className: "lkb-unit" }, "日")
              )
            ),
            h(
              Field,
              { key: "list", label: "上市 ≥ N 个交易日", title: "次新股过滤：0=不限；按行情面板首个有效收盘估算上市日" },
              h(
                "div",
                { className: "lkb-rangeGroup" },
                h("span", { className: "lkb-unit" }, "≥"),
                h("input", { className: "lkb-input", value: form.min_list_days, inputMode: "numeric", placeholder: "0", onChange: (ev) => setField("min_list_days", ev.target.value.replace(/\D/g, "").slice(0, 4)) }),
                h("span", { className: "lkb-unit" }, "交易日")
              )
            ),
            h(
              Field,
              { key: "mktamt", label: "上证成交额 ≥ N 亿", title: "大盘量能约束：信号日上证成交额低于该值就当日空仓（0=不限）。回测里只挡开仓，不影响卖出。" },
              h(
                "div",
                { className: "lkb-rangeGroup" },
                h("span", { className: "lkb-unit" }, "≥"),
                h("input", { className: "lkb-input", value: form.market_amt_min_yi, inputMode: "numeric", placeholder: "0", onChange: (ev) => setField("market_amt_min_yi", ev.target.value.replace(/\D/g, "").slice(0, 6)) }),
                h("span", { className: "lkb-unit" }, "亿")
              )
            )
          ])
        ]),
        h(Layer, { key: "sector", title: "② 板块", hint: "做哪个方向", style: { flex: "1 1 300px", minWidth: 0 } }, [
          h(Field, { key: "sec", label: "行业近5日门槛 %", title: "只在近 5 日上涨的行业里选股；0=不设门槛" }, h("div", { className: "lkb-rangeGroup" }, h("span", { className: "lkb-unit" }, "≥"), rangeInput("sector_gate_pct", "1"), h("span", { className: "lkb-unit" }, "%"))),
          h("div", { key: "div2", className: "lkb-scDivider" }),
          h("div", { key: "sw", style: { display: "grid", gridTemplateColumns: "repeat(2,minmax(0,1fr))", gap: "10px 12px" } }, [
            h(Field, { key: "al", label: "ETF 多头（牛市校验）", title: "只在牛市（MA7>MA28>MA56）校验行业 ETF 多头排列；熊市/震荡日不拦截" }, h(Switch, { on: form.align, onClick: () => setField("align", !form.align) }, form.align ? "要求排列" : "不要求")),
            h(Field, { key: "cc", label: "概念多头（牛市校验）", title: "只在牛市校验个股至少命中一个概念多头；熊市/震荡日不拦截" }, h(Switch, { on: form.concept, onClick: () => setField("concept", !form.concept) }, form.concept ? "要求命中" : "不要求"))
          ])
        ])
      ]),
      h(Layer, { key: "stock", title: "③ 个股", hint: "买什么" }, [
        // 数值类同一行等宽
        h("div", { key: "nums", style: NUM_ROW }, [
          h(Field, { key: "pct", label: "信号日涨幅 %", title: "放量突破的当日涨幅区间" }, h("div", { className: "lkb-rangeGroup" }, rangeInput("pct_min", "最低"), h("span", { className: "lkb-rangeTilde" }, "—"), rangeInput("pct_max", "最高"))),
          h(Field, { key: "vol", label: "量比下限", title: "相对前 5 日均量的放量倍数" }, h("div", { className: "lkb-rangeGroup" }, h("span", { className: "lkb-unit" }, "≥"), rangeInput("vol_min", "1.2"))),
          h(
            Field,
            { key: "turn", label: "换手率 %", title: "信号日换手率区间（同花顺/东财口径的 turnover_rate）；留空 = 不限" },
            h(
              "div",
              { className: "lkb-rangeGroup" },
              h("input", { className: "lkb-input", value: form.turn_min, inputMode: "decimal", placeholder: "不限", onChange: (ev) => setField("turn_min", ev.target.value.replace(/[^\d.]/g, "")) }),
              h("span", { className: "lkb-rangeTilde" }, "—"),
              h("input", { className: "lkb-input", value: form.turn_max, inputMode: "decimal", placeholder: "不限", onChange: (ev) => setField("turn_max", ev.target.value.replace(/[^\d.]/g, "")) })
            )
          ),
          h(
            Field,
            { key: "tail30", label: "尾盘30分 ≤ %", title: "实验室尾盘涨幅上限，设为 -1 关闭。生产 P01 单独取配置。" },
            h("input", { className: "lkb-input", value: form.tail30_max, inputMode: "decimal", placeholder: "0.5", onChange: (ev) => setField("tail30_max", ev.target.value) })
          ),
          h(
            Field,
            { key: "second", label: "二次上车（日）", title: "突破后 N 日内回踩 MA7 不破且再放量（主系统已回退为 0=关闭）" },
            h("input", { className: "lkb-input", value: form.second_entry_days, inputMode: "numeric", placeholder: "0", onChange: (ev) => setField("second_entry_days", ev.target.value) })
          ),
          h(Field, { key: "rr", label: "最小赔率（压力/支撑）", title: "赔率 = 上方空间 / 下方空间：压力取近20日最高（创新高用 1×ATR20 外推），支撑取 MA7/MA28/近20日最低中低于现价者；0/空 = 不限。口径与回测 --min-rr 一致" }, h("div", { className: "lkb-rangeGroup" }, h("span", { className: "lkb-unit" }, "≥"), h("input", { className: "lkb-input", value: form.min_rr, inputMode: "decimal", placeholder: "不限", onChange: (ev) => setField("min_rr", ev.target.value.replace(/[^\d.]/g, "")) }))),
          h(Field, { key: "mv", label: "市值上限 亿", title: "超过视为大盘股、弹性不足" }, h("div", { className: "lkb-rangeGroup" }, h("span", { className: "lkb-unit" }, "≤"), rangeInput("mkt_max", "800"), h("span", { className: "lkb-unit" }, "亿"))),
          h(Field, { key: "amt", label: "成交额下限 万", title: "流动性门槛，5000 万 = 0.5 亿" }, h("div", { className: "lkb-rangeGroup" }, h("span", { className: "lkb-unit" }, "≥"), rangeInput("amt_min", "5000"), h("span", { className: "lkb-unit" }, "万"))),
          h(Field, { key: "date", label: "基准日（可空）", title: "留空=最新交易日；格式 20261130" }, h("input", { className: "lkb-input", value: form.as_of, placeholder: "最新交易日", onChange: (e) => setField("as_of", e.target.value.replace(/\D/g, "").slice(0, 8)) }))
        ]),
        h("div", { key: "div3", className: "lkb-scDivider" }),
        // 选择类同一行
        h("div", { key: "enums", style: { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(220px,1fr))", gap: "10px 12px" } }, [
          h(
            Field,
            { key: "rank", label: "实验排序键", title: "板块强度第一键 + 板块内当日涨幅最低优先（insec）；改动只影响选股/回测的排序" },
            h(
              "select",
              { className: "lkb-input lkb-scSelect", value: form.rank, onChange: (ev) => setField("rank", ev.target.value) },
              [["insec", "板块内涨幅最低优先"], ["sector", "行业强度"], ["gain", "自板块低点涨幅"], ["conc", "概念数"]].map(([v, t]) => h("option", { key: v, value: v }, t))
            )
          ),
          h(
            Field,
            { key: "srank", label: "板块强度口径", title: "第一排序键用的板块强度：近5日涨幅（ret5）/ 1日 / 趋势" },
            h(
              "select",
              { className: "lkb-input lkb-scSelect", value: form.sector_rank, onChange: (ev) => setField("sector_rank", ev.target.value) },
              [["ret5", "近5日涨幅（ret5）"], ["ret1", "近1日涨幅"], ["trend", "趋势"]].map(([v, t]) => h("option", { key: v, value: v }, t))
            )
          ),
          h(Field, { key: "ma", label: "突破均线" }, h(Seg, { value: form.ma, options: MA_OPTS, onPick: (v) => setField("ma", v), labelOf: (v) => "MA" + v })),
          h(Field, { key: "pick", label: "取几只" }, h(Seg, { value: form.max_pick, options: PICK_OPTS, onPick: (v) => setField("max_pick", v), labelOf: (v) => v + " 只" }))
        ]),
        h("div", { key: "techDiv", className: "lkb-scDivider" }),
        h(
          Field,
          { key: "tech", label: "技术信号（全部满足 · 实验）", title: "LeekBox 那套技术信号在本地引擎里的实现；勾选后「跑选股 / 跑回测」都按 AND 过滤，并各自在漏斗里单列一层" },
          h(
            "div",
            { className: "lkb-sigGroups", style: { gridTemplateColumns: "repeat(auto-fit,minmax(118px,1fr))", gap: 6 } },
            TECH_OPTIONS.map(
              ([k, label]) => h(
                "button",
                { key: k, type: "button", className: "lkb-chip2", "data-on": tech[k] ? "true" : "false", "aria-pressed": tech[k] ? "true" : "false", onClick: () => setTech((t) => ({ ...t, [k]: !t[k] })), style: { justifyContent: "center" } },
                h("span", { className: "lkb-chip2Dot" }),
                label
              )
            )
          )
        )
      ]),
      // 进阶参数（仅回测）：全部留空 = 与基线逐位一致；只影响「跑回测」。
      h("details", { key: "adv", style: { marginTop: 2 } }, [
        h("summary", { key: "s", style: { cursor: "pointer", fontSize: 12, fontWeight: 600, color: "var(--dsw-alias-label-secondary,#5f6672)", padding: "4px 2px", userSelect: "none" } }, "进阶参数（仅回测 · 实验，留空 = 跟随基线）"),
        h("div", { key: "grid", style: { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(196px,1fr))", gap: "10px 12px", paddingTop: 10 } }, [
          ...LAB_SELECTS.map(
            (s) => h(
              Field,
              { key: s.k, label: s.label },
              h(
                "select",
                { className: "lkb-input lkb-scSelect", style: { width: "100%", minWidth: 0 }, value: lab[s.k] || "", onChange: (ev) => setLab((x) => ({ ...x, [s.k]: ev.target.value })) },
                s.opts.map(([v, t]) => h("option", { key: v, value: v }, t))
              )
            )
          ),
          ...LAB_NUMS.map(
            (s) => h(
              Field,
              { key: s.k, label: s.label },
              h("input", { className: "lkb-input", value: lab[s.k] || "", inputMode: "decimal", placeholder: s.ph, onChange: (ev) => setLab((x) => ({ ...x, [s.k]: ev.target.value.replace(/[^\d.\-]/g, "") })) })
            )
          )
        ]),
        h("div", { key: "warn", className: "lkb-status", style: { paddingTop: 6 } }, "⚠ 只影响「跑回测」；一次只动一个参数，样本 < 30 笔时结论不可信。")
      ]),
      h("div", { key: "div", className: "lkb-scDivider" }),
      h("div", { key: "act", className: "lkb-scActions" }, [
        h("button", { key: "reset", type: "button", className: "lkb-btnGhost", onClick: reset, disabled: running }, "重置"),
        h("button", { key: "screen", type: "button", className: "lkb-runBtn", disabled: running, onClick: () => run("screen") }, running && job.kind === "screen" ? "选股中… " + elapsed + "s" : "跑选股 ▸"),
        h("button", { key: "bt", type: "button", className: "lkb-btnGhost", disabled: running, onClick: () => run("bt") }, running && job.kind === "bt" ? "回测中… " + elapsed + "s" : "跑回测"),
        running ? h("span", { key: "run", className: "lkb-status", style: { marginLeft: "auto" } }, [
          h("span", { key: "s", className: "lkb-spinner" }),
          job.kind === "screen" ? "本地行情首跑约 1–2 分钟，算完自动出表" : "全区间回测约 1–3 分钟，可切走再回来"
        ]) : h("span", { key: "hint", className: "lkb-status", style: { marginLeft: "auto" } }, "实验副本按表单筛选，回测展示毛收益。正式 P01 计划以主流程归档为准。")
      ])
    ]),
    // ---- 结果 ----
    jobError !== "" ? h("div", { key: "err", className: "lkb-error" }, jobError) : null,
    result !== null && job.kind === "screen" ? h("div", { key: "res", className: "lkb-resCard" }, [
      h("div", { key: "sum", className: "lkb-resSummary" }, [
        h("span", { key: "l" }, "基准日 " + (result.date || "—") + " · " + (result.market || "—") + " · 候选 " + (result.n ?? picks.length) + " 只 · 返回 " + picks.length + " 只"),
        h("span", { key: "r", className: "lkb-status" }, "按板块强度 + 板块内涨幅排序 · 点行看 K 线")
      ]),
      picks.length ? h("table", { key: "t" }, [
        h("thead", { key: "h" }, h("tr", null, ["#", "名称", "信号日涨幅", "行业", "行业5日", "换手", "赔率", "对应ETF", "开板即弃"].map((x, i) => h("th", { key: i }, x)))),
        h("tbody", { key: "b" }, picks.map(
          (r, i) => h("tr", { key: (r.code || "") + i, onClick: (e) => openOnRow(e, onOpen, r.code, r.name) }, [
            h("td", { key: 0 }, h("span", { className: "lkb-rankNum", "data-medal": i < 3 ? String(i + 1) : void 0 }, i + 1)),
            h("td", { key: 1 }, [h("span", { key: "n", className: "lkb-name" }, r.name || "—"), h("span", { key: "c", className: "lkb-code" }, r.code || "")]),
            h("td", { key: 2, className: trend(r.pct) }, fmtPct(r.pct)),
            h("td", { key: 3 }, r.sector || "—"),
            h("td", { key: 4 }, fmtPct(r.sector5d)),
            h("td", { key: 5 }, r.turnover === null || r.turnover === void 0 ? "—" : fmt(r.turnover, 1) + "%"),
            h("td", { key: 6 }, r.rr === null || r.rr === void 0 ? "—" : fmt(r.rr, 2)),
            h("td", { key: 7 }, r.etf || "—"),
            h("td", { key: 8 }, fmt(r.abort))
          ])
        ))
      ]) : h("div", { key: "empty", className: "lkb-emptyState", style: { padding: "16px 0 6px" } }, [
        h("div", { key: "i", className: "lkb-emptyIcon" }, "🫥"),
        h("div", { key: "t" }, "没有符合当前约束的标的")
      ]),
      // 漏斗：把每一层「通过多少只」直接画出来（数据来自后端 --funnel-out 的压缩结果）。
      result.funnel || gates.length ? h(FunnelCard, { key: "funnel", funnel: result.funnel, gates }) : null,
      // 没有漏斗数据的老服务端（或漏斗被跳过）才退回静态提示。
      !picks.length && !result.funnel && !gates.length ? h("div", { key: "hint", style: { fontSize: 11.5, lineHeight: 1.7, color: "var(--dsw-alias-label-tertiary,#a2a7b3)", padding: "0 2px 6px" } }, [
        h("div", { key: "a" }, "0 只通常卡在数值之外的固定条件（调低涨幅/量比也放不出来）："),
        h("div", { key: "b" }, "① 行业要站上自身 MA7，且近 20 日上涨日成交量 > 下跌日；"),
        h("div", { key: "c" }, "② 个股当日要上穿 MA7（默认涨 >6%、量 >1.2×5 日均量）且收盘 > MA28；"),
        h("div", { key: "d" }, "③ 自板块近一年低点的涨幅 ≥ 0（不能是还在下跌趋势里的反弹）。")
      ]) : null
    ]) : null,
    result !== null && job.kind === "bt" ? h("div", { key: "btres", className: "lkb-resCard" }, [
      h("div", { key: "sum", className: "lkb-resSummary" }, [
        h("span", { key: "l" }, "回测" + (result.last_date ? " · 截至 " + result.last_date : "") + " · " + (result.n ?? 0) + " 笔"),
        h("span", { key: "r", className: "lkb-status" }, "实验室回测 · 毛收益 · " + summaryText(form, techCount))
      ]),
      h("div", { key: "kpi", style: { display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 10 } }, [
        h(Kpi, { key: "cum", label: "累计收益", value: fmtPct(result.cum), tone: (result.cum || 0) >= 0 ? "#e03131" : "#0f9d6e" }),
        h(Kpi, { key: "mdd", label: "最大回撤", value: fmtPct(result.mdd), tone: "#0f9d6e" }),
        h(Kpi, { key: "win", label: "胜率", value: result.win == null ? "—" : fmt(result.win, 1) + "%" }),
        h(Kpi, { key: "n", label: "交易笔数", value: String(result.n ?? "—") })
      ]),
      Object.keys(byYear).length ? h("table", { key: "year" }, [
        h("thead", { key: "h" }, h("tr", null, ["年份", "笔数", "收益"].map((x, i) => h("th", { key: i }, x)))),
        h("tbody", { key: "b" }, Object.keys(byYear).sort().map(
          (y) => h("tr", { key: y, style: { cursor: "default" } }, [
            h("td", { key: 0 }, y),
            h("td", { key: 1 }, String((byYear[y] && byYear[y].n) ?? "—")),
            h("td", { key: 2, className: trend(byYear[y] && byYear[y].pnl_pct) }, fmtPct(byYear[y] && byYear[y].pnl_pct))
          ])
        ))
      ]) : null
    ]) : null
  ]);
}

// src/client/bloggers-tab.js
var card = (key, children, style) => h("div", { key, className: "lkb-card", style: Object.assign({ padding: "10px 12px", marginBottom: 8 }, style || {}) }, children);
var title = (key, text, note) => h("div", { key, style: { display: "flex", alignItems: "baseline", gap: 8, marginBottom: 6 } }, [
  h("div", { key: "t", style: { fontSize: 12.5, fontWeight: 700 } }, text),
  note ? h("span", { key: "n", className: "lkb-status" }, note) : null
]);
var pct = (v) => typeof v === "number" && Number.isFinite(v) ? fmtPct(v) : "—";
var num = (v) => typeof v === "number" && Number.isFinite(v) ? fmt(v) : "—";
var link = (href, text) => h("a", { href, target: "_blank", rel: "noreferrer", style: { color: "var(--dsw-alias-brand-primary,#4d6bfe)", textDecoration: "none" } }, text);
function WeiboStats({ stats }) {
  const groups = [
    ["全部", stats.all],
    ["个人博主", stats.personal],
    ["媒体账号", stats.media]
  ].filter(([, v]) => v && typeof v === "object");
  if (groups.length === 0) return null;
  return h(
    "div",
    { style: { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(190px,1fr))", gap: 8 } },
    groups.map(([label, v]) => h("div", { key: label, style: { border: "1px solid var(--dsw-alias-border-l1,#e5e7eb)", borderRadius: 8, padding: "8px 10px" } }, [
      h("div", { key: "l", style: { fontSize: 11.5, opacity: 0.7, marginBottom: 4 } }, label + " · " + (v.n ?? "—") + " 条可评估"),
      h("div", { key: "w", style: { fontSize: 15, fontWeight: 700 } }, "胜率 " + pct(v.win)),
      h("div", { key: "m", className: "lkb-status" }, "均值 " + pct(v.mean) + " · 扣成本 " + pct(v.mean_net))
    ]))
  );
}
function BloggersTab({ onOpen }) {
  const [data, setData] = useState2(null);
  const [err, setErr] = useState2("");
  useEffect2(() => {
    let alive = true;
    api(API.bloggers).then((d) => {
      if (alive) setData(d);
    }).catch((e) => {
      if (alive) setErr(describeError(e));
    });
    return () => {
      alive = false;
    };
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
        h("span", { key: "d", className: "lkb-status" }, (data.total_docs || 0).toLocaleString("en-US") + " 篇跨平台语料")
      ]),
      h(
        "div",
        { key: "n", className: "lkb-status", style: { marginTop: 4 } },
        "只做汇总：微博看博主胜率与共识票，B站/知乎看方法论；贴吧正文被反爬，暂不可用。"
      )
    ]),
    card("platforms", [
      title("t", "平台覆盖"),
      h(
        "div",
        { key: "g", style: { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(180px,1fr))", gap: 8 } },
        platforms.map((p) => h("div", { key: p.key, style: { border: "1px solid var(--dsw-alias-border-l1,#e5e7eb)", borderRadius: 8, padding: "8px 10px" } }, [
          h("div", { key: "n", style: { fontSize: 13, fontWeight: 700 } }, p.name),
          h(
            "div",
            { key: "d", style: { fontSize: 18, fontWeight: 700, margin: "2px 0" } },
            (p.docs || 0).toLocaleString("en-US") + " " + (p.unit || "")
          ),
          h("div", { key: "x", className: "lkb-status", style: { lineHeight: 1.5 } }, p.note || "")
        ]))
      )
    ]),
    card("weibo", [
      title("t", "微博 · 推荐表现", "下一交易日开盘买、次日开盘卖，扣 0.369% 成本"),
      h(WeiboStats, { stats: weibo }),
      consensus.length > 0 ? h("div", { key: "cs", style: { marginTop: 8 } }, [
        h("div", { key: "l", className: "lkb-status", style: { marginBottom: 4 } }, "同一只票被几位博主同时提到（共识强度）"),
        h("table", { key: "t", className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
          h("thead", { key: "h" }, h("tr", null, ["提及人数", "样本", "胜率", "均值"].map((x) => h("th", { key: x }, x)))),
          h("tbody", { key: "b" }, (weibo.consensus_stats || []).map((r) => h("tr", { key: r.count }, [h("td", { key: 0 }, r.count + " 人"), h("td", { key: 1 }, num(r.n)), h("td", { key: 2 }, pct(r.win)), h("td", { key: 3 }, pct(r.mean))])))
        ])
      ]) : null
    ]),
    bloggers.length > 0 ? card("kol", [
      title("t", "微博 · 博主胜率榜", "n≥8 的博主，按样本数排序"),
      h("table", { key: "t", className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
        h("thead", { key: "h" }, h("tr", null, ["博主", "类型", "样本", "胜率", "均值", "扣成本"].map((x) => h("th", { key: x }, x)))),
        h("tbody", { key: "b" }, bloggers.map((b) => h("tr", { key: b.name }, [
          h("td", { key: 0 }, b.name),
          h("td", { key: 1 }, b.personal ? "个人" : "媒体"),
          h("td", { key: 2 }, num(b.n)),
          h("td", { key: 3 }, pct(b.win)),
          h("td", { key: 4 }, pct(b.mean)),
          h("td", { key: 5 }, pct(b.meanNet))
        ])))
      ])
    ]) : null,
    consensus.length > 0 ? card("daily", [
      title("t", "微博 · 每日共识票", "点股票名直接打开 K 线"),
      h("table", { key: "t", className: "lkb-table", style: { width: "100%", fontSize: 12 } }, [
        h("thead", { key: "h" }, h("tr", null, ["日期", "股票", "提及博主数", "博主"].map((x) => h("th", { key: x }, x)))),
        h("tbody", { key: "b" }, consensus.map((r, i) => h("tr", { key: r.date + r.code + i }, [
          h("td", { key: 0 }, r.date),
          h("td", { key: 1 }, [
            h("span", { key: "n", className: "lkb-name", style: { cursor: onOpen ? "pointer" : "default" }, onClick: () => onOpen && onOpen(r.code, r.name) }, r.name || r.code),
            h("span", { key: "c", className: "lkb-code" }, " " + r.code)
          ]),
          h("td", { key: 2 }, r.count + " 人"),
          h("td", { key: 3, style: { opacity: 0.75 } }, (r.bloggers || []).join("、"))
        ])))
      ])
    ]) : null,
    bili.length > 0 ? card("bili", [
      title("t", "B 站 · 热门视频", "按播放量排序；仅作方法论参考"),
      h("div", { key: "l", style: { display: "flex", flexDirection: "column", gap: 6 } }, bili.map((v, i) => h("div", { key: i, style: { display: "flex", gap: 8, alignItems: "baseline" } }, [
        h("span", { key: "p", className: "lkb-status", style: { minWidth: 54 } }, (v.play || 0).toLocaleString("en-US") + " 播"),
        h("span", { key: "t", style: { flex: 1, minWidth: 0 } }, link(v.url, v.title || v.url)),
        h("span", { key: "a", className: "lkb-status" }, v.author + (v.date ? " · " + v.date : ""))
      ])))
    ]) : null,
    zhihu.length > 0 ? card("zhihu", [
      title("t", "知乎 · 高赞长文", "按赞同数排序"),
      h("div", { key: "l", style: { display: "flex", flexDirection: "column", gap: 8 } }, zhihu.map((z, i) => h("div", { key: i }, [
        h("div", { key: "h", style: { display: "flex", gap: 8, alignItems: "baseline" } }, [
          h("span", { key: "v", className: "lkb-status", style: { minWidth: 54 } }, (z.votes || 0) + " 赞"),
          h("span", { key: "q", style: { flex: 1, minWidth: 0, fontWeight: 600 } }, link(z.url, z.question || "（无标题）")),
          h("span", { key: "a", className: "lkb-status" }, z.author)
        ]),
        h("div", { key: "e", className: "lkb-status", style: { marginLeft: 62, lineHeight: 1.5 } }, z.excerpt || "")
      ])))
    ]) : null,
    keywords.length > 0 ? card("kw", [
      title("t", "跨平台高频关键词", "按出现文档数；只代表讨论热度，不是收益证据"),
      h("div", { key: "c", className: "lkb-chipRow" }, keywords.map((k) => h("span", { key: k.word, className: "lkb-chip", title: k.count + " 篇" }, k.word + " " + k.count)))
    ]) : null
  ]);
}

// src/client/settings.js
var THEME_OPTIONS = [
  { key: "system", label: "跟随系统" },
  { key: "light", label: "浅色" },
  { key: "dark", label: "深色" }
];
var PROVIDERS = [
  { key: "deepseek", label: "DeepSeek", api: "openai", baseUrl: "https://api.deepseek.com/v1", models: ["deepseek-chat", "deepseek-reasoner"] },
  { key: "openai", label: "OpenAI", api: "openai", baseUrl: "https://api.openai.com/v1", models: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "o3-mini"] },
  { key: "anthropic", label: "Anthropic Claude", api: "anthropic", baseUrl: "https://api.anthropic.com", models: ["claude-3-5-sonnet-latest", "claude-3-5-haiku-latest", "claude-3-7-sonnet-latest", "claude-sonnet-4-20250514"] },
  { key: "moonshot", label: "Moonshot Kimi", api: "openai", baseUrl: "https://api.moonshot.cn/v1", models: ["moonshot-v1-8k", "moonshot-v1-32k", "kimi-k2-0711-preview"] },
  { key: "zhipu", label: "智谱 GLM", api: "openai", baseUrl: "https://open.bigmodel.cn/api/paas/v4", models: ["glm-4-flash", "glm-4-air", "glm-4-plus", "glm-4.5"] },
  { key: "qwen", label: "通义千问", api: "openai", baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1", models: ["qwen-turbo", "qwen-plus", "qwen-flash", "qwen-max"] },
  { key: "bai", label: "b.ai", api: "openai", baseUrl: "https://api.b.ai/v1", models: ["mimo-v2.5", "qwen3.8-flash"] },
  { key: "custom", label: "自定义", api: "openai", baseUrl: "", models: [] }
];
function providerByBaseUrl(baseUrl) {
  const b = String(baseUrl ?? "").trim().replace(/\/+$/, "");
  if (b === "") return null;
  return PROVIDERS.find((p) => p.baseUrl.replace(/\/+$/, "") === b) ?? null;
}
function SettingsDialog({ onClose }) {
  const [theme, setThemeState] = useState2(getTheme());
  const [provider, setProvider] = useState2("custom");
  const [protocol, setProtocol] = useState2("openai");
  const [baseUrl, setBaseUrl] = useState2("");
  const [model, setModel] = useState2("");
  const [modelOptions, setModelOptions] = useState2([]);
  const [apiKey, setApiKey] = useState2("");
  const [maskedKey, setMaskedKey] = useState2("");
  const [saving, setSaving] = useState2(false);
  const [fetching, setFetching] = useState2(false);
  const [msg, setMsg] = useState2("");
  useEffect2(() => {
    const c = getAnalysisConfig();
    const p = providerByBaseUrl(c.baseUrl);
    setBaseUrl(c.baseUrl);
    setModel(c.model);
    setMaskedKey(c.maskedKey);
    setProtocol(c.api === "anthropic" ? "anthropic" : c.api === "responses" ? "responses" : "openai");
    setApiKey("");
    setMsg("");
    if (p !== null) {
      setProvider(p.key);
      setModelOptions(p.models.includes(c.model) ? p.models : [...p.models, c.model]);
    } else {
      setProvider("custom");
      setModelOptions(c.model !== "" ? [c.model] : []);
    }
  }, []);
  useEffect2(() => {
    const onKey = (e) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      e.preventDefault();
      onClose();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onClose]);
  const onProvider = (key) => {
    setProvider(key);
    const p = PROVIDERS.find((x) => x.key === key);
    setProtocol(p?.api ?? "openai");
    setBaseUrl(p?.baseUrl ?? "");
    setModelOptions(p?.models ?? []);
    setModel("");
  };
  const onBaseUrl = (v) => {
    setBaseUrl(v);
    const p = providerByBaseUrl(v);
    if (p !== null) {
      setProvider(p.key);
      setProtocol(p.api);
    } else {
      setProvider("custom");
    }
  };
  const fetchModels = () => {
    const b = baseUrl.trim();
    if (b === "" || !/^https?:\/\//i.test(b)) {
      setMsg("请先填写正确的 API 地址");
      return;
    }
    setFetching(true);
    setMsg("");
    api(API.analysisModels, { method: "POST", body: { baseUrl: b, apiKey: apiKey.trim(), api: protocol } }).then((d) => {
      const list = (d?.models ?? []).filter((x) => typeof x === "string" && x !== "");
      if (list.length > 0) {
        setModelOptions(list);
        setMsg(`已获取 ${list.length} 个模型`);
      } else {
        setMsg("未获取到模型列表");
      }
    }).catch((e) => setMsg(describeError(e))).finally(() => setFetching(false));
  };
  const save = () => {
    const b = baseUrl.trim();
    const m = model.trim();
    if (b === "" || m === "") {
      setMsg("API 地址与模型名不能为空");
      return;
    }
    setSaving(true);
    setMsg("");
    saveAnalysisConfig({ baseUrl: b, apiKey: apiKey.trim(), model: m, api: protocol }).then((d) => {
      setMaskedKey(d?.apiKey ?? "");
      setApiKey("");
      setMsg(d?.written === false ? "保存失败：配置未能写入，请重试" : "已保存");
    }).catch((e) => setMsg(describeError(e))).finally(() => setSaving(false));
  };
  return h(
    "div",
    {
      className: "lkb_settingsMask",
      onMouseDown: (e) => e.stopPropagation(),
      onClick: (e) => {
        if (e.target === e.currentTarget) onClose();
      }
    },
    h(
      "div",
      { className: "lkb_settingsBox", role: "dialog", "aria-label": "全局设置" },
      h(
        "div",
        { className: "lkb-settingsHead" },
        h("span", { className: "lkb-settingsTitle" }, "⚙️ 全局设置 · AI 模型"),
        h("button", { className: "lkb_close", title: "关闭", onClick: onClose }, "✕")
      ),
      h(
        "div",
        { className: "lkb-settingsBody" },
        h(
          "div",
          { className: "lkb-settingsSection" },
          h("div", { className: "lkb-settingsSectionTitle" }, "主题"),
          h(
            "div",
            { className: "lkb-seg", role: "radiogroup", "aria-label": "主题" },
            THEME_OPTIONS.map(
              (t) => h(
                "button",
                {
                  key: t.key,
                  type: "button",
                  className: "lkb-segBtn",
                  "data-active": theme === t.key ? "true" : "false",
                  onClick: () => {
                    setTheme(t.key);
                    setThemeState(t.key);
                  }
                },
                t.label
              )
            )
          )
        ),
        h("div", { className: "lkb-settingsDivider" }),
        h("div", { className: "lkb-settingsSectionTitle" }, "AI 模型"),
        h(
          "div",
          { className: "lkb-anField", style: { marginBottom: 10 } },
          h("div", { className: "lkb-anLabel" }, "模型服务商"),
          h(
            "select",
            { className: "lkb-input", value: provider, onChange: (e) => onProvider(e.target.value) },
            PROVIDERS.map((p) => h("option", { key: p.key, value: p.key }, p.label))
          )
        ),
        h(
          "div",
          { className: "lkb-anField", style: { marginBottom: 10 } },
          h("div", { className: "lkb-anLabel" }, "API 协议（切服务商自动填，也可手动改）"),
          h(
            "select",
            { className: "lkb-input", value: protocol, onChange: (e) => setProtocol(e.target.value) },
            h("option", { value: "openai" }, "OpenAI 兼容（/chat/completions）"),
            h("option", { value: "responses" }, "OpenAI Responses（/v1/responses）"),
            h("option", { value: "anthropic" }, "Anthropic 原生（/v1/messages）")
          )
        ),
        h(
          "div",
          { className: "lkb-anField", style: { marginBottom: 10 } },
          h("div", { className: "lkb-anLabel" }, "API 地址（可改）"),
          h("input", {
            className: "lkb-input",
            value: baseUrl,
            onInput: (e) => onBaseUrl(e.target.value),
            placeholder: "https://api.deepseek.com/v1",
            spellcheck: "false"
          })
        ),
        h(
          "div",
          { className: "lkb-anField", style: { marginBottom: 10 } },
          h("div", { className: "lkb-anLabel" }, "模型（下拉选择或直接输入）"),
          h(
            "div",
            { className: "lkb-anModelRow" },
            h("input", {
              className: "lkb-input",
              value: model,
              onInput: (e) => setModel(e.target.value),
              placeholder: "选择或输入模型名",
              list: "lkb-model-list",
              spellcheck: "false"
            }),
            h("datalist", { id: "lkb-model-list" }, modelOptions.map((m) => h("option", { key: m, value: m }))),
            h("button", { className: "lkb-btnGhost", onClick: fetchModels, disabled: fetching }, fetching ? "获取中…" : "获取模型")
          )
        ),
        h(
          "div",
          { className: "lkb-anField" },
          h("div", { className: "lkb-anLabel" }, "API 密钥（留空则不修改已存密钥）"),
          h("input", {
            className: "lkb-input",
            type: "password",
            value: apiKey,
            onInput: (e) => setApiKey(e.target.value),
            placeholder: maskedKey !== "" ? "已设置（留空保持不变）" : "sk-…",
            autocomplete: "off"
          })
        ),
        h(
          "div",
          { className: "lkb-settingsActions" },
          h("button", { className: "lkb-btn", onClick: save, disabled: saving }, saving ? "保存中…" : "保存"),
          h("button", { className: "lkb-btnGhost", onClick: onClose }, "关闭"),
          msg === "" ? null : h("span", { className: "lkb-status" }, msg)
        )
      )
    )
  );
}

// src/client/detail.js
var UP_COLOR = "#e03131";
var DOWN_COLOR = "#0f9d6e";
var MA_DEFS = [
  { n: 5, color: "#e8590c" },
  { n: 10, color: "#4263eb" },
  { n: 20, color: "#9c36b5" }
];
function maSeries(closes, n) {
  const out = new Array(closes.length).fill(null);
  let sum = 0;
  for (let i = 0; i < closes.length; i++) {
    sum += closes[i];
    if (i >= n) sum -= closes[i - n];
    if (i >= n - 1) out[i] = sum / n;
  }
  return out;
}
function srLevels(klines, idx) {
  const L = 2;
  const win = klines.slice(Math.max(0, idx - 59), idx + 1);
  const m = win.length;
  const cur = klines[idx];
  let res = null;
  let sup = null;
  for (let i = L; i < m - L; i++) {
    let isH = true;
    let isL = true;
    for (let j = i - L; j <= i + L; j++) {
      if (j === i) continue;
      if (win[j].high >= win[i].high) isH = false;
      if (win[j].low <= win[i].low) isL = false;
    }
    if (isH && win[i].high > cur.close && (res === null || win[i].high < res)) res = win[i].high;
    if (isL && win[i].low < cur.close && (sup === null || win[i].low > sup)) sup = win[i].low;
  }
  if (m >= 2) {
    const p = win[m - 2];
    const pp = (p.high + p.low + p.close) / 3;
    if (res === null) res = 2 * pp - p.low;
    if (sup === null) sup = 2 * pp - p.high;
  }
  if (res === null || res <= cur.close) res = Math.max(...win.map((b) => b.high));
  if (sup === null || sup >= cur.close) sup = Math.min(...win.map((b) => b.low));
  return { res, sup };
}
function shortDate(d) {
  const s = String(d ?? "");
  if (s.includes("-")) return s.slice(5);
  if (/^\d{12}$/.test(s)) return `${s.slice(4, 6)}-${s.slice(6, 8)} ${s.slice(8, 10)}:${s.slice(10, 12)}`;
  return s;
}
function priceAxisTicks(min, max, top, height, count = 4) {
  const out = [];
  const steps = Math.max(1, Math.floor(count) - 1);
  for (let k = 0; k < count; k++) {
    const frac = k / steps;
    out.push({ value: max - frac * (max - min), y: top + frac * height });
  }
  return out;
}
function KlineChart({ klines }) {
  const [hover, setHover] = useState2(null);
  const kwrapRef = useRef2(null);
  const W = 900;
  const PRICE_H = 188;
  const GAP = 10;
  const VOL_H = 52;
  const H = PRICE_H + GAP + VOL_H;
  const AXIS_W = 46;
  if (!Array.isArray(klines) || klines.length < 2) return h("div", { className: "lkb-empty" }, "暂无K线数据");
  const n = klines.length;
  const plotW = W - AXIS_W;
  const step = plotW / n;
  const xc = (i) => i * step + step / 2;
  const closes = klines.map((k) => k.close);
  const mas = MA_DEFS.map((d) => maSeries(closes, d.n));
  let min = Math.min(...klines.map((k) => k.low));
  let max = Math.max(...klines.map((k) => k.high));
  for (const series of mas) {
    for (const v of series) {
      if (v !== null) {
        if (v < min) min = v;
        if (v > max) max = v;
      }
    }
  }
  if (!(max > min)) {
    min -= 1;
    max += 1;
  }
  const pad = (max - min) * 0.06;
  min -= pad;
  max += pad;
  const py = (v) => 4 + (1 - (v - min) / (max - min)) * (PRICE_H - 8);
  const maxVol = Math.max(...klines.map((k) => k.volume)) || 1;
  const volBase = PRICE_H + GAP + VOL_H - 2;
  const vh = (v) => Math.max(1, v / maxVol * (VOL_H - 6));
  const bodyW = Math.max(1.5, Math.min(step * 0.64, 12));
  const barColor = (i) => klines[i].close >= klines[i].open ? UP_COLOR : DOWN_COLOR;
  const hi = hover === null ? n - 1 : Math.min(Math.max(hover.i, 0), n - 1);
  const hb = klines[hi];
  const hPrev = hi > 0 ? klines[hi - 1].close : hb.open;
  const hPct = hPrev ? (hb.close - hPrev) / hPrev * 100 : null;
  const sr = srLevels(klines, hi);
  const onMove = (e) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const vx = (e.clientX - rect.left) / rect.width * W;
    const i = Math.min(Math.max(Math.floor(vx / step), 0), n - 1);
    setHover({ i, x: e.clientX - rect.left, y: e.clientY - rect.top });
  };
  const gridYs = [0, 1 / 3, 2 / 3, 1].map((f) => 4 + f * (PRICE_H - 8));
  const axisTicks = priceAxisTicks(min, max, 4, PRICE_H - 8, 4);
  const ticks = [...new Set(Array.from({ length: 6 }, (_, k) => Math.round(k * (n - 1) / 5)))];
  const tipW = 168;
  const tipH = 196;
  const wrapW = kwrapRef.current !== null && kwrapRef.current.clientWidth > 0 ? kwrapRef.current.clientWidth : W;
  const tipLeft = hover === null ? 0 : hover.x + 14 + tipW > wrapW ? Math.max(0, hover.x - 14 - tipW) : hover.x + 14;
  const tipTop = hover === null ? 0 : hover.y + 14 + tipH > H ? Math.max(0, hover.y - 14 - tipH) : hover.y + 14;
  return h(
    "div",
    null,
    h(
      "div",
      { className: "lkb-kwrap", ref: kwrapRef, onMouseMove: onMove, onMouseLeave: () => setHover(null) },
      h(
        "svg",
        { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", style: { width: "100%", height: H, display: "block" } },
        gridYs.map(
          (y, gi) => h("line", { key: "g" + gi, x1: 0, x2: plotW, y1: y, y2: y, stroke: "var(--dsw-alias-border-l1,#eceef1)", strokeWidth: 0.6, vectorEffect: "non-scaling-stroke" })
        ),
        klines.map((_, i) => {
          const b = klines[i];
          const color = barColor(i);
          const x = xc(i);
          const yO = py(b.open);
          const yC = py(b.close);
          const top = Math.min(yO, yC);
          const bh = Math.max(1, Math.abs(yO - yC));
          return h(
            "g",
            { key: i },
            h("line", { x1: x, x2: x, y1: py(b.high), y2: py(b.low), stroke: color, strokeWidth: 1, vectorEffect: "non-scaling-stroke" }),
            h("rect", { x: x - bodyW / 2, y: top, width: bodyW, height: bh, fill: color })
          );
        }),
        mas.map((series, mi) => {
          const pts = [];
          for (let i = 0; i < n; i++) if (series[i] !== null) pts.push(`${xc(i).toFixed(1)},${py(series[i]).toFixed(1)}`);
          return pts.length > 1 ? h("polyline", { key: "ma" + mi, points: pts.join(" "), fill: "none", stroke: MA_DEFS[mi].color, strokeWidth: 1.1, vectorEffect: "non-scaling-stroke", opacity: 0.95 }) : null;
        }),
        h("line", {
          x1: 0,
          x2: plotW,
          y1: py(klines[n - 1].close),
          y2: py(klines[n - 1].close),
          stroke: barColor(n - 1),
          strokeDasharray: "5 4",
          strokeWidth: 0.8,
          vectorEffect: "non-scaling-stroke",
          opacity: 0.8
        }),
        h("line", { x1: 0, x2: plotW, y1: PRICE_H + GAP / 2, y2: PRICE_H + GAP / 2, stroke: "var(--dsw-alias-border-l1,#eceef1)", strokeWidth: 0.6, vectorEffect: "non-scaling-stroke" }),
        // 右侧价格轴：只画基准竖线与短刻度线。价位**文字**走下面的 HTML
        // 浮层（`.lkb-maxis`）——svg 是 preserveAspectRatio="none"，文字会被
        // 横向拉伸，MinuteChart 已经为同样的原因用了浮层，这里沿用同一套
        // 类与口径，两个图看起来才一致。
        h("line", { x1: plotW, x2: plotW, y1: 0, y2: PRICE_H, stroke: "var(--dsw-alias-border-l1,#eceef1)", strokeWidth: 0.6, vectorEffect: "non-scaling-stroke" }),
        axisTicks.map(
          (t, ti) => h("line", { key: "ax" + ti, x1: plotW, x2: plotW + 4, y1: t.y, y2: t.y, stroke: "var(--dsw-alias-border-l1,#b7bcc7)", strokeWidth: 0.6, vectorEffect: "non-scaling-stroke" })
        ),
        klines.map(
          (k, i) => h("rect", {
            key: "v" + i,
            x: xc(i) - bodyW / 2,
            y: volBase - vh(k.volume),
            width: bodyW,
            height: vh(k.volume),
            fill: barColor(i),
            opacity: 0.55
          })
        ),
        hover !== null && hover.i >= 0 && hover.i < n ? h("line", { x1: xc(hover.i), x2: xc(hover.i), y1: 2, y2: volBase, stroke: "#868e96", strokeDasharray: "4 3", strokeWidth: 0.8, vectorEffect: "non-scaling-stroke" }) : null
      ),
      // 价格轴文字浮层（HTML，避免被 svg 横向拉伸）
      h(
        "div",
        { className: "lkb-maxis" },
        axisTicks.map(
          (t, ti) => h("span", { key: "l" + ti, className: "lkb-maxL", style: { top: Math.max(10, Math.min(PRICE_H - 2, t.y)) } }, fmt(t.value))
        )
      ),
      hover === null ? null : h(
        "div",
        { className: "lkb-kTip", style: { left: tipLeft, top: tipTop } },
        h("div", { className: "tipDate" }, shortDate(hb.date)),
        h("span", null, "开"),
        h("b", null, fmt(hb.open)),
        h("span", null, "高"),
        h("b", null, fmt(hb.high)),
        h("span", null, "低"),
        h("b", null, fmt(hb.low)),
        h("span", null, "收"),
        h("b", { className: trend(hPct) }, fmt(hb.close), " ", fmtPct(hPct)),
        h("span", null, "量"),
        h("b", null, fmtVol(hb.volume)),
        mas.flatMap((series, mi) => [
          h("span", { className: "ma" + MA_DEFS[mi].n, key: "m" + MA_DEFS[mi].n }, `MA${MA_DEFS[mi].n}`),
          h("b", { key: "v" + MA_DEFS[mi].n, className: "ma" + MA_DEFS[mi].n }, series[hi] === null ? "—" : fmt(series[hi]))
        ]),
        h("span", { className: "srRes" }, "压力位"),
        h("b", { className: "srRes" }, fmt(sr.res)),
        h("span", { className: "srSup" }, "支撑位"),
        h("b", { className: "srSup" }, fmt(sr.sup))
      ),
      h(
        "div",
        { className: "lkb-kaxis" },
        ticks.map(
          (ti) => h("span", { key: ti, style: { left: `${Math.min(96, Math.max(4, xc(ti) / plotW * 100))}%` } }, shortDate(klines[ti]?.date))
        )
      )
    )
  );
}
function MinuteChart({ points, prevClose, date }) {
  const [hover, setHover] = useState2(null);
  const kwrapRef = useRef2(null);
  const W = 900;
  const PRICE_H = 188;
  const GAP = 10;
  const VOL_H = 52;
  const H = PRICE_H + GAP + VOL_H;
  if (!Array.isArray(points) || points.length < 2) return h("div", { className: "lkb-empty" }, "暂无分时数据");
  const n = points.length;
  const step = W / n;
  const xc = (i) => i * step + step / 2;
  const avg = new Array(n).fill(null);
  let sumPV = 0;
  let sumV = 0;
  for (let i = 0; i < n; i++) {
    const v = Number(points[i].volume) || 0;
    sumPV += (Number(points[i].price) || 0) * v;
    sumV += v;
    avg[i] = sumV > 0 ? sumPV / sumV : points[i].price;
  }
  const prices = points.map((p) => p.price);
  let min = Math.min(...prices, ...avg);
  let max = Math.max(...prices, ...avg);
  if (prevClose > 0) {
    if (prevClose < min) min = prevClose;
    if (prevClose > max) max = prevClose;
  }
  if (!(max > min)) {
    min -= 1;
    max += 1;
  }
  const pad = (max - min) * 0.08;
  min -= pad;
  max += pad;
  const py = (v) => 4 + (1 - (v - min) / (max - min)) * (PRICE_H - 8);
  const pctAt = (v) => prevClose > 0 ? (v - prevClose) / prevClose * 100 : null;
  const maxVol = Math.max(...points.map((p) => p.volume)) || 1;
  const volBase = PRICE_H + GAP + VOL_H - 2;
  const vh = (v) => Math.max(1, (Number(v) || 0) / maxVol * (VOL_H - 6));
  const volColor = (i) => points[i].price >= (i > 0 ? points[i - 1].price : prevClose > 0 ? prevClose : points[0].price) ? UP_COLOR : DOWN_COLOR;
  const hi = hover === null ? n - 1 : Math.min(Math.max(hover.i, 0), n - 1);
  const hb = points[hi];
  const base = prevClose > 0 ? prevClose : points[0].price;
  const hPct = base > 0 ? (hb.price - base) / base * 100 : null;
  const onMove = (e) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const i = Math.min(Math.max(Math.floor((e.clientX - rect.left) / rect.width * n), 0), n - 1);
    setHover({ i, x: e.clientX - rect.left, y: e.clientY - rect.top });
  };
  const fmtT = (t) => /^\d{4}$/.test(String(t ?? "")) ? `${String(t).slice(0, 2)}:${String(t).slice(2)}` : String(t ?? "");
  const gridYs = [0, 1 / 3, 2 / 3, 1].map((f) => 4 + f * (PRICE_H - 8));
  const yTicks = [max, (min + max) / 2, min];
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => Math.round(f * (n - 1)));
  const tipW = 150;
  const tipH = 110;
  const wrapW = kwrapRef.current !== null && kwrapRef.current.clientWidth > 0 ? kwrapRef.current.clientWidth : W;
  const tipLeft = hover === null ? 0 : hover.x + 14 + tipW > wrapW ? Math.max(0, hover.x - 14 - tipW) : hover.x + 14;
  const tipTop = hover === null ? 0 : hover.y + 14 + tipH > H ? Math.max(0, hover.y - 14 - tipH) : hover.y + 14;
  const pricePts = points.map((_, i) => `${xc(i).toFixed(1)},${py(points[i].price).toFixed(1)}`).join(" ");
  const avgPts = avg.map((v, i) => `${xc(i).toFixed(1)},${py(v).toFixed(1)}`).join(" ");
  return h(
    "div",
    null,
    h(
      "div",
      { className: "lkb-kwrap", ref: kwrapRef, onMouseMove: onMove, onMouseLeave: () => setHover(null) },
      h(
        "svg",
        { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", style: { width: "100%", height: H, display: "block" } },
        gridYs.map(
          (y, gi) => h("line", { key: "g" + gi, x1: 0, x2: W, y1: y, y2: y, stroke: "var(--dsw-alias-border-l1,#eceef1)", strokeWidth: 0.6, vectorEffect: "non-scaling-stroke" })
        ),
        prevClose > 0 ? h("line", { x1: 0, x2: W, y1: py(prevClose), y2: py(prevClose), stroke: "#868e96", strokeDasharray: "4 3", strokeWidth: 0.8, vectorEffect: "non-scaling-stroke", opacity: 0.8 }) : null,
        points.map(
          (_, i) => h("rect", {
            key: "v" + i,
            x: xc(i) - Math.max(0.8, step * 0.3),
            y: volBase - vh(points[i].volume),
            width: Math.max(1.6, step * 0.6),
            height: vh(points[i].volume),
            fill: volColor(i),
            opacity: 0.55
          })
        ),
        h("polyline", { points: pricePts, fill: "none", stroke: "#4263eb", strokeWidth: 1.2, vectorEffect: "non-scaling-stroke" }),
        h("polyline", { points: avgPts, fill: "none", stroke: "#f08c00", strokeWidth: 1.1, vectorEffect: "non-scaling-stroke", opacity: 0.95 }),
        h("line", { x1: 0, x2: W, y1: PRICE_H + GAP / 2, y2: PRICE_H + GAP / 2, stroke: "var(--dsw-alias-border-l1,#eceef1)", strokeWidth: 0.6, vectorEffect: "non-scaling-stroke" }),
        hover !== null && hover.i >= 0 && hover.i < n ? h("line", { x1: xc(hover.i), x2: xc(hover.i), y1: 2, y2: volBase, stroke: "#868e96", strokeDasharray: "4 3", strokeWidth: 0.8, vectorEffect: "non-scaling-stroke" }) : null
      ),
      h(
        "div",
        { className: "lkb-maxis" },
        yTicks.map(
          (t, ti) => h("span", { key: "l" + ti, className: "lkb-maxL", style: { top: Math.max(10, Math.min(PRICE_H - 2, py(t))) } }, fmt(t))
        ),
        prevClose > 0 ? yTicks.map(
          (t, ti) => h("span", { key: "r" + ti, className: "lkb-maxR " + trend(pctAt(t)), style: { top: Math.max(10, Math.min(PRICE_H - 2, py(t))) } }, fmtPct(pctAt(t)))
        ) : null
      ),
      hover === null ? null : h(
        "div",
        { className: "lkb-kTip", style: { left: tipLeft, top: tipTop } },
        h("div", { className: "tipDate" }, `${String(date ?? "").includes("-") ? String(date).slice(5) : String(date ?? "")} ${fmtT(hb.time)}`),
        h("span", null, "价"),
        h("b", { className: trend(hPct) }, fmt(hb.price)),
        h("span", null, "均"),
        h("b", { style: { color: "#f08c00" } }, fmt(avg[hi])),
        h("span", null, "幅"),
        h("b", { className: trend(hPct) }, fmtPct(hPct)),
        h("span", null, "量"),
        h("b", null, fmtVol(hb.volume))
      ),
      h(
        "div",
        { className: "lkb-kaxis" },
        ticks.map(
          (ti, tk) => h("span", { key: tk, style: { left: `${Math.min(96, Math.max(4, xc(ti) / W * 100))}%` } }, fmtT(points[ti]?.time))
        )
      )
    )
  );
}
function FflowChart({ rows }) {
  const [hover, setHover] = useState2(null);
  const W = 900;
  const H = 110;
  if (!Array.isArray(rows) || rows.length < 1) return null;
  const n = rows.length;
  const step = W / n;
  const xc = (i) => i * step + step / 2;
  const bw = Math.max(6, Math.min(step * 0.5, 42));
  const vals = rows.map((r) => Number(r.main) || 0);
  const maxAbs = Math.max(...vals.map(Math.abs)) || 1;
  const mid = H / 2;
  const bh = (v) => Math.max(2, Math.abs(v) / maxAbs * (mid - 8));
  const hi = hover === null ? -1 : Math.min(Math.max(hover.i, 0), n - 1);
  return h(
    "div",
    { className: "lkb-ffwrap", onMouseLeave: () => setHover(null) },
    h(
      "svg",
      { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", style: { width: "100%", height: H, display: "block" } },
      h("line", { x1: 0, x2: W, y1: mid, y2: mid, stroke: "var(--dsw-alias-border-l1,#b7bcc7)", strokeWidth: 0.8, vectorEffect: "non-scaling-stroke" }),
      rows.map((r, i) => {
        const v = vals[i];
        const hgt = bh(v);
        const up = v >= 0;
        return h("rect", {
          key: i,
          x: xc(i) - bw / 2,
          y: up ? mid - hgt : mid,
          width: bw,
          height: hgt,
          fill: up ? UP_COLOR : DOWN_COLOR,
          opacity: hi === -1 || hi === i ? 0.85 : 0.35,
          // 悬停判定放在柱子上：以前只有容器的 onMouseLeave，没有任何
          // setter 写过 hover，于是 hi 恒为 -1 —— 高亮永远是"全部亮"、
          // 下面的净流入读数永远不出现，整段是死代码。
          // 用 onMouseEnter 而不是移动事件：柱子是离散的，进入即选中，
          // 不需要按坐标反算下标（窄柱/宽间距下反算会选中相邻那天）。
          onMouseEnter: () => setHover({ i })
        });
      })
    ),
    h("div", { className: "lkb-ffaxis" }, rows.map((r, i) => h("span", { key: i, style: { left: `${Math.min(96, Math.max(4, xc(i) / W * 100))}%` } }, String(r.date ?? "").slice(5)))),
    hover === null || hi < 0 ? h("div", { className: "lkb-ffval" }, "悬停柱子查看当日主力净流入") : h("div", { className: "lkb-ffval" }, `${String(rows[hi].date ?? "").slice(5)} 主力净流入 `, h("b", { className: trend(vals[hi]) }, fmtYi(vals[hi])))
  );
}
function StockDetailWindow({ code, name, isIndex, x, y, z, onFocus, onClose, onWatched, onOpenStock }) {
  const [q, setQ] = useState2(null);
  const [klines, setKlines] = useState2([]);
  const [minute, setMinute] = useState2(null);
  const [period, setPeriod] = useState2("day");
  const [watching, setWatching] = useState2(false);
  const [fflow, setFflow] = useState2(null);
  const [f10, setF10] = useState2(null);
  const [fflowErr, setFflowErr] = useState2("");
  const [f10Err, setF10Err] = useState2("");
  const [tax, setTax] = useState2(null);
  const [taxErr, setTaxErr] = useState2("");
  const [board, setBoard] = useState2(null);
  const [boardErr, setBoardErr] = useState2("");
  const [boardLoading, setBoardLoading] = useState2(false);
  const [extraTick, setExtraTick] = useState2(0);
  const [error, setError] = useState2("");
  const [kError, setKError] = useState2("");
  const cardRef = useRef2(null);
  const [pos, setPos] = useState2({ x, y });
  useEffect2(() => {
    let alive = true;
    setError("");
    api(API.quote + `?codes=${code}`).then((d) => alive && setQ((d.quotes ?? [])[0] ?? null)).catch((e) => alive && setError(describeError(e)));
    api(API.watchlist).then((d) => alive && setWatching((d.watchlist ?? []).some((e) => e.code === code))).catch(() => {
    });
    return () => {
      alive = false;
    };
  }, [code]);
  useEffect2(() => {
    let alive = true;
    setKError("");
    if (period === "m1") {
      api(API.minute + `?code=${code}`).then((d) => {
        if (alive) {
          setMinute(d ?? null);
          setKlines([]);
        }
      }).catch((e) => {
        if (alive) {
          setMinute(null);
          setKError(describeError(e));
        }
      });
      return () => {
        alive = false;
      };
    }
    setMinute(null);
    api(API.kline + `?code=${code}&period=${period}&count=120&fq=qfq`).then((d) => {
      if (alive) setKlines(d.klines ?? []);
    }).catch((e) => {
      if (alive) {
        setKlines([]);
        setKError(describeError(e));
      }
    });
    return () => {
      alive = false;
    };
  }, [code, period]);
  useEffect2(() => {
    let alive = true;
    setFflowErr("");
    api(API.fflow + `?code=${code}&count=30`).then((d) => {
      if (alive) setFflow(d.rows ?? []);
    }).catch((e) => {
      if (alive) {
        setFflow(null);
        setFflowErr(describeError(e));
      }
    });
    return () => {
      alive = false;
    };
  }, [code, extraTick]);
  useEffect2(() => {
    let alive = true;
    setF10Err("");
    api(API.f10 + `?code=${code}`).then((d) => {
      if (alive) setF10(d.reports ?? []);
    }).catch((e) => {
      if (alive) {
        setF10(null);
        setF10Err(describeError(e));
      }
    });
    return () => {
      alive = false;
    };
  }, [code, extraTick]);
  useEffect2(() => {
    let alive = true;
    setTaxErr("");
    setTax(null);
    setBoard(null);
    setBoardErr("");
    api(API.taxonomyStock + "?code=" + encodeURIComponent(code)).then((d) => {
      if (alive) setTax(d);
    }).catch((e) => {
      if (alive) setTaxErr(describeError(e));
    });
    return () => {
      alive = false;
    };
  }, [code]);
  useTradingInterval(
    () => {
      api(API.quote + `?codes=${code}`).then((d) => setQ((d.quotes ?? [])[0] ?? null)).catch(() => {
      });
    },
    1e4,
    [code]
  );
  const openBoard = (b) => {
    if (!b || !b.key) return;
    setBoardLoading(true);
    setBoardErr("");
    setBoard(null);
    api(API.taxonomyBoard + "?key=" + encodeURIComponent(b.key)).then((d) => setBoard(d)).catch((e) => setBoardErr(describeError(e))).finally(() => setBoardLoading(false));
  };
  const taxChip = (b, label) => h("button", {
    key: b.key,
    type: "button",
    onClick: () => openBoard(b),
    style: { padding: "4px 8px", borderRadius: 6, border: "1px solid var(--dsw-alias-border-l1,#dcdfe5)", background: "transparent", cursor: "pointer", fontSize: 11.5 },
    title: "点击查看成分股和行情"
  }, label + " " + b.name + " " + fmtPct(b.changePct) + " · " + (b.n ?? "—"));
  const taxGroup = (label, arr) => arr && arr.length ? h(
    "div",
    { style: { display: "flex", gap: 5, flexWrap: "wrap", alignItems: "center", marginTop: 5 } },
    h("span", { style: { fontSize: 11.5, opacity: 0.7, minWidth: 34 } }, label),
    ...arr.map((b) => taxChip(b, ""))
  ) : null;
  const taxPanel = () => {
    if (tax === null) {
      if (taxErr === "") return null;
      return h(
        "div",
        { className: "lkb-chartBox" },
        h("div", { className: "lkb-chartTitle" }, "所属行业 / 板块 / 概念"),
        h("div", { className: "lkb-error" }, taxErr)
      );
    }
    const members = board?.members ?? [];
    const boardBox = board === null ? null : h(
      "div",
      { style: { marginTop: 8, borderTop: "1px solid var(--dsw-alias-border-l1,#e5e7eb)", paddingTop: 6 } },
      h(
        "div",
        { style: { display: "flex", gap: 8, alignItems: "center", fontSize: 12, fontWeight: 700 } },
        board.name,
        h("span", { className: trend(board.changePct), style: { fontWeight: 500 } }, fmtPct(board.changePct)),
        h("span", { style: { opacity: 0.65, fontWeight: 400 } }, "成分 " + (board.n ?? members.length)),
        h("button", { type: "button", className: "lkb-btnGhost", style: { marginLeft: "auto" }, onClick: () => setBoard(null) }, "收起")
      ),
      h(
        "div",
        { style: { maxHeight: 260, overflow: "auto", marginTop: 4 } },
        h(
          "table",
          { className: "lkb-table", style: { width: "100%", fontSize: 11 } },
          h("thead", null, h(
            "tr",
            null,
            h("th", null, "代码"),
            h("th", null, "名称"),
            h("th", null, "现价"),
            h("th", null, "涨幅"),
            h("th", null, "成交额"),
            h("th", null, "换手")
          )),
          h("tbody", null, members.map((r) => h(
            "tr",
            {
              key: r.code,
              style: { cursor: onOpenStock ? "pointer" : "default" },
              onClick: () => onOpenStock && onOpenStock(r.code, r.name)
            },
            h("td", { className: "lkb-code" }, r.code),
            h("td", null, r.name || "—"),
            h("td", null, fmt(r.price)),
            h("td", { className: trend(r.changePct) }, fmtPct(r.changePct)),
            h("td", null, fmtAmount(r.amount)),
            h("td", null, r.turnoverRate == null ? "—" : fmt(r.turnoverRate) + "%")
          )))
        )
      )
    );
    return h(
      "div",
      { className: "lkb-chartBox" },
      h("div", { className: "lkb-chartTitle" }, "所属行业 / 板块 / 概念（点击查看成分股行情 · 涨跌幅实时）"),
      // 成分名单来自插件快照（不是每日重建），涨跌幅已按成分股实时行情重算；
      // 把名单日期标出来，避免把「名单旧」误读成「涨跌幅旧」。
      h(
        "div",
        { className: "lkb-status", style: { marginBottom: 4 } },
        "成分名单数据日 " + (tax.date || "—") + " · 涨跌幅按成分股实时行情重算"
      ),
      tax.industry ? taxGroup("行业", [tax.industry]) : null,
      taxGroup("板块", tax.sectors),
      taxGroup("概念", tax.concepts),
      boardLoading ? h("div", { className: "lkb-empty" }, "成分股加载中…") : null,
      boardErr === "" ? null : h("div", { className: "lkb-error" }, boardErr),
      boardBox
    );
  };
  const toggleWatch = () => {
    api(API.watchlist + (watching ? "/remove" : "/add"), { method: "POST", body: { code, name } }).then(() => {
      setWatching(!watching);
      onWatched?.();
    }).catch(notifyFailure(watching ? "移出自选" : "加入自选"));
  };
  const onHeadDown = (e) => {
    if (e.button !== 0) return;
    if (e.target.closest("button") !== null) return;
    e.preventDefault();
    const rect = cardRef.current !== null ? cardRef.current.getBoundingClientRect() : null;
    if (rect === null) return;
    const startX = e.clientX;
    const startY = e.clientY;
    const baseLeft = rect.left;
    const baseTop = rect.top;
    const clampX = (v) => Math.max(8 - rect.width + 80, Math.min(v, window.innerWidth - 80));
    const clampY = (v) => Math.max(8, Math.min(v, window.innerHeight - 40));
    const onMove = (ev) => setPos({ x: clampX(baseLeft + ev.clientX - startX), y: clampY(baseTop + ev.clientY - startY) });
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      document.body.style.userSelect = "";
    };
    document.body.style.userSelect = "none";
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };
  const centerWindow = () => {
    const rect = cardRef.current !== null ? cardRef.current.getBoundingClientRect() : null;
    if (rect === null) return;
    setPos({
      x: Math.max(8, Math.round((window.innerWidth - rect.width) / 2)),
      y: Math.max(8, Math.round((window.innerHeight - rect.height) / 2))
    });
  };
  const item = (label, value, cls) => h("div", { className: "lkb-qItem" }, h("div", { className: "lkb-qLabel" }, label), h("div", { className: "lkb-qValue " + (cls ?? "") }, value));
  const mkt = cnMarket(String(code ?? "").slice(0, 2).toUpperCase());
  return h(
    "div",
    { className: "lkb-win", ref: cardRef, style: { left: pos.x, top: pos.y, zIndex: z }, onPointerDown: onFocus },
    h(
      "div",
      { className: "lkb_head", title: "拖动移动窗口 · 双击居中", onPointerDown: onHeadDown, onDoubleClick: centerWindow },
      h("span", { className: "lkb-headTitle" }, h("span", { className: "lkb-logo" }, "📈"), name ?? code, h("span", { className: "lkb-code" }, code), mkt === "" ? null : h("span", { className: "lkb-mktTag" }, mkt)),
      h(
        "div",
        { className: "lkb_headRight" },
        isIndex ? h("span", { className: "lkb-mktTag", title: "指数不可交易" }, "指数") : h("button", { className: "lkb-btnGhost", onClick: toggleWatch }, watching ? "★ 已自选" : "☆ 加自选"),
        h("button", { className: "lkb_close", title: "关闭", onClick: onClose }, "✕")
      )
    ),
    h(
      "div",
      { className: "lkb_body" },
      error === "" ? null : h("div", { className: "lkb-error" }, error),
      h(
        "div",
        { className: "lkb-hero" },
        h(
          "div",
          { className: "lkb-heroMain" },
          h("div", { className: "lkb-heroPrice " + trend(q?.change) }, fmt(q?.price)),
          h(
            "div",
            { className: "lkb-heroSub " + trend(q?.change) },
            h("span", null, fmtSign(q?.change)),
            h("span", null, fmtPct(q?.changePct))
          ),
          q?.time ? h("div", { className: "lkb-heroMeta" }, "更新 ", fmtTime(q.time)) : null,
          isIndex ? null : h("div", { className: "lkb-heroMeta" }, `涨停 ${fmt(q?.limitUp)} · 跌停 ${fmt(q?.limitDown)}`)
        ),
        h(
          "div",
          { className: "lkb-heroGrid" },
          item("今开", fmt(q?.open)),
          item("昨收", fmt(q?.prevClose)),
          item("最高", fmt(q?.high), "lkb-up"),
          item("最低", fmt(q?.low), "lkb-down"),
          item("成交量", q?.volume === null || q?.volume === void 0 ? "—" : fmtVol(q.volume)),
          item("成交额", q?.amount === null || q?.amount === void 0 ? "—" : fmtAmount((q?.amount ?? 0) * 1e4)),
          item("换手率", q?.turnoverRate === null || q?.turnoverRate === void 0 ? "—" : fmt(q?.turnoverRate) + "%"),
          item("量比", fmt(q?.volumeRatio)),
          item("振幅", q?.amplitude === null || q?.amplitude === void 0 ? "—" : fmt(q?.amplitude) + "%"),
          item("市盈率", fmt(q?.pe)),
          item("市净率", fmt(q?.pb)),
          item("总市值", q?.totalMv === null || q?.totalMv === void 0 ? "—" : fmt(q?.totalMv) + "亿"),
          item("流通市值", q?.floatMv === null || q?.floatMv === void 0 ? "—" : fmt(q?.floatMv) + "亿")
        )
      ),
      h(
        "div",
        { className: "lkb-chartBox" },
        taxPanel(),
        h(
          "div",
          { className: "lkb-chartTitle" },
          period === "m1" ? "当日分时（均价线为成交量加权）" : "K线（前复权）",
          h(
            "span",
            { className: "lkb-periodRow" },
            ["day", "week", "month", "m1", "m5", "m15", "m30", "m60"].map(
              (p) => h("button", { key: p, className: "lkb-period", "data-active": period === p ? "true" : "false", onClick: () => setPeriod(p) }, { day: "日K", week: "周K", month: "月K", m1: "分时", m5: "5分", m15: "15分", m30: "30分", m60: "60分" }[p])
            )
          )
        ),
        kError === "" ? null : h("div", { className: "lkb-error" }, kError),
        period === "m1" ? h(MinuteChart, { points: minute?.points, prevClose: q?.prevClose, date: minute?.date }) : h(KlineChart, { klines })
      ),
      fflow !== null && fflow.length > 0 ? h(
        "div",
        { className: "lkb-chartBox" },
        h("div", { className: "lkb-chartTitle" }, "资金流向（主力净流入柱状图，单位：亿）"),
        h(FflowChart, { rows: fflow.slice(-15) })
      ) : fflowErr === "" ? null : h(
        "div",
        { className: "lkb-chartBox" },
        h("div", { className: "lkb-chartTitle" }, "资金流向（主力净流入柱状图，单位：亿）"),
        h(
          "div",
          { className: "lkb-error" },
          fflowErr,
          h("button", { className: "lkb-btnGhost", style: { marginLeft: 8 }, onClick: () => setExtraTick((v) => v + 1) }, "重试")
        )
      ),
      fflow !== null && fflow.length > 0 ? h(
        "div",
        { className: "lkb-chartBox" },
        h("div", { className: "lkb-chartTitle" }, "资金流分明细（最近 8 日，单位：亿）"),
        h(
          "table",
          { style: { fontSize: 11 } },
          h(
            "thead",
            null,
            h("tr", null, h("th", null, "日期"), h("th", null, "主力净流入"), h("th", null, "超大单"), h("th", null, "大单"), h("th", null, "中单"), h("th", null, "小单"))
          ),
          h(
            "tbody",
            null,
            fflow.slice(-8).map(
              (r) => h(
                "tr",
                { key: r.date },
                h("td", { className: "lkb-code" }, r.date.slice(5)),
                h("td", { className: trend(r.main) }, fmtYi(r.main)),
                h("td", { className: trend(r.xl) }, fmtYi(r.xl)),
                h("td", { className: trend(r.big) }, fmtYi(r.big)),
                h("td", { className: trend(r.middle) }, fmtYi(r.middle)),
                h("td", { className: trend(r.small) }, fmtYi(r.small))
              )
            )
          )
        )
      ) : null,
      f10 !== null && f10.length > 0 ? h(
        "div",
        { className: "lkb-chartBox" },
        h("div", { className: "lkb-chartTitle" }, "财务摘要（F10 · 最新报告期在前）"),
        h(
          "table",
          { style: { fontSize: 11 } },
          h(
            "thead",
            null,
            h("tr", null, h("th", null, "报告期"), h("th", null, "营收(亿)"), h("th", null, "同比"), h("th", null, "归母净利(亿)"), h("th", null, "同比"), h("th", null, "ROE"), h("th", null, "毛利率"), h("th", null, "负债率"), h("th", null, "EPS(元)"))
          ),
          h(
            "tbody",
            null,
            f10.map(
              (r) => h(
                "tr",
                { key: r.period },
                h("td", { className: "lkb-code" }, r.period),
                h("td", null, fmtYi(r.revenue)),
                h("td", { className: trend(r.revenueYoy) }, fmtPct(r.revenueYoy)),
                h("td", null, fmtYi(r.profit)),
                h("td", { className: trend(r.profitYoy) }, fmtPct(r.profitYoy)),
                h("td", null, fmt(r.roe) + "%"),
                h("td", null, fmt(r.grossMargin) + "%"),
                h("td", null, fmt(r.debtRatio) + "%"),
                h("td", null, fmt(r.eps))
              )
            )
          )
        )
      ) : f10Err === "" ? null : h(
        "div",
        { className: "lkb-chartBox" },
        h("div", { className: "lkb-chartTitle" }, "财务摘要（F10 · 最新报告期在前）"),
        h(
          "div",
          { className: "lkb-error" },
          f10Err,
          h("button", { className: "lkb-btnGhost", style: { marginLeft: 8 }, onClick: () => setExtraTick((v) => v + 1) }, "重试")
        )
      )
    )
  );
}

// src/client/panel.js
var TABS = [
  { key: "indices", label: "大盘" },
  { key: "market", label: "行情" },
  { key: "watchlist", label: "自选" },
  // 选股 Tab 已并入「策略」实验室（同一入口心智：参数化跑本地策略/选股）；
  // 原 screener-tab.js 源码保留未删，需要时可把 import 与 TABS 行加回来。
  // QuantTab 的实现与下面的渲染分支保留，随时可以换回来或并列出现。
  { key: "strategy", label: "策略" },
  { key: "bloggers", label: "博主" },
  { key: "news", label: "快讯" },
  { key: "analysis", label: "分析" }
];
var TAB_ICONS = {
  // 大盘：柱状图（指数概览）
  indices: [
    ["path", { d: "M3 3v16.5A1.5 1.5 0 0 0 4.5 21H21" }],
    ["path", { d: "M17.5 18V10" }],
    ["path", { d: "M12.5 18V6" }],
    ["path", { d: "M7.5 18v-5" }]
  ],
  // 行情：K 线（报价板）
  market: [
    ["path", { d: "M8 3v2.5" }],
    ["rect", { x: 5.75, y: 5.5, width: 4.5, height: 8, rx: 1 }],
    ["path", { d: "M8 13.5V17" }],
    ["path", { d: "M16 6v2" }],
    ["rect", { x: 13.75, y: 8, width: 4.5, height: 9, rx: 1 }],
    ["path", { d: "M16 17v3" }]
  ],
  // 自选：五角星
  star: [["path", { d: "M12 3.6l2.6 5.27 5.82.85-4.21 4.1.99 5.78L12 16.87l-5.2 2.73.99-5.78-4.21-4.1 5.82-.85z" }]],
  // 选股：漏斗筛选
  quant: [
    ["circle", { cx: 12, cy: 12, r: 7.5 }],
    ["path", { d: "M12 8.5v7" }],
    ["path", { d: "M8.5 12h7" }]
  ],
  screener: [
    ["path", { d: "M3.5 5.5h17" }],
    ["path", { d: "M6.5 12h11" }],
    ["path", { d: "M10 18.5h4" }]
  ],
  // 策略：坐标轴 + 上扬折线
  strategy: [
    ["path", { d: "M4 19V5" }],
    ["path", { d: "M4 19h16" }],
    ["path", { d: "M8 15l3.5-4 3 2.5L20 7" }]
  ],
  // 博主：对话气泡
  bloggers: [
    ["path", { d: "M4.5 6.5h15v9h-8l-4.5 3.5v-3.5h-2.5z" }],
    ["path", { d: "M8 10.5h8" }],
    ["path", { d: "M8 12.5h5" }]
  ],
  // 快讯：报纸
  news: [
    ["path", { d: "M4 5.5A1.5 1.5 0 0 1 5.5 4h9A1.5 1.5 0 0 1 16 5.5V19H5.5A1.5 1.5 0 0 1 4 17.5z" }],
    ["path", { d: "M16 9h2.5A1.5 1.5 0 0 1 20 10.5v6a2.5 2.5 0 0 1-2.5 2.5" }],
    ["path", { d: "M7 8.5h6" }],
    ["path", { d: "M7 12.5h6" }]
  ],
  // 分析：双星（AI 火花）
  analysis: [
    ["path", { d: "M12 3.5l1.9 4.35 4.35 1.9-4.35 1.9L12 16l-1.9-4.35-4.35-1.9 4.35-1.9z" }],
    ["path", { d: "M18.5 15.5l.9 2.05 2.05.9-2.05.9-.9 2.05-.9-2.05-2.05-.9 2.05-.9z" }]
  ]
};
function tabIcon(key) {
  const paths = TAB_ICONS[key] ?? [];
  return h(
    "svg",
    {
      viewBox: "0 0 24 24",
      fill: "none",
      stroke: "currentColor",
      strokeWidth: 1.8,
      strokeLinecap: "round",
      strokeLinejoin: "round",
      focusable: "false"
    },
    paths.map(([tag, attrs], i) => h(tag, { key: i, ...attrs }))
  );
}
function topWindow(list) {
  let top = null;
  for (const w of list) if (top === null || (w.z ?? 0) >= (top.z ?? 0)) top = w;
  return top;
}
function QuantBoxPanel({ onClose }) {
  const [tab, setTab] = useState2("indices");
  const [wins, setWins] = useState2([]);
  const [watchCodes, setWatchCodes] = useState2([]);
  const [watchBump, setWatchBump] = useState2(0);
  const [pos, setPos] = useState2(null);
  const [settingsOpen, setSettingsOpen] = useState2(false);
  const analysisCfg2 = useAnalysisConfig();
  useEffect2(() => {
    loadAnalysisConfig();
  }, []);
  const cardRef = useRef2(null);
  const winsRef = useRef2([]);
  winsRef.current = wins;
  const zSeq = useRef2(1e4);
  const onHeadPointerDown = (e) => {
    if (e.button !== 0) return;
    if (e.target.closest("button") !== null) return;
    e.preventDefault();
    const rect = cardRef.current !== null ? cardRef.current.getBoundingClientRect() : null;
    if (rect === null) return;
    const startX = e.clientX;
    const startY = e.clientY;
    const baseLeft = rect.left;
    const baseTop = rect.top;
    const clampX = (v) => Math.max(8 - rect.width + 80, Math.min(v, window.innerWidth - 80));
    const clampY = (v) => Math.max(8, Math.min(v, window.innerHeight - 40));
    const onMove = (ev) => setPos({ x: clampX(baseLeft + ev.clientX - startX), y: clampY(baseTop + ev.clientY - startY) });
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      document.body.style.userSelect = "";
    };
    document.body.style.userSelect = "none";
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };
  const resetPos = () => setPos(null);
  const Z_MAX = 2147483644;
  const bumpZ = () => {
    if (zSeq.current < Z_MAX) zSeq.current += 1;
    return zSeq.current;
  };
  const openStock = useCallback2((rawCode, rawName) => {
    const code = normCode(rawCode ?? "");
    if (!/^(sh|sz|bj)\d{6}$/.test(code)) return;
    const name = rawName ?? rawCode;
    const isIndex = /^(sh000|sz399|sh899|bj899)/.test(code);
    setWins((prev) => {
      const exist = prev.find((w) => w.code === code);
      const z = bumpZ();
      if (exist) return prev.map((w) => w.id === exist.id ? { ...w, z: zSeq.current } : w);
      const k = prev.length % 6;
      const wx = Math.max(8, Math.round((window.innerWidth - 760) / 2)) + k * 28;
      const wy = Math.max(8, Math.round((window.innerHeight - 620) / 2)) + k * 26;
      return [
        ...prev,
        {
          id: `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`,
          code,
          name,
          isIndex,
          x: wx,
          y: wy,
          z
        }
      ];
    });
  }, []);
  const focusWin = (id) => setWins((prev) => {
    const zz = bumpZ();
    return prev.map((w) => w.id === id ? { ...w, z: zz } : w);
  });
  const closeWin = (id) => setWins((prev) => prev.filter((w) => w.id !== id));
  const closeTopWin = () => setWins((prev) => {
    const top = topWindow(prev);
    return top === null ? prev : prev.filter((w) => w.id !== top.id);
  });
  const bumpWatch = () => setWatchBump((v) => v + 1);
  const [confirmReq, setConfirmReq] = useState2(null);
  const [toasts, setToasts] = useState2([]);
  const dismissToast = useCallback2((id) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);
  useEffect2(() => {
    return onToast((toast) => {
      setToasts((prev) => [...prev.slice(-3), toast]);
      setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== toast.id)), 1e4);
    });
  }, []);
  useEffect2(() => {
    const fn = (req) => setConfirmReq(req);
    confirmListeners.add(fn);
    return () => confirmListeners.delete(fn);
  }, []);
  useEffect2(() => {
    return () => {
      closeConfirm(false);
    };
  }, []);
  useEffect2(() => {
    const onKey = (e) => {
      if (e.key !== "Escape") return;
      const t = e.target;
      if (t !== null && t !== void 0 && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable)) return;
      if (winsRef.current.length > 0) {
        const top = topWindow(winsRef.current);
        if (top === null) return;
        setWins((prev) => prev.filter((w) => w.id !== top.id));
      } else onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  useEffect2(() => {
    let alive = true;
    const refresh = () => api(API.watchlist).then((d) => {
      if (alive) setWatchCodes((d.watchlist ?? []).map((e) => normCode(e.code)));
    }).catch(() => {
    });
    refresh();
    const timer = setInterval(refresh, 2e4);
    window.addEventListener("quantbox:watchlist-changed", refresh);
    return () => {
      alive = false;
      clearInterval(timer);
      window.removeEventListener("quantbox:watchlist-changed", refresh);
    };
  }, []);
  const [_clockTick, setClockTick] = useState2(0);
  useInterval(() => setClockTick((v) => (v + 1) % 1e6), 30 * 1e3);
  const onTabKeyDown = (e) => {
    const { key } = e;
    if (key !== "ArrowLeft" && key !== "ArrowRight" && key !== "Home" && key !== "End") return;
    e.preventDefault();
    const from = TABS.findIndex((t) => t.key === tab);
    const to = key === "Home" ? 0 : key === "End" ? TABS.length - 1 : key === "ArrowLeft" ? (from - 1 + TABS.length) % TABS.length : (from + 1) % TABS.length;
    setTab(TABS[to].key);
    const nodes = e.currentTarget.querySelectorAll("button.lkb_tab");
    if (nodes[to] !== void 0) nodes[to].focus();
  };
  const tabBadge = (key) => key === "watchlist" && watchCodes.length > 0 ? watchCodes.length : null;
  const mkt = marketOpenLabel();
  const body = tab === "indices" ? h(IndicesTab, { onOpen: openStock }) : tab === "market" ? h(MarketTab, { onOpen: openStock, watchCodes }) : tab === "watchlist" ? h(WatchlistTab, { onOpen: openStock, bump: watchBump }) : tab === "strategy" ? h(StrategyTab, { onOpen: openStock }) : tab === "bloggers" ? h(BloggersTab, { onOpen: openStock }) : tab === "quant" ? h(QuantTab, { onOpen: openStock }) : tab === "analysis" ? h(AnalysisTab, { onOpen: openStock, configured: analysisCfg2.configured, onOpenSettings: () => setSettingsOpen(true) }) : h(NewsTab, { onOpen: openStock });
  return h(
    "div",
    {
      className: "lkb_overlay",
      onClick: (e) => {
        if (e.target !== e.currentTarget) return;
        if (winsRef.current.length > 0) closeTopWin();
        else onClose();
      }
    },
    h(
      "div",
      {
        ref: cardRef,
        className: "lkb_card",
        style: pos === null ? { left: "50%", top: "50%", transform: "translate(-50%,-50%)" } : { left: pos.x, top: pos.y }
      },
      h(
        "div",
        { className: "lkb_head", title: "拖动移动窗口 · 双击复位", onPointerDown: onHeadPointerDown, onDoubleClick: resetPos },
        h("span", { className: "lkb-headTitle" }, h("span", { className: "lkb-logo" }, "📈"), "量化看盘"),
        h(
          "div",
          { className: "lkb_headRight" },
          h("span", { className: "lkb_mktStatus", "data-open": mkt.open ? "true" : "false", title: calendarHint() }, mkt.label),
          h("button", { className: "lkb_settingsBtn", title: "全局设置", onClick: () => setSettingsOpen(true) }, "⚙️"),
          h("button", { className: "lkb_close", title: "关闭", onClick: onClose }, "✕")
        )
      ),
      h(
        "div",
        { className: "lkb_tabBar", role: "tablist", "aria-label": "量化看盘面板", onKeyDown: onTabKeyDown },
        h(
          "div",
          { className: "lkb_tabTrack" },
          TABS.map((t) => {
            const active = tab === t.key;
            const badge = tabBadge(t.key);
            return h(
              "button",
              {
                key: t.key,
                type: "button",
                className: "lkb_tab",
                id: `lkb-tab-${t.key}`,
                role: "tab",
                title: t.label,
                "aria-selected": active ? "true" : "false",
                "aria-controls": "lkb-tabpanel",
                tabIndex: active ? 0 : -1,
                "data-active": active ? "true" : "false",
                onClick: () => setTab(t.key)
              },
              h("span", { className: "lkb_tabIcon", "aria-hidden": "true" }, tabIcon(t.key)),
              h("span", { className: "lkb_tabLabel" }, t.label),
              badge === null ? null : h("span", { className: "lkb_tabBadge" }, String(badge))
            );
          })
        )
      ),
      h(
        "div",
        { className: "lkb_body", id: "lkb-tabpanel", role: "tabpanel", "aria-labelledby": `lkb-tab-${tab}` },
        h("div", { key: tab, className: "lkb_tabPanelIn" }, body)
      ),
      h(
        "div",
        { className: "lkb_foot" },
        h("span", null, "数据来源：腾讯财经 / 新浪财经 / 东方财富 / 金十数据"),
        h("span", null, "仅供研究参考，不构成投资建议。股市有风险，入市需谨慎。")
      )
    ),
    wins.map(
      (w) => h(StockDetailWindow, {
        key: w.id,
        code: w.code,
        name: w.name,
        isIndex: w.isIndex,
        x: w.x,
        y: w.y,
        z: w.z,
        onFocus: () => focusWin(w.id),
        onClose: () => closeWin(w.id),
        onWatched: bumpWatch,
        onOpenStock: openStock
      })
    ),
    settingsOpen ? h(SettingsDialog, { onClose: () => setSettingsOpen(false) }) : null,
    confirmReq === null ? null : h(ConfirmDialog, { text: confirmReq.text }),
    h(ToastStack, { toasts, onDismiss: dismissToast })
  );
}
function mountPanel() {
  let root;
  let container;
  const close = () => {
    if (root === void 0) return;
    root.unmount();
    root = void 0;
    container?.remove();
    container = void 0;
  };
  const open = () => {
    if (root !== void 0) return;
    container = document.createElement("div");
    container.dataset.dshLeekboxView = "";
    container.dataset.dshPlugin = "quantbox";
    document.body.appendChild(container);
    root = (0, import_client.createRoot)(container);
    root.render(h(QuantBoxPanel, { onClose: close }));
  };
  const toggle = () => {
    if (root !== void 0) close();
    else open();
  };
  return { toggle, open, close, dispose: close };
}

// src/client/sidebar.js
function sidebarRoot() {
  const column = document.querySelector('[data-pane="sidebar"], [class*="sidebarCol"]');
  if (column === null) return void 0;
  return column.querySelector('[class*="logoRow"]')?.parentElement ?? column.firstElementChild;
}
function newSessionButton(root) {
  const nested = root.querySelector('button[class*="newSession"]');
  if (nested !== null) return nested;
  for (const child of root.children) if (child.tagName === "BUTTON") return child;
}
function createEntry(options) {
  const entry = document.createElement("button");
  entry.type = "button";
  entry.setAttribute(options.rowAttribute, "");
  if (options.plugin !== void 0) {
    entry.setAttribute("data-dsh-plugin", options.plugin);
    entry.setAttribute("data-dsh-part", "sidebar-entry");
  }
  entry.className = options.css["entry"] ?? "";
  entry.setAttribute("aria-label", options.label());
  if (options.tooltip !== void 0) entry.setAttribute("title", options.tooltip());
  entry.innerHTML = '<span class="' + (options.css["entryIcon"] ?? "") + '">' + options.icon + '</span><span class="' + (options.css["entryLabel"] ?? "") + '">' + options.label() + "</span>";
  entry.addEventListener("click", options.onToggle);
  return entry;
}
function placeEntry(root, entry, options) {
  const button = newSessionButton(root);
  if (button === void 0) return false;
  if (entry.parentElement !== root) {
    const row = button.closest('[class*="logoRow"]');
    const base = row !== null && row.parentElement === root ? row : button;
    const family = Array.from(root.children).filter((el) => el instanceof HTMLElement && el.matches(options.familySelectors.join(", ")));
    const anchor = options.position === "before" ? family.length > 0 ? family[0] : base.nextElementSibling : family.length > 0 ? family[family.length - 1].nextElementSibling : base.nextElementSibling;
    root.insertBefore(entry, anchor);
  }
  return true;
}
function mountSidebarEntry(options) {
  if (typeof document !== "undefined" && document.querySelector(options.rowSelector) !== null) return () => {
  };
  const entry = createEntry(options);
  let root;
  let placed = false;
  const tryPlace = () => {
    if (root !== void 0 && !root.isConnected) {
      rootObserver.disconnect();
      root = void 0;
      placed = false;
    }
    if (placed) {
      if (document.body.contains(entry)) return;
      rootObserver.disconnect();
      root = void 0;
      placed = false;
    }
    root ??= sidebarRoot();
    if (root === void 0) return;
    placed = placeEntry(root, entry, options);
    if (placed) rootObserver.observe(root, { childList: true, subtree: true });
  };
  const waitObserver = new MutationObserver(() => {
    tryPlace();
  });
  waitObserver.observe(document.body, { childList: true, subtree: true });
  const rootObserver = new MutationObserver(() => {
    if (root === void 0 || !root.isConnected) {
      placed = false;
      tryPlace();
      return;
    }
    if (!root.contains(entry)) placed = placeEntry(root, entry, options);
  });
  tryPlace();
  return () => {
    waitObserver.disconnect();
    rootObserver.disconnect();
    entry.remove();
  };
}

// src/client/entry.js
var inject = [];
var ENTRY_CSS = {
  entry: "lkb_entry",
  entryIcon: "lkb_entryIcon",
  entryLabel: "lkb_entryLabel"
};
var ICON = "📈";
var ENTRY_SELECTOR = "[data-dsh-quantbox-entry]";
function apply(ctx) {
  const panel = mountPanel();
  const sessionClock = startSessionClock();
  const themeClock = startThemeClock();
  const alertWatcher = mountAlertWatcher();
  const disposers = [];
  try {
    disposers.push(
      mountSidebarEntry({
        rowAttribute: "data-dsh-quantbox-entry",
        rowSelector: ENTRY_SELECTOR,
        plugin: "quantbox",
        icon: ICON,
        css: ENTRY_CSS,
        label: () => "量化看盘",
        tooltip: () => "量化看盘：A股行情 / 策略 / 自选 / 7×24快讯",
        onToggle: () => panel.toggle(),
        position: "after",
        familySelectors: ["[data-dsh-taskboard-entry]", "[data-dsh-ssh-entry]", "[data-dsh-skill-explorer-entry]", "[data-dsh-quantbox-entry]"]
      })
    );
    disposers.push(() => alertWatcher.dispose());
    disposers.push(() => sessionClock());
    disposers.push(() => themeClock());
    disposers.push(() => panel.dispose());
  } catch (error) {
    console.warn("[quantbox] mount failed:", error);
  }
  ctx.effect(
    () => () => {
      for (const dispose of disposers.splice(0)) dispose();
    },
    "quantbox: ui mounts"
  );
}
		return module.exports;
	},
});
