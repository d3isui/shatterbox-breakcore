"""Offline renderer: turns sections of events into audio."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
from scipy import signal

from . import dsp
from .dsp import SR
from .model import Project, Section, Track
from .samples import Library

TAIL = int(2.0 * SR)   # ring-out kept after every section
DUCKED = ("bass", "lead", "pad")


def _read(src: np.ndarray, start: int, end: int, rate: float, reverse: bool, max_out: int) -> np.ndarray:
    """Read stereo src[start:end] at a playback rate (4-point cubic interpolation)."""
    n_src = end - start
    if n_src <= 2 or max_out <= 0:
        return np.zeros((0, 2), np.float32)
    n_out = int(min((n_src - 1) / rate, max_out))
    if n_out <= 0:
        return np.zeros((0, 2), np.float32)
    if abs(rate - 1.0) < 1e-9:
        seg = src[start:start + n_out] if not reverse else src[end - n_out:end][::-1]
        return seg.astype(np.float32, copy=True)
    pos = np.arange(n_out, dtype=np.float64) * rate
    if reverse:
        pos = (n_src - 1) - pos
    pos += start
    i1 = np.floor(pos).astype(np.int64)
    t = (pos - i1).astype(np.float32)[:, None]
    hi = len(src) - 1
    p0 = src[np.clip(i1 - 1, 0, hi)]
    p1 = src[np.clip(i1, 0, hi)]
    p2 = src[np.clip(i1 + 1, 0, hi)]
    p3 = src[np.clip(i1 + 2, 0, hi)]
    return p1 + 0.5 * t * (p2 - p0 + t * (2 * p0 - 5 * p1 + 4 * p2 - p3 + t * (3 * (p1 - p2) + p3 - p0)))


SLICE_LEAD = 100       # source samples of air that every slice carries before its hit


def _place(buf: np.ndarray, at: float, src: np.ndarray, start: int, end: int, rate: float,
           reverse: bool, gate: float, gain: float, release: int = 110, lead: int = 0, fill: bool = False) -> None:
    """Add one hit to a track buffer.

    lead  : source samples before the transient; the hit is placed early by that much so it lands on the grid.
    fill  : if the audio runs out before the gate closes, let it die away instead of stopping dead.
    """
    rate = max(rate, 0.02)
    at_i = int(round(at - (lead / rate if not reverse else 0)))
    if at_i < 0:
        start = min(end - 3, start + int(-at_i * rate))
        at_i = 0
    if at_i >= len(buf):
        return
    max_out = int(min(gate + release, len(buf) - at_i))
    seg = _read(src, start, end, rate, reverse, max_out)
    n = len(seg)
    if n == 0:
        return
    if fill and n < max_out - 64 and n > 256:
        # mirror the last few milliseconds back and forth under a fast decay: a tail, not a hole
        m = int(min(n // 2, 0.03 * SR))
        need = max_out - n
        piece = seg[n - m:][::-1]
        reps = int(np.ceil(need / m))
        ext = np.concatenate([piece if r % 2 == 0 else piece[::-1] for r in range(reps)])[:need]
        ext = ext * np.exp(-np.arange(need, dtype=np.float32) / np.float32(0.035 * SR))[:, None]
        k = min(64, m)
        seg[n - k:] *= np.linspace(1.0, 0.7, k, dtype=np.float32)[:, None]
        ext[:k] *= np.linspace(0.7, 1.0, k, dtype=np.float32)[:, None]
        seg = np.concatenate([seg, ext])
        n = len(seg)
    seg *= np.float32(gain)
    dsp.fade(seg, min(12, n // 8), min(release, n // 3))
    buf[at_i:at_i + n] += seg


def render_track(project: Project, section: Section, track: Track, lib: Library, n_total: int) -> np.ndarray:
    """Dry stereo render of one track (before filters and distortion)."""
    buf = np.zeros((n_total, 2), np.float32)
    smp = lib.get(track.sample)
    if smp is None or not track.events:
        return buf
    src = smp.audio()
    if len(src) < 8:
        return buf
    level = smp.gain
    step_n = project.step_seconds * SR
    total_steps = section.bars * project.steps_per_bar
    kind = track.kind
    events = sorted(track.events, key=lambda e: e.step)
    tune = 2.0 ** (track.tune / 12.0)
    if kind == "break":
        starts, _ = smp.slices()
        nsl = len(starts) - 1
        base = tune * (project.bpm / smp.bpm if track.sync else 1.0)
    for idx, e in enumerate(events):
        if e.step >= total_steps or e.step < 0:
            continue
        t0 = e.step * step_n
        span = max(1, e.length) * step_n
        nrt = max(1, int(e.retrig))
        sub = span / nrt
        g = e.gain * level
        if kind == "break":
            if nrt == 1 and not e.reverse:
                rate = base * 2.0 ** (e.pitch / 12.0)
                for j in range(max(1, e.length)):
                    sl = (e.slice + j) % nsl
                    _place(buf, t0 + j * step_n, src, int(starts[sl]), int(starts[sl + 1]), rate, False, step_n, g,
                           lead=SLICE_LEAD, fill=True)
            elif nrt == 1:
                sl = e.slice % nsl
                sl_end = min(sl + max(1, e.length), nsl)
                _place(buf, t0, src, int(starts[sl]), int(starts[sl_end]), base * 2.0 ** (e.pitch / 12.0), True, span, g)
            else:
                sl = e.slice % nsl
                for k in range(nrt):
                    rate = base * 2.0 ** ((e.pitch + e.ramp * k) / 12.0)
                    _place(buf, t0 + k * sub, src, int(starts[sl]), int(starts[sl + 1]), rate, e.reverse, sub, g,
                           lead=SLICE_LEAD)
        elif kind == "oneshot":
            nxt = events[idx + 1].step * step_n if idx + 1 < len(events) else float("inf")
            for k in range(nrt):
                at = t0 + k * sub
                gate = sub if k < nrt - 1 else max(sub, nxt - at)
                rate = tune * 2.0 ** ((e.pitch + e.ramp * k) / 12.0)
                _place(buf, at, src, 0, len(src), rate, e.reverse, min(gate, 60 * SR), g)
        else:  # note
            for k in range(nrt):
                rate = tune * 2.0 ** ((e.pitch + e.ramp * k) / 12.0)
                _place(buf, t0 + k * sub, src, 0, len(src), rate, e.reverse, sub, g, release=1100)
    return buf


def _sweep(x: np.ndarray, kind: str, f0: float, f1: float, n_section: int) -> np.ndarray:
    """Filter that moves from f0 to f1 over the section (a cross-fade between the two settings)."""
    flt = dsp.highpass if kind == "hp" else dsp.lowpass
    off = 20.0 if kind == "hp" else 19500.0
    a = flt(x, f0) if abs(f0 - off) > 1 else x
    b = flt(x, f1)
    w = np.clip(np.arange(len(x), dtype=np.float32) / max(1, n_section), 0.0, 1.0) ** 1.6
    return a + (b - a) * w[:, None]


def _track_fx(x: np.ndarray, t: Track, n_section: int) -> np.ndarray:
    if t.hp_to > 20:
        x = _sweep(x, "hp", max(t.hp, 20.0), t.hp_to, n_section)
    elif t.hp > 20:
        x = dsp.highpass(x, t.hp)
    if 20 < t.lp_to < 19000:
        x = _sweep(x, "lp", t.lp if 20 < t.lp < 19000 else 19500.0, t.lp_to, n_section)
    elif 20 < t.lp < 19000:
        x = dsp.lowpass(x, t.lp)
    x = dsp.drive(x, t.drive)
    x = dsp.crush(x, t.crush)
    if t.role == "bass":      # keep the low end in the middle
        x = dsp.width(x, 0.0)
    return (x * np.float32(t.gain)).astype(np.float32)


def _duck_env(project: Project, section: Section, n_total: int) -> np.ndarray | None:
    if section.duck <= 0.01:
        return None
    kick = section.track("kick")
    if kick is None or kick.mute or not kick.events:
        return None
    step_n = project.step_seconds * SR
    imp = np.zeros(n_total, np.float32)
    for e in kick.events:
        nrt = max(1, e.retrig)
        for k in range(nrt):
            i = int((e.step + k * e.length / nrt) * step_n)
            if 0 <= i < n_total:
                imp[i] = 1.0
    a = float(np.exp(-1.0 / (0.085 * SR)))
    env = np.minimum(signal.lfilter([1.0], [1.0, -a], imp), 1.0)
    return (1.0 - section.duck * env).astype(np.float32)


def render_section(project: Project, section: Section, lib: Library, only_role: str | None = None) -> tuple[np.ndarray, int]:
    """Render one section, unmastered. Returns (stereo audio with tail, section length in frames)."""
    n = int(round(section.bars * project.steps_per_bar * project.step_seconds * SR))
    n_total = n + TAIL
    mix = np.zeros((n_total, 2), np.float32)
    bus = np.zeros((n_total, 2), np.float32)
    any_solo = any(t.solo for t in section.tracks)
    duck = _duck_env(project, section, n_total)
    for t in section.tracks:
        if t.mute or (any_solo and not t.solo) or (only_role and t.role != only_role):
            continue
        if not t.events:
            continue
        x = render_track(project, section, t, lib, n_total)
        x = _track_fx(x, t, n)
        if duck is not None and t.role in DUCKED:
            x *= duck[:, None]
        if abs(t.pan) > 1e-3:
            x[:, 0] *= np.float32(min(1.0, 1.0 - t.pan))
            x[:, 1] *= np.float32(min(1.0, 1.0 + t.pan))
        mix += x
        if t.send > 0.005:
            bus += x * np.float32(t.send)
    if np.any(bus):
        space = project.knobs.get("space", 0.25)
        mix += dsp.reverb(dsp.highpass(bus, 180), 0.9 + 2.2 * space, 0.45) * np.float32(0.5)
    return mix, n


class RenderCache:
    """Keeps rendered sections so editing one section does not re-render the song."""

    def __init__(self, max_items: int = 48):
        self.items: dict[str, tuple[np.ndarray, int]] = {}
        self.max_items = max_items

    @staticmethod
    def key(project: Project, section: Section) -> str:
        blob = json.dumps([project.bpm, project.beats, project.knobs.get("space"), section.to_dict()], sort_keys=True)
        # a sample swapped on disk (re-import, new bar count) must not hit a stale render
        return hashlib.md5(blob.encode()).hexdigest()

    def get(self, project: Project, section: Section, lib: Library) -> tuple[np.ndarray, int]:
        k = self.key(project, section)
        hit = self.items.pop(k, None)
        if hit is None:
            hit = render_section(project, section, lib)
        self.items[k] = hit
        while len(self.items) > self.max_items:
            self.items.pop(next(iter(self.items)))
        return hit

    def clear(self) -> None:
        self.items.clear()


def render_project(project: Project, lib: Library, sections: list[int] | None = None, wrap: bool = False,
                   cache: RenderCache | None = None, only_role: str | None = None,
                   mastered: bool = True, preview: bool = False) -> np.ndarray:
    """Render sections end to end.

    wrap=True folds the ring-out back onto the start so the result loops seamlessly;
    otherwise the ring-out is kept at the end.
    """
    idxs = list(range(len(project.sections))) if sections is None else sections
    parts = []
    for i in idxs:
        s = project.sections[i]
        if only_role or cache is None:
            parts.append(render_section(project, s, lib, only_role))
        else:
            parts.append(cache.get(project, s, lib))
    total = sum(n for _, n in parts)
    out = np.zeros((total + TAIL, 2), np.float32)
    pos = 0
    for audio, n in parts:
        out[pos:pos + len(audio)] += audio
        pos += n
    if wrap and total > 0:
        k = min(TAIL, total)
        out[:k] += out[total:total + k]
        out = out[:total]
    else:
        out = _trim_tail(out, total)
    if mastered:
        out = dsp.master(out, project.master_drive, loudness=project.loudness, fast=preview)
    return out


def _trim_tail(x: np.ndarray, keep: int) -> np.ndarray:
    tail = np.abs(x[keep:]).max(axis=1)
    idx = np.nonzero(tail > 2e-3 * (float(np.abs(x).max()) + 1e-9))[0]
    end = keep + (int(idx[-1]) + 1 if len(idx) else 0)
    y = x[:end].copy()
    k = min(2000, end - keep)
    if k > 0:
        y[end - k:] *= np.linspace(1, 0, k, dtype=np.float32)[:, None]
    return y


def audition(project: Project, track: Track, event, lib: Library, max_seconds: float = 2.0) -> np.ndarray:
    """One step of one track on its own, with the track's tuning and effects, for previewing."""
    one = event.copy()
    one.step = 0
    one.length = max(1, min(one.length, project.steps_per_bar))
    solo = Track.from_dict({**track.to_dict(), "events": [one.to_list()], "mute": False, "solo": False,
                            "hp_to": 0.0, "lp_to": 0.0})
    audio, _ = render_section(project, Section(name="audition", kind="loop", bars=1, tracks=[solo]), lib)
    audio = audio[: int(max_seconds * SR)]
    mag = np.abs(audio).max(axis=1)
    peak = float(mag.max())
    if peak < 1e-6:
        return audio[:0]
    live = np.nonzero(mag > 0.003 * peak)[0]
    audio = audio[: min(len(audio), int(live[-1]) + 2000)].copy()
    dsp.fade(audio, 0, min(len(audio), 1500))
    return (audio * np.float32(0.6 / peak)).astype(np.float32)


def section_offsets(project: Project) -> list[int]:
    """Start frame of every section, plus the total length as the final entry."""
    out, pos = [], 0
    for s in project.sections:
        out.append(pos)
        pos += int(round(s.bars * project.steps_per_bar * project.step_seconds * SR))
    out.append(pos)
    return out


def write_audio(path: str | Path, audio: np.ndarray) -> None:
    """Write by extension: wav, flac, ogg, mp3, aiff."""
    import soundfile as sf

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower()
    a = np.clip(audio, -1.0, 1.0)
    if ext in (".wav", ".aiff", ".aif", ".flac"):
        sf.write(str(path), a, SR, subtype="PCM_16")
    else:
        # lossy codecs overshoot: leave them room so the decoded file does not clip
        a = a * np.float32(10.0 ** (-1.5 / 20.0))
        # compressed encoders in libsndfile can crash on one huge write; feed them in blocks
        with sf.SoundFile(str(path), "w", samplerate=SR, channels=a.shape[1]) as f:
            for i in range(0, len(a), SR):
                f.write(a[i:i + SR])


def write_stems(project: Project, lib: Library, out_dir: str | Path, wrap: bool = False) -> list[Path]:
    """One file per track role, unmastered but level-matched to each other."""
    import soundfile as sf

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    full = render_project(project, lib, wrap=wrap, mastered=False)
    ref = float(np.percentile(np.abs(full), 99.9)) or 1.0
    paths = []
    roles = []
    for s in project.sections:
        for t in s.tracks:
            if t.events and t.role not in roles:
                roles.append(t.role)
    for role in roles:
        a = render_project(project, lib, wrap=wrap, only_role=role, mastered=False) * np.float32(0.5 / ref)
        if len(a) < len(full):   # keep every stem the same length so they line up in a DAW
            a = np.concatenate([a, np.zeros((len(full) - len(a), 2), np.float32)])
        a = a[: len(full)]
        p = out_dir / f"{role}.wav"
        sf.write(str(p), a, SR, subtype="FLOAT")
        paths.append(p)
    return paths
