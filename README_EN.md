# LibreGram

**1.1.0 · AndroedCell · [GPL-3.0](LICENSE) · [Русский](README.md)**

LibreGram is an unofficial terminal client for a regular Telegram user account. It uses the Telegram API through Telethon 1.x. The interface is in Russian and supports keyboard and mouse input. A separate CLI provides JSON output for scripts.

## Install and run

Use Python 3.11 or later with `venv` and `pip`, an internet connection and a UTF-8 terminal. Target platforms include Void Linux glibc, Arch Linux, Debian, Ubuntu, Fedora and Windows 10/11 x64. The main interface works over SSH and requires no systemd, X11, Wayland or desktop session. Run the installer from the repository root as your regular user.

**Linux**

```sh
./install.sh
export PATH="$HOME/.local/bin:$PATH"
libregram doctor
libregram
```

The script creates a virtual environment in `~/.local/share/libregram-venv` and a launcher in `~/.local/bin`. If a new terminal cannot find the command, add the `export` line above to your shell profile.

**Windows, PowerShell**

```powershell
.\install.ps1
```

Open a fresh terminal, run `libregram doctor`, then run `libregram`. The installer creates `%LOCALAPPDATA%\LibreGram-venv` and adds its `Scripts` directory to your user PATH.

If you already have the executable for your OS, run `./dist/libregram` or `.\dist\libregram.exe` from a terminal. The executable includes its own Python runtime.

## First sign-in

1. Register an application in [API development tools](https://my.telegram.org/apps) using [Telegram's instructions](https://core.telegram.org/api/obtaining_api_id). Use your own `API_ID` and `API_HASH`.
2. Run `libregram`. Enter these credentials only in the local interface. Choose «По номеру телефона», enter your phone number including the country code, then enter the confirmation code. Provide your two-step verification password if prompted.
3. For QR login choose «QR-код». On your phone go to Telegram → Settings → Devices → Link Desktop Device and scan the code. Restart login if it expires. Phone login works better on a small screen.
4. Select a chat with the arrow keys and press Enter. To open Saved Messages, press Ctrl+N and enter `me`. Opening recent messages marks them read. Typing sends a typing indicator.

Press F2 to add a local account alias, switch accounts or sign out. Use 1–48 letters, digits, underscores or hyphens for each alias. Only one account is active at a time. Ctrl+Q closes the client and keeps the local session.

## Navigation

Wide terminals show chats on the left with history and the editor on the right. A narrow window shows one pane at a time. The title identifies the chat. The bottom lines show connectivity, the active alias and shortcuts. In lists, use the arrow keys, scroll wheel or click an item.

| Key | Action |
| --- | --- |
| Tab | Cycle through panes after opening a chat |
| Enter | Open a chat, show actions for a selected message or send text from the editor |
| R / G / V | In history, reply, jump to the original or view an image |
| Ctrl+T | Select a forum topic or return to all topics |
| Ctrl+J | Insert a newline |
| Esc | Go back, cancel a reply or edit, or return to the previous page of chats |
| Ctrl+F | Find a chat, search the current chat or search messages globally |
| Ctrl+N | Open an @username, a known numeric ID or `me` |
| Ctrl+G | Choose a Telegram folder, all chats or the archive |
| Ctrl+P | Load the next page of chats or older messages |
| Ctrl+O | Supply a local file path and confirm sending |
| Ctrl+S / Ctrl+Q | Settings / quit |
| F1 / F2 / F3 / F4 | Help / accounts / next theme / chat actions |

Enable Vim mode in settings. In lists, j and k move the selection and h and l change panes. These keys insert letters in the editor. If your terminal intercepts a shortcut or sends the same key for Enter and Ctrl+J, remap the action in TOML.

**F4 actions** depend on the selection. You can reply, forward, copy, react, edit your own message, pin, confirm deletion for everyone, view the sender profile, open HTTP(S) links or vote in a poll. Enter an empty reaction to remove it. Chat actions include chat information, members, pinned messages and returning to the latest messages.

**Attachments.** Send photos, video and documents from local paths. History shows attachment type, filename when available and size. Select «Скачать вложение» to download and follow progress in the status line. You can leave the file on disk, preview a small image with colored block characters, play an Ogg voice note using an installed copy of `mpv`, or confirm opening an allowed file type with the system viewer. This last action needs `xdg-open` and a suitable handler on Linux.

## Groups and inline images in 1.1.0

Long histories reserve room for the editor. LibreGram distinguishes basic groups, supergroups, forums and broadcast channels. Explicit restrictions appear on the editor border. A failed rights lookup leaves the composer available. Slow mode shows a countdown and failed sends retain the draft. Type `@` followed by a username, move with the arrows and press Tab to insert or Esc to cancel. Suggestions depend on Telegram participant visibility. Ctrl+T lists up to 100 topics. Click the quoted text or use G to jump to the original when available. A single check means sent. Two checks indicate Telegram reported a read receipt.

Photos, static stickers and video thumbnails load as they become visible. Click a thumbnail or press V in history to view it full screen. Zoom with + or -, pan with arrows, reset with 0 and close with Esc. Pressing O downloads the original and opens it in the associated system application, including the actual movie for video thumbnails.

Use **Ctrl+S → Изображения и кэш** or set these top-level TOML keys before `[keys]`.

| Key | Default | Values |
| --- | --- | --- |
| `autoload` | `true` | Use `false` for manual viewing with V |
| `quality` | `320` | Thumbnail long edge in pixels, 160, 320 or 640 |
| `cache_mb` | `64` | 0–1024 MiB per account. Zero disables disk writes |
| `image_mode` | `"auto"` | Overrides include `"kitty"`, `"sixel"`, `"halfcell"`, `"unicode"` |

LibreGram uses textual-image and Pillow. Auto mode probes Sixel and Kitty support with a color half-cell fallback for xfce4-terminal and Windows Terminal. Choose Unicode for limited terminals. Linux TTY and NO_COLOR default to Unicode.

Resized previews are stored without additional encryption under `thumbnails` in the data directory. «Очистить кэш аккаунта» clears the active account cache without touching manually saved files. Preview input is limited to 8 MiB and 16 megapixels. The full-screen viewer requests up to 1280 pixels on the long edge. Protected or expiring attachments are excluded from automatic loading.

## Command line

The send commands deliver real messages. Replace the destination and file path before running them. For SSH sessions use paths on the computer running LibreGram.

```sh
libregram --help
libregram --version
libregram config
libregram doctor --json
libregram login
libregram login --account work --qr
libregram accounts
libregram accounts --use work
libregram chats --limit 20 --offset 0 --json
libregram chats --folder 1
libregram read @username
libregram read @username --before 123 --limit 10 --json
libregram send @username "Hello"
printf 'First line\nSecond line\n' | libregram send me -
libregram send-file @username ./file.png
libregram search "text"
libregram logout --account work
```

- `--account NAME` chooses a session for the command. `login` and `accounts --use` save the selection. `logout` terminates a Telegram session. Close the TUI before accessing the same session from the CLI.
- `send` reads stdin when the text is omitted or given as `-`. It removes one trailing newline and accepts up to 4096 characters. Prefer stdin for sensitive messages because command arguments can appear in shell history.
- `read` marks messages read through the latest one retrieved. `--before` excludes the supplied ID. Newer messages appear last in plain output and first in JSON. `chats`, `read` and `search` accept `--limit` from 1 to 500, with a default of 50. In `chats`, folder 0 is the main list and folder 1 is the archive.
- `--json` writes the result to stdout. Prompts and errors go to stderr. Errors return a nonzero exit code. Interactive login requires a terminal. `config` and `doctor` work offline and omit API credentials.

## Configuration

Run `libregram config` for the locations of `config.toml`, session data and downloads. LibreGram uses platformdirs and respects Linux XDG directories. Close the application before editing its TOML file. Merge the following sample into the existing tables and retain your API credentials.

```toml
theme = "plum"
vim = true

[keys]
newline = "f6"
settings = "f7"

[themes.plum]
dark = true
primary = "#c39aff"
background = "#130e1c"
surface = "#231934"
foreground = "#eee8fa"
```

Built-in themes include `libregram-dark`, `dracula`, `catppuccin-mocha`, `gruvbox`, `nord`, `tokyo-night`, `monochrome` and `light`. A Linux console with `TERM=linux` or an environment with `NO_COLOR` selects monochrome. Use a font with Cyrillic and box drawing characters. See [the sample configuration](config.example.toml) and [i18n.py](libregram/i18n.py) for action names under `[keys]`. Pick distinct shortcuts and check the result with F1.

## Privacy and limitations

- The TOML credentials and SQLite databases rely on OS user permissions. There is no additional file encryption. A [Telethon session file](https://docs.telethon.dev/en/stable/concepts/sessions.html) contains an authorization key and may include contact details. Keep application directories private. If a session leaks, revoke it from Devices in Telegram. When connected over SSH the files remain on the remote host.
- The client does not save login codes or two-step verification passwords or send telemetry. It filters terminal control characters, sanitizes download names and avoids overwriting files. Verify the source of a file before opening it. Terminal scrollback and redirected CLI output can contain private conversations.
- Private chats, groups, supergroups, channels and Saved Messages use Telegram's cloud API. Secret chats and calls are unavailable. Telegram enforces permissions and limits. Wait the indicated interval after a FloodWait response. Follow the [Telegram API Terms of Service](https://core.telegram.org/api/terms).
- The TUI fetches 40 entries per page and retains up to 120 messages for the current chat. Member lists show up to 200 entries when permitted. Voting sends one choice per submission. Clipboard integration requires OSC 52 support. Text descriptions of media remain available without color previews. External viewers and browsers open on the machine running the client, including under SSH.

## Development and builds

From the repository root, create a virtual environment. On Linux run the following commands.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install -e . --no-deps
python -m pytest
ruff check .
```

In PowerShell replace the first two lines with `py -3 -m venv .venv` and `.\.venv\Scripts\Activate.ps1`. The offline tests use Telegram mocks and Textual Pilot and require no credentials.

For a PyInstaller executable run `./build.sh` on Linux or `.\build.ps1` on Windows. Each script uses `.venv`. Check the result with `./dist/libregram --version` or `.\dist\libregram.exe --version`. For Linux compatibility [build on the oldest target glibc version](https://pyinstaller.org/en/stable/usage.html#making-gnu-linux-apps-forward-compatible).

On Linux, run `python3 scripts/measure_linux.py` to measure the native bundle in a 110×32 pseudo-terminal. The script uses temporary XDG directories, waits for the API_ID prompt, cancels login and samples ten seconds of idle time. Summed PyInstaller process RSS can count shared pages twice. These numbers do not represent a connected account.
