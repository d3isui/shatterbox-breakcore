"""Small DSP toolbox: filters, distortion, bit crushing, reverb, level helpers.

Everything works on float32 numpy arrays at the engine sample rate (SR).
Mono signals are 1-D, stereo signals are shape (n, 2).
"""
from __future__ import annotations

import functools

import numpy as np
from scipy import signal

SR = 44100


def lowpass(x: np.ndarray, fc: float, order: int = 2) -> np.ndarray:
    fc = float(np.clip(fc, 20.0, SR * 0.45))
    sos = signal.butter(order, fc, btype="low", fs=SR, output="sos")
    return signal.sosfilt(sos, x, axis=0).astype(np.float32)


def highpass(x: np.ndarray, fc: float, order: int = 2) -> np.ndarray:
    fc = float(np.clip(fc, 10.0, SR * 0.45))
    sos = signal.butter(order, fc, btype="high", fs=SR, output="sos")
    return signal.sosfilt(sos, x, axis=0).astype(np.float32)


def bandpass(x: np.ndarray, lo: float, hi: float, order: int = 2) -> np.ndarray:
    lo = float(np.clip(lo, 10.0, SR * 0.44))
    hi = float(np.clip(hi, lo + 10.0, SR * 0.45))
    sos = signal.butter(order, [lo, hi], btype="band", fs=SR, output="sos")
    return signal.sosfilt(sos, x, axis=0).astype(np.float32)


def drive(x: np.ndarray, amount: float) -> np.ndarray:
    """Tanh waveshaper. amount 0..1, roughly level-compensated."""
    if amount <= 0.001:
        return x
    pre = 1.0 + 6.0 * amount ** 1.5 + 10.0 * amount ** 3
    y = np.tanh(x * pre)
    return (y * (1.0 - 0.5 * amount) / np.tanh(min(pre, 3.0)) * np.tanh(1.0)).astype(np.float32)


def crush(x: np.ndarray, amount: float) -> np.ndarray:
    """Bit depth + sample rate reduction. amount 0..1."""
    if amount <= 0.001:
        return x
    hold = int(1 + round(amount * amount * 22))
    y = x
    if hold > 1:
        n = len(x)
        idx = (np.arange(n) // hold) * hold
        y = x[idx]
    bits = 14.0 - amount * 10.5
    q = float(2.0 ** (bits - 1))
    return (np.round(y * q) / q).astype(np.float32)


def fade(x: np.ndarray, fade_in: int = 0, fade_out: int = 0) -> np.ndarray:
    """In-place short linear fades (x must be writable). Works on mono and stereo."""
    n = len(x)
    shape = (-1,) + (1,) * (x.ndim - 1)
    if fade_in > 0 and n:
        k = min(fade_in, n)
        x[:k] *= np.linspace(0.0, 1.0, k, dtype=np.float32).reshape(shape)
    if fade_out > 0 and n:
        k = min(fade_out, n)
        x[n - k:] *= np.linspace(1.0, 0.0, k, dtype=np.float32).reshape(shape)
    return x


@functools.lru_cache(maxsize=8)
def reverb_ir(seconds: float = 1.6, seed: int = 7, bright: float = 0.5) -> np.ndarray:
    """Synthetic stereo impulse response: decaying filtered noise with a few early taps."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    ir = rng.standard_normal((n, 2)).astype(np.float32)
    ir *= np.exp(-t * (6.9 / seconds))[:, None]
    ir = lowpass(ir, 2500 + 7000 * bright)
    ir = highpass(ir, 180)
    pre = int(0.012 * SR)
    ir = np.concatenate([np.zeros((pre, 2), np.float32), ir])
    for ms, g in ((7, 0.5), (13, -0.4), (19, 0.33), (29, 0.25)):
        k = int(ms / 1000 * SR)
        ir[k, rng.integers(0, 2)] += g
    ir /= np.sqrt(np.sum(ir ** 2) / 2.0) + 1e-9
    return ir.astype(np.float32)


def reverb(x: np.ndarray, seconds: float = 1.6, bright: float = 0.5) -> np.ndarray:
    """Convolve (mono or stereo) with the synthetic IR; returns stereo, same length as x."""
    ir = reverb_ir(round(seconds, 2), 7, round(bright, 2))
    if x.ndim == 1:
        x = np.stack([x, x], axis=1)
    out = np.empty_like(x)
    for c in range(2):
        out[:, c] = signal.fftconvolve(x[:, c], ir[:, c])[: len(x)]
    return out.astype(np.float32)


def _level_db(x: np.ndarray, smooth_ms: float = 0.0) -> np.ndarray:
    """Per-sample peak level in dB (max of channels), optionally RMS-smoothed."""
    a = np.abs(x) if x.ndim == 1 else np.abs(x).max(axis=1)
    if smooth_ms > 0:
        from scipy.ndimage import uniform_filter1d

        k = max(1, int(smooth_ms / 1000 * SR))
        a = np.sqrt(np.maximum(uniform_filter1d(a.astype(np.float64) ** 2, k, mode="nearest"), 0.0))
    return 20.0 * np.log10(np.maximum(a, 1e-9))


def follow_release(level_db: np.ndarray, db_per_s: float) -> np.ndarray:
    """Peak follower with instant attack and a constant dB/second release.

    y[n] = max(x[n], y[n-1] - r) solved in closed form, so no Python loop.
    """
    r = db_per_s / SR
    ramp = np.arange(len(level_db), dtype=np.float64) * r
    return np.maximum.accumulate(level_db + ramp) - ramp


def compress(x: np.ndarray, thresh_db: float = -18.0, ratio: float = 4.0, attack_ms: float = 8.0,
             release_ms: float = 120.0, knee_db: float = 6.0, makeup_db: float = 0.0,
             mix: float = 1.0) -> np.ndarray:
    """Feed-forward compressor. A longer attack lets more of each transient through."""
    if len(x) == 0:
        return x
    from scipy.ndimage import uniform_filter1d

    env = follow_release(_level_db(x, 1.0), 40.0 / max(release_ms, 1.0) * 1000.0)
    over = env - thresh_db
    k = max(knee_db, 1e-6)
    soft = np.where(over <= -k / 2, 0.0, np.where(over >= k / 2, over, (over + k / 2) ** 2 / (2 * k)))
    gr = -soft * (1.0 - 1.0 / ratio)
    n_att = max(1, int(attack_ms / 1000 * SR))
    gr = uniform_filter1d(gr, n_att, origin=(n_att - 1) // 2, mode="nearest")   # causal ramp-in
    g = (10.0 ** ((gr + makeup_db) / 20.0)).astype(np.float32)
    y = x * (g if x.ndim == 1 else g[:, None])
    if mix < 1.0:
        y = mix * y + (1.0 - mix) * x * np.float32(10.0 ** (makeup_db / 20.0))
    return y.astype(np.float32)


def gain_reduction_db(x: np.ndarray, thresh_db: float, ratio: float, release_ms: float = 120.0) -> float:
    """Average gain reduction a compressor with these settings would apply (for reporting)."""
    env = follow_release(_level_db(x, 1.0), 40.0 / release_ms * 1000.0)
    return float((np.maximum(env - thresh_db, 0) * (1 - 1 / ratio)).mean())


def limit(x: np.ndarray, ceiling_db: float = -1.0, lookahead_ms: float = 3.0, release_ms: float = 80.0) -> np.ndarray:
    """Look-ahead brickwall limiter. No sample ends up above the ceiling."""
    if len(x) == 0:
        return x
    from scipy.ndimage import maximum_filter1d, uniform_filter1d

    need = np.maximum(_level_db(x) - ceiling_db, 0.0)
    if not np.any(need > 0):
        return x
    env = follow_release(need, 30.0 / max(release_ms, 1.0) * 1000.0)
    w = max(2, int(lookahead_ms / 1000 * SR))
    ahead = maximum_filter1d(env, w, origin=-((w - 1) // 2) - ((w - 1) % 2), mode="nearest")   # max of env[n .. n+w-1]
    gr = uniform_filter1d(ahead, w, origin=(w - 1) // 2, mode="nearest")                        # mean of ahead[n-w+1 .. n]
    g = (10.0 ** (-gr / 20.0)).astype(np.float32)
    y = x * (g if x.ndim == 1 else g[:, None])
    top = np.float32(10.0 ** (ceiling_db / 20.0))
    return np.clip(y, -top, top).astype(np.float32)


def soft_clip(x: np.ndarray, drive_db: float = 0.0, knee: float = 0.7) -> np.ndarray:
    """Clipper that is linear below `knee` and rounds off smoothly to 1.0 above it."""
    g = np.float32(10.0 ** (drive_db / 20.0))
    y = x * g
    a = np.abs(y)
    over = a > knee
    if np.any(over):
        span = 1.0 - knee
        shaped = knee + span * np.tanh((a[over] - knee) / span)
        y = y.copy()
        y[over] = np.sign(y[over]) * shaped
    return y.astype(np.float32)


def _biquad(kind: str, f0: float, gain_db: float = 0.0, q: float = 0.707) -> tuple[np.ndarray, np.ndarray]:
    """RBJ cookbook filters: 'peak', 'lowshelf', 'highshelf'."""
    a = 10.0 ** (gain_db / 40.0)
    w0 = 2 * np.pi * float(np.clip(f0, 15.0, SR * 0.45)) / SR
    cw, sw = np.cos(w0), np.sin(w0)
    alpha = sw / (2 * q)
    if kind == "peak":
        b = [1 + alpha * a, -2 * cw, 1 - alpha * a]
        den = [1 + alpha / a, -2 * cw, 1 - alpha / a]
    elif kind == "lowshelf":
        k = 2 * np.sqrt(a) * alpha
        b = [a * ((a + 1) - (a - 1) * cw + k), 2 * a * ((a - 1) - (a + 1) * cw), a * ((a + 1) - (a - 1) * cw - k)]
        den = [(a + 1) + (a - 1) * cw + k, -2 * ((a - 1) + (a + 1) * cw), (a + 1) + (a - 1) * cw - k]
    else:
        k = 2 * np.sqrt(a) * alpha
        b = [a * ((a + 1) + (a - 1) * cw + k), -2 * a * ((a - 1) + (a + 1) * cw), a * ((a + 1) + (a - 1) * cw - k)]
        den = [(a + 1) - (a - 1) * cw + k, 2 * ((a - 1) - (a + 1) * cw), (a + 1) - (a - 1) * cw - k]
    return np.array(b) / den[0], np.array(den) / den[0]


def eq(x: np.ndarray, bands: list[tuple[str, float, float, float]]) -> np.ndarray:
    """Apply a list of (kind, freq, gain_db, q) filters in series."""
    y = x
    for kind, f0, gain_db, q in bands:
        if abs(gain_db) < 0.05:
            continue
        b, a = _biquad(kind, f0, gain_db, q)
        y = signal.lfilter(b, a, y, axis=0)
    return np.asarray(y, dtype=np.float32)


def saturate(x: np.ndarray, amount: float) -> np.ndarray:
    """Tape-ish saturation: gentle, slightly asymmetric, and kind to the low end.

    The signal is tilted before the non-linearity and un-tilted after it, so
    bass notes do not smear the mids the way a plain tanh on the full band does.
    """
    if amount <= 0.001:
        return x
    pre = 1.0 + 5.0 * amount ** 1.3
    tilt = [("lowshelf", 180.0, -4.0 * min(1.0, amount * 1.5), 0.7)]
    untilt = [("lowshelf", 180.0, 4.0 * min(1.0, amount * 1.5), 0.7)]
    y = eq(x, tilt) * np.float32(pre)
    y = np.tanh(y + 0.06 * amount * y * y)
    y = eq(y.astype(np.float32), untilt)
    return (y / np.float32(np.tanh(pre) ** 0.6 * pre ** 0.25)).astype(np.float32)


def width(x: np.ndarray, amount: float) -> np.ndarray:
    """Scale the stereo side signal: 0 = mono, 1 = unchanged."""
    if x.ndim == 1 or abs(amount - 1.0) < 1e-3:
        return x
    mid = x.mean(axis=1, keepdims=True)
    return (mid + (x - mid) * np.float32(amount)).astype(np.float32)


def normalize(x: np.ndarray, peak: float = 0.95) -> np.ndarray:
    m = float(np.max(np.abs(x))) if len(x) else 0.0
    if m < 1e-9:
        return x
    return (x * (peak / m)).astype(np.float32)


def pan_stereo(x: np.ndarray, pan: float) -> np.ndarray:
    """Equal-power pan a mono signal. pan -1..1."""
    a = (float(np.clip(pan, -1, 1)) + 1.0) * np.pi / 4.0
    return np.stack([x * np.cos(a), x * np.sin(a)], axis=1).astype(np.float32) * np.float32(np.sqrt(2.0))


def master(x: np.ndarray, drive_amt: float = 0.3, loudness: float = -9.0, ceiling_db: float = -1.5,
           fast: bool = False) -> np.ndarray:
    """Mix bus: rumble filter, a little air, glue compression, saturation, then clip + limit to a loudness target.

    loudness is integrated LUFS. Breakcore lives around -8; drive pushes it higher.
    fast=True is for previews: one loudness correction and no inter-sample peak check.
    """
    if len(x) < 64:
        return x
    from .analysis import lufs, true_peak_db

    y = eq(highpass(x, 27.0), [("highshelf", 9000.0, 1.5, 0.7)])
    l0 = lufs(y)
    if not np.isfinite(l0):
        return y
    y = y * np.float32(10.0 ** ((-18.0 - l0) / 20.0))            # known working level for the dynamics below
    y = compress(y, -16.0, 2.0, attack_ms=25.0, release_ms=180.0, knee_db=8.0, makeup_db=1.5)
    y = saturate(y, 0.6 * drive_amt)
    target = loudness + 2.5 * drive_amt
    top = np.float32(10.0 ** (ceiling_db / 20.0))
    gain_db = target - lufs(y) + 0.6                             # clipping will eat roughly this much
    z = y
    def finish(g_db: float) -> np.ndarray:
        c = soft_clip(y * np.float32(10.0 ** (g_db / 20.0)) / top, 0.0, 0.72) * top
        if fast:
            return limit(c, ceiling_db)
        up = signal.resample_poly(c, 2, 1, axis=0).astype(np.float32)   # limit what a converter will actually output
        return signal.resample_poly(limit(up, ceiling_db, release_ms=80.0), 1, 2, axis=0).astype(np.float32)

    for i in range(2 if fast else 4):
        z = finish(gain_db)
        if fast and i == 1:
            break
        err = target - lufs(z)
        if not np.isfinite(err) or abs(err) < 0.25:
            break
        gain_db += float(np.clip(err, -3.0, 3.0))
    if not fast:                                                 # peaks between samples must stay under full scale too
        over = true_peak_db(z) + 0.2
        if over > 0:
            z = z * np.float32(10.0 ** (-over / 20.0))
    return z.astype(np.float32)


def resample_to_sr(x: np.ndarray, sr_in: int) -> np.ndarray:
    if sr_in == SR:
        return x.astype(np.float32)
    from math import gcd

    g = gcd(int(sr_in), SR)
    return signal.resample_poly(x, SR // g, int(sr_in) // g, axis=0).astype(np.float32)
