import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import css from "./SlashMenu.module.css";
import { createPortal } from "react-dom";

const listId = "composer-slash-list";
const optionId = index => `${listId}-${index}`;
const shortcut = (name, description, values) => ({ name, description, values, kind: "local" });
const commandShape = /^\/([a-z0-9_:-]+)(?=$|\s)/i;
const commandPrefix = /(?:^|\s)\/([a-z0-9_:-]*)$/i;
const lineBreak = /[\r\n\u2028\u2029]/;

function readCommand(text, commands) {
  const raw = text.trimEnd();
  const line = raw.replace(/^[ \t\r\n\u00a0\u3000]+/, "");
  const indented = line !== raw;
  if (line === "/" || /^\/\s/.test(line)) return indented ? null : { name: "" };
  const match = commandShape.exec(line);
  if (!match) return null;
  const name = match[1].toLowerCase();
  const entry = commands.find(c => c.name === name);
  // For indented Skills, including ones whose catalogue is still loading, the
  // composer asks for intent. Keep the legacy literal escape for other commands.
  if (indented && (entry?.kind === "native" || entry?.kind === "local")) return null;
  return { name, args: line.slice(match[0].length).trim(), multiline: lineBreak.test(line), entry, indented };
}

// Completion is a caret operation, separate from interpreting a whole draft
// as a command. The right-hand text is never part of the replacement range.
function completionAt(text, caret, intent) {
  if (!caret || caret.start !== caret.end) return null;
  const end = caret.end;
  const token = commandPrefix.exec(text.slice(0, end));
  if (token) {
    return { start: end - token[1].length - 1, end, term: token[1].toLowerCase(), kind: "command" };
  }
  if (end !== text.length) return null;
  if (intent?.name === "" && text.trimEnd() === "/") {
    return { start: 0, end, term: "", kind: "command" };
  }
  if (intent?.entry?.values && !intent.multiline && /^[a-z0-9-]*$/i.test(intent.args)) {
    return { start: 0, end, term: intent.args.toLowerCase(), kind: "value" };
  }
  return null;
}

export function useSlashMenu({ text, draftKey, enabled, input, nativeCommands, models, efforts, onChange, notify, nativeOnly, terminal,
                               skillRows, skillStatus, skillNote, refreshSkills }) {
  const [focused, focus] = useState(false);
  const [dismissed, dismiss] = useState(null);
  const [active, select] = useState(null);
  const [composing, setComposing] = useState(false);
  const [selection, setSelection] = useState(null);
  const [skillsAt, setSkillsAt] = useState(null);
  const menuNode = useRef(null);
  const pendingCaret = useRef(null);
  const ime = useRef(false);
  const commands = [
    ...nativeCommands.map(c => ({ ...c, kind: "native", acceptsArgs: c.name === "compact",
      blocked: "" })),
    ...(terminal ? ["model", "effort", "clear", "resume", "tasks", "help", "skills", "reload-plugins"].filter(name => !nativeCommands.some(c => c.name === name))
      .map(name => ({ name, kind: "native", description: "由原生终端处理" })) : []),
    ...(!nativeOnly ? [shortcut("new", "在当前项目开始新对话，保留已有历史"),
    shortcut("model", "设置本草稿的模型", models),
    shortcut("effort", "设置本草稿的思考深度", efforts),
    shortcut("help", "打开斜杠命令列表"),
    shortcut("skills", "查看 Claude Code 的本机 Skills"),
    shortcut("reload-skills", "重新发现已安装和当前项目的 Skills")] : []),
    shortcut("codex", "打开本会话的 Codex 协作侧栏"),
    ...(skillRows || []).map(row => ({ ...row, kind: "skill", acceptsArgs: true,
      hint: row.argument ? `参数：${row.argument} · 由 Claude Code 原生加载 Skill。可换行输入。` : "由 Claude Code 原生加载 Skill；可在名称后空格或换行输入参数。" })),
  ];
  const intent = readCommand(text, commands);
  const caret = selection?.key === draftKey && selection.value === text ? selection : null;
  const place = completionAt(text, caret, intent);
  const skillsOnly = skillsAt?.key === draftKey && skillsAt.start === place?.start;
  const inline = !!place && place.start > 0;
  let rows = null;
  if (place?.kind === "command") {
    rows = commands.filter(c => c.name.startsWith(place.term) && (!skillsOnly || c.kind === "skill")).map(c => ({
      label: `/${c.name}`, detail: c.description, kind: c.kind, blocked: c.blocked,
      value: `/${c.name}${c.values || c.acceptsArgs ? " " : ""}`, reveal: !!c.values,
      source: c.source,
      argument: c.kind === "skill" ? c.argument || "[参数]" : c.acceptsArgs ? "[保留重点]" : c.values ? "[选项]" : "",
    }));
  } else if (place?.kind === "value") {
    rows = Object.entries(intent.entry.values).filter(([key]) => key.startsWith(place.term)).map(([key, name]) => ({
      label: key, detail: name, kind: "local", value: `/${intent.name} ${key}`,
    }));
  }
  const remember = useCallback(el => {
    if (!el) return;
    const { selectionStart: start, selectionEnd: end, value } = el;
    setSelection(prev => prev?.key === draftKey && prev.value === value && prev.start === start && prev.end === end
      ? prev : { key: draftKey, value, start, end });
  }, [draftKey]);
  const samePlace = entry => entry?.key === draftKey && entry.text === text && entry.start === place?.start;
  const open = enabled && focused && !composing && rows !== null && !samePlace(dismissed);
  const manualIndex = samePlace(active) && active.end === place?.end ? active.index : null;
  const index = Math.min(manualIndex ?? 0, (rows?.length || 0) - 1);
  useEffect(() => {
    dismiss(null); select(null); ime.current = false; setComposing(false); setSkillsAt(null);
  }, [draftKey]);
  useEffect(() => {
    // React's onSelect does not catch every caret-only update in Chromium.
    // Listen to both native targets, scoped to the focused composer.
    const el = input.current;
    if (!focused || !el) return;
    const doc = el.ownerDocument;
    const sync = () => { if (doc.activeElement === el) remember(el); };
    el.addEventListener("select", sync);
    el.addEventListener("selectionchange", sync);
    doc.addEventListener("selectionchange", sync);
    sync();
    return () => {
      el.removeEventListener("select", sync);
      el.removeEventListener("selectionchange", sync);
      doc.removeEventListener("selectionchange", sync);
    };
  }, [focused, input, remember]);
  useLayoutEffect(() => {
    // React updates the controlled value on commit. Setting selection before
    // that update can clamp it to the previous, shorter draft.
    const pending = pendingCaret.current;
    if (!pending) return;
    pendingCaret.current = null;
    if (pending.key === draftKey && pending.value === text) {
      input.current?.setSelectionRange(pending.start, pending.end);
    }
  }, [draftKey, input, text]);
  useLayoutEffect(() => {
    if (!open) return;
    const card = menuNode.current, anchor = input.current?.closest(".composewrap");
    if (!card || !anchor) return;
    const placeMenu = () => {
      const r = anchor.getBoundingClientRect();
      const w = Math.min(400, Math.max(0, Math.min(innerWidth - 16, r.width)));
      card.style.width = `${w}px`;
      card.style.left = `${Math.max(8, Math.min(r.left, innerWidth - w - 8))}px`;
      const above = Math.max(0, r.top - 12);
      if (above >= 126) {
        card.style.maxHeight = `${above}px`;
        card.style.bottom = `${innerHeight - r.top + 4}px`;
      } else {
        // A tall draft on a short/zoomed window can leave no room above it.
        // Float inside the viewport while keeping the editor focused.
        card.style.maxHeight = `${Math.min(250, Math.max(85, innerHeight * .64), innerHeight - 16)}px`;
        card.style.bottom = "auto";
        card.style.top = "8px";
        return;
      }
      card.style.top = "auto";
    };
    const observer = new ResizeObserver(placeMenu);
    observer.observe(anchor);
    window.addEventListener("resize", placeMenu);
    placeMenu();
    return () => { observer.disconnect(); window.removeEventListener("resize", placeMenu); };
  }, [open, input]);
  useEffect(() => {
    if (open && index >= 0) document.getElementById(optionId(index))?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [open, index]);

  function change(el) {
    pendingCaret.current = null;
    select(null); dismiss(null); remember(el);
    if (skillsAt?.key === draftKey && el.value[skillsAt.start] !== "/") setSkillsAt(null);
    onChange(el.value);
  }
  function fill(value, reveal = false, cursor = value.length, start = 0) {
    const target = { key: draftKey, value, start: cursor, end: cursor };
    const el = input.current;
    if (el && el.maxLength >= 0 && value.length > el.maxLength) {
      notify("补全后将超出输入长度限制，当前草稿未改动。"); return;
    }
    el?.focus({ preventScroll: true });
    if (el?.value === value) el.setSelectionRange(cursor, cursor);
    else pendingCaret.current = target;
    setSelection(target);
    select(null); dismiss(reveal ? null : { key: draftKey, text: value, start }); onChange(value);
  }
  function highlight(index) {
    select({ key: draftKey, text, start: place.start, end: place.end, index });
  }
  function choose(row) {
    if (row.blocked) { notify(row.blocked + "。"); return; }
    const before = text.slice(0, place.start), after = text.slice(place.end);
    let replacement = row.value;
    if (/^\s/.test(after)) replacement = replacement.trimEnd();
    else if (after && !replacement.endsWith(" ")) replacement += " ";
    fill(before + replacement + after, row.reveal && !before && !after, before.length + replacement.length, place.start);
  }
  function show() {
    const el = input.current;
    const at = el ? { start: el.selectionStart, end: el.selectionEnd } : caret;
    if (!text.trim()) {
      const pos = at?.start ?? text.length;
      setSkillsAt(null); fill(text.slice(0, pos) + "/" + text.slice(pos), true, pos + 1, pos);
      return;
    }
    if (!completionAt(text, at, intent)) {
      notify("可在草稿开头、空格或换行后输入 /，当前草稿未改动。");
    } else {
      setSkillsAt(null); dismiss(null); select(null);
    }
    el?.focus({ preventScroll: true }); remember(el);
  }
  function showSkills() { setSkillsAt({ key: draftKey, start: 0 }); fill("/", true); }
  function showAll() { setSkillsAt(null); fill("/", true); }
  function filterSkills(only) { setSkillsAt(only ? { key: draftKey, start: place.start } : null); select(null); }
  function keyDown(e) {
    // IME uses Enter, arrows and Escape to choose candidates, not to send.
    if (ime.current || e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229) return true;
    if (!open) return false;
    if (e.key === "Escape") {
      e.preventDefault(); e.stopPropagation(); dismiss({ key: draftKey, text, start: place.start }); return true;
    }
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || !rows.length) return false;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      highlight((index + (e.key === "ArrowUp" ? -1 : 1) + rows.length) % rows.length);
      return true;
    }
    // Completion never sends a turn. When an exact command/argument was typed
    // without menu navigation, Enter acts like the normal send button.
    const exact = !!intent?.entry && !inline && place.end === text.length &&
      (place.kind === "command" || !intent.args || Object.hasOwn(intent.entry.values || {}, intent.args.toLowerCase()));
    if ((e.key === "Tab" && !rows[index].blocked) || (e.key === "Enter" && (manualIndex !== null || !exact))) {
      e.preventDefault(); choose(rows[index]); return true;
    }
    return false;
  }

  return {
    intent, open, listId, fill, show, showSkills, showAll, change, keyDown,
    textarea: {
      onFocus: e => { focus(true); remember(e.currentTarget); },
      onBlur: () => { focus(false); select(null); },
      onSelect: e => { remember(e.currentTarget); },
      onCompositionStart: () => { ime.current = true; setComposing(true); },
      onCompositionEnd: e => { ime.current = false; setComposing(false); remember(e.currentTarget); },
      "aria-controls": open ? listId : undefined,
      "aria-activedescendant": open && index >= 0 ? optionId(index) : undefined,
    },
    menu: open ? createPortal(<div className={css.menu} ref={menuNode}>
      <div className={css.title}><div className={css.filters} aria-label="命令分类">
        <button type="button" aria-label="全部斜杠命令" aria-pressed={!skillsOnly} onMouseDown={e => e.preventDefault()} onClick={() => filterSkills(false)}>全部</button>
        <button type="button" aria-label="仅显示 Skills" aria-pressed={skillsOnly} onMouseDown={e => e.preventDefault()} onClick={() => filterSkills(true)}>Skills {skillRows?.length || 0}</button>
      </div><button type="button" disabled={skillStatus === "loading" || skillStatus === "unavailable"}
          onMouseDown={e => e.preventDefault()} onClick={refreshSkills} className={css.refresh}>刷新 Skills</button></div>
      {skillStatus === "loading" && <div className={css.catalogNote} role="status">正在读取 Claude Code Skills…</div>}
      {skillNote && <p className={css.catalogNote}>{skillNote}</p>}
      <ul className={css.list} id={listId} role="listbox" aria-label="斜杠命令">
        {rows.map((row, i) => <li key={row.value} id={optionId(i)} role="option"
          aria-selected={i === index} aria-disabled={!!row.blocked || undefined} className={css.option}
          onMouseDown={e => e.preventDefault()} onMouseMove={() => highlight(i)} onClick={() => choose(row)}>
          <div className={css.rowHead}><code>{row.label}</code>{row.argument && <small>{row.argument}</small>}
            <span className={css.kind}>{row.kind === "native" ? "Claude Code" : row.kind === "skill" ? ({personal:"个人 Skill", project:"项目 Skill", managed:"托管 Skill", plugin:"插件 Skill", bundled:"内置 Skill"}[row.source] || "Skill") : "工作台"}</span></div>
          <span className={css.description}>{row.detail}{row.blocked && ` · ${row.blocked}`}</span>
        </li>)}
      </ul>
      {!rows.length && <div className={css.empty}>{skillsOnly && !place.term ? "当前没有已加载的 Skills；可点击刷新。" : inline ? "无匹配项；按 Esc 关闭，不改动草稿。" : "无匹配项；按字面发送时，在 / 前加空格。"}</div>}
      <div className={css.keys}>↑ ↓ 选择 · Tab 补全 · Esc 关闭{inline && " · 仅补全，不会执行"}</div>
    </div>, document.body) : null,
  };
}
