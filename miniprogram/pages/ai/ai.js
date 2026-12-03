const api = require("../../utils/api");
const store = require("../../utils/store");
const artifacts = require("../../utils/ai_artifacts");

const SESSIONS_KEY = "retail_ai_sessions_v2";
const ACTIVE_KEY = "retail_ai_active_id_v2";
const USAGE_KEY = "retail_ai_usage_v1";
const LEGACY_KEY = "retail_ai_messages_v1";
const MAX_SESSIONS = 30;
const MAX_USAGE = 500;

function genSessionId() {
  return "session_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8);
}

function fmtCny(value) {
  const num = Number(value) || 0;
  if (num <= 0) return "¥0.00";
  if (num >= 100) return "¥" + num.toFixed(0);
  if (num >= 1) return "¥" + num.toFixed(2);
  if (num >= 0.01) return "¥" + num.toFixed(4);
  if (num < 0.0001) return "¥0.00";
  return "¥" + num.toFixed(4).replace(/0+$/, "").replace(/\.$/, "");
}

function fmtTokens(value) {
  const num = Number(value) || 0;
  if (num >= 10000) return (num / 10000).toFixed(1) + "万";
  if (num >= 1000) return (num / 1000).toFixed(1) + "k";
  return String(num);
}

function fmtRelativeTime(ts) {
  if (!ts) return "";
  const diff = Date.now() - Number(ts);
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return minutes + "分钟前";
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return hours + "小时前";
  const days = Math.floor(hours / 24);
  if (days < 7) return days + "天前";
  const d = new Date(Number(ts));
  return (d.getMonth() + 1) + "月" + d.getDate() + "日";
}

function usageText(usage) {
  if (!usage || typeof usage.estimatedCostCny !== "number") return "";
  const parts = [fmtTokens(usage.totalTokens) + " tokens", "约 " + fmtCny(usage.estimatedCostCny)];
  if (Number(usage.cacheSavingsCny) > 0) parts.push("缓存省 " + fmtCny(usage.cacheSavingsCny));
  return parts.join(" · ");
}

Page({
  data: {
    messages: [],
    question: "",
    busy: false,
    error: "",
    prompts: ["给我三条本周增收建议", "哪些商品需要减少备货？", "分析最近的营业高峰", "当前最大的经营风险是什么？"],
    scrollTo: "chat-bottom",
    sessions: [],
    activeId: "",
    historyCount: 0,
    showHistory: false,
    showCost: false,
    usageTotals: { costText: "¥0.00", callsText: "0 次", tokensText: "0", savingsText: "¥0.00", modelText: "" },
    usageList: [],
    navTop: "48px",
    navHeight: "32px",
    navTotalHeight: "88px",
  },

  onLoad() {
    this._initNav();
    this._lastQuestion = null;
    this._costConfig = null;
    this._loadUsage();
    this._loadSessions();
  },

  _initNav() {
    try {
      const menu = wx.getMenuButtonBoundingClientRect ? wx.getMenuButtonBoundingClientRect() : null;
      const sys = wx.getSystemInfoSync ? wx.getSystemInfoSync() : {};
      const statusBarHeight = sys.statusBarHeight || 20;
      const navTop = menu ? menu.top : (statusBarHeight + 6);
      const navHeight = menu ? menu.height : 32;
      const navTotalHeight = (menu ? menu.bottom + 8 : (statusBarHeight + 44));
      this.setData({
        navTop: navTop + "px",
        navHeight: navHeight + "px",
        navTotalHeight: navTotalHeight + "px",
      });
    } catch (e) {
      this.setData({
        navTop: "48px",
        navHeight: "32px",
        navTotalHeight: "88px",
      });
    }
  },

  onShow() {
    if (this.getTabBar()) this.getTabBar().setData({ selected: 4 });
  },

  onInput(event) { this.setData({ question: event.detail.value }); },

  usePrompt(event) {
    this.setData({ question: event.currentTarget.dataset.text }, () => this.send());
  },

  _newSession() {
    return { id: genSessionId(), title: "新对话", updatedAt: Date.now(), messages: [] };
  },

  _activeSession() {
    if (!this._sessions) this._sessions = [this._newSession()];
    return this._sessions.find((s) => s.id === this._activeId) || this._sessions[0];
  },

  _activeMessages() {
    const session = this._activeSession();
    return (session && session.messages) || [];
  },

  _saveSessions() {
    this._sessions = this._sessions.slice(0, MAX_SESSIONS);
    wx.setStorageSync(SESSIONS_KEY, this._sessions);
    wx.setStorageSync(ACTIVE_KEY, this._activeId);
  },

  _loadSessions() {
    let sessions = wx.getStorageSync(SESSIONS_KEY) || [];
    let activeId = wx.getStorageSync(ACTIVE_KEY) || "";
    if (!Array.isArray(sessions) || !sessions.length) {
      const legacy = wx.getStorageSync(LEGACY_KEY) || [];
      if (Array.isArray(legacy) && legacy.length) {
        const firstUser = legacy.find((m) => m.role === "user");
        const title = (firstUser && firstUser.content) ? String(firstUser.content).trim().slice(0, 16) : "新对话";
        sessions = [{
          id: genSessionId(),
          title,
          updatedAt: Date.now(),
          messages: legacy.slice(-20).map((m) => ({ role: m.role, content: String(m.content || "") })),
        }];
        activeId = sessions[0].id;
        wx.removeStorageSync(LEGACY_KEY);
      } else {
        sessions = [this._newSession()];
        activeId = sessions[0].id;
      }
    } else if (!sessions.some((s) => s.id === activeId)) {
      activeId = sessions[0].id;
    }
    // 过滤掉多余的未产生消息的空白新会话（只保留当前活跃的或有真实消息记录的）
    sessions = sessions.filter((s) => (s.id === activeId) || (s.messages && s.messages.length > 0));
    if (!sessions.length) {
      sessions = [this._newSession()];
      activeId = sessions[0].id;
    }
    // 自动清洗历史中不合理的默认占位标题
    sessions.forEach((s) => {
      if ((!s.title || s.title === "历史对话" || s.title === "历史会话") && Array.isArray(s.messages)) {
        const firstUser = s.messages.find((m) => m.role === "user");
        s.title = (firstUser && firstUser.content) ? String(firstUser.content).trim().slice(0, 16) : "新对话";
      }
    });
    this._sessions = sessions.slice(0, MAX_SESSIONS);
    this._activeId = activeId;
    this._saveSessions();
    this._renderSessions();
    this.setData({ activeId: this._activeId, messages: this._hydrate(this._activeMessages()) });
  },

  _renderSessions() {
    const sessions = (this._sessions || []).map((s) => {
      let title = s.title;
      if (!title || title === "历史对话" || title === "历史会话") {
        const firstUser = s.messages && s.messages.find((m) => m.role === "user");
        title = (firstUser && firstUser.content) ? String(firstUser.content).trim().slice(0, 16) : "新对话";
      }
      return {
        id: s.id,
        title: title || "新对话",
        timeText: fmtRelativeTime(s.updatedAt),
        countText: (s.messages && s.messages.length ? s.messages.length : 0) + " 条信息",
      };
    });
    const historyCount = (this._sessions || []).filter((s) => s.messages && s.messages.length > 0).length;
    this.setData({ sessions, historyCount });
  },

  _hydrate(messages) {
    return (messages || []).map((message) => ({
      role: message.role,
      content: String(message.content || ""),
      usageText: message.role === "assistant" ? usageText(message.usage) : "",
      blocks: artifacts.parseMessage(message.content || ""),
    }));
  },

  _scrollToBottom() {
    wx.nextTick(() => {
      this.setData({ scrollTo: "" });
      wx.nextTick(() => this.setData({ scrollTo: "chat-bottom" }));
    });
  },

  openHistory() {
    this._renderSessions();
    this.setData({ showHistory: true });
  },

  closeHistory() {
    this.setData({ showHistory: false });
  },

  newChat() {
    const cur = this._activeSession();
    if (cur && (!cur.messages || cur.messages.length === 0)) {
      this.setData({ messages: [], error: "", showHistory: false, showCost: false });
      return;
    }
    this._sessions = this._sessions.filter((s) => s.messages && s.messages.length > 0);
    const session = this._newSession();
    this._sessions.unshift(session);
    this._sessions = this._sessions.slice(0, MAX_SESSIONS);
    this._activeId = session.id;
    this._lastQuestion = null;
    this._saveSessions();
    this._renderSessions();
    this.setData({ activeId: session.id, messages: [], error: "", showHistory: false, showCost: false });
  },

  switchSession(event) {
    const id = event.currentTarget.dataset.id;
    if (id === this._activeId) {
      this.setData({ showHistory: false });
      return;
    }
    this._activeId = id;
    this._lastQuestion = null;
    this._saveSessions();
    this._renderSessions();
    this.setData({ activeId: id, messages: this._hydrate(this._activeMessages()), error: "", showHistory: false });
  },

  deleteSession(event) {
    const id = event.currentTarget.dataset.id;
    this._sessions = this._sessions.filter((s) => s.id !== id);
    if (!this._sessions.length) {
      this._sessions = [this._newSession()];
      this._activeId = this._sessions[0].id;
    } else if (this._activeId === id) {
      this._activeId = this._sessions[0].id;
      this._lastQuestion = null;
    }
    this._saveSessions();
    this._renderSessions();
    this.setData({
      activeId: this._activeId,
      messages: this._hydrate(this._activeMessages()),
      error: "",
    });
  },

  clearAll() {
    wx.showModal({
      title: "清空全部历史？",
      content: "这只会删除本机保存的对话记录。",
      success: ({ confirm }) => {
        if (!confirm) return;
        this._sessions = [this._newSession()];
        this._activeId = this._sessions[0].id;
        this._lastQuestion = null;
        this._saveSessions();
        this._renderSessions();
        this.setData({ activeId: this._activeId, messages: [], error: "", showHistory: false });
      },
    });
  },

  _loadUsage() {
    const ledger = wx.getStorageSync(USAGE_KEY) || [];
    this._usageLedger = Array.isArray(ledger) ? ledger : [];
    this._refreshUsage();
  },

  _refreshUsage() {
    const ledger = this._usageLedger || [];
    const totals = ledger.reduce((sum, item) => {
      sum.cost += Number(item.estimatedCostCny) || 0;
      sum.savings += Number(item.cacheSavingsCny) || 0;
      sum.calls += 1;
      sum.tokens += Number(item.totalTokens) || 0;
      return sum;
    }, { cost: 0, savings: 0, calls: 0, tokens: 0 });
    const usageList = ledger.slice(0, 20).map((item) => ({
      question: String(item.question || ""),
      timeText: fmtRelativeTime(item.recordedAt),
      tokensText: fmtTokens(item.totalTokens),
      costText: fmtCny(item.estimatedCostCny),
      recordedAt: item.recordedAt,
    }));
    this.setData({
      usageTotals: {
        costText: fmtCny(totals.cost),
        callsText: totals.calls + " 次",
        tokensText: fmtTokens(totals.tokens),
        savingsText: fmtCny(totals.savings),
        modelText: (this._costConfig && (this._costConfig.modelVersion || this._costConfig.model)) || "",
      },
      usageList,
    });
  },

  _recordUsage(usage, question) {
    if (!usage || typeof usage.estimatedCostCny !== "number") return;
    const ledger = (this._usageLedger || []).slice();
    ledger.unshift({ ...usage, question, recordedAt: Date.now() });
    this._usageLedger = ledger.slice(0, MAX_USAGE);
    wx.setStorageSync(USAGE_KEY, this._usageLedger);
    this._refreshUsage();
  },

  openCost() {
    this._refreshUsage();
    this.setData({ showCost: true });
    if (!this._costConfig) {
      api.getAICostConfig().then((cfg) => {
        this._costConfig = cfg || {};
        this._refreshUsage();
      }).catch(() => {});
    }
  },

  closeCost() {
    this.setData({ showCost: false });
  },

  clearUsage() {
    wx.showModal({
      title: "清空费用记录？",
      content: "只清空本机保存的智能费用统计。",
      success: ({ confirm }) => {
        if (!confirm) return;
        this._usageLedger = [];
        wx.setStorageSync(USAGE_KEY, []);
        this._refreshUsage();
      },
    });
  },

  noop() {},

  async send() {
    const question = this.data.question.trim();
    if (!question || this.data.busy) return;
    const session = this._activeSession();
    const messages = (session.messages || []).concat([{ role: "user", content: question }]);
    session.messages = messages;
    session.updatedAt = Date.now();
    if (!session.title || session.title === "新对话" || session.title === "历史对话" || session.title === "历史会话") {
      session.title = question.slice(0, 16);
    }
    this._lastQuestion = question;
    this._saveSessions();
    this._renderSessions();
    this.setData({ messages: this._hydrate(messages), question: "", busy: true, error: "", scrollTo: "chat-bottom" });
    this._scrollToBottom();
    wx.vibrateShort({ type: "light", fail() {} });
    await this._ask(messages, question);
  },

  /** 失败后重发上一条提问，不必重新输入。 */
  resend() {
    const question = this._lastQuestion;
    if (!question) return;
    const session = this._activeSession();
    const messages = (session.messages || []).filter(
      (m, i, arr) => !(i === arr.length - 1 && m.role === "user" && m.content === question)
    );
    const next = messages.concat([{ role: "user", content: question }]);
    session.messages = next;
    session.updatedAt = Date.now();
    this._saveSessions();
    this.setData({ messages: this._hydrate(next), question: "", error: "", busy: true, scrollTo: "chat-bottom" });
    this._scrollToBottom();
    wx.vibrateShort({ type: "light", fail() {} });
    this._ask(next, question);
  },

  async _ask(messages, question) {
    try {
      // 经营数据现在由 store 统一缓存，globalData.dashboard 已不再写入
      const payload = store.peek();
      const history = messages.slice(0, -1).map((message) => ({
        role: message.role,
        content: message.content,
      }));
      const result = await api.askAI({
        question,
        range: payload && payload.meta ? payload.meta.range : "",
        history,
      });
      const answer = result.answer || "没有生成回答，请重试。";
      const usage = result.usage || null;
      const session = this._activeSession();
      session.messages = (messages || []).concat([{ role: "assistant", content: answer, usage }]);
      session.updatedAt = Date.now();
      this._saveSessions();
      this._recordUsage(usage, question);
      this.setData({ messages: this._hydrate(session.messages), busy: false, scrollTo: "chat-bottom" });
      this._scrollToBottom();
    } catch (error) {
      let msg = error.message || "智能服务暂不可用";
      if (msg.includes("102002") || msg.includes("请求超时")) {
        msg = "云端响应较慢，网络连接超时，请点击下方重新提问重试。";
      }
      this.setData({ busy: false, error: msg });
    }
  },

  copyAnswer(event) {
    const index = Number(event.currentTarget.dataset.index);
    const message = this.data.messages[index];
    if (!message) return;
    wx.setClipboardData({ data: message.content });
  },
});
