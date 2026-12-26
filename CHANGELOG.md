# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `now` marks a filler from the hook with `"filler": true`, so a desktop character can switch to a nodding pose

### Planned

- Playback on macOS / Linux
- User-defined presets and filler phrases

---

## [0.3.0] - 2026-12-22

### Added

- **Audio of the sentence being played** — `POST {"action": "audio", "id": ...}` returns the WAV (base64) of the sentence
  that `now` reports, while it plays, so another device (a phone showing the desktop character) can play it too
- **VOICEVOX starts by itself** — when there is something to say and no engine is running, only the engine is started,
  without a window, and it ends with the assistant. `VOICEVOX_AUTOSTART=off` disables it, `VOICEVOX_ENGINE_PATH` points to
  an engine in an unusual place. `POST {"action": "wake"}` starts it in advance
- **Now speaking** — `POST {"action": "now"}` to the hub returns the sentence being played and its loudness curve,
  so a desktop character can move its mouth in sync
- **Rising questions** — polite questions written with `。` (`〜ますか。`, `〜でしょうか。`) are read as questions, so the
  ending rises
- **Falling sentence endings** — `set_voice(ending=)` / `VOICE_ASSISTANT_ENDING` (`0`–`1.0`) lowers the last morae
  of each sentence and lengthens the final vowel for a calmer delivery. Questions are left as they are
- **Voice tuning** — style, speed, pitch and intonation on top of the default preset: `set_voice(style=, speed=,
  pitch=, intonation=, reset=)` at runtime, or `VOICE_ASSISTANT_STYLE` / `SPEED` / `PITCH` / `INTONATION`.
  `voice_presets` shows the current tuning and the speaker's styles
- **Character voice presets** — female characters popular in VOICEVOX videos: `tsumugi` (春日部つむぎ),
  `metan` (四国めたん), `zundamon` (ずんだもん), `himari` (冥鳴ひまり), `sora` (九州そら), `hau` (雨晴はう),
  `ritsu` (波音リツ), `zunko` (東北ずん子), `kiritan` (東北きりたん), `itako` (東北イタコ)

---

## [0.2.0] - 2026-11-20

### Added

- **Waiting alerts** — the hook always speaks when Claude waits for the user: `AskUserQuestion`
  (question), `ExitPlanMode` (plan approval) and `Notification` permission prompts. Alerts are queued
  after current speech, never throttled, and silent in quiet mode. `VOICE_ASSISTANT_PERMISSION_ALERT`
  (default on) and `VOICE_ASSISTANT_IDLE_ALERT` (default off) control the notifications
- The settings example adds a `Notification` hook

### Changed

- `VOICE_ASSISTANT_FILLER=off` now disables only fillers; waiting alerts stay on

---

## [0.1.0] - 2026-11-20

### Added

- **MCP server (`voicevox-assistant-mcp`)** — `speak`, `stop_speaking`, `set_quiet`, `set_voice`,
  `voice_presets`. Its instructions tell Claude to speak a 1–3 sentence, JARVIS-like summary of every
  reply and to skip paths, code, URLs and boilerplate
- **Filler hook (`voicevox-assistant-hook`)** — acknowledgement on `UserPromptSubmit`, random
  tool-aware progress reports on `PreToolUse`; throttled, never blocks Claude Code
- **Local hub** — the first server listens on 127.0.0.1:38121 so all sessions and hooks share one
  player; takeover when the owner exits
- **Voice presets** — `jarvis` (青山龍星 しっとり), `android` (ナースロボ＿タイプＴ), `announce` (No.7),
  `voidoll` (Voidoll); speaker ids resolved by name
- Pipelined playback (synthesize the next sentence while the current one plays)
- English and Japanese docs: README, CONTRIBUTING, SECURITY
