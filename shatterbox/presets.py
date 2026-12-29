"""Style presets: starting points for tempo, knobs, kit and playing styles."""
from __future__ import annotations

PRESETS: dict[str, dict] = {
    "classic-chop": {
        "about": "A soul break run fast and chopped, reese bass, rave stabs. The baseline.",
        "bpm": 174, "beats": 4, "loudness": -9.0,
        "knobs": dict(chaos=0.45, density=0.9, stutter=0.3, pitch=0.2, reverse=0.1, kicks=0.25,
                      bass=0.7, melody=0.35, drive=0.3, crush=0.05, space=0.25),
        "styles": dict(bass="reese", lead="stab", kick="follow", perc="ride", scale="minor"),
        "kit": {"break": "soulride", "break2": "breakneck", "kick": "bd_haus", "snare": "ac_snare_crushed",
                "perc": "ac_ride", "bass": "reese", "lead": "saw_stab", "pad": "dark", "rise": "riser_noise", "hit": "impact"},
    },
    "mashcore": {
        "about": "Two breaks fighting, gabber kicks, hoovers, everything in the red.",
        "bpm": 230, "beats": 4, "loudness": -7.5,
        "knobs": dict(chaos=0.85, density=0.95, stutter=0.7, pitch=0.6, reverse=0.3, kicks=0.65,
                      bass=0.5, melody=0.5, drive=0.7, crush=0.3, space=0.15),
        "styles": dict(bass="sub", lead="hoover", kick="sync", perc="glitch", scale="phrygian"),
        "kit": {"break": "dbeat", "break2": "breakneck", "kick": "gabber", "snare": "trash", "perc": "glitch_a",
                "bass": "growl", "lead": "hoover", "pad": "dark", "rise": "riser_tone", "hit": "impact"},
    },
    "raggacore": {
        "about": "Heavy 808 sub, offbeat organ skank, rolling breaks with hand percussion.",
        "bpm": 185, "beats": 4, "loudness": -9.0,
        "knobs": dict(chaos=0.5, density=0.9, stutter=0.45, pitch=0.25, reverse=0.12, kicks=0.3,
                      bass=0.9, melody=0.65, drive=0.35, crush=0.08, space=0.3),
        "styles": dict(bass="boom", lead="skank", kick="follow", perc="hats", scale="minor"),
        "kit": {"break": "rollout", "break2": "safari", "kick": "sub_808", "snare": "ac_rimshot", "perc": "ac_hat_open",
                "bass": "boom_808", "lead": "organ", "pad": "dark", "rise": "siren", "hit": "impact"},
    },
    "gabber-breaks": {
        "about": "Four-on-the-floor distorted kick, offbeat hats, breaks shredded over the top.",
        "bpm": 200, "beats": 4, "loudness": -7.5,
        "knobs": dict(chaos=0.55, density=0.9, stutter=0.5, pitch=0.3, reverse=0.1, kicks=1.0,
                      bass=0.15, melody=0.45, drive=0.8, crush=0.2, space=0.15),
        "styles": dict(bass="sub", lead="hoover", kick="four", perc="hats", scale="phrygian"),
        "kit": {"break": "twostep", "break2": "dbeat", "kick": "gabber", "snare": "clap", "perc": "ac_hat_open",
                "bass": "sub", "lead": "hoover", "pad": "dark", "rise": "riser_noise", "hit": "impact"},
    },
    "lolicore": {
        "about": "Absurd tempo, chiptune arps, drills and pitch ramps everywhere.",
        "bpm": 280, "beats": 4, "loudness": -8.0,
        "knobs": dict(chaos=0.9, density=0.95, stutter=0.9, pitch=0.8, reverse=0.2, kicks=0.6,
                      bass=0.5, melody=0.95, drive=0.5, crush=0.45, space=0.1),
        "styles": dict(bass="acid", lead="chip", kick="sync", perc="glitch", scale="major"),
        "kit": {"break": "rollout", "break2": "tumble", "kick": "gabber_short", "snare": "ac_snare", "perc": "elec_blip",
                "bass": "acid", "lead": "chip", "pad": "choir", "rise": "laser", "hit": "ac_crash"},
    },
    "sevens": {
        "about": "7/4 breaks under strings and bells. Melancholy with teeth.",
        "bpm": 170, "beats": 7, "loudness": -10.5,
        "knobs": dict(chaos=0.6, density=0.9, stutter=0.5, pitch=0.3, reverse=0.2, kicks=0.1,
                      bass=0.55, melody=0.85, drive=0.2, crush=0.05, space=0.5),
        "styles": dict(bass="reese", lead="bell", kick="follow", perc="ride", scale="harmonic"),
        "kit": {"break": "soulride", "break2": "jazzride", "kick": "ac_kick", "snare": "ac_crossstick", "perc": "ac_ride",
                "bass": "sub", "lead": "bell", "pad": "strings", "rise": "rev_swell", "hit": "ac_crash"},
    },
    "jazz-shred": {
        "about": "A swinging ride-cymbal break torn apart, upright-style sub, plucked lines.",
        "bpm": 190, "beats": 4, "loudness": -10.0,
        "knobs": dict(chaos=0.65, density=0.9, stutter=0.55, pitch=0.3, reverse=0.2, kicks=0.12,
                      bass=0.6, melody=0.7, drive=0.2, crush=0.03, space=0.4),
        "styles": dict(bass="reese", lead="pluck", kick="follow", perc="ride", scale="dorian"),
        "kit": {"break": "jazzride", "break2": "rollout", "kick": "ac_kick", "snare": "ac_buzz", "perc": "ac_ride_bell",
                "bass": "bass_woodsy_c", "lead": "pluck", "pad": "glass", "rise": "rev_swell", "hit": "ac_crash"},
    },
    "glitch-idm": {
        "about": "Slower, micro-edited and bit-crushed. More scalpel than hammer.",
        "bpm": 160, "beats": 4, "loudness": -10.5,
        "knobs": dict(chaos=0.7, density=0.75, stutter=0.8, pitch=0.5, reverse=0.4, kicks=0.1,
                      bass=0.5, melody=0.45, drive=0.15, crush=0.5, space=0.35),
        "styles": dict(bass="sub", lead="bell", kick="follow", perc="glitch", scale="dorian"),
        "kit": {"break": "arovane_c", "break2": "compus", "kick": "elec_hollow_kick", "snare": "elec_snare", "perc": "glitch_perc3",
                "bass": "sub", "lead": "pluck", "pad": "glass", "rise": "downlifter", "hit": "rev_swell"},
    },
    "acid-drill": {
        "about": "Relentless acid line, drilled snares, no melody to hide behind.",
        "bpm": 210, "beats": 4, "loudness": -8.0,
        "knobs": dict(chaos=0.65, density=0.92, stutter=0.65, pitch=0.45, reverse=0.15, kicks=0.5,
                      bass=0.95, melody=0.12, drive=0.6, crush=0.15, space=0.18),
        "styles": dict(bass="acid", lead="stab", kick="sync", perc="glitch", scale="phrygian"),
        "kit": {"break": "twostep", "break2": "tumble", "kick": "industrial", "snare": "trash", "perc": "zap",
                "bass": "acid", "lead": "orch_hit", "pad": "dark", "rise": "riser_tone", "hit": "impact"},
    },
}

DEFAULT_PRESET = "classic-chop"

BASS_STYLES = ["reese", "sub", "boom", "acid"]
LEAD_STYLES = ["stab", "chip", "skank", "hoover", "bell", "pluck"]
KICK_STYLES = ["follow", "sync", "four"]
PERC_STYLES = ["glitch", "hats", "ride"]
SCALES = {
    "minor": [0, 2, 3, 5, 7, 8, 10],
    "phrygian": [0, 1, 3, 5, 7, 8, 10],
    "harmonic": [0, 2, 3, 5, 7, 8, 11],
    "dorian": [0, 2, 3, 5, 7, 9, 10],
    "major": [0, 2, 4, 5, 7, 9, 11],
}
# chord roots as scale degrees (0 = tonic), one per harmonic bar
PROGRESSIONS = {
    "minor": [[0, 0, 0, 0], [0, 0, 5, 6], [0, 0, 3, 4], [0, 5, 2, 6], [0, 6, 5, 6], [0, 3, 5, 4]],
    "phrygian": [[0, 0, 0, 0], [0, 0, 1, 0], [0, 1, 0, 6], [0, 0, 5, 1]],
    "harmonic": [[0, 5, 3, 4], [0, 0, 5, 4], [0, 3, 4, 4], [0, 5, 0, 4]],
    "dorian": [[0, 0, 3, 3], [0, 3, 0, 6], [0, 0, 0, 0], [0, 6, 3, 0]],
    "major": [[0, 4, 5, 3], [0, 5, 3, 4], [0, 3, 4, 4], [0, 0, 3, 4]],
}
