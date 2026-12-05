import React, { useLayoutEffect, useMemo, useRef } from "react";
import {
  ChevronDown,
  ChevronRight,
  Folder,
  FolderOpen,
  History,
  MessageSquare,
  PenLine,
  Pin,
  PinOff,
} from "lucide-react";

export const sidebarKey = (kind, id) => `${kind}:${id || ""}`;
const personal = { id: null, name: "普通对话" };
const contains = (value, query) => value.toLocaleLowerCase().includes(query);

function PinAction({ project, title, pinned, pending, actionKey, onClick }) {
  const label = `${pinned ? "取消置顶" : "置顶"}${project ? "项目" : "对话"}：${title}`;
  const Icon = pinned ? PinOff : Pin;
  return (
    <button
      type="button"
      className={"sideAction sidePin" + (pinned ? " isPinned" : "")}
      data-sidebar-pin={actionKey}
      aria-label={label}
      aria-disabled={pending || undefined}
      title={label}
      onClick={onClick}
    >
      <Icon size={14} aria-hidden="true" />
    </button>
  );
}

export function WorkspaceSidebar({
  projects, chats, state, pending, query, openId, activeProject, runningId,
  posting, onChange, onSelect, onNew,
}) {
  const nav = useRef(null);
  const restoreFocus = useRef(new Map());
  const term = query.trim().toLocaleLowerCase();
  const model = useMemo(() => {
    const names = new Map(projects.map(p => [p.id, p.name]));
    const byProject = new Map();
    const pinnedCounts = new Map();
    const pinnedChats = [];
    for (const chat of chats) {
      const key = chat.project || null;
      if (state?.chats[chat.id] != null) {
        pinnedCounts.set(key, (pinnedCounts.get(key) || 0) + 1);
        if (!term || contains(chat.title, term) || contains(names.get(key) || personal.name, term)) {
          pinnedChats.push(chat);
        }
      } else {
        if (!byProject.has(key)) byProject.set(key, []);
        byProject.get(key).push(chat);
      }
    }
    const pinnedProjects = [], regularProjects = [];
    let personalGroup;
    for (const project of [...projects, personal]) {
      const saved = project.id ? state?.projects[project.id] : { collapsed: state?.personalCollapsed };
      const all = byProject.get(project.id) || [];
      const nameMatch = contains(project.name, term);
      const rows = nameMatch ? all : all.filter(chat => contains(chat.title, term));
      if (term && !nameMatch && !rows.length) continue;
      const group = { project, rows, saved, pinnedCount: pinnedCounts.get(project.id) || 0 };
      if (project.id == null) personalGroup = group;
      else (saved?.pinnedAt != null ? pinnedProjects : regularProjects).push(group);
    }
    pinnedChats.sort((a, b) => state.chats[b.id] - state.chats[a.id]);
    pinnedProjects.sort((a, b) => b.saved.pinnedAt - a.saved.pinnedAt);
    return { names, pinnedChats, pinnedProjects, regularProjects, personalGroup };
  }, [projects, chats, state, term]);

  useLayoutEffect(() => {
    for (const [key, { from, kind, id, pin, parent }] of restoreFocus.current) {
      const isPinned = (kind === "chats" ? state?.chats[id] : state?.projects[id]?.pinnedAt) != null;
      if (isPinned !== pin) continue;
      restoreFocus.current.delete(key);
      if (from.isConnected || document.activeElement !== document.body || !nav.current) continue;
      const targets = [...nav.current.querySelectorAll("[data-sidebar-pin], [data-sidebar-group]")];
      const replacement = targets.find(el => el.dataset.sidebarPin === key)
        || targets.find(el => el.dataset.sidebarGroup === (parent || "personal"));
      (replacement || nav.current).focus();
    }
  }, [state]);

  async function togglePin(e, kind, id, pin, parent = null) {
    const key = sidebarKey(kind, id);
    if (pending.has(key) || restoreFocus.current.has(key)) return;
    // A row that moves to another section loses its DOM focus. Restore it after
    // React commits the new layout, but never steal focus from another control.
    const from = e.currentTarget;
    if (from === document.activeElement) restoreFocus.current.set(key, { from, kind, id, pin, parent });
    if (!(await onChange(kind, id, { pinned: pin }))) restoreFocus.current.delete(key);
  }

  function chatRow(chat, pinned = false) {
    const folder = model.names.get(chat.project) || personal.name;
    const actionKey = sidebarKey("chats", chat.id);
    return (
      <li key={chat.id} className={"sideRow sideChat" + (chat.id === openId ? " sideSelected" : "")}>
        <button
          className="chatSelect"
          type="button"
          title={pinned ? `${chat.title} · ${folder}` : chat.title}
          aria-label={chat.title}
          aria-current={chat.id === openId ? "true" : undefined}
          disabled={posting}
          onClick={() => onSelect(chat)}
        >
          <MessageSquare size={13} aria-hidden="true" />
          <span className="sideLabel">
            <span>{chat.title}</span>
            {pinned && <small>{folder}</small>}
          </span>
          {runningId === chat.id && <i className="liveDot" aria-label="正在生成" />}
        </button>
        <PinAction
          title={chat.title} pinned={pinned} actionKey={actionKey}
          pending={pending.has(actionKey)}
          onClick={e => togglePin(e, "chats", chat.id, !pinned, chat.project)}
        />
      </li>
    );
  }

  function projectGroup({ project, rows, saved, pinnedCount }) {
    const id = project.id || "personal";
    const kind = project.id ? "projects" : "personal";
    const key = sidebarKey(kind, project.id);
    const saving = pending.has(key);
    const searchExpanded = Boolean(term && rows.length);
    const expanded = searchExpanded || !saved?.collapsed;
    const Icon = project.id ? (expanded ? FolderOpen : Folder) : MessageSquare;
    const Arrow = expanded ? ChevronDown : ChevronRight;
    return (
      <li key={id} className="sideGroup">
        <div className={"sideRow sideGroupHeader" + (project.id === activeProject ? " sideProjectActive" : "")}>
          <button
            className="projectFold"
            type="button"
            data-sidebar-group={id}
            title={searchExpanded ? "搜索时临时展开匹配的会话" : `${expanded ? "折叠" : "展开"} · ${project.path || project.name}`}
            aria-expanded={expanded}
            aria-controls={`side-children-${id}`}
            aria-disabled={searchExpanded || saving || undefined}
            onClick={() => { if (!searchExpanded) onChange(kind, project.id, { collapsed: expanded }); }}
          >
            <Arrow size={13} aria-hidden="true" />
            <Icon size={15} aria-hidden="true" />
            <span className="sideLabel">{project.name}</span>
          </button>
          {project.id && (
            <PinAction
              project title={project.name} pinned={saved?.pinnedAt != null} pending={saving} actionKey={key}
              onClick={e => togglePin(e, kind, project.id, saved?.pinnedAt == null, project.id)}
            />
          )}
          <button
            type="button" className="sideAction sideNew" disabled={posting}
            title={`在「${project.name}」中新建对话`}
            aria-label={`在「${project.name}」中新建对话`}
            onClick={() => onNew(project.id)}
          >
            <PenLine size={14} aria-hidden="true" />
          </button>
        </div>
        <div id={`side-children-${id}`} hidden={!expanded}>
          {expanded && (rows.length ? (
            <ul className="sideChildren">{rows.map(chat => chatRow(chat))}</ul>
          ) : (
            <p className="sideGroupEmpty">{pinnedCount ? "会话已显示在「置顶」" : "还没有对话"}</p>
          ))}
        </div>
      </li>
    );
  }

  const { pinnedProjects, pinnedChats, regularProjects, personalGroup } = model;
  const hasPins = pinnedProjects.length > 0 || pinnedChats.length > 0;
  return (
    <nav className="history" aria-label="对话记录" ref={nav} tabIndex={-1}>
      {!state ? <p className="sideGroupEmpty">正在读取项目和对话…</p> : (
        <>
          {hasPins && (
            <section className="sideSection" aria-labelledby="sidebar-pins">
              <h2 id="sidebar-pins"><Pin size={12} aria-hidden="true" />置顶</h2>
              <ul>{pinnedChats.map(chat => chatRow(chat, true))}{pinnedProjects.map(projectGroup)}</ul>
            </section>
          )}
          {(regularProjects.length > 0 || (!term && !projects.length)) && (
            <section className="sideSection" aria-labelledby="sidebar-projects">
              <h2 id="sidebar-projects">项目</h2>
              {regularProjects.length ? <ul>{regularProjects.map(projectGroup)}</ul> :
                <p className="sideGroupEmpty">还没有项目文件夹</p>}
            </section>
          )}
          {personalGroup && <ul className="sidePersonal">{projectGroup(personalGroup)}</ul>}
          {term && !hasPins && !regularProjects.length && !personalGroup && (
            <div className="emptyhist"><History size={19} /><b>没有匹配的对话或项目</b></div>
          )}
        </>
      )}
    </nav>
  );
}
