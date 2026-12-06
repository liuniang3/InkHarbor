import React, { useEffect, useRef, useState } from "react";
import css from "./SlashMenu.module.css";

const listId = "composer-slash-list";
const optionId = index => `${listId}-${index}`;
const shortcut = (name, description, values) => ({ name, description, values, kind: "local" });
const commandShape = /^\/([a-z0-9_:-]+)(?=$|\s)/i;
const commandPrefix = /^\/([a-z0-9_:-]*)$/i;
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

export function useSlashMenu({ text, draftKey, enabled, input, nativeCommands, nativeReady, models, efforts, onChange, notify,
                               skillRows, skillStatus, skillNote, refreshSkills }) {
  const [focused, focus] = useState(false);
  const [dismissed, dismiss] = useState(null);
  const [active, select] = useState(null);
  const [composing, setComposing] = useState(false);
  const [skillsOnly, setSkillsOnly] = useState(false);
  const ime = useRef(false);
  const commands = [
    ...nativeCommands.map(c => ({ ...c, kind: "native", acceptsArgs: c.name === "compact",
      blocked: !c.available ? "需更新 Claude Code CLI" : !nativeReady ? "先完成一次 Claude Code 回复" : "" })),
    shortcut("new", "在当前项目开始新对话，保留已有历史"),
    shortcut("model", "设置本草稿的模型", models),
    shortcut("effort", "设置本草稿的思考深度", efforts),
    shortcut("help", "打开斜杠命令列表"),
    shortcut("skills", "查看 Claude Code 的本机 Skills"),
    shortcut("reload-skills", "重新发现已安装和当前项目的 Skills"),
    ...(skillRows || []).map(row => ({ ...row, kind: "skill", acceptsArgs: true,
      hint: row.argument ? `参数：${row.argument} · 由 Claude Code 原生加载 Skill。可换行输入。` : "由 Claude Code 原生加载 Skill；可在名称后空格或换行输入参数。" })),
  ];
  const intent = readCommand(text, commands);
  const prefix = commandPrefix.exec(text);
  let rows = null;
  if (prefix || (intent?.name === "" && text.trimEnd() === "/")) {
    const term = (prefix?.[1] || "").toLowerCase();
    rows = commands.filter(c => c.name.startsWith(term) && (!skillsOnly || c.kind === "skill")).map(c => ({
      label: `/${c.name}`, detail: c.description, kind: c.kind, blocked: c.blocked,
      value: `/${c.name}${c.values || c.acceptsArgs ? " " : ""}`, reveal: !!c.values,
      source: c.source,
      argument: c.kind === "skill" ? c.argument || "[参数]" : c.acceptsArgs ? "[保留重点]" : c.values ? "[选项]" : "",
    }));
  } else if (intent?.entry?.values && !intent.multiline && /^[a-z0-9-]*$/i.test(intent.args)) {
    rows = Object.entries(intent.entry.values).filter(([key]) => key.startsWith(intent.args.toLowerCase())).map(([key, name]) => ({
      label: key, detail: name, kind: "local", value: `/${intent.name} ${key}`,
    }));
  }
  const open = enabled && focused && !composing && dismissed !== text && rows !== null;
  const index = Math.min(active ?? 0, (rows?.length || 0) - 1);
  useEffect(() => {
    dismiss(null); select(null); ime.current = false; setComposing(false); setSkillsOnly(false);
  }, [draftKey]);
  useEffect(() => {
    if (open && index >= 0) document.getElementById(optionId(index))?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [open, index]);

  function change(value) {
    if (!value.startsWith("/")) setSkillsOnly(false);
    select(null); dismiss(null); onChange(value);
  }
  function fill(value, reveal = false) {
    select(null); dismiss(reveal ? null : value); onChange(value);
    input.current?.focus({ preventScroll: true });
    input.current?.setSelectionRange(value.length, value.length);
  }
  function choose(row) {
    if (row.blocked) { notify(row.blocked + "。"); return; }
    fill(row.value, row.reveal);
  }
  function show() {
    if (text.trim() && (rows === null || intent?.multiline)) {
      notify("命令菜单不会替换有内容的草稿。当前草稿未改动。");
      input.current?.focus({ preventScroll: true });
      return;
    }
    setSkillsOnly(false); fill(text.trim() ? text : "/", true);
  }
  function showSkills() { setSkillsOnly(true); fill("/", true); }
  function showAll() { setSkillsOnly(false); fill("/", true); }
  function filterSkills(only) { setSkillsOnly(only); select(null); }
  function keyDown(e) {
    // IME uses Enter, arrows and Escape to choose candidates, not to send.
    if (ime.current || e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229) return true;
    if (!open) return false;
    if (e.key === "Escape") {
      e.preventDefault(); e.stopPropagation(); dismiss(text); return true;
    }
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || !rows.length) return false;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      select((index + (e.key === "ArrowUp" ? -1 : 1) + rows.length) % rows.length);
      return true;
    }
    // Completion never sends a turn. When an exact command/argument was typed
    // without menu navigation, Enter acts like the normal send button.
    const exact = !!intent?.entry && (prefix !== null || !intent.args ||
      Object.hasOwn(intent.entry.values || {}, intent.args.toLowerCase()));
    if ((e.key === "Tab" && !rows[index].blocked) || (e.key === "Enter" && (active !== null || !exact))) {
      e.preventDefault(); choose(rows[index]); return true;
    }
    return false;
  }

  return {
    intent, open, listId, fill, show, showSkills, showAll, change, keyDown,
    textarea: {
      onFocus: () => focus(true),
      onBlur: () => { focus(false); select(null); },
      onCompositionStart: () => { ime.current = true; setComposing(true); },
      onCompositionEnd: () => { ime.current = false; setComposing(false); },
      "aria-controls": open ? listId : undefined,
      "aria-activedescendant": open && index >= 0 ? optionId(index) : undefined,
    },
    menu: open ? <div className={css.menu}>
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
          onMouseDown={e => e.preventDefault()} onMouseMove={() => select(i)} onClick={() => choose(row)}>
          <div className={css.rowHead}><code>{row.label}</code>{row.argument && <small>{row.argument}</small>}
            <span className={css.kind}>{row.kind === "native" ? "Claude Code" : row.kind === "skill" ? ({personal:"个人 Skill", project:"项目 Skill", managed:"托管 Skill", bundled:"内置 Skill"}[row.source] || "Skill") : "工作台"}</span></div>
          <span className={css.description}>{row.detail}{row.blocked && ` · ${row.blocked}`}</span>
        </li>)}
      </ul>
      {!rows.length && <div className={css.empty}>{skillsOnly && !text.slice(1).trim() ? "当前没有已加载的 Skills；可点击刷新。" : "无匹配项；按字面发送时，在 / 前加空格。"}</div>}
      <div className={css.keys}>↑ ↓ 选择 · Tab 补全 · Esc 关闭</div>
    </div> : null,
  };
}
