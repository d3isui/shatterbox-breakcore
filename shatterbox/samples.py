"""Sample library: the onboard kit plus whatever the user brings.

Onboard samples ship inside the package (shatterbox/kit) with their analysis
already done. User samples live in the XDG data folder and are analysed the
first time they are used:

    ~/.local/share/shatterbox/samples/<category>/*

Extra folders can be added with $SHATTERBOX_SAMPLES (colon separated) or
--sample-dir. Sample ids look like "factory/break/pocket" or "user/kick/my_kick".
"""
from __future__ import annotations

import filecmp
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import analysis, dsp
from .dsp import SR

CATEGORIES = ["break", "kick", "snare", "hat", "perc", "bass", "stab", "pad", "fx"]
AUDIO_EXT = {".wav", ".flac", ".ogg", ".aiff", ".aif", ".mp3", ".opus", ".w64", ".caf"}
BREAK_LUFS = -10.0     # every break is levelled to this before mixing

_KEYWORDS = [
    ("break", r"break|loop|amen|drumloop|drum_loop|groove|jungle|beat"),
    ("kick", r"kick|bd|bassdrum|bass_drum|gabber"),
    ("snare", r"snare|sd|clap|rim|snr"),
    ("hat", r"hat|hh|ride|crash|cym|shaker"),
    ("bass", r"bass|sub|reese|808|wobble"),
    ("pad", r"pad|string|choir|atmos|drone|ambient"),
    ("stab", r"stab|chord|lead|synth|hoover|pluck|piano|organ|bell|arp"),
    ("fx", r"fx|riser|rise|impact|sweep|down|vox|vocal|voice|siren|noise|laser"),
    ("perc", r"perc|tom|conga|bongo|cowbell|click|glitch|blip|zap"),
]


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "shatterbox"


def user_dir() -> Path:
    return data_dir() / "samples"


def kit_dir() -> Path:
    return Path(__file__).resolve().parent / "kit"


def guess_category(path: Path) -> str:
    """Guess from the parent folder, then the file name, then the length."""
    for text in (path.parent.name.lower(), path.stem.lower()):
        if text in CATEGORIES:
            return text
        if text.rstrip("s") in CATEGORIES:
            return text.rstrip("s")
        for cat, pat in _KEYWORDS:
            if re.search(rf"(?<![a-z])({pat})(?![a-rt-z])", text):
                return cat
    try:
        import soundfile as sf

        dur = sf.info(str(path)).duration
    except Exception:
        return "perc"
    return "break" if dur > 1.5 else "perc"


def load_audio(path: Path, normalize: bool = True) -> np.ndarray:
    """Read any libsndfile-supported file as stereo float32 at the engine rate."""
    import soundfile as sf

    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    elif data.shape[1] > 2:
        data = data[:, :2]
    data = dsp.resample_to_sr(data, sr)
    if normalize:
        peak = float(np.max(np.abs(data))) if len(data) else 0.0
        if peak > 1e-6:
            data = data * np.float32(0.92 / peak)
    return np.ascontiguousarray(data, dtype=np.float32)


def root_from_name(name: str) -> int | None:
    m = re.search(r"(?:^|[\s_\-.])([A-Ga-g])([#b]?)(-?\d)(?:$|[\s_\-.])", name)
    if not m:
        return None
    semis = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}[m.group(1).lower()]
    semis += {"#": 1, "b": -1, "": 0}[m.group(2)]
    return semis + 12 * (int(m.group(3)) + 1)


def _trim_silence(a: np.ndarray) -> np.ndarray:
    mag = np.abs(a).max(axis=1)
    idx = np.nonzero(mag > 0.012)[0]
    if len(idx) == 0:
        return a
    start = max(0, int(idx[0]) - 100)
    return a[start:] if 0 < start < SR // 2 else a


@dataclass
class Sample:
    id: str
    name: str
    category: str
    path: Path
    source: str  # "factory" or "user"
    meta: dict = field(default_factory=dict)
    _audio: np.ndarray | None = field(default=None, repr=False)
    _mono: np.ndarray | None = field(default=None, repr=False)
    _loop: dict | None = field(default=None, repr=False)
    _slices: tuple | None = field(default=None, repr=False)
    _gain: float | None = field(default=None, repr=False)

    # -- audio -------------------------------------------------------------
    def audio(self) -> np.ndarray:
        """Stereo float32, shape (n, 2)."""
        if self._audio is None:
            factory = self.source == "factory"
            a = load_audio(self.path, normalize=not factory)
            if self.category == "break" and not factory:
                a = _trim_silence(a)
                if self._loop_info(a)["repeat"] == 2:      # half-bar loop: play it twice
                    a = np.concatenate([a, a])
            self._audio = a
        return self._audio

    def mono(self) -> np.ndarray:
        if self._mono is None:
            self._mono = np.ascontiguousarray(self.audio().mean(axis=1))
        return self._mono

    @property
    def seconds(self) -> float:
        return len(self.audio()) / SR

    @property
    def root(self) -> int | None:
        """MIDI note the sample plays: from metadata, or a note in the file name (reese_F1.wav)."""
        if self.meta.get("root") is not None:
            return int(self.meta["root"])
        if self.source == "user" and self.category in ("bass", "stab", "pad"):
            return root_from_name(self.name)
        return None

    @property
    def gain(self) -> float:
        """Level trim that makes samples of one kind sit at the same loudness."""
        if self._gain is None:
            g = 1.0
            if self.category == "break":
                l = self.meta.get("lufs")
                if l is None:
                    l = analysis.lufs(self.audio())
                if l is not None and np.isfinite(l):
                    g = float(np.clip(10 ** ((BREAK_LUFS - l) / 20.0), 0.4, 3.0))
                    peak = float(np.abs(self.audio()).max()) or 1.0
                    g = min(g, 1.5 / peak)       # sparse, spiky loops are not pushed far over full scale
            self._gain = g
        return self._gain

    # -- break analysis ----------------------------------------------------
    def _loop_info(self, audio: np.ndarray | None = None) -> dict:
        if self._loop is None:
            a = audio if audio is not None else self._audio
            mono = a.mean(axis=1) if a is not None else self.mono()
            hint = self.meta.get("bpm") or analysis.bpm_from_name(self.name)
            if "bars" in self.meta:
                bars = max(1, int(self.meta["bars"]))
                self._loop = {"bars": bars, "bpm": bars * 240.0 / max(len(mono) / SR, 1e-3), "repeat": 1,
                              "confidence": 1.0, "candidates": []}
            else:
                self._loop = analysis.estimate_loop(mono, hint)
        return self._loop

    @property
    def bars(self) -> int:
        if "bars" in self.meta:
            return max(1, int(self.meta["bars"]))
        self.audio()
        return int(self._loop_info()["bars"])

    @property
    def bpm(self) -> float:
        return self.bars * 240.0 / max(self.seconds, 1e-3)

    @property
    def confident(self) -> bool:
        """False when the bar count was estimated from the audio alone, so the user may want to check it."""
        if "bars" in self.meta:
            return True
        self.audio()
        return bool(self.meta.get("bpm") or analysis.bpm_from_name(self.name))

    def slices(self) -> tuple[np.ndarray, str]:
        """16 slices per bar: (start offsets plus an end sentinel, one kind letter per slice).

        k kick   s snare / loud hit   g ghost   h hat / cymbal   q no new hit
        """
        if self._slices is None:
            n = len(self.audio())
            want = self.bars * 16
            sl, kinds = self.meta.get("slices"), self.meta.get("kinds")
            if sl and kinds and len(sl) == want + 1 and len(kinds) == want and sl[-1] == n:
                self._slices = (np.asarray(sl, dtype=np.int64), str(kinds))
            else:
                self._slices = analysis.slice_break(self.mono(), self.bars)
        return self._slices

    @property
    def credit(self) -> str:
        return {"virtuosity": "Virtuosity Drums (CC0)", "sonicpi": "Sonic Pi samples (CC0)",
                "synth": "synthesized"}.get(self.meta.get("src", ""), "yours" if self.source == "user" else "")


class Library:
    """All samples the engine can see, indexed by id and by category."""

    def __init__(self, extra_dirs: list[str | Path] | None = None):
        self.extra_dirs = [Path(p).expanduser() for p in (extra_dirs or [])]
        env = os.environ.get("SHATTERBOX_SAMPLES")
        if env:
            self.extra_dirs += [Path(p).expanduser() for p in env.split(":") if p]
        self.samples: dict[str, Sample] = {}
        self.rescan()

    # -- scanning ----------------------------------------------------------
    def rescan(self) -> None:
        keep = dict(self.samples)
        self.samples = {}
        self._scan(kit_dir(), "factory")
        try:
            for c in CATEGORIES:
                (user_dir() / c).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self._scan(user_dir(), "user")
        for d in self.extra_dirs:
            if d.is_dir():
                self._scan(d, "user")
        for sid, old in keep.items():  # keep decoded audio across rescans
            new = self.samples.get(sid)
            if new is not None and new.path == old.path and new.meta == old.meta:
                self.samples[sid] = old

    def _scan(self, root: Path, source: str) -> None:
        if not root.is_dir():
            return
        meta = {}
        mf = root / "meta.json"
        if mf.exists():
            try:
                meta = json.loads(mf.read_text()).get("samples", {})
            except Exception:
                meta = {}
        for p in sorted(root.rglob("*")):
            if p.suffix.lower() not in AUDIO_EXT or not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            top = rel.split("/")[0] if "/" in rel else ""
            cat = top if top in CATEGORIES else guess_category(p)
            sid = f"{source}/{cat}/{p.stem}"
            n = 2
            while sid in self.samples:
                sid = f"{source}/{cat}/{p.stem}_{n}"
                n += 1
            self.samples[sid] = Sample(sid, p.stem, cat, p, source, dict(meta.get(rel, {})))

    # -- lookup ------------------------------------------------------------
    def get(self, sid: str) -> Sample | None:
        return self.samples.get(sid)

    def by_category(self, *cats: str) -> list[Sample]:
        return [s for s in self.samples.values() if s.category in cats]

    def find(self, text: str, *cats: str) -> Sample | None:
        """Resolve a loose name ('pocket', 'user/kick/x', 'my kick') to a sample."""
        if text in self.samples:
            return self.samples[text]
        pool = self.by_category(*cats) if cats else list(self.samples.values())
        key = text.lower().replace(" ", "_")
        for s in pool:  # user samples shadow factory ones of the same name
            if s.source == "user" and s.name.lower() == key:
                return s
        for s in pool:
            if s.name.lower() == key or s.id.endswith("/" + key):
                return s
        for s in pool:
            if key in s.name.lower():
                return s
        return None

    # -- user samples ------------------------------------------------------
    def add_user_sample(self, src: str | Path, category: str | None = None,
                        bars: int | None = None, root: int | None = None) -> Sample:
        """Copy a file into the user library and return the new Sample."""
        src = Path(src).expanduser()
        if not src.is_file():
            raise FileNotFoundError(src)
        if src.suffix.lower() not in AUDIO_EXT:
            raise ValueError(f"{src.name}: unsupported audio type {src.suffix}")
        load_audio(src)  # fail early if it cannot be decoded
        cat = category or guess_category(src)
        if cat not in CATEGORIES:
            raise ValueError(f"unknown category {cat!r}; choose from {', '.join(CATEGORIES)}")
        dest_dir = user_dir() / cat
        dest_dir.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^\w.-]+", "_", src.stem).strip("_") or "sample"
        dest = dest_dir / f"{stem}{src.suffix.lower()}"
        n = 2
        while dest.exists() and dest.resolve() != src.resolve() and not filecmp.cmp(src, dest, shallow=False):
            dest = dest_dir / f"{stem}_{n}{src.suffix.lower()}"
            n += 1
        if not dest.exists():
            shutil.copy2(src, dest)
        if bars or root is not None:
            self.set_user_meta(dest, bars=bars, root=root)
        self.rescan()
        for s in self.samples.values():
            if s.path == dest:
                return s
        raise RuntimeError("sample was copied but not found on rescan")

    def add_pack(self, folder: str | Path, category: str | None = None) -> tuple[list[Sample], list[str]]:
        """Import every audio file under a folder (a downloaded sample pack). Returns (added, problems)."""
        folder = Path(folder).expanduser()
        if not folder.is_dir():
            raise FileNotFoundError(folder)
        added, problems = [], []
        for p in sorted(folder.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in AUDIO_EXT or p.name.startswith("."):
                continue
            try:
                added.append(self.add_user_sample(p, category))
            except Exception as e:
                problems.append(f"{p.name}: {e}")
        return added, problems

    def set_user_meta(self, path: Path, bars: int | None = None, root: int | None = None) -> None:
        mf = user_dir() / "meta.json"
        data = {"samples": {}}
        if mf.exists():
            try:
                data = json.loads(mf.read_text())
            except Exception:
                pass
        rel = Path(path).relative_to(user_dir()).as_posix()
        entry = data.setdefault("samples", {}).setdefault(rel, {})
        if bars:
            entry["bars"] = int(bars)
        if root is not None:
            entry["root"] = int(root)
        mf.write_text(json.dumps(data, indent=1))
