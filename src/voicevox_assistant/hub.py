"""
声の窓口(ハブ)。PC 全体で1つだけが再生を受け持ち、声が重ならないようにする。

- 最初に起動した MCP サーバーが 127.0.0.1:VOICE_ASSISTANT_PORT(既定 38121)で待ち受ける
- ほかのセッションの MCP サーバーや、フック(相槌)は、そこへ POST する
- 持ち主が終わったら、次に話そうとしたサーバーが持ち主を引き継ぐ
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

from . import engine
from .player import (
    LEVEL_STEP,
    PRESETS,
    Player,
    apply_tuning,
    get_preset,
    parse_tuning,
    resolve_speaker,
    speaker_styles,
    tuning_from_env,
)


def port() -> int:
    return int(os.environ.get("VOICE_ASSISTANT_PORT") or 38121)


class Hub:
    """実際に声を出す側。speak / filler / alert / stop / quiet / voice / status / now / audio / wake を受ける。"""

    def __init__(self, player: Player | None = None) -> None:
        self.player = player or Player()
        self.preset = os.environ.get("VOICE_ASSISTANT_PRESET") or "jarvis"
        self.tuning_error: str | None = None
        try:  # 既定の声の調整(スタイル・速さ・高さ・抑揚)
            self.tuning = tuning_from_env(dict(os.environ))
        except ValueError as exc:  # 環境変数の値がおかしくても、調整なしで動かす
            self.tuning, self.tuning_error = {}, f"環境変数の調整を使えませんでした: {exc}"
        self.quiet = False
        self.last_said = float("-inf")  # まだ話していない(起動直後でも相槌の間隔を空けすぎない)

    def handle(self, req: dict[str, Any]) -> dict[str, Any]:
        action = req.get("action", "speak")
        if action == "speak":
            return self._speak(str(req.get("text") or ""), req.get("preset"), bool(req.get("interrupt", True)))
        if action == "filler":
            return self._filler(str(req.get("text") or ""), float(req.get("min_gap") or 0))
        if action == "alert":  # 判断待ちの知らせ: 間引かず、話し中なら後ろに並べる(静かにモードでは言わない)
            if self.quiet:
                return {"ok": True, "spoken": False}
            return {"ok": True, "spoken": bool(self._say(str(req.get("text") or ""), None, interrupt=False))}
        if action == "stop":
            self.player.stop()
            return {"ok": True, "message": "止めました。"}
        if action == "quiet":
            self.quiet = bool(req.get("on", True))
            if self.quiet:
                self.player.stop()
            return {"ok": True, "message": "相槌を止めました。" if self.quiet else "相槌を再開しました。"}
        if action == "voice":
            return self._voice(req)
        if action == "now":
            return self._now(req.get("seen"))
        if action == "audio":  # 今流している文の WAV(base64)。id がちがう(もう次の文になった)ときは断る
            now = self.player.now
            if now is None or not now.audio or req.get("id") != now.id:
                return {"ok": False, "message": "その文は流れていません。"}
            return {"ok": True, "id": now.id, "wav": base64.b64encode(now.audio).decode("ascii")}
        if action == "wake":  # 声をすぐ使えるように、エンジンを裏で起動しておく(待たない。様子は status の engine)
            threading.Thread(target=self._wake, name="voicevox-assistant-wake", daemon=True).start()
            return {"ok": True}
        if action == "status":
            return {
                "ok": True,
                "current": self.preset,
                "tuning": self.tuning,
                "styles": speaker_styles(get_preset(self.preset)[1], engine.speakers()),
                "tuning_error": self.tuning_error,
                "quiet": self.quiet,
                "speaking": self.player.busy,
                "last_error": self.player.last_error,
                "presets": {k: {"label": p.label, "voice": f"VOICEVOX:{p.speaker}({p.style})"} for k, p in PRESETS.items()},
                "engine": engine.status(),
            }
        return {"ok": False, "message": f"知らない action です: {action}"}

    @staticmethod
    def _wake() -> None:
        with contextlib.suppress(engine.VoiceUnavailable):  # 理由は status の engine.error に出る
            engine.ensure_running()

    def _now(self, seen: str | None) -> dict[str, Any]:
        """
        今流している文と、声の大きさの波(キャラの口を動かすアプリ用。1秒に何度も呼ばれるので軽くする)。
        seen に受け取り済みの id を渡すと、同じ文の間は文と波を省く。作業中の相槌の文には filler: true を付ける。
        """
        now = self.player.now
        if now is None:
            return {"ok": True, "speaking": False}
        res = {"ok": True, "speaking": True, "id": now.id, "elapsed": round(time.monotonic() - now.started, 3)}
        if seen != now.id:
            res |= {"text": now.text, "seconds": round(now.seconds, 3), "step": LEVEL_STEP, "levels": now.levels}
            if now.filler:
                res["filler"] = True
        return res

    def _voice(self, req: dict[str, Any]) -> dict[str, Any]:
        """既定の声を変える。preset を変えると調整は外れる。style / speed / pitch / intonation / ending で調整を重ねる。"""
        key, p = get_preset(req.get("preset"), self.preset)
        tuning = {} if req.get("reset") or (req.get("preset") and key != self.preset) else dict(self.tuning)
        tuning.update(parse_tuning(req))
        style = tuning.get("style")
        styles = speaker_styles(p, engine.speakers())
        if style and styles and style not in styles:
            raise ValueError(f"{p.speaker} にスタイル {style!r} はありません。使えるのは {', '.join(styles)} です。")
        self.preset, self.tuning, self.tuning_error = key, tuning, None
        note = "、".join(f"{k}={v}" for k, v in tuning.items())
        return {"ok": True, "message": f"既定の声を {key}({p.label}){'・' + note if note else ''}にしました。"}

    def _say(self, text: str, preset: str | None, interrupt: bool, filler: bool = False) -> int:
        _, p = get_preset(preset, self.preset)
        if preset is None:  # 調整は既定の声だけに重ねる(speak で声を名指ししたときはプリセットのまま)
            p = apply_tuning(p, self.tuning)
        sentences = engine.split_sentences(text)
        if sentences:
            voices = engine.speakers()

            def speaker_after_start() -> int:  # エンジンが止まっていて話者が分からないので、起動してから引く
                engine.ensure_running()
                return resolve_speaker(p, engine.speakers())

            self.player.say(
                sentences,
                resolve_speaker(p, voices) if voices else speaker_after_start,
                p.speed,
                p.pitch,
                interrupt,
                intonation=p.intonation,
                ending=p.ending,
                filler=filler,
            )
            self.last_said = time.monotonic()
        return len(sentences)

    def _speak(self, text: str, preset: str | None, interrupt: bool) -> dict[str, Any]:
        n = self._say(text, preset, interrupt)
        if not n:
            return {"ok": False, "message": "読む文がありません。"}
        note = f"(前回の読み上げで失敗: {self.player.last_error})" if self.player.last_error else ""
        return {"ok": True, "message": f"読み上げを始めました({n}文)。{note}"}

    def _filler(self, text: str, min_gap: float) -> dict[str, Any]:
        """相槌。静かにモード・話し中・直前に話したばかりなら言わない。話し中の声は止めない。"""
        if self.quiet or self.player.busy or time.monotonic() - self.last_said < min_gap:
            return {"ok": True, "spoken": False}
        return {"ok": True, "spoken": bool(self._say(text, None, interrupt=False, filler=True))}


def _handler(hub: Hub) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            try:
                length = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(length) or b"{}")
                res = hub.handle(req)
                code = 200
            except Exception as exc:  # noqa: BLE001
                res, code = {"ok": False, "message": str(exc)}, 400
            body = json.dumps(res, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:  # stdout/stderr を汚さない
            pass

    return Handler


class Router:
    """MCP サーバーから使う。自分が持ち主ならその場で、そうでなければ持ち主へ送る。"""

    def __init__(self) -> None:
        self.hub: Hub | None = None
        self._lock = threading.Lock()

    def try_own(self) -> bool:
        with self._lock:
            if self.hub:
                return True
            try:
                server = ThreadingHTTPServer(("127.0.0.1", port()), _handler(hub := Hub()))
            except OSError:
                return False
            threading.Thread(target=server.serve_forever, name="voicevox-assistant-hub", daemon=True).start()
            self.hub = hub
            return True

    def send(self, req: dict[str, Any]) -> dict[str, Any]:
        if self.hub:
            return self.hub.handle(req)
        try:
            return post(req, timeout=5.0)
        except httpx.HTTPError:
            if self.try_own():  # 持ち主がいなくなったので引き継ぐ
                return self.hub.handle(req)  # type: ignore[union-attr]
            return post(req, timeout=5.0)


def post(req: dict[str, Any], timeout: float = 1.0) -> dict[str, Any]:
    res = httpx.post(f"http://127.0.0.1:{port()}/", json=req, timeout=timeout)
    return res.json()
