"""Windows waveOut 스트리밍 재생 (ctypes, 추가 설치 없음).

write(pcm16 bytes)로 조각을 계속 넣으면 끊김 없이 이어서 재생.
pause()/resume()으로 선버퍼링, reset()으로 즉시 중단.
"""
import ctypes
import threading
from ctypes import wintypes

winmm = ctypes.WinDLL("winmm")

WAVE_MAPPER = 0xFFFFFFFF
WAVE_FORMAT_PCM = 1
WHDR_DONE = 0x00000001


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class WAVEHDR(ctypes.Structure):
    pass


WAVEHDR._fields_ = [
    ("lpData", ctypes.c_void_p),
    ("dwBufferLength", wintypes.DWORD),
    ("dwBytesRecorded", wintypes.DWORD),
    ("dwUser", ctypes.c_size_t),
    ("dwFlags", wintypes.DWORD),
    ("dwLoops", wintypes.DWORD),
    ("lpNext", ctypes.POINTER(WAVEHDR)),
    ("reserved", ctypes.c_size_t),
]

HWAVEOUT = wintypes.HANDLE
_P = ctypes.POINTER(WAVEHDR)
winmm.waveOutOpen.argtypes = [ctypes.POINTER(HWAVEOUT), wintypes.UINT, ctypes.POINTER(WAVEFORMATEX),
                              ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]
for name in ("waveOutPrepareHeader", "waveOutUnprepareHeader", "waveOutWrite"):
    getattr(winmm, name).argtypes = [HWAVEOUT, _P, wintypes.UINT]
for name in ("waveOutPause", "waveOutRestart", "waveOutReset", "waveOutClose"):
    getattr(winmm, name).argtypes = [HWAVEOUT]


class WaveOutPlayer:
    def __init__(self, rate=24000, channels=1, bits=16):
        self.rate = rate
        self.bytes_per_sec = rate * channels * bits // 8
        fmt = WAVEFORMATEX(WAVE_FORMAT_PCM, channels, rate, self.bytes_per_sec, channels * bits // 8, bits, 0)
        self.h = HWAVEOUT()
        rc = winmm.waveOutOpen(ctypes.byref(self.h), WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0)
        if rc != 0:
            raise OSError(f"waveOutOpen 실패 (코드 {rc})")
        self._pending = []  # (buffer, header) 재생이 끝날 때까지 메모리 유지
        self._lock = threading.Lock()
        self.paused = False

    def _reap(self):
        keep = []
        for buf, hdr in self._pending:
            if hdr.dwFlags & WHDR_DONE:
                winmm.waveOutUnprepareHeader(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR))
            else:
                keep.append((buf, hdr))
        self._pending = keep

    def write(self, data: bytes):
        if not data:
            return
        with self._lock:
            self._reap()
            buf = ctypes.create_string_buffer(data, len(data))
            hdr = WAVEHDR()
            hdr.lpData = ctypes.cast(buf, ctypes.c_void_p)
            hdr.dwBufferLength = len(data)
            winmm.waveOutPrepareHeader(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR))
            winmm.waveOutWrite(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR))
            self._pending.append((buf, hdr))

    def queued_seconds(self) -> float:
        """아직 재생 안 끝난 오디오 길이(대략)."""
        with self._lock:
            self._reap()
            return sum(h.dwBufferLength for _, h in self._pending) / self.bytes_per_sec

    def pause(self):
        with self._lock:
            winmm.waveOutPause(self.h)
            self.paused = True

    def resume(self):
        with self._lock:
            winmm.waveOutRestart(self.h)
            self.paused = False

    def reset(self):
        """재생 중/대기 중 전부 즉시 중단."""
        with self._lock:
            winmm.waveOutReset(self.h)
            self._reap()
            if self.paused:
                winmm.waveOutRestart(self.h)
                self.paused = False

    def close(self):
        self.reset()
        with self._lock:
            winmm.waveOutClose(self.h)
