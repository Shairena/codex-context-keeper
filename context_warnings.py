"""Live counters and in-turn reminders for registered local chats."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import threading

from core import transcript_path, metadata, file_lease, now, protected_threads, read_json, thread_id, write_json
from native_driver import DesktopObserver


def load_warning_state(root):
    path = root / 'context-warnings.json'
    if not path.exists():
        return {'schema': 1, 'chats': {}}
    value = read_json(path)
    if value.get('schema') != 1 or not isinstance(value.get('chats'), dict):
        raise ValueError('Некорректное состояние предупреждений; автоматический сброс запрещён.')
    return value


def observation(tid, value):
    used, window = value.get('usedTokens'), value.get('contextWindow')
    available = (value.get('disposition') == 'observed' and value.get('threadId') == tid
        and bool(value.get('ownerId')) and type(used) is int and type(window) is int
        and 0 <= used <= window and window > 0)
    return {'thread_id': tid, 'available': available, 'observed_at': now(),
        'source': 'Codex Desktop owner snapshot', 'idle': value.get('idle') is True,
        'used_tokens': used if available else None, 'window_tokens': window if available else None,
        'remaining_tokens': window - used if available else None,
        'percent': round(used * 100 / window, 2) if available else None,
        'owner_id': value.get('ownerId'), 'context_key': value.get('contextKey'),
        'detail': value.get('detail', '') if not available else ''}


def recorded_usage(store, tid, expected_path=None):
    """Only a timestamped local reading. It never grants dispatch permission."""
    try:
        source = Path(metadata(store.home, tid)['source'])
        if expected_path:
            supplied = transcript_path(expected_path)
            if supplied is None or not supplied.samefile(source):
                return None
        if source.suffix == '.zst':
            return None
        with source.open('rb') as stream:
            first = stream.readline(2 * 1024 * 1024)
            if not first.endswith(b'\n'):
                return None
            header = json.loads(first)
            if header.get('type') != 'session_meta' or header['payload']['id'] != tid:
                return None
            start = stream.tell()
            end = stream.seek(0, 2)
            offset = max(start, end - 2 * 1024 * 1024)
            stream.seek(offset)
            tail = stream.read(end - offset)
        lines = tail.split(b'\n')[:-1]
        if offset != start:
            lines = lines[1:]
        for line in reversed(lines):
            if b'token_count' not in line and b'compacted' not in line:
                continue
            obj = json.loads(line)
            if obj.get('type') == 'compacted':
                break
            payload = obj.get('payload')
            if obj.get('type') != 'event_msg' or payload.get('type') != 'token_count':
                continue
            info = payload.get('info') or {}
            used = (info.get('last_token_usage') or {}).get('total_tokens')
            window = info.get('model_context_window')
            timestamp = obj.get('timestamp')
            if (type(used) is int and type(window) is int and 0 <= used <= window and window > 0
                    and isinstance(timestamp, str) and datetime.fromisoformat(timestamp).tzinfo is not None):
                return dict(used_tokens=used, window_tokens=window, remaining_tokens=window - used,
                            percent=round(used * 100 / window, 2), timestamp=timestamp)
            break
    except (OSError, ValueError, TypeError, AttributeError, KeyError, sqlite3.Error):
        return None


def read_counter(store, tid, driver):
    try:
        value = observation(tid, driver.observe(tid))
    except Exception as exc:
        value = observation(tid, {'detail': str(exc)})
    if not value['available']:
        recorded = recorded_usage(store, tid)
        if recorded:
            value['last_recorded'] = recorded
    return value


def observe_context(store, tid, driver=None):
    tid = thread_id(tid)
    if tid not in store.connected_chats() or tid in protected_threads(store.home):
        raise ValueError('Нужен зарегистрированный незащищённый чат.')
    return read_counter(store, tid, driver or DesktopObserver(home=store.home))


def counter_text(value):
    if not value or not value.get('available'):
        recorded = (value or {}).get('last_recorded')
        if recorded:
            return (f"Последняя запись Codex ({recorded['timestamp']}): {recorded['used_tokens']:,} / "
                    f"{recorded['window_tokens']:,}, осталось {recorded['remaining_tokens']:,} "
                    f"({recorded['percent']}% занято).\nДанные из журнала Codex. Напоминания зависят от доверия к хукам.")
        detail = (value or {}).get('detail') or 'Чат не загружен или Codex не передал метрику.'
        return 'Живой счётчик: нет живых данных. ' + detail[:180]
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(value['observed_at'])).total_seconds()
    except (ValueError, KeyError, TypeError):
        age = 91
    if not 0 <= age <= 90:
        return 'Живой счётчик: наблюдение устарело; обновите метрику.'
    return (f"Последнее живое наблюдение: занято {value['used_tokens']:,} / {value['window_tokens']:,}; "
        f"осталось {value['remaining_tokens']:,}; заполнено {value['percent']}%.\n"
        f"Измерено: {value['observed_at']}. Это не прогноз размера следующего запроса.")


def warning_response(event, store):
    """Emit context only into this Codex event. Do not start a separate turn."""
    if not isinstance(event, dict) or event.get('agent_id') or event.get('agent_type'):
        return {}
    name = event.get('hook_event_name')
    if name not in ('UserPromptSubmit', 'PostToolUse'):
        return {}
    try:
        tid = thread_id(event.get('session_id', ''))
        row = store.connected_chats().get(tid)
        if not row or not row.get('context_warning_enabled') or tid in protected_threads(store.home):
            return {}
        threshold = row.get('context_warning_percent', 90)
        if type(threshold) is not int or not 1 <= threshold <= 100:
            return {}
        usage = recorded_usage(store, tid, event.get('transcript_path'))
        if not usage or usage['used_tokens'] * 100 < usage['window_tokens'] * threshold:
            return {}
        # Independent from archive sync and monitoring, even for simultaneous tool completions.
        directory = store.root / 'warning-hooks'
        path = directory / (tid + '.json')
        with file_lease(directory, tid + '.lock') as acquired:
            if not acquired:
                return {}
            current = store.connected_chats().get(tid, {})
            if (not current.get('context_warning_enabled') or current.get('context_warning_percent', 90) != threshold
                    or tid in protected_threads(store.home)):
                return {}
            previous = read_json(path) if path.exists() else {}
            if (previous.get('threshold') == threshold and previous.get('window') == usage['window_tokens']
                    and previous.get('source') == str(store.home)):
                return {}
            latest = recorded_usage(store, tid, event.get('transcript_path'))
            if (not latest or latest['window_tokens'] != usage['window_tokens']
                    or latest['used_tokens'] * 100 < latest['window_tokens'] * threshold):
                return {}
            message = (f"Context Keeper: по последнему замеру Codex заполнено {latest['percent']}% окна "
                       f"этого чата (порог {threshold}%, осталось {latest['remaining_tokens']} токенов). "
                       "Если есть важные решения, результаты или незавершённые шаги, обнови памятку этого чата. "
                       "Продолжай текущую задачу.")
            write_json(path, dict(threshold=threshold, window=latest['window_tokens'], source=str(store.home),
                                  timestamp=latest['timestamp'], emitted_at=now()))
            return {'hookSpecificOutput': {'hookEventName': name, 'additionalContext': message}}
    except (AttributeError, OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        return {}


def rearm_warning(store, tid):
    directory = store.root / 'warning-hooks'
    path = directory / (tid + '.json')
    if path.exists():
        with file_lease(directory, tid + '.lock') as acquired:
            if acquired:
                path.unlink(missing_ok=True)


class ContextWarnings:
    def __init__(self, store, driver=None, stop=None):
        self.store = store
        self.driver = driver or DesktopObserver(home=store.home)
        self.stop = stop or threading.Event()
        self.path = store.root / 'context-warnings.json'

    def tick(self):
        with file_lease(self.store.root, '.context-warning-worker.lock') as acquired:
            if not acquired:
                return
            state = load_warning_state(self.store.root)
            rows = self.store.connected_chats()
            protected = protected_threads(self.store.home)
            state['chats'] = {tid: record for tid, record in state['chats'].items() if tid in rows}
            ids = [tid for tid in rows if tid not in protected]
            def read(tid):
                if self.stop.is_set():
                    return tid, None
                return tid, read_counter(self.store, tid, self.driver)
            # Bound native processes and timeout unloaded owners; no thread/resume.
            with ThreadPoolExecutor(max_workers=4) as pool:
                for tid, value in pool.map(read, ids):
                    if value is None:
                        continue
                    state['chats'][tid] = {'observation': value}
            write_json(self.path, state)
