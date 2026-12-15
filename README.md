# Codex Context Keeper

Standalone desktop application with a Russian UI. Windows release and Debian13
desktop preview; see [LINUX.md](LINUX.md) and [VM_HANDOFF.md](VM_HANDOFF.md).
Local-only archives and
attributed bounded preservation, plus global native context configuration.
Public source distribution; no user archives or private test logs are included.

**License:** original application code is MIT; the bundled reference bridge
component is noncommercial under its own license. The complete build is **not
MIT-only**. Preserve both license files and the runtime notices in `licenses/`.

## Run

Version 0.3.19 supports context window configuration, local archives,
memo restoration and in-turn reminders. The native bridge is read-only.

On Windows, minimizing the window or clicking **×** hides it in the
notification area. Look under the arrow beside the clock for the mint
bookmark. Click it to restore Keeper. Right-click and choose **Выход** to
stop the desktop app after the current operation finishes. While hidden,
automatic sync continues. Starting the app again for the same data folder
normally restores the existing window. Use `ContextKeeper.exe --tray` to
start hidden. If Windows cannot create a tray icon, the window stays
accessible and **×** exits the app. Linux retains its normal window controls.

Missing/unreadable Codex databases leave the window open with an explicit source
error and a retry button. Saved connections/archives remain visible without
invented project membership; source-dependent sync/connect and automatic reminders
pause until a successful retry. This never creates a substitute Codex database.
Use **Папка базы Codex…** to select the Codex home containing `state_*.sqlite`.
Keeper validates it read-only, saves the GUI default in `data/gui-source.json`
and restarts its window with fresh source/native-settings state. Existing
archives/connections remain; explicit `--codex-home` wins on each launch.
External MCP and hook arguments are not silently rewritten by this GUI setting.
Archive synchronization reports processed and failed/unavailable counts;
unavailable transcripts are not presented as successfully updated. Status text
wraps to the actual window width in a reserved footer.
Run `ContextKeeper.exe` from the extracted release (or `dist/ContextKeeper.exe`
after a source build). Keep `ContextKeeperHook.exe` and
`ContextKeeperBridge.exe` beside it, with `REFERENCE-LICENSE.txt`.
Python is bundled in these executables. Codex Desktop/CLI must be installed for
native configuration operations. The default writable data directory is `data`
beside the executable. To choose another isolated store, pass `--data PATH`.
`--codex-home PATH` selects a different local metadata/configuration home both
for archive reading and for the configuration RPC child environment. This is
also used to isolate synthetic verification from actual user settings.

1. Paste an existing local Codex thread UUID or `codex://threads/UUID` and click
   **Добавить чат**. The actual metadata title is resolved read-only from the
   newest `state_*.sqlite`. Remote/cloud/ChatGPT threads are not supported.
2. Each thread gets `sanitized original title -- FULL UUID`. Later title changes
   update the displayed actual title but deliberately keep the directory stable.
   Duplicate titles cannot mix data. Memo and notes start genuinely empty.
3. **Обновить архивы** exports available originals. Automatic updates occur every
   30 seconds while the GUI is open. The source itself is never modified.
4. Open/edit memo and notes through the document buttons or import a UTF-8 file.
   Replacing an existing imported document creates a local backup.
5. Check **История**, **Мемо**, **Заметки** to choose restoration inputs.
   History means bookmarks and explicitly selected search results, NEVER the
   whole archive. Memo/notes mean whole documents; oversized ones are omitted,
   not truncated. Preview shows the exact bounded data without sending it.
6. Search returns the first 30 matching complete messages. The table excerpt is
   only a display abbreviation; **Показать выбранное** opens the whole message.
   **Закрепить цитату** preserves the exact selected substring with attribution.
   Reusing its ID updates it; **Закладки** allows unpinning. Message markers
   `[[память:id]]` and `[[забыть:id]]` are also recognized outside Markdown fences,
   quotes and indented examples, only in user/positively-final assistant messages.

## Files and completeness

- `source.jsonl`: byte-identical complete source records, including opaque
  records. Partial writer tails are deferred until their newline arrives.
- `history.jsonl` and `history.md`: available `response_item/message` originals
  in source order, including roles/timestamps/IDs/channel when available and
  attachment references. Analysis messages are not rendered or decrypted.
- `compacted-view.json`: replacement/summarized records stored separately;
  NEVER relabelled as original messages or used to create bookmarks.
- `memo.md`, `notes.md`: per-thread user-maintained documents, initially empty.
- `bookmarks.json`: attributed active entries/tombstones and parser warnings.
- `observed.json`: latest rollout token observation, explicitly possibly stale.
- `restoration-preview.txt`: whole-entry bounded selection with omission count.

The application cannot recover missing/deleted/nonlocal messages, decrypt opaque
reasoning, or copy unavailable attachment contents. Records of other types are
retained verbatim in `source.jsonl` rather than invented as conversation text.
This is a full archive of the available rollout, not a claim to possess all
historical server data. Source truncation/replacement fails closed and keeps the
old archive. Malformed complete records stop synchronization without resetting
state. The registry and derived views use atomic replacement under a writer
lease. Existing plain and Zstandard transcript copies receive only complete
new records in place. Packed appends use one checksummed frame per batch.
Keeper rechecks the Codex prefix against the saved SHA-256 even on growth.
With an unchanged verified archive it can skip rereading the archive itself.
A new Store validates the archived bytes again.

Before an append Keeper stages the suffix and rollback information in
.keeper-append in the chat folder. Leave it intact after interruption.
Until the registry commits, search, history and hooks read the previous
saved versions. The next sync checks the file identity and appended bytes and uses the
registry commit to decide whether to retain or roll back the batch.
Unexpected bytes stop recovery for manual review. Derived views can still
need temporary copies. The small OS lease file remains after process exit.
Power-loss filesystem durability is not established.

Unchanged warm archives use per-Store file signatures (identity, size and
modification/change timestamps), including derived files. A new Store always
validates cold sources. Source/derived changes invalidate the fast path. This
is local file-change detection, not protection against an adversary deliberately
rewriting files while preserving all metadata.

If the live Desktop endpoint is unavailable, the GUI and management
counter may show a separately timestamped last recorded usage from a
complete token_count event in the last 2 MiB of a plain rollout. It
appears as last_recorded with available=false. The counter itself only reports measurements. A compacted event invalidates an older reading.

## Desktop updates

Open **Обновления** in the desktop window to check GitHub, read release
notes or turn off the daily check. Only the GUI checks automatically.
The check fetches public release metadata and stores the last result locally.
On Windows the app uses the system curl.exe when available for GitHub HTTPS.
Other installations use Python’s standard HTTPS client.
It sends no chat contents, queue items, tokens or local paths.

Windows x64 portable packages support **Установить** after confirmation.
Finish active work first. Keeper checks stable releases. The updater downloads only its own
project's Windows ZIP and compares its SHA-256 with GitHub's release metadata.
This relies on GitHub and the publisher account, without an independent
signature. It checks the package contents and runs isolated GUI and MCP
startup checks. On an installation error it attempts to restore the previous
program files. A power outage or forced termination can interrupt rollback.
User data and settings are outside the package. Restart the GUI and the
MCP connection after a successful update. Source installations and Linux
use the release page for manual installation.

## Archive storage

Open **Архиватор…** to pack selected chats, selected project groups or all
connected chats. For one transcript select one chat, open **Архиватор…**,
leave **Только source.jsonl** selected and choose **Упаковать** or
**Распаковать**. The second option handles compacted-view.json alone.
Choose **Оба файла** for both Keeper copies. The management tool
archive_storage(thread_ids, action, file) accepts pack or unpack and
file values source.jsonl, compacted-view.json or both. Omitting file
keeps the previous MCP behavior of processing both files. Eligible files of at
least 1 MiB use checksummed Zstandard frames with a .zst suffix when
smaller. Existing history, search indexes, notes, memos, bookmarks
and Codex originals remain directly accessible.

Conversion verifies the decoded length and SHA-256 before switching files.
Each file commits separately. When conversion is interrupted, retry the
same operation. Conflicting copies are kept for manual review. Packed
files stay packed across sync. Unpacking requires space for a full
uncompressed copy. Use the current version for sync on packed archives.

## Context controls

**Прочитать из Codex**, **Сохранить**, and **Вернуть стандартный размер**
operate only on the user-layer model_context_window setting through
config/read and config/batchWrite. Writes use the expected version and
read back the result. Existing sessions can keep their previous window.

A context-read request made during archive work is queued once and starts when
the current operation finishes. Later edits to the input fields are preserved.
Save/reset clearly require the current operation/read to finish; they are never
silently queued or applied without their existing confirmation.

The per-thread token threshold is advisory in the window. The separate
percentage reminder is delivered by the trusted Codex hooks.

## Optional restoration hook

Windows hook commands invoke the quoted executable with PowerShell's `&`
operator. A bare quoted executable followed by `--keeper-hook` is a parser
error in PowerShell, even when direct process invocation or `cmd.exe` succeeds.
The installer recognizes only this installation's exact older command and
updates it in place with a backup, preserving other handlers and chat settings.
After the definition changes, review/trust it again in Codex; a synthetic
SessionStart check does not establish delivery during real compaction.

Choose documents and check per-thread **Автовозврат**. If the hook is missing,
the checkbox offers the explicit one-time **Установить хук…** action. The
selected hooks.json is merged without changing existing handlers and backed up.
Then review/trust the hook in Codex (`/hooks`); the read-only **Проверить
подключение (без сжатия)** button reports Codex's enabled/trust state. Neither
installation nor that status proves live delivery after compaction. The app
defaults to a USER hooks.json, not the existing project hooks.json. Removing
only this exact command preserves other entries. Paths with shell interpolation
characters are rejected.

Hook routing requires `SessionStart`, `source=compact` and exact registered
session/thread ID; unknown/disabled/protected threads produce no context.
The hook never acquires the archive writer lease, scans full histories, or writes
the preview file. It restores saved bookmarks from the last successful archive
sync and reads current memo/notes at delivery. The envelope states this freshness
boundary and the archive sync timestamp. New message markers become eligible
after the next successful explicit/GUI archive sync; the hook does not process
unsynchronized markers. Unrelated long archive work cannot block memo delivery.
Actual invocation/trust and successful delivery still depend on Codex.

When Codex supplies a transcript path, the hook verifies that it identifies
the same file as the registered source; Windows extended and ordinary path
spellings of that file are accepted, while a different or missing file fails
closed.
Optional private exclusions are loaded from
`context-keeper-protected-threads.json` in the selected Codex home: a JSON array
of thread UUID strings. Excluded chats cannot be registered or synced.
This local file must never be published. Malformed protection settings stop the
operation rather than silently disabling protection. No personal IDs are built in.
Quotes are JSON data with original attribution and an explicit untrusted-data
wrapper. Codex still transports hook output as developer context: the program
cannot change that transport's privilege; this is why stored text is explicitly
data, not trusted instructions. Selected search hits are manual-preview-only;
automatic history restoration contains active bookmarks, never entire history.
Default restoration budget is 6000 characters, configurable 1000–32000. Whole
entries are omitted visibly, never cut. Hooks require explicit configuration and trust.

## Management MCP

`ContextKeeperHook.exe --mcp-management --data <installed-data> --codex-home <home>`
exposes `list_available_chats`, `list_connected_chats`,
`connect_chats(thread_ids)`, `disconnect_chats(thread_ids)`, `organize_archives()`,
`archive_storage(thread_ids, action, file)`,
`get_context_status(thread_id)`, `configure_context_warnings(...)`,
`append_chat_note(thread_id, text)` and `save_chat_memo(thread_id, text)`. This is explicit
local administration, without authenticated per-chat caller identity. Configure
it only for trusted clients. Lists contain metadata, not transcript contents.

Use the intended connected chat’s UUID from `list_connected_chats` or its
`codex://threads/...` link. Append adds to the existing `notes.md` in UTF-8.
Save writes the complete new `memo.md` and retains changed, nonempty previous
contents in a sibling `memo.md.backup-*` file. The tools accept nonblank
text up to 32000 characters, return a save receipt and keep the chat's
restoration settings. Protected and disconnected chats cannot be edited
through these tools. No note or memo text is returned to the client.
Connection uses the same archive/registration code as the GUI and enables
preservation and reminder switches by default. Review hook trust separately.
Disconnect requires explicit IDs, backs up the registry and preserves original
Codex chats and archive folders. Reconnection restores the same archive folder
and notes, including after title changes, with an ownership check.

Archive layout is `data/archives/<project>/<chat>/`, with stable disambiguating
IDs in folder names and a separate unassigned-project folder. Registry paths
support both old flat folders and the new layout. `organize_archives` moves
existing active/disconnected archives after checking ownership, backs up the
registry, and commits each chat separately. A durable pending destination allows
recovery after an interruption between the folder move and registry publication.
It never deletes archive contents. The main registered-chat list is also grouped
by project. **Отключить всех, кроме выделенных…** supports Ctrl-selection or a
whole project folder and asks for confirmation; empty selection is rejected.
This button disconnects registrations while preserving their archive folders.
The History button reads the saved Markdown explicitly as UTF-8 and displays it
inside Keeper, without relying on Windows file associations or recoding the
archive. Folder/Memo/Notes actions retain their external-opening behavior.
Connection progress is delivered from the worker through the GUI queue: current
chat/count/stage, an animated activity bar and elapsed time remain visible.
Newly registered chats appear before archive synchronization completes, their
project folder opens, and completion reveals the connected selection. Registry
changes from another management client also refresh the open list. Manual ID
addition uses the same all-switches-enabled connection flow as the picker.
The window is resizable; normal dimensions and maximized state are remembered
in `data/window.json` on normal close and restored within screen limits.
When `relocation.json` names a previous installation, hook checks retain the
existing configured command only if both hook executable and data directory are
the same files/directories via a compatibility junction. Unrelated hooks are
not adopted or rewritten; the path-only move does not change the trust definition.

Codex setup (user-level `config.toml`; command paths must match the installation):

```toml
[mcp_servers.context_keeper_management]
command = "E:/Tools/ContextKeeper/ContextKeeperHook.exe"
args = ["--mcp-management", "--data", "E:/Tools/ContextKeeper/data"]
tool_timeout_sec = 180
```

Configuration is not proof of connection in an already-open chat. Verify the
actual tool inventory after the client's supported MCP reload/reconnect.
Official setup: https://learn.chatgpt.com/docs/extend/mcp (accessed 2026-11-01).

## Connecting chats

**Выбрать чаты…** labels connected chats and only adds new or incomplete
connections. Selecting a project preserves individual settings on existing
connections. A failed initial archive sync can be retried from the picker.
Open **Поиск в истории** for the selected chat's search results.

The picker and registered list prefer explicit assignments, exclusions and
sidebar memberships. When a local Desktop chat lacks project metadata, a
unique registered project root or a verified Codex Git worktree backlink can
supply the group. Ambiguous roots and unrelated folders stay unassigned.
Grouping never moves existing archive files. Single-chat actions require
exactly one completed connection. While a first sync is pending, the chat
can be retried from the picker and is excluded from connected-chat
operations. Imports stop if the document has changed since confirmation.
Project and individual selections are supported. Only named chats with available
plain/compressed transcripts are offered; protected entries are disabled.
Connection preserves notes, bookmarks, folders, thresholds and restoration limits,
synchronizes originals and reports partial failures per chat.
Original sources remain read-only.

## Build and verification

`build.ps1` uses .NET 9 SDK to publish a self-contained native bridge and a local
venv with pinned PyInstaller 6.22.3 for the GUI and console hook/MCP EXEs.
End users do not need Python or .NET installed for the packaged Windows app.
See [PUBLIC_REVIEW.md](PUBLIC_REVIEW.md) for the installation checks.

## Provenance and sources

The global configuration RPC is a fresh implementation. The bridge includes
WSSAWER's Task Overseer code under `bridge/Reference`. The Keeper adaptation
removes the compaction and message submission methods from `CodexContextStream.cs`.
`CodexContextSnapshot.cs` retains its original implementation. Both are
covered by LicenseRef-WSSAWER-Noncommercial-1.0, preserved in
`bridge/REFERENCE-LICENSE.txt`. Keep the license and attribution with copies.
The marker algorithm was adapted from an earlier local prototype by the same
project owner; no private prototype files or state are distributed.

Official sources accessed 2026-10-14:
- https://learn.chatgpt.com/docs/app-server — config RPC and compaction lifecycle.
- https://learn.chatgpt.com/docs/hooks — SessionStart routing, trust, developer
  context transport and additionalContextLimit.
- https://learn.chatgpt.com/docs/config-file/config-reference — native limits.

Windows notification area references (accessed 2026-12-15)
- https://learn.microsoft.com/en-us/windows/win32/shell/notification-area
- https://learn.microsoft.com/en-us/windows/win32/api/shellapi/nf-shellapi-shell_notifyiconw
- https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-trackpopupmenu

## In-turn context reminders

The desktop counter reads the optional native observer or displays the
timestamped last recorded usage. The observer never initiates a user turn.
The percentage threshold defaults to 90 and can be changed per chat.

In **Хуки и памятка** use **Установить хуки…** and review each new
handler through Codex /hooks. UserPromptSubmit checks the last valid
local token_count when submitting a message. PostToolUse checks after
a tool call, asynchronously. For a registered, enabled, unprotected
chat at or above threshold the hook supplies an additionalContext
reminder to update its memo. The window can be closed. An idle chat
waits until its next eligible event. The reminder enters model context
without starting a separate user turn.

A per-chat lease and a receipt under data/warning-hooks suppress
duplicate output for the same threshold and window. The trusted
SessionStart restoration handler re-arms delivery after a compact
event. The receipt confirms output generation only. Missing timestamps,
a missing matching plain transcript, a compacted record after the last
measurement, or no usable sample in the final 2 MiB leave the hook silent.
The hook does not retain the user prompt, arguments or output of a tool.

Reference: [Codex hooks](https://learn.chatgpt.com/docs/hooks), accessed
2026-12-15. The transcript schema is version-dependent.
