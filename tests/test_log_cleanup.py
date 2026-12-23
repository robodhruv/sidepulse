import json
import os
import stat
from datetime import datetime, timedelta, timezone

import pytest

from sidepulse import log_cleanup
from sidepulse.log_cleanup import clean_logs
from sidepulse.settings import AgentMonitorSettings, load_settings, save_settings


def entry(hours, name, field='logged_at'):
    return json.dumps({field: (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%SZ'), 'n': name}) + '\n'


def names(path):
    return [json.loads(line)['n'] for line in path.read_text().splitlines()]


@pytest.mark.parametrize('name, field', [('claude.jsonl', 'logged_at'), ('codex.jsonl', 'logged_at'),
                                         ('event-status.jsonl', 'audited_at'), ('status-history.jsonl', 'recorded_at')])
def test_entries_older_than_the_limit_are_deleted(tmp_path, name, field):
    path = tmp_path / name
    path.write_text(entry(50, 'a', field) + 'broken\n{"n": "undated"}\n{"logged_at": 5}\n' + entry(25, 'b', field) + entry(23, 'c', field) + entry(0, 'd', field))
    clean_logs(1, directory=tmp_path)
    assert names(path) == ['c', 'd']
    clean_logs(0, directory=tmp_path)
    assert names(path) == ['c', 'd']


def test_all_old_entries_leave_an_empty_log_and_recent_logs_are_untouched(tmp_path):
    old, recent = tmp_path / 'claude.jsonl', tmp_path / 'codex.jsonl'
    old.write_text(entry(30, 'a'))
    recent.write_text(entry(2, 'b'))
    inode = recent.stat().st_ino
    clean_logs(1, directory=tmp_path)
    assert old.read_text() == ''
    assert recent.stat().st_ino == inode
    assert [path.name for path in sorted(tmp_path.iterdir())] == ['claude.jsonl', 'codex.jsonl']


def test_size_cap_keeps_whole_newest_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(log_cleanup, 'MAX_LOG_BYTES', 200)
    path = tmp_path / 'claude.jsonl'
    path.write_text(''.join(entry(1, n) for n in range(50)))
    clean_logs(0, directory=tmp_path)
    kept = names(path)
    assert path.stat().st_size <= 200 and kept == list(range(50 - len(kept), 50)) and kept


def test_other_files_and_links_are_never_changed(tmp_path):
    logs = tmp_path / 'logs'
    logs.mkdir()
    transcript = tmp_path / 'transcript.jsonl'
    transcript.write_text(entry(90, 'a'))
    other = logs / 'notes.jsonl'
    other.write_text(entry(90, 'a'))
    if os.name != 'nt':
        (logs / 'claude.jsonl').symlink_to(transcript)
    clean_logs(1, directory=logs)
    assert names(transcript) == names(other) == ['a']


@pytest.mark.skipif(os.name == 'nt', reason='POSIX permissions')
def test_logs_become_private(tmp_path):
    logs = tmp_path / 'logs'
    logs.mkdir(mode=0o755)
    clean_logs(1, directory=logs)
    assert stat.S_IMODE(logs.stat().st_mode) == 0o700


def test_setting_round_trips(tmp_path):
    path = tmp_path / 'settings.json'
    assert AgentMonitorSettings().log_retention_days == 1
    save_settings(AgentMonitorSettings(log_retention_days=3), path)
    assert load_settings(path).log_retention_days == 3
