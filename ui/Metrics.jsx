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
export function sessionMetrics(messages, selection, savedSelection, contextChannel, nativeId) {
  const assistants = messages.filter(x => x.role === "assistant");
  const rows = assistants.filter(x => !x.meta?.slash || x.meta?.input != null || x.meta?.output != null),
    meta = rows.map(x => x.meta || {});
  const latest = meta.at(-1) || {};
  const sums = {};
  const tail = i => i >= 0 ? [meta[i], ...meta.slice(i + 1)] : meta;
  for (const field of fields) {
    // Result/modelUsage and cost-state are cumulative across CLI resumes.
    const i = meta.findLastIndex(m => good(m.reportedTotals?.[field]));
    const values = tail(i).map((m, n) => i >= 0 && n === 0
      ? m.reportedTotals[field] + (m.unsettledUsage?.[field] || 0) : m[field])
      .concat(meta.slice(0, Math.max(i, 0)).filter(m => m.unreportedTerminal).map(m => m.unsettledUsage?.[field])).filter(good);
    if (values.length) sums[field] = values.reduce((a, b) => a + b, 0);
  }
  const costIndex = meta.findLastIndex(m => good(m.reportedTotals?.costUsd));
  const costTail = tail(costIndex);
  const estimateRows = [...meta.slice(0, Math.max(costIndex, 0)).filter(m => m.unreportedTerminal), ...costTail];
  const estimates = estimateRows.map(m => m.estimatedCostUsd).filter(good);
  const estimateOnly = costIndex < 0 || estimates.length > 0;
  const incomplete = estimateRows.some(m => m.estimateIncomplete || m.reportedCostIncomplete);
  const cost = costIndex >= 0 || estimates.length ? (costIndex >= 0 ? meta[costIndex].reportedTotals.costUsd : 0)
    + estimates.reduce((a, b) => a + b, 0) : null;
  const channel = m => m.source === "terminal" ? "terminal" : "print";
  const contextRows = assistants.filter(x => x.meta?.contextModel && good(x.meta.contextUsed) &&
    (!contextChannel || channel(x.meta) === contextChannel));
  const last = contextRows.at(-1), lm = last?.meta;
  let ctx = lm && (!selection || channel(lm) === "terminal" || selection === (lm.modelSelection || savedSelection)) ? lm : null;
  if (ctx && !ctx.contextWindow) {
    // A resumed print turn has not returned its verified result yet, but starts
    // with the chat's existing native ID. A brand-new session has no such cap.
    const session = ctx.nativeSession || (last.state === "running" ? nativeId : null);
    const cap = session && contextRows.findLast(({meta: m}) => m.contextWindow && m.contextModel === ctx.contextModel
      && m.metricRoute === ctx.metricRoute && m.nativeSession === session && channel(m) === channel(ctx));
    if (cap) ctx = { ...ctx, contextWindow: cap.meta.contextWindow, contextSource: "previous" };
  }
  if (ctx && last.state === "running" && good(ctx.contextOutput)) {
    ctx = { ...ctx, contextUsed: ctx.contextUsed + ctx.contextOutput };
  }
  const base = good(sums.input) ? sums.input + (sums.cacheRead || 0) + (sums.cacheWrite || 0) : null,
    ms = latest.liveMs || latest.durationMs;
  const steps =
    meta.length && meta.every((m) => good(m.steps))
      ? meta.reduce((s, m) => s + m.steps, 0)
      : null;
  return {
    turns: messages.filter((x) => x.role === "user").length,
    steps,
    speed: good(latest.output) && ms > 0 ? (latest.output * 1000) / ms : null,
    cost, estimateOnly, incomplete,
    hit: percent(sums.cacheRead, base),
    total: good(base) && good(sums.output) ? base + sums.output : null,
    ctx,
    sums,
  };
}
function ContextRing({ pct }) {
  return <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7.5" className="ringTrack"/>{pct !== null && <circle cx="10" cy="10" r="7.5" className="ringValue" pathLength="100" strokeDasharray={`${Math.min(pct,100)} 100`} transform="rotate(-90 10 10)"/>}</svg>;
}

// This receipt follows the reply, whereas the bar below the composer always
// represents the whole session. The CLI's cost checkpoint is cumulative.
export function ReplyUsage({ value: m, running }) {
  if (!m || ![m.input, m.output, m.contextUsed, m.estimatedCostUsd, m.reportedTotals?.costUsd].some(good)) return null;
  const ms = m.liveMs || m.durationMs;
  const speed = good(m.output) && ms > 0 ? +(1000 * m.output / ms).toFixed(1) : null;
  const input = good(m.input) ? m.input + (m.cacheRead || 0) + (m.cacheWrite || 0) : null;
  const used = good(m.contextUsed) ? m.contextUsed + (running ? m.contextOutput || 0 : 0) : null;
  const cap = m.contextWindow;
  const pct = good(used) && cap > 0 ? 100 * used / cap : null;
  const reported = m.reportedTotals?.costUsd, pending = m.estimatedCostUsd;
  const cost = good(reported) ? reported + (good(pending) ? pending : 0) : pending ?? m.replyEstimatedCostUsd;
  const approximate = !good(reported) || good(pending) || m.reportedCostIncomplete;
  return <div className="replyUsage" role="group" aria-label="此回复用量">
    <span className="contextBadge" title={`上下文：已用 ${fmt(used)} tokens · 上限 ${cap > 0 ? fmt(cap) + " tokens" : "CLI 未报告"}`}>
      <ContextRing pct={pct}/>{pct === null ? `${short(used)} ctx` : percent(used, cap)}
    </span>
    <span>{speed ?? "—"} tok/s</span>
    <span title={good(reported) ? "原生 CLI 报告的累计 API 费用，不是实扣" : "按这条回复的用量和模型费率估算，不是实扣"}>
      {good(reported) ? "累计 API" : "API"} {good(cost) ? `${approximate ? "≈" : ""}$${+cost.toFixed(6)}` : "—"}
    </span>
    <span>缓存命中 {percent(m.cacheRead, input)}</span>
  </div>;
}

export function Metrics({ detail, selection, selectedLabel, resolvedModel, contextChannel, canRead, readContext }) {
  const [panel, setPanel] = useState(""), [hover, setHover] = useState(false);
  const [reading, setReading] = useState(false), [sample, setSample] = useState(null), [error, setError] = useState("");
  const root = useRef(null), tooltip = useId();
  const m = useMemo(() => sessionMetrics(detail.messages, selection, detail.model, contextChannel, detail.nativeId),
    [detail.messages, selection, detail.model, contextChannel, detail.nativeId]);
  const previous = m.ctx, last = detail.messages.at(-1);
  const same = !resolvedModel || !previous?.contextModel || resolvedModel === previous.contextModel || resolvedModel === previous.cliModel;
  const prior = same ? previous : null;
  const snapshot = sample?.native === detail.nativeId ? sample?.value : null;
  const ctx = snapshot && sample.message === last?.id && last.state !== "running" ? snapshot
    : prior && !prior.contextWindow && snapshot?.contextModel === prior.contextModel && prior.metricRoute === detail.lastRoute
      ? { ...prior, contextWindow: snapshot.contextWindow, contextSource: "previous" } : prior;
  const used = ctx?.contextUsed, cap = ctx?.contextWindow;
  const cost = good(m.cost) ? `$${+m.cost.toFixed(6)}` : "—";
  const priced = m.estimateOnly || m.incomplete;
  const pct = good(used) && cap > 0 ? 100 * used / cap : null;
  const text = pct === null ? good(used) ? `${short(used)} ctx` : "—" : percent(used, cap), contextOpen = panel === "context" || (!panel && hover);
  useEffect(() => {
    const close = e => { if (!root.current?.contains(e.target) || e.key === "Escape") {setPanel(""); setHover(false);} };
    document.addEventListener("pointerdown", close); document.addEventListener("focusin", close); document.addEventListener("keydown", close);
    return () => {document.removeEventListener("pointerdown", close); document.removeEventListener("focusin", close); document.removeEventListener("keydown", close);};
  }, []);
  async function refresh() {
    setReading(true); setError("");
    try { setSample({ value: await readContext(), message: last?.id, native: detail.nativeId }); }
    catch (e) { setError(e.message); } finally { setReading(false); }
  }
  return <section className="inkMeter" aria-label="会话用量" ref={root}>
    <button className="contextBadge" type="button" aria-label={`上下文占用 ${text}`} aria-describedby={contextOpen ? tooltip : undefined} aria-expanded={contextOpen}
      onPointerEnter={e => {if(e.pointerType !== "touch") setHover(true);}} onPointerLeave={() => setHover(false)} onFocus={() => setHover(true)} onBlur={() => setHover(false)}
      onClick={() => {setHover(false); setPanel(panel === "context" ? "" : "context");}}>
      <ContextRing pct={pct}/>{text}
    </button>
    <button type="button" className="meterSummary" aria-label="用量明细" aria-expanded={panel === "usage"} onClick={() => {setHover(false);setPanel(panel === "usage" ? "" : "usage");}}>
      <span>{good(m.speed) ? +m.speed.toFixed(1) : "—"} tok/s</span><span className="meterCost">API {priced && good(m.cost) ? "≈" : ""}{cost}</span><span className="meterHit">缓存命中 {m.hit}</span><span aria-hidden="true">⋯</span>
    </button>
    {contextOpen && <div id={tooltip} role={panel === "context" ? "group" : "tooltip"} aria-label="上下文详情" className="meterPopover">
      <strong>上下文 · {text}</strong><div>{ctx?.contextModel || selectedLabel}</div>
      <div>已用 {fmt(used)} tokens · 上限 {cap > 0 ? fmt(cap) + " tokens" : "CLI 未报告"}</div>
      <small>{!cap ? "CLI 尚未提供此模型的会话上限。" : ctx?.contextSource === "previous" ? "窗口沿用当前连接下同模型的原生报告。" : "来自 Claude Code 的当前或最近原生记录。"}</small>
      {panel === "context" && <><button type="button" disabled={reading || !canRead} onClick={refresh}>{reading ? "读取中…" : "从原生会话读取"}</button><small>只读，不发送消息；CLI 可能向当前供应商请求 token 计数。</small>{error && <div role="status">{error}</div>}</>}
    </div>}
    {panel === "usage" && <div className="meterPopover" aria-label="用量明细面板"><strong>会话用量 · CLI 计量</strong>
      <div>{m.turns} 轮 · {fmt(m.steps)} 步 · 共 {fmt(m.total)} tokens</div><div>输入 {fmt(m.sums.input)} · 输出 {fmt(m.sums.output)}</div>
      <div>缓存读取 {fmt(m.sums.cacheRead)} · 写入 {fmt(m.sums.cacheWrite)} · 缓存命中 {m.hit}</div>
      <div>API {priced && good(m.cost) ? "≈" : ""}{cost}（{m.incomplete ? "已知用量的部分估算" : m.estimateOnly ? "按模型费率预估" : "CLI 报告"}，不是实扣）</div><small>速度按最新一轮已报告的输出计；未报告的值显示 —。</small></div>}
  </section>;
}
