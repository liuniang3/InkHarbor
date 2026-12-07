import React, { useMemo, useState, useEffect, useRef, useId } from "react";
const fields = ["input", "output", "cacheRead", "cacheWrite"];
const good = (n) => Number.isFinite(n) && n >= 0;
const fmt = (n) => (good(n) ? new Intl.NumberFormat("zh-CN").format(n) : "—");
const short = (n) =>
  !good(n)
    ? "—"
    : n >= 1e6
      ? `${+(n / 1e6).toFixed(2)}M`
      : n >= 1000
        ? `${+(n / 1000).toFixed(1)}k`
        : fmt(n);
const percent = (a, b) =>
  good(a) && b > 0
    ? a > 0 && (100 * a) / b < 0.1
      ? "<0.1%"
      : `${+((100 * a) / b).toFixed(1)}%`
    : "—";
export function sessionMetrics(messages, selection, savedSelection) {
  const rows = messages.filter((x) => x.role === "assistant" && !x.meta?.slash),
    meta = rows.map((x) => x.meta || {});
  const latest = meta.at(-1) || {};
  const sums = {};
  for (const field of fields) {
    // Result/modelUsage is a native cumulative snapshot on resume. Do not add two snapshots.
    const i = meta.findLastIndex((m) => good(m.reportedTotals?.[field]));
    const extra = meta.slice(i + 1);
    if ((i >= 0 || extra.length) && extra.every((m) => good(m[field])))
      sums[field] =
        (i >= 0 ? meta[i].reportedTotals[field] : 0) +
        extra.reduce((n, m) => n + m[field], 0);
  }
  const cost = meta.findLast((m) => good(m.reportedTotals?.costUsd))
    ?.reportedTotals.costUsd;
  // Never borrow a denominator from another turn, model, branch or window tier.
  const last = meta.findLast(m => m.contextModel || m.model || good(m.contextUsed));
  const ctx = last && (!selection || selection === (last.modelSelection || savedSelection)) ? last : null;
  const cap = ctx?.contextWindow;
  const base = sums.input + sums.cacheRead + sums.cacheWrite,
    ms = rows.at(-1)?.state === "running" ? latest.liveMs : latest.durationMs;
  const steps =
    meta.length && meta.every((m) => good(m.steps))
      ? meta.reduce((s, m) => s + m.steps, 0)
      : null;
  return {
    turns: messages.filter((x) => x.role === "user").length,
    steps,
    speed: good(latest.output) && ms > 0 ? (latest.output * 1000) / ms : null,
    cost,
    hit: percent(sums.cacheRead, base),
    total: base + sums.output,
    ctx,
    cap,
    sums,
  };
}
export function Metrics({ detail, selection, selectedLabel, resolvedModel, route, canRead, readContext }) {
  const [panel, setPanel] = useState(""), [hover, setHover] = useState(false);
  const [reading, setReading] = useState(false), [sample, setSample] = useState(null), [error, setError] = useState("");
  const root = useRef(null), tooltip = useId();
  const m = useMemo(() => sessionMetrics(detail.messages, selection, detail.model), [detail.messages, selection, detail.model]);
  const previous = m.ctx;
  const same = !resolvedModel || !previous?.contextModel || resolvedModel === previous.contextModel || resolvedModel === previous.cliModel;
  const ctx = sample || (same ? previous : null), used = ctx?.contextUsed, cap = ctx?.contextWindow;
  const pct = good(used) && cap > 0 ? 100 * used / cap : null;
  const text = pct === null ? "—" : percent(used, cap), contextOpen = panel === "context" || (!panel && hover);
  useEffect(() => {
    const close = e => { if (!root.current?.contains(e.target) || e.key === "Escape") {setPanel(""); setHover(false);} };
    document.addEventListener("pointerdown", close); document.addEventListener("focusin", close); document.addEventListener("keydown", close);
    return () => {document.removeEventListener("pointerdown", close); document.removeEventListener("focusin", close); document.removeEventListener("keydown", close);};
  }, []);
  // Older histories may not contain a window. Ask the same bound CLI session
  // once, without a user message. Never auto-contact a route for an import.
  const autoRead = useRef(false);
  useEffect(() => {
    if (canRead && !cap && !detail.needsRouteConfirmation && !autoRead.current) {
      autoRead.current = true; refresh();
    }
  }, [canRead, cap, detail.needsRouteConfirmation]);
  async function refresh() {
    setReading(true); setError("");
    try { setSample(await readContext()); } catch (e) { setError(e.message); } finally { setReading(false); }
  }
  return <section className="inkMeter" aria-label="会话用量" ref={root}>
    <button className="contextBadge" type="button" aria-label={`上下文占用 ${text}`} aria-describedby={contextOpen ? tooltip : undefined} aria-expanded={contextOpen}
      onPointerEnter={e => {if(e.pointerType !== "touch") setHover(true);}} onPointerLeave={() => setHover(false)} onFocus={() => setHover(true)} onBlur={() => setHover(false)}
      onClick={() => {setHover(false); setPanel(panel === "context" ? "" : "context");}}>
      <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7.5" className="ringTrack"/>{pct !== null && <circle cx="10" cy="10" r="7.5" className="ringValue" pathLength="100" strokeDasharray={`${Math.min(pct,100)} 100`} transform="rotate(-90 10 10)"/>}</svg>{text}
    </button>
    <button type="button" className="meterSummary" aria-label="用量明细" aria-expanded={panel === "usage"} onClick={() => {setHover(false);setPanel(panel === "usage" ? "" : "usage");}}>
      <span>{good(m.speed) ? +m.speed.toFixed(1) : "—"} tok/s</span><span className="meterCost">API {good(m.cost) ? `$${+m.cost.toFixed(6)}` : "—"}</span><span className="meterHit">缓存命中 {m.hit}</span><span aria-hidden="true">⋯</span>
    </button>
    {contextOpen && <div id={tooltip} role={panel === "context" ? "group" : "tooltip"} aria-label="上下文详情" className="meterPopover">
      <strong>上下文 · {text}</strong><div>{ctx?.contextModel || selectedLabel}</div>
      <div>已用 {fmt(used)} tokens · 上限 {cap > 0 ? fmt(cap) + " tokens" : "CLI 未报告"}</div>
      <small>{sample || ctx?.contextSource === "get_context_usage" ? "CLI 当前会话快照" : cap ? "CLI 最近主模型请求与结算记录" : "不按模型名称估算容量。"}</small>
      {panel === "context" && <><button type="button" disabled={reading || !canRead} onClick={refresh}>{reading ? "读取中…" : detail.needsRouteConfirmation ? `确认使用 ${route} 并读取` : "从原生会话读取"}</button><small>只读，不发送消息；CLI 可能向当前供应商请求 token 计数。</small>{error && <div role="status">{error}</div>}</>}
    </div>}
    {panel === "usage" && <div className="meterPopover" aria-label="用量明细面板"><strong>会话用量 · CLI 计量</strong>
      <div>{m.turns} 轮 · {fmt(m.steps)} 步 · 共 {fmt(m.total)} tokens</div><div>输入 {fmt(m.sums.input)} · 输出 {fmt(m.sums.output)}</div>
      <div>缓存读取 {fmt(m.sums.cacheRead)} · 写入 {fmt(m.sums.cacheWrite)} · 缓存命中 {m.hit}</div>
      <div>API {good(m.cost) ? `$${+m.cost.toFixed(6)}` : "—"}（CLI 估算，不是实扣）</div><small>tok/s 按最近一轮已报告输出和耗时计算。未报告的值显示 —。</small></div>}
  </section>;
}
