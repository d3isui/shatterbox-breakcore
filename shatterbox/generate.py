"""The generator: seed + knobs + preset -> sections full of events.

How a break gets chopped
  Every break arrives as 16 slices per bar, each tagged as a kick, snare,
  ghost note, hat or tail. Rhythms are written in that drum language as
  16-step templates ("K..S..K..S..K.S."): the chopper then fills each letter
  with a matching slice of whatever break is loaded, lets it ring through the
  dots, and patches holes with hats. On top of that come the edits that make
  it breakcore: rolls, stutters, pitch ramps, reversed hits, drop-outs.

Structure of a generated project
  theme   : what stays recognisable across a song (key, chords, bass and lead
            riffs, the two main chop patterns, the kick pattern). From project.seed.
  section : one arrangement block (intro, build, drop ...). Each has its own
            seed, so any section can be re-rolled without touching the others.
"""
from __future__ import annotations

import copy
import math

import numpy as np

from .model import DEFAULT_KNOBS, ROLE_ORDER, ROLES, Event, Project, Section, Track
from .presets import DEFAULT_PRESET, PRESETS, PROGRESSIONS, SCALES
from .samples import Library, Sample

# ---------------------------------------------------------------- drum language
# K kick   S snare   G ghost note   H hat   N whatever the break plays here
# .  let the previous hit carry on      _  silence
TEMPLATES: dict[int, list[str]] = {
    0: ["N...N...N...N...", "N.......N.......", "N...N...N.......", "N...........N..."],
    1: ["K...S...K.K.S...", "K.K.S..S.SK.S..S", "K..KS...K.K.S.S.", "K...S..K..K.S...", "K.H.S.H.KK..S.H.",
        "K..S..S.K...S...", "K.K.S...K.KKS.G.", "N...S...K..KS...", "K..K..S.N.......", "K.G.S.GK.GK.S.G."],
    2: ["K..S..K..S..K.S.", "K.S..S.KS..K.S.S", "KK.S.KK.S.K.S.SS", "K.SK.S..K.SKSS.S", "S..K..S.K..S.SK.",
        "K.K.SSK.K.S.KSS.", "K..K..S...K.S.GS", "K.KSS.K.S.KS.S.K", "K..SG.SK.S.GK.S.", "KS.KS.K.S.KS.SG."],
    3: ["KSKSSKSKKSSKSSSS", "K.SSK.SSKSKSS.SS", "SSK.SSK.SKSKSSKS", "KK.SS.KKS.SSKSKS", "KSGSKSGSKKSSKSSS",
        "K.KSKSS.KSKSSKSS"],
}
FILLS = ["K.K.S...S.S.SSSS", "K...S.S.S.SSS.SS", "K..S..S..S..S.S.", "K.S.K.S.SSS.SSSS", "N...N...S.S.SSSS",
         "K.K.S.K.S..S.._.", "K..S..K.SS.SS.SS", "N.......SSSSSSSS", "K.S.S.K.S.S.S_S_", "KK.SKK.SKKSSKSSS"]
HALFTIME = ["K.......S.......", "K.....K.S.......", "K.......S.....S.", "K..K....S.......", "N.......S......."]
BEAT_ORDER = {2: [0, 3], 3: [0, 1, 3], 4: [0, 1, 2, 3], 5: [0, 1, 2, 1, 3], 6: [0, 1, 2, 3, 2, 3], 7: [0, 1, 2, 3, 0, 1, 3],
              8: [0, 1, 2, 3, 0, 1, 2, 3], 9: [0, 1, 2, 3, 0, 1, 2, 1, 3]}

# per-section-kind multipliers and switches
PROFILES: dict[str, dict] = {
    "loop":      dict(),
    "drop":      dict(hit=True),
    "mayhem":    dict(chaos=1.5, stutter=1.5, pitch=1.4, reverse=1.3, kicks=1.3, mash=0.3, hit=True),
    "intro":     dict(chaos=0.35, stutter=0.4, density=0.85, kicks=0.0, bass=0.0, perc=0.5, snare=False,
                      break_hp=500.0, break_lp=900.0, break_lp_to=12000.0, break_gain=0.75, pad=True, lead=False),
    "build":     dict(chaos=0.6, kicks=0.0, bass=0.6, break_hp=120.0, break_hp_to=1700.0, bass_hp_to=350.0,
                      snare_build=True, riser=True, pad=True),
    "breakdown": dict(chaos=0.4, density=0.8, stutter=0.6, kicks=0.0, bass=0.7, perc=0.3, snare=False, halftime=True,
                      break_lp=3200.0, break_send=0.35, pad=True, sustain_bass=True),
    "outro":     dict(chaos=0.4, density=0.7, kicks=0.0, bass=0.0, perc=0.5, break_lp=9000.0, break_lp_to=500.0,
                      pad=True, lead=False),
}

MIX = {  # role -> (gain, pan)
    "break": (1.0, 0.0), "break2": (0.9, 0.0), "kick": (0.75, 0.0), "snare": (0.32, 0.0), "perc": (0.5, 0.15),
    "bass": (0.38, 0.0), "lead": (0.36, 0.0), "pad": (0.2, 0.0), "rise": (0.22, 0.0), "hit": (0.5, 0.0),
}
REFERENCE_NOTE = {"bass": 36, "lead": 60, "pad": 60}   # where a tonal sample's root should end up


def _rng(*keys: int) -> np.random.Generator:
    return np.random.default_rng([int(k) & 0x7FFFFFFF for k in keys])


def _pick(rng: np.random.Generator, seq):
    return seq[int(rng.integers(0, len(seq)))]


def _clip01(v: float) -> float:
    return float(min(1.0, max(0.0, v)))


def _fold(p: float, lo: int, hi: int) -> float:
    while p > hi:
        p -= 12
    while p < lo:
        p += 12
    return p


def degree_semis(scale: list[int], degree: int) -> int:
    """Semitones above the tonic for a scale degree (0 = tonic, 7 = an octave up, -1 = the 7th below)."""
    octave, idx = divmod(int(degree), len(scale))
    return scale[idx] + 12 * octave


def tune_for(smp: Sample | None, role: str) -> float:
    """Track tuning that puts a tonal sample's root on C in the register the role wants."""
    if smp is None or smp.root is None or role not in REFERENCE_NOTE:
        return 0.0
    t = REFERENCE_NOTE[role] - smp.root
    while t > 12:
        t -= 12
    while t < -12:
        t += 12
    return float(t)


def break_tune(smp: Sample | None, bpm: float) -> float:
    """Ease off the chipmunking when a slow break is fitted to a fast tempo."""
    if smp is None:
        return 0.0
    sync = 12 * math.log2(bpm / smp.bpm)
    return round(-(sync - 6) * 0.6, 2) if sync > 6 else 0.0


# ---------------------------------------------------------------- project setup
def resolve_kit(lib: Library, preset: str, overrides: dict | None = None) -> dict:
    """role -> sample id, from the preset's kit with optional overrides by loose name."""
    want = dict(PRESETS.get(preset, PRESETS[DEFAULT_PRESET])["kit"])
    kit = {}
    for role in ROLE_ORDER:
        cats = ROLES[role][1]
        chosen = (overrides or {}).get(role)
        name = chosen or want.get(role)
        smp = lib.find(name, *cats) if name else None
        if smp is None and chosen:
            smp = lib.find(chosen)  # an explicit choice may come from any category
            if smp is None:
                raise KeyError(f"no sample matching {chosen!r} for the {role} track")
        if smp is None:
            pool = lib.by_category(*cats)
            smp = pool[0] if pool else None
        kit[role] = smp.id if smp else ""
    return kit


def new_project(lib: Library, preset: str = DEFAULT_PRESET, seed: int | None = None, bpm: float | None = None,
                beats: int | None = None, knobs: dict | None = None, kit: dict | None = None,
                styles: dict | None = None) -> Project:
    if preset not in PRESETS:
        raise KeyError(f"unknown preset {preset!r}; try one of: {', '.join(PRESETS)}")
    p = PRESETS[preset]
    if seed is None:
        seed = int(np.random.default_rng().integers(1, 999999))
    k = dict(DEFAULT_KNOBS)
    k.update(p["knobs"])
    for name, v in (knobs or {}).items():
        if name not in DEFAULT_KNOBS:
            raise KeyError(f"unknown knob {name!r}; knobs are: {', '.join(DEFAULT_KNOBS)}")
        k[name] = _clip01(float(v))
    st = dict(p["styles"])
    st.update(styles or {})
    r = _rng(seed, 4242)
    key, prog = int(r.integers(0, 12)), _pick(r, PROGRESSIONS[st.get("scale", "minor")])
    st.setdefault("key", key)
    st.setdefault("prog", prog)
    proj = Project(name=f"{preset}-{seed}", bpm=float(bpm or p["bpm"]), beats=int(beats or p["beats"]), seed=int(seed),
                   preset=preset, knobs=k, kit=resolve_kit(lib, preset, kit), styles=st)
    proj.master_drive = round(0.1 + 0.6 * k["drive"], 3)
    proj.loudness = float(p.get("loudness", -9.0))
    return proj


# ---------------------------------------------------------------- breaks
class BreakInfo:
    """What the chopper needs to know about a break: which slices are which."""

    def __init__(self, smp: Sample):
        _, kinds = smp.slices()
        self.kinds = kinds
        self.n = n = len(kinds)
        self.bars = smp.bars
        by = {c: [i for i, x in enumerate(kinds) if x == c] for c in "ksghq"}
        self.k = by["k"] or list(range(0, n, 8))
        self.s = by["s"] or list(range(4, n, 8))
        self.g = by["g"] or by["h"] or self.s
        self.h = by["h"] or by["g"] or [i for i in range(n) if kinds[i] != "q"] or list(range(n))
        self.main_k = next((i for i in self.k if i % 16 == 0), self.k[0])
        self.main_s = next((i for i in self.s if i % 8 == 4), self.s[0])
        # how many steps a slice can run before the break plays another kick or snare
        self.clean = []
        for i in range(n):
            run = 1
            while run < 8 and kinds[(i + run) % n] in "hgq":
                run += 1
            self.clean.append(run)

    def src(self, bar: int, step: int) -> int:
        return ((bar % self.bars) * 16 + step) % self.n

    def kind(self, sl: int) -> str:
        return self.kinds[sl % self.n]


def fit_template(tpl: str, beats: int) -> str:
    """Re-cut a 4/4 template for another meter, one beat at a time."""
    if beats == 4:
        return tpl
    cells = [tpl[i:i + 4] for i in range(0, 16, 4)]
    order = BEAT_ORDER.get(beats) or ([0, 1, 2, 3] * beats)[:beats - 1] + [3]
    return "".join(cells[i] for i in order)


def pick_template(rng, chaos: float) -> str:
    w = np.array([max(0.0, 1.0 - 2.4 * chaos), max(0.05, 1.0 - abs(chaos - 0.4) * 2.0),
                  float(np.clip((chaos - 0.22) * 2.0, 0, 1)), float(np.clip((chaos - 0.65) * 3.0, 0, 1))])
    tier = int(rng.choice(4, p=w / w.sum()))
    return _pick(rng, TEMPLATES[tier])


class Chopper:
    """Turns templates into events for one break, remembering its choices so repeats sound like a riff."""

    def __init__(self, info: BreakInfo):
        self.info = info
        self.memo: dict[tuple, int] = {}

    def _choose(self, sym: str, step: int, need: int, rng, vary: float) -> int:
        info = self.info
        if sym == "K" and step == 0:
            return info.main_k
        if sym == "S" and step % 8 == 4 and rng.random() > vary * 0.5:
            return info.main_s
        key = (sym, step)
        if key in self.memo and rng.random() > vary:
            return self.memo[key]
        pool = {"K": info.k, "S": info.s, "G": info.g, "H": info.h}[sym]
        good = [i for i in pool if info.clean[i] >= need] or pool
        sl = int(_pick(rng, good))
        self.memo.setdefault(key, sl)
        return sl

    def realize(self, tpl: str, bar: int, rng, vary: float = 0.2) -> list[Event]:
        """Events for one bar (steps relative to the bar)."""
        info = self.info
        S = len(tpl)
        runs = []
        for i, ch in enumerate(tpl):
            if ch == ".":
                if runs and runs[-1][1] != "_":
                    runs[-1][2] += 1
                continue
            runs.append([i, ch, 1])
        out: list[Event] = []
        for step, sym, length in runs:
            if sym == "_":
                continue
            if sym == "N":
                out.append(Event(step, length, info.src(bar, step)))
                continue
            sl = self._choose(sym, step, length, rng, vary)
            use = min(length, info.clean[sl])
            out.append(Event(step, use, sl, gain=0.7 if sym == "G" and info.kind(sl) == "s" else 1.0))
            pos = step + use
            while pos < step + length:            # keep the groove ticking under long gaps
                h = self._choose("H", pos, 1, rng, vary)
                run = min(step + length - pos, info.clean[h], 2)
                out.append(Event(pos, run, h, gain=0.85))
                pos += run
        return [e for e in out if e.step < S]


def edit_bar(ev: list[Event], S: int, k: dict, rng, info: BreakInfo, fill: float = 0.0) -> list[Event]:
    """The breakcore layer: rolls, stutters, reversed hits, pitch moves, drop-outs."""
    ev = sorted(ev, key=lambda e: e.step)
    hot = 1.0 + 1.6 * fill
    stut, pit, rev, dens = k["stutter"], k["pitch"], k["reverse"], k["density"]

    # a stutter: one beat becomes the same hit repeated
    if ev and rng.random() < 0.2 * stut * hot:
        lo = int(rng.integers(0, max(1, S // 4))) * 4
        src = next((e for e in ev if lo <= e.step < lo + 4 and info.kind(e.slice) in "ks"), None) \
            or next((e for e in ev if lo <= e.step < lo + 4), None)
        if src is not None:
            shape = _pick(rng, [[1, 1, 1, 1], [1, 1, 1, 1], [2, 1, 1], [1, 1, 2], [2, 2]])
            dp = float(_pick(rng, [-2, -1, 1, 2])) if rng.random() < pit else 0.0
            ev = [e for e in ev if e.end <= lo or e.step >= lo + 4]
            pos = lo
            for j, ln in enumerate(shape):
                if pos >= S:
                    break
                ev.append(Event(pos, min(ln, S - pos), src.slice, dp * j))
                pos += ln
            if rng.random() < 0.5:
                ev[-1].retrig = int(_pick(rng, [2, 3, 4]))
            ev.sort(key=lambda e: e.step)

    for e in ev:
        late = e.step / max(1, S)
        kind = info.kind(e.slice)
        if e.retrig == 1 and rng.random() < 0.09 * stut * hot * (0.4 + 1.2 * late) * (1.7 if kind == "s" else 1.0):
            e.retrig = int(_pick(rng, [2, 2, 3, 4] if e.length == 1 else [2, 3, 4, 4, 6, 8]))
            if rng.random() < 0.12 + pit:
                ramp = float(_pick(rng, [-2, -1, -1, -0.5, 0.5, 1, 1, 2]))
                e.ramp = float(np.clip(ramp, -18.0 / e.retrig, 18.0 / e.retrig))
        if e.retrig == 1 and e.length >= 2 and kind != "k" and rng.random() < 0.14 * rev * hot:
            e.reverse = True
        if rng.random() < 0.05 * pit * hot:
            e.pitch += float(_pick(rng, [-12, -7, -5, 5, 7, 12]))

    if fill > 0 and len(ev) >= 3 and rng.random() < 0.3 * pit:      # tape-stop feel into the next bar
        drop = 0.0
        for e in [x for x in ev if x.step >= S - 4]:
            e.pitch -= drop
            drop += float(_pick(rng, [2, 3, 4]))
    if dens < 0.97:
        ev = [e for i, e in enumerate(ev) if i == 0 or rng.random() >= (1.0 - dens) * 0.6]
    if fill > 0.5:
        r = rng.random()
        if r < 0.3 * (0.3 + stut):                                   # drill into the downbeat
            L = 4 if rng.random() < 0.4 and S >= 8 else 2
            lo = S - L
            ev = [e for e in ev if e.end <= lo]
            ramp = float(_pick(rng, [-1.5, -1, 0, 1, 1.5])) if pit > 0.1 else 0.0
            ev.append(Event(lo, L, _pick(rng, info.s), 0.0, int(_pick(rng, [8, 12, 16] if L == 4 else [4, 6, 8])), ramp))
        elif r < 0.45:                                               # or one beat of nothing
            ev = [e for e in ev if e.end <= S - 2]
    return ev


# ---------------------------------------------------------------- theme
class Theme:
    """Riffs shared by every section of a project."""

    def __init__(self, project: Project, lib: Library):
        self.project = project
        self.S = S = project.steps_per_bar
        st = project.styles
        self.key = int(st.get("key", 0)) % 12
        self.scale = SCALES.get(st.get("scale", "minor"), SCALES["minor"])
        self.prog = [int(d) for d in (st.get("prog") or [0, 0, 0, 0])]
        bar_seconds = S * project.step_seconds
        self.span = 2 if bar_seconds < 1.6 else 1          # bars per chord: fast tempos need room
        seed = project.seed
        self.info: dict[str, BreakInfo] = {}
        self.chop: dict[str, Chopper] = {}
        for role in ("break", "break2"):
            smp = lib.get(project.kit.get(role, ""))
            if smp is not None:
                self.info[role] = BreakInfo(smp)
                self.chop[role] = Chopper(self.info[role])
        r = _rng(seed, 77)
        chaos = project.knobs.get("chaos", 0.5)
        self.tpl_a = fit_template(pick_template(r, chaos), project.beats)
        self.tpl_b = fit_template(pick_template(r, min(1.0, chaos + 0.1)), project.beats)
        r = _rng(seed, 78)
        cands = [s for s in range(2, S) if s % 2 == 0 or s % 4 == 3]
        self.kick_pat = [0] + sorted(int(x) for x in r.choice(cands, size=int(r.integers(1, 4)), replace=False))
        self.bass_motif = self._bass(_rng(seed, 79), st.get("bass", "reese"))
        self.lead_motif = self._lead(_rng(seed, 80), st.get("lead", "stab"))

    # -- harmony -----------------------------------------------------------
    def chord_root(self, bar: int) -> int:
        return self.prog[(bar // self.span) % len(self.prog)]

    def pitch(self, degree: int, lo: int, hi: int, octave: int = 0) -> float:
        """Track pitch for a scale degree, folded into a register."""
        return _fold(self.key + degree_semis(self.scale, degree), lo, hi) + 12 * octave

    # -- riffs: (step, length, degree offset from the chord root, octave) ---
    def _bass(self, r, style: str) -> list[list[tuple[int, int, int, int]]]:
        S = self.S
        moves = [0, 0, 0, 0, 4, -1, 2, -3]
        bars = []
        for _ in range(2):
            notes = []
            if style == "acid":
                for st in range(S):
                    if r.random() < 0.66:
                        notes.append((st, 1, int(_pick(r, [0, 0, 0, 0, 2, 4, 6, 1])), int(r.random() < 0.25)))
            elif style == "sub":
                pos = [0] + sorted(int(x) for x in r.choice(range(2, S, 2), size=int(r.integers(1, 4)), replace=False))
                for a, b in zip(pos, pos[1:] + [S]):
                    notes.append((a, min(b - a, int(_pick(r, [2, 3, 4, 6]))), 0 if a == 0 else int(_pick(r, moves)), 0))
            elif style == "boom":
                pos = [0] + sorted(int(x) for x in r.choice([s for s in (3, 6, 8, 10, 11, 14) if s < S],
                                                            size=int(r.integers(1, 3)), replace=False))
                for a, b in zip(pos, pos[1:] + [S]):
                    notes.append((a, b - a, 0 if a == 0 else int(_pick(r, [0, 0, -1, 2, 4])), 0))
            else:  # reese: long held notes
                cuts = [0] + sorted(int(x) for x in r.choice(range(4, S, 2), size=int(r.integers(0, 3)), replace=False))
                for a, b in zip(cuts, cuts[1:] + [S]):
                    notes.append((a, b - a, 0 if a == 0 else int(_pick(r, moves)), 0))
            bars.append(notes)
        return bars

    def _lead(self, r, style: str) -> list[list[tuple[int, int, int, int]]]:
        S = self.S
        bars = []
        if style == "chip":
            arps = [[0, 2, 4, 7], [0, 4, 7, 9], [7, 4, 2, 0], [0, 2, 4, 7, 9, 7, 4, 2], [0, 7, 4, 7, 2, 7, 4, 7]]
            for _ in range(2):
                arp = _pick(r, arps)
                bars.append([(st, 1, arp[st % len(arp)], 1) for st in range(S) if r.random() < 0.88])
        elif style == "skank":
            for _ in range(2):
                bars.append([(st, 1, 0, 0) for st in range(2, S, 4)])
        elif style == "hoover":
            bars.append([(0, min(S, 8), 0, 0)] + ([(10, 2, 0, 1)] if S >= 12 and r.random() < 0.6 else []))
            bars.append([(0, 4, 0, 0), (6, min(4, S - 6), 2, 0)] + ([(12, 2, 4, 0)] if S >= 16 and r.random() < 0.5 else []))
        elif style in ("bell", "pluck"):
            every = 2
            want = (3, 6) if style == "bell" else (5, 8)
            deg = 0
            for _ in range(2):
                slots = list(range(0, S, every))
                n = min(len(slots), int(r.integers(*want)))
                pos = sorted(int(x) for x in r.choice(slots, size=n, replace=False))
                bar = []
                for st in pos:
                    if st % 8 == 0:
                        deg = int(_pick(r, [0, 2, 4]))              # land on a chord tone on strong beats
                    else:
                        deg = int(np.clip(deg + _pick(r, [-2, -1, -1, 1, 1, 2]), -3, 7))
                    bar.append((st, int(_pick(r, [2, 3, 4] if style == "bell" else [1, 2, 2])), deg, 0))
                bars.append(bar)
        else:  # stab
            cands = [s for s in range(S) if s % 3 == 0 or s % 4 == 0]
            for _ in range(2):
                pos = sorted(int(x) for x in r.choice(cands, size=min(len(cands), int(r.integers(2, 5))), replace=False))
                bars.append([(st, 2, 0, 0) for st in pos])
        return bars


# ---------------------------------------------------------------- section generation
def generate_section(project: Project, lib: Library, kind: str = "loop", bars: int = 4,
                     seed: int | None = None, name: str | None = None, theme: Theme | None = None) -> Section:
    if seed is None:
        seed = int(np.random.default_rng().integers(1, 2 ** 31 - 1))
    theme = theme or Theme(project, lib)
    prof = PROFILES.get(kind, {})
    rng = _rng(seed, 1)
    S = project.steps_per_bar
    beats = project.beats
    total = bars * S
    k = {n: _clip01(project.knobs.get(n, DEFAULT_KNOBS[n]) * prof.get(n, 1.0)) for n in DEFAULT_KNOBS}
    styles = project.styles
    sec = Section(name=name or kind, kind=kind, bars=bars, seed=int(seed))
    tracks = {role: _base_track(project, lib, role, k, prof) for role in ROLE_ORDER}
    sec.tracks = list(tracks.values())
    vary = 0.12 + 0.5 * k["chaos"]

    def is_fill(b: int) -> bool:
        return b % 4 == 3 or b == bars - 1

    # -- breaks
    if "break" in theme.chop:
        chop, info = theme.chop["break"], theme.info["break"]
        tr = tracks["break"]
        for b in range(bars):
            last = b == bars - 1
            big = last or b % 8 == 7
            fill = 0.0
            # long sections wind themselves up: later bars stray further and get more edits
            grow = 1.0 + 0.3 * (b / max(1, bars - 1)) if kind in ("drop", "mayhem") and bars >= 8 else 1.0
            kb = dict(k, chaos=_clip01(k["chaos"] * grow), stutter=_clip01(k["stutter"] * grow))
            if prof.get("halftime"):
                tpl = fit_template(_pick(rng, HALFTIME), beats)
            elif is_fill(b) and kind not in ("intro", "outro"):
                fill = 1.0 if big else 0.5
                use_fill = rng.random() < 0.3 + 0.5 * kb["chaos"] + (0.25 if big else 0.0)
                tpl = fit_template(_pick(rng, FILLS), beats) if use_fill else theme.tpl_b
            elif rng.random() < 0.08 + 0.35 * kb["chaos"]:
                tpl = fit_template(pick_template(rng, kb["chaos"]), beats)
            elif k["chaos"] < 0.22:
                tpl = fit_template(_pick(rng, TEMPLATES[0]), beats)
            else:
                tpl = theme.tpl_b if b % 4 == 1 else theme.tpl_a
            bar_ev = edit_bar(chop.realize(tpl, b, rng, vary), S, kb, rng, info, fill)
            for e in bar_ev:
                e.step += b * S
            tr.events += bar_ev
        # mash in the second break: it takes over a beat or two, call and response
        if "break2" in theme.chop:
            chop2, info2 = theme.chop["break2"], theme.info["break2"]
            p_mash = float(np.clip((k["chaos"] - 0.35) * 1.2 + prof.get("mash", 0.0), 0.0, 0.85))
            if kind in ("intro", "outro", "breakdown"):
                p_mash *= 0.3
            for b in range(bars):
                if rng.random() >= p_mash:
                    continue
                wb = min(beats, int(_pick(rng, [1, 2, 2])))
                sb = int(rng.integers(0, beats - wb + 1))
                lo, hi = sb * 4, (sb + wb) * 4
                tpl = fit_template(pick_template(rng, k["chaos"]), beats)
                ev2 = [e for e in edit_bar(chop2.realize(tpl, b, rng, vary), S, k, rng, info2) if lo <= e.step < hi]
                for e in ev2:
                    e.length = min(e.length, hi - e.step)
                    e.step += b * S
                tr.clear_range(b * S + lo, b * S + hi)
                tracks["break2"].events += ev2

    binfo = theme.info.get("break")
    brk = tracks["break"].events

    def break_hits(b: int, kind_letter: str) -> list[int]:
        """Steps in bar b where the main break lands a plain hit of this kind."""
        if binfo is None:
            return []
        return sorted({e.step - b * S for e in brk
                       if b * S <= e.step < (b + 1) * S and e.retrig == 1 and not e.reverse and binfo.kind(e.slice) == kind_letter})

    # -- kick layer
    kstyle = styles.get("kick", "follow")
    if k["kicks"] >= 0.08:
        tr = tracks["kick"]
        for b in range(bars):
            if kstyle != "four" and rng.random() > 0.3 + 0.7 * k["kicks"]:
                continue
            if kstyle == "four":
                pat = list(range(0, S, 4))
            elif kstyle == "sync":
                pat = theme.kick_pat
            else:
                pat = break_hits(b, "k") or [0]
            fill = is_fill(b) and rng.random() < 0.2 + 0.6 * k["stutter"]
            for st in pat:
                if not (fill and st >= S - 4):
                    tr.events.append(Event(b * S + st, 1))
            if fill:
                L = int(_pick(rng, [2, 4, 4]))
                tr.events.append(Event(b * S + S - L, L, 0, 0.0, int(_pick(rng, [4, 4, 8])),
                                       float(_pick(rng, [0, 0, 1, -1])) if k["pitch"] > 0.2 else 0.0))

    # -- snare layer
    tr = tracks["snare"]
    if prof.get("snare_build"):
        for st in range(total):
            q = st / total
            every = 4 if q < 0.25 else 2 if q < 0.5 else 1
            if q >= 0.75:
                if st % 2 == 0:
                    end = st >= total - S // 2
                    tr.events.append(Event(st, 2, 0, 2.0 if end else 0.0, 8 if end else 4, 0.5 if end else 0.0,
                                           False, round(0.75 + 0.25 * q, 2)))
            elif st % every == 0:
                tr.events.append(Event(st, 1, gain=round(0.35 + 0.6 * q, 2)))
    elif prof.get("snare", True):
        layer = rng.random() < 0.25 + 0.4 * k["kicks"]
        for b in range(bars):
            if is_fill(b) and rng.random() < 0.2 + 0.5 * k["stutter"]:
                L = int(_pick(rng, [2, 4]))
                tr.events.append(Event(b * S + S - L, L, 0, 0.0, int(_pick(rng, [4, 8, 8])),
                                       float(_pick(rng, [0, 0.5, 1])) if k["pitch"] > 0.15 else 0.0, False, 0.85))
            elif layer:
                for st in [s for s in break_hits(b, "s") if s % 8 == 4] or list(range(4, S, 8)):
                    tr.events.append(Event(b * S + st, 1, gain=0.75))

    # -- percussion: a steady top line, or scattered glitches
    tr = tracks["perc"]
    pstyle = styles.get("perc", "glitch")
    amount = prof.get("perc", 1.0)
    for b in range(bars):
        if pstyle in ("hats", "ride") and amount > 0:
            if rng.random() > 0.35 + 0.65 * k["density"] * amount:
                continue
            steps = range(2, S, 4) if pstyle == "hats" else range(0, S, 2)
            for st in steps:
                if is_fill(b) and st >= S - 4 and rng.random() < 0.6:
                    continue
                g = 0.9 if st % 4 == 0 else 0.6
                tr.events.append(Event(b * S + st, 1, gain=round(g * (0.85 + 0.3 * rng.random()), 2)))
        else:
            used = set()
            for _ in range(int(rng.poisson((0.3 + 2.2 * k["chaos"] * k["density"]) * amount))):
                st = int(rng.integers(0, S))
                if st in used:
                    continue
                used.add(st)
                tr.events.append(Event(
                    b * S + st, 1, 0,
                    float(_pick(rng, [-12, -5, 0, 0, 7, 12])) if rng.random() < k["pitch"] + 0.1 else 0.0,
                    int(_pick(rng, [2, 3, 4])) if rng.random() < k["stutter"] * 0.6 else 1,
                    0.0, False, round(0.5 + 0.4 * rng.random(), 2)))

    # -- bass
    if k["bass"] >= 0.08:
        tr = tracks["bass"]
        on = True
        for b in range(bars):
            if b % 2 == 0:      # decided per two-bar phrase; a drop always opens with its bass
                on = rng.random() < 0.5 + 0.5 * k["bass"] or (b == 0 and kind in ("loop", "drop", "mayhem") and k["bass"] >= 0.3)
            if not on:
                continue
            root = theme.chord_root(b)
            if prof.get("sustain_bass"):
                tr.events.append(Event(b * S, S, 0, theme.pitch(root, -7, 4)))
                continue
            notes = theme.bass_motif[b % 2]
            for i, (st, ln, deg, octv) in enumerate(notes):
                e = Event(b * S + st, ln, 0, theme.pitch(root + deg, -7, 4, octv))
                if i == len(notes) - 1 and b % 4 == 3 and ln >= 2 and rng.random() < k["stutter"] * 0.6:
                    e.retrig = int(_pick(rng, [2, 3, 4]))
                tr.events.append(e)

    # -- lead
    lstyle = styles.get("lead", "stab")
    chordal = lstyle in ("stab", "skank")
    if k["melody"] >= 0.08 and prof.get("lead", True):
        tr = tracks["lead"]
        active = True
        for b in range(bars):
            if b % 2 == 0:
                active = rng.random() < 0.25 + 0.75 * k["melody"]
            if not active:
                continue
            root = theme.chord_root(b)
            for st, ln, deg, octv in theme.lead_motif[b % 2]:
                tones = [root + deg, root + deg + 2, root + deg + 4] if chordal else [root + deg]
                roll = int(_pick(rng, [2, 3, 4])) if rng.random() < k["stutter"] * 0.1 else 1
                for d in tones:
                    tr.events.append(Event(b * S + st, ln, 0, theme.pitch(d, -5, 6, octv), roll, 0.0, False,
                                           0.8 if chordal else 1.0))

    # -- pad: a held triad per chord
    want_pad = k["melody"] >= 0.05 and (prof.get("pad") or k["melody"] > 0.7)
    if want_pad and lib.get(project.kit.get("pad", "")) is not None:
        b = 0
        while b < bars:
            ln = min(theme.span - (b % theme.span), bars - b)
            root = theme.chord_root(b)
            for d in (root, root + 2, root + 4):
                tracks["pad"].events.append(Event(b * S, ln * S, 0, theme.pitch(d, -8, 3)))
            b += ln

    # -- transitions
    rsmp = lib.get(project.kit.get("rise", ""))
    if prof.get("riser") and rsmp is not None:
        steps = int(math.ceil(rsmp.seconds / project.step_seconds))
        if steps <= total:
            tracks["rise"].events.append(Event(total - steps, 1))
        else:
            tracks["rise"].events.append(Event(0, 1, 0, 12 * math.log2(steps / total)))
    if prof.get("hit"):
        tracks["hit"].events.append(Event(0, 1))

    sec.duck = round((0.6 if kstyle in ("four", "sync") else 0.35) * k["kicks"], 2)
    for t in sec.tracks:
        t.sort()
    return sec


def _base_track(project: Project, lib: Library, role: str, k: dict, prof: dict) -> Track:
    gain, pan = MIX[role]
    t = Track(role=role, sample=project.kit.get(role, ""), gain=gain, pan=pan)
    d, c, sp = k["drive"], k["crush"], k["space"]
    smp = lib.get(t.sample)
    if role in ("break", "break2"):
        t.drive = round(d * 0.45, 3)
        t.crush = round(c * (0.8 if role == "break" else 1.0), 3)
        t.send = round(sp * 0.22 + prof.get("break_send", 0.0), 3)
        t.hp = float(prof.get("break_hp", 0.0))
        t.lp = float(prof.get("break_lp", 0.0))
        t.hp_to = float(prof.get("break_hp_to", 0.0))
        t.lp_to = float(prof.get("break_lp_to", 0.0))
        t.gain = round(gain * prof.get("break_gain", 1.0), 3)
        t.tune = break_tune(smp, project.bpm)
    else:
        t.drive = round(d * {"kick": 0.5, "snare": 0.35, "bass": 0.3, "lead": 0.15}.get(role, 0.0), 3)
        t.crush = round(c * {"perc": 0.8, "lead": 0.4, "snare": 0.25}.get(role, 0.0), 3)
        t.send = round({"snare": 0.45 * sp, "perc": 0.3 * sp, "lead": 0.8 * sp, "pad": 0.8 * sp + 0.1,
                        "hit": 0.35, "rise": 0.25}.get(role, 0.0), 3)
        t.tune = tune_for(smp, role)
        if role == "kick":       # a layer under the break's own kicks, or the main event
            t.gain = {"follow": 0.42, "sync": 0.68, "four": 0.8}.get(project.styles.get("kick", "follow"), 0.5)
        if role == "perc" and project.styles.get("perc") in ("hats", "ride"):
            t.gain = 0.17
        if role == "hit" and smp is not None and smp.category == "hat":
            t.gain = 0.3
        if role == "bass":
            t.hp = 30.0
            t.hp_to = float(prof.get("bass_hp_to", 0.0))
        if role in ("lead", "pad"):
            t.hp = 140.0
    return t


# ---------------------------------------------------------------- loops and songs
def make_loop(project: Project, lib: Library, bars: int = 4) -> Project:
    project.sections = [generate_section(project, lib, "loop", bars, seed=_section_seed(project.seed, 0), name="loop")]
    return project


def _section_seed(seed: int, index: int) -> int:
    return int(_rng(seed, 500 + index).integers(1, 2 ** 31 - 1))


def plan_song(total_bars: int) -> list[tuple[str, int]]:
    T = max(8, int(round(total_bars / 4)) * 4)
    if T <= 16:
        return [("build", 4), ("drop", T - 4)]
    if T <= 32:
        return [("intro", 4), ("build", 4), ("drop", T - 12), ("outro", 4)]
    edge = 8 if T >= 96 else 4
    cycles = max(2, int(round((T - 2 * edge) / 32)))
    plan = [("intro", edge)]
    for c in range(cycles):
        last = c == cycles - 1
        plan += [("build", 4), ("mayhem" if (last or c % 2 == 1) else "drop", 16)]
        if not last:
            plan.append(("breakdown", 8))
    plan.append(("outro", edge))
    longs = [i for i, (kind, _) in enumerate(plan) if kind in ("drop", "mayhem")]
    diff = T - sum(b for _, b in plan)
    j = 0
    while diff != 0 and j < 400:
        i = longs[j % len(longs)]
        d = 4 if diff > 0 else -4
        if plan[i][1] + d >= 8:
            plan[i] = (plan[i][0], plan[i][1] + d)
            diff -= d
        j += 1
    return plan


def make_song(project: Project, lib: Library, total_bars: int | None = None, minutes: float | None = None) -> Project:
    if total_bars is None:
        total_bars = int(round((minutes or 1.5) * project.bpm / project.beats))
    theme = Theme(project, lib)
    counts: dict[str, int] = {}
    plan = plan_song(total_bars)
    many = {kind for kind, _ in plan if sum(1 for q, _ in plan if q == kind) > 1}
    project.sections = []
    for i, (kind, bars) in enumerate(plan):
        counts[kind] = counts.get(kind, 0) + 1
        name = f"{kind} {counts[kind]}" if kind in many else kind
        project.sections.append(generate_section(project, lib, kind, bars, _section_seed(project.seed, i), name, theme))
    return project


def reroll(project: Project, lib: Library, section: Section, roles: list[str] | None = None,
           lo: int = 0, hi: int | None = None, seed: int | None = None) -> None:
    """Regenerate the events of some tracks inside [lo, hi) steps, in place.

    Uses fresh riffs in the same key and chords, so a re-roll always changes something.
    """
    if seed is None:
        seed = int(np.random.default_rng().integers(1, 2 ** 31 - 1))
    total = section.bars * project.steps_per_bar
    hi = total if hi is None else min(hi, total)
    alt = copy.copy(project)
    alt.seed = seed
    alt.kit = {**project.kit, **{t.role: t.sample for t in section.tracks}}
    fresh = generate_section(alt, lib, section.kind, section.bars, seed)
    for t in section.tracks:
        if roles is not None and t.role not in roles:
            continue
        src = fresh.track(t.role)
        if src is None:
            continue
        t.clear_range(lo, hi)
        for e in src.events:
            if lo <= e.step < hi:
                e.length = min(e.length, hi - e.step)
                t.events.append(e)
        t.sort()


def mutate_event(project: Project, lib: Library, track: Track, e: Event, rng: np.random.Generator | None = None) -> None:
    """Re-roll a single step in place: new slice, roll, pitch or direction, in the spirit of the knobs."""
    rng = rng or np.random.default_rng()
    k = project.knobs
    kind = track.kind
    old = e.to_list()
    scale = SCALES.get(project.styles.get("scale", "minor"), SCALES["minor"])
    key = int(project.styles.get("key", 0))
    for _ in range(8):
        e.retrig, e.ramp, e.reverse = 1, 0.0, False
        if kind == "break":
            smp = lib.get(track.sample)
            if smp is not None:
                info = BreakInfo(smp)
                same = {"k": info.k, "s": info.s, "g": info.g, "h": info.h}.get(info.kind(e.slice), info.h)
                e.slice = int(_pick(rng, same if rng.random() < 0.6 else info.k + info.s))
            e.pitch = float(_pick(rng, [-12, -7, -5, 5, 7, 12])) if rng.random() < k["pitch"] * 0.4 else 0.0
            e.reverse = bool(rng.random() < k["reverse"] * 0.6)
        elif kind == "note":
            octave = math.floor((e.pitch - key) / 12.0)
            near = [key + 12 * (octave + o) + s for o in (-1, 0, 1) for s in scale]
            near = [p for p in near if abs(p - e.pitch) <= 7 and abs(p - e.pitch) > 0.01]
            if near:
                e.pitch = float(_pick(rng, near))
        else:
            e.pitch = float(_pick(rng, [-12, -7, -5, 0, 0, 0, 5, 7, 12])) if rng.random() < 0.3 + k["pitch"] * 0.5 else 0.0
        if rng.random() < 0.15 + 0.6 * k["stutter"]:
            e.retrig = int(_pick(rng, [2, 2, 3, 4] if e.length == 1 else [3, 4, 4, 6, 8]))
            if rng.random() < 0.1 + k["pitch"]:
                e.ramp = float(np.clip(_pick(rng, [-2, -1, -0.5, 0.5, 1, 2]), -18 / e.retrig, 18 / e.retrig))
        if e.to_list() != old:
            return
