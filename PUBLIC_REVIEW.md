# Public release 0.3.19 installation checks

Use a fresh writable folder when trying the app for the first time.
Keep the licenses and runtime notices with the binaries.

## Windows

1. Build with `.\build.ps1` using Python 3.11 and .NET 9 SDK. Keep the three executables together in `dist`.
2. Run `.\dist\ContextKeeperHook.exe --version` and confirm the version above.
3. Open `.\dist\ContextKeeper.exe`. Check the Codex folder before adding chats.
4. Close the window with **×**. Click the bookmark icon near the clock to reopen it.
   Use the icon's **Выход** command to exit. If the icon is unavailable, the close button exits.
5. For management MCP use the command in [README.md](README.md) with the same data directory.
   Reload the MCP in Codex after upgrading. Check that the server advertises ten tools.
6. Review permissions before trusting the hooks. Reminder delivery requires matching chat
   registration, an eligible event and readable usage data.

## Linux

Follow [LINUX.md](LINUX.md) for the Debian desktop preview.
The Windows tray controls are specific to Windows.
