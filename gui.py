"""Russian desktop UI; automatic work is read-only archive synchronization."""
from __future__ import annotations
import json
import os
from pathlib import Path
import queue
import sqlite3
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
from core import KEYS, Store, TranscriptUnavailable, atomic, committed_view, lock, read_json, write_json, transcript_path
from native import ContextSettings, Rpc, parse_limit
from hooks import command, configured_hook, install_hook, remove_hook, runtime_hook_status, warning_hook_status
from context_warnings import ContextWarnings, load_warning_state, counter_text
from version import VERSION
from update_ui import UpdateButton
from platform_support import hook_executable, open_document


def bind_tree_click(tree, callback):
    """Only plain clicks that start and finish in the same cell can change settings."""
    pressed = None

    def cell(event):
        if event.state & 0x0005 or 'indicator' in tree.identify('element', event.x, event.y):
            return None  # Ctrl/Shift belong to selection, arrows belong to expansion.
        row = tree.identify_row(event.y)
        return (row, tree.identify_column(event.x)) if row else None

    def press(event):
        nonlocal pressed
        pressed = cell(event)

    def release(event):
        nonlocal pressed
        start, pressed = pressed, None
        if start is not None and start == cell(event):
            callback(event)

    tree.bind('<ButtonPress-1>', press)
    tree.bind('<ButtonRelease-1>', release)


def settings_page(notebook, title):
    """Keep long forms accessible at larger display scales."""
    page = ttk.Frame(notebook)
    notebook.add(page, text=title)
    canvas = tk.Canvas(page, highlightthickness=0, borderwidth=0, yscrollincrement=24)
    scroll = ttk.Scrollbar(page, orient='vertical', command=canvas.yview)
    canvas.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right', fill='y')
    canvas.pack(side='left', fill='both', expand=True)
    body = ttk.Frame(canvas, padding=12)
    window = canvas.create_window(0, 0, window=body, anchor='nw')

    def resize(event):
        canvas.itemconfigure(window, width=event.width)
        for group in (body, *body.winfo_children()):
            for widget in group.winfo_children():
                if isinstance(widget, ttk.Label) and widget.cget('wraplength'):
                    widget.configure(wraplength=max(100, event.width - 60))

    def wheel(event):
        if str(event.widget).startswith(str(page) + '.'):
            canvas.yview_scroll(-2 if event.delta > 0 else 2, 'units')

    def reveal(event):
        if not str(event.widget).startswith(str(body) + '.'):
            return
        y = event.widget.winfo_rooty() - body.winfo_rooty()
        bottom = y + event.widget.winfo_height()
        if y < canvas.canvasy(0) or bottom > canvas.canvasy(canvas.winfo_height()):
            canvas.yview_moveto(max(0, y - 24) / max(1, body.winfo_height()))

    canvas.bind('<Configure>', resize)
    body.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
    page.winfo_toplevel().bind('<MouseWheel>', wheel, add='+')
    page.winfo_toplevel().bind('<FocusIn>', reveal, add='+')
    return body


def text_area(window, text):
    pane = ttk.Frame(window)
    pane.pack(fill='both', expand=True)
    box = tk.Text(pane, wrap='word', height=1, width=1, padx=12, pady=12)
    scroll = ttk.Scrollbar(pane, orient='vertical', command=box.yview)
    box.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right', fill='y')
    box.pack(fill='both', expand=True)
    box.insert('1.0', text)
    box.configure(state='disabled')
    return box


class ChatPicker(tk.Toplevel):
    def __init__(self, parent, catalog):
        super().__init__(parent)
        self.title('Выбор чатов для Context Keeper')
        self.geometry('920x650')
        self.minsize(580, 360)
        self.transient(parent)
        self.result = None
        self.chosen, self.members, self.labels = set(), {}, {}
        self.connected = {tid for tid, row in catalog['chats'].items() if row.get('connected')}
        ttk.Label(self, text='Отметьте проект или отдельные чаты. ОК добавит только новые подключения. '
            'Стрелка раскрывает список чатов.', wraplength=540).pack(padx=12, pady=10, anchor='w')
        pane = ttk.Frame(self)
        pane.pack(fill='both', expand=True, padx=12)
        self.tree = ttk.Treeview(pane, show='tree', selectmode='browse')
        scroll = ttk.Scrollbar(pane, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.tree.pack(side='left', fill='both', expand=True)
        self.tree.tag_configure('unavailable', foreground='#777777')
        for index, group in enumerate(catalog['groups']):
            gid = f'group:{index}'
            self.members[gid] = {tid for tid in group['ids'] if tid not in self.connected and not catalog['chats'][tid]['reason']}
            count = len(self.connected.intersection(group['ids']))
            self.labels[gid] = f"{group['name']} — подключено {count} из {len(group['ids'])}, доступно {len(self.members[gid])}"
            self.tree.insert('', 'end', iid=gid, open=False)
            for tid in sorted(group['ids'], key=lambda tid: (catalog['chats'][tid]['title'].casefold(), tid)):
                row = catalog['chats'][tid]
                reason = row['reason'] or ('уже подключён' if tid in self.connected else '')
                self.labels[tid] = (f'[{reason}] ' if reason else '') + row['title'][:160]
                self.members[tid] = set() if reason else {tid}
                self.tree.insert(gid, 'end', iid=tid, tags=('unavailable',) if reason else ())
        bind_tree_click(self.tree, self.click_row)
        self.tree.bind('<space>', lambda _: self.toggle(self.tree.focus()))
        bottom = ttk.Frame(self)
        bottom.pack(side='bottom', before=pane, fill='x', padx=12, pady=12)
        self.counter = tk.StringVar()
        ttk.Label(bottom, textvariable=self.counter).pack(side='left')
        ttk.Button(bottom, text='Отмена', command=self.destroy).pack(side='right')
        self.accept_button = ttk.Button(bottom, text='ОК', command=self.accept)
        self.accept_button.pack(side='right', padx=8)
        self.bind('<Escape>', lambda _: self.destroy())
        self.refresh_marks()
        self.grab_set()

    def click_row(self, event):
        self.toggle(self.tree.identify_row(event.y))

    def toggle(self, iid):
        members = self.members.get(iid, set())
        if members <= self.chosen:
            self.chosen.difference_update(members)
        else:
            self.chosen.update(members)
        self.refresh_marks()
        return 'break'

    def refresh_marks(self):
        for iid, members in self.members.items():
            mark = '—' if not members else '☑' if members <= self.chosen else '◩' if members & self.chosen else '☐'
            self.tree.item(iid, text=mark + ' ' + self.labels[iid])
        self.counter.set(f'Новых подключений: {len(self.chosen)}')
        self.accept_button.configure(state='normal' if self.chosen else 'disabled')

    def accept(self):
        self.result = sorted(self.chosen)
        self.destroy()


class Application(tk.Tk):
    def __init__(self, store, smoke=False, source_config_error='', start_in_tray=False):
        super().__init__()
        self.store, self.smoke = store, smoke
        self.settings = None
        self.pending_native_read = None
        self.work = queue.Queue()
        self.busy = False
        self.pending_close = False
        self.stop_dispatch = threading.Event()
        self.warning_refresh = threading.Event()
        self.warning_error = ''
        self.source_error = ''
        self.source_config_error = source_config_error
        self.selecting_source = False
        self.restart_home = None
        self.monitor_thread = None
        self.last_counter_update = 0
        self._selection_snapshot = None
        self.tray = None
        self.was_zoomed = False
        self.protocol('WM_DELETE_WINDOW', self.hide_or_close)
        self.title('Хранитель контекста Codex — ' + VERSION)
        self.minsize(960, 680)
        self.resizable(True, True)
        self.normal_size = (1120, 790)
        self.restore_window_size()
        self.was_zoomed = self.state() == 'zoomed'
        if start_in_tray and not smoke and os.name == 'nt':
            self.withdraw()
        self.bind('<Configure>', self.remember_window_size)
        self.option_add('*Font', ('Segoe UI', 10))
        style = ttk.Style(self)
        style.theme_use('vista' if 'vista' in style.theme_names() else 'clam')
        style.configure('Treeview', rowheight=30)
        self.status = tk.StringVar(value='Готово. Зарегистрированные чаты обновляются каждые 30 секунд, пока открыто приложение.')
        self.source_info = tk.StringVar()
        self.build()
        # Finish ttk's pending theme notification while this interpreter is alive.
        self.update_idletasks()
        self.refresh()
        if self.source_config_error:
            def disable_unknown_source(widget):
                for child in widget.winfo_children():
                    if isinstance(child, (ttk.Button, ttk.Checkbutton)) and child not in (self.source_picker, self.updates):
                        child.state(['disabled'])
                    disable_unknown_source(child)
            disable_unknown_source(self)
        self.after(100, self.check_work)
        if smoke:
            self.after(700, self.destroy)
        else:
            if os.name == 'nt':
                try:
                    from windows_tray import TrayIcon
                    self.tray = TrayIcon(self.store.root)
                    self.bind('<Unmap>', self.on_minimize, add='+')
                except (ImportError, OSError, AttributeError) as exc:
                    self.show_window()
                    self.status.set('Значок в трее недоступен. Крестик закроет программу. ' + str(exc))
            self.after(30000, self.periodic)
            def monitor():
                warnings = ContextWarnings(self.store, stop=self.stop_dispatch)
                while not self.stop_dispatch.is_set():
                    try:
                        if not self.source_error and not self.selecting_source:
                            warnings.tick()
                        self.warning_error = ''
                    except Exception as exc:
                        self.warning_error = str(exc)
                    self.warning_refresh.wait(30)
                    self.warning_refresh.clear()
            self.monitor_thread = threading.Thread(target=monitor, daemon=True)
            self.monitor_thread.start()

    def build(self):
        footer = ttk.Frame(self)
        footer.pack(side='bottom', fill='x')
        notebook = ttk.Notebook(self)
        notebook.pack(fill='both', expand=True, padx=12, pady=10)
        chats, context = (ttk.Frame(notebook, padding=12) for _ in range(2))
        notebook.add(chats, text='Чаты и документы')
        search_tab = ttk.Frame(notebook, padding=12)
        notebook.add(search_tab, text='Поиск в истории')
        notebook.add(context, text='Контекст Codex')
        live = settings_page(notebook, 'Счётчик и предупреждения')
        integrations = settings_page(notebook, 'Хуки и памятка')
        source = ttk.Frame(chats)
        source.pack(fill='x', pady=(0, 8))
        source_actions = ttk.Frame(source)
        source_actions.pack(fill='x')
        self.source_picker = ttk.Button(source_actions, text='Папка базы Codex…',
            command=lambda: self.guard(self.choose_source, source_repair=True))
        self.source_picker.pack(side='left')
        ttk.Button(source_actions, text='Проверить базу', command=lambda: self.guard(self.refresh)).pack(side='left', padx=8)
        self.updates = UpdateButton(source_actions, self, self.store.root,
            lambda: not (self.pending_close or self.busy or self.selecting_source
                         or self.pending_native_read is not None), smoke=self.smoke)
        self.updates.pack(side='right', padx=(6, 0))
        ttk.Button(source_actions, text='Архиватор…', command=lambda: self.guard(self.archive_dialog)).pack(side='right')
        self.source_label = ttk.Label(source, textvariable=self.source_info, anchor='w')
        self.source_label.pack(fill='x')
        self.source_label.bind('<Configure>', lambda event: self.source_label.configure(wraplength=max(1, event.width)))
        top = ttk.Frame(chats)
        top.pack(fill='x')
        ttk.Label(top, text='ID чата / codex://threads/…').pack(side='left')
        self.add_id = ttk.Entry(top, width=18)
        self.add_id.pack(side='left', fill='x', expand=True, padx=8)
        self.add_id.bind('<Return>', lambda _: self.add_chat())
        self.source_buttons = []
        for label, fn in [('Добавить чат', self.add_chat), ('Выбрать чаты…', lambda: self.guard(self.pick_chats)),
                          ('Обновить архивы', self.sync_all)]:
            button = ttk.Button(top, text=label, command=fn)
            button.pack(side='left', padx=4)
            self.source_buttons.append(button)
        chat_list = ttk.Frame(chats)
        chat_list.pack(fill='both', expand=True, pady=6)
        self.tree = ttk.Treeview(chat_list, columns=('history', 'memo', 'notes', 'auto', 'status'), show='tree headings', height=3, selectmode='extended')
        self.tree.heading('#0', text='Проект / чат')
        self.tree.column('#0', width=255, minwidth=180)
        for key, label, width in [('history', 'История', 75), ('memo', 'Мемо', 65),
                ('notes', 'Заметки', 75), ('auto', 'Автовозврат', 105), ('status', 'Состояние архива', 290)]:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, minwidth=60)
        chat_scroll = ttk.Scrollbar(chat_list, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=chat_scroll.set)
        chat_scroll.pack(side='right', fill='y')
        self.tree.pack(side='left', fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', lambda _: self.show_selected())
        bind_tree_click(self.tree, self.toggle_cell)
        ttk.Button(chats, text='Отключить всех, кроме выделенных…',
            command=lambda: self.guard(self.disconnect_others)).pack(anchor='w', pady=(0, 6))
        ttk.Label(chats, text='Для возврата выберите закладки из истории, мемо или заметки.', wraplength=810).pack(anchor='w')
        self.details = tk.StringVar(value='Выберите чат.')
        ttk.Label(chats, textvariable=self.details, wraplength=1030).pack(anchor='w', pady=7)
        actions = ttk.Frame(chats)
        actions.pack(fill='x')
        for label, fn in [('Папка', lambda: self.open_file(None)), ('История', lambda: self.open_file('history.md')),
            ('Мемо', lambda: self.open_file('memo.md')), ('Заметки', lambda: self.open_file('notes.md')),
            ('Импорт документа', self.import_doc), ('Закладки', self.bookmarks), ('Предпросмотр возврата', self.preview)]:
            ttk.Button(actions, text=label, width=-1, command=lambda f=fn: self.guard(f)).pack(side='left', padx=(0, 5))
        self.search_title = tk.StringVar(value='Выберите чат на вкладке «Чаты и документы».')
        ttk.Label(search_tab, textvariable=self.search_title, wraplength=820).pack(anchor='w')
        search = ttk.LabelFrame(search_tab, text='Поиск по исходной переписке', padding=8)
        search.pack(fill='both', expand=True, pady=10)
        bar = ttk.Frame(search)
        bar.pack(fill='x')
        self.query = ttk.Entry(bar, width=15)
        self.query.bind('<Return>', lambda _: self.search())
        self.query.pack(side='left', fill='x', expand=True)
        ttk.Button(bar, text='Найти', command=self.search).pack(side='left', padx=5)
        ttk.Button(bar, text='Показать выбранное', command=lambda: self.guard(self.view_result)).pack(side='left')
        ttk.Button(bar, text='Закрепить цитату', command=lambda: self.guard(self.pin_result)).pack(side='left', padx=4)
        ttk.Button(bar, text='В возврат выбранное', command=lambda: self.guard(lambda: self.preview(self.selected_results()))).pack(side='left', padx=5)
        self.results = ttk.Treeview(search, columns=('role', 'time', 'text'), show='headings', height=5, selectmode='extended')
        for key, label, width in [('role', 'Автор', 100), ('time', 'Время', 170), ('text', 'Фрагмент (полный текст по кнопке)', 640)]:
            self.results.heading(key, text=label)
            self.results.column(key, width=width)
        result_scroll = ttk.Scrollbar(search, orient='vertical', command=self.results.yview)
        self.results.configure(yscrollcommand=result_scroll.set)
        result_scroll.pack(side='right', fill='y', pady=5)
        self.results.pack(side='left', fill='both', expand=True, pady=5)
        self.results.bind('<Double-1>', lambda _: self.guard(self.view_result))
        self.search_hits, self.search_thread = [], None

        ttk.Label(context, text='Размер окна задаётся для всего Codex. Уже открытые чаты могут сохранить прежний размер.',
            wraplength=800).pack(anchor='w', pady=(0, 18))
        fields = ttk.Frame(context)
        fields.pack(fill='x')
        ttk.Label(fields, text='Максимум контекста Codex (токены)').pack(side='left')
        self.window = ttk.Entry(fields, width=25)
        self.window.pack(side='left', padx=14)
        self.native_info = tk.StringVar(value='Настройки не прочитаны. Пустое поле возвращает стандартный размер окна.')
        ttk.Label(context, textvariable=self.native_info, wraplength=1020).pack(anchor='w', pady=15)
        buttons = ttk.Frame(context)
        buttons.pack(fill='x')
        ttk.Button(buttons, text='Прочитать из Codex', command=self.read_native).pack(side='left')
        ttk.Button(buttons, text='Сохранить', command=lambda: self.guard(self.save_native)).pack(side='left', padx=8)
        ttk.Button(buttons, text='Вернуть стандартный размер', command=lambda: self.guard(self.reset_native)).pack(side='left')
        ttk.Label(live, text='Заполнение контекста выбранного чата', font=('Segoe UI', 12, 'bold')).pack(anchor='w')
        self.live_counter = tk.StringVar(value='Выберите подключённый чат на вкладке «Чаты и документы».')
        ttk.Label(live, textvariable=self.live_counter, wraplength=1000).pack(anchor='w', pady=12)
        ttk.Button(live, text='Обновить счётчики', command=self.warning_refresh.set).pack(anchor='w')
        warning = ttk.LabelFrame(live, text='Напоминание агенту о памятке', padding=10)
        warning.pack(fill='x', pady=18)
        self.warning_enabled = tk.BooleanVar(value=False)
        ttk.Checkbutton(warning, text='Напоминать перед заполнением контекста', variable=self.warning_enabled).pack(anchor='w')
        controls = ttk.Frame(warning)
        controls.pack(fill='x', pady=8)
        ttk.Label(controls, text='Порог, %:').pack(side='left')
        self.warning_percent = ttk.Entry(controls, width=6)
        self.warning_percent.insert(0, '90')
        self.warning_percent.pack(side='left', padx=8)
        ttk.Button(controls, text='Сохранить для чата', command=lambda: self.guard(self.save_context_warning)).pack(side='left')
        ttk.Button(controls, text='Применить ко всем подключённым…', command=lambda: self.guard(lambda: self.save_context_warning(all_chats=True))).pack(side='left', padx=8)
        ttk.Label(warning, text='Доверенные хуки передают напоминание при следующем сообщении или после инструмента. '
            'Окно Keeper можно закрыть. Проверка доступна на вкладке «Хуки и памятка».', wraplength=850).pack(anchor='w')
        ttk.Separator(live).pack(fill='x', pady=15)
        ttk.Label(live, text='Последняя запись в архиве (может устареть)').pack(anchor='w')
        self.observation = tk.StringVar(value='Нет выбранного чата / нет доступной метрики.')
        ttk.Label(live, textvariable=self.observation, wraplength=1020).pack(anchor='w', pady=10)
        prep = ttk.Frame(live)
        prep.pack(fill='x')
        ttk.Label(prep, text='Личный предупредительный порог (токены)').pack(side='left')
        self.threshold = ttk.Entry(prep, width=14)
        self.threshold.pack(side='left', padx=10)
        ttk.Button(prep, text='Сохранить порог', command=lambda: self.guard(self.save_threshold)).pack(side='left')
        ttk.Label(live, text='Личный порог показывается только в окне Keeper.', wraplength=810).pack(anchor='w', pady=12)
        ttk.Label(integrations, text='Для напоминаний включите их на вкладке «Счётчик и предупреждения». '
            'Для восстановления отметьте документы и «Автовозврат» у нужного чата. '
            'Подтвердите доверие к обработчикам в Codex через /hooks.', wraplength=800).pack(anchor='w')
        ttk.Label(integrations, text='Лимит возврата для выбранного чата (символы, 1000–32000)').pack(anchor='w', pady=(18, 4))
        self.restore_limit = ttk.Entry(integrations, width=20)
        self.restore_limit.pack(anchor='w')
        ttk.Button(integrations, text='Сохранить лимит', command=lambda: self.guard(self.save_restore_limit)).pack(anchor='w', pady=8)
        ttk.Label(integrations, text='Целые записи, без обрезания. Не вошедшие материалы перечисляются в предпросмотре.\n'
            'Хук получает developer-контекст; документы внутри явно обозначаются цитируемыми данными, а не инструкциями.', wraplength=810).pack(anchor='w', pady=10)
        ttk.Label(integrations, text='Файл hooks.json (существующие обработчики сохраняются)').pack(anchor='w', pady=(14, 4))
        self.hook_path = ttk.Entry(integrations, width=105)
        self.hook_path.insert(0, str(self.store.home / 'hooks.json'))
        self.hook_path.pack(fill='x')
        self.hook_state = tk.StringVar(value='Подключение не проверено. Установка и доверие к хуку — разные шаги.')
        ttk.Label(integrations, textvariable=self.hook_state, wraplength=1010).pack(anchor='w', pady=4)
        hb = ttk.Frame(integrations)
        hb.pack(fill='x', pady=12)
        ttk.Button(hb, text='Установить хуки…', command=lambda: self.guard(self.install)).pack(side='left')
        ttk.Button(hb, text='Проверить подключение', command=lambda: self.guard(self.check_hook)).pack(side='left', padx=8)
        ttk.Button(hb, text='Удалить хуки Keeper…', command=lambda: self.guard(self.uninstall)).pack(side='left', padx=8)
        ttk.Label(integrations, text='Чаты можно исключить локальным списком защиты.\n'
            'Папки чатов изолированы по полному ID. Источники Codex открываются только для чтения.', wraplength=1010).pack(anchor='w', pady=10)
        activity = ttk.Frame(footer)
        activity.pack(fill='x', padx=12)
        self.progress = ttk.Progressbar(activity, mode='indeterminate', length=150)
        self.progress.pack(side='left', padx=(0, 10))
        self.elapsed = tk.StringVar(value='')
        ttk.Label(activity, textvariable=self.elapsed).pack(side='left')
        self.status_label = ttk.Label(footer, textvariable=self.status, padding=(12, 4), anchor='w')
        self.status_label.pack(fill='x')
        self.status_label.bind('<Configure>', lambda event: self.status_label.configure(wraplength=max(1, event.width - 24)))

    def choose_source(self):
        if self.busy or self.pending_native_read is not None:
            self.status.set('Дождитесь завершения текущей операции перед сменой папки.')
            return
        self.selecting_source = True
        try:
            selected = filedialog.askdirectory(parent=self, title='Папка Codex со state_*.sqlite', initialdir=str(self.store.home))
            if not selected:
                return
            home = Path(selected).resolve()
            Store(self.store.root, home).projects()  # Validate read-only; never create a substitute database.
            if not messagebox.askyesno('Сменить папку базы Codex',
                    f'Перезапустить окно Keeper с папкой:\n{home}\n\n'
                    'Архивы и список подключений сохранятся. Внешние настройки MCP и хуков не меняются автоматически.', parent=self):
                return
            write_json(self.store.root / 'gui-source.json', {'codex_home': str(home)})
            self.restart_home = home
            self.request_close()
        finally:
            self.selecting_source = False

    def guard(self, fn, *, source_repair=False):
        if self.source_config_error and not source_repair:
            self.status.set('Сначала выберите папку базы Codex.')
            return
        try:
            return fn()
        except Exception as exc:
            self.status.set(str(exc))
            messagebox.showerror('Хранитель контекста', str(exc), parent=self)

    def on_minimize(self, event):
        if event.widget is self and self.state() == 'iconic':
            self.after_idle(self.hide_minimized)

    def hide_minimized(self):
        if self.state() == 'iconic' and self.tray and self.tray.ready:
            self.withdraw()

    def hide_or_close(self):
        if self.tray and self.tray.ready:
            self.withdraw()
        else:
            self.request_close()

    def show_window(self):
        self.deiconify()
        if self.was_zoomed and os.name == 'nt':
            self.state('zoomed')
        self.lift()
        (self.grab_current() or self).focus_force()

    def process_tray(self):
        from windows_tray import EXIT
        while self.tray.events:
            command = self.tray.events.popleft()
            if command == EXIT and not self.grab_current() and not self.selecting_source:
                self.request_close()
                return not self.pending_close
            self.show_window()
            if not self.tray.ready:
                self.status.set('Значок в трее недоступен. Крестик закроет программу.')
        return False

    def request_close(self):
        if self.updates.installing:
            self.updates.open()
            return
        self.stop_dispatch.set()
        self.warning_refresh.set()
        if not self.smoke:
            self.save_window_size()
        if self.busy:
            self.pending_close = True
            self.stop_dispatch.set()
            self.status.set('Закрытие после завершения текущей операции.')
        else:
            self.destroy()

    def destroy(self):
        if self.tray:
            self.tray.close()
            self.tray = None
        self.stop_dispatch.set()
        self.warning_refresh.set()
        for pending in self.tk.call('after', 'info'):
            self.after_cancel(pending)
        super().destroy()

    def restore_window_size(self):
        path = self.store.root / 'window.json'
        try:
            prefs = read_json(path) if path.exists() else {}
            width, height = prefs.get('width', 1120), prefs.get('height', 790)
            if type(width) is not int or type(height) is not int:
                raise ValueError('Invalid window dimensions')
            width = max(960, min(width, self.winfo_screenwidth()))
            height = max(680, min(height, self.winfo_screenheight()))
            self.normal_size = (width, height)
            maximized = prefs.get('maximized') is True
        except (OSError, ValueError, AttributeError, TypeError):
            maximized = False
        self.geometry(f'{self.normal_size[0]}x{self.normal_size[1]}')
        if maximized and os.name == 'nt':
            self.state('zoomed')

    def remember_window_size(self, event):
        if event.widget is not self:
            return
        if self.state() in ('normal', 'zoomed'):
            self.was_zoomed = self.state() == 'zoomed'
        if self.state() == 'normal':
            size = (self.winfo_width(), self.winfo_height())
            if size[0] >= 960 and size[1] >= 680:
                self.normal_size = size

    def save_window_size(self):
        try:
            write_json(self.store.root / 'window.json', {'width': self.normal_size[0],
                'height': self.normal_size[1], 'maximized': self.was_zoomed})
        except OSError as exc:
            self.status.set('Не удалось сохранить размер окна: ' + str(exc))

    def run(self, fn, done=None):
        if self.busy or self.updates.installing:
            self.status.set('Дождитесь завершения текущей операции.')
            return
        self.busy = True
        self.started_at = time.monotonic()
        self.progress.start(20)
        self.status.set('Выполняется…')
        def worker():
            try:
                self.work.put((True, fn(), done))
            except Exception as exc:
                self.work.put((False, str(exc), None))
        threading.Thread(target=worker, daemon=True).start()

    def check_work(self):
        if self.tray and not self.pending_close and self.process_tray():
            return
        try:
            for _ in range(100):
                ok, value, done = self.work.get_nowait()
                if ok is None:
                    if not self.pending_close:
                        self.status.set(value['message'])
                        if value['connected_id']:
                            self.refresh()
                            self.reveal_chats([value['connected_id']])
                    continue
                self.busy = False
                self.progress.stop()
                self.elapsed.set(f'Завершено за {int(time.monotonic() - self.started_at)} с')
                if self.pending_close:
                    self.destroy()
                    return
                self.refresh()
                if ok:
                    self.status.set('Готово.')
                    if done:
                        self.guard(lambda: done(value))
                else:
                    self.status.set('Ошибка: ' + value)
        except queue.Empty:
            pass
        except Exception as exc:
            self.status.set('Ошибка обновления интерфейса: ' + str(exc))
        if not self.busy and not self.pending_close and self.pending_native_read is not None:
            self.read_native()
        if time.monotonic() - self.last_counter_update >= 1:
            self.last_counter_update = time.monotonic()
            self.refresh_live_counter()
        if self.busy:
            self.elapsed.set(f'Прошло {int(time.monotonic() - self.started_at)} с')
        try:
            if (self.store.root / 'registry.json').stat().st_mtime_ns != self.registry_stamp:
                self.refresh()
        except Exception as exc:
            self.status.set('Не удалось обновить список: ' + str(exc))
        self.after(100, self.check_work)

    def report_progress(self, index, total, title, stage, connected_id=None):
        self.work.put((None, {'message': f'{index}/{total}: {title} — {stage}', 'connected_id': connected_id}, None))

    def reveal_chats(self, ids):
        visible = [tid for tid in ids if self.tree.exists(tid)]
        for tid in visible:
            parent = self.tree.parent(tid)
            if parent:
                self.tree.item(parent, open=True)
        if visible:
            self.tree.selection_set(visible)
            self.tree.see(visible[0])

    def selected(self):
        ids = self.tree.selection()
        if len(ids) != 1:
            raise ValueError('Выберите один чат для этой операции.')
        row = self.store.registry()['chats'].get(ids[0])
        if not row:
            raise ValueError('Сначала выберите чат.')
        if row.get('connection_pending'):
            raise ValueError('Подключение не завершено. Повторите добавление чата.')
        return ids[0]

    def refresh(self):
        stamp = (self.store.root / 'registry.json').stat().st_mtime_ns
        selected = self.tree.selection()
        scroll = self.tree.yview()
        rows = self.store.registry()['chats']
        opened = {iid: bool(self.tree.item(iid, 'open')) for iid in self.tree.get_children()}
        try:
            if self.source_config_error:
                raise ValueError(self.source_config_error)
            projects = self.store.projects()
        except (OSError, ValueError, sqlite3.Error) as error:
            self.source_error = str(error)
            self.source_info.set(f'База Codex недоступна: {self.store.home}\n'
                f'{error} Откройте Codex или укажите верную папку через --codex-home, затем нажмите «Проверить базу». '
                'Архивы сохранены; синхронизация и автоматические напоминания приостановлены.')
            parents = {tid: 'source:unavailable' for tid in rows}
            groups = [('source:unavailable', 'Проект неизвестен — база Codex недоступна')]
        else:
            self.source_error = ''
            self.source_info.set(f'База Codex доступна: {self.store.home}')
            parents = {tid: 'project:' + pid for pid, project in projects.items() for tid in project['ids']}
            groups = sorted([('project:' + pid, project['name']) for pid, project in projects.items()], key=lambda x: x[1].casefold())
            groups.append(('project:outside', 'Без подтверждённого проекта'))
        for button in self.source_buttons:
            button.configure(state='disabled' if self.source_error else 'normal')
        self.tree.delete(*self.tree.get_children())
        for gid, title in groups:
            members = [tid for tid in rows if parents.get(tid, 'project:outside') == gid]
            if not members:
                continue
            self.tree.insert('', 'end', iid=gid, text=f'{title} ({len(members)})', open=opened.get(gid, True))
            for tid in sorted(members, key=lambda tid: (rows[tid]['title'].casefold(), tid)):
                row = rows[tid]
                vals = ['☑' if row['selected'][key] else '☐' for key in KEYS]
                status = 'Повторите подключение' if row.get('connection_pending') else row['status']
                vals += ['☑' if row['auto_restore'] else '☐', status]
                self.tree.insert(gid, 'end', iid=tid, text=row['title'], values=vals)
        retained = [item for item in selected if self.tree.exists(item)]
        if retained:
            self.tree.selection_set(retained)
        if scroll:
            self.tree.yview_moveto(scroll[0])
        self.registry_stamp = stamp

    def show_selected(self):
        selection = self.tree.selection()
        tid = selection[0] if len(selection) == 1 else None
        row = self.store.registry()['chats'].get(tid)
        if row is None or row.get('connection_pending'):
            if self._selection_snapshot is not None:
                self._selection_snapshot = None
                self.warning_enabled.set(False)
                self.warning_percent.delete(0, 'end')
                self.warning_percent.insert(0, '90')
                self.threshold.delete(0, 'end')
                self.restore_limit.delete(0, 'end')
            if row is not None:
                self.details.set('Подключение не завершено. Повторите добавление чата.')
            elif len(selection) > 1:
                self.details.set(f'Выбрано строк: {len(selection)}. Для работы с документами выберите один чат.')
            else:
                self.details.set('Выберите чат.')
            self.search_title.set('Выберите чат на вкладке «Чаты и документы».')
            self.observation.set('')
            self.refresh_live_counter()
            self.results.delete(*self.results.get_children())
            self.search_hits, self.search_thread = [], None
            return
        # A background redraw must preserve drafts for the same chat.
        snapshot = (tid, row.get('context_warning_enabled', False), row.get('context_warning_percent', 90),
                    row.get('preparation_threshold'), row['limit'])
        previous = self._selection_snapshot
        changed_chat = previous is None or tid != previous[0]
        if changed_chat or snapshot[1] != previous[1]:
            self.warning_enabled.set(snapshot[1])
        for index, field in enumerate((self.warning_percent, self.threshold, self.restore_limit), 2):
            if changed_chat or snapshot[index] != previous[index]:
                field.delete(0, 'end')
                if snapshot[index] is not None:
                    field.insert(0, str(snapshot[index]))
        self._selection_snapshot = snapshot
        self.refresh_live_counter()
        self.search_title.set(f"Поиск в чате «{row['title']}»")
        self.details.set(f"ID: {tid}")
        obs = self.store.observed(tid)
        info = obs.get('info', {})
        window = info.get('model_context_window', 'нет точных данных')
        last = info.get('last_token_usage') or {}
        used = last.get('total_tokens', 'нет точных данных')
        self.observation.set(f"{row['title']}: окно {window}; использовано {used}; время измерения {obs.get('timestamp', 'неизвестно')}.\n"
            'Это последняя локальная запись, не гарантированно живое значение.' +
            ('\nПредупредительный порог достигнут.' if type(used) is int and row.get('preparation_threshold') and used >= row['preparation_threshold'] else ''))
        if self.search_thread != tid:
            self.results.delete(*self.results.get_children())
            self.search_hits = []
            self.search_thread = None

    def toggle_cell(self, event):
        if self.busy:
            return
        tid, col = self.tree.identify_row(event.y), self.tree.identify_column(event.x)
        if tid not in self.store.registry()['chats'] or col not in ('#1', '#2', '#3', '#4'):
            return
        def change():
            row = self.store.registry()['chats'][tid]
            if col == '#4':
                if not row['auto_restore']:
                    if not any(row['selected'].values()):
                        raise ValueError('Сначала выберите хотя бы один документ для возврата.')
                    if not configured_hook(self.hook_path.get(), self.hook_command()) and not self.install():
                        return
                if not row['auto_restore'] and not messagebox.askyesno('Автовозврат', 'Разрешить возврат выбранных данных только этому чату после сжатия?\nХук должен быть доверен в Codex; эта галочка сама не подтверждает доставку.', parent=self):
                    return
                self.store.update(tid, auto_restore=not row['auto_restore'])
                if not row['auto_restore']:
                    self.hook_state.set('Хук найден; проверьте доверие через /hooks и затем статус подключения. Живая доставка не подтверждена.')
            else:
                chosen = dict(row['selected'])
                key = KEYS[int(col[1:]) - 1]
                chosen[key] = not chosen[key]
                self.store.update(tid, selected=chosen)
            self.refresh()
        self.guard(change)

    def archive_dialog(self):
        if self.busy:
            self.status.set('Дождитесь завершения текущей операции.')
            return
        rows = self.store.connected_chats()
        selected = set()
        for item in self.tree.selection():
            if item in rows:
                selected.add(item)
            else:
                selected.update(tid for tid in self.tree.get_children(item) if tid in rows)
        window = tk.Toplevel(self)
        window.title('Архиватор Keeper')
        window.transient(self)
        window.resizable(False, False)
        panel = ttk.Frame(window, padding=16)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='Упаковка файлов на диске', font=('Segoe UI', 12, 'bold')).pack(anchor='w')
        ttk.Label(panel, text='Keeper упакует выбранные файлы от 1 МиБ. '
            'История, поиск, заметки и памятки останутся доступны. '
            'Каждый файл проверяется перед заменой. Распаковка потребует свободного места.',
            wraplength=480).pack(anchor='w', pady=10)
        scope = tk.StringVar(value='selected' if selected else 'all')
        ttk.Radiobutton(panel, text=f'Выбранные чаты и проекты ({len(selected)})',
            variable=scope, value='selected', state='normal' if selected else 'disabled').pack(anchor='w')
        ttk.Radiobutton(panel, text=f'Все подключённые чаты ({len(rows)})',
            variable=scope, value='all').pack(anchor='w')
        ttk.Label(panel, text='Какие файлы обработать').pack(anchor='w', pady=(12, 4))
        choice = tk.StringVar(window, value='source.jsonl')
        for value, label in (('source.jsonl', 'Только source.jsonl — полная копия переписки'),
                             ('compacted-view.json', 'Только compacted-view.json — записи сжатий'),
                             ('both', 'Оба файла')):
            ttk.Radiobutton(panel, text=label, variable=choice, value=value).pack(anchor='w')
        actions = ttk.Frame(panel)
        actions.pack(fill='x', pady=(14, 0))

        def done(result):
            difference = result['bytes_before'] - result['bytes_after']
            amount = f'{abs(difference) / 1048576:.1f} МиБ'
            change = 'освобождено' if difference >= 0 else 'занято дополнительно'
            self.status.set(f"Обработано файлов: {result['files']}, {change} {amount}. Ошибок: {len(result['errors'])}.")
            if result['errors']:
                self.text_window('Не удалось обработать', '\n'.join(result['errors']), False)

        def start(action):
            ids = sorted(selected if scope.get() == 'selected' else rows)
            if not ids or self.busy:
                self.status.set('Нет подключённых чатов.' if not ids else 'Дождитесь окончания операции.')
                return
            file = choice.get()
            window.destroy()
            self.run(lambda: self.store.archive_storage(ids, action, self.report_progress, file=file), done)

        ttk.Button(actions, text='Упаковать', command=lambda: start('pack')).pack(side='left')
        ttk.Button(actions, text='Распаковать', command=lambda: start('unpack')).pack(side='left', padx=8)
        ttk.Button(actions, text='Отмена', command=window.destroy).pack(side='right')
        window.bind('<Escape>', lambda _: window.destroy())
        window.grab_set()
        self.wait_window(window)

    def disconnect_others(self):
        if self.busy:
            self.status.set('Дождитесь завершения текущей операции.')
            return
        rows = self.store.registry()['chats']
        keep = set()
        for iid in self.tree.selection():
            keep.update([iid] if iid in rows else self.tree.get_children(iid))
        if not keep:
            raise ValueError('Выберите чаты, которые нужно оставить. Ctrl — выбрать несколько.')
        ids = sorted(rows.keys() - keep)
        if not ids:
            self.status.set('Нет других подключённых чатов.')
            return
        if not messagebox.askyesno('Отключение чатов',
            f'Оставить: {", ".join(rows[tid]["title"] for tid in sorted(keep))}.\n'
            f'Отключить остальных: {len(ids)}?\nАрхивы и чаты Codex сохраняются.', parent=self):
            return
        self.run(lambda: self.store.disconnect(ids),
            lambda removed: self.status.set(f'Отключено: {len(removed)}. Архивы сохранены.'))

    def add_chat(self):
        value = self.add_id.get()
        from core import thread_id
        def add():
            tid = thread_id(value)
            existing = self.store.registry()['chats'].get(tid)
            if existing and not existing.get('connection_pending'):
                self.refresh()
                self.reveal_chats([tid])
                self.status.set('Чат уже подключён. Его настройки сохранены.')
                return
            self.connect_selected([tid])
        self.guard(add)

    def sync_all(self):
        if self.source_error:
            self.status.set('Синхронизация недоступна. Проверьте базу Codex.')
            return
        def sync():
            errors = []
            unavailable = 0
            processed = 0
            rows = self.store.connected_chats()
            for index, (tid, row) in enumerate(rows.items(), 1):
                if self.stop_dispatch.is_set():
                    return processed, unavailable, errors
                self.report_progress(index, len(rows), row.get('title', tid), 'Проверка архива')
                try:
                    self.store.sync(tid)
                    processed += 1
                except TranscriptUnavailable:
                    unavailable += 1
                except Exception as exc:
                    errors.append(tid + ': ' + str(exc))
            return processed, unavailable, errors
        def done(result):
            processed, unavailable, errors = result
            failed = unavailable + len(errors)
            text = (f'Не удалось обновить архивов: {failed}. Успешно обработано: {processed}. '
                    f'Исходные переписки недоступны: {unavailable}; ошибок: {len(errors)}.' if failed else
                    f'Архивы обработаны: {processed}.')
            if errors:
                text += ' Первая ошибка: ' + errors[0][:240] + ('…' if len(errors[0]) > 240 else '')
            self.status.set(text)
        self.run(sync, done)

    def pick_chats(self):
        if self.busy:
            self.status.set('Дождитесь завершения текущей операции.')
            return
        picker = ChatPicker(self, self.store.connection_catalog())
        self.wait_window(picker)
        if picker.result:
            self.connect_selected(picker.result)

    def connect_selected(self, ids):
        if self.source_error:
            self.status.set('Подключение недоступно. Проверьте базу Codex.')
            return
        if self.busy:
            self.status.set('Дождитесь завершения текущей операции.')
            return
        if not ids:
            return
        if not messagebox.askyesno('Подключить выбранные чаты',
            f'Подключить выбранные чаты: {len(ids)}?\n'
            'Чаты из списка защиты будут пропущены. Включатся История, Мемо, Заметки, '
            'Автовозврат.\n'
            'Также включатся живой счётчик и сообщения-напоминания при 90% (порог можно изменить).\n'
            'Глобальный размер окна сохраняется. '
            'Недоступные архивы будут пропущены. Новые чаты потребуют повторного нажатия; '
            'настройки уже подключённых чатов сохранятся.\n\n'
            'Продолжить?', parent=self):
            return
        if not configured_hook(self.hook_path.get(), self.hook_command(), include_warnings=True) and not self.install():
            return
        previous = self.tree.selection()
        original_input = self.add_id.get()
        def done(result):
            reveal = result['connected'] or result.get('existing') or previous
            if reveal:
                self.reveal_chats(reveal)
            else:
                self.tree.selection_remove(*self.tree.selection())
            if result['connected'] and len(ids) == 1 and self.add_id.get() == original_input and original_input.strip().endswith(ids[0]):
                self.add_id.delete(0, 'end')
            self.status.set(f"Подключено: {len(result['connected'])}; защищённых пропущено: "
                f"{len(result['protected'])}; ошибок: {len(result['errors'])}. Доверие к хуку проверяется отдельно.")
            self.status.set(self.status.get() + f" Недоступных архивов пропущено: {len(result['unavailable'])}.")
            if result.get('existing'):
                self.status.set(self.status.get() + f" Уже подключено: {len(result['existing'])}.")
            if result['errors']:
                self.text_window('Ошибки подключения — остальные чаты обработаны', '\n'.join(result['errors']))
        self.run(lambda: self.store.connect_selected(ids, progress=self.report_progress, new_only=True), done)

    def periodic(self):
        if not self.busy and not self.selecting_source and not self.updates.installing:
            self.refresh()
            if not self.source_error and self.store.connected_chats():
                self.sync_all()
        self.after(30000, self.periodic)

    def open_file(self, name):
        tid = self.selected()
        path = self.store.folder(tid)
        if name:
            path /= name
        if not path.exists():
            raise ValueError('Архив ещё не создан; обновите чат.')
        if name == 'history.md':
            with committed_view(self.store, tid, name) as history:
                text = history.read()
            self.text_window('История чата — UTF-8', text)
            return
        open_document(path)

    def import_doc(self):
        tid = self.selected()
        which = simpledialog.askstring('Импорт', 'Куда сохранить: memo или notes?', parent=self)
        if which not in ('memo', 'notes'):
            return
        path = filedialog.askopenfilename(parent=self, filetypes=[('Текст UTF-8', '*.md *.txt')])
        if not path:
            return
        content = Path(path).read_text(encoding='utf-8-sig')
        target = self.store.document_path(tid, which)
        before = target.read_bytes()
        if before and not messagebox.askyesno('Замена документа',
                'Заменить документ выбранного чата? Сначала будет сохранена резервная копия.', parent=self):
            return
        with lock(self.store.root):
            if self.store.document_path(tid, which) != target or target.read_bytes() != before:
                raise ValueError('Документ изменился во время импорта. Проверьте его и повторите импорт.')
            if before:
                atomic(target.with_name(target.name + '.backup-' + str(time.time_ns())), before)
            atomic(target, content)
        self.status.set('Документ импортирован только в выбранный чат.')

    def text_window(self, title, text, copy=True):
        window = tk.Toplevel(self)
        window.title(title)
        window.geometry('900x620')
        text_area(window, text)
        if copy:
            def clipboard():
                self.clipboard_clear()
                self.clipboard_append(text)
            ttk.Button(window, text='Копировать для ручной отправки', command=clipboard).pack(pady=8)
        return window

    def preview(self, retrieved=None):
        tid = self.selected()
        if retrieved and self.search_thread != tid:
            raise ValueError('Результаты относятся к другому чату.')
        text = self.store.render(tid, retrieved)
        self.text_window('Предпросмотр — ничего не отправлено', text)

    def search(self):
        def start():
            tid, query = self.selected(), self.query.get()
            def done(hits):
                if self.tree.selection() != (tid,):
                    self.status.set('Выбран другой чат. Повторите поиск в нём.')
                    return
                self.search_hits, self.search_thread = hits, tid
                self.results.delete(*self.results.get_children())
                for i, m in enumerate(hits):
                    self.results.insert('', 'end', iid=str(i), values=(m['role'], m['timestamp'], m['text'][:160].replace('\n', ' ')))
                self.status.set(f'Найдено {len(hits)}; показаны первые 30 совпадений. Полные сообщения сохранены.')
            self.run(lambda: self.store.search(tid, query), done)
        self.guard(start)

    def selected_results(self):
        if self.search_thread != self.selected():
            raise ValueError('Поиск относится к другому чату.')
        return [self.search_hits[int(i)] for i in self.results.selection()]

    def view_result(self):
        selected = self.selected_results()
        if not selected:
            raise ValueError('Выберите результат поиска.')
        self.text_window('Полные исходные сообщения', '\n\n'.join(json.dumps(m, ensure_ascii=False, indent=2) for m in selected))

    def pin_result(self):
        selected = self.selected_results()
        if len(selected) != 1:
            raise ValueError('Выберите одно исходное сообщение.')
        message = selected[0]
        window = tk.Toplevel(self)
        window.title('Выделите точный фрагмент исходного сообщения')
        window.geometry('850x550')
        box = text_area(window, message['text'])
        tid = self.selected()
        def pin():
            def operation():
                if not box.tag_ranges('sel'):
                    raise ValueError('Сначала выделите текст для закладки.')
                excerpt = box.get('sel.first', 'sel.last')
                key = simpledialog.askstring('Закладка', 'ID (повтор ID обновит его цитату):', parent=window)
                if key:
                    self.store.pin_excerpt(tid, key, message, excerpt)
                    self.status.set('Точная цитата закреплена с исходным авторством.')
                    window.destroy()
            self.guard(operation)
        ttk.Button(window, text='Закрепить выделенный фрагмент', command=pin).pack(pady=8)

    def bookmarks(self):
        tid = self.selected()
        with committed_view(self.store, tid, 'bookmarks.json') as bookmarks:
            state = json.load(bookmarks)
        text = json.dumps(state['entries'], ensure_ascii=False, indent=2)
        window = self.text_window('Закладки: обновление через [[память:id]], снятие через [[забыть:id]]', text, False)
        def unpin():
            key = simpledialog.askstring('Снять закладку', 'ID закладки:', parent=window)
            if key:
                self.guard(lambda: self.store.unpin(tid, key))
        ttk.Button(window, text='Снять закладку по ID', command=unpin).pack(pady=6)

    def read_native(self):
        if self.source_config_error:
            self.status.set('Сначала выберите папку базы Codex.')
            return
        if self.pending_close:
            return
        inputs = self.pending_native_read
        if inputs is None:
            inputs = self.window.get()
        if self.busy:
            self.pending_native_read = inputs
            self.status.set('Чтение настроек Codex ожидает завершения текущей операции.')
            return
        self.pending_native_read = None
        def read():
            if self.settings is None:
                self.settings = ContextSettings(Rpc(home=self.store.home))
            return self.settings.read()
        self.run(read, lambda value: self.show_native(value, preserve_edits=inputs))

    def show_native(self, value, *, preserve_edits=None):
        if preserve_edits is None or self.window.get() == preserve_edits:
            self.window.delete(0, 'end')
            configured = value['configured']['model_context_window']
            if configured is not None:
                self.window.insert(0, f"{configured:,}".replace(',', ' '))
        configured = value['configured']['model_context_window']
        effective = value['effective'].get('model_context_window')
        self.native_info.set(f"Файл: {value['file']}\nРазмер в настройках: {configured or 'стандартный'}\n"
            f"Значение app-server: {effective or 'по умолчанию'}.")

    def save_native(self):
        if self.busy or self.pending_native_read is not None:
            raise ValueError('Дождитесь завершения операции и чтения настроек Codex перед сохранением.')
        if self.settings is None or self.settings.snapshot is None:
            raise ValueError('Сначала прочитайте настройки Codex.')
        window = parse_limit(self.window.get())
        if not messagebox.askyesno('Общие настройки Codex', f'Изменить размер окна Codex на {window or "стандартный"}?\nЭто может повлиять на новые сессии всех чатов. Существующие чаты не перезапускаются.', parent=self):
            return
        inputs = self.window.get()
        self.run(lambda: self.settings.save(window),
                 lambda value: self.show_native(value, preserve_edits=inputs))

    def reset_native(self):
        if self.busy or self.pending_native_read is not None:
            raise ValueError('Дождитесь завершения операции и чтения настроек Codex перед сбросом.')
        if self.settings is None or self.settings.snapshot is None:
            raise ValueError('Сначала прочитайте настройки Codex.')
        if messagebox.askyesno('Стандартные настройки', 'Вернуть стандартный размер окна Codex?', parent=self):
            inputs = self.window.get()
            self.run(lambda: self.settings.save(None),
                     lambda value: self.show_native(value, preserve_edits=inputs))

    def save_threshold(self):
        self.store.update(self.selected(), preparation_threshold=parse_limit(self.threshold.get()))
        self.show_selected()

    def refresh_live_counter(self):
        try:
            tid = self.selected()
            record = load_warning_state(self.store.root)['chats'].get(tid, {})
            text = counter_text(record.get('observation'))
            if record.get('status') and record.get('observation', {}).get('available'):
                label = {'sent': 'отправлено', 'not_started': 'отложено', 'ambiguous': 'доставка не подтверждена',
                    'dispatching': 'отправляется'}.get(record['status'], record['status'])
                text += '\nНапоминание: ' + label + '. ' + record.get('detail', '')
            if self.warning_error:
                text += '\nОшибка наблюдения: ' + self.warning_error
            self.live_counter.set(text)
        except ValueError:
            self.live_counter.set('Выберите подключённый чат; живое наблюдение пока недоступно.')
        except Exception as exc:
            self.live_counter.set('Ошибка живого счётчика: ' + str(exc))

    def save_context_warning(self, all_chats=False):
        if self.busy:
            raise ValueError('Дождитесь завершения текущей операции перед изменением предупреждений.')
        percent = parse_limit(self.warning_percent.get())
        enabled = self.warning_enabled.get()
        ids = list(self.store.connected_chats()) if all_chats else [self.selected()]
        if all_chats and not messagebox.askyesno('Предупреждения во всех чатах',
                f'Применить: включено={enabled}, порог={percent}% для {len(ids)} чатов?\nНапоминания передаются агенту через доверенные хуки Codex.', parent=self):
            return
        self.store.configure_context_warnings(ids, enabled, percent)
        self.warning_refresh.set()
        self.status.set('Настройки сохранены. Проверьте доверие к хукам на вкладке «Хуки и памятка».')

    def save_restore_limit(self):
        value = parse_limit(self.restore_limit.get())
        self.store.update(self.selected(), limit=value)
        self.status.set('Лимит возврата сохранён.')

    def hook_command(self):
        if not getattr(sys, 'frozen', False) and sys.platform == 'win32':
            raise ValueError('Установка хука доступна в собранном EXE. Исходный режим не меняет hooks.json.')
        exe = hook_executable()
        if not exe.exists():
            raise ValueError('Не найден launcher ContextKeeperHook; запустите установщик для своей платформы.')
        relocation = exe.parent / 'relocation.json'
        if relocation.exists():
            previous = Path(read_json(relocation)['previous_install'])
            try:
                if (previous / exe.name).samefile(exe) and (previous / 'data').samefile(self.store.root):
                    legacy = command(previous / exe.name, previous / 'data', self.store.home, resolve_paths=False)
                    if configured_hook(self.hook_path.get(), legacy):
                        return legacy
            except OSError:
                pass
        return command(exe, self.store.root, self.store.home)

    def install(self):
        cmd = self.hook_command()
        path = Path(self.hook_path.get())
        if not messagebox.askyesno('Подключение Keeper',
                f'Добавить в {path} восстановление и два хука напоминаний?\n'
                'Предыдущие настройки сохранятся в резервной копии.', parent=self):
            return False
        install_hook(path, cmd, include_warnings=True)
        self.hook_state.set('Проверьте доверие к SessionStart, UserPromptSubmit и PostToolUse в /hooks.')
        self.status.set('Хуки Keeper настроены.')
        return True

    def check_hook(self):
        cmd = self.hook_command()
        def checked(response):
            self.hook_state.set('Возврат: ' + runtime_hook_status(response, cmd)
                                + '\nНапоминания: ' + warning_hook_status(response, cmd))
        self.run(lambda: Rpc(home=self.store.home).call('hooks/list', {}), checked)

    def uninstall(self):
        cmd = self.hook_command()
        path = Path(self.hook_path.get())
        if messagebox.askyesno('Отключение Keeper', f'Удалить обработчики Keeper из {path}?', parent=self):
            remove_hook(path, cmd, include_warnings=True)
            self.hook_state.set('Хуки Keeper удалены из выбранного файла.')
            self.status.set('Обработчики Keeper удалены.')
