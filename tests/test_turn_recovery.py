import json
import pathlib
import sys
import threading
import time

import psutil
import pytest

from engine import cli_args
from service import Desk, Job
from store import Store


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'cfg'))
    monkeypatch.setenv('PYTHONUTF8', '1')
    monkeypatch.setenv('PYTHONPATH', str(pathlib.Path(__file__).resolve().parents[1]))
    return tmp_path


def fake_turn(root, text, cid=None, store=None):
    desk = Desk.__new__(Desk)
    desk.lock = threading.RLock()
    desk.store = store or Store(root / 'history.sqlite3')
    cid = cid or desk.store.create()
    mid, sid, resumed = desk.store.begin(cid, text, [], 'default')
    job = Job(cid, mid, 'plan')
    job.model_selection = 'default'
    job.native = sid
    chat = desk.store.chat(cid)
    fork = (chat['fork_native'], chat['fork_anchor']) if chat['fork_native'] else None
    args = cli_args([sys.executable, str(pathlib.Path(__file__).with_name('offline_lab.py')), '--fake-cli'],
                    sid, resumed, 'default', access='plan', native_access='plan', fork=fork)
    threading.Thread(target=desk._run, args=(job, args, text, sid, root), daemon=True).start()
    return desk, job, sid, args


@pytest.mark.parametrize('trigger', ['ERROR_LINGER', 'SUCCESS_LINGER'])
def test_result_survives_background_child(root, trigger):
    desk, job, sid, _ = fake_turn(root, trigger)
    assert job.done.wait(7), job.snapshot()
    assert job.text == '已生成的正文' and job.meta['input'] == 123 and job.meta['output'] == 45
    assert job.meta['reportedTotals']['costUsd'] == .25
    assert desk.store.chat(job.chat)['native'] == sid
    assert desk.store.detail(job.chat)['messages'][-1]['text'] == job.text
    assert not psutil.pid_exists(int((root / 'fixture-child.pid').read_text()))
    if trigger == 'ERROR_LINGER':
        assert job.state == 'error' and '上游限流，请稍后手动重试' in job.note
        assert 'Request rejected (429)' in job.note and 'fixture stderr' in job.note
        assert '[已过滤]' in job.note and 'fixture-secret' not in job.note
    else:
        assert job.state == 'done'


@pytest.mark.parametrize('trigger, binds', [('STOP', True), ('NO_JOURNAL', False), ('BAD_INIT', False)])
def test_stop_requires_init_and_persisted_user_record(root, trigger, binds):
    desk, job, sid, _ = fake_turn(root, trigger)
    end = time.monotonic() + 5
    while not job.snapshot()['text'] and time.monotonic() < end:
        time.sleep(.02)
    assert job.snapshot()['text'] == '已生成的正文'
    job.stop('user')
    assert job.done.wait(5) and job.state == 'stopped' and job.text == '已生成的正文'
    assert desk.store.chat(job.chat)['native'] == (sid if binds else None)
    _, resumed, next_sid, args = fake_turn(root, 'CONTINUE', job.chat, desk.store)
    assert resumed.done.wait(5) and resumed.state == 'done'
    assert ('--resume' in args) == binds and (next_sid == sid) == binds


def test_idle_timer_resets_on_events_but_keeps_journal(root, monkeypatch):
    monkeypatch.setattr('service.IDLE_SECONDS', .48)
    _, live, _, _ = fake_turn(root, 'HEARTBEAT')
    assert live.done.wait(5) and live.state == 'done'
    desk, idle, sid, _ = fake_turn(root, 'IDLE')
    assert idle.done.wait(5) and idle.state == 'stopped'
    assert '没有输出事件' in idle.note and desk.store.chat(idle.chat)['native'] == sid


def test_activity_projection_is_bounded_nested_and_redacted(root):
    desk, job, _, _ = fake_turn(root, 'ACTIVITY')
    assert job.done.wait(5) and job.state == 'done'
    row = desk.store.detail(job.chat)['messages'][-1]
    assert row['text'] == '已生成的正文'
    activity = row['meta']['activity']; events = activity['events']
    agent = next(e for e in events if e['kind'] == 'agent')
    bash = next(e for e in events if e['label'] == 'Bash')
    assert bash['parent'] == agent['id'] and bash['status'] == '失败' and bash['output'].endswith('…')
    assert next(e for e in events if e['kind'] == 'task')['status'] == '已完成'
    assert any(e.get('todos') and e['todos'][0]['text'] == '写合成夹具' for e in events)
    assert any(e['kind'] == 'thinking' and '进行比较' in e['preview'] for e in events)
    assert any(e.get('input', {}).get('error_status') == 503 for e in events)
    serialized = json.dumps(activity, ensure_ascii=False)
    assert 'fixture-secret' not in serialized and len(serialized.encode('utf8')) < 38_000
    from activity import Activity
    capped = Activity()
    for i in range(200):
        capped.add(None, 'tool', str(i), detail={'preview': '测' * 640})
    assert capped.snapshot()['truncated'] and len(capped.snapshot()['events']) < 100


def test_verified_stop_binds_branch_not_source(root):
    store = Store(root / 'branch.sqlite3')
    source = store.create()
    assistant, source_native, _ = store.begin(source, 'source', [], 'default')
    import uuid
    anchor = str(uuid.uuid4())
    store.save(source, assistant, 'branch point', 'done', '', source_native, anchor)
    branch = store.fork(source, assistant)
    desk, job, branch_native, args = fake_turn(root, 'STOP', branch, store)
    assert '--fork-session' in args and source_native in args and branch_native != source_native
    end = time.monotonic() + 5
    while not job.snapshot()['text'] and time.monotonic() < end:
        time.sleep(.02)
    assert job.snapshot()['text']
    job.stop('user')
    assert job.done.wait(5) and job.state == 'stopped'
    assert store.chat(branch)['native'] == branch_native and not store.chat(branch)['fork_native']
    assert store.chat(source)['native'] == source_native
    _, resumed, sid, args = fake_turn(root, 'CONTINUE', branch, store)
    assert resumed.done.wait(5) and resumed.state == 'done'
    assert '--resume' in args and '--fork-session' not in args and sid == branch_native
