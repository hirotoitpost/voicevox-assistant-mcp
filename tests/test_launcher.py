"""エンジンの自動起動。本物の VOICEVOX は起動しない。"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from voicevox_assistant import engine, hub, launcher

URL = "http://127.0.0.1:50021"


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("VOICEVOX_ENGINE_PATH", "VOICEVOX_AUTOSTART", "VOICEVOX_URL"):
        monkeypatch.delenv(name, raising=False)


class Process:
    def __init__(self, returncode: int | None = None) -> None:
        self.returncode, self.killed = returncode, False

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.killed = True


def test_finds_the_newest_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("", "0.9.2", "0.25.1"):
        exe = tmp_path / name / "vv-engine" / "run.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
    monkeypatch.setattr(launcher, "_installed_dirs", lambda: [tmp_path / "none", tmp_path])
    assert launcher.find_engine() == tmp_path / "0.25.1" / "vv-engine" / "run.exe"
    monkeypatch.setenv("VOICEVOX_ENGINE_PATH", str(tmp_path / "vv-engine" / "run.exe"))
    assert launcher.find_engine() == tmp_path / "vv-engine" / "run.exe"
    monkeypatch.setenv("VOICEVOX_ENGINE_PATH", str(tmp_path / "missing.exe"))
    assert launcher.find_engine() is None


def test_gpu_follows_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert launcher.uses_gpu() is False
    (tmp_path / "voicevox").mkdir()
    (tmp_path / "voicevox" / "config.json").write_text(json.dumps({"engineSettings": {"x": {"useGpu": True}}}))
    assert launcher.uses_gpu() is True


def test_starts_once_and_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple] = []
    answers = iter([False, False, True, True])
    monkeypatch.setattr(launcher, "find_engine", lambda: Path("run.exe"))
    monkeypatch.setattr(launcher, "spawn", lambda *a: started.append(a) or Process())
    it = launcher.Launcher()
    it.ensure(URL, lambda: next(answers))
    it.ensure(URL, lambda: next(answers))  # もう動いている
    assert started == [(Path("run.exe"), URL)]
    assert it.error is None and it.starting is False


def test_failure_is_kept_and_not_repeated(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple] = []
    monkeypatch.setattr(launcher, "find_engine", lambda: Path("run.exe"))
    monkeypatch.setattr(launcher, "spawn", lambda *a: started.append(a) or Process(1))
    it = launcher.Launcher()
    for _ in range(2):
        with pytest.raises(launcher.LaunchError, match="終了コード 1"):
            it.ensure(URL, lambda: False)
    assert len(started) == 1


def test_does_not_start_when_off_or_remote(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launcher, "spawn", lambda *a: pytest.fail("起動してはいけない"))
    with pytest.raises(launcher.LaunchError):
        launcher.Launcher().ensure("http://192.168.0.5:50021", lambda: False)
    monkeypatch.setenv("VOICEVOX_AUTOSTART", "off")
    with pytest.raises(launcher.LaunchError, match="VOICEVOX_AUTOSTART"):
        launcher.Launcher().ensure(URL, lambda: False)


def test_synthesize_starts_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    up: list[bool] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if not up:
            raise httpx.ConnectError("closed")
        if "query" in request.url.path:
            return httpx.Response(200, json={"accent_phrases": []})
        return httpx.Response(200, content=b"wav")

    monkeypatch.setattr(engine, "_client", lambda: httpx.Client(base_url=URL, transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(engine, "ensure_running", lambda: up.append(True))
    assert engine.synthesize("起動の確認です。", 2) == b"wav"
    assert up == [True]


def test_first_words_use_the_chosen_style(monkeypatch: pytest.MonkeyPatch) -> None:
    """止まっていた間は話者の一覧が無いので、起動してからスタイルの ID を引く。"""
    voices: list[dict] = []
    spoken: list[int] = []
    monkeypatch.setattr(engine, "speakers", lambda: voices)
    monkeypatch.setattr(engine, "ensure_running", lambda: voices.append({"id": 0, "name": "四国めたん", "style": "あまあま"}))

    def synth(text: str, speaker: int, **_: float) -> bytes:
        spoken.append(speaker)
        raise engine.VoiceUnavailable("ここまで")

    monkeypatch.setattr(engine, "synthesize", synth)
    h = hub.Hub()
    h.handle({"action": "voice", "preset": "metan", "style": "あまあま"})
    h.handle({"action": "speak", "text": "了解しました。"})
    deadline = time.monotonic() + 5
    while not spoken and time.monotonic() < deadline:
        time.sleep(0.02)
    assert spoken == [0]


def test_wake_does_not_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "ensure_running", lambda: time.sleep(1))
    t = time.monotonic()
    assert hub.Hub().handle({"action": "wake"}) == {"ok": True}
    assert time.monotonic() - t < 0.5


@pytest.mark.skipif(sys.platform != "win32", reason="Windows のジョブを使う")
def test_engine_ends_with_the_parent() -> None:
    """親を強制終了しても、起動したプロセスが残らない。"""
    code = (
        "import subprocess, sys, time\n"
        "from voicevox_assistant.launcher import _tie_to_this_process\n"
        "p = subprocess.Popen([sys.executable, '-c', 'print(1, flush=True); import time; time.sleep(60)'], stdout=sys.stdout)\n"
        "_tie_to_this_process(p)\n"
        "time.sleep(60)\n"
    )
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
    assert parent.stdout and parent.stdout.readline().strip() == b"1"
    parent.kill()
    t = time.monotonic()
    assert parent.stdout.read() == b""  # 子が標準出力を放す(=終わる)まで戻らない
    assert time.monotonic() - t < 10
