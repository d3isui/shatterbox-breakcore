"""Project data model. Everything here is plain data that round-trips through JSON.

Project -> sections -> tracks -> events, all on a 16th-note step grid.
A loop is simply a project with one section.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

# role -> (track kind, sample categories it can use, colour)
ROLES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "break":  ("break",   ("break",),              "#ff3b6b"),
    "break2": ("break",   ("break",),              "#ff8a3b"),
    "kick":   ("oneshot", ("kick",),               "#ffd23b"),
    "snare":  ("oneshot", ("snare",),              "#b8ff3b"),
    "perc":   ("oneshot", ("perc", "hat"),         "#3bffb0"),
    "bass":   ("note",    ("bass",),               "#3bc8ff"),
    "lead":   ("note",    ("stab",),               "#7a7bff"),
    "pad":    ("note",    ("pad", "stab"),         "#c77bff"),
    "rise":   ("oneshot", ("fx",),                 "#ff7bd9"),
    "hit":    ("oneshot", ("fx", "hat"),           "#d0d0d0"),
}
ROLE_ORDER = list(ROLES)

SECTION_KINDS = ["intro", "build", "drop", "mayhem", "breakdown", "outro", "loop"]
SECTION_COLORS = {
    "intro": "#3b6cff", "build": "#ffb03b", "drop": "#ff3b6b", "mayhem": "#ff3bd0",
    "breakdown": "#3bd6c8", "outro": "#6b7388", "loop": "#b8ff3b",
}

KNOB_INFO = [  # name, label, tooltip
    ("chaos", "Chaos", "How far slices stray from the original break order"),
    ("density", "Density", "How full each bar is: low values leave holes"),
    ("stutter", "Stutter", "Retriggers, rolls and drills"),
    ("pitch", "Pitch", "Pitch jumps and pitch-ramped rolls"),
    ("reverse", "Reverse", "Reversed slices"),
    ("kicks", "Kicks", "Extra distorted kick layer"),
    ("bass", "Bass", "Bassline presence"),
    ("melody", "Melody", "Stabs, leads and pads"),
    ("drive", "Drive", "Distortion on breaks, kicks and the master"),
    ("crush", "Crush", "Bit and sample-rate reduction"),
    ("space", "Space", "Reverb"),
]
KNOB_NAMES = [k[0] for k in KNOB_INFO]
DEFAULT_KNOBS = {
    "chaos": 0.5, "density": 0.8, "stutter": 0.4, "pitch": 0.3, "reverse": 0.15, "kicks": 0.4,
    "bass": 0.6, "melody": 0.4, "drive": 0.4, "crush": 0.2, "space": 0.25,
}


@dataclass
class Event:
    step: int                 # position in 16th notes from the section start
    length: int = 1           # in steps
    slice: int = 0            # break tracks: which 16th slice of the break
    pitch: float = 0.0        # semitones
    retrig: int = 1           # how many times the hit restarts within its length
    ramp: float = 0.0         # semitones added per retrigger
    reverse: bool = False
    gain: float = 1.0

    def to_list(self) -> list:
        return [self.step, self.length, self.slice, round(self.pitch, 3), self.retrig,
                round(self.ramp, 3), int(self.reverse), round(self.gain, 3)]

    @staticmethod
    def from_list(v: list) -> "Event":
        return Event(int(v[0]), int(v[1]), int(v[2]), float(v[3]), int(v[4]), float(v[5]), bool(v[6]), float(v[7]))

    def copy(self) -> "Event":
        return Event(*self.to_list()[:6], self.reverse, self.gain)

    @property
    def end(self) -> int:
        return self.step + self.length


@dataclass
class Track:
    role: str
    sample: str = ""          # sample id
    events: list[Event] = field(default_factory=list)
    gain: float = 1.0
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    sync: bool = True         # break tracks: repitch so slices fit the tempo
    tune: float = 0.0         # semitones on top
    drive: float = 0.0
    crush: float = 0.0
    hp: float = 0.0           # highpass Hz (0 = off)
    lp: float = 0.0           # lowpass Hz (0 = off)
    hp_to: float = 0.0        # if set, the highpass sweeps from hp to this across the section
    lp_to: float = 0.0        # same for the lowpass
    send: float = 0.0         # reverb send

    @property
    def kind(self) -> str:
        return ROLES.get(self.role, ("oneshot",))[0]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["events"] = [e.to_list() for e in self.events]
        return d

    @staticmethod
    def from_dict(d: dict) -> "Track":
        d = dict(d)
        ev = [Event.from_list(e) for e in d.pop("events", [])]
        known = {k: v for k, v in d.items() if k in Track.__dataclass_fields__}
        return Track(events=ev, **known)

    def sort(self) -> None:
        self.events.sort(key=lambda e: (e.step, e.length))

    def event_at(self, step: int) -> Event | None:
        for e in self.events:
            if e.step <= step < e.end:
                return e
        return None

    def clear_range(self, lo: int, hi: int) -> None:
        """Remove (or trim) everything overlapping [lo, hi)."""
        out = []
        for e in self.events:
            if e.end <= lo or e.step >= hi:
                out.append(e)
            elif e.step < lo:
                e.length = lo - e.step
                out.append(e)
        self.events = out


@dataclass
class Section:
    name: str = "loop"
    kind: str = "loop"
    bars: int = 4
    seed: int = 0
    duck: float = 0.0         # how much kicks duck bass/lead/pad
    tracks: list[Track] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "bars": self.bars, "seed": self.seed,
                "duck": self.duck, "tracks": [t.to_dict() for t in self.tracks]}

    @staticmethod
    def from_dict(d: dict) -> "Section":
        return Section(d.get("name", "loop"), d.get("kind", "loop"), int(d.get("bars", 4)), int(d.get("seed", 0)),
                       float(d.get("duck", 0.0)), [Track.from_dict(t) for t in d.get("tracks", [])])

    def track(self, role: str) -> Track | None:
        for t in self.tracks:
            if t.role == role:
                return t
        return None


@dataclass
class Project:
    name: str = "untitled"
    bpm: float = 200.0
    beats: int = 4            # beats per bar (x/4)
    seed: int = 1
    preset: str = "classic-chop"
    knobs: dict = field(default_factory=lambda: dict(DEFAULT_KNOBS))
    kit: dict = field(default_factory=dict)       # role -> sample id
    styles: dict = field(default_factory=dict)    # bass / lead / kick / scale
    master_drive: float = 0.3
    loudness: float = -9.0    # master target, integrated LUFS
    sections: list[Section] = field(default_factory=list)

    @property
    def steps_per_bar(self) -> int:
        return self.beats * 4

    @property
    def step_seconds(self) -> float:
        return 60.0 / self.bpm / 4.0

    @property
    def total_bars(self) -> int:
        return sum(s.bars for s in self.sections)

    @property
    def seconds(self) -> float:
        return self.total_bars * self.steps_per_bar * self.step_seconds

    def to_dict(self) -> dict:
        return {"format": "shatterbox", "version": 1, "name": self.name, "bpm": self.bpm, "beats": self.beats,
                "seed": self.seed, "preset": self.preset, "knobs": self.knobs, "kit": self.kit,
                "styles": self.styles, "master_drive": self.master_drive, "loudness": self.loudness,
                "sections": [s.to_dict() for s in self.sections]}

    @staticmethod
    def from_dict(d: dict) -> "Project":
        if d.get("format") != "shatterbox":
            raise ValueError("not a Shatterbox project file")
        knobs = dict(DEFAULT_KNOBS)
        knobs.update(d.get("knobs", {}))
        return Project(d.get("name", "untitled"), float(d.get("bpm", 200)), int(d.get("beats", 4)),
                       int(d.get("seed", 1)), d.get("preset", "classic-chop"), knobs, dict(d.get("kit", {})),
                       dict(d.get("styles", {})), float(d.get("master_drive", 0.3)), float(d.get("loudness", -9.0)),
                       [Section.from_dict(s) for s in d.get("sections", [])])

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), separators=(",", ":")))

    @staticmethod
    def load(path: str | Path) -> "Project":
        return Project.from_dict(json.loads(Path(path).read_text()))
