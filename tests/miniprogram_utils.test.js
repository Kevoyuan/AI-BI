/**
 * Tests for the mini program utility layer.
 *
 * These modules deliberately have no WeChat runtime dependency, so the pure
 * formatting / charting logic can be verified with plain Node. Only
 * ``utils/api.js`` and ``pages/ai/ai.js`` touch ``wx.*``; those are exercised
 * inside the WeChat developer tools instead.
 */
const assert = require("node:assert/strict");
const test = require("node:test");

const format = require("../miniprogram/utils/format");
const charts = require("../miniprogram/utils/charts");
const theme = require("../miniprogram/utils/echarts_theme");

test("format.num applies zh-CN grouping and fixed digits", () => {
  assert.equal(format.num(1234567), "1,234,567");
  assert.equal(format.num(1234.567, 2), "1,234.57");
  assert.equal(format.num(null), "0");
  assert.equal(format.num("abc"), "0");
});

test("format.money prefixes the currency symbol", () => {
  assert.equal(format.money(2480), "¥2,480");
  assert.equal(format.money(0), "¥0");
});

test("format.moneyShort compresses values above ten thousand", () => {
  assert.equal(format.moneyShort(32000), "¥3.2万");
  assert.equal(format.moneyShort(9999), "¥9,999");
  assert.equal(format.moneyShort(-15000), "¥-1.5万");
});

test("format.percent treats input as a 0-1 ratio", () => {
  assert.equal(format.percent(0.062), "6.2%");
  assert.equal(format.percent(1), "100.0%");
});

test("format.percentRaw keeps an already-scaled percentage", () => {
  assert.equal(format.percentRaw(12.34), "12.3%");
});

test("format.signed only prefixes positive values", () => {
  assert.equal(format.signed(1200), "+1,200");
  assert.equal(format.signed(-300), "-300");
  assert.equal(format.signed(0), "0");
});

test("format.signedPercent scales then signs", () => {
  assert.equal(format.signedPercent(0.142), "+14.2%");
  assert.equal(format.signedPercent(-0.05), "-5.0%");
});

test("format.relativeWidth floors visible bars at 4 percent", () => {
  assert.equal(format.relativeWidth(50, 100), 50);
  assert.equal(format.relativeWidth(1, 100), 4);
  assert.equal(format.relativeWidth(0, 100), 0);
  assert.equal(format.relativeWidth(10, 0), 0);
});

test("format.shortDate renders month/day without leading zeros", () => {
  assert.equal(format.shortDate("2026-08-01"), "8/1");
  assert.equal(format.shortDate("2026-12-25"), "12/25");
  assert.equal(format.shortDate(""), "");
  assert.equal(format.shortDate("nonsense"), "nonsense");
});

test("format.weekday maps indices to Chinese labels", () => {
  assert.equal(format.weekday(0), "周一");
  assert.equal(format.weekday(6), "周日");
  assert.equal(format.weekday(9), "");
});

test("format.safe is a numeric guard, not a generic non-empty check", () => {
  assert.equal(format.safe(null), "—");
  assert.equal(format.safe(""), "—");
  assert.equal(format.safe("正常"), "—"); // 非数值一律视为无效
  assert.equal(format.safe(0), 0);
  assert.equal(format.safe("42"), "42");
  assert.equal(format.moneyOrDash(null), "—");
  assert.equal(format.moneyOrDash(12), "¥12");
});

test("format.clamp bounds values and coerces junk to zero", () => {
  assert.equal(format.clamp(150, 0, 100), 100);
  assert.equal(format.clamp(-5, 0, 100), 0);
  assert.equal(format.clamp("abc", 0, 100), 0);
});

test("charts.extent reports zeroed bounds for empty input", () => {
  assert.deepEqual(charts.extent([]), { max: 0, min: 0 });
  assert.deepEqual(charts.extent([10, 30, 20]), { max: 30, min: 10 });
  assert.deepEqual(charts.extent([1, NaN, 5]), { max: 5, min: 1 });
});

test("charts.bars sorts descending and normalises width", () => {
  const rows = [
    { name: "现烤", value: 10 },
    { name: "西点", value: 30 },
    { name: "饮品", value: 20 },
  ];
  const result = charts.bars(rows, "name", "value");
  assert.deepEqual(result.map((item) => item.name), ["西点", "饮品", "现烤"]);
  assert.equal(result[0].width, 100);
  assert.equal(result[2].width, Math.round((10 / 30) * 100));
  assert.equal(result[0].shareText, "50.0%");
});

test("charts.bars honours limit and keepOrder", () => {
  const rows = [
    { name: "A", value: 10 },
    { name: "B", value: 30 },
    { name: "C", value: 20 },
  ];
  assert.equal(charts.bars(rows, "name", "value", { limit: 2 }).length, 2);
  assert.deepEqual(
    charts.bars(rows, "name", "value", { keepOrder: true }).map((item) => item.name),
    ["A", "B", "C"]
  );
});

test("charts.bars labels empty names instead of leaving blanks", () => {
  const result = charts.bars([{ name: "", value: 5 }], "name", "value");
  assert.equal(result[0].name, "未填写");
});

test("charts.donut returns an empty shape when the total is zero", () => {
  const empty = charts.donut([], "name", "value");
  assert.equal(empty.total, 0);
  assert.deepEqual(empty.segments, []);
  assert.equal(empty.gradient, "none");
});

test("charts.donut normalises segments to full shares", () => {
  const result = charts.donut(
    [
      { name: "A", value: 30 },
      { name: "B", value: 10 },
      { name: "C", value: 0 },
    ],
    "name",
    "value"
  );
  assert.equal(result.total, 40);
  assert.equal(result.segments.length, 2); // 零值分类被过滤
  const sum = result.segments.reduce((acc, item) => acc + item.share, 0);
  assert.ok(Math.abs(sum - 1) < 1e-9);
  assert.ok(result.gradient.startsWith("conic-gradient("));
});

test("charts.columns returns items plus the axis ratios", () => {
  const result = charts.columns(
    [
      { day: "08-01", amount: 100 },
      { day: "08-02", amount: 0 },
    ],
    "day",
    "amount"
  );
  assert.equal(result.items.length, 2);
  assert.equal(result.upRatio, 100);
  assert.equal(result.hasNegative, false);
  assert.equal(result.items[1].height, 0); // 零值不画柱子
});

test("theme.buildAreaOption produces a structurally valid option", () => {
  const option = theme.buildAreaOption(["2026-08-01", "2026-08-02"], [10, 20], {
    name: "实收",
    unit: "元",
  });
  assert.equal(option.backgroundColor, "transparent");
  assert.equal(option.animation, false);
  assert.ok(Array.isArray(option.series) && option.series.length >= 1);
  assert.deepEqual(option.xAxis.data, ["8/1", "8/2"]);
});

test("theme.buildBarOption rotates long labels", () => {
  const short = theme.buildBarOption(["A", "B"], [1, 2]);
  assert.equal(short.backgroundColor, "transparent");
  assert.ok(Array.isArray(short.series));

  const long = theme.buildBarOption(["这是一个很长的分类名", "B"], [1, 2]);
  assert.notDeepEqual(long.xAxis, short.xAxis);
});
