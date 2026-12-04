import React, { useState } from "react";
import { Link2 } from "lucide-react";
import { defaultUrlTransform } from "react-markdown";

const id = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const pattern = `inkharbor://chat/(${id})/message/(${id})`;
const exact = new RegExp(`^${pattern}$`);
const scan = new RegExp(`(?<![A-Za-z0-9_./:@%+?#=&-])${pattern}(?![A-Za-z0-9_/:@%+?#=&-]|\\.[A-Za-z0-9])`, "g");
export const uriFor = (cid, mid) => `inkharbor://chat/${cid}/message/${mid}`;
export function parseRef(uri) {
  const m = typeof uri === "string" && exact.exec(uri);
  return m && m[0] === uri ? { cid: m[1], mid: m[2] } : null;
}
export function refParts(text) {
  const result = []; let pos = 0;
  for (const match of text.matchAll(scan)) {
    if (match.index > pos) result.push({ text: text.slice(pos, match.index) });
    result.push({ uri: match[0], cid: match[1], mid: match[2] });
    pos = match.index + match[0].length;
  }
  if (pos < text.length) result.push({ text: text.slice(pos) });
  return result;
}
export const draftRefs = (text) => [...new Map(refParts(text).filter(p => p.uri).map(p => [p.uri, p])).values()];
export const refUrlTransform = (url, key) => key === "href" && parseRef(url) ? url : defaultUrlTransform(url);
// Transform only Markdown prose. Code, existing anchors, images and raw HTML remain inert.
export function remarkMessageRefs() {
  const skip = new Set(["link", "linkReference", "image", "imageReference", "code", "inlineCode", "html", "definition"]);
  function walk(node) {
    if (!node.children || skip.has(node.type)) return;
    node.children = node.children.flatMap(child => {
      if (child.type !== "text" || !child.value.includes("inkharbor://")) { walk(child); return [child]; }
      return refParts(child.value).map(p => p.uri ? { type: "link", url: p.uri, children: [{ type: "text", value: p.uri }] } : { type: "text", value: p.text });
    });
  }
  return walk;
}
export function RefButton({ uri, title, open, children }) {
  return <button className="messageRef" type="button" title={`在墨港内定位原消息 · ${title || "本机对话"}`} onClick={() => open(uri)}><Link2 size={14} aria-hidden="true"/>{children || title || "查看引用的消息"}</button>;
}
export function QuotePreview({ source, routeName, canAdd, accept, close }) {
  const length = Array.from(source.text).length;
  const [selection, setSelection] = useState(null);
  const [start, end] = selection || [0, length];
  const valid = end > start && end - start <= 6000;
  return <>
    <p className="desc"><b>{source.title}</b> · {source.role === "user" ? "你的消息" : "Claude 的回答"}</p>
    <label className="fieldlabel">引用原文（可选中其中一段）
      <textarea className="quoteText" readOnly value={source.text} onSelect={e => {
        const el = e.currentTarget, a = el.selectionStart, b = el.selectionEnd;
        const count = s => Array.from(s).length;
        setSelection(a < b ? [count(el.value.slice(0, a)), count(el.value.slice(0, b))] : null);
      }}/>
    </label>
    <p className="quoteCount" aria-live="polite">{selection ? "已选" : "全文"} {end-start} 字{!valid ? " · 请选择不超过 6,000 字的一段" : ""}</p>
    <p className="desc">点击「发送」后，只有上面{selection ? "选中的文字" : "这段原文"}会随提问发给「<b>{routeName || "未连接"}</b>」。相邻消息、附件和项目文件不会随引用附上。</p>
    <div className="modalactions"><button className="quiet" onClick={close}>取消</button><button className="primary" disabled={!canAdd || !valid} onClick={() => accept(start, end)}>附到本轮草稿</button></div>
  </>;
}
