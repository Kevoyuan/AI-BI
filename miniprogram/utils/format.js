/**
 * 展示层格式化。
 *
 * 后端 payload 使用中文列名（如 `实收金额`），金额一律为数值、比率一律为
 * 0-1 小数（除 `累计占比` 等已乘 100 的特例），日期一律为 "YYYY-MM-DD" 字符串。
 */
function num(value, digits = 0) {
  const n = Number(value) || 0;
  return n.toLocaleString("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function money(value, digits = 0) {
  return `¥${num(value, digits)}`;
}

/** 大额金额压缩为「万」，用于 KPI 与坐标轴。 */
function moneyShort(value) {
  const n = Number(value) || 0;
  if (Math.abs(n) >= 10000) return `¥${(n / 10000).toFixed(1)}万`;
  return `¥${Math.round(n).toLocaleString("zh-CN")}`;
}

function count(value) {
  return num(value, 0);
}

/** 0-1 小数 → 百分数。 */
function percent(value, digits = 1) {
  return `${num((Number(value) || 0) * 100, digits)}%`;
}

/** 已是百分数的数值（如 `总净利润率`）直接加符号。 */
function percentRaw(value, digits = 1) {
  return `${num(value, digits)}%`;
}

function signed(value, digits = 0) {
  const n = Number(value) || 0;
  return `${n > 0 ? "+" : ""}${num(n, digits)}`;
}

/** 带正负号的百分比，用于同比/环比与天气影响。 */
function signedPercent(value, digits = 1) {
  const n = (Number(value) || 0) * 100;
  return `${n > 0 ? "+" : ""}${num(n, digits)}%`;
}

/** 条形宽度百分比，最小值 4% 保证零值也可见。 */
function relativeWidth(value, max) {
  if (!max || Number(value) <= 0) return 0;
  return Math.max(4, Math.round((Number(value) / max) * 100));
}

function shortDate(value) {
  if (!value) return "";
  const parts = String(value).slice(0, 10).split("-");
  if (parts.length < 3) return String(value);
  return `${Number(parts[1])}/${Number(parts[2])}`;
}

const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

function weekday(value) {
  const index = Number(value);
  return WEEKDAYS[index] || "";
}

function safe(value, fallback = "—") {
  if (value === null || value === undefined || value === "" || Number.isNaN(Number(value))) {
    return fallback;
  }
  return value;
}

/** 金额格式化，空值显示为占位符。 */
function moneyOrDash(value, fallback = "—") {
  if (value === null || value === undefined || value === "") return fallback;
  return money(value);
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, Number(value) || 0));
}

module.exports = {
  clamp,
  count,
  money,
  moneyOrDash,
  moneyShort,
  num,
  percent,
  percentRaw,
  relativeWidth,
  safe,
  shortDate,
  signed,
  signedPercent,
  weekday,
};
