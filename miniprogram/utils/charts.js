/**
 * 原生 CSS 图表的数据整形层。
 *
 * 不引入 ECharts / ec-canvas：所有图形由 WXML 节点 + CSS 绘制，JS 只负责把
 * 后端返回的对象数组换算成「百分比坐标」等可直接绑定的展示值。
 * 约定：宽度/高度一律返回 0-100 的**数字**（不是字符串），由页面在 wxml 里
 * 拼接 `rpx` 或 `%`。
 */
const fmt = require("./format");

const PALETTE = [
  "#8b5d20", "#3f755f", "#a34e3c", "#4a6b8a", "#9a661a",
  "#6f9b87", "#c79545", "#7a5c8a", "#5f8a7a", "#8a6b4a",
];

/** 数值数组的极值，忽略 null/undefined/NaN。 */
function extent(values) {
  let max = -Infinity;
  let min = Infinity;
  values.forEach((v) => {
    const n = Number(v);
    if (!Number.isFinite(n)) return;
    if (n > max) max = n;
    if (n < min) min = n;
  });
  if (max === -Infinity) return { max: 0, min: 0 };
  return { max, min };
}

/**
 * 横向条形榜（收入分类、报损原因、滞销品等）。
 * @returns {Array<{name,value,text,width,share}>}
 */
function bars(rows, nameKey, valueKey, opts = {}) {
  const limit = opts.limit || 0;
  const digits = opts.digits || 0;
  let list = (rows || []).slice();
  if (!opts.keepOrder) {
    list.sort((a, b) => (Number(b[valueKey]) || 0) - (Number(a[valueKey]) || 0));
  }
  if (limit) list = list.slice(0, limit);
  const max = extent(list.map((r) => r[valueKey])).max;
  const total = list.reduce((s, r) => s + (Number(r[valueKey]) || 0), 0);
  return list.map((row, index) => {
    const value = Number(row[valueKey]) || 0;
    return {
      index,
      name: row[nameKey] === undefined || row[nameKey] === null || row[nameKey] === ""
        ? (opts.emptyLabel || "未填写")
        : String(row[nameKey]),
      value,
      text: opts.formatter ? opts.formatter(value, row) : fmt.money(value, digits),
      width: fmt.relativeWidth(value, max),
      shareText: fmt.percent(total ? value / total : 0),
      // note 带出次要指标（订单数、销售数量等），省去调用方再遍历一遍原始行
      note: opts.note ? opts.note(value, row) : "",
      color: opts.color || PALETTE[index % PALETTE.length],
    };
  });
}

/**
 * 纵向柱状序列（每日走势、累计走势、天气逐日等）。
 *
 * 支持负值：返回值里 `dir` 为 "up" / "down"，`height` 是相对整段极差的占比，
 * `upRatio` / `downRatio` 是正负两段各自应占的轨道高度比例。
 */
function columns(rows, xKey, yKey, opts = {}) {
  const digits = opts.digits || 0;
  const list = (rows || []).slice();
  const values = list.map((r) => Number(r[yKey]) || 0);
  const { max, min } = extent(values);
  const top = Math.max(0, max);
  const bottom = Math.min(0, min);
  const range = top - bottom || 1;
  // 标签密度：超过 16 根柱子时隔点显示，避免 x 轴文字叠在一起
  const labelStep = list.length > 16 ? Math.ceil(list.length / 8) : 1;
  return {
    upRatio: Math.round((top / range) * 100),
    downRatio: Math.round((-bottom / range) * 100),
    hasNegative: bottom < 0,
    labelStep,
    items: list.map((row, index) => {
      const value = Number(row[yKey]) || 0;
      const negative = value < 0;
      // 柱高相对于所在半区（正向区以 top 为满高，负向区以 |bottom| 为满高）
      const denom = negative ? Math.abs(bottom) : top;
      const raw = denom ? (Math.abs(value) / denom) * 100 : 0;
      const height = value === 0 ? 0 : Math.max(3, Math.round(raw));
      return {
        index,
        label: opts.labelFormatter
          ? opts.labelFormatter(row[xKey], row)
          : fmt.shortDate(row[xKey]),
        value,
        text: opts.formatter ? opts.formatter(value, row) : fmt.moneyShort(value),
        height,
        dir: negative ? "down" : "up",
        negative,
        showLabel: index % labelStep === 0 || index === list.length - 1,
        raw: row,
        highlight: opts.highlightIndex === index,
      };
    }),
  };
}

/**
 * 环形图（来源构成等）。用 conic-gradient 绘制，返回可直接绑定的样式串。
 * @returns {{total:number, segments:Array, gradient:string}}
 */
function donut(rows, nameKey, valueKey, opts = {}) {
  const list = (rows || []).filter((r) => (Number(r[valueKey]) || 0) > 0);
  const total = list.reduce((s, r) => s + (Number(r[valueKey]) || 0), 0);
  if (!total) return { total: 0, segments: [], gradient: "none" };
  let acc = 0;
  const segments = list.map((row, index) => {
    const value = Number(row[valueKey]) || 0;
    const share = value / total;
    const start = acc;
    acc += share;
    return {
      name: row[nameKey] === undefined || row[nameKey] === null || row[nameKey] === ""
        ? (opts.emptyLabel || "未分类")
        : String(row[nameKey]),
      value,
      text: opts.formatter ? opts.formatter(value, row) : fmt.money(value),
      shareText: fmt.percent(share),
      share,
      color: PALETTE[index % PALETTE.length],
    };
  });
  acc = 0;
  const stops = segments
    .map((s) => {
      const from = (acc * 100).toFixed(2);
      acc += s.share;
      return `${s.color} ${from}% ${(acc * 100).toFixed(2)}%`;
    })
    .join(", ");
  return { total, segments, gradient: `conic-gradient(${stops})` };
}

/**
 * 热力网格（订单热力、分类时段等）。
 * 入参为长表 `[{rowKey, colKey, value}]`，返回 `{rows, cols, cells}`，
 * 每个 cell 带 0-100 的 `level` 用于取色。
 */
function heatmap(rows, rowKey, colKey, valueKey, opts = {}) {
  const rowValues = [];
  const colValues = [];
  const lookup = {};
  (rows || []).forEach((row) => {
    const r = String(row[rowKey]);
    const c = Number(row[colKey]);
    const v = Number(row[valueKey]) || 0;
    if (rowValues.indexOf(r) < 0) rowValues.push(r);
    if (colValues.indexOf(c) < 0) colValues.push(c);
    lookup[`${r}|${c}`] = v;
  });
  rowValues.sort(opts.rowSort || undefined);
  colValues.sort((a, b) => a - b);
  if (opts.rowLimit) rowValues.splice(opts.rowLimit);
  const { max } = extent(Object.keys(lookup).map((k) => lookup[k]));
  const cells = [];
  rowValues.forEach((r) => {
    colValues.forEach((c) => {
      const value = lookup[`${r}|${c}`] || 0;
      cells.push({
        row: r,
        rowLabel: opts.rowFormatter ? opts.rowFormatter(r) : r,
        col: c,
        colLabel: opts.colFormatter ? opts.colFormatter(c) : String(c),
        value,
        text: opts.formatter ? opts.formatter(value) : fmt.moneyShort(value),
        level: max ? Math.round((value / max) * 100) : 0,
      });
    });
  });
  return { rowCount: rowValues.length, colCount: colValues.length, cols: colValues, cells, max };
}

/**
 * 散点 / 气泡（BCG 四象限）。返回 0-100 的 left / bottom 百分比坐标。
 * 阈值取「排序后下标 floor(n/2)」，与网页版口径一致（非真中位数）。
 */
function scatter(rows, opts = {}) {
  const list = (rows || []).slice();
  const xKey = opts.xKey || "销售数量";
  const yKey = opts.yKey || "利润率";
  const sizeKey = opts.sizeKey || "实收金额";
  const labelKey = opts.labelKey || "商品名称";
  const xs = list.map((r) => Number(r[xKey]) || 0).sort((a, b) => a - b);
  const ys = list.map((r) => Number(r[yKey]) || 0).sort((a, b) => a - b);
  const midX = xs.length ? xs[Math.floor(xs.length / 2)] : 100;
  const midY = ys.length ? ys[Math.floor(ys.length / 2)] : 0.6;
  const { max: maxSize } = extent(list.map((r) => r[sizeKey]));
  const { max: maxX } = extent(xs);
  const { max: maxY } = extent(ys);
  const points = list.map((row) => {
    const x = Number(row[xKey]) || 0;
    let y = Number(row[yKey]);
    if (!Number.isFinite(y)) y = opts.defaultY === undefined ? 0.65 : opts.defaultY;
    const size = Number(row[sizeKey]) || 0;
    const isStar = x >= midX && y >= midY;
    const isPotential = x < midX && y >= midY;
    const isTraffic = x >= midX && y < midY;
    const quadrant = isStar ? "star" : isPotential ? "potential" : isTraffic ? "traffic" : "slow";
    const ratio = maxSize ? Math.sqrt(size / maxSize) : 0;
    return {
      label: row[labelKey] || "未命名",
      x,
      y,
      size,
      quadrant,
      left: maxX ? Math.round((x / maxX) * 92) + 4 : 50,
      bottom: maxY ? Math.round((y / maxY) * 92) + 4 : 50,
      diameter: Math.round(14 + ratio * 34),
      text: fmt.moneyShort(size),
      yText: fmt.percentRaw(y * 100),
    };
  });
  return {
    points,
    midX: maxX ? Math.round((midX / maxX) * 92) + 4 : 50,
    midY: maxY ? Math.round((midY / maxY) * 92) + 4 : 50,
    thresholds: { x: midX, y: midY },
    counts: {
      star: points.filter((p) => p.quadrant === "star").length,
      potential: points.filter((p) => p.quadrant === "potential").length,
      traffic: points.filter((p) => p.quadrant === "traffic").length,
      slow: points.filter((p) => p.quadrant === "slow").length,
    },
  };
}

/**
 * 洛伦兹曲线折线（集中度）。返回可直接写入 `style` 的 clip-path 多边形，
 * 由页面用一个渐变块裁切得到曲线下面积。
 */
function lorenz(shares) {
  const list = (shares || []).slice();
  if (!list.length) return { points: "", area: "", top5: 0, top20: 0 };
  const pts = list.map((s) => {
    const x = Math.round((Number(s.q) || 0) * 100);
    const y = Math.round((Number(s.share) || 0) * 100);
    return `${x}% ${100 - y}%`;
  });
  return {
    points: `polygon(0% 100%, ${pts.join(", ")}, 100% 100%)`,
    line: `polyline(${pts.join(", ")})`,
  };
}

/**
 * 通用表格行：把对象数组按列定义投影为 [{cells:[...]}]。
 * 列定义 `columns = [{key, label, format}]`，format 为 "money"|"percent"|"int"|"text"。
 */
function table(rows, columns, opts = {}) {
  const limit = opts.limit || 0;
  let list = (rows || []).slice();
  if (opts.sort) list.sort(opts.sort);
  if (limit) list = list.slice(0, limit);
  return list.map((row, index) => ({
    index,
    cells: columns.map((col) => {
      const raw = row[col.key];
      let text = "—";
      if (raw !== null && raw !== undefined && raw !== "") {
        if (col.format === "money") text = fmt.money(raw, col.digits || 0);
        else if (col.format === "percent") text = col.raw
          ? fmt.percentRaw(raw, col.digits || 1)
          : fmt.percent(raw, col.digits || 1);
        else if (col.format === "int") text = fmt.count(raw);
        else if (col.format === "shortDate") text = fmt.shortDate(raw);
        else if (col.format === "number") text = fmt.num(raw, col.digits || 0);
        else text = String(raw);
      }
      return { text, raw, align: col.align || (col.format ? "right" : "left"), key: col.key };
    }),
  }));
}

/** 等宽分段占比条（收款结构、ABC 占比等）。 */
function segments(rows, nameKey, valueKey, opts = {}) {
  const list = (rows || []).filter((r) => (Number(r[valueKey]) || 0) > 0);
  const total = list.reduce((s, r) => s + (Number(r[valueKey]) || 0), 0);
  return list.map((row, index) => {
    const value = Number(row[valueKey]) || 0;
    return {
      name: String(row[nameKey] || "未分类"),
      value,
      text: opts.formatter ? opts.formatter(value, row) : fmt.money(value),
      shareText: fmt.percent(total ? value / total : 0),
      width: total ? Math.max(1, Math.round((value / total) * 100)) : 0,
      color: PALETTE[index % PALETTE.length],
    };
  });
}

module.exports = { PALETTE, bars, columns, donut, extent, heatmap, lorenz, scatter, segments, table };
