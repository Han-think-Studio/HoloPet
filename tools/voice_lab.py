"""목소리 수치 분석 + 속도/음높이 조절 도구 (numpy만 사용).

분석:   python tools/voice_lab.py analyze samples/voicedesign/*.wav --text "대사"
속도:   python tools/voice_lab.py stretch in.wav out.wav --speed 1.1      (1.1 = 10% 빠르게, 음높이 유지)
음높이: python tools/voice_lab.py pitch in.wav out.wav --semitones -1   (반음 단위, 길이 유지)
"""
import argparse
import glob
import re
import sys
import wave

import numpy as np


# ---------- 입출력 ----------
def load(path):
    with wave.open(path, "rb") as w:
        sr, n, ch, sw = w.getframerate(), w.getnframes(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(n)
    if sw != 2:
        raise ValueError("16-bit WAV만 지원")
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, sr


def save(path, x, sr):
    y = np.clip(x, -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((y * 32767).astype(np.int16).tobytes())


# ---------- 분석 ----------
def frames(x, size, hop):
    n = 1 + max(0, (len(x) - size) // hop)
    idx = np.arange(size)[None, :] + hop * np.arange(n)[:, None]
    return x[idx]


def f0_track(x, sr, fmin=70, fmax=500):
    """자기상관 기반 기본 주파수(F0) 추정. 유성음 프레임만 반환."""
    size, hop = int(0.04 * sr), int(0.01 * sr)
    fr = frames(x, size, hop) * np.hanning(size)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    voiced_gate = rms > max(0.02, np.percentile(rms, 60) * 0.5)
    lo, hi = int(sr / fmax), int(sr / fmin)
    out = []
    for f, ok in zip(fr, voiced_gate):
        if not ok:
            continue
        spec = np.fft.rfft(f, 2 * size)
        ac = np.fft.irfft(np.abs(spec) ** 2)[:size]
        if ac[0] <= 0:
            continue
        ac = ac / ac[0]
        seg = ac[lo:hi]
        k = int(np.argmax(seg))
        if seg[k] > 0.35:  # 주기성 충분할 때만
            out.append(sr / (lo + k))
    return np.array(out)


def analyze(path, text=None):
    x, sr = load(path)
    dur = len(x) / sr
    size, hop = int(0.025 * sr), int(0.01 * sr)
    fr = frames(x, size, hop)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    speech = rms > max(0.01, rms.max() * 0.05)
    speech_sec = speech.sum() * hop / sr
    # 밝기/또렷함: 스펙트럼 무게중심(Hz), 고역(2~5kHz) 에너지 비율
    win = fr[speech] * np.hanning(size) if speech.any() else fr * np.hanning(size)
    mag = np.abs(np.fft.rfft(win, axis=1))
    freqs = np.fft.rfftfreq(size, 1 / sr)
    centroid = float((mag * freqs).sum() / max(mag.sum(), 1e-9))
    band = (freqs >= 2000) & (freqs <= 5000)
    presence = float((mag[:, band] ** 2).sum() / max((mag ** 2).sum(), 1e-9))
    f0 = f0_track(x, sr)
    res = {
        "파일": path.replace("\\", "/").split("/")[-1],
        "길이(초)": round(dur, 2),
        "발화(초)": round(float(speech_sec), 2),
        "평균F0(Hz)": round(float(np.median(f0)), 1) if len(f0) else None,
        "F0범위(Hz)": f"{np.percentile(f0, 10):.0f}~{np.percentile(f0, 90):.0f}" if len(f0) else None,
        "억양폭(반음)": round(float(12 * np.log2(np.percentile(f0, 90) / np.percentile(f0, 10))), 1) if len(f0) else None,
        "밝기(Hz)": round(centroid),
        "또렷함(2-5kHz %)": round(presence * 100, 1),
    }
    if text:
        syl = len(re.findall(r"[가-힣]", text))
        res["음절/초"] = round(float(syl / speech_sec), 2) if speech_sec else None
    return res


# ---------- 변형 (WSOLA: 음높이 유지한 속도 조절) ----------
def wsola(x, speed, sr, win_ms=40, tol_ms=10):
    if abs(speed - 1.0) < 1e-3:
        return x.copy()
    N = int(win_ms / 1000 * sr)
    Hs = N // 2                      # 출력 hop
    Ha = Hs * speed                  # 입력 hop
    tol = int(tol_ms / 1000 * sr)
    w = np.hanning(N).astype(np.float32)
    n_out = int(len(x) / speed) + N
    y = np.zeros(n_out, np.float32)
    norm = np.zeros(n_out, np.float32)
    xp = np.concatenate([np.zeros(tol, np.float32), x, np.zeros(N + tol, np.float32)])
    prev = None
    k = 0
    while True:
        center = int(k * Ha) + tol
        if center + N + tol >= len(xp):
            break
        if prev is None:
            best = center
        else:
            # 이전 조각의 자연스러운 다음 부분과 가장 닮은 위치 찾기
            target = xp[prev + Hs: prev + Hs + N]
            cands = np.arange(center - tol, center + tol + 1)
            scores = [np.dot(target, xp[c:c + N]) for c in cands]
            best = int(cands[int(np.argmax(scores))])
        o = k * Hs
        if o + N > n_out:
            break
        y[o:o + N] += xp[best:best + N] * w
        norm[o:o + N] += w
        prev = best
        k += 1
    norm[norm < 1e-6] = 1
    return (y / norm)[: int(len(x) / speed)]


def trim_pauses(x, sr, max_pause=0.25, keep_edge=0.08, breath_safe=False):
    """max_pause초보다 긴 무음을 max_pause로 줄이고 앞뒤 무음 정리.
    breath_safe=True면 작은 숨소리·한숨(RMS 0.003~0.012)을 무음으로 오판해 잘라내지 않도록 문턱값을 낮춤.
    """
    if len(x) == 0:
        return x
    hop = int(0.01 * sr)
    if len(x) < hop:
        return x
    fr = frames(x, hop, hop)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    thr = max(0.0022, rms.max() * 0.010) if breath_safe else max(0.008, rms.max() * 0.03)
    silent = rms < thr
    out, i, n = [], 0, len(silent)
    limit = int(max_pause * 100)
    while i < n:
        j = i
        while j < n and silent[j] == silent[i]:
            j += 1
        seg = x[i * hop:j * hop]
        if silent[i]:
            edge = int(keep_edge * 100)
            keep = edge if (i == 0 or j == n) else limit
            if j - i > keep:
                half = keep * hop // 2
                seg = np.concatenate([seg[:half], seg[-half:]]) if half else seg[:0]
        out.append(seg)
        i = j
    return np.concatenate(out + [x[n * hop:]])


def match(x, sr, text, target_sps, max_pause=0.25):
    """쉼 정리 후 목표 음절/초(target_sps)가 되도록 속도 조절."""
    y = trim_pauses(x, sr, max_pause)
    syl = len(re.findall(r"[가-힣]", text))
    size, hop = int(0.025 * sr), int(0.01 * sr)
    rms = np.sqrt((frames(y, size, hop) ** 2).mean(axis=1))
    speech_sec = (rms > max(0.01, rms.max() * 0.05)).sum() * hop / sr
    speed = (target_sps * speech_sec / syl) if syl and speech_sec else 1.0
    speed = float(np.clip(speed, 0.7, 1.5))
    return wsola(y, speed, sr), speed


def presence(x, sr, db=3.0, lo=2000, hi=5000):
    """2~5kHz(또렷함 대역)를 db만큼 올림. 부드러운 경계로 FFT 처리."""
    if not db:
        return x
    n = len(x)
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1 / sr)
    edge = 500
    ramp = np.clip(np.minimum((f - (lo - edge)) / edge, ((hi + edge) - f) / edge), 0, 1)
    X *= 1 + (10 ** (db / 20) - 1) * ramp
    y = np.fft.irfft(X, n).astype(np.float32)
    peak = np.abs(y).max()
    return y / peak * 0.9 if peak > 0.99 else y


def split_at_pauses(x, sr, n_parts):
    """가장 긴 무음 (n_parts-1)개 지점에서 잘라 문장 단위 조각으로."""
    hop = int(0.01 * sr)
    rms = np.sqrt((frames(x, hop, hop) ** 2).mean(axis=1))
    silent = rms < max(0.008, rms.max() * 0.03)
    runs, i = [], 0
    while i < len(silent):
        j = i
        while j < len(silent) and silent[j] == silent[i]:
            j += 1
        if silent[i] and i > 0 and j < len(silent):
            runs.append((j - i, (i + j) // 2))
        i = j
    cuts = sorted(c for _, c in sorted(runs, reverse=True)[: n_parts - 1])
    bounds = [0] + [c * hop for c in cuts] + [len(x)]
    return [x[a:b] for a, b in zip(bounds, bounds[1:])]


def speech_seconds(x, sr):
    size, hop = int(0.025 * sr), int(0.01 * sr)
    if len(x) < size:
        return 0.0
    rms = np.sqrt((frames(x, size, hop) ** 2).mean(axis=1))
    return float((rms > max(0.01, rms.max() * 0.05)).sum() * hop / sr)


def pace_by_sentence(x, sr, sentences, target_sps, max_pause=0.3, report=False, final_speed=1.0):
    """문장별로 잘라 각각 target_sps로 맞춘 뒤 다시 붙임 (끝에서 느려지는 문제 해결)."""
    parts = split_at_pauses(trim_pauses(x, sr, max_pause), sr, len(sentences))
    if len(parts) != len(sentences):
        return match(x, sr, " ".join(sentences), target_sps, max_pause)[0]
    out = []
    for seg, sent in zip(parts, sentences):
        syl = len(re.findall(r"[가-힣]", sent))
        sec = speech_seconds(seg, sr)
        speed = float(np.clip(target_sps * sec / syl, 0.7, 1.5)) if syl and sec else 1.0
        if sent is sentences[-1]:
            speed *= final_speed  # 마지막 문장 늘어짐 보정
        if report:
            print(f"  [{sent}] {syl / sec if sec else 0:.2f}음절/초 → x{speed:.2f}")
        out.append(wsola(seg, speed, sr))
    return np.concatenate(out)


def resample(x, factor):
    n = int(len(x) / factor)
    return np.interp(np.arange(n) * factor, np.arange(len(x)), x).astype(np.float32)


def pitch_shift(x, sr, semitones):
    r = 2 ** (semitones / 12)
    # 먼저 길이를 r배로 늘리고(음높이 유지) → r배 빠르게 재생 = 길이 원래대로, 음높이 r배
    return resample(wsola(x, 1 / r, sr), r)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze"); a.add_argument("files", nargs="+"); a.add_argument("--text")
    s = sub.add_parser("stretch"); s.add_argument("inp"); s.add_argument("out"); s.add_argument("--speed", type=float, required=True)
    p = sub.add_parser("pitch"); p.add_argument("inp"); p.add_argument("out"); p.add_argument("--semitones", type=float, required=True)
    m = sub.add_parser("match"); m.add_argument("inp"); m.add_argument("out"); m.add_argument("--text", required=True)
    m.add_argument("--sps", type=float, required=True, help="목표 음절/초"); m.add_argument("--max-pause", type=float, default=0.25)
    m.add_argument("--semitones", type=float, default=0.0)
    m.add_argument("--presence", type=float, default=0.0, help="또렷함 대역 +dB")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    if args.cmd == "analyze":
        files = [f for pat in args.files for f in (glob.glob(pat) or [pat])]
        for f in files:
            print(analyze(f, args.text))
    elif args.cmd == "stretch":
        x, sr = load(args.inp); save(args.out, wsola(x, args.speed, sr), sr)
    elif args.cmd == "pitch":
        x, sr = load(args.inp); save(args.out, pitch_shift(x, sr, args.semitones), sr)
    elif args.cmd == "match":
        x, sr = load(args.inp)
        y, speed = match(x, sr, args.text, args.sps, args.max_pause)
        if args.semitones:
            y = pitch_shift(y, sr, args.semitones)
        y = presence(y, sr, args.presence)
        save(args.out, y, sr)
        print(f"속도 x{speed:.2f} 적용 → {args.out}")


if __name__ == "__main__":
    main()
