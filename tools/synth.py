"""Synthesized part of the onboard kit: the sounds that are synthetic by nature.

Distorted kicks, basses, single-note stabs and pads, risers and impacts are
made here from oscillators and noise. Drums that should sound like drums are
not: those are real recordings (see drummer.py and make_kit.py).

Every tonal sound is a single note at a C, so the generator can build chords
and melodies that stay in key.
"""
from __future__ import annotations

import numpy as np

from shatterbox import dsp
from shatterbox.dsp import SR


# ---------------------------------------------------------------- primitives
def _t(dur: float) -> np.ndarray:
    return np.arange(int(dur * SR)) / SR


def _sweep(f0: float, f1: float, dur: float, curve: float) -> np.ndarray:
    t = _t(dur)
    f = f1 + (f0 - f1) * np.exp(-t / curve)
    return 2 * np.pi * np.cumsum(f) / SR


def _saw(freq, dur: float, phase: float = 0.0) -> np.ndarray:
    """Band-limited-ish saw (polyBLEP) so high notes do not alias harshly."""
    t = _t(dur)
    f = np.broadcast_to(np.asarray(freq, dtype=np.float64), t.shape)
    dt = f / SR
    ph = (np.cumsum(dt) + phase) % 1.0
    y = 2.0 * ph - 1.0
    lo = ph < dt
    hi = ph > 1.0 - dt
    x = ph[lo] / dt[lo]
    y[lo] -= x + x - x * x - 1.0
    x = (ph[hi] - 1.0) / dt[hi]
    y[hi] -= x * x + x + x + 1.0
    return y


def _pulse(freq, dur: float, duty=0.5, phase: float = 0.0) -> np.ndarray:
    t = _t(dur)
    f = np.broadcast_to(np.asarray(freq, dtype=np.float64), t.shape)
    ph = (np.cumsum(f) / SR + phase) % 1.0
    return np.where(ph < duty, 1.0, -1.0)


def _unison(freq, dur: float, voices: int, detune: float, rng, spread: float = 0.9) -> np.ndarray:
    """Stack of detuned saws spread across the stereo field. Returns (n, 2)."""
    out = np.zeros((int(dur * SR), 2))
    for v in range(voices):
        pos = (v - (voices - 1) / 2) / max(1, (voices - 1) / 2)      # -1 .. 1
        w = _saw(np.asarray(freq) * 2 ** (pos * detune / 12), dur, rng.random())
        a = (pos * spread + 1) * np.pi / 4
        out[:, 0] += w * np.cos(a)
        out[:, 1] += w * np.sin(a)
    return out / np.sqrt(voices)


def _svf_lp(x: np.ndarray, cutoff: np.ndarray, res: float) -> np.ndarray:
    """Time-varying resonant lowpass (state variable filter), mono or stereo."""
    x2 = x if x.ndim == 2 else x[:, None]
    out = np.empty_like(x2, dtype=np.float64)
    f = 2 * np.sin(np.pi * np.clip(cutoff, 20, SR / 6.5) / SR)
    q = 1.0 - res
    for c in range(x2.shape[1]):
        low = band = 0.0
        col = x2[:, c]
        res_c = out[:, c]
        for i in range(len(col)):
            low += f[i] * band
            band += f[i] * (col[i] - low - q * band)
            res_c[i] = low
    return out if x.ndim == 2 else out[:, 0]


def _shape(x: np.ndarray, env: np.ndarray) -> np.ndarray:
    return x * (env if x.ndim == 1 else env[:, None])


def _tail(x: np.ndarray, ms: float = 12) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32).copy()
    return dsp.fade(x, 0, int(ms / 1000 * SR))


def _m(note: float) -> float:
    return 440.0 * 2 ** ((note - 69) / 12)


# ---------------------------------------------------------------- kicks
def kicks(rng) -> dict:
    out = {}
    dur = 0.55
    t = _t(dur)
    x = np.sin(_sweep(720, 49, dur, 0.021)) * np.minimum(1, np.exp(-(t - 0.22) / 0.11))
    x = np.tanh(x * 9) * 0.9
    x = dsp.lowpass(x, 5200) + 0.45 * dsp.bandpass(x, 900, 2600)
    out["gabber"] = (_tail(np.tanh(x * 1.5), 25), {"root": 31})

    x = np.sin(_sweep(950, 55, 0.3, 0.015)) * np.minimum(1, np.exp(-(_t(0.3) - 0.1) / 0.06))
    out["gabber_short"] = (_tail(np.tanh(np.tanh(x * 14) * 2), 15), {"root": 33})

    dur = 0.8
    t = _t(dur)
    x = np.sin(_sweep(520, 43, dur, 0.03)) * np.minimum(1, np.exp(-(t - 0.4) / 0.15))
    x = np.tanh(x * 5 + 0.4 * np.sin(2 * np.pi * 43 * 3 * t))
    out["gabber_long"] = (_tail(dsp.lowpass(x, 3800), 40), {"root": 29})

    x = np.sin(_sweep(130, 43.65, 1.1, 0.05)) * np.exp(-_t(1.1) / 0.45)
    out["sub_808"] = (_tail(np.tanh(x * 2.0), 40), {"root": 29})

    x = np.sin(_sweep(500, 60, 0.25, 0.02)) * np.exp(-_t(0.25) / 0.09)
    x = x + 0.6 * dsp.bandpass(rng.standard_normal(len(x)), 300, 3000) * np.exp(-_t(0.25) / 0.05)
    out["industrial"] = (_tail(dsp.crush(np.tanh(x * 6).astype(np.float32), 0.4)), {})
    return out


def snares(rng) -> dict:
    out = {}
    t = _t(0.35)
    n = dsp.bandpass(rng.standard_normal(len(t)), 900, 3200)
    e = sum(np.exp(-np.maximum(t - d, 0) / 0.008) * (t >= d) for d in (0, 0.011, 0.023)) \
        + 1.2 * np.exp(-np.maximum(t - 0.03, 0) / 0.09) * (t >= 0.03)
    out["clap"] = (_tail(np.tanh(n * e * 1.3)), {})
    t = _t(0.3)
    n = rng.standard_normal(len(t))
    x = dsp.bandpass(n, 400, 7000) * np.exp(-t / 0.07) + 0.6 * np.sin(_sweep(380, 170, 0.3, 0.02)) * np.exp(-t / 0.05)
    out["trash"] = (_tail(dsp.crush(np.tanh(x * 4).astype(np.float32), 0.5)), {})
    return out


def percs(rng) -> dict:
    out = {}
    t = _t(0.09)
    out["zap"] = (_tail(np.sin(_sweep(5200, 180, 0.09, 0.012)) * np.exp(-t / 0.03)), {})
    t = _t(0.07)
    x = rng.standard_normal(len(t)) * np.sign(np.sin(2 * np.pi * 730 * t)) * np.exp(-t / 0.025)
    out["glitch_a"] = (_tail(dsp.crush(np.tanh(x).astype(np.float32), 0.75), 3), {})
    t = _t(0.12)
    x = np.sin(2 * np.pi * 310 * t + 9 * np.exp(-t / 0.02) * np.sin(2 * np.pi * 1130 * t)) * np.exp(-t / 0.035)
    out["glitch_b"] = (_tail(x, 3), {})
    t = _t(0.05)
    out["blip"] = (_tail(_pulse(1760, 0.05, 0.25) * np.exp(-t / 0.02) * 0.6, 3), {})
    t = _t(0.25)
    x = dsp.bandpass(rng.standard_normal(len(t)), 300, 9000) * (np.sin(2 * np.pi * 55 * t) > 0) * np.exp(-t / 0.09)
    out["static"] = (_tail(x * 0.8), {})
    return out


# ---------------------------------------------------------------- basses (root C2)
def basses(rng) -> dict:
    out = {}
    root = 36
    f = _m(root)
    dur = 4.0
    t = _t(dur)
    saws = _saw(f * 2 ** (0.13 / 12), dur, 0.1) + _saw(f * 2 ** (-0.13 / 12), dur, 0.6) + 0.5 * _saw(f * 2, dur, 0.3)
    x = _svf_lp(saws, 420 + 260 * np.sin(2 * np.pi * 0.45 * t + 0.6), 0.3)
    x = 0.8 * np.tanh(x * 1.4) + 0.75 * np.sin(2 * np.pi * f * t)
    out["reese"] = (_tail(np.tanh(x * 1.1) * (1 - np.exp(-t / 0.004)), 80), {"root": root})

    x = np.sin(2 * np.pi * f * t) + 0.12 * np.sin(4 * np.pi * f * t)
    out["sub"] = (_tail(np.tanh(x * 1.5) * (1 - np.exp(-t / 0.004)), 80), {"root": root})

    dur = 0.8
    t = _t(dur)
    x = _svf_lp(_saw(f, dur), 160 + 3400 * np.exp(-t / 0.085), 0.84)
    out["acid"] = (_tail(np.tanh(x * 2.5) * np.exp(-t / 0.55), 20), {"root": root})

    dur = 2.4
    t = _t(dur)
    idx = 1.0 + 5.0 * np.exp(-t / 0.25)
    x = np.sin(2 * np.pi * f * t + idx * np.sin(2 * np.pi * f * t) + 0.5 * np.sin(2 * np.pi * f * 3.01 * t))
    x = 0.7 * np.tanh(x * 2.0) + 0.6 * np.sin(2 * np.pi * f * t)
    out["growl"] = (_tail(np.tanh(x) * (1 - np.exp(-t / 0.003)), 60), {"root": root})

    dur = 1.8
    x = np.sin(_sweep(f * 2.2, f, dur, 0.03)) * np.exp(-_t(dur) / 0.75)
    out["boom_808"] = (_tail(np.tanh(x * 3.0), 60), {"root": root})

    dur = 3.0
    t = _t(dur)
    wob = 0.5 + 0.5 * np.sin(2 * np.pi * 6.0 * t - np.pi / 2)
    x = _svf_lp(_saw(f, dur) + _pulse(f * 1.005, dur, 0.4), 180 + 1700 * wob, 0.6)
    x = 0.8 * np.tanh(x * 2.2) + 0.6 * np.sin(2 * np.pi * f * t)
    out["wobble"] = (_tail(np.tanh(x) * (1 - np.exp(-t / 0.004)), 60), {"root": root})
    return out


# ---------------------------------------------------------------- leads / stabs (single notes)
def stabs(rng) -> dict:
    out = {}
    root = 60  # C4
    f = _m(root)

    dur = 0.7
    t = _t(dur)
    x = _unison(f, dur, 7, 0.22, rng) + 0.5 * _unison(f / 2, dur, 3, 0.1, rng)
    x = _svf_lp(x, 500 + 6500 * np.exp(-t / 0.11), 0.25)
    out["saw_stab"] = (_tail(_shape(np.tanh(x * 0.8), np.exp(-t / 0.2) * (1 - np.exp(-t / 0.002))), 30), {"root": root})

    dur = 1.6
    t = _t(dur)
    glide = 2 ** ((-12 * np.exp(-t / 0.045)) / 12)
    x = np.zeros((len(t), 2))
    for i, d in enumerate((-0.38, -0.14, 0.0, 0.15, 0.36)):
        pwm = 0.5 + 0.32 * np.sin(2 * np.pi * (2.3 + 0.7 * i) * t + i)
        w = _saw(f / 2 * 2 ** (d / 12) * glide, dur, rng.random()) + 0.6 * _pulse(f / 4 * 2 ** (d / 12) * glide, dur, pwm, rng.random())
        a = (i / 4) * np.pi / 2
        x[:, 0] += w * np.cos(a)
        x[:, 1] += w * np.sin(a)
    x = dsp.lowpass(x / 2.2, 6000)
    out["hoover"] = (_tail(_shape(np.tanh(x * 1.6), np.minimum(1, np.exp(-(t - 1.1) / 0.2))), 60), {"root": root - 12})

    dur = 0.35
    t = _t(dur)
    x = _pulse(f, dur, 0.25) * np.exp(-t / 0.12) + 0.3 * _pulse(f * 2, dur, 0.5) * np.exp(-t / 0.05)
    out["chip"] = (_tail(dsp.lowpass(x, 9000) * 0.6, 8), {"root": root})

    dur = 0.5
    t = _t(dur)
    x = sum(a * np.sin(2 * np.pi * f * h * t) for h, a in ((0.5, 0.8), (1, 1.0), (1.5, 0.6), (2, 0.5), (3, 0.3), (4, 0.2)))
    x = x + 0.5 * dsp.highpass(rng.standard_normal(len(t)), 2000) * np.exp(-t / 0.003)
    out["organ"] = (_tail(np.tanh(x * 0.6) * np.minimum(1, np.exp(-(t - 0.18) / 0.08)) * 0.8, 10), {"root": root})

    dur = 2.0
    t = _t(dur)
    x = np.sin(2 * np.pi * f * t + 4.2 * np.exp(-t / 0.35) * np.sin(2 * np.pi * f * 3.5 * t))
    x2 = np.sin(2 * np.pi * f * 1.003 * t + 3.6 * np.exp(-t / 0.3) * np.sin(2 * np.pi * f * 3.5 * 1.003 * t) + 0.5)
    st = np.stack([x + 0.3 * x2, x2 + 0.3 * x], axis=1)
    out["bell"] = (_tail(_shape(st, np.exp(-t / 0.55)) * 0.5, 60), {"root": root})

    # plucked string (Karplus-Strong): a burst of noise circulating through a damped delay
    dur = 2.2
    n = int(dur * SR)
    period = SR / f - 0.5          # the averaging filter in the loop adds half a sample
    L = int(np.floor(period))
    frac = period - L
    buf = dsp.lowpass(rng.standard_normal(L + 1).astype(np.float32), 5000).astype(np.float64)
    y = np.zeros(n)
    y[: L + 1] = buf
    for i in range(L + 1, n):
        a = y[i - L] * (1 - frac) + y[i - L - 1] * frac
        b = y[i - L - 1] * (1 - frac) + y[i - L - 2] * frac
        y[i] = 0.4985 * (a + b)
    out["pluck"] = (_tail(np.tanh(y * 1.5) * 0.8, 80), {"root": root})

    dur = 1.0
    t = _t(dur)
    x = sum(_unison(_m(root + iv), dur, 3, 0.2, rng) for iv in (-12, 0, 12, 24))
    x = x + 1.2 * dsp.bandpass(rng.standard_normal((len(t), 2)), 500, 6000) * np.exp(-t / 0.03)[:, None]
    x = dsp.lowpass(x, 5200)
    out["orch_hit"] = (_tail(_shape(np.tanh(x * 0.6), np.exp(-t / 0.32)), 40), {"root": root})
    return out


# ---------------------------------------------------------------- pads (single notes, root C4)
def pads(rng) -> dict:
    out = {}
    root = 60
    f = _m(root)
    dur = 7.0
    t = _t(dur)
    x = _unison(f, dur, 9, 0.17, rng) + 0.6 * _unison(f / 2, dur, 5, 0.1, rng)
    x = dsp.lowpass(x, 2600)
    vib = 1 + 0.05 * np.sin(2 * np.pi * 5.3 * t + rng.random() * 6)
    out["strings"] = (_tail(_shape(x, np.minimum(1, t / 0.3) * vib) * 0.9, 500), {"root": root})

    x = _unison(f, dur, 7, 0.1, rng)
    x = dsp.bandpass(x, 600, 900) * 2.5 + dsp.bandpass(x, 1000, 1300) * 1.4 + dsp.bandpass(x, 2400, 3000) * 0.7
    vib = 1 + 0.09 * np.sin(2 * np.pi * 5.1 * t)
    out["choir"] = (_tail(_shape(x, np.minimum(1, t / 0.22) * vib) * 0.9, 500), {"root": root})

    x = _unison(f / 2, dur, 5, 0.08, rng)
    x = _svf_lp(x, 500 + 350 * np.sin(2 * np.pi * 0.13 * t), 0.45)
    x = x + 0.12 * dsp.bandpass(rng.standard_normal((len(t), 2)), 300, 1200)
    out["dark"] = (_tail(_shape(np.tanh(x * 1.2), np.minimum(1, t / 0.5)), 500), {"root": root})

    x = np.zeros((len(t), 2))
    for h, a in ((1, 1.0), (2.0, 0.5), (3.0, 0.22), (4.02, 0.12), (5.99, 0.08)):
        ph = rng.random(2) * 6.28
        trem = 1 + 0.25 * np.sin(2 * np.pi * (0.3 + 0.2 * h) * t + ph[0])
        x[:, 0] += a * np.sin(2 * np.pi * f * h * t + ph[0]) * trem
        x[:, 1] += a * np.sin(2 * np.pi * f * h * 1.002 * t + ph[1]) * trem
    out["glass"] = (_tail(_shape(x, np.minimum(1, t / 0.8)) * 0.45, 500), {"root": root})
    return out


# ---------------------------------------------------------------- transitions
def fx(rng) -> dict:
    out = {}
    dur = 3.0
    t = _t(dur)
    n = rng.standard_normal((len(t), 2))
    x = _svf_lp(n, 250 * (2 ** (t / dur * 5.5)), 0.7) - _svf_lp(n, 120 * (2 ** (t / dur * 5.5)), 0.2)
    out["riser_noise"] = (_tail(_shape(x, (t / dur) ** 2) * 0.7, 10), {})

    f = 110 * 2 ** (t / dur * 3)
    x = _unison(f, dur, 3, 0.15, rng)
    out["riser_tone"] = (_tail(_shape(dsp.lowpass(x, 5000), (t / dur) ** 1.5) * 0.5, 10), {})

    out["downlifter"] = (_tail(out["riser_noise"][0][::-1].copy(), 200), {})

    dur = 2.8
    t = _t(dur)
    boom = np.sin(_sweep(160, 36, dur, 0.08)) * np.exp(-t / 0.5)
    noise = dsp.highpass(rng.standard_normal((len(t), 2)), 1800) * (0.6 * np.exp(-t / 0.5) + 0.4 * np.exp(-t / 0.06))[:, None]
    x = np.tanh(boom * 2.5)[:, None] + 0.45 * noise
    wet = dsp.reverb(x.astype(np.float32), 2.4, 0.4)
    out["impact"] = (_tail(np.tanh(x + 0.5 * wet), 300), {})

    dur = 1.5
    t = _t(dur)
    noise = dsp.highpass(rng.standard_normal((len(t), 2)), 3000) * (0.6 * np.exp(-t / 0.4) + 0.4 * np.exp(-t / 0.05))[:, None]
    out["rev_swell"] = (_tail(noise[::-1].copy() * 0.8, 6), {})

    dur = 1.6
    t = _t(dur)
    f = 700 + 280 * np.sign(np.sin(2 * np.pi * 6.5 * t)) * np.minimum(1, t * 4)
    x = dsp.lowpass(_pulse(f, dur, 0.5), 3500) * np.minimum(1, (dur - t) * 6)
    out["siren"] = (_tail(x * 0.5, 30), {})

    dur = 0.35
    out["laser"] = (_tail(np.sin(_sweep(6000, 120, dur, 0.05)) * np.exp(-_t(dur) / 0.12) * 0.8), {})

    dur = 1.2
    t = _t(dur)
    x = np.sin(_sweep(90, 30, dur, 0.25)) * np.exp(-t / 0.4)
    out["sub_drop"] = (_tail(np.tanh(x * 2), 80), {})
    return out


GENERATORS = {"kick": kicks, "snare": snares, "perc": percs, "bass": basses, "stab": stabs, "pad": pads, "fx": fx}
