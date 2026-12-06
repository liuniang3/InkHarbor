/** Verified local file links and context gestures for the DSH conversation surface. */
import React from "react";
import { FileText } from "lucide-react";

function normalized(link) {
  if (!link) return "";
  try { link = decodeURIComponent(link); } catch { return ""; }
  return link.replaceAll("\\", "/").replace(/^\.\//, "").replace(/^file:\/\/\//i, "").toLowerCase();
}

export function outputAt(outputs, href, workspace) {
  if (!href) return null;
  const sought = normalized(href);
  return sought && outputs.find(file => [file.relative, ...(file.links || []), ...(workspace ? [`${workspace}/${file.relative}`] : [])]
    .some(candidate => normalized(candidate) === sought));
}

export function FileAction({ file, children, open, context }) {
  return <button type="button" className={children ? "dshOutputLink" : "dshOutputCard"} aria-haspopup="menu"
    title={`${file.detected ? "本轮检测到新文件 · " : ""}${file.relative} · ${file.canOpen ? "点击打开，右键显示位置" : "右键显示位置"}`}
    onClick={e => file.canOpen ? open() : context(e)} onContextMenu={context} onKeyDown={e => {
      if (e.key === "ContextMenu" || e.key === "F10" && e.shiftKey) context(e);
    }}>
    <FileText aria-hidden="true" size={children ? 13 : 15} /><span>{children || file.name}</span>
  </button>;
}
