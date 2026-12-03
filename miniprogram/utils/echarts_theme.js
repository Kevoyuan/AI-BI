/**
 * AI-BI - 微信小程序专属 ECharts 复古法式高级主题与 Option 生成器
 */
const fmt = require("./format");

const THEME = {
  colors: ["#855819", "#3f755f", "#c44536", "#4a6b8a", "#d4ab68", "#7a4e7d"],
  textColor: "#7a6f62",
  textMuted: "#a09587",
  gridLine: "rgba(140, 120, 95, 0.12)",
  axisLine: "rgba(140, 120, 95, 0.25)",
  bgSurface: "transparent",
};

/** 生成标准的平滑渐变面积折线图 Option（如累计净利润、实收趋势） */
function buildAreaOption(dates, values, options = {}) {
  const name = options.name || "数值";
  const unit = options.unit || "元";
  const color = options.color || "#855819";
  const gradientStart = options.gradientStart || "rgba(133, 88, 25, 0.28)";
  const gradientEnd = options.gradientEnd || "rgba(133, 88, 25, 0.02)";

  // 计算格式化后的简短 X 轴日期 (如 08-01 -> 8/1)
  const shortDates = (dates || []).map((d) => {
    if (!d) return "";
    const str = String(d);
    return str.length >= 5 ? str.slice(5).replace(/^0/, "").replace(/-0?/, "/") : str;
  });

  return {
    backgroundColor: "transparent",
    animation: false, // 禁用初始动画以提升小程序 Canvas 渲染首帧性能
    grid: {
      top: "14%",
      left: "3%",
      right: "4%",
      bottom: "5%",
      containLabel: true,
    },
    tooltip: {
      show: true,
      trigger: "axis",
      confine: true,
      backgroundColor: "rgba(45, 40, 34, 0.9)",
      borderColor: "rgba(255, 255, 255, 0.2)",
      borderRadius: 8,
      padding: [8, 12],
      textStyle: { color: "#fffaf2", fontSize: 11 },
      formatter(params) {
        if (!params || !params.length) return "";
        const item = params[0];
        const rawDate = (dates && dates[item.dataIndex]) || item.name;
        const val = item.value !== undefined ? fmt.money(item.value) : "--";
        return `${rawDate}\n${item.seriesName}: ${val}`;
      },
      axisPointer: {
        type: "line",
        lineStyle: {
          color: "rgba(133, 88, 25, 0.35)",
          type: "dashed",
        },
      },
    },
    xAxis: {
      type: "category",
      data: shortDates,
      boundaryGap: false,
      axisLine: { lineStyle: { color: THEME.axisLine } },
      axisTick: { show: false },
      axisLabel: {
        color: THEME.textColor,
        fontSize: 10,
        interval: "auto", // 智能抽样，30天时自动跳跃显示，绝不重叠
        margin: 8,
      },
    },
    yAxis: {
      type: "value",
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: THEME.gridLine, type: "dashed" } },
      axisLabel: {
        color: THEME.textMuted,
        fontSize: 10,
        formatter(v) {
          if (v >= 10000) return (v / 10000).toFixed(v % 10000 === 0 ? 0 : 1) + "万";
          if (v >= 1000) return (v / 1000).toFixed(0) + "k";
          return String(v);
        },
      },
    },
    series: [
      {
        name,
        type: "line",
        data: values,
        smooth: 0.25,
        symbol: "none",
        lineStyle: { width: 2.5, color },
        areaStyle: {
          color: {
            type: "linear",
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: gradientStart },
              { offset: 1, color: gradientEnd },
            ],
          },
        },
      },
    ],
  };
}

/** 生成柱状图 Option（带自动长标签倾斜与清晰 Y 轴） */
function buildBarOption(labels, values, options = {}) {
  const name = options.name || "数量";
  const unit = options.unit || "";
  const color = options.color || "#855819";

  // 检查是否需要 X 轴文字倾斜（标签较长或超过 6 个分类）
  const needsRotate = (labels || []).some((l) => String(l || "").length > 4) || (labels || []).length > 6;

  return {
    backgroundColor: "transparent",
    animation: false,
    grid: {
      top: "14%",
      left: "3%",
      right: "4%",
      bottom: needsRotate ? "22%" : "8%",
      containLabel: true,
    },
    tooltip: {
      show: true,
      trigger: "axis",
      confine: true,
      backgroundColor: "rgba(45, 40, 34, 0.9)",
      borderRadius: 8,
      padding: [8, 12],
      textStyle: { color: "#fffaf2", fontSize: 11 },
      formatter(params) {
        if (!params || !params.length) return "";
        const item = params[0];
        const val = item.value !== undefined ? item.value + (unit ? " " + unit : "") : "--";
        return `${item.name}\n${name}: ${val}`;
      },
    },
    xAxis: {
      type: "category",
      data: labels,
      axisLine: { lineStyle: { color: THEME.axisLine } },
      axisTick: { show: false },
      axisLabel: {
        color: THEME.textColor,
        fontSize: 10,
        rotate: needsRotate ? 35 : 0,
        interval: 0, // 强制显示所有分类
        formatter(v) {
          if (!v) return "";
          return String(v).length > 8 ? String(v).slice(0, 7) + "…" : String(v);
        },
      },
    },
    yAxis: {
      type: "value",
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: THEME.gridLine, type: "dashed" } },
      axisLabel: {
        color: THEME.textMuted,
        fontSize: 10,
        formatter(v) {
          if (v >= 10000) return (v / 10000).toFixed(v % 10000 === 0 ? 0 : 1) + "万";
          return String(v);
        },
      },
    },
    series: [
      {
        name,
        type: "bar",
        data: values,
        barMaxWidth: 24,
        itemStyle: {
          color: {
            type: "linear",
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: "#a57329" },
              { offset: 1, color: "#6d4511" },
            ],
          },
          borderRadius: [4, 4, 0, 0],
        },
      },
    ],
  };
}

module.exports = {
  THEME,
  buildAreaOption,
  buildBarOption,
};
