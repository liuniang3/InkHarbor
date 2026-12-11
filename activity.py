"""Small, redacted projection of Claude Code's event stream for the turn timeline."""

import hashlib
import json
import time
from collections import OrderedDict

from diagnostics import clean, rate_limited

MAX_ROWS = 100
MAX_BYTES = 36_000
ARGS = {
    'Bash': ('command', 'description'), 'PowerShell': ('command', 'description'),
    'Read': ('file_path', 'offset', 'limit'), 'Edit': ('file_path',), 'Write': ('file_path',),
    'MultiEdit': ('file_path',), 'NotebookEdit': ('notebook_path',),
    'Grep': ('pattern', 'path', 'glob'), 'Glob': ('pattern', 'path'),
    'WebFetch': ('url',), 'WebSearch': ('query',), 'Agent': ('description', 'subagent_type', 'run_in_background'),
    'Task': ('description', 'subagent_type', 'run_in_background'), 'TaskOutput': ('task_id', 'block'),
    'TaskStop': ('task_id',), 'Skill': ('skill',), 'LS': ('path',),
}


def obj(value):
    return value if isinstance(value, dict) else {}


def seq(value):
    return value if isinstance(value, list) else []


def ident(value):
    return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:24] if isinstance(value, str) and value else ''


def text_content(content):
    if isinstance(content, str):
        return clean(content, 650)
    return clean('\n'.join(b['text'] for b in seq(content)[:12]
                           if isinstance(b, dict) and b.get('type') == 'text' and isinstance(b.get('text'), str)), 650)


def question_receipt(arguments):
    """Keep only redacted questions and answers, not raw native tool JSON."""
    args = obj(arguments)
    answers = obj(args.get("answers"))
    rows = []
    for q in seq(args.get("questions")):
        q = obj(q)
        text = q.get("question")
        if not isinstance(text, str) or not (question := clean(text, 1400)):
            continue
        row = {"question": question}
        if header := clean(q.get("header"), 160):
            row["header"] = header
        if answer := clean(answers.get(text), 1900):
            row["answer"] = answer
        rows.append(row)
    return rows


class Activity:
    def __init__(self, capture_images=None):
        self.capture_images = capture_images
        self.started = time.monotonic()
        self.started_at = int(time.time() * 1000)
        self.rows = OrderedDict()
        self.question_history = {}
        self.stream = OrderedDict()
        # Do not tie process lifetime to the bounded UI projection.
        self.tasks = set()
        self.counter = 0
        self.partial = False
        self.finished = None
        self.current = ''

    def add(self, key, kind, label, parent='', status=None, detail=None):
        if not key:
            self.counter += 1
            key = f'event:{self.counter}'
        row = self.rows.get(key)
        if row is None:
            if len(self.rows) >= MAX_ROWS:
                self.rows.popitem(last=False)
                self.partial = True
            row = {'id': key, 'kind': kind, 'label': label, 'atMs': int((time.monotonic() - self.started) * 1000)}
            if parent and parent != key:
                row['parent'] = parent
        row = {**row, **({'status': status} if status else {}), **(detail or {})}
        self.rows[key] = row
        if row.get('questionState'):
            self.question_history[key] = {k: row[k] for k in ('id', 'questions', 'questionState')}
        self.current = key
        return key

    def tool(self, block, parent):
        tid = ident(block.get('id'))
        name = clean(block.get('name'), 100)
        if not tid or not name:
            return
        args = obj(block.get('input'))
        preview = {}
        for k in ARGS.get(name, ()):
            v = args.get(k)
            if isinstance(v, str):
                preview[k] = clean(v, 460)
            elif type(v) in (int, bool):
                preview[k] = v
        extra = {'input': preview} if preview else {}
        if name == 'AskUserQuestion' and (questions := question_receipt(args)):
            # Do not overwrite a receipt if the tool block is replayed.
            old = self.rows.get('tool:' + tid, {})
            extra['questions'] = old.get('questions') or questions
        if name == 'TodoWrite' and isinstance(args.get('todos'), list):
            extra['todos'] = [{'text': clean(t.get('content'), 160), 'status': t.get('status')}
                for t in args['todos'][:15] if isinstance(t, dict)
                and t.get('status') in ('pending', 'in_progress', 'completed')]
            extra['todosOmitted'] = max(0, len(args['todos']) - 15)
        return self.add('tool:' + tid, 'agent' if name in ('Agent', 'Task') else 'tool', name, parent, detail=extra)

    def thinking(self, key, parent, value=None):
        preview = clean(value, 320)
        self.add(key, 'thinking', '思考', parent, detail={'preview': preview} if preview else None)

    def feed(self, item):
        typ, sub = item.get('type'), item.get('subtype')
        parent_id = ident(item.get('parent_tool_use_id'))
        parent = 'tool:' + parent_id if parent_id else ''
        msg = obj(item.get('message'))
        if typ == 'stream_event':
            event = obj(item.get('event'))
            tag = event.get('type')
            if tag == 'message_start':
                if len(self.stream) >= MAX_ROWS:
                    self.stream.popitem(last=False)
                self.stream[parent] = ident(obj(event.get('message')).get('id'))
            mid = self.stream.get(parent)
            idx = event.get('index')
            if not mid or type(idx) is not int:
                return
            think = f'think:{parent}:{mid}:{idx}'
            if tag == 'content_block_start':
                block = obj(event.get('content_block'))
                if block.get('type') in ('thinking', 'redacted_thinking'):
                    self.thinking(think, parent, block.get('thinking'))
                elif block.get('type') in ('tool_use', 'server_tool_use'):
                    self.tool(block, parent)
            # Never store individual thinking deltas: a credential split across
            # frames cannot be safely redacted until the assembled block arrives.
        elif typ == 'assistant' and not item.get('error'):
            mid = ident(msg.get('id'))
            for i, b in enumerate(seq(msg.get('content'))):
                b = obj(b)
                if b.get('type') in ('tool_use', 'server_tool_use'):
                    self.tool(b, parent)
                elif mid and b.get('type') in ('thinking', 'redacted_thinking'):
                    self.thinking(f'think:{parent}:{mid}:{i}', parent, b.get('thinking'))
            if parent and (preview := text_content(msg.get('content'))):
                self.add(None, 'progress', '子代理消息', parent, detail={'preview': preview})
            if parent and not item.get('error') and (body := text_content(msg.get('content'))):
                self.add(None, 'agent_reply', '子代理回复', parent, detail={'preview': body})
        elif typ == 'user':
            for b in seq(msg.get('content')):
                b = obj(b)
                if b.get('type') == 'tool_result' and (tid := ident(b.get('tool_use_id'))):
                    key = 'tool:' + tid
                    row = self.rows.get(key, {})
                    body = b.get('content')
                    result = item.get('tool_use_result')
                    questions = question_receipt(result) if row.get('label') in (None, 'AskUserQuestion') else []
                    if not any('answer' in q for q in questions):
                        questions = row.get('questions', [])
                    if questions:
                        state = 'answered' if any('answer' in q for q in questions) else 'skipped' if b.get('is_error') else None
                        if state:
                            self.add(key, 'tool', 'AskUserQuestion', parent,
                                     '已回答' if state == 'answered' else '已跳过',
                                     {'questions': questions, 'questionState': state, 'output': ''})
                            continue
                    images = self.capture_images(body) if self.capture_images else []
                    self.add(key, row.get('kind', 'tool'), row.get('label', '工具结果'), parent,
                             '失败' if b.get('is_error') else '成功',
                             {'output': text_content(body), **({'images': images} if images else {})})
        elif typ == 'assistant' and item.get('error'):
            value = clean(str(item['error']) + '\n' + text_content(msg.get('content')), 800)
            self.add(None, 'error', '上游限流' if rate_limited(value) else 'API 错误', parent, '失败', {'preview': value})
        elif typ == 'result' and (item.get('is_error') or sub != 'success'):
            value = clean(str(item.get('errors') or item.get('result') or sub or ''), 800)
            self.add(None, 'error', 'CLI 返回错误', parent, '失败', {'preview': value})
        elif typ == 'system':
            if sub == 'api_retry':
                info = {k: item[k] for k in ('attempt', 'max_attempts', 'retry_delay_ms', 'error_status', 'status_code') if type(item.get(k)) is int}
                self.add(None, 'system', 'CLI 报告 API 重试', parent, detail={'input': info, 'preview': clean(item.get('error'), 460)})
            elif sub == 'compact_boundary':
                info = obj(item.get('compact_metadata'))
                self.add(None, 'system', '上下文压缩', parent, detail={'preview': clean(info.get('trigger'), 40)})
            elif sub in ('hook_started', 'hook_progress', 'hook_response', 'hook_completed'):
                status = {'hook_started': '开始', 'hook_progress': '进行中'}.get(sub, clean(item.get('outcome'), 32) or '结束')
                self.add(None, 'system', 'Hook · ' + (clean(item.get('hook_name'), 100) or 'CLI'), parent, status,
                         {'preview': clean(item.get('output') or item.get('stderr') or item.get('stdout'), 650)})
            elif sub == 'background_tasks_changed' and isinstance(item.get('tasks'), list):
                self.tasks = {tid for task in item['tasks'] if (tid := ident(obj(task).get('task_id')))}
            elif sub in ('task_started', 'task_progress', 'task_notification'):
                tid = ident(item.get('task_id'))
                if not tid:
                    return
                if sub == 'task_notification':
                    self.tasks.discard(tid)
                else:
                    self.tasks.add(tid)
                tool_id = ident(item.get('tool_use_id'))
                group = 'tool:' + tool_id if tool_id else parent
                # Keep the task as a nested node; progress/notification often omit tool_use_id.
                key = 'task:' + tid
                label = clean(item.get('description'), 140) or self.rows.get(key, {}).get('label') or '后台任务'
                status = {'task_started': '开始', 'task_progress': '进行中'}.get(sub)
                status = status or {'completed': '已完成', 'failed': '失败', 'stopped': '已停止'}.get(item.get('status'), '结束')
                self.add(key, 'task', label, group, status,
                         {'preview': clean(item.get('summary') or item.get('description') or item.get('last_tool_name'), 460)})
                if group and not self.rows[key].get('parent') and group != key:
                    self.rows[key] = {**self.rows[key], 'parent': group}
                self.add(None, 'progress', '后台任务 · ' + status, key,
                         detail={'preview': clean(item.get('summary') or item.get('description'), 300)})
            elif sub in ('api_error', 'rate_limit', 'rate_limit_event'):
                self.add(None, 'error', '限流/API 事件', parent,
                         detail={'preview': clean(item.get('message') or item.get('error'), 650)})
        elif typ == 'rate_limit_event':
            info = obj(item.get('rate_limit_info'))
            self.add(None, 'system', '上游用量/限流状态', parent, detail={'preview': clean(info.get('status') or info.get('rateLimitType'), 120)})
        elif typ in ('control_request', 'control_cancel_request'):
            req = obj(item.get('request'))
            rid = ident(item.get('request_id'))
            if rid and (req.get('subtype') == 'can_use_tool' or typ == 'control_cancel_request'):
                tool_id = ident(req.get('tool_use_id'))
                self.add('approval:' + rid, 'permission', '权限请求 · ' + clean(req.get('tool_name'), 100),
                         'tool:' + tool_id if tool_id else '', '已撤销' if typ == 'control_cancel_request' else '等待处理')
        elif typ in ('tool_progress', 'tool_use_summary'):
            tid = ident(item.get('tool_use_id'))
            self.add('progress:' + tid if tid else None, 'progress', '工具进度', 'tool:' + tid if tid else parent,
                     detail={'preview': clean(item.get('summary') or item.get('tool_name'), 300)})

    def finish(self, stopped=False):
        for key, row in self.rows.items():
            if row['kind'] == 'task' and row.get('status') in ('开始', '进行中'):
                self.rows[key] = {**row, 'status': '用户停止 · 未收到任务终态' if stopped else '本轮已结束 · 未收到任务终态'}
        self.tasks.clear()
        self.finished = int((time.monotonic() - self.started) * 1000)

    def snapshot(self):
        budget, events = MAX_BYTES, []
        for row in reversed(self.rows.values()):
            budget -= len(json.dumps(row, ensure_ascii=False).encode('utf-8')) + 2
            if budget < 0:
                break
            events.append(row)
        return {'events': events[::-1], 'current': self.current, 'startedAt': self.started_at,
                'backgroundTasks': len(self.tasks),
                'elapsedMs': self.finished, 'truncated': self.partial or len(events) < len(self.rows),
                **({'questionHistory': list(self.question_history.values())} if self.question_history else {})}
