/**
 * Adapted from DeepSeek Harness ui-workspace/rows/Rows.tsx (MIT).
 * Row layout, hover action/resting seats, status rail and drag marks retain
 * the upstream component structure; the callbacks now target CC Frontstage.
 */
import React, { useEffect, useRef, useState } from "react";
import { Archive, ArchiveRestore, ChevronRight, Folder, FolderOpen, MessageSquare, MoreHorizontal, Pin, PinOff, SquarePen } from "lucide-react";
import css from "./Rows.module.css";
import detailsCss from "./PanelDetails.module.css";

const cx = (...parts) => parts.filter(Boolean).join(" ");
const absolute = stamp => stamp ? new Date(stamp).toLocaleString("zh-CN", { hour12: false }) : "—";
function relativeTime(stamp, now) {
  const minutes = Math.floor(Math.max(0, now - stamp) / 60000);
  if (!stamp) return "";
  return minutes < 1 ? "刚刚" : minutes < 60 ? `${minutes} 分钟` : minutes < 1440 ? `${Math.floor(minutes/60)} 小时` : `${Math.floor(minutes/1440)} 天`;
}
export function RowHoverCard({ anchor, content, muted, hover }) {
  const [card, setCard] = useState(null);
  const el = useRef(null), timer = useRef(0);
  function hide() { clearTimeout(timer.current); setCard(null); }
  function point(e) {
    if (e.pointerType === "touch" || muted) return;
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      const r = el.current?.getBoundingClientRect();
      if (!r) return;
      setCard({ left: Math.min(r.right + 8, Math.max(8, innerWidth - 300)), top: Math.max(8, Math.min(r.top, innerHeight - 156)) });
    }, hover.current ? 200 : 650);
  }
  useEffect(() => {
    if (muted) hide();
  }, [muted]);
  useEffect(() => {
    if (!card) return;
    const close = () => hide();
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => { window.removeEventListener("scroll", close, true); window.removeEventListener("resize", close); };
  }, [card]);
  useEffect(() => () => clearTimeout(timer.current), []);
  return <>{React.cloneElement(anchor, { ref: el, onPointerEnter: point, onPointerLeave: hide, onPointerDown: hide })}{card && !muted && <div className="dshHoverCard" style={card} role="tooltip" onPointerEnter={hide} ref={() => { hover.current = true; }}><div className={detailsCss.details}>{content}</div></div>}</>;
}
function PinnedIndicator() {
  return <span className={css.pinIndicator} role="img" aria-label="已置顶" title="已置顶"><Pin size={12} fill="currentColor" /></span>;
}
function PinAction({ project, title, pinned, onClick, dataKey }) {
  const label = `${pinned ? "取消置顶" : "置顶"}${project ? "项目" : "对话"}：${title}`;
  const Icon = pinned ? PinOff : Pin;
  return <button type="button" data-pin-key={dataKey} className={cx(css.iconButton, pinned && css.pinnedAction)} aria-label={label} title={label} onClick={onClick}><Icon size={14} /></button>;
}
function More({ open, label, onClick }) {
  return <button type="button" className={css.iconButton} aria-haspopup="menu" aria-expanded={open} aria-label={label} title={label} onClick={onClick}><MoreHorizontal size={16} /></button>;
}
export function WorkspaceRow({ project, active, expanded, blocked, group, pinned, pinKey, onFold, onNew, onMenu, onPin, menuOpen, drag, depth, posting, hover }) {
  const Icon = project.id ? (expanded ? FolderOpen : Folder) : MessageSquare;
  const toggle = e => { if (!blocked) onFold(e); };
  const ownRow = <div className={cx(css.projectRow, menuOpen && css.menuOpen, drag?.mark === "before" && css.dropBefore, drag?.mark === "after" && css.dropAfter, "dshProjectRow")} style={{ "--dsh-workspace-indent": `${Math.min(depth, 5)*12}px` }} {...drag?.handlers}>
    <button className="dshRowPress projectFold" type="button" data-sidebar-group={group} aria-expanded={expanded} aria-controls={`side-children-${group}`} aria-disabled={blocked || undefined} onClick={toggle} onContextMenu={onMenu}>
      <span className={cx(css.slot, css.folder, active && css.folderActive)}><Icon size={16} /></span>
      <span className={cx(css.slot, css.chevron)}><ChevronRight size={16} className={cx(css.arrow, expanded && css.arrowOpen)} /></span>
      <span className={css.projectText}><span className={css.title}>{project.name}</span></span>
    </button>
    <span className={cx(css.rowActions, "dshRowActions")}>
      {project.id && <><More open={menuOpen} label={`项目选项：${project.name}`} onClick={onMenu} /><PinAction project title={project.name} pinned={pinned} dataKey={pinKey} onClick={onPin} /></>}
      <button type="button" className={css.iconButton} disabled={posting} aria-label={`在「${project.name}」中新建对话`} title="新建对话" onClick={onNew}><SquarePen size={14} /></button>
    </span>
  </div>;
  return !project.id ? ownRow : <RowHoverCard anchor={ownRow} muted={menuOpen || !!drag?.mark} hover={hover} content={<>
    <div className={css.hoverTitle}>{project.name}</div><div className={css.hoverPath}>{project.path}</div>
  </>} />;
}
export function SessionRow({ chat, selected, posting, pinned, pinKey, onPin, onSelect, onMenu, onArchive, onRename, menuOpen, running, project, inFlat, depth, drag, now, snippet, hover }) {
  const status = running ? "正在生成" : chat.archived ? "已归档" : chat.unread ? "未读" : "";
  const ownRow = <div className={cx(css.sessionRow, "dshSessionRow", selected && css.selected, menuOpen && css.menuOpen, chat.archived && css.archived,
    drag?.mark === "before" && css.dropBefore, drag?.mark === "after" && css.dropAfter)}
    data-row-key={`session:${chat.id}`} data-unread={chat.unread ? "true" : undefined} data-archived={chat.archived ? "true" : undefined}
    style={{ "--dsh-workspace-indent": `${Math.min(depth, 6)*12}px` }} {...drag?.handlers}>
    <button className="dshRowPress" type="button" title={pinned ? `${chat.title} · ${project}` : chat.title} aria-label={chat.title} aria-current={selected ? "true" : undefined} disabled={posting}
      onClick={onSelect} onDoubleClick={onRename} onContextMenu={onMenu}>
      <span className={css.slot}>{running || chat.unread ? <i className={cx("dshStateDot", running && "running")} aria-label={status} /> : chat.archived ? <Archive size={13} aria-label="已归档" /> : <MessageSquare size={13} aria-hidden="true" />}</span>
      <span className={css.title}>{chat.title}</span>
      <span className={cx(css.rowResting, "dshRowResting")}>
        {inFlat && !snippet && <span className="dshProjectBadge">{project}</span>}
        {pinned && <PinnedIndicator />}<time className={cx(css.time, css.timestamp)} dateTime={chat.updated ? new Date(chat.updated).toISOString() : undefined}>{relativeTime(chat.updated, now)}</time>
      </span>
    </button>
    <span className={cx(css.rowActions, "dshRowActions")}>
      <More open={menuOpen} label={`会话选项：${chat.title}`} onClick={onMenu} />
      <span className={css.rowQuickActions}>
        <button type="button" className={css.iconButton} aria-label={`${chat.archived ? "恢复" : "归档"}会话：${chat.title}`} title={chat.archived ? "恢复会话" : "归档会话"} onClick={onArchive}>{chat.archived ? <ArchiveRestore size={14} /> : <Archive size={14} />}</button>
        {!chat.archived && <PinAction title={chat.title} pinned={pinned} dataKey={pinKey} onClick={onPin} />}
      </span>
    </span>
  </div>;
  return <><RowHoverCard anchor={ownRow} muted={menuOpen || !!drag?.mark} hover={hover} content={<>
    <div className={css.hoverTitle}>{chat.title}</div><div className={css.hoverPath}>{project}</div>
    {status && <div className={css.hoverStatus}>{status}</div>}
    <div className={css.hoverTime}>创建于 {absolute(chat.created)} · {relativeTime(chat.updated, now)}更新</div>
  </>} />{snippet && <p className={cx(css.searchResultMeta, "dshSearchSnippet")}><span className={css.searchResultSnippet}>{snippet}</span></p>}</>;
}
