# voicevox-assistant-mcp

English | [日本語](docs/README_jp.md)

A voice assistant for [Claude Code](https://claude.com/claude-code) that reads out a **short spoken summary**
of each reply with [VOICEVOX](https://voicevox.hiroshiba.jp/).
Like JARVIS or an anime android, it tells you only the conclusion in a calm voice, and drops an occasional
acknowledgement or progress report while it works.

> **Disclaimer:** This is an independent, personal project. It is not affiliated with, endorsed by, or
> officially connected to the VOICEVOX developers, the voice characters' rights holders, or Anthropic.

## Features

| Status | Feature |
|--------|---------|
| ✅ | Reads a 1–3 sentence summary of every reply (no paths, code, URLs or boilerplate) |
| ✅ | Acknowledges each request ("承知しました" — "Understood") |
| ✅ | Random fillers and progress reports while working, matched to the tool ("Running the tests") |
| ✅ | Tells you when it is waiting for you: permission prompts, questions, plan approval |
| ✅ | Four voice presets (JARVIS-like butler, android, operator, robot) |
| ✅ | Quiet mode (stops speech and fillers) |
| ✅ | No overlapping voices across sessions and windows (one player per machine) |
| ✅ | Plays the first sentence while synthesizing the next |

Speech is in Japanese by default; Claude is told to speak in the user's language.

## How it works

```
Claude Code ──(stdio)── MCP server ─┐
Claude Code ──(stdio)── MCP server ─┼─ HTTP 127.0.0.1:38121 ─→ hub (first server started) ─→ VOICEVOX
hooks (fillers) ────────────────────┘                             │                         127.0.0.1:50021
                                                                    └─→ speakers (winsound)
```

- **Claude writes the summary itself.** The MCP server's instructions tell Claude to call `speak` at the end
  of every reply with an ear-friendly summary in a JARVIS-like tone.
- **Hub:** the first MCP server to start listens on 127.0.0.1; other servers and the hooks send to it.
  When it exits, the next server that needs to speak takes over.
- **Fillers:** the hook only picks a phrase and posts it to the hub, then exits immediately, so Claude is
  never slowed down. The hub skips a filler while speaking, in quiet mode, or right after speaking.
  `speak` interrupts fillers.
- **Waiting alerts:** when Claude asks a question (`AskUserQuestion`), asks to approve a plan
  (`ExitPlanMode`) or shows a permission prompt (`Notification`), it always says so — queued
  after current speech, never throttled, silent only in quiet mode.

- **Now speaking:** `POST http://127.0.0.1:38121/` with `{"action": "now"}` returns the sentence being played,
  the elapsed time and a loudness curve (0–1 every 0.05 s), so a desktop character can move its mouth in sync.
  Pass the last `id` as `seen` to skip the parts you already have. A filler from the hook carries `"filler": true`.
  `{"action": "audio", "id": "<id>"}` returns that sentence's WAV (base64) while it is playing, so another device can play it too.

## Requirements

- **Windows** (playback uses `winsound`)
- **Python**: 3.11 or higher (uv provides it)
- **[uv](https://docs.astral.sh/uv/)**
- **VOICEVOX**: installed. The app does not have to be open (see [Starting VOICEVOX](#starting-voicevox))
- **Claude Code** (CLI or the VS Code extension)

## Installation (user-wide, available in every project)

### 1. Install the commands

```powershell
uv tool install git+https://github.com/hirotoitpost/voicevox-assistant-mcp
```

This puts `voicevox-assistant-mcp` (MCP server) and `voicevox-assistant-hook` (fillers) in `~/.local/bin`.

### 2. Register the MCP server for your user

```powershell
claude mcp add --scope user voice-assistant -- voicevox-assistant-mcp
```

If you only use the VS Code extension and have no `claude` command, use the bundled binary:
`%USERPROFILE%\.vscode\extensions\anthropic.claude-code-<version>-win32-x64\resources\native-binary\claude.exe`

### 3. Add the hooks and permission

Add to `~/.claude/settings.json` (merge into existing `permissions` / `hooks` if present):

```json
{
  "permissions": {
    "allow": ["mcp__voice-assistant"]
  },
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [{ "type": "command", "command": "voicevox-assistant-hook", "timeout": 3 }] }
    ],
    "PreToolUse": [
      {
        "matcher": "*",
        "hooks": [{ "type": "command", "command": "voicevox-assistant-hook", "timeout": 3 }]
      }
    ],
    "Notification": [
      { "hooks": [{ "type": "command", "command": "voicevox-assistant-hook", "timeout": 3 }] }
    ]
  }
}
```

Without the permission entry, Claude Code asks before every spoken summary.

### 4. Restart

Restart Claude Code (in VS Code: "Developer: Reload Window").

### Update / uninstall

On Windows, files in use cannot be replaced: **close every Claude Code session and VS Code window
first** (the MCP server is running), then update from a separate terminal.


```powershell
uv tool upgrade voicevox-assistant-mcp    # update, then restart
uv tool uninstall voicevox-assistant-mcp  # also run: claude mcp remove voice-assistant, and remove the hooks
```

## Usage

Just talk to Claude.

- "静かに" / "be quiet" → stops speech and fillers. "読み上げ再開" / "resume speaking" turns them back on
- "アンドロイドの声にして" / "use the android voice" → changes the voice

### Voice presets

| Preset | Voice |
|---|---|
| `jarvis` (default) | VOICEVOX:青山龍星 (しっとり) — calm butler |
| `android` | VOICEVOX:ナースロボ＿タイプＴ (ノーマル) |
| `announce` | VOICEVOX:No.7 (アナウンス) — cool operator |
| `voidoll` | VOICEVOX:Voidoll (ノーマル) |
| `tsumugi` | VOICEVOX:春日部つむぎ (ノーマル) |
| `metan` | VOICEVOX:四国めたん (ノーマル) |
| `zundamon` | VOICEVOX:ずんだもん (ノーマル) |
| `himari` | VOICEVOX:冥鳴ひまり (ノーマル) |
| `sora` | VOICEVOX:九州そら (ノーマル) |
| `hau` | VOICEVOX:雨晴はう (ノーマル) |
| `ritsu` | VOICEVOX:波音リツ (ノーマル) |
| `zunko` | VOICEVOX:東北ずん子 (ノーマル) |
| `kiritan` | VOICEVOX:東北きりたん (ノーマル) |
| `itako` | VOICEVOX:東北イタコ (ノーマル) |

Follow each character's terms of use: credit "VOICEVOX:(character name)" when publishing recorded audio.

### MCP tools

| Tool | Description |
|---|---|
| `speak(text, preset?, interrupt?)` | Speak a summary (returns immediately) |
| `stop_speaking()` | Stop speaking and clear the queue |
| `set_quiet(on)` | Toggle quiet mode |
| `set_voice(preset?, style?, speed?, pitch?, intonation?, ending?, reset?)` | Change or tune the default voice (see below) |
| `voice_presets()` | Presets, current state and engine status |

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `VOICEVOX_URL` | `http://127.0.0.1:50021` | VOICEVOX engine URL |
| `VOICEVOX_AUTOSTART` | `on` | `off` never starts the engine; open the VOICEVOX app yourself |
| `VOICEVOX_ENGINE_PATH` | (found from the installation) | Path of `vv-engine\run.exe` |
| `VOICE_ASSISTANT_PRESET` | `jarvis` | Default voice |
| `VOICE_ASSISTANT_STYLE` | (preset's) | Style of the default voice's speaker, e.g. `あまあま` for `metan` |
| `VOICE_ASSISTANT_SPEED` | (preset's, mostly `1.1`) | Speed, `0.5`–`2.0` |
| `VOICE_ASSISTANT_PITCH` | (preset's, mostly `0`) | Pitch, `-0.15`–`0.15` |
| `VOICE_ASSISTANT_INTONATION` | `1.0` | Intonation strength, `0`–`2.0` |
| `VOICE_ASSISTANT_ENDING` | `0` | How much sentence endings fall, `0`–`1.0` (about `0.6` sounds calm; questions are unaffected) |
| `VOICE_ASSISTANT_PORT` | `38121` | Hub port (127.0.0.1 only) |
| `VOICE_ASSISTANT_FILLER` | `on` | `off` disables fillers |
| `VOICE_ASSISTANT_FILLER_RATE` | `0.5` | Chance of a filler on each tool call |
| `VOICE_ASSISTANT_FILLER_GAP` | `25` | Seconds of silence required before a filler |
| `VOICE_ASSISTANT_ACK_RATE` | `0.8` | Chance of acknowledging a request |
| `VOICE_ASSISTANT_PERMISSION_ALERT` | `on` | Say so when a permission prompt appears |
| `VOICE_ASSISTANT_IDLE_ALERT` | `off` | Say so when Claude has been waiting for input (the summary already says it's done) |

Pass them to the MCP server with `claude mcp add ... -e VOICE_ASSISTANT_PRESET=android -- voicevox-assistant-mcp`,
and to the hooks with `env` in `settings.json`. If you change the port, set the same value in both.

### Starting VOICEVOX

When there is something to say and no engine answers at `VOICEVOX_URL`, the assistant starts VOICEVOX's engine
(`vv-engine\run.exe`) without any window. The first sentence comes after several seconds. The engine ends together with
the assistant. If the VOICEVOX app is already open, its engine is used and nothing is started.

- The newest installed version is found from the Windows uninstall entries and the default folders. If it is somewhere
  else, set `VOICEVOX_ENGINE_PATH`.
- CPU / GPU follows the engine mode chosen in the VOICEVOX app.
- Only a local `VOICEVOX_URL` is started.
- Other apps can prepare the engine in advance with `POST {"action": "wake"}` to the hub.

### Tuning the voice

Style, speed, pitch, intonation and ending are layered on top of the default preset. Fillers use them too.

- At runtime: `set_voice(preset="metan", style="あまあま", speed=1.2)`. Calling `set_voice(speed=1.0)` without a
  preset keeps the voice and the other settings. Changing the preset or `reset=True` drops the tuning.
- Permanently: the `VOICE_ASSISTANT_STYLE` / `SPEED` / `PITCH` / `INTONATION` / `ENDING` variables above. Invalid values are
  ignored and reported as `tuning_error` in `voice_presets`.
- `voice_presets()` shows the current `tuning` and the `styles` the current speaker has.
- `speak(preset=...)` with an explicit preset uses that preset as is, without the tuning.

## Troubleshooting

| Symptom | Check |
|---|---|
| No speech at all | `engine` in `voice_presets`: `ready`, `executable` (the engine found) and `error` (why it could not start) |
| Summaries but no fillers | Hooks in `settings.json`; is `voicevox-assistant-hook` on PATH? |
| Hub fails to start | Windows reserves some ports at 49152+ for Hyper-V. Check `netsh interface ipv4 show excludedportrange protocol=tcp` and set `VOICE_ASSISTANT_PORT` to a free port |
| Asked for permission every time | Add `mcp__voice-assistant` to `permissions.allow` |

## Limitations

- It cannot interrupt while Claude is thinking; fillers happen between tool calls
- Summary quality depends on Claude
- Playback is Windows-only (other OSes stop after synthesizing the wav)

## Development

```powershell
git clone https://github.com/hirotoitpost/voicevox-assistant-mcp.git
cd voicevox-assistant-mcp
uv sync
uv run ruff check .
uv run pytest
```

To try local code: `claude mcp add --scope user voice-assistant -- uv --directory <path> run voicevox-assistant-mcp`.
See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
