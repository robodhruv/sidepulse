"""Keep SidePulse's own diagnostic logs short, small and private."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .audit import STATUS_AUDIT_LOG_NAME, STATUS_HISTORY_LOG_NAME
from .providers import LOG_HOOK_PROVIDERS, default_state_dir

MAX_LOG_BYTES = 20 * 1024 * 1024
MAX_TEXT_LOG_BYTES = 1024 * 1024
TIME_FIELDS = ('logged_at', 'recorded_at', 'audited_at', 'timestamp')
# Only files SidePulse writes. Agents' own transcripts are never touched.
DATED_LOGS = (*(f'{provider}.jsonl' for provider in LOG_HOOK_PROVIDERS), STATUS_AUDIT_LOG_NAME, STATUS_HISTORY_LOG_NAME)
TEXT_LOGS = ('service.out.log', 'service.err.log', 'status-bar.out.log', 'status-bar.err.log')


def clean_logs(retention_days: float, *, directory: Path | None = None) -> None:
    """Delete entries older than the limit. Zero keeps them until the size cap."""
    directory = directory or default_state_dir()
    if not directory.is_dir():
        return
    if os.name != 'nt':
        # Logs hold prompts and commands, so other accounts must not read them.
        directory.chmod(0o700)
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days) if retention_days > 0 else None
    for name in DATED_LOGS:
        path = directory / name
        if path.is_file() and not path.is_symlink():
            _trim(path, cutoff)
    for name in TEXT_LOGS:
        path = directory / name
        if path.is_file() and not path.is_symlink() and path.stat().st_size > MAX_TEXT_LOG_BYTES:
            # launchd keeps these open for appending, so empty them in place.
            with path.open('r+b') as handle:
                handle.truncate(0)


def _trim(path: Path, cutoff: datetime | None) -> None:
    with path.open('rb') as source:
        size = os.fstat(source.fileno()).st_size
        if size > MAX_LOG_BYTES:
            source.seek(size - MAX_LOG_BYTES)
            source.readline()  # Skip the entry cut in half.
        start = source.tell()
        # Entries are appended in order: keep everything from the first recent one.
        while cutoff is not None and (line := source.readline()):
            written = _written_at(line)
            if written is not None and written >= cutoff:
                break
            start = source.tell()
        if start == 0:
            return
        source.seek(start)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as kept:
            try:
                shutil.copyfileobj(source, kept)
                kept.flush()
                # Include entries that arrived during the copy.
                shutil.copyfileobj(source, kept)
            except OSError:
                os.unlink(kept.name)
                raise
    try:
        os.replace(kept.name, path)
    except OSError:
        os.unlink(kept.name)
        raise


def _written_at(line: bytes) -> datetime | None:
    try:
        value = json.loads(line)
        written = next((value[field] for field in TIME_FIELDS if value.get(field)), None)
        written = datetime.fromisoformat(written.replace('Z', '+00:00'))
    except (ValueError, TypeError, AttributeError):
        return None
    return written if written.tzinfo else written.replace(tzinfo=timezone.utc)
