"""VOICEVOX エンジンとのやりとり(audio_query → synthesis)と、読み上げ用の文の整形。"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import OrderedDict
from typing import Any

import httpx

from .launcher import LaunchError, find_engine, is_local, launcher

DEFAULT_URL = "http://127.0.0.1:50021"
MAX_CHARS = 300
_CACHE_SIZE = 64
_ENDING_MORAE = 4  # 語尾として下げるモーラの数
_ENDING_DROP = 0.35  # ending=1.0 のときの、最後のモーラの下げ幅(対数の高さ)
_ENDING_STRETCH = 0.3  # ending=1.0 のときの、最後の母音の伸ばし方
_MIN_PITCH = 3.0
_cache: OrderedDict[tuple[str, int, float, float, float, float], bytes] = OrderedDict()
_speakers: tuple[float, list[dict[str, Any]]] | None = None
_lock = threading.Lock()


class VoiceUnavailable(RuntimeError):
    """VOICEVOX のエンジンにつながらない。"""


def engine_url() -> str:
    return (os.environ.get("VOICEVOX_URL") or DEFAULT_URL).rstrip("/")


def _client() -> httpx.Client:
    # 同じ PC なら、動いていればすぐつながる(Windows は閉じたポートの断りに2秒かかるので待たない)
    url = engine_url()
    return httpx.Client(base_url=url, timeout=httpx.Timeout(60.0, connect=0.5 if is_local(url) else 3.0))


def _ready() -> bool:
    try:
        with _client() as client:
            return client.get("/version", timeout=httpx.Timeout(3.0, connect=0.5)).is_success
    except httpx.HTTPError:
        return False


def ensure_running() -> None:
    """エンジンが動いていなければ、画面なしで起動して待つ。だめなら VoiceUnavailable。"""
    try:
        launcher.ensure(engine_url(), _ready)
    except LaunchError as exc:
        raise VoiceUnavailable(str(exc)) from exc


def status() -> dict[str, Any]:
    exe = find_engine()
    launch = {"executable": str(exe) if exe else None, "starting": launcher.starting, "error": launcher.error}
    try:
        with _client() as client:
            res = client.get("/version")
            res.raise_for_status()
            return {"ready": True, "version": res.json(), "url": engine_url(), **launch, "error": None}
    except (httpx.HTTPError, ValueError):
        return {"ready": False, "version": None, "url": engine_url(), **launch}


def speakers() -> list[dict[str, Any]]:
    """話者とスタイルの一覧(id・話者名・スタイル名)。10分覚えておく。動いていなければ空。"""
    global _speakers
    with _lock:
        if _speakers and time.monotonic() - _speakers[0] < 600:
            return _speakers[1]
    try:
        with _client() as client:
            res = client.get("/speakers")
            res.raise_for_status()
            data = res.json()
    except (httpx.HTTPError, ValueError):
        return []
    flat = [
        {"id": style["id"], "name": speaker["name"], "style": style["name"]}
        for speaker in data
        for style in speaker.get("styles", [])
        if style.get("type", "talk") == "talk"
    ]
    with _lock:
        _speakers = (time.monotonic(), flat)
    return flat


def clean_text(text: str) -> str:
    """Markdown の記号・URL を読ませない形にする。"""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"(?m)^\s*(#{1,6}|>|[-*]|\d+\.)\s+", "", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{2,}", "\n", text).strip()


def mark_question(sentence: str) -> str:
    """「〜ますか。」のような丁寧な問いかけの文末を「？」にする(エンジンが語尾を上げる)。"""
    if re.search(r"そうですか。?$", sentence):  # 「そうですか。」は相槌のことが多い
        return sentence
    return re.sub(r"((?:です|ます|ません|でした|ました|でしょう|ましょう)か)。?$", r"\1？", sentence)


def split_sentences(text: str, limit: int = 120) -> list[str]:
    """文ごとに分ける(。!?と改行)。長すぎる文は読点か limit で切る。"""
    parts: list[str] = []
    for sentence in re.split(r"(?<=[。！？!?])|\n", clean_text(text)):
        sentence = sentence.strip()
        while len(sentence) > limit:
            cut = sentence.rfind("、", 0, limit)
            cut = cut + 1 if cut > limit // 3 else limit
            parts.append(sentence[:cut])
            sentence = sentence[cut:].strip()
        if sentence:
            parts.append(mark_question(sentence))
    return parts


def soften_ending(query: dict[str, Any], strength: float) -> None:
    """文の終わりの数モーラを少しずつ低くし、最後の母音を伸ばす。疑問文はそのまま。"""
    phrases = query.get("accent_phrases") or []
    if strength <= 0 or not phrases or phrases[-1].get("is_interrogative"):
        return
    morae = [m for phrase in phrases for m in phrase["moras"]][-_ENDING_MORAE:]
    for i, mora in enumerate(morae, 1):
        if mora["pitch"] > 0:  # 0 は無声。高さは対数なので引き算でよい
            mora["pitch"] = max(_MIN_PITCH, mora["pitch"] - _ENDING_DROP * strength * i / len(morae))
    if morae:
        morae[-1]["vowel_length"] *= 1 + _ENDING_STRETCH * strength


def synthesize(
    text: str, speaker: int, speed: float = 1.0, pitch: float = 0.0, intonation: float = 1.0, ending: float = 0.0
) -> bytes:
    """1つの文を wav にする。speed は速さ、pitch は高さ、intonation は抑揚の強さ、ending は語尾の下げ方。"""
    text = clean_text(text)[:MAX_CHARS]
    if not text:
        raise ValueError("読む文がありません。")
    key = (text, speaker, round(speed, 2), round(pitch, 3), round(intonation, 2), round(ending, 2))
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    try:
        with _client() as client:
            params = {"text": text, "speaker": speaker}
            try:
                query = client.post("/audio_query", params=params)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                ensure_running()
                query = client.post("/audio_query", params=params)
            query.raise_for_status()
            body = query.json()
            body["speedScale"] = max(0.5, min(2.0, speed))
            body["pitchScale"] = max(-0.15, min(0.15, pitch))
            body["intonationScale"] = max(0.0, min(2.0, intonation))
            if not text.endswith(("、", "?", "？")):  # 読点は長い文を切った途中
                soften_ending(body, max(0.0, min(1.0, ending)))
            audio = client.post("/synthesis", params={"speaker": speaker}, json=body)
            audio.raise_for_status()
    except httpx.HTTPError as exc:
        raise VoiceUnavailable(f"VOICEVOX で読めませんでした({engine_url()}): {exc}") from exc
    with _lock:
        _cache[key] = audio.content
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return audio.content
