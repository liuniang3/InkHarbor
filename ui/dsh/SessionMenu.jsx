/** Captured Session/Workspace menus: adapted from dsh context-menus.tsx. MIT. */
import React, { useLayoutEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { Archive, ArchiveRestore, Check, Copy, Download, FolderOpen, GitFork, Link2, Mail, MailOpen, Pin, PinOff, RefreshCw, SquarePen, Trash2 } from "lucide-react";
export function sessionMenu(chat, actions, { pinned, canFork, fromHeader = false }) {
  return [
    [pinned ? "取消置顶" : "置顶会话", pinned ? PinOff : Pin, () => actions.pin(chat, !pinned)],
    ["重命名", SquarePen, () => actions.rename(chat)],
    [chat.unread ? "标记为已读" : "标记为未读", chat.unread ? MailOpen : Mail, () => actions.read(chat, !chat.unread)],
    ["分叉会话", GitFork, () => actions.fork(chat), !canFork, "需要原生 Claude Code 已完成的回合"],
    ["复制会话 ID", Copy, () => actions.identity(chat)],
    ["复制会话链接", Link2, () => actions.copy(chat.id)],
    ...(chat.project ? [["在资源管理器中打开", FolderOpen, () => actions.show(chat.project)]] : []),
    null,
    chat.archived ? ["恢复会话", ArchiveRestore, () => actions.archive(chat, false)] : ["归档会话", Archive, () => actions.archive(chat, true)],
    ...(fromHeader ? [["导出 Markdown", Download, () => actions.export(chat)], null, ["删除本机记录", Trash2, () => actions.remove(chat), false, null, true]] : []),
  ];
}
export function projectMenu(project, actions, pinned) {
  return [
    ["重命名", SquarePen, () => actions.rename(project)],
    ["刷新原生 CLI 会话", RefreshCw, () => actions.refresh(project)],
    ["在资源管理器中显示", FolderOpen, () => actions.show(project.id)],
    [pinned ? "取消置顶项目" : "置顶项目", pinned ? PinOff : Pin, () => actions.pin(project, !pinned)],
    null, ["移除项目", Trash2, () => actions.remove(project), false, null, true],
  ];
}
export function viewMenu(value, set) {
  const row = (label, key, option) => [label, value[key] === option ? Check : null, () => set(key, option), false, null, false, value[key] === option];
  return [
    { heading: "分组方式" }, row("按项目分组", "group", "workspace"), row("项目树", "group", "tree"), row("单一列表", "group", "flat"), null,
    { heading: "排序方式" }, row("手动排序", "order", "manual"), row("最近更新", "order", "updated"), null,
    { heading: "筛选会话" }, row("隐藏已归档", "archive", "hide"), row("全部会话（含已归档）", "archive", "all"), row("仅归档", "archive", "only"),
  ];
}
export function captureMenu(e, target, kind, label, items) {
  e.preventDefault(); e.stopPropagation();
  const trigger = e.currentTarget;
  const point = e.type === "contextmenu" && (e.clientX || e.clientY) ? { x: e.clientX, y: e.clientY } : null;
  return { kind, target, trigger, point, label, items };
}
export function PopupMenu({ menu, close }) {
  const el = useRef(null);
  useLayoutEffect(() => {
    if (!menu || !el.current) return;
    const card = el.current, trigger = menu.trigger, rect = trigger.getBoundingClientRect();
    const fit = Math.min(innerWidth - card.offsetWidth - 8, menu.point?.x ?? rect.left);
    card.style.left = `${Math.max(8, fit)}px`;
    const y = menu.point?.y ?? rect.bottom + 4;
    card.style.top = `${Math.max(8, y + card.offsetHeight > innerHeight - 8 ? (menu.point ? innerHeight - card.offsetHeight - 8 : rect.top - card.offsetHeight - 4) : y)}px`;
    card.querySelector("button:not(:disabled)")?.focus({ preventScroll: true });
    const away = e => { if (!card.contains(e.target) && !trigger.contains(e.target)) close(false); };
    const resized = () => close(false);
    window.addEventListener("pointerdown", away, true);
    window.addEventListener("resize", resized);
    return () => { window.removeEventListener("pointerdown", away, true); window.removeEventListener("resize", resized); };
  }, [menu, close]);
  if (!menu) return null;
  return createPortal(<div className="dshPopup" role="menu" aria-label={menu.label} ref={el} onContextMenu={e => e.preventDefault()} onKeyDown={e => {
    if (e.key === "Escape" || e.key === "Tab") { if (e.key === "Escape") e.preventDefault(); e.stopPropagation(); close(true); return; }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
    e.preventDefault(); const buttons = [...el.current.querySelectorAll("button:not(:disabled)")];
    const current = buttons.indexOf(document.activeElement);
    const i = e.key === "Home" ? 0 : e.key === "End" ? buttons.length - 1 : (current + (e.key === "ArrowUp" ? -1 : 1) + buttons.length) % buttons.length;
    buttons[i]?.focus();
  }}>
    {menu.items.map((item, i) => {
      if (!item) return <div key={i} role="separator" />;
      if (item.heading) return <div key={i} className="dshMenuHeading">{item.heading}</div>;
      const [label, Icon, action, disabled, hint, danger, marked] = item;
      return <button type="button" key={i} role={marked === undefined ? "menuitem" : "menuitemradio"} aria-checked={marked} disabled={disabled} title={disabled ? hint : undefined} className={danger ? "danger" : ""}
        onClick={() => { close(true); action(); }}>
        <span>{Icon && <Icon size={15} />}</span>{label}
      </button>;
    })}
  </div>, document.body);
}
