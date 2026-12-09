/** Adapted from DeepSeek Harness WorkspaceBrowser and its workspace tree. MIT. */
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { History, Pin } from "lucide-react";
import { WorkspaceRow, SessionRow } from "./dsh/SessionRows.jsx";
import browser from "./dsh/WorkspaceBrowser.module.css";

export const sidebarKey = (kind, id) => `${kind}:${id || "personal"}`;
export const DEFAULT_VIEW = { group: "workspace", order: "manual", archive: "hide" };
const PERSONAL = { id: null, name: "普通对话", path: "" };
const canonical = path => path.replaceAll("\\", "/").replace(/\/+$/, "").toLowerCase();
const sortAt = (a, b) => (b.updated || 0) - (a.updated || 0);
function sortRows(rows, order, pinnedAt = () => 0) {
  const stable = new Map(rows.map((entry, index) => [entry.id, index]));
  const fallback = (a, b) => pinnedAt(b.id) - pinnedAt(a.id) || stable.get(a.id) - stable.get(b.id);
  return [...rows].sort((a, b) => order === "manual"
    ? (a.manualRank ?? -1) - (b.manualRank ?? -1) || fallback(a, b)
    : sortAt(a, b) || fallback(a, b));
}
export function WorkspaceSidebar({ projects, chats, state, pending, view, query, snippets, searching, openId, activeProject, runningIds, posting,
  onChange, onSelect, onNew, onSessionMenu, onProjectMenu, onRename, onArchive, onReorder, popup }) {
  const hover = useRef(false), nav = useRef(null), dragging = useRef(null), pinFocus = useRef(null);
  const [mark, setMark] = useState(null), [now, setNow] = useState(Date.now());
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 30000); return () => clearInterval(timer); }, []);
  const term = query.trim().toLocaleLowerCase();
  const model = useMemo(() => {
    if (!state) return null;
    const byProject = new Map(projects.map(p => [p.id, p]));
    const allowed = chats.filter(c => (view.archive === "all" || (view.archive === "only" ? !!c.archived : !c.archived)));
    const matching = allowed.filter(c => {
      const p = byProject.get(c.project);
      return !term || [c.title, p?.name, p?.path, c.workspaceName, c.project ? null : PERSONAL.name].some(v => v?.toLocaleLowerCase().includes(term)) || Object.hasOwn(snippets, c.id);
    });
    const pinnedChats = sortRows(matching.filter(c => state.chats[c.id] != null), view.order, id => state.chats[id] || 0);
    const unpinned = sortRows(matching.filter(c => state.chats[c.id] == null), view.order);
    const groups = new Map();
    for (const p of [PERSONAL, ...projects]) groups.set(p.id, { project: p, rows: [], children: [], pinnedCount: 0, parent: null });
    for (const c of unpinned) (groups.get(c.project) || groups.get(null)).rows.push(c);
    for (const c of pinnedChats) (groups.get(c.project) || groups.get(null)).pinnedCount++;
    const ordered = sortRows(projects, view.order, id => state.projects[id]?.pinnedAt || 0);
    const pinnedProjects = [], regularProjects = [];
    if (view.group === "tree" && !term) {
      const paths = new Map(projects.map(p => [canonical(p.path), p.id]));
      for (const p of ordered) {
        const here = groups.get(p.id);
        if (state.projects[p.id]?.pinnedAt != null) continue;
        for (let path = canonical(p.path), i; (i = path.lastIndexOf("/")) > 0;) {
          path = path.slice(0, i);
          const parent = paths.get(path);
          if (parent && parent !== p.id) { here.parent = parent; groups.get(parent).children.push(here); break; }
        }
      }
    }
    for (const p of ordered) {
      const g = groups.get(p.id);
      if (g.parent || (term && !g.rows.length && !g.pinnedCount && ![p.name, p.path].some(v => v.toLocaleLowerCase().includes(term)))) continue;
      (state.projects[p.id]?.pinnedAt != null ? pinnedProjects : regularProjects).push(g);
    }
    const personal = groups.get(null);
    const personalGroup = !term || personal.rows.length || personal.pinnedCount || PERSONAL.name.includes(term) ? personal : null;
    return { pinnedProjects, pinnedChats, regularProjects, personalGroup, unpinned, byProject };
  }, [projects, chats, state, view, term, snippets]);

  function drag(kind, id, bucket, enabled = true) {
    if (!enabled || term || view.order !== "manual" || posting) return null;
    const key = sidebarKey(kind, id);
    const half = e => e.clientY < e.currentTarget.getBoundingClientRect().top + e.currentTarget.offsetHeight / 2 ? "before" : "after";
    const valid = () => dragging.current?.kind === kind && dragging.current.id !== id && dragging.current.bucket === bucket;
    return { mark: mark?.key === key ? mark.side : null, handlers: {
      draggable: true,
      onDragStart(e) { dragging.current = { kind, id, bucket }; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("application/x-dsh-session", id); },
      onDragOver(e) {
        if (!valid()) return;
        e.preventDefault(); e.dataTransfer.dropEffect = "move";
        const side = half(e); setMark(previous => previous?.key === key && previous.side === side ? previous : { key, side });
      },
      onDragLeave(e) { if (!e.currentTarget.contains(e.relatedTarget)) setMark(previous => previous?.key === key ? null : previous); },
      onDragEnd() { dragging.current = null; setMark(null); },
      onDrop(e) {
        if (!valid()) return;
        e.preventDefault(); e.stopPropagation(); const source = dragging.current.id; dragging.current = null; setMark(null);
        onReorder(kind, { id: source, target: id, placement: half(e) });
      },
    } };
  }
  useLayoutEffect(() => {
    // A pin moves the row between lists. Restore keyboard focus after React
    // commits the new row, not on an animation frame racing that commit.
    const request = pinFocus.current;
    if (!request || !state) return;
    const pinnedAt = request.kind === "chats" ? state.chats[request.id] : state.projects[request.id]?.pinnedAt;
    if ((pinnedAt != null) !== request.pin) return;
    pinFocus.current = null;
    const next = nav.current?.querySelector(`[data-pin-key="${request.key}"]`)
      || nav.current?.querySelector(`[data-sidebar-group="${request.parent || "personal"}"]`) || nav.current;
    next?.focus({ preventScroll: true });
  }, [state]);
  async function pin(e, kind, id, pin, parent = null) {
    const key = sidebarKey(kind, id);
    if (pending.has(key)) return;
    const request = e.detail === 0 ? { kind, id, pin, parent, key } : null;
    if (request) pinFocus.current = request;
    if (!await onChange(kind, id, { pinned: pin }) && pinFocus.current === request) pinFocus.current = null;
  }
  function chatRow(chat, pinned = false, depth = 0) {
    const label = model.byProject.get(chat.project)?.name || chat.workspaceName || PERSONAL.name;
    return <li key={chat.id}>
      <SessionRow chat={chat} selected={chat.id === openId} posting={posting} pinned={pinned} pinKey={sidebarKey("chats", chat.id)}
        running={runningIds.has(chat.id)} project={label} depth={depth} now={now} inFlat={view.group === "flat" || pinned} snippet={snippets[chat.id]}
        onSelect={() => onSelect(chat)} onMenu={e => onSessionMenu(e, chat)} menuOpen={popup?.kind === "chat" && popup.target === chat.id}
        onRename={() => onRename(chat)} onPin={e => pin(e, "chats", chat.id, !pinned, chat.project)}
        onArchive={() => onArchive(chat, !chat.archived)} hover={hover} drag={drag("chats", chat.id, `${pinned}:${view.group === "flat" ? "*" : chat.project}`)} />
    </li>;
  }
  function projectGroup(group, depth = 0) {
    const { project, rows, children, pinnedCount } = group, id = project.id || "personal";
    const kind = project.id ? "projects" : "personal", pinKey = sidebarKey(kind, project.id);
    const saved = project.id ? state.projects[project.id] : { collapsed: state.personalCollapsed };
    const pinned = saved?.pinnedAt != null;
    const searchExpanded = Boolean(term && (rows.length || pinnedCount));
    const expanded = searchExpanded || !saved?.collapsed;
    return <li key={id} className={browser.groupSection}>
      <WorkspaceRow project={project} active={project.id === activeProject} expanded={expanded} blocked={searchExpanded || pending.has(pinKey)} group={id} posting={posting} hover={hover}
        onFold={() => onChange(kind, project.id, { collapsed: expanded })} onNew={() => onNew(project.id)} pinned={pinned} pinKey={pinKey}
        onPin={e => pin(e, kind, project.id, !pinned, project.id)} onMenu={project.id ? e => onProjectMenu(e, project) : undefined}
        menuOpen={popup?.kind === "project" && popup.target === project.id} depth={depth}
        drag={drag("projects", id, `project:${pinned}:${group.parent || ""}`, !!project.id)} />
      <div id={`side-children-${id}`} hidden={!expanded}>
        {expanded && (rows.length || children.length ? <ul>{children.map(c => projectGroup(c, depth + 1))}{rows.map(c => chatRow(c, false, depth + 1))}</ul> :
          <p className="sideGroupEmpty">{pinnedCount ? "会话已显示在「置顶」" : "还没有对话"}</p>)}
      </div>
    </li>;
  }
  const hasPins = model && ((view.group !== "flat" && model.pinnedProjects.length) || model.pinnedChats.length);
  const any = model && (model.pinnedChats.length || model.unpinned.length || (view.group !== "flat" && (model.pinnedProjects.length || model.regularProjects.length || model.personalGroup)));
  return <nav className="history dshHistory" aria-label="对话记录" ref={nav} tabIndex={-1}>
    {!model ? <p className="sideGroupEmpty">正在读取项目和对话…</p> : <>
      {!!hasPins && <section className="sideSection" aria-labelledby="sidebar-pins"><h2 id="sidebar-pins"><Pin size={12} />置顶</h2>
        <ul>{model.pinnedChats.map(c => chatRow(c, true))}{view.group !== "flat" && model.pinnedProjects.map(g => projectGroup(g))}</ul></section>}
      {view.group === "flat" ? <ul aria-label="全部会话">{model.unpinned.map(c => chatRow(c))}</ul> : <>
        {(model.regularProjects.length > 0 || (!term && !projects.length)) && <section className="sideSection" aria-labelledby="sidebar-projects">
          <h2 id="sidebar-projects">项目</h2>{model.regularProjects.length ? <ul>{model.regularProjects.map(g => projectGroup(g))}</ul> : <p className="sideGroupEmpty">还没有项目文件夹</p>}
        </section>}
        {model.personalGroup && <ul className="sidePersonal">{projectGroup(model.personalGroup)}</ul>}
      </>}
      {term && !any && <div className="emptyhist"><History size={19} /><b>{searching ? "正在搜索本机记录…" : "没有匹配的对话或项目"}</b></div>}
      {!term && view.group === "flat" && !model.pinnedChats.length && !model.unpinned.length && <p className="sideGroupEmpty">没有符合筛选的会话</p>}
    </>}
  </nav>;
}
