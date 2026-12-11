import React, { useEffect, useId, useRef, useState } from "react";
const labels = { daily: "日", weekly: "周", monthly: "月" };
const fmt = (n) =>
  Number.isFinite(n)
    ? new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 }).format(n)
    : "—";
const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
  timeZoneName: "longOffset",
});
function validDate(value) {
  const date = Number.isFinite(value) ? new Date(value) : null;
  return date && Number.isFinite(date.getTime()) ? date : null;
}
function formatDate(date) {
  const { year, month, day, hour, minute, second, timeZoneName } =
    Object.fromEntries(dateFormat.formatToParts(date).map(({ type, value }) => [type, value]));
  return `${year}-${month}-${day} ${hour}:${minute}:${second} ${timeZoneName}`;
}
function QuotaTime({ value, empty }) {
  const date = validDate(value);
  return date ? <time dateTime={date.toISOString()}>{formatDate(date)}</time> : empty;
}
function PlanTimes({ plan }) {
  const weekly = plan.windows.find((w) => w.scope === "weekly");
  return (
    <dl className="quotaTimes">
      <dt>周额度下次刷新</dt>
      <dd>
        <QuotaTime
          value={weekly?.resetAt}
          empty={weekly ? "未报告有效刷新时间" : "该套餐未设置周额度"}
        />
      </dd>
      <dt>套餐到期时间</dt>
      <dd>
        <QuotaTime value={plan.expiresAt} empty="未报告到期时间" />
      </dd>
    </dl>
  );
}
function QuotaPlan({ plan, compact = false }) {
  const Plan = compact ? "span" : "div";
  return (
    <Plan className="quotaPlan">
      <strong>{plan.name}</strong>
      {!plan.windows.length && <small>未报告周期额度</small>}
      {plan.windows.map((w) => {
        const reset = !compact && w.scope !== "weekly" ? validDate(w.resetAt) : null;
        return (
          <span
            className="quotaWindow"
            key={w.scope}
            title={compact || w.scope === "weekly" ? undefined
              : reset ? `预计重置：${formatDate(reset)}` : "未报告下次重置时间"}
          >
            <span>{labels[w.scope]}额度</span>
            <meter
              aria-label={`${plan.name}${labels[w.scope]}额度已用`}
              min="0"
              max={w.limit}
              value={w.used ?? 0}
              hidden={w.used == null}
            />
            <small>
              {compact
                ? w.used == null
                  ? "—"
                  : `${fmt((100 * w.used) / w.limit)}%`
                : `已用 $${fmt(w.used)} / $${fmt(w.limit)}`}
            </small>
          </span>
        );
      })}
      {!compact && <PlanTimes plan={plan} />}
    </Plan>
  );
}
export function QuotaCard({ api, Modal }) {
  const [v, V] = useState(null),
    [open, O] = useState(false),
    [busy, B] = useState(false),
    [err, E] = useState(""),
    [hovered, setHovered] = useState(false),
    [focused, setFocused] = useState(false),
    [dismissed, setDismissed] = useState(false);
  const tooltip = useId();
  const showPreview = (hovered || focused) && !dismissed && !open && v?.bound && v.plans?.length > 0;
  useEffect(() => {
    if (!showPreview) return;
    function escape(e) {
      if (e.key === "Escape" && !e.defaultPrevented && !e.target.closest?.("dialog[open]")) {
        e.preventDefault();
        setDismissed(true);
      }
    }
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [showPreview]);
  const a = useRef(),
    b = useRef(),
    version = useRef(0);
  useEffect(() => {
    let alive = true;
    const read = async () => {
      const n = version.current;
      try {
        let r = await api("quota");
        if (alive && n === version.current) V(r);
      } catch {
        if (alive && n === version.current) E("无法读取本机额度状态。");
      }
    };
    read();
    const clock = setInterval(() => {
      if (!document.hidden) read();
    }, 60000);
    return () => {
      alive = false;
      clearInterval(clock);
    };
  }, [api]);
  async function act(op, data = {}) {
    if (busy) return;
    version.current++;
    B(true);
    E("");
    try {
      let r = await api("quota/" + op, "POST", data);
      if (op !== "portal") V(r);
    } catch (e) {
      E(e.message);
    } finally {
      B(false);
      if (a.current) a.current.value = "";
      if (b.current) b.current.value = "";
    }
  }
  return (
    <>
      <div
        className="quotaArea"
        onPointerEnter={(e) => {
          if (e.pointerType !== "touch") {
            setHovered(true);
            setDismissed(false);
          }
        }}
        onPointerLeave={() => setHovered(false)}
      >
        <button
          type="button"
          className="quotaCard"
          aria-label="PingCodes Claude 额度"
          aria-haspopup="dialog"
          aria-describedby={showPreview ? tooltip : undefined}
          onFocus={(e) => {
            if (e.currentTarget.matches(":focus-visible")) {
              setFocused(true);
              setDismissed(false);
            }
          }}
          onBlur={() => setFocused(false)}
          onClick={() => {
            E("");
            setDismissed(true);
            O(true);
          }}
        >
          <span className="quotaTitle">
            PingCodes · Claude{" "}
            <small>
              {v?.note ? "上次数据" : v?.bound ? "已绑定" : "绑定额度 ›"}
            </small>
          </span>
          {v?.bound && (
            <>
              {v.plans?.length ? (
                <QuotaPlan compact plan={v.plans[0]} />
              ) : (
                <small>{v.note || "没有生效中的 Claude 订阅"}</small>
              )}
              {v.plans?.length > 1 && (
                <small>另有 {v.plans.length - 1} 个套餐 ›</small>
              )}
            </>
          )}
        </button>
        {showPreview && (
          <div id={tooltip} className="quotaPreview" role="tooltip" tabIndex={-1}>
            {v.note && <small>上次数据 · {v.note}</small>}
            {v.plans.map((p, i) => (
              <div className="quotaPreviewPlan" key={i}>
                <strong>{p.name}</strong>
                <PlanTimes plan={p} />
              </div>
            ))}
          </div>
        )}
      </div>
      {open && (
        <Modal
          title="PingCodes Claude 额度"
          close={() => {
            if (!busy) O(false);
          }}
        >
          <p className="desc">
            仅查看本人的 Claude 订阅；与当前模型连接无关。凭证由当前 Windows
            用户加密保存，不发给CC Frontstage或 GitHub。
          </p>
          <button
            className="quiet"
            disabled={busy}
            onClick={() => act("portal")}
          >
            打开官方订阅页，获取自己的凭证 ↗
          </button>
          <details className="quotaHelp">
            <summary>如何获取管理登录凭证？</summary>在打开的 api.pingcodes.cc
            官方页自行登录。在浏览器开发者工具「应用 / 存储 → 本地存储 →
            https://api.pingcodes.cc」中，复制自己的 auth_token 值。不要复制模型
            Key、密码或整页内容，也不要发给他人。可选的 refresh_token
            仅用于在本机续期。
          </details>
          {v?.bound && (
            <div className="quotaPlans">
              <small>
                {v.note && "上次数据 · "}
                {v.at ? (
                  <>上次成功：<QuotaTime value={v.at} empty="未知" /></>
                ) : "尚未刷新"}
              </small>
              <div>
                <button
                  className="quiet"
                  disabled={busy}
                  onClick={() => act("refresh")}
                >
                  刷新额度
                </button>{" "}
                <button
                  className="quiet"
                  disabled={busy}
                  onClick={() => act("forget")}
                >
                  解除绑定
                </button>
              </div>
              {v.plans.map((p, i) => (
                <QuotaPlan key={i} plan={p} />
              ))}
              {!v.plans.length && !v.note && "没有生效中的 Claude 套餐"}
            </div>
          )}
          <form
            autoComplete="off"
            onSubmit={(e) => {
              e.preventDefault();
              const access = a.current.value.trim(),
                refresh = b.current.value.trim();
              a.current.value = "";
              b.current.value = "";
              act("bind", { access, refresh });
            }}
          >
            <label className="fieldlabel">
              管理登录凭证
              <input
                ref={a}
                type="password"
                autoComplete="off"
                maxLength={8000}
                required
                disabled={busy}
              />
            </label>
            <label className="fieldlabel">
              续期凭证（可选）
              <input
                ref={b}
                type="password"
                autoComplete="off"
                maxLength={8000}
                disabled={busy}
              />
            </label>
            <button className="primary" disabled={busy}>
              {busy ? "正在处理…" : v?.bound ? "验证并替换" : "验证并绑定"}
            </button>
          </form>
          {(err || v?.note) && <p role="alert">{err || v.note}</p>}
        </Modal>
      )}
    </>
  );
}
