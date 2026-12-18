import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync("web_dashboard/app.js", "utf8");
const start = source.indexOf("function renderKpis(");
const end = source.indexOf("function renderAlerts(", start);
assert.ok(start >= 0 && end > start);

function render(kpiDeltas) {
  const sandbox = {
    state: { payload: { kpiDeltas } },
    els: { kpis: {} },
    t: String,
    money: String,
    number: String,
    escapeHtml: String,
    decimalFmt: { format: String },
    percentFmt: new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 2 }),
  };
  vm.runInNewContext(`${source.slice(start, end)}\nrenderKpis({});`, sandbox);
  return sandbox.els.kpis.innerHTML;
}

test("unavailable KPI comparison is not shown as a zero percent delta", () => {
  const html = render({ basis: "single_day_no_prev", revenue: { delta: null, trend: "unknown" } });
  assert.match(html, /暂无可比数据/);
  assert.doesNotMatch(html, /kpi-delta flat[^<]*>[^<]*0%/);
});

test("comparison caption follows the server dates instead of hard-coding second half of month", () => {
  const html = render({
    basis: "yesterday",
    basisDate: "2026-07-01",
    revenue: { delta: 0.08, trend: "up" },
  });
  assert.match(html, /较前一日/);
  assert.doesNotMatch(html, /后半月/);
});
