import React, { useEffect, useRef, useState } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
const kinds = {
  print: "图形输入正在运行",
  idle: "会话空闲",
  empty: "尚无原生会话",
  background: "后台 CLI 可连接",
  external: "其他前台终端占用中",
  owned: "原生终端已连接",
};
const statuses = {
  idle: "等待输入",
  running: "运行中",
  working: "工作中",
  busy: "处理中",
  waiting: "等待确认",
  needs_attention: "需要处理",
  waiting_for_input: "等待输入",
  starting: "启动中",
  blocked: "等待处理",
  completed: "已完成",
};
export function NativeTerminal({ api, detail, health, changed }) {
  const base = `chats/${detail.id}/terminal`;
  const [state, S] = useState(null),
    [lease, L] = useState(null),
    [consent, C] = useState(false),
    [pending, P] = useState(false),
    [note, N] = useState("");
  const host = useRef(null),
    live = useRef(false),
    current = useRef(null),
    onChange = useRef(changed),
    lock = useRef(false);
  onChange.current = changed;
  async function refresh() {
    try {
      const s = await api(base);
      if (live.current) S(s);
    } catch (e) {
      if (live.current) N(e.message);
    }
  }
  async function closeLease(l) {
    return api(`${base}/${l}/close`, "POST", {});
  }
  useEffect(() => {
    live.current = true;
    refresh();
    const id = setInterval(refresh, 1800);
    const pageExit = () => {
      if (current.current) closeLease(current.current).catch(() => {});
    };
    window.addEventListener("pagehide", pageExit);
    return () => {
      live.current = false;
      clearInterval(id);
      window.removeEventListener("pagehide", pageExit);
      const l = current.current;
      current.current = null;
      if (l)
        closeLease(l)
          .then(() => onChange.current())
          .catch(() => {});
    };
  }, [base]);
  async function start() {
    if (!consent || lock.current) return;
    lock.current = true;
    P(true);
    N("");
    try {
      const r = await api(base, "POST", {
        confirmNative: true,
        expectedRoute: health?.routeId,
        ...(detail.needsRouteConfirmation
          ? { confirmLegacyRoute: health?.routeId }
          : {}),
        cols: 80,
        rows: 24,
      });
      if (!live.current) {
        await closeLease(r.lease);
        return;
      }
      current.current = r.lease;
      L(r.lease);
      C(false);
      S({ kind: "owned", status: "starting" });
      onChange.current();
    } catch (e) {
      if (live.current) N(e.message);
    } finally {
      lock.current = false;
      if (live.current) P(false);
    }
  }
  async function end() {
    const l = current.current;
    if (!l || lock.current) return;
    lock.current = true;
    P(true);
    try {
      await closeLease(l);
      current.current = null;
      if (live.current) {
        L(null);
        N("已结束本窗口的终端连接。");
        refresh();
      }
      onChange.current();
    } catch (e) {
      if (live.current) N(e.message);
    } finally {
      lock.current = false;
      if (live.current) P(false);
    }
  }
  useEffect(() => {
    if (!lease || !host.current) return;
    let active = true,
      timer,
      rev = 0,
      serial = Promise.resolve(),
      queued = 0;
    const term = new Terminal({
      fontFamily: "Cascadia Mono,Consolas,monospace",
      fontSize: 13,
      convertEol: false,
      scrollback: 1000,
      allowProposedApi: false,
      theme: { background: "#171b20", foreground: "#ebeef0" },
      linkHandler: { activate: () => {} },
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(host.current);
    // No remote clipboard, hyperlink action, window titles or desktop integration from ANSI data.
    for (const osc of [0, 1, 2, 8, 52])
      term.parser.registerOscHandler(osc, () => true);
    const post = (op, d) => api(`${base}/${lease}/${op}`, "POST", d);
    function send(d) {
      if (!active || queued > 128) return;
      queued++;
      serial = serial
        .then(() => active && post("input", d))
        .catch((e) => {
          if (active) N(e.message);
        })
        .finally(() => queued--);
    }
    term.onData((text) => {
      for (let i = 0; i < text.length; i += 8000)
        send({ text: text.slice(i, i + 8000) });
    });
    let cols = 0,
      rows = 0;
    function size() {
      if (!active) return;
      fit.fit();
      const c = Math.min(420, Math.max(12, term.cols)),
        r = Math.min(160, Math.max(4, term.rows));
      if (c !== cols || r !== rows) {
        cols = c;
        rows = r;
        send({ cols, rows });
      }
    }
    const resize = new ResizeObserver(size);
    resize.observe(host.current);
    size();
    term.focus();
    async function poll() {
      try {
        const r = await post("poll", { after: rev });
        if (!active) return;
        if (r.lost) {
          term.reset();
          N("终端输出超过本机缓冲；早先的屏幕变化未显示。");
        }
        if (r.data) await new Promise((ok) => term.write(r.data, ok));
        if (!active) return;
        rev = r.rev;
        if (r.done) {
          current.current = null;
          L(null);
          N("原生 CLI 已退出。");
          refresh();
          onChange.current();
          return;
        }
        timer = setTimeout(poll, r.data ? 35 : 180);
      } catch (e) {
        if (!active) return;
        N(e.message);
        if (e.status === 404) {
          current.current = null;
          L(null);
          onChange.current();
          return;
        }
        timer = setTimeout(poll, 1300);
      }
    }
    poll();
    return () => {
      active = false;
      clearTimeout(timer);
      resize.disconnect();
      term.dispose();
    };
  }, [base, lease]);
  const kind = state?.kind || "loading";
  const ready =
    ["idle", "background"].includes(kind) &&
    !detail.archived &&
    health?.ready &&
    !detail.active &&
    !health?.busy &&
    !health?.terminalChat;
  return (
    <section className="nativeConsole" aria-label="原生终端">
      <div className="nativeStatus" role="status">
        <i />
        {kinds[kind] || "正在检测…"}
        {state?.status && ` · ${statuses[state.status] || "运行中"}`}
      </div>
      {lease ? (
        <>
          <div ref={host} className="nativeScreen" />
          <button
            type="button"
            className="quiet"
            disabled={pending}
            onClick={end}
          >
            结束终端连接
          </button>
        </>
      ) : (
        <div className="nativeIntro">
          {kind === "print" ? (
            <p>
              本轮使用 CLI
              的结构化输出，没有可镜像的终端屏幕。这里实时显示运行状态；本轮结束后可在此恢复同一会话。
            </p>
          ) : kind === "owned" ? (
            <p>
              此会话已在另一墨港窗口接管。请从原窗口结束；若窗口异常退出，无活动的终端将在两分钟后释放。
            </p>
          ) : kind === "external" ? (
            <p>
              同一会话正由外部前台 CLI
              使用。不会启动第二个写入者；请先在原窗口退出，或转为后台会话后连接。
            </p>
          ) : kind === "empty" ? (
            <p>请先完成一轮回复，或从项目中刷新已有 CLI 会话。</p>
          ) : (
            <>
              <p>
                在项目原目录
                {kind === "background" ? "连接正在运行的后台" : "恢复同一个"}
                会话。此处显示 CLI 自己的终端画面，不是消息日志。
              </p>
              <label>
                <input
                  type="checkbox"
                  checked={consent}
                  disabled={!ready || pending}
                  onChange={(e) => C(e.target.checked)}
                />
                我确认使用当前连接（{health?.provider || "CLI"}
                ），在原生终端中自行审批。图形输入将锁定；离开此面板会结束本窗口的终端，可能中断未完成的原生操作。
              </label>
              <button
                type="button"
                className="primary"
                disabled={!ready || !consent || pending}
                onClick={start}
              >
                {pending
                  ? "正在连接…"
                  : kind === "background"
                    ? "连接后台终端"
                    : "打开原生终端"}
              </button>
            </>
          )}
        </div>
      )}
      {note && <small role="status">{note}</small>}
    </section>
  );
}
