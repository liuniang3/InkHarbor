import React, { useMemo, useState } from "react";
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
export function sessionMetrics(messages) {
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
  const ctx = meta.findLast((m) => good(m.contextUsed));
  const cap =
    ctx &&
    meta.findLast(
      (m) => m.contextModel === ctx.contextModel && m.contextWindow > 0,
    )?.contextWindow;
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
export function Metrics({ detail }) {
  const [more, show] = useState(false);
  const m = useMemo(() => sessionMetrics(detail.messages), [detail.messages]);
  return (
    <section className="inkMeter" aria-label="会话用量">
      <div className="meterLine">
        <span>
          {m.turns} 轮 · {fmt(m.steps)} 步
        </span>
        <span title="完成时：最近一轮输出 tokens ÷ 整轮耗时（含等待）；生成时：按已报告输出与流时间估算。">
          {good(m.speed) ? +m.speed.toFixed(1) : "—"} tok/s
        </span>
        <button type="button" aria-expanded={more} onClick={() => show(!more)}>
          用量明细
        </button>
        <span title="CLI 最近结算的 API 等值美元，不是订阅实扣">
          API {good(m.cost) ? `$${+m.cost.toFixed(6)}` : "—"}
        </span>
        <span title="累计输入、缓存读写与输出">{short(m.total)} tok</span>
        <span>缓存命中 {m.hit}</span>
        <span
          title={`最近主模型请求：${fmt(m.ctx?.contextUsed)} / ${fmt(m.cap)} tokens`}
        >
          上下文{" "}
          {m.cap
            ? percent(m.ctx?.contextUsed, m.cap)
            : good(m.ctx?.contextUsed)
              ? `${short(m.ctx.contextUsed)} tok`
              : "—"}
        </span>
      </div>
      {more && (
        <div className="meterDetails">
          <b>CLI 计量 · 美元等值</b>
          <span>
            总量 {fmt(m.total)} tokens · 输入 {fmt(m.sums.input)} · 输出{" "}
            {fmt(m.sums.output)}
          </span>
          <span>
            缓存读取 {fmt(m.sums.cacheRead)} · 写入 {fmt(m.sums.cacheWrite)}
            ；命中率 = 读取 ÷（未缓存输入 + 读取 + 写入）。
          </span>
          <span>
            最近主模型上下文 {short(m.ctx?.contextUsed)} / {short(m.cap)} tokens
            {m.ctx?.contextModel ? ` · ${m.ctx.contextModel}` : ""}
            。上下文不是会话累计量。
          </span>
          <span>
            费用取 CLI 最近一次结算报价，不等于供应商实扣。未报告的字段显示 —。
          </span>
        </div>
      )}
    </section>
  );
}
