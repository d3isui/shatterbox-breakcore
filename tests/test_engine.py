"""Engine tests. They use a throwaway data directory, never your real library."""
import numpy as np
import pytest


@pytest.fixture(scope="session")
def lib(tmp_path_factory):
    import os

    os.environ["XDG_DATA_HOME"] = str(tmp_path_factory.mktemp("xdg"))
    os.environ.pop("SHATTERBOX_SAMPLES", None)
    from shatterbox.samples import Library

    return Library()


def test_kit_is_complete_and_well_formed(lib):
    from shatterbox.model import ROLES

    for role, (_, cats, _) in ROLES.items():
        assert lib.by_category(*cats), f"no samples for {role}"
    for s in lib.samples.values():
        a = s.audio()
        assert a.ndim == 2 and a.shape[1] == 2 and len(a) > 100
        assert np.isfinite(a).all() and np.abs(a).max() <= 1.0
        if s.category == "break":
            starts, kinds = s.slices()
            assert len(kinds) == s.bars * 16 and len(starts) == len(kinds) + 1
            assert starts[0] == 0 and starts[-1] == len(a) and (np.diff(starts) >= 0).all()
            assert "k" in kinds and set(kinds) <= set("ksghq")
            assert 60 < s.bpm < 200


def test_presets_reference_real_samples(lib):
    from shatterbox.model import ROLES
    from shatterbox.presets import PRESETS

    for name, p in PRESETS.items():
        for role, sample in p["kit"].items():
            assert lib.find(sample, *ROLES[role][1]) is not None, f"{name}: {role} sample {sample!r} missing"


def test_every_preset_renders_a_loop_at_its_loudness(lib):
    from shatterbox import analysis as A, generate as G, render as R
    from shatterbox.presets import PRESETS

    for name in PRESETS:
        p = G.make_loop(G.new_project(lib, name, seed=3), lib, 4)
        a = R.render_project(p, lib, wrap=True)
        want = round(4 * p.steps_per_bar * p.step_seconds * R.SR)
        assert a.shape == (want, 2)
        assert np.isfinite(a).all()
        assert abs(A.lufs(a) - (p.loudness + 2.5 * p.master_drive)) < 1.0, name
        assert A.true_peak_db(a) < 0.0, name


def test_same_seed_same_audio(lib):
    from shatterbox import generate as G, render as R

    a = R.render_project(G.make_loop(G.new_project(lib, "mashcore", seed=42), lib, 2), lib, wrap=True)
    b = R.render_project(G.make_loop(G.new_project(lib, "mashcore", seed=42), lib, 2), lib, wrap=True)
    c = R.render_project(G.make_loop(G.new_project(lib, "mashcore", seed=43), lib, 2), lib, wrap=True)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)


def test_tonal_parts_stay_in_key(lib):
    from shatterbox import generate as G
    from shatterbox.presets import PRESETS, SCALES

    for name in PRESETS:
        for seed in (1, 2, 3):
            p = G.make_song(G.new_project(lib, name, seed=seed), lib, total_bars=24)
            scale = set(SCALES[p.styles["scale"]])
            key = p.styles["key"]
            for sec in p.sections:
                for t in sec.tracks:
                    if t.kind != "note":
                        continue
                    for e in t.events:
                        assert round(e.pitch - key) % 12 in scale, (name, seed, sec.name, t.role, e.pitch)


def test_chop_templates_are_valid():
    from shatterbox.generate import BEAT_ORDER, FILLS, HALFTIME, TEMPLATES, fit_template

    for tpl in [t for tier in TEMPLATES.values() for t in tier] + FILLS + HALFTIME:
        assert len(tpl) == 16 and set(tpl) <= set("KSGHN._"), tpl
        assert tpl[0] in "KSN", tpl
        for beats in BEAT_ORDER:
            assert len(fit_template(tpl, beats)) == beats * 4


def test_song_plan_hits_requested_length():
    from shatterbox.generate import plan_song

    for bars in (8, 16, 24, 32, 48, 64, 100, 160, 300):
        plan = plan_song(bars)
        assert sum(b for _, b in plan) == max(8, round(bars / 4) * 4)
        assert all(b >= 4 for _, b in plan)


def test_project_round_trips_through_json(lib, tmp_path):
    from shatterbox import generate as G, render as R
    from shatterbox.model import Project

    p = G.make_song(G.new_project(lib, "sevens", seed=5), lib, total_bars=16)
    f = tmp_path / "p.json"
    p.save(f)
    q = Project.load(f)
    assert q.to_dict() == p.to_dict()
    assert np.array_equal(R.render_project(p, lib, preview=True), R.render_project(q, lib, preview=True))


def test_reroll_only_touches_the_requested_range(lib):
    from shatterbox import generate as G

    p = G.make_loop(G.new_project(lib, "classic-chop", seed=9), lib, 4)
    sec = p.sections[0]
    S = p.steps_per_bar
    before = {t.role: [e.to_list() for e in t.events] for t in sec.tracks}
    G.reroll(p, lib, sec, ["break"], S, 2 * S, seed=123)
    for t in sec.tracks:
        now = [e.to_list() for e in t.events]
        if t.role != "break":
            assert now == before[t.role]
        else:
            outside = lambda evs: [e for e in evs if not (S <= e[0] < 2 * S)]
            assert outside(now) == outside(before["break"])
            assert now != before["break"]


def test_limiter_and_loudness_meter():
    from shatterbox import analysis as A, dsp

    rng = np.random.default_rng(0)
    x = (rng.standard_normal((dsp.SR * 2, 2)) * 0.5).astype(np.float32)
    y = dsp.limit(x, -3.0)
    assert np.abs(y).max() <= 10 ** (-3 / 20) + 1e-6
    t = np.arange(dsp.SR * 3) / dsp.SR
    tone = (0.5 * np.sin(2 * np.pi * 997 * t)).astype(np.float32)      # -6 dBFS sine, both channels
    assert abs(A.lufs(np.stack([tone, tone], axis=1)) - (-6.0)) < 0.2   # BS.1770: 997 Hz stereo sine at -6 dBFS reads about -6 LUFS


def test_loop_analysis_finds_bars_and_hits(lib):
    from shatterbox import analysis as A

    s = lib.find("pocket")
    est = A.estimate_loop(s.mono())
    assert est["bars"] == 4 and abs(est["bpm"] - 100) < 0.5
    _, guessed = A.slice_break(s.mono(), 4)
    _, truth = s.slices()
    kicks = [i for i, c in enumerate(truth) if c == "k"]
    snares = [i for i, c in enumerate(truth) if c == "s"]
    assert sum(guessed[i] == "k" for i in kicks) >= 0.7 * len(kicks)
    assert sum(guessed[i] in "sg" for i in snares) >= 0.7 * len(snares)


def test_user_samples(lib, tmp_path):
    import soundfile as sf
    from shatterbox import generate as G, render as R

    src = lib.find("twostep").audio()
    f = tmp_path / "My Break.wav"                       # no tempo in the name: must be worked out from the audio
    sf.write(f, src * 0.3, 44100)
    s = lib.add_user_sample(f, "break")
    assert s.source == "user" and s.bars == 4 and abs(s.bpm - 170) < 1
    assert len(s.slices()[0]) == 65
    bass = tmp_path / "sub_F1.wav"
    sf.write(bass, np.sin(np.arange(44100) * 2 * np.pi * 43.65 / 44100).astype(np.float32), 44100)
    b = lib.add_user_sample(bass, "bass")
    assert b.root == 29
    p = G.make_loop(G.new_project(lib, "classic-chop", seed=1, kit={"break": "my_break", "bass": "sub_f1"}), lib, 2)
    assert p.sections[0].track("break").sample == s.id
    assert p.sections[0].track("bass").tune == 7          # F1 up to C2
    assert np.abs(R.render_project(p, lib, wrap=True)).max() > 0.5
    pack = tmp_path / "pack" / "drums"
    pack.mkdir(parents=True)
    sf.write(pack / "kick_hard.wav", lib.find("gabber").audio(), 44100)
    sf.write(pack / "loop_140bpm.wav", lib.find("soulride").audio(), 44100)
    (pack / "readme.txt").write_text("not audio")
    added, problems = lib.add_pack(tmp_path / "pack")
    assert sorted(a.category for a in added) == ["break", "kick"] and not problems
    with pytest.raises(KeyError):
        G.new_project(lib, "classic-chop", kit={"break": "does_not_exist"})
