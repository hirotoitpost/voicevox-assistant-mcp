"""VOICEVOX と再生は差し替えて確かめる(エンジンが動いていなくてよい)。"""

from __future__ import annotations

import base64
import io
import random
import time
import wave

import pytest

from voicevox_assistant import engine, hook, hub, player


def _wav(seconds: float = 0.05) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"\0\0" * int(24000 * seconds))
    return buf.getvalue()


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> dict[str, list]:
    calls: dict[str, list] = {"synth": [], "play": []}
    monkeypatch.setattr(
        engine, "speakers",
        lambda: [
            {"id": 99, "name": "青山龍星", "style": "しっとり"},
            {"id": 47, "name": "ナースロボ＿タイプＴ", "style": "ノーマル"},
            {"id": 2, "name": "四国めたん", "style": "ノーマル"},
            {"id": 0, "name": "四国めたん", "style": "あまあま"},
        ],
    )
    calls["params"] = []

    calls["endings"] = []

    def synth(
        text: str, speaker: int, speed: float = 1.0, pitch: float = 0.0, intonation: float = 1.0, ending: float = 0.0
    ) -> bytes:
        calls["endings"].append(ending)
        calls["synth"].append((text, speaker))
        calls["params"].append((speed, pitch, intonation))
        return _wav()

    monkeypatch.setattr(engine, "synthesize", synth)
    monkeypatch.setattr(player, "play_file", lambda path: calls["play"].append(path))
    monkeypatch.setattr(player, "stop_sound", lambda: None)
    for name in ("PRESET", "STYLE", "SPEED", "PITCH", "INTONATION", "ENDING"):
        monkeypatch.delenv(f"VOICE_ASSISTANT_{name}", raising=False)
    return calls


def _wait(p: player.Player) -> None:
    deadline = time.monotonic() + 5
    while p.busy and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.05)


def test_speak_reads_each_sentence(calls: dict[str, list]) -> None:
    h = hub.Hub()
    res = h.handle({"action": "speak", "text": "**完了しました。** テストは全て通っています。"})
    assert res["ok"] and "2文" in res["message"]
    _wait(h.player)
    assert calls["synth"] == [("完了しました。", 99), ("テストは全て通っています。", 99)]
    assert len(calls["play"]) == 2


def test_voice_change_and_unknown(calls: dict[str, list]) -> None:
    h = hub.Hub()
    h.handle({"action": "voice", "preset": "android"})
    h.handle({"action": "speak", "text": "了解しました。"})
    _wait(h.player)
    assert calls["synth"] == [("了解しました。", 47)]
    with pytest.raises(ValueError):
        h.handle({"action": "voice", "preset": "unknown"})


def test_filler_respects_quiet_and_gap(calls: dict[str, list]) -> None:
    h = hub.Hub()
    assert h.handle({"action": "filler", "text": "順調です。", "min_gap": 25})["spoken"] is True
    _wait(h.player)
    assert h.handle({"action": "filler", "text": "順調です。", "min_gap": 25})["spoken"] is False  # 話したばかり
    h.last_said = 0.0
    h.handle({"action": "quiet", "on": True})
    assert h.handle({"action": "filler", "text": "順調です。"})["spoken"] is False


def test_resolve_speaker_fallback() -> None:
    assert player.resolve_speaker(player.PRESETS["voidoll"], []) == 89


def test_hook_choose() -> None:
    class Always(random.Random):
        def random(self) -> float:
            return 0.0

    rng = Always()
    text, gap = hook.choose({"hook_event_name": "UserPromptSubmit"}, rng)  # type: ignore[misc]
    assert text in hook.ACK and gap == 0
    text, gap = hook.choose(
        {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "uv run pytest -q"}}, rng
    )  # type: ignore[misc]
    assert text in hook.BY_KIND["test"] + hook.GENERIC and gap > 0
    assert hook.choose({"hook_event_name": "PreToolUse", "tool_name": "mcp__voice-assistant__speak"}, rng) is None
    assert hook.choose({"hook_event_name": "Stop"}, rng) is None


def test_split_and_clean() -> None:
    assert engine.split_sentences("[リンク](https://x) を見て。`code` です！") == ["リンク を見て。", "code です！"]


def test_hook_alert(monkeypatch: pytest.MonkeyPatch) -> None:
    assert hook.alert({"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion"}) in hook.QUESTION
    assert hook.alert({"hook_event_name": "PreToolUse", "tool_name": "ExitPlanMode"}) in hook.PLAN
    assert hook.alert({"hook_event_name": "PreToolUse", "tool_name": "Bash"}) is None
    perm = {"hook_event_name": "Notification", "notification_type": "permission_prompt"}
    assert hook.alert(perm) in hook.PERMISSION
    legacy = {"hook_event_name": "Notification", "message": "Claude needs your permission to use Bash"}
    assert hook.alert(legacy) in hook.PERMISSION
    idle = {"hook_event_name": "Notification", "notification_type": "idle_prompt"}
    assert hook.alert(idle) is None  # 既定は無効
    monkeypatch.setenv("VOICE_ASSISTANT_IDLE_ALERT", "on")
    assert hook.alert(idle) in hook.IDLE
    monkeypatch.setenv("VOICE_ASSISTANT_PERMISSION_ALERT", "off")
    assert hook.alert(perm) is None


def test_alert_is_queued_while_busy_but_not_in_quiet(calls: dict[str, list]) -> None:
    h = hub.Hub()
    h.handle({"action": "speak", "text": "一文目です。"})
    assert h.handle({"action": "alert", "text": "許可をお願いします。"})["spoken"] is True  # 話し中でも並べる
    _wait(h.player)
    assert [t for t, _ in calls["synth"]] == ["一文目です。", "許可をお願いします。"]
    h.handle({"action": "quiet", "on": True})
    assert h.handle({"action": "alert", "text": "許可をお願いします。"})["spoken"] is False


def test_character_presets_resolve_by_name() -> None:
    voices = [{"id": 8, "name": "春日部つむぎ", "style": "ノーマル"}, {"id": 2, "name": "四国めたん", "style": "ノーマル"}]
    assert player.resolve_speaker(player.get_preset("Tsumugi")[1], voices) == 8
    assert player.resolve_speaker(player.get_preset("metan")[1], voices) == 2
    assert player.resolve_speaker(player.PRESETS["kiritan"], []) == 108


def test_voice_tuning_style_speed_pitch_intonation(calls: dict[str, list]) -> None:
    h = hub.Hub()
    res = h.handle({"action": "voice", "preset": "metan", "style": "あまあま", "speed": 1.3, "pitch": -0.05, "intonation": 0.8})
    assert res["ok"] and "あまあま" in res["message"]
    h.handle({"action": "speak", "text": "了解しました。"})
    _wait(h.player)
    assert calls["synth"] == [("了解しました。", 0)]
    assert calls["params"] == [(1.3, -0.05, 0.8)]
    status = h.handle({"action": "status"})
    assert status["tuning"] == {"style": "あまあま", "speed": 1.3, "pitch": -0.05, "intonation": 0.8}
    assert status["styles"] == ["ノーマル", "あまあま"]


def test_voice_tuning_keeps_adds_and_resets(calls: dict[str, list]) -> None:
    h = hub.Hub()
    h.handle({"action": "voice", "preset": "metan", "speed": 1.3})
    h.handle({"action": "voice", "pitch": 0.05})  # 声を変えなければ、調整は重なる
    assert h.tuning == {"speed": 1.3, "pitch": 0.05}
    h.handle({"action": "speak", "text": "一つ目です。", "preset": "android"})  # 名指しの声には重ねない
    _wait(h.player)
    assert calls["params"][-1] == (1.1, 0.0, 1.0)
    h.handle({"action": "voice", "preset": "jarvis"})  # 声を変えると外れる
    assert h.tuning == {}
    h.handle({"action": "voice", "preset": "jarvis", "speed": 1.2})
    h.handle({"action": "voice", "reset": True})
    assert h.tuning == {} and h.preset == "jarvis"


def test_voice_tuning_rejects_bad_values(calls: dict[str, list]) -> None:
    h = hub.Hub()
    with pytest.raises(ValueError, match="speed"):
        h.handle({"action": "voice", "speed": 3})
    with pytest.raises(ValueError, match="ツンツン"):
        h.handle({"action": "voice", "preset": "metan", "style": "ツンツン"})  # エンジンに無いスタイル
    assert h.preset == "jarvis" and h.tuning == {}


def test_voice_tuning_from_env(calls: dict[str, list], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOICE_ASSISTANT_PRESET", "metan")
    monkeypatch.setenv("VOICE_ASSISTANT_STYLE", "あまあま")
    monkeypatch.setenv("VOICE_ASSISTANT_SPEED", "1.2")
    h = hub.Hub()
    h.handle({"action": "speak", "text": "了解しました。"})
    _wait(h.player)
    assert calls["synth"] == [("了解しました。", 0)]
    assert calls["params"] == [(1.2, 0.0, 1.0)]
    monkeypatch.setenv("VOICE_ASSISTANT_PITCH", "0.5")  # 範囲の外なら調整なしで動く
    broken = hub.Hub()
    assert broken.tuning == {} and "pitch" in (broken.tuning_error or "")


def _query(interrogative: bool = False) -> dict:
    moras = [{"pitch": p, "vowel_length": 0.1} for p in (5.8, 5.8, 5.8, 0.0, 5.8)]
    return {"accent_phrases": [{"moras": moras, "is_interrogative": interrogative}]}


def test_soften_ending_lowers_the_last_morae() -> None:
    query = _query()
    engine.soften_ending(query, 1.0)
    first, a, b, unvoiced, last = query["accent_phrases"][0]["moras"]
    assert first["pitch"] == 5.8 and unvoiced["pitch"] == 0.0
    assert 5.8 > a["pitch"] > b["pitch"] > last["pitch"]
    assert last["vowel_length"] > 0.1 and a["vowel_length"] == 0.1


def test_soften_ending_keeps_questions_and_zero() -> None:
    for query, strength in ((_query(interrogative=True), 1.0), (_query(), 0.0)):
        before = str(query)
        engine.soften_ending(query, strength)
        assert str(query) == before


def test_ending_tuning_reaches_the_engine(calls: dict[str, list]) -> None:
    h = hub.Hub()
    h.handle({"action": "voice", "ending": 0.6})
    h.handle({"action": "speak", "text": "了解しました。"})
    _wait(h.player)
    assert calls["endings"] == [0.6]
    with pytest.raises(ValueError, match="ending"):
        h.handle({"action": "voice", "ending": 2})


def test_polite_questions_end_with_a_question_mark() -> None:
    text = "完了しました。いかがでしょうか。許可をいただけますか。続けますか？そうですか。静かに。"
    assert engine.split_sentences(text) == [
        "完了しました。", "いかがでしょうか？", "許可をいただけますか？", "続けますか？", "そうですか。", "静かに。",
    ]


def test_wav_levels_follow_the_loudness() -> None:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        for value in (0, 1000, 4000):  # 0.1秒ずつ
            w.writeframes(value.to_bytes(2, "little") * 2400)
    assert player.wav_levels(buf.getvalue()) == [0.0, 0.0, 0.25, 0.25, 1.0, 1.0]
    assert player.wav_levels(_wav()) == [0.0]  # 無音でも割り算で落ちない


def test_now_tells_the_sentence_being_played(calls: dict[str, list], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "synthesize", lambda *args, **kwargs: _wav(0.4))
    h = hub.Hub()
    assert h.handle({"action": "now"}) == {"ok": True, "speaking": False}
    h.handle({"action": "speak", "text": "一文目です。二文目です。"})
    seen: list[dict] = []
    deadline = time.monotonic() + 5
    while h.player.busy and time.monotonic() < deadline:
        res = h.handle({"action": "now", "seen": seen[-1]["id"] if seen else None})
        if "text" in res:  # 受け取り済みの文は省かれる
            seen.append(res)
        time.sleep(0.02)
    assert [r["text"] for r in seen] == ["一文目です。", "二文目です。"]
    assert seen[0]["id"] != seen[1]["id"] and seen[0]["seconds"] == 0.4 and len(seen[0]["levels"]) == 8
    assert h.handle({"action": "now"})["speaking"] is False


def test_now_marks_fillers(calls: dict[str, list], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "synthesize", lambda *args, **kwargs: _wav(0.3))
    h = hub.Hub()
    seen: list[dict] = []
    for req in ({"action": "filler", "text": "なるほど。"}, {"action": "speak", "text": "答えです。"}):
        h.handle(req)
        deadline = time.monotonic() + 5
        while h.player.busy and time.monotonic() < deadline:
            res = h.handle({"action": "now", "seen": seen[-1]["id"] if seen else None})
            if "text" in res:
                seen.append(res)
            time.sleep(0.02)
    # 相槌の文にだけ filler が付く(キャラのアプリが相槌のポーズに替える)
    assert [(r["text"], r.get("filler", False)) for r in seen] == [("なるほど。", True), ("答えです。", False)]


def test_now_clears_when_stopped(calls: dict[str, list], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "synthesize", lambda *args, **kwargs: _wav(3))
    h = hub.Hub()
    h.handle({"action": "speak", "text": "長い文です。"})
    time.sleep(0.3)
    assert h.handle({"action": "now"})["speaking"] is True
    h.handle({"action": "stop"})
    _wait(h.player)
    assert h.handle({"action": "now"})["speaking"] is False


def test_audio_gives_the_wav_being_played(calls: dict[str, list], monkeypatch: pytest.MonkeyPatch) -> None:
    sound = _wav(1)
    monkeypatch.setattr(engine, "synthesize", lambda *args, **kwargs: sound)
    h = hub.Hub()
    assert h.handle({"action": "audio", "id": "x"})["ok"] is False  # 何も流れていない
    h.handle({"action": "speak", "text": "鳴らす文です。"})
    deadline = time.monotonic() + 5
    while "id" not in (now := h.handle({"action": "now"})) and time.monotonic() < deadline:
        time.sleep(0.02)
    res = h.handle({"action": "audio", "id": now["id"]})
    assert res["ok"] is True and res["id"] == now["id"] and base64.b64decode(res["wav"]) == sound
    assert h.handle({"action": "audio", "id": "other"})["ok"] is False  # もう次の文になった
    assert "audio" not in repr(h.player.now)  # ログなどに WAV を出さない
    h.handle({"action": "stop"})
    _wait(h.player)
