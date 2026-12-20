"""VOICEVOX のエンジン(vv-engine/run.exe)だけを、画面なしで起動する。

エンジンは起動した側(このプロセス)と一緒に終わる。VOICEVOX のアプリが動いているときは、そのエンジンを使うので何もしない。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

WAIT = 60.0  # 起動を待つ秒数(ふだんは数秒)
RETRY = 60.0  # 起動に失敗したあと、次に試すまで空ける秒数
_UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"


class LaunchError(RuntimeError):
    """エンジンを起動できない。"""


def enabled() -> bool:
    return (os.environ.get("VOICEVOX_AUTOSTART") or "on").strip().lower() not in ("off", "0", "false", "no")


def is_local(url: str) -> bool:
    return urlsplit(url).hostname in ("127.0.0.1", "localhost")


def _installed_dirs() -> list[Path]:
    """インストール先の候補。インストーラーが登録した場所と、既定の場所。"""
    dirs: list[Path] = []
    if sys.platform == "win32":
        import winreg

        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, _UNINSTALL) as apps:
                    for i in range(winreg.QueryInfoKey(apps)[0]):
                        try:
                            with winreg.OpenKey(apps, winreg.EnumKey(apps, i)) as item:
                                if str(winreg.QueryValueEx(item, "DisplayName")[0]).startswith("VOICEVOX"):
                                    icon = str(winreg.QueryValueEx(item, "DisplayIcon")[0])
                                    dirs.append(Path(icon.rsplit(",", 1)[0].strip('"')).parent)
                        except OSError:  # 名前やアイコンの無い項目
                            continue
            except OSError:
                continue
    for name, sub in (("LOCALAPPDATA", "Programs/VOICEVOX"), ("ProgramFiles", "VOICEVOX")):
        if base := os.environ.get(name):
            dirs.append(Path(base) / sub)
    return dirs


def _version(path: Path) -> tuple[int, ...]:
    """「0.25.1/vv-engine/run.exe」の版。版のフォルダでなければ空(=一番古い扱い)。"""
    parts = path.parent.parent.name.split(".")
    return tuple(int(p) for p in parts) if all(p.isdigit() for p in parts) else ()


def find_engine() -> Path | None:
    """エンジンの実行ファイル。VOICEVOX_ENGINE_PATH があればそれだけを見る。版ごとのフォルダがあれば新しい版を選ぶ。"""
    if chosen := os.environ.get("VOICEVOX_ENGINE_PATH"):
        path = Path(chosen)
        return path if path.is_file() else None
    found = [p for d in _installed_dirs() for pattern in ("vv-engine/run.exe", "*/vv-engine/run.exe") for p in d.glob(pattern)]
    return max(found, key=_version, default=None)


def uses_gpu() -> bool:
    """VOICEVOX のアプリの設定(エンジンのモード)に合わせる。読めなければ CPU。"""
    try:
        config = json.loads((Path(os.environ["APPDATA"]) / "voicevox" / "config.json").read_text(encoding="utf-8"))
        return any(bool(s.get("useGpu")) for s in config["engineSettings"].values())
    except (OSError, KeyError, ValueError, AttributeError):
        return False


def _tie_to_this_process(process: subprocess.Popen[bytes]) -> None:
    """このプロセスがどう終わっても(強制終了でも)、エンジンが残らないようにする(Windows のジョブ)。"""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("Basic", Basic),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel32.CreateJobObjectW(None, None)  # 閉じないで持っておく。このプロセスが終わると閉じて、中のエンジンも終わる
    info = Extended()
    info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (
        job
        and kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        and kernel32.AssignProcessToJobObject(job, int(process._handle))  # type: ignore[attr-defined]
    ):
        raise ctypes.WinError(ctypes.get_last_error())


def spawn(exe: Path, url: str) -> subprocess.Popen[bytes]:
    parts = urlsplit(url)
    command = [str(exe), "--host", "127.0.0.1", "--port", str(parts.port or 80)]
    if uses_gpu():
        command.append("--use_gpu")
    # 標準入出力は MCP の通信に使っているので、エンジンには渡さない
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=exe.parent,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        _tie_to_this_process(process)
    except Exception:
        process.kill()
        raise
    return process


class Launcher:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failed_at = float("-inf")
        self.starting = False
        self.error: str | None = None

    def ensure(self, url: str, ready: Callable[[], bool]) -> None:
        """エンジンが動いていなければ起動し、使えるまで待つ。起動できなければ LaunchError。"""
        with self._lock:
            if ready():
                self.error = None
                return
            if not enabled():
                raise LaunchError("VOICEVOX が動いていません(自動の起動は VOICEVOX_AUTOSTART で切られています)。")
            if not is_local(url):
                raise LaunchError(f"VOICEVOX({url})につながりません。")
            if self.error and time.monotonic() - self._failed_at < RETRY:
                raise LaunchError(self.error)
            self.starting = True
            try:
                self._start(url, ready)
                self.error = None
            except (LaunchError, OSError) as exc:
                self.error, self._failed_at = str(exc), time.monotonic()
                raise LaunchError(self.error) from exc
            finally:
                self.starting = False

    def _start(self, url: str, ready: Callable[[], bool]) -> None:
        exe = find_engine()
        if exe is None:
            raise LaunchError("VOICEVOX が見つかりません。VOICEVOX_ENGINE_PATH に vv-engine の run.exe を指定してください。")
        process = spawn(exe, url)
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            if ready():  # 同じ頃にアプリが起動して、そちらにつながった場合も含む
                return
            if process.poll() is not None:
                raise LaunchError(f"VOICEVOX のエンジンが起動できずに終わりました(終了コード {process.returncode})。")
            time.sleep(0.2)
        process.kill()
        raise LaunchError(f"VOICEVOX のエンジンが {WAIT:.0f} 秒たっても使えませんでした。")


launcher = Launcher()
