"""Command line interface.

    shatterbox                      open the GUI
    shatterbox loop  [options]      generate a loop
    shatterbox song  [options]      generate a full track
    shatterbox render FILE.json     render a saved project
    shatterbox presets              list style presets
    shatterbox samples ...          list / add / inspect samples
    shatterbox credits              where the onboard samples come from
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import __version__
from .model import KNOB_INFO, ROLE_ORDER, ROLES, Project
from .presets import BASS_STYLES, DEFAULT_PRESET, KICK_STYLES, LEAD_STYLES, PERC_STYLES, PRESETS, SCALES

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def parse_note(text: str) -> int:
    """'C2', 'f#3' or a MIDI number -> MIDI note."""
    t = text.strip().upper().replace("♯", "#")
    if t.lstrip("-").isdigit():
        return int(t)
    name, octv = t.rstrip("-0123456789"), t[len(t.rstrip("-0123456789")):]
    flat = {"DB": "C#", "EB": "D#", "GB": "F#", "AB": "G#", "BB": "A#"}
    name = flat.get(name, name)
    if name not in NOTE_NAMES or not octv:
        raise argparse.ArgumentTypeError(f"not a note: {text!r} (try C2, F#3 or a MIDI number)")
    return NOTE_NAMES.index(name) + 12 * (int(octv) + 1)


def parse_key(text: str) -> int:
    t = text.strip().upper().replace("♯", "#")
    t = {"DB": "C#", "EB": "D#", "GB": "F#", "AB": "G#", "BB": "A#"}.get(t, t)
    if t in NOTE_NAMES:
        return NOTE_NAMES.index(t)
    if t.lstrip("-").isdigit():
        return int(t) % 12
    raise argparse.ArgumentTypeError(f"not a key: {text!r} (try C, F#, Bb)")


def _track_sample(text: str) -> tuple[str, str]:
    role, sep, name = text.partition("=")
    if not sep or role not in ROLE_ORDER or not name:
        raise argparse.ArgumentTypeError(f"expected TRACK=NAME with TRACK one of {', '.join(ROLE_ORDER)}; got {text!r}")
    return role, name


def _add_gen_options(p: argparse.ArgumentParser, song: bool) -> None:
    g = p.add_argument_group("what to make")
    g.add_argument("-p", "--preset", default=DEFAULT_PRESET, choices=list(PRESETS), help="style preset (default: %(default)s)")
    g.add_argument("--seed", type=int, help="same seed + same options = same result (default: random)")
    g.add_argument("--bpm", type=float, help="tempo (default: from the preset)")
    g.add_argument("--sig", type=int, metavar="N", choices=range(2, 10), help="beats per bar, e.g. 7 for 7/4")
    if song:
        g.add_argument("--minutes", type=float, default=1.5, help="approximate length (default: %(default)s)")
        g.add_argument("--bars", type=int, help="exact length in bars instead of --minutes")
    else:
        g.add_argument("--bars", type=int, default=4, help="loop length in bars (default: %(default)s)")
    g.add_argument("-n", "--count", type=int, default=1, help="make N variations with consecutive seeds")
    g.add_argument("--loudness", type=float, metavar="LUFS", help="master loudness target (default: from the preset, about -9)")

    k = p.add_argument_group("knobs (0.0 - 1.0, default: from the preset)")
    for name, _, tip in KNOB_INFO:
        k.add_argument(f"--{name}", type=float, metavar="X", help=tip.lower())

    s = p.add_argument_group("styles")
    s.add_argument("--bass-style", choices=BASS_STYLES)
    s.add_argument("--lead-style", choices=LEAD_STYLES)
    s.add_argument("--kick-style", choices=KICK_STYLES)
    s.add_argument("--perc-style", choices=PERC_STYLES)
    s.add_argument("--scale", choices=list(SCALES))
    s.add_argument("--key", type=parse_key, metavar="NOTE", help="tonic, e.g. C, F#, A (default: picked from the seed)")

    m = p.add_argument_group("samples")
    m.add_argument("-s", "--sample", action="append", default=[], metavar="TRACK=NAME", type=_track_sample,
                   help=f"put a sample on a track, e.g. -s break=my_amen -s kick=gabber (repeatable). "
                        f"Tracks: {', '.join(ROLE_ORDER)}. Names from 'shatterbox samples list'; yours win ties")
    m.add_argument("--sample-dir", action="append", default=[], metavar="DIR", dest="samples",
                   help="also look for samples in DIR (repeatable)")

    o = p.add_argument_group("output")
    o.add_argument("-o", "--out", help="output file: .wav .flac .ogg .mp3 (default: <preset>-<seed>.wav)")
    o.add_argument("--save", metavar="FILE.json", help="also save the editable project")
    o.add_argument("--stems", metavar="DIR", help="also write one file per track")
    if not song:
        o.add_argument("--tail", action="store_true", help="keep the ring-out instead of folding it into the loop start")
    o.add_argument("--play", action="store_true", help="play it when done (Ctrl-C stops)")
    o.add_argument("-q", "--quiet", action="store_true")


def _build_project(args, lib, seed: int | None) -> Project:
    from . import generate as G

    knobs = {name: getattr(args, name) for name, _, _ in KNOB_INFO if getattr(args, name) is not None}
    kit = dict(args.sample)
    styles = {}
    for key, attr in (("bass", "bass_style"), ("lead", "lead_style"), ("kick", "kick_style"), ("perc", "perc_style"),
                      ("scale", "scale"), ("key", "key")):
        if getattr(args, attr) is not None:
            styles[key] = getattr(args, attr)
    proj = G.new_project(lib, args.preset, seed, args.bpm, args.sig, knobs, kit, styles)
    if args.loudness is not None:
        proj.loudness = float(min(-3.0, max(-30.0, args.loudness)))
    return proj


def _numbered(path: Path, i: int, count: int) -> Path:
    return path if count == 1 else path.with_name(f"{path.stem}-{i + 1:02d}{path.suffix}")


def _play(audio, loop: bool) -> None:
    from .audio_out import Player

    pl = Player()
    if not pl.play(audio, loop=loop):
        print(f"cannot play: {pl.error}", file=sys.stderr)
        return
    print(f"playing via {pl.backend}{' (looping)' if loop else ''}, Ctrl-C to stop")
    try:
        pl.wait()
    except KeyboardInterrupt:
        pass
    finally:
        pl.stop()


def cmd_generate(args, song: bool) -> int:
    from . import generate as G
    from . import render as R
    from .samples import Library

    lib = Library(args.samples)
    last_audio = None
    for i in range(max(1, args.count)):
        seed = None if args.seed is None else args.seed + i
        t0 = time.time()
        proj = _build_project(args, lib, seed)
        if song:
            G.make_song(proj, lib, total_bars=args.bars, minutes=args.minutes)
        else:
            G.make_loop(proj, lib, args.bars)
        wrap = not song and not args.tail
        audio = R.render_project(proj, lib, wrap=wrap)
        out = _numbered(Path(args.out), i, args.count) if args.out else Path(f"{proj.name}.wav")
        R.write_audio(out, audio)
        if args.save:
            sp = _numbered(Path(args.save), i, args.count)
            proj.save(sp)
        if args.stems:
            R.write_stems(proj, lib, _numbered(Path(args.stems), i, args.count), wrap=wrap)
        if not args.quiet:
            what = " > ".join(f"{s.name}:{s.bars}" for s in proj.sections) if song else f"{args.bars} bars"
            from .analysis import lufs

            print(f"{out}  {len(audio) / R.SR:.1f}s  {proj.bpm:g} BPM {proj.beats}/4  preset={proj.preset} seed={proj.seed}"
                  f"  {lufs(audio):.1f} LUFS  [{what}]  ({time.time() - t0:.1f}s)")
        last_audio = audio
    if args.play and last_audio is not None:
        _play(last_audio, loop=not song)
    return 0


def cmd_render(args) -> int:
    from . import render as R
    from .samples import Library

    lib = Library(args.samples)
    proj = Project.load(args.project)
    missing = sorted({t.sample for s in proj.sections for t in s.tracks if t.events and lib.get(t.sample) is None})
    for m in missing:
        print(f"warning: sample {m!r} not found; that track will be silent", file=sys.stderr)
    sections = None
    if args.section is not None:
        if not 1 <= args.section <= len(proj.sections):
            print(f"error: project has sections 1..{len(proj.sections)}", file=sys.stderr)
            return 2
        sections = [args.section - 1]
    loop = args.loop or (len(proj.sections) == 1 and proj.sections[0].kind == "loop") or sections is not None
    audio = R.render_project(proj, lib, sections=sections, wrap=loop)
    out = Path(args.out) if args.out else Path(args.project).with_suffix(".wav")
    R.write_audio(out, audio)
    if args.stems:
        R.write_stems(proj, lib, args.stems, wrap=loop)
    print(f"{out}  {len(audio) / R.SR:.1f}s  {proj.bpm:g} BPM")
    if args.play:
        _play(audio, loop=loop)
    return 0


def cmd_presets(_args) -> int:
    for name, p in PRESETS.items():
        sig = f"{p['beats']}/4"
        print(f"{name:14s} {p['bpm']:>3} BPM {sig:4s} {p['about']}")
    return 0


def cmd_samples(args) -> int:
    from . import samples as S

    if args.action == "dir":
        S.user_dir().mkdir(parents=True, exist_ok=True)
        for c in S.CATEGORIES:
            (S.user_dir() / c).mkdir(exist_ok=True)
        print(S.user_dir())
        return 0
    lib = S.Library(args.samples)
    if args.action == "add":
        if not args.items:
            print("error: give at least one audio file or folder", file=sys.stderr)
            return 2
        rc = 0
        for f in args.items:
            if Path(f).expanduser().is_dir():           # a whole pack
                added, problems = lib.add_pack(f, args.category)
                for s in added:
                    _report_added(s)
                for msg in problems:
                    print(f"skipped {msg}", file=sys.stderr)
                print(f"{len(added)} added from {f}" + (f", {len(problems)} skipped" if problems else ""))
                rc = rc or (1 if problems and not added else 0)
                continue
            try:
                _report_added(lib.add_user_sample(f, args.category, args.bars, args.root))
            except Exception as e:  # report and carry on with the rest
                print(f"skipped {f}: {e}", file=sys.stderr)
                rc = 1
        return rc
    if args.action == "info":
        if not args.items:
            print("error: name a sample, e.g. shatterbox samples info pocket", file=sys.stderr)
            return 2
        for name in args.items:
            s = lib.find(name)
            if s is None:
                print(f"error: no sample matching {name!r}", file=sys.stderr)
                return 2
            print(f"{s.id}\n  file     {s.path}\n  length   {s.seconds:.2f}s   source: {s.credit or s.source}")
            if s.category == "break":
                _, kinds = s.slices()
                guess = "" if s.confident else "   (estimated from the audio: if the hits below look wrong, re-add with --bars N)"
                print(f"  tempo    {s.bars} bar{'s' if s.bars != 1 else ''} at {s.bpm:.1f} BPM{guess}")
                print("  hits     " + " | ".join(kinds[i:i + 16] for i in range(0, len(kinds), 16)))
                print("           k kick  s snare  g ghost  h hat  q nothing new")
            elif s.root is not None:
                print(f"  root     {NOTE_NAMES[s.root % 12]}{s.root // 12 - 1}")
        return 0
    # list
    cats = [c for c in args.items if c in S.CATEGORIES] or S.CATEGORIES
    for c in cats:
        pool = lib.by_category(c)
        if not pool:
            continue
        used_by = ", ".join(r for r in ROLE_ORDER if c in ROLES[r][1])
        print(f"\n{c}  (tracks: {used_by})")
        for s in sorted(pool, key=lambda s: (s.source != "user", s.name)):
            extra = f"{s.bars} bars @ {s.bpm:5.1f} BPM" if c == "break" else ""
            tag = "*" if s.source == "user" else " "
            print(f"  {tag} {s.name:24s} {s.seconds:5.2f}s  {extra:22s} {s.credit}")
    print(f"\n* = yours. Drop files into {S.user_dir()}/<category>/ or use 'shatterbox samples add'.")
    return 0


def _report_added(s) -> None:
    extra = ""
    if s.category == "break":
        extra = f"  {s.bars} bar{'s' if s.bars != 1 else ''} @ {s.bpm:.1f} BPM" + ("" if s.confident else "  (estimated)")
    print(f"added {s.id}  ({s.seconds:.2f}s){extra}")


def cmd_credits(_args) -> int:
    from .samples import kit_dir

    f = kit_dir() / "CREDITS.md"
    print(f.read_text() if f.exists() else "Credits file missing from this install.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="shatterbox", description="Breakcore generator: loops and songs from onboard or your own samples.")
    ap.add_argument("--version", action="version", version=f"shatterbox {__version__}")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("gui", help="open the desktop app (default)").add_argument("project", nargs="?", help="project .json to open")

    p = sub.add_parser("loop", help="generate a loop", formatter_class=argparse.RawDescriptionHelpFormatter,
                       epilog="examples:\n  shatterbox loop -p mashcore --play\n  shatterbox loop --bpm 240 --chaos 0.9 -s break=my_amen -n 8 -o pack/chop.wav")
    _add_gen_options(p, song=False)
    p = sub.add_parser("song", help="generate a full track", formatter_class=argparse.RawDescriptionHelpFormatter,
                       epilog="examples:\n  shatterbox song -p sevens --minutes 3 -o sevens.flac --save sevens.json\n  shatterbox song -p lolicore --seed 42 --stems stems/")
    _add_gen_options(p, song=True)

    p = sub.add_parser("render", help="render a saved project (.json)")
    p.add_argument("project")
    p.add_argument("-o", "--out")
    p.add_argument("--section", type=int, metavar="N", help="render only section N (1-based), as a loop")
    p.add_argument("--loop", action="store_true", help="fold the ring-out into the start for seamless looping")
    p.add_argument("--stems", metavar="DIR")
    p.add_argument("--sample-dir", action="append", default=[], metavar="DIR", dest="samples")
    p.add_argument("--play", action="store_true")

    sub.add_parser("presets", help="list style presets")
    sub.add_parser("credits", help="where the onboard samples come from")

    p = sub.add_parser("samples", help="list, add or locate samples", formatter_class=argparse.RawDescriptionHelpFormatter,
                       epilog="examples:\n  shatterbox samples list break\n  shatterbox samples add ~/breaks/*.wav -c break\n"
                              "  shatterbox samples add ~/Downloads/SomeBreakPack/      (a whole folder)\n"
                              "  shatterbox samples add reese.wav -c bass --root C2\n  shatterbox samples info my_break\n"
                              "  shatterbox samples dir")
    p.add_argument("action", nargs="?", default="list", choices=["list", "add", "info", "dir"])
    p.add_argument("items", nargs="*", help="files or folders to add, sample names for info, or categories to list")
    p.add_argument("-c", "--category", help="category for added files (default: guessed from the name)")
    p.add_argument("--bars", type=int, help="for breaks: how many bars the loop is (default: estimated)")
    p.add_argument("--root", type=parse_note, help="for bass/stab/pad: the note the sample plays, e.g. C2")
    p.add_argument("--sample-dir", action="append", default=[], metavar="DIR", dest="samples")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        if args.cmd in (None, "gui"):
            from .gui import run

            return run(getattr(args, "project", None))
        if args.cmd == "loop":
            return cmd_generate(args, song=False)
        if args.cmd == "song":
            return cmd_generate(args, song=True)
        if args.cmd == "render":
            return cmd_render(args)
        if args.cmd == "presets":
            return cmd_presets(args)
        if args.cmd == "samples":
            return cmd_samples(args)
        if args.cmd == "credits":
            return cmd_credits(args)
    except BrokenPipeError:          # output piped into head, less, etc.
        try:
            sys.stdout.close()
        except Exception:
            pass
        return 0
    except (KeyError, ValueError, FileNotFoundError) as e:
        msg = e.args[0] if isinstance(e, KeyError) and e.args else e
        print(f"error: {msg}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
