import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const src = readFileSync("web_dashboard/app.js", "utf8");
const start = src.indexOf("function renderExecSummary(");
const end = src.indexOf("function renderAlerts(", start);

function render(data) {
  const box = () => ({ classList: { add() {}, remove() {} }, querySelectorAll: () => [] });
  const sandbox = {
    state: { payload: data }, els: { kpis: box(), execSummary: box() },
    t: String, money: (v) => `¥${v}`, number: String, escapeHtml: String,
    decimalFmt: { format: String }, percentFmt: new Intl.NumberFormat("en", { style: "percent" }),
  };
  vm.runInNewContext(`${src.slice(start, end)}\nrenderKpis(state.payload.kpis); renderExecSummary(state.payload);`, sandbox);
  return sandbox.els;
}

test("missing loss has no zero amount or healthy loss signal", () => {
  const els = render({ kpis: { revenue: 123, loss: null }, metricQuality: { loss: { status: "missing" } } });
  assert.match(els.kpis.innerHTML, /缺少报表/);
  assert.match(els.execSummary.innerHTML, /缺少报表/);
  assert.doesNotMatch(els.execSummary.innerHTML, /健康区间|报损累计/);
});

test("valid zero loss and unavailable sales are distinguished", () => {
  const els = render({
    kpis: { revenue: null, orders: null, avgTicket: null, loss: 0 },
    metricQuality: {
      revenue: { status: "invalid" }, orders: { status: "invalid" },
      avgTicket: { status: "invalid" }, loss: { status: "empty" },
    },
  });
  assert.match(els.kpis.innerHTML, /数据异常/);
  assert.doesNotMatch(els.execSummary.innerHTML, /当期实收 <strong>¥0/);
  const valid = render({
    kpis: { revenue: 100, orders: 2, avgTicket: 50, loss: 0 },
    metricQuality: { loss: { status: "empty" } },
  });
  assert.match(valid.execSummary.innerHTML, /报损累计 <strong>¥0/);
});
