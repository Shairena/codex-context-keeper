"""Windows notification icon. All Win32 calls run on Tk's message-loop thread."""
from __future__ import annotations

from collections import deque
import ctypes as c
from ctypes import wintypes as w
import hashlib
import os
from pathlib import Path

from version import VERSION


CALLBACK = 0x8001  # WM_APP + 1
SHOW = 0x8002
WM_CONTEXTMENU = 0x007B
NIN_SELECT, NIN_KEYSELECT = 0x400, 0x401
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = 0, 1, 2, 4
OPEN, EXIT = 1, 2
LRESULT = c.c_ssize_t
WNDPROC = c.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WindowClass(c.Structure):
    _fields_ = [('style', w.UINT), ('proc', WNDPROC), ('classExtra', c.c_int),
                ('windowExtra', c.c_int), ('instance', w.HINSTANCE), ('icon', w.HICON),
                ('cursor', w.HANDLE), ('background', w.HBRUSH),
                ('menuName', w.LPCWSTR), ('className', w.LPCWSTR)]


class IconData(c.Structure):
    _fields_ = [('size', w.DWORD), ('hwnd', w.HWND), ('id', w.UINT), ('flags', w.UINT),
                ('message', w.UINT), ('icon', w.HICON), ('tip', w.WCHAR * 128),
                ('state', w.DWORD), ('stateMask', w.DWORD), ('info', w.WCHAR * 256),
                ('version', w.UINT), ('title', w.WCHAR * 64), ('infoFlags', w.DWORD),
                ('guid', c.c_byte * 16), ('balloonIcon', w.HICON)]


def api(function, result, *args):
    function.restype, function.argtypes = result, args
    return function


user = c.WinDLL('user32', use_last_error=True)
module = api(c.WinDLL('kernel32').GetModuleHandleW, w.HINSTANCE, w.LPCWSTR)(None)
notify = api(c.WinDLL('shell32').Shell_NotifyIconW, w.BOOL, w.DWORD, c.POINTER(IconData))
register = api(user.RegisterClassW, w.ATOM, c.POINTER(WindowClass))
unregister = api(user.UnregisterClassW, w.BOOL, w.LPCWSTR, w.HINSTANCE)
create_window = api(user.CreateWindowExW, w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                    c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
destroy_window = api(user.DestroyWindow, w.BOOL, w.HWND)
default_proc = api(user.DefWindowProcW, LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
find = api(user.FindWindowW, w.HWND, w.LPCWSTR, w.LPCWSTR)
post = api(user.PostMessageW, w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
foreground = api(user.SetForegroundWindow, w.BOOL, w.HWND)
create_icon = api(user.CreateIcon, w.HICON, w.HINSTANCE, c.c_int, c.c_int, c.c_byte,
                  c.c_byte, c.c_char_p, c.c_char_p)
destroy_icon = api(user.DestroyIcon, w.BOOL, w.HICON)
popup = api(user.CreatePopupMenu, w.HMENU)
add_item = api(user.AppendMenuW, w.BOOL, w.HMENU, w.UINT, c.c_size_t, w.LPCWSTR)
track = api(user.TrackPopupMenu, w.UINT, w.HMENU, w.UINT, c.c_int, c.c_int,
            c.c_int, w.HWND, w.LPVOID)
destroy_menu = api(user.DestroyMenu, w.BOOL, w.HMENU)
TASKBAR_CREATED = api(user.RegisterWindowMessageW, w.UINT, w.LPCWSTR)('TaskbarCreated')


def window_class(root):
    key = os.path.normcase(str(Path(root).resolve())).encode('utf-8')
    return 'CodexContextKeeper.Tray.' + hashlib.sha256(key).hexdigest()[:32]


def show_existing(root):
    hwnd = find(window_class(root), None)
    return bool(hwnd and post(hwnd, SHOW, 0, 0))


def bookmark_icon():
    # 32px rounded indigo tile with a mint bookmark, BGRA plus 1-bit AND mask.
    pixels = bytearray()
    mask = bytearray(128)
    for y in range(32):
        for x in range(32):
            dx, dy = max(0, abs(x - 15.5) - 8), max(0, abs(y - 15.5) - 8)
            if dx * dx + dy * dy > 56:
                mask[4*y + x//8] |= 128 >> (x % 8)
                pixels.extend((0, 0, 0, 0))
            elif 9 <= x <= 22 and 6 <= y < 21 + abs(x - 15.5) * .8:
                pixels.extend((196, 241, 134, 255))
            else:
                pixels.extend((164, 64, 69, 255))
    return create_icon(module, 32, 32, 1, 32, bytes(mask), bytes(pixels))


class TrayIcon:
    def __init__(self, root):
        self.events = deque()
        self.name = window_class(root)
        self.callback = WNDPROC(self._message)
        cls = WindowClass(proc=self.callback, instance=module, className=self.name)
        if not TASKBAR_CREATED or not register(c.byref(cls)):
            raise c.WinError(c.get_last_error())
        self.hwnd = self.icon = None
        self.ready = False
        try:
            # A hidden top-level window receives Explorer's TaskbarCreated broadcast.
            self.hwnd = create_window(0, self.name, '', 0, 0, 0, 0, 0, None, None, module, None)
            self.icon = bookmark_icon()
            if not self.hwnd or not self.icon:
                raise c.WinError(c.get_last_error())
            self.data = IconData(size=c.sizeof(IconData), hwnd=self.hwnd, id=1, flags=0x87,
                                 message=CALLBACK, icon=self.icon, version=4,
                                 tip='Context Keeper ' + VERSION + ' — открыть окно')
            if not self._add():
                raise OSError('Область уведомлений Windows недоступна.')
        except BaseException:
            self.close()
            raise

    def _add(self):
        data = c.byref(self.data)
        self.ready = bool(notify(NIM_ADD, data) or notify(NIM_MODIFY, data))
        if self.ready and not notify(NIM_SETVERSION, data):
            notify(NIM_DELETE, data)
            self.ready = False
        return self.ready

    def _message(self, hwnd, msg, wp, lp):
        if msg == SHOW:
            self.events.append(OPEN)
        elif msg == TASKBAR_CREATED and hasattr(self, 'data'):
            if not self._add():
                self.events.append(OPEN)
        elif msg == CALLBACK:
            event = lp & 0xFFFF
            if event in (NIN_SELECT, NIN_KEYSELECT, 0x0202):
                self.events.append(OPEN)
            elif event == WM_CONTEXTMENU:
                self._menu(c.c_short(wp).value, c.c_short(wp >> 16).value)
        else:
            return default_proc(hwnd, msg, wp, lp)
        return 0

    def _menu(self, x, y):
        menu = popup()
        try:
            if not (menu and add_item(menu, 0, OPEN, 'Открыть Keeper')
                    and add_item(menu, 0, EXIT, 'Выход')):
                self.events.append(OPEN)
                return
            foreground(self.hwnd)
            command = track(menu, 0x102, x, y, 0, self.hwnd, None)
            post(self.hwnd, 0, 0, 0)
            if command in (OPEN, EXIT):
                self.events.append(command)
        finally:
            if menu:
                destroy_menu(menu)

    def close(self):
        if self.ready:
            notify(NIM_DELETE, c.byref(self.data))
            self.ready = False
        if self.hwnd:
            destroy_window(self.hwnd)
            self.hwnd = None
        if self.icon:
            destroy_icon(self.icon)
            self.icon = None
        unregister(self.name, module)
