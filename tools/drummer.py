"""Plays written drum patterns on a multi-sampled acoustic kit and prints them as loops.

This is the build tool behind Shatterbox's onboard breaks. The kit is
Virtuosity Drums (Versilian Studios / Karoryfer, CC0): single hits of a real
kit, recorded through six microphone positions at up to 36 dynamics. A pattern
here is only a list of which drum is struck when and how hard; every sound in
the result is one of those recordings.

Because the tool knows exactly where each hit lands, it also writes perfect
slice points and hit types for the chopper, which no analysis of a finished
loop can match.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import soundfile as sf

from shatterbox import dsp
from shatterbox.dsp import SR

MICS = ("kickmic", "snaremic", "oh", "mid", "room", "lofi")
LEAD = 0.003          # every hit sounds this long after its slice starts
RING_MAX = {"crash": 3.0, "flatride": 2.5, "ride": 2.2, "hh": 1.6}

# pattern voice -> (kit piece, articulation)
VOICES = {
    "kk": ("kick", "snon"), "ko": ("kick", "snoff"),
    "sn": ("snare", "center"), "so": ("snare", "offcenter"), "rs": ("snare", "rimshot"),
    "xs": ("snare", "crossstick"), "fl": ("snare", "flam"), "bz": ("snare", "buzz"), "sm": ("snare", "muted"),
    "hh": ("hh", "closed"), "hf": ("hh", "half"), "h3": ("hh", "34"), "ho": ("hh", "open"), "hp": ("hh", "pedal"),
    "rd": ("ride", "ride"), "rb": ("ride", "bell"), "cr": ("crash", "crash"), "cz": ("crash", "sizzle"),
    "fr": ("flatride", "ride"), "t1": ("htom", "center"), "t2": ("ltom", "center"),
}
HAT_CHOKERS = {"hh", "hp", "hf", "h3", "ho"}


def _natural(s: str):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)]


class Kit:
    """Index of the sample folder: (piece, articulation) -> velocity layers -> round robins -> mic -> file."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.index: dict[tuple[str, str], dict[int, dict[int, dict[str, Path]]]] = {}
        pat = re.compile(r"^(?P<mic>[a-z]+)_(?P<piece>[a-z]+)_(?P<art>[a-z0-9]+)_vl(?P<vl>\d+)(?:_rr(?P<rr>\d+))?\.(flac|wav)$")
        for mic in MICS:
            for p in sorted((self.root / mic).rglob("*")):
                m = pat.match(p.name)
                if not m or m["mic"] != mic:
                    continue
                layers = self.index.setdefault((m["piece"], m["art"]), {})
                layers.setdefault(int(m["vl"]), {}).setdefault(int(m["rr"] or 1), {})[mic] = p
        self._cache: dict[Path, np.ndarray] = {}
        self._last_rr: dict[tuple[str, str], int] = {}

    def _load(self, path: Path) -> np.ndarray:
        a = self._cache.get(path)
        if a is None:
            data, sr = sf.read(str(path), dtype="float32", always_2d=True)
            if data.shape[1] == 1:
                data = np.repeat(data, 2, axis=1)
            a = dsp.resample_to_sr(data, sr)
            self._cache[path] = a
        return a

    def hit(self, piece: str, art: str, vel: float, rng) -> tuple[dict[str, np.ndarray], int]:
        """Pick a recording for this velocity. Returns ({mic: stereo audio}, onset sample)."""
        layers = self.index[(piece, art)]
        vls = sorted(layers)
        vl = vls[int(np.clip(round(vel * len(vls) - 0.5 + rng.normal(0, 0.25)), 0, len(vls) - 1))]
        rrs = sorted(layers[vl])
        last = self._last_rr.get((piece, art), -1)
        choices = [r for r in rrs if r != last] or rrs
        rr = choices[int(rng.integers(0, len(choices)))]
        self._last_rr[(piece, art)] = rr
        mics = {mic: self._load(p) for mic, p in layers[vl][rr].items()}
        ref = mics.get({"kick": "kickmic", "snare": "snaremic"}.get(piece, "oh"), next(iter(mics.values())))
        mag = np.abs(ref).max(axis=1)
        pk = float(mag.max())
        onset = int(np.argmax(mag > 0.1 * pk)) if pk > 0 else 0
        return mics, onset


# ---------------------------------------------------------------- characters
# How the microphones are balanced and what the drum bus does. These are the
# "recording engineers": the same performance sounds tight, roomy or wrecked.
CHARACTERS = {
    "tight": dict(crest=12.5, parallel=0.35, mics=dict(kickmic=0.75, snaremic=0.8, oh=0.8, mid=0.25, room=0.10, lofi=0.0),
                  comp=(-22.0, 4.0, 6.0, 120.0), sat=0.3, width=0.8, hp=38, lp=17000, room_squash=0.0,
                  eq=[("lowshelf", 90, 1.0, 0.7), ("peak", 4200, 2.0, 0.9), ("highshelf", 8000, 3.5, 0.7)]),
    "room": dict(crest=11.0, parallel=0.4, mics=dict(kickmic=0.8, snaremic=0.5, oh=0.55, mid=0.5, room=0.8, lofi=0.0),
                 comp=(-20.0, 5.0, 6.0, 160.0), sat=0.3, width=1.0, hp=35, lp=16000, room_squash=0.7,
                 eq=[("lowshelf", 80, 1.5, 0.7), ("peak", 3200, 1.5, 0.9), ("highshelf", 8000, 2.0, 0.7)]),
    "dusty": dict(crest=10.5, parallel=0.4, mics=dict(kickmic=0.75, snaremic=0.45, oh=0.25, mid=0.3, room=0.3, lofi=1.1),
                  comp=(-20.0, 4.0, 5.0, 130.0), sat=0.5, width=0.25, hp=55, lp=8500, room_squash=0.4,
                  eq=[("lowshelf", 110, 1.5, 0.7), ("peak", 1800, 2.0, 0.8), ("highshelf", 7000, -2.0, 0.7)]),
    "crush": dict(crest=9.0, parallel=0.5, mics=dict(kickmic=1.0, snaremic=0.9, oh=0.6, mid=0.45, room=0.6, lofi=0.3),
                  comp=(-26.0, 9.0, 3.0, 100.0), sat=0.65, width=0.85, hp=40, lp=15000, room_squash=1.0,
                  eq=[("lowshelf", 85, 1.5, 0.7), ("peak", 3800, 3.0, 0.9), ("highshelf", 8000, 2.0, 0.7)]),
    "open": dict(crest=13.5, parallel=0.25, mics=dict(kickmic=0.6, snaremic=0.45, oh=0.85, mid=0.4, room=0.35, lofi=0.0),
                 comp=(-19.0, 3.0, 15.0, 150.0), sat=0.2, width=1.0, hp=32, lp=19000, room_squash=0.0,
                 eq=[("lowshelf", 80, 1.0, 0.7), ("highshelf", 8000, 2.5, 0.7)]),
}

# per-piece level trims on top of the mic balance (the kit is a jazz kit: quiet kick, loud cymbals)
PIECE_TRIM = {"kick": 0.45, "snare": 1.0, "hh": 2.6, "ride": 2.2, "crash": 0.8, "flatride": 1.0, "htom": 0.85, "ltom": 0.85}
FEEL = {  # voice group -> (timing sigma s, push s; negative = ahead of the beat)
    "kick": (0.0030, 0.0), "snare": (0.0030, 0.0025), "ghost": (0.0050, 0.0010), "hat": (0.0028, -0.0015),
    "cym": (0.0030, 0.0), "tom": (0.0035, 0.0010),
}


def _group(voice: str, vel: float) -> str:
    if voice in ("kk", "ko"):
        return "kick"
    if voice == "bz":
        return "snare" if vel >= 0.75 else "ghost"
    if voice in ("sn", "so", "rs", "xs", "fl", "sm"):
        return "snare" if vel >= 0.5 else "ghost"
    if voice in ("t1", "t2"):
        return "tom"
    if voice in HAT_CHOKERS:
        return "hat"
    return "cym"


def parse_hits(bars: list[dict], swing16: float = 0.5, swing8: float = 0.5) -> list[dict]:
    """Expand per-bar pattern strings into hits: {voice, step (float, in 16ths), vel, grid (int step)}."""
    hits = []
    for b, bar in enumerate(bars):
        for key, row in bar.items():
            half = key.endswith("+")
            voice = key.rstrip("+")
            if voice not in VOICES:
                raise KeyError(f"unknown voice {key!r}")
            row = row.replace(" ", "")
            if len(row) != 16:
                raise ValueError(f"{key} in bar {b + 1} has {len(row)} steps, expected 16: {row!r}")
            for i, ch in enumerate(row):
                if ch == ".":
                    continue
                step = b * 16 + i + (0.5 if half else 0.0)
                hits.append({"voice": voice, "vel": int(ch) / 9.0, "grid": b * 16 + i, "step": step, "half": half})
    for h in hits:
        if not h["half"]:
            h["step"] += swing_offset(h["grid"], swing16, swing8)
    return sorted(hits, key=lambda h: h["step"])


def swing_offset(grid: int, swing16: float, swing8: float) -> float:
    """How late (in 16th steps) this grid position is played."""
    i = grid % 4
    off = 0.0
    if i == 2:
        off += (swing8 - 0.5) * 4.0
    if i % 2 == 1:
        off += (swing16 - 0.5) * 2.0
    return off


def perform(kit: Kit, bars: list[dict], bpm: float, character: str = "tight", seed: int = 0,
            swing16: float = 0.5, swing8: float = 0.5, humanize: float = 1.0, kick_ring: float | None = None,
            trims: dict | None = None) -> tuple[np.ndarray, dict]:
    """Render a seamless loop. Returns (stereo audio, metadata with exact slices and hit kinds)."""
    rng = np.random.default_rng(seed)
    ch = CHARACTERS[character]
    step = 60.0 / bpm / 4.0
    n_steps = len(bars) * 16
    n = int(round(n_steps * step * SR))
    hits = parse_hits(bars, swing16, swing8)
    trims = {**PIECE_TRIM, **(trims or {})}
    if kick_ring is None:   # a fast break needs a short kick or the low end turns to soup
        kick_ring = float(np.clip(0.115 * (100.0 / bpm), 0.055, 0.13))

    # timing and dynamics of the performance
    for h in hits:
        g = _group(h["voice"], h["vel"])
        sigma, push = FEEL[g]
        jitter = rng.normal(0, sigma) * humanize + push * humanize
        if h["grid"] == 0 and h["step"] == 0:
            jitter = 0.0
        h["time"] = max(0.0, h["step"] * step + jitter)
        h["vel"] = float(np.clip(h["vel"] * (1.0 + rng.normal(0, 0.05) * humanize), 0.04, 1.0))
        h["group"] = g
    hits.sort(key=lambda h: h["time"])

    buses = {mic: np.zeros((n, 2), np.float32) for mic in MICS}

    def add(bus: np.ndarray, at: int, data: np.ndarray) -> None:
        at %= n
        pos = 0
        while pos < len(data):
            k = min(n - at, len(data) - pos)
            bus[at:at + k] += data[pos:pos + k]
            pos += k
            at = 0

    hat_times = [h["time"] for h in hits if h["voice"] in HAT_CHOKERS]
    for h in hits:
        piece, art = VOICES[h["voice"]]
        mics, onset = kit.hit(piece, art, h["vel"], rng)
        start = int(round((h["time"] + LEAD) * SR)) - onset
        keep = None
        if piece in RING_MAX:
            keep = int(RING_MAX[piece] * SR)
        if h["voice"] in ("ho", "hf", "h3"):      # the next hat stroke closes an open hat
            later = [t for t in hat_times if t > h["time"] + 1e-4] or [hat_times[0] + n / SR]
            keep = min(keep or 10 ** 9, int((later[0] - h["time"]) * SR) + onset)
        trim = np.float32(trims.get(piece, 1.0))
        for mic, data in mics.items():
            if mic == "kickmic" and piece not in ("kick", "htom", "ltom"):
                continue
            d = data
            if keep is not None and len(d) > keep:
                d = d[:keep].copy()
                dsp.fade(d, 0, min(len(d), int(0.035 * SR)))
            if piece == "kick" and kick_ring > 0:
                t = np.arange(len(d), dtype=np.float32) / SR
                env = np.exp(-np.maximum(t - 0.06, 0) / np.float32(kick_ring))
                d = d * env[:, None]
            add(buses[mic], start, d * trim)

    def looped(fn, x):
        """Run a filter over the loop twice and keep the second pass, so it is seamless."""
        return fn(np.concatenate([x, x]))[len(x):]

    kickbus = looped(lambda x: dsp.eq(dsp.highpass(x, 45), [("lowshelf", 95, -2.0, 0.7), ("peak", 185, 5.0, 0.9),
                                                             ("peak", 3500, 9.0, 1.0), ("peak", 1200, 4.0, 1.0)]),
                     buses["kickmic"])
    snarebus = looped(lambda x: dsp.eq(dsp.highpass(x, 90), [("peak", 210, 2.0, 1.0), ("highshelf", 6500, 3.0, 0.7)]), buses["snaremic"])
    room = buses["room"]
    if ch["room_squash"] > 0:
        room = looped(lambda x: dsp.compress(x, -30.0, 8.0, 2.0, 90.0, makeup_db=9.0 * ch["room_squash"], mix=ch["room_squash"]), room)
    g = ch["mics"]
    mix = (kickbus * g["kickmic"] + snarebus * g["snaremic"] + buses["oh"] * g["oh"] + buses["mid"] * g["mid"]
           + room * g["room"] + dsp.lowpass(buses["lofi"], 9000) * g["lofi"])
    mix = dsp.normalize(mix, 0.7)

    def bus_chain(x):
        y = dsp.highpass(x, ch["hp"])
        y = dsp.eq(y, ch["eq"])
        t, r, a, rel = ch["comp"]
        y = dsp.compress(y, t, r, a, rel, makeup_db=-t * (1 - 1 / r) * 0.5)
        if ch["parallel"] > 0:   # a smashed copy underneath brings up ghost notes, hats and room
            smashed = dsp.compress(y, -38.0, 12.0, 1.0, 70.0, makeup_db=14.0)
            y = (1.0 - 0.5 * ch["parallel"]) * y + ch["parallel"] * smashed
        y = dsp.saturate(y, ch["sat"])
        if ch["lp"] < 18500:
            y = dsp.lowpass(y, ch["lp"], 4)
        return dsp.width(y, ch["width"])

    mix = looped(bus_chain, mix)
    mix = _clip_to_crest(dsp.normalize(mix, 1.0), ch["crest"])   # round off the tallest transients, as tape and samplers did
    mix = dsp.normalize(mix, 0.94)

    # slice map: one slice per 16th, starting just before the earliest hit of that step
    starts = np.zeros(n_steps + 1, np.int64)
    kinds = []
    for i in range(n_steps):
        here = [h for h in hits if h["grid"] == i]
        nominal = (i + swing_offset(i, swing16, swing8)) * step
        t0 = min([h["time"] for h in here if not h["half"]] or [nominal])
        starts[i] = max(0, int(round((t0 + LEAD) * SR)) - int(0.003 * SR))
        groups = {h["group"] for h in here}
        loud_snare = any(h["group"] == "snare" for h in here)
        if "kick" in groups:
            kinds.append("k")
        elif loud_snare or any(h["group"] == "tom" and h["vel"] > 0.5 for h in here):
            kinds.append("s")
        elif "ghost" in groups or "tom" in groups:
            kinds.append("g")
        elif groups:
            kinds.append("h")
        else:
            kinds.append("q")
    starts[0], starts[n_steps] = 0, n
    starts = np.maximum.accumulate(starts)
    meta = {"bpm": float(bpm), "bars": len(bars), "slices": [int(v) for v in starts], "kinds": "".join(kinds)}
    return mix.astype(np.float32), meta


def _crest_db(x: np.ndarray) -> float:
    return float(20 * np.log10(np.abs(x).max() / (np.sqrt((x ** 2).mean()) + 1e-12)))


def _clip_to_crest(x: np.ndarray, target_db: float) -> np.ndarray:
    """Soft-clip just hard enough that peak-to-RMS lands on the target (never adds dynamics)."""
    if _crest_db(x) <= target_db:
        return x
    lo, hi = 0.0, 14.0
    for _ in range(14):
        mid = (lo + hi) / 2
        if _crest_db(dsp.soft_clip(x, mid, 0.7)) > target_db:
            lo = mid
        else:
            hi = mid
    return dsp.soft_clip(x, hi, 0.7)


def one_shot(kit: Kit, voice: str, vel: float, character: str = "tight", seed: int = 0, seconds: float = 2.5,
             kick_ring: float = 0.25, keep: float | None = None) -> np.ndarray:
    """A single hit through the same microphones and bus as the breaks."""
    bars = [{voice: f"{max(1, int(round(vel * 9)))}" + "." * 15}]
    bpm = 60.0 / (seconds / 16) / 4.0     # one bar lasts `seconds`, long enough to ring out
    audio, _ = perform(kit, bars, bpm, character, seed, humanize=0.0, kick_ring=kick_ring)
    audio = audio[: int((keep or seconds * 0.9) * SR)].copy()
    tail = np.abs(audio).max(axis=1)
    live = np.nonzero(tail > 0.004 * tail.max())[0]
    if len(live):
        audio = audio[: min(len(audio), int(live[-1]) + int(0.03 * SR))]
    dsp.fade(audio, 0, min(len(audio), int(0.04 * SR)))
    return dsp.normalize(audio, 0.92)
