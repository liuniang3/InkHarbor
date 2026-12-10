import React, { useLayoutEffect, useRef, useState } from "react";
import { ArrowUp, Brain, ChevronDown, ClipboardPaste, Cpu, LoaderCircle, MoreHorizontal, Paperclip, ShieldCheck, Square, X } from "lucide-react";

function shortModel(model, label) {
  const concrete = label.replace(/^跟随 CLI · /, "").replace(/^claude-/i, "");
  const version = /^(?:opus|sonnet|haiku|fable)(?:-\d+){0,2}/i.exec(concrete)?.[0];
  return concrete === "型号未报告" ? "跟随 CLI" : concrete.length <= 15 ? concrete : version || (model === "default" ? "跟随 CLI" : "自定义模型");
}

function Choice({ label, title, value, full, short, icon: Icon, tone, select, children, disabled }) {
  return <label className={`composerChoice${tone ? " " + tone : ""}`} title={title || `${label}：${full}`}>
    <span className="choiceCaption">{label}</span>
    <span className="choiceFace" aria-hidden="true"><Icon size={16}/>
      <span className="choiceFull">{full}</span><span className="choiceShort">{short}</span><ChevronDown className="choiceChevron" size={13}/>
    </span>
    <select aria-label={label} value={value} disabled={disabled} onChange={e => select(e.target.value)}>{children}</select>
  </label>;
}

// Resize the controls based on their actual row, not the monitor / outer window.
// The same native selects are used inline or in the overflow sheet, never both.
export function ComposerTools({ model, modelNames, modelTitle, efforts, effort, access, accessNames, accessChoices, legacyAccess,
  accessTitle, edit, fileInput, files, reading, add, paste, pasteAvailable, restoring, posting,
  sending, send, showStop, stopping, stop, sendLabel, sendName, terminalReady, firstFullAccess }) {
  const row = useRef(null), trigger = useRef(null), panel = useRef(null);
  const [width, setWidth] = useState(null), [open, setOpen] = useState(false);
  useLayoutEffect(() => {
    const element = row.current;
    const measure = () => setWidth(element.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const layout = width === null ? "icons" : width >= (showStop ? 720 : 650) ? "full" : width >= 515 ? "short" : width >= 345 ? "icons" : "more";
  useLayoutEffect(() => {
    if (open && layout === "more") panel.current?.showModal();
    else if (open) setOpen(false);
  }, [layout, open]);
  function close() {
    panel.current?.close();
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  }
  const chosenModel = modelNames[model] || model;
  const compactModel = shortModel(model, chosenModel);
  const modeName = accessNames(access);
  const compactAccess = modeName.length <= 8 ? modeName : "原生权限";
  const fileName = reading ? "读取材料中…" : "添加材料";
  const fileDisabled = restoring || posting || reading;
  const pasteButton = place => pasteAvailable && <button className="composerTool pasteFiles" type="button" aria-label="粘贴剪贴板中的文件"
    title="粘贴从文件资源管理器复制的本机文件" disabled={fileDisabled} onClick={() => { if (place === "sheet") close(); paste(); }}>
    <ClipboardPaste size={16}/>{place === "sheet" && <span>粘贴剪贴板中的文件</span>}</button>;
  const controls = <>
    <Choice label="模型" title={modelTitle || chosenModel} value={model} full={chosenModel.length > 31 ? compactModel : chosenModel}
      short={compactModel} icon={Cpu} disabled={restoring} select={v => edit("model", v)}>
      {Object.entries(modelNames).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
    </Choice>
    <Choice label="思考深度" title="思考深度；使用原生 Claude Code 设置。" value={effort} full={`思考 ${efforts[effort] || effort}`}
      short={efforts[effort] || effort} icon={Brain} disabled={restoring} select={v => edit("effort", v)}>
      {Object.entries(efforts).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
    </Choice>
    <Choice label="工具权限" title={`${modeName} · ${access}。${accessTitle}`} value={access}
      full={access === "bypassPermissions" ? "完全访问" : `${compactAccess} · ${access.length < 13 ? access : "原生"}`}
      short={compactAccess} icon={ShieldCheck} tone={access === "bypassPermissions" ? "fullAccessPick" : ""}
      disabled={restoring} select={v => { if (firstFullAccess && v === "bypassPermissions" && open) close(); edit("access", v); }}>
      {accessChoices.map(k => <option key={k} value={k}>{accessNames(k)} · {k}</option>)}
      {!!legacyAccess.length && <optgroup label="当前 CLI 未列出">{legacyAccess.map(k => <option key={k} value={k}>{accessNames(k)} · {k}</option>)}</optgroup>}
    </Choice>
  </>;
  return <div className="composetools" ref={row} data-layout={layout}>
    <input type="file" multiple hidden ref={fileInput} onChange={e => files(e.target.files)} aria-label="选择图片或文件"/>
    <div className="toolsleft">
      <button className="composerTool attach" type="button" aria-label={fileName} title={add.title} onClick={add.click} disabled={fileDisabled}>
        <Paperclip size={16}/><span className="attachLabel">{fileName}</span>
      </button>
      {layout === "more" ? <button className="composerTool composerMore" type="button" ref={trigger} onClick={() => setOpen(true)}
        aria-haspopup="dialog" aria-expanded={open} aria-label="更多输入选项" title="更多输入选项"><MoreHorizontal size={19}/><span>更多</span></button> : <>{pasteButton()}{controls}</>}
    </div>
    <div className="composerSendActions">
      {showStop && <button type="button" className="send stop" disabled={stopping} aria-label={stopping ? "停止中" : "停止"}
        title={stopping ? "停止中" : "停止"} onClick={stop}><Square size={14} fill="currentColor"/><span>{stopping ? "停止中" : "停止"}</span></button>}
      <button type="button" className="send" disabled={sending} onClick={send} data-terminal-ready={terminalReady} title={sendLabel} aria-label={sendName}>
        {posting ? <LoaderCircle className="spin" size={16}/> : <ArrowUp size={18}/>}<span>{sendLabel}</span>
      </button>
    </div>
    {open && layout === "more" && <dialog ref={panel} className="composerOptions" aria-label="更多输入选项"
      onCancel={e => { e.preventDefault(); close(); }} onClick={e => { if (e.target === e.currentTarget) close(); }}>
      <div className="composerOptionsHead"><strong>输入选项</strong><button type="button" className="icon" aria-label="关闭输入选项" onClick={close}><X size={18}/></button></div>
      <div className="composerOptionsBody">{controls}{pasteButton("sheet")}</div>
    </dialog>}
  </div>;
}
