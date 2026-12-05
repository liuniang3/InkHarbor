import React, { useEffect, useRef, useState, useCallback } from "react";
import { createRoot } from "react-dom/client";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
  ThreadPrimitive,
  MessagePrimitive,
} from "@assistant-ui/react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowUp,
  ArrowUpRight,
  ArrowRight,
  BookOpen,
  Check,
  CheckCheck,
  ChevronDown,
  ChevronRight,
  CircleHelp,
  Copy,
  Download,
  Feather,
  FileText,
  FolderOpen,
  FolderPlus,
  Layers,
  Link2,
  Undo2,
  LoaderCircle,
  Menu,
  MoreHorizontal,
  Paperclip,
  PenLine,
  Plus,
  Power,
  RefreshCw,
  Search,
  Settings2,
  ShieldCheck,
  Square,
  Trash2,
  Waypoints,
  X,
} from "lucide-react";
import { uriFor, parseRef, refParts, draftRefs, refUrlTransform, remarkMessageRefs, RefButton, QuotePreview } from "./references.jsx";
import { WorkspaceSidebar, sidebarKey } from "./sidebar.jsx";
import "./style.css";
const hash = new URLSearchParams(location.hash.slice(1));
if (hash.has("key")) {
  sessionStorage.setItem("inkharbor-access", hash.get("key"));
  history.replaceState(null, "", location.pathname);
}
const token = sessionStorage.getItem("inkharbor-access") || "";
async function api(path, method = "GET", data, signal) {
  const r = await fetch("/api/" + path, {
    method,
    headers: {
      Authorization: "Bearer " + token,
      ...(data !== undefined ? { "Content-Type": "application/json" } : {}),
    },
    body: data === undefined ? undefined : JSON.stringify(data),
    signal,
  });
  let j;
  try {
    j = await r.json();
  } catch {
    throw Error("本机工作台没有响应，请重新双击 InkHarbor。");
  }
  if (!r.ok) {
    const e = Error(j.error || "操作没有完成。");
    e.status = r.status;
    throw e;
  }
  return j;
}
const samples = [
  {
    title: "帮我写一段文字",
    sub: "从一个想法开始起草",
    icon: Feather,
    color: "olive",
    prompt: "请帮我起草一段文字。用途是：",
  },
  {
    title: "读懂一份材料",
    sub: "提炼重点，解释难点",
    icon: BookOpen,
    color: "clay",
    prompt: "请阅读我添加的材料，用通俗的话总结三个重点。",
  },
  {
    title: "理清一件事情",
    sub: "把想法拆成具体步骤",
    icon: Waypoints,
    color: "slate",
    prompt: "请和我一起梳理这件事，把它拆成可以执行的步骤：",
  },
];
const EMPTY = { text: "", files: [], quotes: {}, model: "default", effort: "auto" };
const effortNames = {
  auto: "自动",
  low: "低",
  medium: "中",
  high: "高",
  xhigh: "超高",
  max: "最高",
};
const modelNames = {
  default: "跟随 CLI",
  sonnet: "Sonnet",
  opus: "Opus",
  haiku: "Haiku",
};
function Mark({ small = false }) {
  return (
    <img className={"mark " + (small ? "small" : "")} src="/mark.svg" alt="" />
  );
}
function Art() {
  return (
    <svg className="paperart" viewBox="0 0 220 136" aria-hidden="true">
      <defs>
        <pattern id="dots" width="9" height="9" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r=".9" fill="#b8c3b4" />
        </pattern>
      </defs>
      <rect x="40" y="15" width="157" height="105" fill="url(#dots)" />
      <circle cx="167" cy="30" r="14" fill="#e3b595" />
      <g stroke="#6a8375" strokeWidth="1.6" strokeLinejoin="round">
        <path d="m29 86 73 32 85-42-73-29z" fill="#c7d6c7" />
        <path d="m29 77 73 32 85-42-73-29z" fill="#e2e8dc" />
        <path d="m29 68 73 32 85-42-73-29z" fill="#f7f6e9" />
        <path
          d="m49 67 32 14m-21-19 47 19m-36-24 47 19m-35-25 27 11"
          stroke="#9cae99"
        />
        <path d="m124 40 21 9 13-6-20-9z" fill="#648370" />
      </g>
      <path d="M26 104h14m-7-7v14" stroke="#c19a72" strokeWidth="1.7" />
    </svg>
  );
}
function Modal({ title, eyebrow, close, children }) {
  const r = useRef(null);
  useEffect(() => {
    const d = r.current;
    d.showModal();
    return () => {
      if (d.open) d.close();
    };
  }, []);
  return (
    <dialog
      ref={r}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      onClick={(e) => {
        if (e.target === r.current) close();
      }}
    >
      <section className="modalCard">
        <div className="modaltop">
          <div>
            <span className="eyebrow">{eyebrow || "WORKSPACE"}</span>
            <h2>{title}</h2>
          </div>
          <button className="icon" aria-label="关闭弹窗" onClick={close}>
            <X />
          </button>
        </div>
        {children}
      </section>
    </dialog>
  );
}
const mdComponents = {
  img: ({ alt }) => (
    <span className="imagelabel">[图片：{alt || "未自动加载"}]</span>
  ),
  a: ({ href, children }) =>
    /^https?:\/\//i.test(href || "") ? (
      <a href={href} target="_blank" rel="noreferrer noopener">
        {children}
      </a>
    ) : (
      <span>{children}</span>
    ),
};
const convert = (m) => ({
  id: m.id,
  role: m.role,
  content: m.text || "",
  createdAt: new Date(m.created),
  metadata: { custom: { state: m.state, note: m.note, files: m.files, quotes: m.quotes } },
});
function Conversation({ detail, notify, anchor, onCopyRef, onOpenRef, titles }) {
  const focusTarget = useCallback(el => {
    if (!el) return;
    el.focus({ preventScroll: true });
    const frame = requestAnimationFrame(() => {
      if (!el.isConnected) return;
      const viewport = el.closest(".stream");
      el.scrollIntoView({ block: el.offsetHeight >= viewport.clientHeight ? "start" : "center", behavior: "instant" });
    });
    return () => cancelAnimationFrame(frame);
  }, [anchor]);
  const arr = detail.messages;
  const runtime = useExternalStoreRuntime({
    messages: arr,
    convertMessage: convert,
    isRunning: !!detail.active,
    onNew: async () => {
      throw Error("请使用工作台输入框。");
    },
  });
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ThreadPrimitive.Root className="thread">
        <ThreadPrimitive.Viewport className="stream" autoScroll={!anchor} scrollToBottomOnInitialize={!anchor} scrollToBottomOnRunStart={!anchor} scrollToBottomOnThreadSwitch={!anchor}>
          <div className="messagegroup">
            <ThreadPrimitive.Messages>
              {({ message: m }) => {
                const meta = m.metadata?.custom || {},
                  text = m.content
                    .filter((x) => x.type === "text")
                    .map((x) => x.text)
                    .join("\n"),
                  user = m.role === "user",
                  focused = anchor?.mid === m.id,
                  refButton = (uri, label, key) => (
                    <RefButton key={key} uri={uri} title={titles.get(parseRef(uri).cid)} open={u => onOpenRef(u, m.id)}>{label}</RefButton>
                  );
                return (
                  <MessagePrimitive.Root
                    data-message-id={m.id} tabIndex={-1} ref={focused ? focusTarget : undefined}
                    className={"msg " + (user ? "fromUser" : "fromClaude") + (focused ? " refTarget" : "")}
                  >
                    <div className="msgAuthor">
                      {user ? (
                        <span className="person">你</span>
                      ) : (
                        <Mark small />
                      )}
                      <b>{user ? "你" : "Claude"}</b>
                      {!user && <span className="microlabel">CLAUDE CODE</span>}
                      {focused && <span className="targetTag"><Link2 size={12}/> 已定位</span>}
                    </div>
                    {user ? (
                      <div className="userbody">{refParts(text).map((part, i) => part.uri ? refButton(part.uri, null, i) : part.text)}</div>
                    ) : (
                      <div className="md">
                        <Markdown
                          remarkPlugins={[remarkGfm, remarkMessageRefs]}
                          skipHtml urlTransform={refUrlTransform}
                          components={{ ...mdComponents, a: props => parseRef(props.href)
                            ? refButton(props.href, props.children === props.href ? null : props.children)
                            : mdComponents.a(props) }}
                        >
                          {text}
                        </Markdown>
                      </div>
                    )}
                    {meta.files?.length > 0 && (
                      <div className="inlinefiles">
                        {meta.files.map((n, i) => (
                          <span key={i}>
                            <Paperclip size={12} />
                            {n}
                          </span>
                        ))}
                      </div>
                    )}
                    {!user && meta.state === "running" && (
                      <span className="typing">
                        <span />
                        {text ? "正在生成" : "正在等待 CLI 回复"}
                      </span>
                    )}
                    {meta.note && (
                      <div
                        className={
                          "notebox " + (meta.state === "error" ? "warn" : "")
                        }
                      >
                        {meta.note}
                      </div>
                    )}
                    {!!meta.quotes?.length && <small className="quoteReceipt">发送时附上了 {meta.quotes.length} 段引用原文</small>}
                    <div className="msgActions">
                    {!user && text && meta.state !== "running" && (
                      <button
                        className="copy"
                        onClick={async () => {
                          try {
                            await navigator.clipboard.writeText(text);
                            notify("回答已复制");
                          } catch {
                            notify("浏览器未允许复制，请选中文字复制。");
                          }
                        }}
                      >
                        <Copy size={13} /> 复制回答
                      </button>
                    )}
                    {text.trim() && meta.state !== "running" && <button className="copy" type="button" onClick={() => onCopyRef(uriFor(detail.id, m.id))}><Link2 size={13}/> 复制消息链接</button>}
                    </div>
                  </MessagePrimitive.Root>
                );
              }}
            </ThreadPrimitive.Messages>
          </div>
        </ThreadPrimitive.Viewport>
      </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}
function Welcome({ choose, health, setup }) {
  return (
    <div className="welcomeScroll">
      <div className="welcome">
        <div className="intro">
          <div className="introtext">
            <div className="eyebrow">
              <i /> LOCAL WORKSPACE
            </div>
            <h1>今天，想从哪里开始？</h1>
            <p>写点东西，读份材料，或把一个想法聊清楚。</p>
          </div>
          <Art />
        </div>
        <div className="suggestlabel">
          <span>试试这样开始</span>
          <i />
        </div>
        <div className="suggestions">
          {samples.map((s, i) => (
            <button
              key={s.title}
              onClick={() => choose(s.prompt)}
              className="suggest"
            >
              <div className="suggesttop">
                <span className={"tile " + s.color}>
                  <s.icon size={19} />
                </span>
                <ArrowUpRight size={15} />
              </div>
              <strong>{s.title}</strong>
              <small>{s.sub}</small>
            </button>
          ))}
        </div>
        {health && !health.ready && (
          <div className="starttip">
            <div>
              <Settings2 size={17} />
              <span>
                {health.cli
                  ? `Claude Code 已安装，还需确认 ${health.provider} 配置。`
                  : "开始前，请先安装并配置 Claude Code。"}
              </span>
            </div>
            <button onClick={setup}>
              设置连接
              <ArrowRight size={14} />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
function exportChat(c) {
  const s = [
    "# " + c.title,
    "",
    ...c.messages.flatMap((m) => [
      "## " + (m.role === "user" ? "你" : "Claude"),
      "",
      m.text,
      ...(m.files.length ? ["", "材料：" + m.files.join("、")] : []),
      ...(m.quotes?.length ? ["", `发送时附上了 ${m.quotes.length} 段引用原文`] : []),
      ...(m.note ? ["", m.note] : []),
      "",
    ]),
  ].join("\n");
  const u = URL.createObjectURL(
    new Blob(["\ufeff", s], { type: "text/markdown;charset=utf-8" }),
  );
  const a = document.createElement("a");
  a.href = u;
  a.download =
    (c.title.replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").slice(0, 50) || "对话") +
    ".md";
  a.click();
  setTimeout(() => URL.revokeObjectURL(u), 1000);
}
function App() {
  const [health, H] = useState(null),
    [list, L] = useState([]),
    [projects, PS] = useState([]),
    [sidebar, setSidebar] = useState(null),
    [sidebarPending, setSidebarPending] = useState(() => new Set()),
    [baseEffort, BE] = useState("auto"),
    [prefSaving, PF] = useState(false),
    [project, PR] = useState(null),
    [projectPath, PP] = useState(""),
    [projectError, PE] = useState(""),
    [picking, PK] = useState(false),
    [cid, C] = useState(null),
    [detail, D] = useState(null),
    [drafts, W] = useState({}),
    [query, Q] = useState(""),
    [modal, M] = useState(""),
    [toast, T] = useState(""),
    [anchor, setAnchor] = useState(null),
    [trail, setTrail] = useState([]),
    [manualLink, setManualLink] = useState(""),
    [preview, setPreview] = useState(null),
    [fatal, F] = useState(""),
    [mobile, MB] = useState(false),
    [menu, MN] = useState(false),
    [posting, P] = useState(false),
    [readingKeys, setReadingKeys] = useState(() => new Set()),
    [checking, CK] = useState(false),
    [release, setRelease] = useState(null),
    [updateBusy, setUpdateBusy] = useState(""),
    [updateNote, setUpdateNote] = useState(""),
    [updating, setUpdating] = useState(false),
    [rename, RN] = useState(""),
    [drag, DR] = useState(false),
    [shutdown, SD] = useState(false),
    [stopping, ST] = useState(false);
  const selected = useRef(null),
    navEpoch = useRef(0),
    fileReads = useRef(new Set()),
    sidebarWrites = useRef(new Set()),
    tref = useRef(null),
    searchInput = useRef(null),
    input = useRef(null),
    attach = useRef(null),
    busy = useRef(false),
    mounted = useRef(true);
  const thisProject = projects.find((p) => p.id === project),
    projectName = thisProject?.name || "普通对话";
  const dk = cid || "_new:" + (project || "personal"),
    draft = {
      ...EMPTY,
      model: detail?.model || "default",
      effort: detail?.effort || baseEffort,
      ...(drafts[dk] || {}),
    };
  const refs = React.useMemo(() => draftRefs(draft.text), [draft.text]);
  const titles = React.useMemo(() => new Map(list.map(c => [c.id, c.title])), [list]);
  const readingFiles = readingKeys.has(dk);
  const active = detail?.active;
  const otherBusy = health?.busy && health.busy !== cid;
  const notify = useCallback((s) => {
    T(s);
    clearTimeout(tref.current);
    tref.current = setTimeout(() => T(""), 4200);
  }, []);
  const patch = (obj, key = dk) =>
    W((old) => ({
      ...old,
      [key]: {
        ...EMPTY,
        model: detail?.model || "default",
        effort: detail?.effort || baseEffort,
        ...old[key],
        ...obj,
      },
    }));
  const healthRefresh = useCallback(async (force = false) => {
    const h = await api(
      force ? "check" : "health",
      force ? "POST" : "GET",
      force ? {} : undefined,
    );
    H(h);
    return h;
  }, []);
  const listRefresh = useCallback(async () => {
    const r = await api("chats");
    L(r.chats);
    return r.chats;
  }, []);
  const load = useCallback(async (id) => {
    if (!id) return;
    const d = await api("chats/" + id);
    if (mounted.current && selected.current === id) D(d);
    return d;
  }, []);
  const pick = useCallback(
    (id, pid, visit = {}) => {
      ++navEpoch.current;
      if (!visit.internal) setTrail([]);
      setAnchor(visit.mid ? { mid: visit.mid } : null);
      if (pid !== undefined) {
        PR(pid);
        sessionStorage.setItem("inkharbor-project", pid || "");
      }
      selected.current = id;
      C(id);
      D(visit.detail || null);
      MB(false);
      MN(false);
      ST(false);
      try {
        sessionStorage.setItem("inkharbor-chat", id || "");
      } catch {}
      if (id && !visit.detail) load(id).catch((e) => notify(e.message));
    },
    [load, notify],
  );
  useEffect(() => {
    mounted.current = true;
    let alive = true;
    (async () => {
      try {
        const [h, l, res, prefs, layout] = await Promise.all([
          healthRefresh(),
          listRefresh(),
          api("projects"),
          api("preferences"),
          api("sidebar"),
        ]);
        if (!alive) return;
        PS(res.projects);
        BE(prefs.defaultEffort);
        setSidebar(layout);
        const pref = prefs.lastProject || "",
          remembered = sessionStorage.getItem("inkharbor-project") ?? pref;
        const chosen =
          res.projects.find((p) => p.id === remembered)?.id || null;
        const last = sessionStorage.getItem("inkharbor-chat");
        const id =
          h.busy ||
          l.find((x) => x.id === last)?.id ||
          (last === null
            ? l.find((c) => (c.project || null) === chosen)?.id
            : null);
        pick(
          id || null,
          (id ? l.find((c) => c.id === id)?.project : chosen) || null,
        );
      } catch (e) {
        if (alive) F(e.message);
      }
    })();
    const timer = setInterval(() => {
      if (document.visibilityState === "visible")
        healthRefresh().catch(() => {});
    }, 20000);
    return () => {
      alive = false;
      mounted.current = false;
      clearInterval(timer);
    };
  }, []);
  useEffect(() => {
    if (!active || !cid) return;
    const ctl = new AbortController();
    let rev = -1;
    const id = cid;
    (async () => {
      while (!ctl.signal.aborted) {
        try {
          const r = await api(
            "runs/" + active + "?after=" + rev,
            "GET",
            undefined,
            ctl.signal,
          );
          if (ctl.signal.aborted || selected.current !== id) break;
          rev = r.rev;
          D((old) =>
            !old || old.id !== id || old.active !== active
              ? old
              : {
                  ...old,
                  messages: old.messages.map((m) =>
                    m.id !== r.message
                      ? m
                      : { ...m, text: r.text, state: r.state, note: r.note },
                  ),
                },
          );
          if (r.state !== "running") {
            ST(false);
            await Promise.all([load(id), listRefresh(), healthRefresh()]);
            break;
          }
        } catch (e) {
          if (ctl.signal.aborted) break;
          if (e.status === 404) {
            load(id).catch(() => {});
            break;
          }
          notify("连接暂时中断，正在恢复显示；不会重新发送问题。");
          await new Promise((r) => setTimeout(r, 1200));
        }
      }
    })();
    return () => ctl.abort();
  }, [active, cid]);
  useEffect(() => {
    const f = (e) => {
      if (e.key === "Escape") {
        MN(false);
        MB(false);
      }
    };
    window.addEventListener("keydown", f);
    return () => window.removeEventListener("keydown", f);
  }, []);
  function focusComposerSoon() {
    const epoch = navEpoch.current;
    requestAnimationFrame(() => {
      if (mounted.current && navEpoch.current === epoch) input.current?.focus({ preventScroll: true });
    });
  }
  function updateText(text) {
    const keep = new Set(draftRefs(text).map(r => r.uri));
    patch({ text, quotes: Object.fromEntries(Object.entries(draft.quotes).filter(([uri]) => keep.has(uri))) });
  }
  async function copyRef(uri) {
    try { await navigator.clipboard.writeText(uri); notify("已复制消息链接，粘贴到另一段墨港对话即可定位原文。"); }
    catch { setManualLink(uri); M("copyRef"); }
  }
  // Verify chat ownership and message existence before changing either the draft or the view.
  async function visitRef(to, from, back = false) {
    if (busy.current) return;
    const epoch = ++navEpoch.current;
    try {
      const d = to.cid ? await api("chats/" + to.cid) : null;
      if (epoch !== navEpoch.current || !mounted.current || busy.current) return;
      if (to.mid && !d?.messages.some(m => m.id === to.mid)) {
        throw Object.assign(new Error(), { status: 404 });
      }
      setTrail(old => back ? old.slice(0, -1) : [...old.slice(-15), from]);
      Q(to.query || "");
      pick(to.cid, d ? d.project || null : to.project, { internal: true, detail: d, mid: to.mid });
      if (!to.mid) focusComposerSoon();
    } catch (e) {
      if (epoch !== navEpoch.current || !mounted.current) return;
      if (back && e.status === 404) setTrail(old => old.slice(0, -1));
      notify(e.status === 404 ? "找不到引用的消息。原会话可能已删除，或不在这份本机历史中。" : e.message);
    }
  }
  function openRef(uri, sourceMid = null) {
    const to = parseRef(uri);
    if (to) visitRef(to, { cid, project, mid: sourceMid, query });
  }
  async function previewRef(ref) {
    if (busy.current) return;
    const epoch = ++navEpoch.current;
    try {
      const source = await api(`chats/${ref.cid}/messages/${ref.mid}`);
      if (epoch !== navEpoch.current || busy.current || !mounted.current) return;
      setPreview({ ...source, uri: ref.uri, key: dk, route: health?.routeId, routeName: health?.route }); M("quoteRef");
    } catch (e) { if (epoch === navEpoch.current) notify(e.message); }
  }
  function acceptQuote(start, end) {
    if (!health?.ready || !health.routeId || preview?.key !== dk || !refs.some(r => r.uri === preview?.uri)) { M(""); return; }
    if (preview.route !== health.routeId) { M(""); notify("接收引用的 CLI 连接已变化，请重新预览。"); return; }
    if (Object.keys(draft.quotes).length >= 4) { notify("每轮最多附上 4 段引用原文。"); return; }
    patch({ quotes: { ...draft.quotes, [preview.uri]: { start, end, route: health.routeId } } });
    setPreview(null); M("");
  }
  async function send(confirmedRoute = null) {
    if (busy.current || active || otherBusy || (cid && !detail)) return;
    if (fileReads.current.has(dk)) { notify("正在读取材料，完成后再发送。"); return; }
    if (!draft.text.trim()) {
      if (draft.files.length) notify("请先输入消息；附件不会单独发送。");
      return;
    }
    if (!health?.ready) {
      M("setup");
      return;
    }
    if (detail?.needsRouteConfirmation && confirmedRoute !== health.routeId) { M("legacyRoute"); return; }
    const quotes = Object.entries(draft.quotes);
    if (quotes.some(([, q]) => q.route !== health.routeId)) {
      notify("接收引用的 CLI 连接已变化，请取消附文，再重新预览并确认。"); return;
    }
    ++navEpoch.current;
    setAnchor(null); setTrail([]);
    busy.current = true;
    P(true);
    let id = cid;
    const src = dk;
    const body = {
      text: draft.text,
      model: draft.model,
      effort: draft.effort,
      project,
      files: draft.files,
      ...(quotes.length ? { quotedReferences: quotes.map(([uri, q]) => ({ uri, start: q.start, end: q.end })), referenceRoute: quotes[0][1].route } : {}),
      expectedRoute: health.routeId,
      ...(detail?.needsRouteConfirmation ? {confirmLegacyRoute: confirmedRoute} : {}),
    };
    try {
      if (!id) {
        id = (await api("chats", "POST", { project })).id;
        selected.current = id;
        C(id);
        sessionStorage.setItem("inkharbor-chat", id);
        W((old) => ({ ...old, [id]: old[src] || EMPTY }));
      }
      await api("chats/" + id + "/turn", "POST", body);
      W((old) => {
        const next = { ...old };
        delete next[src];
        next[id] = { ...EMPTY, model: body.model, effort: body.effort };
        return next;
      });
      await Promise.all([load(id), listRefresh(), healthRefresh()]);
    } catch (e) {
      notify(e.message);
      if (e.status === 412) {
        await healthRefresh();
        M("setup");
      }
      if (id) {
        await Promise.allSettled([load(id), listRefresh(), healthRefresh()]);
      }
    } finally {
      busy.current = false;
      P(false);
    }
  }
  function jumpToActive() {
    const row = list.find((c) => c.id === health?.busy);
    if (row) pick(row.id, row.project || null);
    else
      listRefresh()
        .then((rows) => {
          const r = rows.find((c) => c.id === health?.busy);
          if (r) pick(r.id, r.project || null);
        })
        .catch((e) => notify(e.message));
  }
  async function stop() {
    if (!active || stopping) return;
    ST(true);
    try {
      await api("runs/" + active + "/stop", "POST", {});
    } catch (e) {
      notify(e.message);
      ST(false);
    }
  }
  async function addFiles(items) {
    const key = dk;
    if (!items?.length || fileReads.current.has(key) || busy.current || active) return;
    fileReads.current.add(key); setReadingKeys(new Set(fileReads.current));
    try {
      const next = [...draft.files];
      for (const f of Array.from(items || [])) {
        if (next.length >= 4) throw Error("一次最多添加 4 份材料。");
        if (
          !/\.(txt|md|json|csv|tsv|log)$/i.test(f.name) ||
          f.size > 98304 ||
          f.name.length > 180
        )
          throw Error(
            "请选择 96 KiB 以内的 TXT、MD、CSV、TSV、JSON 或 LOG 文本。",
          );
        const b = new Uint8Array(await f.arrayBuffer());
        let enc =
          b[0] === 255 && b[1] === 254
            ? "utf-16le"
            : b[0] === 254 && b[1] === 255
              ? "utf-16be"
              : "utf-8";
        let text;
        try {
          text = new TextDecoder(enc, { fatal: true }).decode(b);
        } catch {
          throw Error("无法读取编码，请另存为 UTF-8 文本。");
        }
        if (text.includes("\0")) throw Error("不能添加二进制文件。");
        next.push({ name: f.name, text });
      }
      if (
        next.reduce((n, f) => n + new TextEncoder().encode(f.text).length, 0) >
        98304
      )
        throw Error("材料合计不能超过 96 KiB。");
      patch({ files: next }, key);
    } catch (e) {
      notify(e.message);
    }
    fileReads.current.delete(key); setReadingKeys(new Set(fileReads.current));
    if (attach.current) attach.current.value = "";
  }
  async function checkRelease() {
    setUpdateBusy("check"); setUpdateNote(""); setRelease(null);
    try { const info = await api("updates/check", "POST", {}); setRelease(info);
      setUpdateNote(info.available ? `有新版本 v${info.latest}（${(info.size / 1048576).toFixed(1)} MB）。` : (info.current === info.latest ? `当前已是最新稳定版（v${info.current}）。` : `本机版本 v${info.current} 高于已发布的 v${info.latest}，不会降级。`));
    } catch(e) { setUpdateNote(e.message); } finally { setUpdateBusy(""); }
  }
  async function installRelease() {
    if (!release?.available || updateBusy) return;
    setUpdateBusy("install"); setUpdateNote("正在下载并验证签名，请勿关闭工作台。");
    try { await api("updates/install", "POST", {version: release.latest}); setUpdating(true); M(""); }
    catch(e) { setUpdateNote(e.message); } finally { setUpdateBusy(""); }
  }
  async function recheck() {
    CK(true);
    try {
      const h = await healthRefresh(true);
      notify(
        h.ready
          ? `已识别 ${h.provider} 配置`
          : "已检查；尚未就绪，没有发送模型请求。",
      );
    } catch (e) {
      notify(e.message);
    } finally {
      CK(false);
    }
  }
  async function action(fn) {
    try {
      await fn();
      M("");
      MN(false);
    } catch (e) {
      notify(e.message);
    }
  }
  function selectProject(pid) {
    if (busy.current) return;
    ++navEpoch.current;
    PR(pid);
    api("preferences", "PATCH", { lastProject: pid }).catch((e) =>
      notify(e.message),
    );
    Q("");
    if (pid !== project) {
      const next =
        list.find(
          (c) => c.id === health?.busy && (c.project || null) === pid,
        ) || list.find((c) => (c.project || null) === pid);
      pick(next?.id || null, pid);
    } else {
      sessionStorage.setItem("inkharbor-project", pid || "");
      MB(false);
    }
    M("");
    PE("");
    PP("");
  }
  async function changeSidebar(kind, id, data) {
    const key = sidebarKey(kind, id);
    const writes = sidebarWrites.current;
    if (!sidebar || writes.has(key)) return false;
    writes.add(key);
    setSidebarPending(new Set(writes));
    try {
      const path = id ? `sidebar/${kind}/${id}` : "sidebar/personal";
      const result = await api(path, "PATCH", data);
      setSidebar(old => {
        if (kind === "personal") return { ...old, personalCollapsed: result.collapsed };
        const next = { ...old[kind] };
        if (result.pinnedAt == null && !result.collapsed) delete next[id];
        else next[id] = kind === "chats" ? result.pinnedAt : result;
        return { ...old, [kind]: next };
      });
      return true;
    } catch (e) {
      notify(e.message);
      return false;
    } finally {
      writes.delete(key);
      setSidebarPending(new Set(writes));
    }
  }
  function newChatIn(pid) {
    if (busy.current) return;
    Q("");
    pick(null, pid);
    focusComposerSoon();
  }
  function openProjects() {
    if (busy.current) return;
    PP("");
    PE("");
    M("projects");
    MB(false);
  }
  async function addProject(native = false) {
    if (picking) return;
    PK(true);
    PE("");
    try {
      const r = await api(
        native ? "projects/pick" : "projects",
        "POST",
        native ? { project } : { path: projectPath },
      );
      if (!r.project) return;
      PS((old) => [r.project, ...old.filter((x) => x.id !== r.project.id)]);
      selectProject(r.project.id);
    } catch (e) {
      PE(e.message);
    } finally {
      PK(false);
    }
  }
  const title = detail?.title || list.find((i) => i.id === cid)?.title || "新对话";
  if (updating) return <main className="locked"><Mark/><h1>正在重启工作台</h1><p>新版本会在新的页面打开，可以关闭此页。若未自动打开，请稍后双击原来的启动文件。</p></main>;
  if (fatal || shutdown)
    return (
      <main className="locked">
        <Mark />
        <h1>{shutdown ? "工作台已退出" : "需要重新打开工作台"}</h1>
        <p>
          {shutdown ? "对话已保存在本机。下次双击墨港即可继续。" : fatal}
        </p>
      </main>
    );
  return (
    <div className="shell">
      {mobile && (
        <button
          className="sideShade"
          aria-label="收起侧栏"
          onClick={() => MB(false)}
        />
      )}
      <aside className={"side " + (mobile ? "show" : "")}>
        <div className="brand">
          <Mark />
          <div>
            <strong>墨港 <span className="englishBrand">InkHarbor</span></strong>
            <small>本地 CLI 工作台</small>
          </div>
        </div>
        <button
          className="newchat"
          disabled={posting || !sidebar}
          title={`在「${projectName}」中新建对话`}
          onClick={() => newChatIn(project)}
        >
          <span>
            <Plus size={18} />
            新建对话
          </span>
          <PenLine size={14} />
        </button>
        <div className="sideTools">
          <button className="sideAddProject" aria-label="选择项目文件夹" type="button" onClick={openProjects} disabled={posting || !sidebar}>
            <FolderPlus size={16} aria-hidden="true" />
            添加项目文件夹
          </button>
          <div className="search">
            <label htmlFor="sidebar-query" className="searchIcon"><Search size={15} aria-hidden="true" /></label>
            <input
              id="sidebar-query"
              ref={searchInput}
              placeholder="搜索对话或项目"
              value={query}
              onChange={(e) => Q(e.target.value)}
              aria-label="搜索对话"
            />
            {query && <button type="button" className="searchClear" aria-label="清空搜索" onClick={() => { Q(""); searchInput.current?.focus(); }}><X size={13} /></button>}
          </div>
        </div>
        <WorkspaceSidebar
          projects={projects} chats={list} state={sidebar} pending={sidebarPending}
          query={query} openId={cid} activeProject={project} runningId={health?.busy}
          posting={posting} onChange={changeSidebar}
          onSelect={chat => { if (!busy.current) pick(chat.id, chat.project || null); }}
          onNew={newChatIn}
        />
        <div className="sidefoot">
          <button
            onClick={() => {
              M("setup");
              MB(false);
            }}
          >
            <Settings2 size={16} />
            连接与设置
            <ChevronRight size={14} />
          </button>
          <div>
            <i /> 本机运行<span>{health?.appVersion ? `v${health.appVersion}` : ""}</span>
          </div>
        </div>
      </aside>
      <main className="main">
        <header>
          <div className="crumb">
            <button
              className="icon hamburger"
              onClick={() => MB(true)}
              aria-label="打开侧栏"
            >
              <Menu />
            </button>
            <button
              className="crumbroot projectCrumb"
              onClick={openProjects}
              disabled={posting}
              aria-label="切换项目"
              title={thisProject?.path || "选择项目或使用普通对话"}
            >
              <FolderOpen size={16} />
              <span>{projectName}</span>
            </button>
            <span className="sep">/</span>
            <b>{title}</b>
          </div>
          <div className="righthead">
            <button
              className={"status " + (health?.ready ? "ready" : "")}
              onClick={() => M("setup")}
            >
              <i />
              {!health
                ? "正在检测"
                : health.ready
                  ? "CLI 已就绪"
                  : "连接待设置"}
            </button>
            {cid && (
              <div className="menubox">
                <button
                  className="icon"
                  aria-label="对话选项"
                  aria-expanded={menu}
                  onClick={() => MN(!menu)}
                >
                  <MoreHorizontal />
                </button>
                {menu && (
                  <>
                    <button
                      className="dismiss"
                      aria-label="关闭对话选项"
                      onClick={() => MN(false)}
                    />
                    <div className="popmenu">
                      <button
                        onClick={() => {
                          RN(title);
                          MN(false);
                          M("rename");
                        }}
                      >
                        <PenLine />
                        重命名
                      </button>
                      <button
                        disabled={!detail?.messages.length}
                        onClick={() => {
                          exportChat(detail);
                          MN(false);
                        }}
                      >
                        <Download />
                        导出 Markdown
                      </button>
                      <button
                        className="danger"
                        disabled={!!active}
                        onClick={() => {
                          MN(false);
                          M("delete");
                        }}
                      >
                        <Trash2 />
                        删除本机记录
                      </button>
                    </div>
                  </>
                )}
              </div>
            )}
          </div>
        </header>
        <div className="content">
          {!!trail.length && <div className="refNav" role="navigation" aria-label="引用导航"><span><Link2 size={15}/> 正在查看引用原文</span><button type="button" disabled={posting} onClick={() => visitRef(trail.at(-1), null, true)}><Undo2 size={14}/> 返回引用处</button></div>}
          {cid && !detail ? (
            <div className="loading">
              <LoaderCircle className="spin" />
              正在读取对话…
            </div>
          ) : detail?.messages.length ? (
            <Conversation key={cid} detail={detail} notify={notify} titles={titles} anchor={anchor} onOpenRef={openRef} onCopyRef={copyRef} />
          ) : (
            <Welcome
              health={health}
              setup={() => M("setup")}
              choose={(text) => {
                updateText(text);
                input.current?.focus();
              }}
            />
          )}
          <div className="composewrap">
            <div
              className={"composer " + (drag ? "drag" : "")}
              onDragOver={(e) => {
                e.preventDefault();
                DR(true);
              }}
              onDragLeave={() => DR(false)}
              onDrop={(e) => {
                e.preventDefault();
                DR(false);
                if (!active) addFiles(e.dataTransfer.files);
              }}
            >
              {!!refs.length && <section className="draftRefs" aria-label="本轮内部引用">
                <small>墨港内部引用 · 默认只定位，不向 Claude 附上原文</small>
                {refs.map((r, i) => <div className="draftRef" key={r.uri}>
                  <span title={titles.get(r.cid)}><Link2 size={13}/> {i+1}. {titles.get(r.cid) || "本机消息"}</span>
                  <button type="button" disabled={posting} onClick={() => openRef(r.uri)}>定位原文</button>
                  {draft.quotes[r.uri] ? <button type="button" disabled={posting} onClick={() => { const next = { ...draft.quotes }; delete next[r.uri]; patch({ quotes: next }); }}>取消附文（{draft.quotes[r.uri].end-draft.quotes[r.uri].start} 字）</button> :
                    <button type="button" disabled={posting} onClick={() => previewRef(r)}>预览并附上原文</button>}
                </div>)}
              </section>}
              {draft.files.length > 0 && (
                <div className="chips">
                  {draft.files.map((f, i) => (
                    <span key={i}>
                      <FileText size={13} />
                      {f.name}
                      <button
                        disabled={readingFiles} aria-label={"移除 " + f.name}
                        onClick={() =>
                          patch({
                            files: draft.files.filter((_, j) => i !== j),
                          })
                        }
                      >
                        <X size={12} />
                      </button>
                    </span>
                  ))}
                </div>
              )}
              {draft.files.length > 0 && <p className="attachmentHint" id="attachment-hint">
                {draft.text.trim() ? "所选材料将随本轮消息发送。" : "请先输入消息；附件不会单独发送。"}
              </p>}
              <textarea
                ref={input}
                rows={2}
                maxLength={24000}
                aria-label="消息"
                aria-describedby={draft.files.length ? "attachment-hint" : undefined}
                placeholder="输入消息，可拖入文本材料…"
                value={draft.text}
                onChange={(e) => updateText(e.target.value)}
                onKeyDown={(e) => {
                  if (
                    e.key === "Enter" &&
                    !e.shiftKey &&
                    !e.nativeEvent.isComposing &&
                    e.nativeEvent.keyCode !== 229
                  ) {
                    e.preventDefault();
                    send();
                  }
                }}
              />
              <div className="composetools">
                <div className="toolsleft">
                  <input
                    type="file"
                    multiple
                    hidden
                    ref={attach}
                    accept=".txt,.md,.csv,.tsv,.json,.log"
                    onChange={(e) => addFiles(e.target.files)}
                    aria-label="选择文本材料"
                  />
                  <button
                    className="attach"
                    onClick={() => attach.current?.click()}
                    disabled={!!active || posting || readingFiles}
                    title="支持文本材料，每次最多 4 份，合计 96 KiB"
                  >
                    <Paperclip size={16} />
                    <span>{readingFiles ? "读取材料中…" : "添加材料"}</span>
                  </button>
                  <i />
                  <label className="modelpick">
                    <span className="modeldot" />
                    <select
                      aria-label="模型"
                      value={draft.model}
                      onChange={(e) => patch({ model: e.target.value })}
                      disabled={!!active}
                    >
                      {Object.entries(modelNames).map(([k, v]) => (
                        <option key={k} value={k}>
                          {v}
                        </option>
                      ))}
                    </select>
                    <ChevronDown size={13} />
                  </label>
                  <i />
                  <label
                    className="modelpick effortpick"
                    title="思考深度；非自动选项通过原生 --effort 发送。部分模型可能限制较高档位。"
                  >
                    <span>思考</span>
                    <select
                      aria-label="思考深度"
                      value={draft.effort}
                      onChange={(e) => patch({ effort: e.target.value })}
                      disabled={!!active || posting}
                    >
                      {["auto", ...(health?.efforts || [])].map((k) => (
                        <option key={k} value={k}>
                          {effortNames[k]}
                        </option>
                      ))}
                    </select>
                    <ChevronDown size={13} />
                  </label>
                </div>
                {active ? (
                  <button
                    className="send stop"
                    disabled={stopping}
                    onClick={stop}
                  >
                    <Square size={14} fill="currentColor" />
                    {stopping ? "停止中" : "停止"}
                  </button>
                ) : (
                  <button
                    disabled={
                      posting || readingFiles ||
                      (cid && !detail) ||
                      !!otherBusy ||
                      !draft.text.trim()
                    }
                    className="send"
                    onClick={send}
                    aria-label="发送"
                  >
                    {posting ? (
                      <LoaderCircle className="spin" size={16} />
                    ) : (
                      <ArrowUp size={18} />
                    )}
                    发送
                  </button>
                )}
              </div>
            </div>
            <div className="composerfoot">
              <span>
                <ShieldCheck size={12} />
                {otherBusy ? (
                  <button className="jumpActive" onClick={jumpToActive}>
                    另一个对话正在生成 · 查看
                  </button>
                ) : (
                  <button className="routeHint" onClick={() => M("setup")} title={health?.route || "查看连接"} aria-label="查看当前 CLI 连接">Claude Code · {health?.ready ? health.route : "连接待设置"}</button>
                )}
              </span>
              <span>Enter 发送 · Shift + Enter 换行</span>
            </div>
          </div>
        </div>
      </main>
      {modal === "copyRef" && <Modal title="复制消息链接" close={() => M("")}><p className="desc">浏览器未允许写入剪贴板。请复制下方链接，在墨港对话中粘贴。</p><input className="manualRef" aria-label="内部消息链接" autoFocus readOnly value={manualLink} onFocus={e => e.target.select()}/></Modal>}
      {modal === "quoteRef" && preview && <Modal title="预览引用原文" close={() => { setPreview(null); M(""); }}><QuotePreview key={preview.uri} source={preview} canAdd={!!health?.ready} routeName={preview.routeName} close={() => { setPreview(null); M(""); }} accept={acceptQuote}/></Modal>}
      {modal === "projects" && (
        <Modal
          title="项目文件夹"
          eyebrow="PROJECTS"
          close={() => {
            if (!picking) M("");
          }}
        >
          <p className="desc">
            选择项目后，Claude Code
            会在该目录启动，可按需查找、读取文件，不会编辑文件或运行终端命令。已有对话始终属于原项目。
          </p>
          <div className="projectList" aria-label="项目列表">
            {[
              {
                id: null,
                name: "普通对话",
                path: "不关联文件夹，不开放项目读取工具",
              },
              ...projects,
            ].map((x) => (
              <button
                key={x.id || "personal"}
                className={x.id === project ? "current" : ""}
                disabled={picking}
                onClick={() => selectProject(x.id)}
              >
                <FolderOpen size={16} />
                <span>
                  <strong>{x.name}</strong>
                  <small>{x.path}</small>
                </span>
                {x.id === project && <Check size={15} />}
              </button>
            ))}
          </div>
          <button
            className="primary browseProject"
            disabled={picking}
            onClick={() => addProject(true)}
          >
            <FolderOpen size={15} />
            {picking ? "正在打开…" : "浏览本机文件夹…"}
          </button>
          <form
            className="projectForm"
            onSubmit={(e) => {
              e.preventDefault();
              addProject(false);
            }}
          >
            <label className="fieldlabel">
              或粘贴文件夹完整路径
              <input
                aria-label="项目文件夹完整路径"
                placeholder="从资源管理器地址栏复制路径"
                value={projectPath}
                disabled={picking}
                onChange={(e) => PP(e.target.value)}
              />
            </label>
            <button className="quiet" disabled={picking || !projectPath.trim()}>
              使用此目录
            </button>
          </form>
          {projectError && (
            <p role="alert" className="notebox warn">
              {projectError}
            </p>
          )}
          <p className="projectHint">
            添加项目不会上传整目录。仅选你信任且可交给服务商处理的资料目录。
          </p>
        </Modal>
      )}
      {modal === "setup" && (
        <Modal title="连接与设置" eyebrow="CONNECTION" close={() => M("")}>
          <p className="desc">
            沿用本机 Claude Code 的配置。这里不需要填写
            Key，检查连接也不会消耗额度。
          </p>
          <div className="checkrow">
            <span>原版 Claude Code</span>
            <b>{health?.cli ? "v" + health.version : "未就绪"}</b>
          </div>
          <div className="checkrow">
            <span>当前路由</span>
            <b>{health?.route || "检测中"}</b>
          </div>
          <div className={"notePanel " + (health?.ready ? "good" : "")}>
            <ShieldCheck size={18} />
            <span>
              {health?.cli
                ? health.note
                : health?.version || "正在检查本机配置。"}
            </span>
          </div>
          <label className="checkrow prefRow">
            <span>新对话默认思考深度</span>
            <select
              aria-label="新对话默认思考深度"
              value={baseEffort}
              disabled={prefSaving}
              onChange={async (e) => {
                const val = e.target.value;
                PF(true);
                try {
                  const pref = await api("preferences", "PATCH", {
                    defaultEffort: val,
                  });
                  BE(pref.defaultEffort);
                  notify("已保存为新对话的默认深度");
                } catch (err) {
                  notify(err.message);
                } finally {
                  PF(false);
                }
              }}
            >
              {["auto", ...(health?.efforts || [])].map((k) => (
                <option key={k} value={k}>
                  {effortNames[k]}
                </option>
              ))}
            </select>
          </label>
          <section className="updateBox" aria-label="软件更新">
            <div className="updateRow"><div><b>软件更新</b><small>当前 v{health?.appVersion || "…"} · Windows 稳定版</small></div><button className="quiet" disabled={!!updateBusy} onClick={checkRelease}><RefreshCw size={14} className={updateBusy === "check" ? "spin" : ""}/>{updateBusy === "check" ? "正在检查" : "检查更新"}</button></div>
            <p>仅使用本机 GitHub CLI 登录访问私有发布，不需要模型 Key。无权限或未安装 gh 时，可让管理员提供便携包。</p>
            <p><a className="localnotice" href="https://github.com/liuniang3/InkHarbor/releases/latest" target="_blank" rel="noreferrer noopener">在浏览器查看发布页 ↗</a></p>
            {(updateNote || health?.lastUpdate) && <p className="updateNote" aria-live="polite">{updateNote || health.lastUpdate}</p>}
            {release?.available && (release.installable ? <button className="launchSwitch" disabled={!!updateBusy || !!health?.busy} onClick={() => M("confirmUpdate")}><Download size={15}/>下载并安装 v{release.latest}</button> : <p>源码运行不支持原位安装，请下载便携版。</p>)}
          </section>
          <h3>如何连接</h3>
          <ol className="steps"><li>先让原版 Claude Code 能正常对话：可使用官方登录、已有的兼容服务或云平台。无需在墨港中填写任何 Key。</li><li>若使用 CC Switch，在它的 Claude 页选择你想用的配置、关闭自动故障转移，再回到这里点「重新检测」。使用官方或直连接入时不需要 CC Switch。</li></ol>
          {health?.ccSwitch && (
            <button
              className="launchSwitch"
              onClick={async () => {
                try {
                  await api("open-switch", "POST", {});
                  notify(
                    `已请求打开 CC Switch；请在 Claude 页自行确认所用配置。`,
                  );
                } catch (e) {
                  notify(e.message);
                }
              }}
            >
              <FolderOpen size={15} />
              打开 CC Switch
              <ArrowUpRight size={13} />
            </button>
          )}
          <p className="guideLinks">
            <a
              href="https://code.claude.com/docs/en/quickstart"
              target="_blank"
              rel="noreferrer noopener"
            >
              官方 CLI 安装说明 ↗
            </a>
            <a
              href="https://github.com/farion1231/cc-switch"
              target="_blank"
              rel="noreferrer noopener"
            >
              CC Switch 项目 ↗
            </a>
          </p>
          <details>
            <summary>支持的材料与隐私</summary>
            <p>
              纯文本 TXT、MD、CSV、TSV、JSON、LOG；每次最多 4 份，合计 96
              KiB。文件内容随你发送的消息进入 CLI。不要添加密钥或机密材料。
            </p>
            <p>
              普通对话不开放文件工具；选择项目后仅开放 Claude Code
              的读取与查找工具，不提供终端、修改文件或
              MCP。历史保存在本机；删除工作台记录不会删除 Claude Code
              自己的会话文件。工作台不保存供应商密钥，也不会替你切换账号。
            </p>
            <a
              className="localnotice"
              href="/notices.txt"
              target="_blank"
              rel="noreferrer noopener"
            >
              开源组件与许可证
            </a>
          </details>
          <div className="modalactions">
            <button className="quiet" onClick={() => M("quit")}>
              <Power size={14} />
              退出工作台
            </button>
            <button className="primary" onClick={recheck} disabled={checking}>
              <RefreshCw size={15} className={checking ? "spin" : ""} />
              {checking ? "检测中" : "重新检测"}
            </button>
          </div>
        </Modal>
      )}
      {modal === "legacyRoute" && <Modal title="用当前连接继续旧对话？" close={() => M("")}><p className="desc">旧版没有记录此对话的供应商。继续会让「{health?.route}」接收原对话上下文。不想分享原历史，可以取消后新建对话。</p><div className="modalactions"><button className="quiet" onClick={() => M("")}>取消</button><button className="primary" onClick={() => { M(""); send(health.routeId); }}>确认连接并发送</button></div></Modal>}
      {modal === "confirmUpdate" && release && (
        <Modal title="安装并重启工作台？" close={() => { if (!updateBusy) M("setup"); }}>
          <p className="desc">从 v{health?.appVersion} 升级到 v{release.latest}。工作台会校验签名和文件，再替换本目录的程序。项目、已保存的对话和设置会保留；未发送草稿不会恢复。请先退出其他运行中的墨港实例。</p>
          {updateNote && <p className="desc" aria-live="polite">{updateNote}</p>}
          <div className="modalactions"><button className="quiet" disabled={!!updateBusy} onClick={() => M("setup")}>取消</button><button className="primary" disabled={!!updateBusy} onClick={installRelease}>{updateBusy === "install" ? "正在校验安装…" : "确认安装并重启"}</button></div>
        </Modal>
      )}
      {modal === "rename" && (
        <Modal title="重命名对话" close={() => M("")}>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              action(async () => {
                await api("chats/" + cid, "PATCH", { title: rename });
                await Promise.all([load(cid), listRefresh()]);
              });
            }}
          >
            <label className="fieldlabel">
              对话标题
              <input
                autoFocus
                maxLength={60}
                value={rename}
                onChange={(e) => RN(e.target.value)}
              />
            </label>
            <div className="modalactions">
              <button type="button" className="quiet" onClick={() => M("")}>
                取消
              </button>
              <button className="primary" disabled={!rename.trim()}>
                保存标题
              </button>
            </div>
          </form>
        </Modal>
      )}
      {modal === "delete" && (
        <Modal title="删除这段本机记录？" close={() => M("")}>
          <p className="desc">
            「{title}」将从工作台移除，不可撤销。Claude Code
            自己的原生记录不受影响。
          </p>
          <div className="modalactions">
            <button className="quiet" onClick={() => M("")}>
              取消
            </button>
            <button
              className="destructive"
              onClick={() =>
                action(async () => {
                  await api("chats/" + cid, "DELETE", {});
                  const l = await listRefresh();
                  pick(
                    l.find((c) => (c.project || null) === project)?.id || null,
                    project,
                  );
                })
              }
            >
              确认删除
            </button>
          </div>
        </Modal>
      )}
      {modal === "quit" && (
        <Modal title="退出本机工作台？" close={() => M("")}>
          <p className="desc">
            这会关闭本机服务，保留对话。下次双击 InkHarbor 即可重新打开。
          </p>
          <div className="modalactions">
            <button className="quiet" onClick={() => M("")}>
              取消
            </button>
            <button
              className="primary"
              onClick={() =>
                action(async () => {
                  await api("quit", "POST", {});
                  SD(true);
                })
              }
            >
              确认退出
            </button>
          </div>
        </Modal>
      )}
      {toast && (
        <div className="toast" role="status">
          {toast}
        </div>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")).render(<App />);
