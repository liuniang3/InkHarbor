import React, { useEffect, useRef, useState } from "react";
const labels = { daily: "日", weekly: "周", monthly: "月" };
const fmt = (n) =>
  Number.isFinite(n)
    ? new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 }).format(n)
    : "—";
function Windows({ plan, compact = false }) {
  return (
    <div className="quotaPlan">
      <strong>{plan.name}</strong>
      {!plan.windows.length && <small>未报告周期额度</small>}
      {plan.windows.map((w) => (
        <div
          key={w.scope}
          title={
            w.resetAt
              ? `预计重置：${new Date(w.resetAt).toLocaleString()}`
              : "未报告下次重置时间"
          }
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
        </div>
      ))}
    </div>
  );
}
export function QuotaCard({ api, Modal }) {
  const [v, V] = useState(null),
    [open, O] = useState(false),
    [busy, B] = useState(false),
    [err, E] = useState("");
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
      <button
        type="button"
        className="quotaCard"
        aria-label="PingCodes Claude 额度"
        onClick={() => {
          E("");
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
              <Windows compact plan={v.plans[0]} />
            ) : (
              <small>{v.note || "没有生效中的 Claude 订阅"}</small>
            )}
            {v.plans?.length > 1 && (
              <small>另有 {v.plans.length - 1} 个套餐 ›</small>
            )}
          </>
        )}
      </button>
      {open && (
        <Modal
          title="PingCodes Claude 额度"
          close={() => {
            if (!busy) O(false);
          }}
        >
          <p className="desc">
            仅查看本人的 Claude 订阅；与当前模型连接无关。凭证由当前 Windows
            用户加密保存，不发给墨港或 GitHub。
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
              {v.plans.map((p, i) => (
                <Windows key={i} plan={p} />
              ))}
              {!v.plans.length && !v.note && "没有生效中的 Claude 套餐"}
              <small>
                {v.at
                  ? `上次成功：${new Date(v.at).toLocaleString()}`
                  : "尚未刷新"}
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
