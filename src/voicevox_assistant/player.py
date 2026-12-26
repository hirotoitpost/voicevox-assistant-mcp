"""読み上げの順番待ちと再生。1本のスレッドで、1文目を流しながら次の文を作る。"""

from __future__ import annotations

import io
import os
import queue
import sys
import tempfile
import threading
import time
import wave
from array import array
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import engine

Speaker = int | Callable[[], int]  # 話者の ID。エンジンが止まっていて分からないときは、読む直前に引く関数


@dataclass(frozen=True)
class Preset:
    label: str
    speaker: str  # VOICEVOX の話者名
    style: str  # スタイル名
    fallback_id: int  # 名前で見つからないときの ID
    speed: float = 1.1
    pitch: float = 0.0
    intonation: float = 1.0
    ending: float = 0.0  # 語尾を下げる強さ


PRESETS: dict[str, Preset] = {
    "jarvis": Preset("落ち着いた執事(ジャービス風)", "青山龍星", "しっとり", 84, speed=1.1, pitch=-0.02),
    "android": Preset("アンドロイド(ナースロボ)", "ナースロボ＿タイプＴ", "ノーマル", 47, speed=1.1),
    "announce": Preset("冷静なオペレーター(No.7 アナウンス)", "No.7", "アナウンス", 30, speed=1.15),
    "voidoll": Preset("ロボット(Voidoll)", "Voidoll", "ノーマル", 89, speed=1.1),
    # 解説・実況動画でよく使われる女性キャラクター
    "tsumugi": Preset("春日部つむぎ", "春日部つむぎ", "ノーマル", 8),
    "metan": Preset("四国めたん", "四国めたん", "ノーマル", 2),
    "zundamon": Preset("ずんだもん", "ずんだもん", "ノーマル", 3),
    "himari": Preset("冥鳴ひまり", "冥鳴ひまり", "ノーマル", 14),
    "sora": Preset("九州そら", "九州そら", "ノーマル", 16),
    "hau": Preset("雨晴はう", "雨晴はう", "ノーマル", 10),
    "ritsu": Preset("波音リツ", "波音リツ", "ノーマル", 9),
    "zunko": Preset("東北ずん子", "東北ずん子", "ノーマル", 107),
    "kiritan": Preset("東北きりたん", "東北きりたん", "ノーマル", 108),
    "itako": Preset("東北イタコ", "東北イタコ", "ノーマル", 109),
}
DEFAULT_PRESET = "jarvis"


def get_preset(name: str | None, default: str = DEFAULT_PRESET) -> tuple[str, Preset]:
    key = (name or default or DEFAULT_PRESET).strip().lower()
    if key not in PRESETS:
        raise ValueError(f"プリセット {key!r} はありません。使えるのは {', '.join(PRESETS)} です。")
    return key, PRESETS[key]


# 声の調整(スタイル・速さ・高さ・抑揚・語尾)。プリセットの値の上に重ねる
TUNING_KEYS = ("style", "speed", "pitch", "intonation", "ending")
LIMITS = {"speed": (0.5, 2.0), "pitch": (-0.15, 0.15), "intonation": (0.0, 2.0), "ending": (0.0, 1.0)}


def parse_tuning(values: dict) -> dict:
    """調整の値を確かめて整える(空の項目は捨てる)。範囲の外ならエラー。"""
    tuning: dict = {}
    for key in TUNING_KEYS:
        value = values.get(key)
        if value is None or value == "":
            continue
        if key == "style":
            tuning[key] = str(value).strip()
            continue
        number = float(value)
        low, high = LIMITS[key]
        if not low <= number <= high:
            raise ValueError(f"{key} は {low}〜{high} の範囲で指定してください({number})。")
        tuning[key] = number
    return tuning


def tuning_from_env(environ: dict) -> dict:
    """環境変数 VOICE_ASSISTANT_STYLE / SPEED / PITCH / INTONATION / ENDING から調整を読む。"""
    return parse_tuning({key: environ.get(f"VOICE_ASSISTANT_{key.upper()}") for key in TUNING_KEYS})


def apply_tuning(preset: Preset, tuning: dict) -> Preset:
    return replace(preset, **tuning) if tuning else preset


def speaker_styles(preset: Preset, voices: list[dict]) -> list[str]:
    """その話者で使えるスタイル名(エンジンにある物)。"""
    return [v["style"] for v in voices if v["name"] == preset.speaker]


def resolve_speaker(preset: Preset, voices: list[dict]) -> int:
    """話者名・スタイル名から ID を引く(エンジンの版で ID が変わっても追える)。"""
    for v in voices:
        if v["name"] == preset.speaker and v["style"] == preset.style:
            return int(v["id"])
    return preset.fallback_id


def wav_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data)) as w:
        return w.getnframes() / float(w.getframerate() or 1)


LEVEL_STEP = 0.05  # 声の大きさを測る間隔(秒)


def wav_levels(data: bytes, step: float = LEVEL_STEP) -> list[float]:
    """step 秒ごとの声の大きさ(0〜1。その文で一番大きい所が 1)。口の動きに使う。16bit 以外なら空。"""
    with wave.open(io.BytesIO(data)) as w:
        if w.getsampwidth() != 2:
            return []
        samples = array("h", w.readframes(w.getnframes()))
        size = max(1, int(w.getframerate() * step)) * w.getnchannels()
    if sys.byteorder == "big":
        samples.byteswap()
    levels = []
    for start in range(0, len(samples), size):
        chunk = samples[start : start + size : 4]  # 間引いても大きさは変わらない
        levels.append((sum(s * s for s in chunk) / len(chunk)) ** 0.5)
    peak = max(levels, default=0.0)
    return [round(v / peak, 2) if peak else 0.0 for v in levels]


@dataclass(frozen=True)
class NowPlaying:
    """今流している文。"""

    id: str
    text: str
    seconds: float
    levels: list[float]
    started: float  # time.monotonic()
    audio: bytes = field(default=b"", repr=False)  # 流している WAV(ほかの機器でも鳴らすアプリ用。action "audio")
    filler: bool = False  # 作業中の相槌か(キャラのアプリが、相槌のときだけポーズを変えるため)


def play_file(path: Path) -> None:
    if sys.platform != "win32":
        raise RuntimeError(f"この OS では再生できません(wav は {path})。")
    import winsound

    winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


def stop_sound() -> None:
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound(None, 0)


class Player:
    def __init__(self) -> None:
        self._queue: queue.Queue[tuple[int, list[str], Speaker, float, float, float, float, bool]] = queue.Queue()
        self._generation = 0
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._tmpdir = Path(tempfile.mkdtemp(prefix="voicevox_assistant_"))
        self.last_error: str | None = None
        self.speaking = False
        self.now: NowPlaying | None = None
        self._count = 0

    @property
    def busy(self) -> bool:
        return self.speaking or not self._queue.empty()

    def say(
        self,
        sentences: list[str],
        speaker: Speaker,
        speed: float,
        pitch: float,
        interrupt: bool,
        intonation: float = 1.0,
        ending: float = 0.0,
        filler: bool = False,
    ) -> None:
        with self._lock:
            if interrupt:
                self._generation += 1
                self._drain()
                stop_sound()
            gen = self._generation
        self._queue.put((gen, sentences, speaker, speed, pitch, intonation, ending, filler))
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="voicevox-assistant", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._generation += 1
            self._drain()
        stop_sound()

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass

    def _cancelled(self, gen: int) -> bool:
        return gen != self._generation

    def _run(self) -> None:
        while True:
            gen, sentences, speaker, speed, pitch, intonation, ending, filler = self._queue.get()
            if self._cancelled(gen):
                continue
            self.speaking = True
            try:
                self._play_all(gen, sentences, speaker, speed, pitch, intonation, ending, filler)
                self.last_error = None
            except Exception as exc:  # noqa: BLE001 - 裏のスレッドなので落とさずに覚えておく
                self.last_error = str(exc)
            finally:
                self.now = None
                self.speaking = False

    def _play_all(
        self,
        gen: int,
        sentences: list[str],
        speaker: Speaker,
        speed: float,
        pitch: float,
        intonation: float = 1.0,
        ending: float = 0.0,
        filler: bool = False,
    ) -> None:
        if callable(speaker):
            speaker = speaker()
        ends_at = 0.0
        for i, sentence in enumerate(sentences):
            audio = engine.synthesize(
                sentence, speaker, speed=speed, pitch=pitch, intonation=intonation, ending=ending
            )
            if self._cancelled(gen):
                return
            seconds, levels = wav_seconds(audio), wav_levels(audio)
            while time.monotonic() < ends_at:
                if self._cancelled(gen):
                    return
                time.sleep(0.05)
            path = self._tmpdir / f"s{i % 2}.wav"  # 再生中のファイルは上書きしない
            path.write_bytes(audio)
            play_file(path)
            started = time.monotonic()
            self._count += 1  # 持ち主(プロセス)が替わっても重ならない ID にする
            self.now = NowPlaying(f"{os.getpid()}-{self._count}", sentence, seconds, levels, started, audio, filler)
            ends_at = started + seconds + 0.1
        while time.monotonic() < ends_at and not self._cancelled(gen):
            time.sleep(0.05)
