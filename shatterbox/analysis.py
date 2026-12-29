"""Audio analysis: loudness, onsets, loop tempo, break slicing, pitch.

Used when samples are imported (to work out how a break divides into bars and
hits) and by the mastering chain (to hit a loudness target).
"""
from __future__ import annotations

import math
import re

import numpy as np
from scipy import signal
from scipy.ndimage import maximum_filter1d

from .dsp import SR

HOP = 128
NFFT = 1024
TOL = 0.012     # seconds an onset may sit from the grid and still count as on it


# ---------------------------------------------------------------- loudness
def _k_weight(x: np.ndarray, sr: int) -> np.ndarray:
    """ITU-R BS.1770 K-weighting (high shelf + high-pass)."""
    f0, g, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = math.tan(math.pi * f0 / sr)
    vh = 10 ** (g / 20)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    b = [(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0]
    a = [1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    y = signal.lfilter(b, a, x, axis=0)
    f0, q = 38.13547087602444, 0.5003270373238773
    k = math.tan(math.pi * f0 / sr)
    a0 = 1 + k / q + k * k
    return signal.lfilter([1.0, -2.0, 1.0], [1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0], y, axis=0)


def lufs(x: np.ndarray, sr: int = SR) -> float:
    """Integrated loudness in LUFS (gated, BS.1770-4). Returns -inf for silence."""
    if x.ndim == 1:
        x = x[:, None]
    if len(x) < int(0.4 * sr):
        x = np.concatenate([x, np.zeros((int(0.4 * sr) - len(x) + 1, x.shape[1]), x.dtype)])
    y = _k_weight(x.astype(np.float64), sr)
    block, hop = int(0.4 * sr), int(0.1 * sr)
    p = (y ** 2).sum(axis=1)
    c = np.concatenate([[0.0], np.cumsum(p)])
    starts = np.arange(0, len(p) - block + 1, hop)
    z = (c[starts + block] - c[starts]) / block
    with np.errstate(divide="ignore"):
        l = -0.691 + 10 * np.log10(z)
    keep = z[l > -70.0]
    if len(keep) == 0:
        return float("-inf")
    rel = -0.691 + 10 * np.log10(keep.mean()) - 10.0
    keep = z[(l > -70.0) & (l > rel)]
    if len(keep) == 0:
        return float("-inf")
    return float(-0.691 + 10 * np.log10(keep.mean()))


def true_peak_db(x: np.ndarray) -> float:
    """Peak level in dBFS after 4x oversampling."""
    if len(x) == 0:
        return float("-inf")
    y = signal.resample_poly(x, 4, 1, axis=0)
    return float(20 * np.log10(np.max(np.abs(y)) + 1e-12))


# ---------------------------------------------------------------- onsets
def onset_envelope(mono: np.ndarray) -> tuple[np.ndarray, float]:
    """Spectral-flux onset strength. Returns (envelope, seconds per frame); frame i is centred on sample i*HOP."""
    pad = np.concatenate([np.zeros(NFFT // 2, np.float32), mono.astype(np.float32), np.zeros(NFFT // 2, np.float32)])
    _, _, z = signal.stft(pad, SR, nperseg=NFFT, noverlap=NFFT - HOP, boundary=None, padded=False)
    mag = np.log1p(40 * np.abs(z))
    flux = np.maximum(np.diff(mag, axis=1), 0).sum(axis=0)
    return np.concatenate([[0.0], flux]).astype(np.float32), HOP / SR


def find_onsets(mono: np.ndarray, min_gap: float = 0.03) -> tuple[np.ndarray, np.ndarray]:
    """Onset positions (in samples) and strengths."""
    env, dt = onset_envelope(mono)
    if len(env) < 4 or env.max() <= 0:
        return np.zeros(0, np.int64), np.zeros(0, np.float32)
    thr = np.median(env) + 0.6 * env.std()
    pk, _ = signal.find_peaks(env, height=thr, distance=max(1, int(min_gap / dt)))
    return (pk * HOP).astype(np.int64), env[pk]


# ---------------------------------------------------------------- loop tempo
def bpm_from_name(name: str) -> float | None:
    low = name.lower()
    m = re.search(r"(?<!\d)(\d{2,3}(?:\.\d+)?)\s*bpm", low) or re.search(r"bpm\s*(\d{2,3})", low) \
        or re.search(r"(?<![\d.])(\d{2,3})(?![\d.])", low)
    if m:
        v = float(m.group(1))
        if 55 <= v <= 240:
            return v
    return None


def estimate_loop(mono: np.ndarray, hint_bpm: float | None = None) -> dict:
    """Work out how many 4/4 bars a loop holds.

    Tries each plausible bar count and keeps the one whose 16th-note grid best
    explains the onsets (beyond what chance would), with a mild preference for
    everyday tempos. It was tuned on the
    onboard breaks and gets 25 of those 27 right; the misses are half-tempo
    readings of fast or swung breaks. Unseen breaks may do worse.
    A tempo in the file name, or an explicit bar count, always wins.
    Returns {bars, bpm, repeat, confidence, candidates}. repeat=2 means the
    file is half a bar and should be played twice to make one.
    """
    dur = len(mono) / SR
    if dur <= 0.05:
        return {"bars": 1, "bpm": 120.0, "repeat": 1, "confidence": 0.0, "candidates": []}
    if hint_bpm:
        bars = dur * hint_bpm / 240.0
        if bars < 0.75:
            return {"bars": 1, "bpm": 480.0 / dur, "repeat": 2, "confidence": 1.0, "candidates": []}
        b = max(1, int(round(bars)))
        return {"bars": b, "bpm": b * 240.0 / dur, "repeat": 1, "confidence": 1.0, "candidates": []}
    ts, st = find_onsets(mono)
    ts = ts / SR
    cands = []
    for bars in (0.5, 1, 2, 3, 4, 6, 8, 12, 16, 24, 32):
        bpm = bars * 240.0 / dur
        if not 60 <= bpm <= 200:
            continue
        step = dur / (bars * 16)
        if len(ts) >= 3:
            ph = ts / step
            d = np.abs(ph - np.round(ph)) * step
            hit = d < TOL
            on = float(st[hit].sum() / (st.sum() + 1e-9))
            occ = len(set((np.round(ph[hit]).astype(int) % int(bars * 16)).tolist())) / (bars * 16)
        else:
            on, occ = 0.5, 0.5
        chance = min(1.0, 2 * TOL / step)                  # a finer grid catches more onsets by luck alone
        prior = math.exp(-0.5 * (math.log2(bpm / 120.0) / 0.6) ** 2)
        odd = 0.55 if bars in (3, 6, 12, 24) else 1.0      # 3, 6, 12 bars happen, but rarely
        cands.append(((max(on - 0.75 * chance, 0.0) + 0.1 * min(occ, 0.6)) * prior * odd, bars, bpm))
    if not cands:  # very short or very long: just land near 120
        bars = min((0.5, 1, 2, 4, 8, 16, 32, 64), key=lambda b: abs(math.log2(b * 240.0 / dur / 120.0)))
        cands = [(0.1, bars, bars * 240.0 / dur)]
    cands.sort(reverse=True)
    score, bars, bpm = cands[0]
    conf = 1.0 if len(cands) == 1 else float(min(1.0, (score - cands[1][0]) / (score + 1e-9) * 3))
    repeat = 1
    if bars == 0.5:
        bars, repeat = 1, 2
    return {"bars": int(bars), "bpm": float(bpm), "repeat": repeat, "confidence": conf,
            "candidates": [(round(s, 3), b, round(t, 1)) for s, b, t in cands[:4]]}


# ---------------------------------------------------------------- slicing
def _band_power(mono: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    def bp(lo, hi):
        if lo is None:
            sos = signal.butter(4, hi, btype="low", fs=SR, output="sos")
        elif hi is None:
            sos = signal.butter(4, lo, btype="high", fs=SR, output="sos")
        else:
            sos = signal.butter(2, [lo, hi], btype="band", fs=SR, output="sos")
        return signal.sosfilt(sos, mono) ** 2

    return bp(None, 140), bp(220, 3500), bp(6000, None)


def slice_break(mono: np.ndarray, bars: int) -> tuple[np.ndarray, str]:
    """Divide a break into 16 slices per bar, each starting on the nearest real hit.

    Returns (start offsets with a final end sentinel, one kind letter per slice):
      k kick   s snare / loud hit   g ghost or soft hit   h hat / cymbal   q nothing new (tail)
    """
    n = len(mono)
    n_sl = max(1, int(bars) * 16)
    grid = np.linspace(0, n, n_sl + 1)
    sl_len = n / n_sl
    on_pos, on_str = find_onsets(mono, min_gap=min(0.03, sl_len / SR * 0.45))
    starts = np.round(grid).astype(np.int64)
    has_onset = np.zeros(n_sl, bool)
    strength = np.zeros(n_sl, np.float32)
    win = sl_len * 0.34
    for i in range(n_sl):
        if len(on_pos) == 0:
            break
        d = np.abs(on_pos - grid[i])
        near = np.nonzero(d <= win)[0]
        if len(near) == 0:
            continue
        j = near[int(np.argmax(on_str[near] - 0.5 * on_str.max() * d[near] / win))]
        has_onset[i] = True
        strength[i] = on_str[j]
        if i > 0:
            starts[i] = max(0, int(on_pos[j]) - 90)   # ~2 ms of air before the hit
    starts[0], starts[n_sl] = 0, n
    starts = np.maximum.accumulate(starts)

    low, mid, high = _band_power(mono)
    w = int(min(sl_len * 0.9, 0.05 * SR))

    def power(band, a, b):
        a, b = max(0, a), min(n, b)
        return float(band[a:b].mean()) if b > a else 0.0

    feats = []
    for i in range(n_sl):
        s0 = int(starts[i]) + 60
        row = []
        for band in (low, mid, high):
            now = power(band, s0, s0 + w)
            before = power(band, s0 - int(0.022 * SR), s0 - 150)
            row += [now, now / (before + 1e-8)]
        feats.append(row)
    f = np.array(feats) if feats else np.zeros((0, 6))
    top_low = float(np.percentile(f[:, 0], 95)) + 1e-12
    top_mid = float(np.percentile(f[:, 2], 95)) + 1e-12
    top_str = float(strength.max()) + 1e-9
    kinds = []
    for i, (l_now, l_rise, m_now, m_rise, h_now, h_rise) in enumerate(f):
        if not has_onset[i] and i > 0:
            kinds.append("q")
        elif l_now > 0.3 * top_low and l_rise > 1.35 and (m_now < 0.55 * top_mid or l_now > 0.7 * top_low):
            kinds.append("k")
        elif m_now > 0.35 * top_mid and m_rise > 1.3:
            kinds.append("s")
        elif m_now > 0.06 * top_mid and m_rise > 1.5 and strength[i] > 0.25 * top_str:
            kinds.append("g")
        elif has_onset[i]:
            kinds.append("h")
        else:
            kinds.append("q")
    return starts, "".join(kinds)


# ---------------------------------------------------------------- pitch
def detect_pitch(mono: np.ndarray) -> float | None:
    """Fundamental of a tonal one-shot as a (fractional) MIDI note, or None if unclear."""
    n = len(mono)
    if n < 2048:
        return None
    env = maximum_filter1d(np.abs(mono), 1024)
    start = int(np.argmax(env > 0.3 * env.max())) + int(0.03 * SR)
    seg = mono[start:start + min(n - start, int(0.5 * SR))]
    if len(seg) < 2048:
        seg = mono[:min(n, int(0.5 * SR))]
    seg = seg - seg.mean()
    seg = signal.sosfilt(signal.butter(2, 1500, btype="low", fs=SR, output="sos"), seg)
    size = 1 << int(np.ceil(np.log2(2 * len(seg))))
    spec = np.fft.rfft(seg * np.hanning(len(seg)), size)
    ac = np.fft.irfft(np.abs(spec) ** 2)[: len(seg) // 2]
    if ac[0] <= 0:
        return None
    ac = ac / ac[0]
    lo, hi = int(SR / 1200), min(len(ac) - 2, int(SR / 24))
    if hi <= lo + 2:
        return None
    # first strong peak, not the global one, to avoid octave-down errors
    region = ac[lo:hi]
    best = float(region.max())
    if best < 0.3:
        return None
    pk, _ = signal.find_peaks(region, height=0.85 * best)
    if len(pk) == 0:
        return None
    i = int(pk[0]) + lo
    a, b, c = ac[i - 1], ac[i], ac[i + 1]
    off = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
    f0 = SR / (i + off)
    return float(69 + 12 * math.log2(f0 / 440.0))
