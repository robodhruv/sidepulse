import json
import os
import stat
from datetime import datetime, timedelta, timezone

from sidepulse.program_adapter import hook_report
from sidepulse.program_presentation import ProgramMonitor
from sidepulse.program_status import RECENT_SESSION_LIMIT, ProgramState


def hook(event, session, **fields):
    return hook_report('claude', {'hook_event_name': event, 'session_id': session, 'cwd': '/tmp/project', **fields})


def ago(minutes):
    return int((datetime.now(timezone.utc) - timedelta(minutes=minutes)).timestamp() * 1000)


def test_restart_keeps_sessions_in_the_menu_but_not_on_the_lights(tmp_path):
    path = tmp_path / 'recent.json'
    state = ProgramState()
    state.submit(hook('UserPromptSubmit', 'one', prompt='Fix the parser'))
    state.save_recent(path)
    if os.name != 'nt':
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    restarted = ProgramState()
    restarted.load_recent(path)
    snapshot = ProgramMonitor(restarted).snapshot()
    assert snapshot.aggregate.mode.value == 'idle_ready'
    assert not snapshot.statuses and not snapshot.stale_statuses
    row, = snapshot.recent_statuses
    assert (row.session_id, row.mode.value, row.stale) == ('one', 'completed', True)
    assert 'Fix the parser' in row.display_name
    assert not restarted.pending_events('phone')

    restarted.submit(hook('PreToolUse', 'one', tool_name='Bash'))
    snapshot = ProgramMonitor(restarted).snapshot()
    assert [row.session_id for row in snapshot.statuses] == ['one']
    assert not snapshot.recent_statuses


def test_quiet_sessions_stay_listed_after_the_timeout():
    state = ProgramState()
    state.submit(hook('Stop', 'old'), observed_at=ago(300))
    snapshot = ProgramMonitor(state).snapshot()
    assert not snapshot.statuses and not snapshot.stale_statuses
    assert [row.session_id for row in snapshot.recent_statuses] == ['old']


def test_messages_are_not_saved_and_unchanged_state_is_not_rewritten(tmp_path):
    path = tmp_path / 'recent.json'
    state = ProgramState()
    report = hook('UserPromptSubmit', 'one')
    report['status']['msg'] = 'private message'
    state.submit(report)
    state.save_recent(path)
    assert 'private message' not in path.read_text()
    path.unlink()
    state.save_recent(path)
    assert not path.exists()


def test_cleared_sessions_are_forgotten_and_the_list_is_bounded():
    state = ProgramState()
    for number in range(RECENT_SESSION_LIMIT + 5):
        state.submit(hook('UserPromptSubmit', f's{number}'), observed_at=ago(100 - number))
    names = {row.session_id for row in state.recent_statuses()}
    assert names == {f's{number}' for number in range(5, RECENT_SESSION_LIMIT + 5)}
    state.submit({'v': 1, 'type': 'program_status', 'scope': hook('Stop', 's9')['scope'], 'status': {'state': 'clear'}})
    assert 's9' not in {row.session_id for row in state.recent_statuses()}


def test_damaged_files_are_ignored(tmp_path):
    path = tmp_path / 'recent.json'
    for content in ('', '{', '{}', '[1, null, {"v": 1}]', json.dumps([{'v': 1, 'type': 'program_status',
                    'publisher': 'someone-else', 'scope': 'x', 'seq': 1, 'updated_at': 1, 'status': {'state': 'done'}}])):
        path.write_text(content)
        state = ProgramState()
        state.load_recent(path)
        assert not state.recent_statuses()
