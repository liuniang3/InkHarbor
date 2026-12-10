import React, { useEffect, useState } from "react";
import { MessageImages } from "./ImagePreview.jsx";

const fields = {
  command: "命令", description: "说明", file_path: "文件", notebook_path: "笔记本", path: "目录",
  pattern: "模式", glob: "文件模式", url: "URL", query: "查询", subagent_type: "子代理",
  run_in_background: "后台运行", task_id: "任务编号", block: "等待任务", offset: "起点", limit: "上限",
  attempt: "次数", max_attempts: "最多次数", retry_delay_ms: "等待 (ms)", error_status: "错误码", status_code: "状态码",
};
const todo = { pending: "待办", in_progress: "进行中", completed: "已完成" };
const seconds = ms => `${(Math.max(0, ms) / 1000).toFixed(1)} 秒`;

function Rows({ rows, byParent, seen, chat }) {
  return <ol>{rows.filter(row => !seen.has(row.id)).map(row => {
    const next = new Set([...seen, row.id]);
    const children = byParent.get(row.id);
    return <li key={row.id} data-kind={row.kind}>
      <div className="activityHeading"><time>+{seconds(row.atMs)}</time><b>{row.label}</b>{row.status && <small>{row.status}</small>}</div>
      {row.input && <dl>{Object.entries(row.input).map(([key, value]) => <React.Fragment key={key}>
        <dt>{fields[key] ?? key}</dt><dd>{typeof value === "boolean" ? (value ? "是" : "否") : String(value)}</dd>
      </React.Fragment>)}</dl>}
      {row.todos?.length > 0 && <ul>{row.todos.map((entry, i) => <li key={i}>{todo[entry.status]}：{entry.text}</li>)}</ul>}
      {row.todosOmitted > 0 && <small>另有 {row.todosOmitted} 项未显示</small>}
      {row.preview && (row.kind === "thinking" ? <details><summary>查看思考片段</summary><pre>{row.preview}</pre></details> : <pre>{row.preview}</pre>)}
      {row.output && <pre aria-label="工具输出预览">{row.output}</pre>}
      <MessageImages chat={chat} images={row.images}/>
      {children?.length > 0 && seen.size < 12 && <Rows rows={children} byParent={byParent} seen={next} chat={chat} />}
    </li>;
  })}</ol>;
}

export function Activity({ value, running, awaitingApproval, chat }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(t);
  }, [running]);
  if (!value || !running && !value.events?.length) return null;
  const rows = value.events ?? [];
  const known = new Set(rows.map(row => row.id));
  const byParent = new Map();
  const roots = [];
  for (const row of rows) {
    if (!known.has(row.parent)) roots.push(row);
    else {
      const siblings = byParent.get(row.parent) ?? [];
      siblings.push(row);
      byParent.set(row.parent, siblings);
    }
  }
  const current = rows.find(row => row.id === value.current);
  const step = awaitingApproval ? "等待工具审批"
    : value.phase === "background" ? `后台任务运行中 · ${value.backgroundTasks} 项`
    : value.phase === "finishing" ? "等待 Claude Code 退出"
    : current?.label || "等待 CLI 事件";
  return <details className="turnActivity" key={running ? "live" : "settled"} open={running || undefined}>
    <summary>CLI 活动{running ? ` · ${step}` : ` · ${rows.length} 条事件`}{Number.isFinite(value.startedAt) && ` · ${seconds(running ? now - value.startedAt : value.elapsedMs ?? 0)}`}</summary>
    {value.truncated && <p>较早活动或较长输出已截断。</p>}
    <Rows rows={roots} byParent={byParent} seen={new Set()} chat={chat} />
  </details>;
}
