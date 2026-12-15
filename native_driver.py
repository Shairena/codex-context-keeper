"""Read the current Desktop observation when the optional bridge is available."""
import json
import os
from pathlib import Path
import subprocess
from platform_support import bridge_executable


class DesktopObserver:
    def __init__(self, executable=None, home=None):
        self.executable = Path(executable or bridge_executable())
        self.home = Path(home or os.environ.get('CODEX_HOME', Path.home() / '.codex')).resolve()

    def call(self, args, timeout):
        if not self.executable.is_file():
            return {'disposition': 'not_started', 'detail': 'Отсутствует нативный мост ContextKeeperBridge для этой платформы.'}
        kwargs = {'capture_output': True, 'encoding': 'utf-8', 'errors': 'strict', 'timeout': timeout}
        kwargs['env'] = dict(os.environ, CODEX_HOME=str(self.home))
        if os.name == 'nt':
            kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
        result = subprocess.run([str(self.executable), *args], **kwargs)
        lines = result.stdout.strip().splitlines()
        if len(lines) != 1:
            raise ValueError('Некорректный ответ native bridge; результат операции не подтверждён.')
        value = json.loads(lines[0])
        if not isinstance(value, dict) or value.get('disposition') not in ('observed', 'not_started'):
            raise ValueError('Неизвестное состояние native bridge.')
        return value

    def observe(self, tid):
        if os.name == 'nt':
            # Avoid a native process and a three-second timeout per chat when Desktop IPC is absent.
            import ctypes
            wait = ctypes.WinDLL('kernel32', use_last_error=True).WaitNamedPipeW
            wait.argtypes = (ctypes.c_wchar_p, ctypes.c_ulong)
            if not wait(r'\\.\pipe\codex-ipc', 1) and ctypes.get_last_error() == 2:
                return {'disposition': 'not_started', 'detail': 'Канал Codex Desktop недоступен.'}
        return self.call(['observe', tid, '-'], 7)
