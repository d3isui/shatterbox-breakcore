"""Main window: wires the panels, the grid, rendering and playback together."""
from __future__ import annotations

import json
import random
import subprocess
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSettings, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox,
                               QToolButton, QVBoxLayout, QWidget)

from .. import generate as G
from .. import render as R
from ..audio_out import Player, describe_backend
from ..dsp import SR
from ..model import SECTION_KINDS, Project, Section
from ..model import Event
from ..samples import AUDIO_EXT, Library, kit_dir, user_dir
from .widgets import Arranger, BreakView, GeneratorPanel, GridView, ImportDialog, Inspector, TrackHeaders

AUDIO_FILTER = "Audio (" + " ".join(f"*{e}" for e in sorted(AUDIO_EXT)) + ");;All files (*)"
EXPORT_FILTER = "WAV (*.wav);;FLAC (*.flac);;Ogg Vorbis (*.ogg);;MP3 (*.mp3)"


class _Signals(QObject):
    done = Signal(int, object, str, float, float)


class _RenderJob(QRunnable):
    def __init__(self, token: int, data: dict, mode: str, idx: int, lib: Library, cache: R.RenderCache, signals: _Signals):
        super().__init__()
        self.args = (token, data, mode, idx, lib, cache, signals)

    def run(self) -> None:
        token, data, mode, idx, lib, cache, signals = self.args
        t0 = time.time()
        audio = None
        try:
            proj = Project.from_dict(data)
            if mode == "section":
                audio = R.render_project(proj, lib, sections=[idx], wrap=True, cache=cache, preview=True)
            else:
                audio = R.render_project(proj, lib, sections=list(range(idx, len(proj.sections))), cache=cache, preview=True)
            from ..analysis import lufs

            loud = lufs(audio[: 60 * SR]) if len(audio) else float("-inf")
        except Exception:
            traceback.print_exc()
            loud = float("-inf")
        signals.done.emit(token, audio, mode, time.time() - t0, loud)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Shatterbox")
        self.resize(1500, 800)
        self.setAcceptDrops(True)
        self.settings = QSettings("shatterbox", "shatterbox")
        self.lib = Library()
        self.player = Player()
        self.audition_player = Player()
        self.cache = R.RenderCache()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.sig = _Signals()
        self.sig.done.connect(self._render_done)
        self.token = 0
        self.project = Project()
        self.sec_idx = 0
        self.play_mode: str | None = None
        self.pending_play: str | None = None
        self.song_start = 0
        self._restart_pos = False
        self.kit_overrides: dict[str, str] = {}
        self.undo_stack: list[tuple[str, int]] = []
        self.redo_stack: list[tuple[str, int]] = []
        self._undo_tag = (None, 0.0)
        self.path: Path | None = None
        self.dirty = False
        self._warned_audio = False

        self._build_ui()
        self._build_menu()
        self.render_timer = QTimer(self)
        self.render_timer.setSingleShot(True)
        self.render_timer.setInterval(90)
        self.render_timer.timeout.connect(self._start_render)
        self.ui_timer = QTimer(self)
        self.ui_timer.setInterval(33)
        self.ui_timer.timeout.connect(self._tick)
        self.ui_timer.start()
        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        self.gen_loop(record=False)
        self.dirty = False
        self._title()

    # ================================================================== UI
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(1)

        self.panel = GeneratorPanel()
        self.panel.generateLoop.connect(self.gen_loop)
        self.panel.generateSong.connect(self.gen_song)
        self.panel.knobChanged.connect(self._knob_changed)
        self.panel.bpmChanged.connect(self._bpm_changed)
        self.panel.loudnessChanged.connect(self._loudness_changed)
        self.panel.presetPicked.connect(lambda n: self.status(f"preset {n}: press Loop or Song to hear it"))
        outer.addWidget(self.panel)

        center = QWidget()
        cv = QVBoxLayout(center)
        cv.setContentsMargins(10, 8, 10, 4)
        cv.setSpacing(6)
        outer.addWidget(center, 1)

        # transport
        bar = QHBoxLayout()
        self.b_play = QPushButton("▶  Loop section")
        self.b_play.setObjectName("go")
        self.b_play.setToolTip("Loop the selected section (Space). Edits are heard on the next pass.")
        self.b_song = QPushButton("▶  Play song")
        self.b_song.setToolTip("Play from the selected section to the end (Shift+Space)")
        self.b_stop = QPushButton("■  Stop")
        self.info = QLabel()
        self.info.setObjectName("dim")
        self.b_play.clicked.connect(self.play_section)
        self.b_song.clicked.connect(self.play_song)
        self.b_stop.clicked.connect(self.stop_play)
        for b in (self.b_play, self.b_song, self.b_stop):
            b.setFocusPolicy(Qt.NoFocus)
            bar.addWidget(b)
        self.b_aud = QPushButton("Audition")
        self.b_aud.setCheckable(True)
        self.b_aud.setChecked(True)
        self.b_aud.setFocusPolicy(Qt.NoFocus)
        self.b_aud.setToolTip("Hear a step or a slice when you click it (while nothing else is playing)")
        bar.addWidget(self.b_aud)
        bar.addSpacing(10)
        bar.addWidget(self.info, 1)
        for text, tip, fn in (("Add samples…", "Bring your own breaks, kicks, basses… (Ctrl+I). You can also drop files on the window.", self.add_samples),
                              ("Export…", "Write the loop or song to an audio file (Ctrl+E)", self.export_audio)):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(fn)
            bar.addWidget(b)
        cv.addLayout(bar)

        # arranger
        self.arranger = Arranger()
        self.arranger.selected.connect(self.select_section)
        self.arranger.renameRequested.connect(self.rename_section)
        cv.addWidget(self.arranger)
        tools = QHBoxLayout()
        self.b_add = QToolButton()
        self.b_add.setText("+ Section")
        self.b_add.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.b_add)
        for kind in SECTION_KINDS[:-1]:
            menu.addAction(kind, lambda k=kind: self.add_section(k))
        self.b_add.setMenu(menu)
        tools.addWidget(self.b_add)
        for text, tip, fn in (("Duplicate", "Copy the selected section", self.duplicate_section),
                              ("Delete", "Remove the selected section", self.delete_section),
                              ("◀", "Move section earlier", lambda: self.move_section(-1)),
                              ("▶", "Move section later", lambda: self.move_section(1)),
                              ("Re-roll section", "Regenerate the selected section from the current knobs (Ctrl+R)", self.reroll_section)):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(fn)
            tools.addWidget(b)
        tools.addSpacing(12)
        tools.addWidget(QLabel("Kind"))
        self.sec_kind = QComboBox()
        for k in SECTION_KINDS:
            self.sec_kind.addItem(k)
        self.sec_kind.setToolTip("Changing the kind regenerates the section in that role")
        self.sec_kind.activated.connect(self._kind_changed)
        tools.addWidget(self.sec_kind)
        tools.addWidget(QLabel("Bars"))
        self.sec_bars = QSpinBox()
        self.sec_bars.setRange(1, 64)
        self.sec_bars.setToolTip("Shorter cuts the end off; longer generates the new bars")
        self.sec_bars.valueChanged.connect(self._bars_changed)
        tools.addWidget(self.sec_bars)
        tools.addStretch(1)
        cv.addLayout(tools)

        # grid
        row = QHBoxLayout()
        row.setSpacing(0)
        self.headers = TrackHeaders(self.lib)
        self.headers.sampleChanged.connect(self._sample_changed)
        self.headers.flagToggled.connect(self._flag_toggled)
        self.headers.trackSelected.connect(self._track_selected)
        self.grid = GridView(self.lib)
        self.grid.aboutToEdit.connect(self.push_undo)
        self.grid.edited.connect(self._edited)
        self.grid.selectionChanged.connect(self._selection_changed)
        self.grid.trackSelected.connect(self._track_selected)
        self.grid.rerollRequested.connect(lambda: self._action("reroll_steps"))
        self.grid.stepClicked.connect(self._audition_step)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.grid)
        self.scroll.setWidgetResizable(False)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        row.addWidget(self.headers)
        row.addWidget(self.scroll, 1)
        cv.addLayout(row, 1)

        # the break under the microscope
        self.break_label = QLabel()
        self.break_label.setObjectName("dim")
        cv.addWidget(self.break_label)
        self.break_view = BreakView(self.lib)
        self.break_view.sliceClicked.connect(self._slice_clicked)
        cv.addWidget(self.break_view)

        self.inspector = Inspector()
        self.inspector.eventEdited.connect(self._event_field)
        self.inspector.trackEdited.connect(self._track_field)
        self.inspector.action.connect(self._action)
        outer.addWidget(self.inspector)

        self.backend_label = QLabel(f"audio out: {describe_backend()}")
        self.backend_label.setObjectName("dim")
        self.statusBar().addPermanentWidget(self.backend_label)

    def _build_menu(self) -> None:
        mb = self.menuBar()

        def add(menu, text, fn, key=None):
            a = QAction(text, self)
            if key:
                a.setShortcut(QKeySequence(key))
            a.triggered.connect(lambda _=False: fn())
            menu.addAction(a)
            return a

        m = mb.addMenu("&File")
        add(m, "Generate loop", self.gen_loop, "Ctrl+L")
        add(m, "Generate song", self.gen_song, "Ctrl+G")
        m.addSeparator()
        add(m, "Open project…", self.open_dialog, "Ctrl+O")
        add(m, "Save project", self.save, "Ctrl+S")
        add(m, "Save project as…", self.save_as, "Ctrl+Shift+S")
        m.addSeparator()
        add(m, "Export audio…", self.export_audio, "Ctrl+E")
        add(m, "Export selected section as loop…", self.export_section)
        add(m, "Export stems…", self.export_stems)
        m.addSeparator()
        add(m, "Quit", self.close, "Ctrl+Q")
        m = mb.addMenu("&Edit")
        add(m, "Undo", self.undo, "Ctrl+Z")
        add(m, "Redo", self.redo, "Ctrl+Shift+Z")
        m.addSeparator()
        add(m, "Re-roll section", self.reroll_section, "Ctrl+R")
        add(m, "Fit section to window", self._fit, "Ctrl+0")
        m = mb.addMenu("&Samples")
        add(m, "Add samples…", self.add_samples, "Ctrl+I")
        add(m, "Add a folder (sample pack)…", self.add_pack, "Ctrl+Shift+I")
        add(m, "Open my sample folder", self.open_sample_folder)
        add(m, "Rescan sample folders", self.rescan_samples, "F5")
        add(m, "Use the preset's kit again", self.reset_kit)
        m = mb.addMenu("&Play")
        add(m, "Loop section / stop", self.toggle_play, "Space")
        add(m, "Play song from here", self.play_song, "Shift+Space")
        add(m, "Stop", self.stop_play, "Escape")
        m = mb.addMenu("&Help")
        add(m, "Keys and mouse", self.show_help, "F1")
        add(m, "Where the onboard samples come from", self.show_credits)

    # ================================================================== helpers
    @property
    def section(self) -> Section:
        return self.project.sections[self.sec_idx]

    def status(self, text: str, ms: int = 6000) -> None:
        self.statusBar().showMessage(text, ms)

    def _title(self) -> None:
        name = self.path.name if self.path else self.project.name
        self.setWindowTitle(f"Shatterbox — {name}{' *' if self.dirty else ''}")

    def _fit(self) -> None:
        self.grid.fit(self.scroll.viewport().width(), self.scroll.height())
        self.headers.set_row_height(self.grid.ROW)

    def set_project(self, project: Project, idx: int = 0, show_in_panel: bool = True) -> None:
        self.project = project
        self.sec_idx = max(0, min(idx, len(project.sections) - 1))
        if show_in_panel:
            self.panel.show_project(project)
        self.refresh(fit=True)
        self._restart_pos = True
        self.schedule_render()

    def refresh(self, fit: bool = False, keep_selection: bool = False) -> None:
        sec = self.section
        self.arranger.set_project(self.project, self.sec_idx)
        self.headers.build(sec)
        self.grid.set_section(self.project, sec, keep_selection)
        if fit:
            self._fit()
        for w, setter in ((self.sec_kind, lambda: self.sec_kind.setCurrentText(sec.kind)), (self.sec_bars, lambda: self.sec_bars.setValue(sec.bars))):
            w.blockSignals(True)
            setter()
            w.blockSignals(False)
        self._track_selected(self.grid.cur)
        p = self.project
        secs = p.seconds
        self.info.setText(f"{p.bpm:g} BPM · {p.beats}/4 · {p.total_bars} bars · {int(secs // 60)}:{int(secs % 60):02d}"
                          f" · seed {p.seed} · {len(p.sections)} section{'s' if len(p.sections) != 1 else ''}")
        self._title()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        QTimer.singleShot(0, self._fit)

    # ================================================================== undo
    def push_undo(self, tag: str | None = None) -> None:
        now = time.time()
        if tag is not None and self._undo_tag[0] == tag and now - self._undo_tag[1] < 1.2:
            self._undo_tag = (tag, now)
            return
        self._undo_tag = (tag, now)
        self.undo_stack.append((json.dumps(self.project.to_dict()), self.sec_idx))
        del self.undo_stack[:-80]
        self.redo_stack.clear()
        self.dirty = True
        self._title()

    def _restore(self, snap: tuple[str, int]) -> None:
        self.set_project(Project.from_dict(json.loads(snap[0])), snap[1])

    def undo(self) -> None:
        if not self.undo_stack:
            return
        self.redo_stack.append((json.dumps(self.project.to_dict()), self.sec_idx))
        self._restore(self.undo_stack.pop())
        self._undo_tag = (None, 0.0)
        self.status("undo")

    def redo(self) -> None:
        if not self.redo_stack:
            return
        self.undo_stack.append((json.dumps(self.project.to_dict()), self.sec_idx))
        self._restore(self.redo_stack.pop())
        self.status("redo")

    # ================================================================== generation
    def _new_from_panel(self) -> tuple[Project, dict]:
        v = self.panel.values()
        seed = v["seed"] if v["lock"] else random.randint(1, 999999)
        kit = {r: s for r, s in self.kit_overrides.items() if self.lib.get(s) is not None}
        proj = G.new_project(self.lib, v["preset"], seed, v["bpm"], v["beats"], v["knobs"], kit, v["styles"])
        proj.loudness = float(v["loudness"])
        return proj, v

    def gen_loop(self, record: bool = True) -> None:
        if record:
            self.push_undo()
        proj, v = self._new_from_panel()
        G.make_loop(proj, self.lib, v["bars"])
        self.path = None
        self.set_project(proj)
        self.status(f"loop: {proj.preset}, seed {proj.seed}")

    def gen_song(self) -> None:
        self.push_undo()
        proj, v = self._new_from_panel()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            G.make_song(proj, self.lib, minutes=v["minutes"])
        finally:
            QApplication.restoreOverrideCursor()
        self.path = None
        self.set_project(proj)
        self.status(f"song: {proj.preset}, seed {proj.seed}, {len(proj.sections)} sections. Shift+Space plays it through.")

    def _knob_changed(self, name: str, value: float) -> None:
        self.project.knobs[name] = value
        if name == "drive":
            self.project.master_drive = 0.15 + 0.6 * value
        if name in ("drive", "space"):
            self.schedule_render()

    def _loudness_changed(self, value: float) -> None:
        self.project.loudness = float(value)
        self.schedule_render()

    def _bpm_changed(self, bpm: float) -> None:
        self.project.bpm = float(bpm)
        self.refresh(keep_selection=True)
        self.schedule_render()

    # ================================================================== sections
    def select_section(self, idx: int) -> None:
        if idx == self.sec_idx or not 0 <= idx < len(self.project.sections):
            return
        self.sec_idx = idx
        self.refresh(fit=True)
        if self.play_mode == "section":
            self._restart_pos = True
            self.schedule_render()

    def _unique_name(self, kind: str) -> str:
        names = {s.name for s in self.project.sections}
        if kind not in names:
            return kind
        n = 2
        while f"{kind} {n}" in names:
            n += 1
        return f"{kind} {n}"

    def add_section(self, kind: str) -> None:
        self.push_undo()
        bars = 4 if kind in ("build", "intro", "outro") else 8
        sec = G.generate_section(self.project, self.lib, kind, bars, None, self._unique_name(kind))
        self.project.sections.insert(self.sec_idx + 1, sec)
        self.sec_idx += 1
        self.refresh(fit=True)
        self._after_structure()

    def duplicate_section(self) -> None:
        self.push_undo()
        d = self.section.to_dict()
        sec = Section.from_dict(json.loads(json.dumps(d)))
        sec.name = self._unique_name(sec.kind)
        self.project.sections.insert(self.sec_idx + 1, sec)
        self.sec_idx += 1
        self.refresh(fit=True)
        self._after_structure()

    def delete_section(self) -> None:
        if len(self.project.sections) <= 1:
            self.status("a project needs at least one section")
            return
        self.push_undo()
        del self.project.sections[self.sec_idx]
        self.sec_idx = min(self.sec_idx, len(self.project.sections) - 1)
        self.refresh(fit=True)
        self._after_structure()

    def move_section(self, d: int) -> None:
        j = self.sec_idx + d
        if not 0 <= j < len(self.project.sections):
            return
        self.push_undo()
        s = self.project.sections
        s[self.sec_idx], s[j] = s[j], s[self.sec_idx]
        self.sec_idx = j
        self.refresh()
        self._after_structure()

    def rename_section(self, idx: int) -> None:
        self.select_section(idx)
        name, ok = QInputDialog.getText(self, "Rename section", "Name", text=self.section.name)
        if ok and name.strip():
            self.push_undo()
            self.section.name = name.strip()[:24]
            self.refresh(keep_selection=True)

    def reroll_section(self) -> None:
        self.push_undo()
        old = self.section
        new = G.generate_section(self.project, self.lib, old.kind, old.bars, None, old.name)
        for t in new.tracks:   # keep the mix decisions made on the old one
            o = old.track(t.role)
            if o is not None:
                t.sample, t.mute, t.solo = o.sample, o.mute, o.solo
        self.project.sections[self.sec_idx] = new
        self.refresh()
        self._restart_pos = False
        self.schedule_render()
        self.status(f"re-rolled {new.name}")

    def _kind_changed(self, _i: int) -> None:
        kind = self.sec_kind.currentText()
        old = self.section
        if kind == old.kind:
            return
        self.push_undo()
        name = self._unique_name(kind) if old.name.split(" ")[0] == old.kind else old.name
        self.project.sections[self.sec_idx] = G.generate_section(self.project, self.lib, kind, old.bars, None, name)
        self.refresh()
        self.schedule_render()

    def _bars_changed(self, bars: int) -> None:
        sec = self.section
        if bars == sec.bars:
            return
        self.push_undo("bars")
        S = self.project.steps_per_bar
        old_total = sec.bars * S
        sec.bars = bars
        if bars * S < old_total:
            for t in sec.tracks:
                t.clear_range(bars * S, 10 ** 9)
        else:
            G.reroll(self.project, self.lib, sec, None, old_total, bars * S)
        self.refresh(fit=True)
        self._after_structure()

    def _after_structure(self) -> None:
        self._restart_pos = True
        self.schedule_render()

    # ================================================================== editing
    def _edited(self) -> None:
        self.dirty = True
        self.schedule_render()

    def _selection_changed(self) -> None:
        self.inspector.show_events(self.grid.sel, self.section)
        self._update_break_view()

    def _break_track_index(self) -> int:
        """The break track the waveform shows: the current track if it is one, else the main break."""
        tracks = self.section.tracks
        if 0 <= self.grid.cur < len(tracks) and tracks[self.grid.cur].kind == "break":
            return self.grid.cur
        return next((i for i, t in enumerate(tracks) if t.kind == "break"), -1)

    def _update_break_view(self) -> None:
        ti = self._break_track_index()
        if ti < 0:
            self.break_view.set_sample("", set(), set())
            self.break_label.setText("")
            return
        t = self.section.tracks[ti]
        n = self.grid.slice_count(t.sample)
        used = {(e.slice + j) % n for e in t.events for j in range(e.length if e.retrig == 1 and not e.reverse else 1)}
        marked = {e.slice % n for i, e in self.grid.sel if i == ti}
        self.break_view.set_sample(t.sample, used, marked)
        smp = self.lib.get(t.sample)
        if smp is None:
            self.break_label.setText(f"{t.role}: sample missing")
            return
        guess = "" if smp.confident else "  (bar count estimated: if the slices look off, re-add the file and set Bars)"
        act = "click a slice to give it to the selected step" if marked else "click a slice to hear it; select steps first to assign it"
        self.break_label.setText(f"{t.role.upper()} · {smp.name} · {smp.bars} bar{'s' if smp.bars != 1 else ''} at {smp.bpm:.0f} BPM"
                                 f" · {smp.credit} · {act}{guess}")

    def _play_audition(self, audio) -> None:
        if audio is None or len(audio) == 0 or self.player.playing or self.pending_play:
            return
        self.audition_player.play(audio, loop=False)

    def _audition_step(self, ti: int, event) -> None:
        if not self.b_aud.isChecked() or self.player.playing or not (0 <= ti < len(self.section.tracks)):
            return
        try:
            self._play_audition(R.audition(self.project, self.section.tracks[ti], event, self.lib))
        except Exception:
            traceback.print_exc()

    def _slice_clicked(self, sl: int) -> None:
        ti = self._break_track_index()
        if ti < 0:
            return
        t = self.section.tracks[ti]
        mine = [e for i, e in self.grid.sel if i == ti]
        if mine:
            self.push_undo("slice-pick")
            for e in mine:
                e.slice = sl
            self.grid.update()
            self.inspector.show_events(self.grid.sel, self.section)
            self._update_break_view()
            self.dirty = True
            self.schedule_render()
        if self.b_aud.isChecked() and not self.player.playing:
            try:
                self._play_audition(R.audition(self.project, t, Event(0, 2, sl), self.lib))
            except Exception:
                traceback.print_exc()

    def _track_selected(self, ti: int) -> None:
        if not self.section.tracks:
            return
        ti = max(0, min(ti, len(self.section.tracks) - 1))
        self.grid.cur = ti
        self.grid.update()
        self.headers.set_current(ti)
        self.inspector.show_track(self.section.tracks[ti])
        self._update_break_view()

    def _event_field(self, field: str, val) -> None:
        if not self.grid.sel:
            return
        self.push_undo("ev-" + field)
        total = self.grid.total
        for ti, e in self.grid.sel:
            t = self.section.tracks[ti]
            if field == "slice":
                if t.kind == "break":
                    e.slice = int(val) % self.grid.slice_count(t.sample)
            elif field == "length":
                e.length = max(1, min(int(val), total - e.step))
            elif field in ("retrig",):
                e.retrig = max(1, int(val))
            elif field == "reverse":
                e.reverse = bool(val)
            else:
                setattr(e, field, float(val))
        self.grid.update()
        self.schedule_render()

    def _track_field(self, field: str, val) -> None:
        t = self.section.tracks[self.grid.cur]
        self.push_undo("tr-" + field)
        setattr(t, field, bool(val) if field == "sync" else float(val))
        self.schedule_render()

    def _flag_toggled(self, ti: int, flag: str, val: bool) -> None:
        setattr(self.section.tracks[ti], flag, val)
        self.grid.update()
        self.schedule_render()

    def _sample_changed(self, role: str, sid: str) -> None:
        if not sid:
            return
        self.push_undo()
        smp = self.lib.get(sid)
        for sec in self.project.sections:
            t = sec.track(role)
            if t is None:
                continue
            t.sample = sid
            if t.kind == "note":
                t.tune = G.tune_for(smp, role)
            elif t.kind == "break":
                t.tune = G.break_tune(smp, self.project.bpm)
        self.project.kit[role] = sid
        self.kit_overrides[role] = sid
        self.grid.update()
        self._track_selected(self.grid.cur)
        self.schedule_render()
        self.status(f"{role} → {sid.split('/')[-1]} (kept for the next Generate; Samples ▸ Use the preset's kit again to undo)")

    def _action(self, name: str) -> None:
        sec, grid = self.section, self.grid
        S = self.project.steps_per_bar
        track = sec.tracks[grid.cur]
        bar = grid.sel[0][1].step // S if grid.sel else grid.cursor_step // S
        if name == "reroll_steps":
            if not grid.sel:
                self.status("select one or more steps first")
                return
            self.push_undo()
            for ti, e in grid.sel:
                G.mutate_event(self.project, self.lib, sec.tracks[ti], e)
        elif name == "delete_steps":
            if not grid.sel:
                return
            self.push_undo()
            for ti, e in grid.sel:
                sec.tracks[ti].events = [x for x in sec.tracks[ti].events if x is not e]
            grid.sel = []
        elif name == "reroll_track":
            self.push_undo()
            G.reroll(self.project, self.lib, sec, [track.role])
            grid.sel = []
            self.status(f"re-rolled {track.role}")
        elif name in ("reroll_bar", "reroll_bar_all"):
            self.push_undo()
            G.reroll(self.project, self.lib, sec, [track.role] if name == "reroll_bar" else None, bar * S, (bar + 1) * S)
            grid.sel = []
            self.status(f"re-rolled bar {bar + 1}" + (f" on {track.role}" if name == "reroll_bar" else ""))
        elif name == "clear_track":
            self.push_undo()
            track.events = []
            grid.sel = []
        elif name == "copy_track":
            self.push_undo()
            for other in self.project.sections:
                o = other.track(track.role)
                if o is not None and o is not track:
                    for f in ("gain", "pan", "tune", "sync", "drive", "crush", "hp", "lp", "send"):
                        setattr(o, f, getattr(track, f))
            self.status(f"{track.role} settings copied to every section")
        grid.update()
        self._selection_changed()
        self.schedule_render()

    # ================================================================== samples
    def add_samples(self, paths: list[str] | None = None) -> None:
        if not paths:
            paths, _ = QFileDialog.getOpenFileNames(self, "Add your samples", str(Path.home()), AUDIO_FILTER)
        if not paths:
            return
        dlg = ImportDialog(list(paths), self)
        if dlg.exec() != ImportDialog.Accepted:
            return
        from ..cli import parse_note

        added, errors = [], []
        for path, cat, bars, root_text in dlg.result_rows():
            root = None
            if root_text:
                try:
                    root = parse_note(root_text)
                except Exception:
                    errors.append(f"{Path(path).name}: ignored root note {root_text!r}")
            try:
                added.append(self.lib.add_user_sample(path, cat, bars, root))
            except Exception as e:
                errors.append(f"{Path(path).name}: {e}")
        self._after_import(added, errors)

    def add_pack(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Folder with samples (a downloaded pack)", str(Path.home()))
        if not d:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            added, problems = self.lib.add_pack(d)
        finally:
            QApplication.restoreOverrideCursor()
        self._after_import(added, problems)

    def _after_import(self, added: list, problems: list[str]) -> None:
        self.grid.forget_samples()
        self.headers.fill_samples()
        self.headers.build(self.section)
        lines = []
        for s in added:
            if s.category == "break":
                note = "" if s.confident else "   (estimated)"
                lines.append(f"{s.name}: break, {s.bars} bar{'s' if s.bars != 1 else ''} at {s.bpm:.0f} BPM{note}")
        by_cat: dict[str, int] = {}
        for s in added:
            by_cat[s.category] = by_cat.get(s.category, 0) + 1
        summary = ", ".join(f"{n} {c}" for c, n in sorted(by_cat.items())) or "nothing"
        text = f"Added {summary}."
        if lines:
            text += "\n\nBreaks are sliced by their bar count:\n" + "\n".join(lines[:25]) + ("\n…" if len(lines) > 25 else "")
            text += ("\n\nEstimated bar counts can be wrong; the usual miss is half or double tempo."
                     "\nSelect the break's track to see its slices. If they sit between the hits, re-add the file and set Bars.")
        if problems:
            text += "\n\nSkipped:\n" + "\n".join(problems[:15])
        if added or problems:
            QMessageBox.information(self, "Samples", text)
        if added:
            self.status(f"added {len(added)} sample{'s' if len(added) != 1 else ''}: pick them in the track menus (★ = yours)", 9000)

    def show_credits(self) -> None:
        f = kit_dir() / "CREDITS.md"
        dlg = QDialog(self)
        dlg.setWindowTitle("Onboard samples")
        dlg.resize(720, 520)
        v = QVBoxLayout(dlg)
        box = QPlainTextEdit(f.read_text() if f.exists() else "Credits file missing from this install.")
        box.setReadOnly(True)
        v.addWidget(box)
        dlg.exec()

    def open_sample_folder(self) -> None:
        user_dir().mkdir(parents=True, exist_ok=True)
        try:
            subprocess.Popen(["xdg-open", str(user_dir())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
        self.status(f"your samples live in {user_dir()} (one folder per category; press F5 after copying files in)", 12000)

    def rescan_samples(self) -> None:
        self.lib.rescan()
        self.cache.clear()
        self.grid.forget_samples()
        self.headers.fill_samples()
        self.headers.build(self.section)
        self.schedule_render()
        self.status(f"{len(self.lib.samples)} samples")

    def reset_kit(self) -> None:
        self.kit_overrides.clear()
        self.status("the next Generate uses the preset's own kit")

    # ================================================================== files
    def open_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open project", str(Path.home()), "Shatterbox project (*.json)")
        if path:
            self.open_path(path)

    def open_path(self, path: str) -> None:
        try:
            proj = Project.load(path)
        except Exception as e:
            QMessageBox.warning(self, "Cannot open", f"{path}\n\n{e}")
            return
        if not proj.sections:
            QMessageBox.warning(self, "Cannot open", "This project has no sections.")
            return
        missing = sorted({t.sample for s in proj.sections for t in s.tracks if t.events and self.lib.get(t.sample) is None})
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.path = Path(path)
        self.set_project(proj)
        self.dirty = False
        self._title()
        if missing:
            QMessageBox.information(self, "Missing samples", "These samples are not in your library, so their tracks are silent "
                                    "until you pick a replacement:\n\n" + "\n".join(missing))

    def save(self) -> bool:
        if self.path is None:
            return self.save_as()
        try:
            self.project.save(self.path)
        except OSError as e:
            QMessageBox.warning(self, "Cannot save", str(e))
            return False
        self.dirty = False
        self._title()
        self.status(f"saved {self.path}")
        return True

    def save_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(self, "Save project", str(Path.home() / f"{self.project.name}.json"),
                                              "Shatterbox project (*.json)")
        if not path:
            return False
        self.path = Path(path if path.endswith(".json") else path + ".json")
        self.project.name = self.path.stem
        return self.save()

    def _ask_audio_path(self, default_stem: str) -> Path | None:
        path, flt = QFileDialog.getSaveFileName(self, "Export audio", str(Path.home() / f"{default_stem}.wav"), EXPORT_FILTER)
        if not path:
            return None
        p = Path(path)
        if p.suffix.lower() not in (".wav", ".flac", ".ogg", ".mp3"):
            p = p.with_suffix("." + flt.split("*.")[-1].rstrip(")"))
        return p

    def _export(self, path: Path, sections: list[int] | None, wrap: bool) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            audio = R.render_project(self.project, self.lib, sections=sections, wrap=wrap, cache=self.cache)
            R.write_audio(path, audio)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Export failed", str(e))
            return
        QApplication.restoreOverrideCursor()
        self.status(f"wrote {path} ({len(audio) / SR:.1f}s)", 10000)

    def export_audio(self) -> None:
        p = self._ask_audio_path(self.project.name)
        if p:
            single = len(self.project.sections) == 1
            self._export(p, None, wrap=single)

    def export_section(self) -> None:
        p = self._ask_audio_path(f"{self.project.name}-{self.section.name.replace(' ', '_')}")
        if p:
            self._export(p, [self.sec_idx], wrap=True)

    def export_stems(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Folder for stems", str(Path.home()))
        if not d:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            paths = R.write_stems(self.project, self.lib, Path(d) / f"{self.project.name}-stems",
                                  wrap=len(self.project.sections) == 1)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Export failed", str(e))
            return
        QApplication.restoreOverrideCursor()
        self.status(f"wrote {len(paths)} stems to {paths[0].parent}" if paths else "nothing to export", 10000)

    # ================================================================== render + playback
    def schedule_render(self) -> None:
        self.token += 1
        self.render_timer.start()

    def _start_render(self) -> None:
        mode = "song" if (self.play_mode == "song" or self.pending_play == "song") else "section"
        idx = self.song_start if mode == "song" else self.sec_idx
        idx = max(0, min(idx, len(self.project.sections) - 1))
        self.pool.start(_RenderJob(self.token, self.project.to_dict(), mode, idx, self.lib, self.cache, self.sig))

    def _render_done(self, token: int, audio, mode: str, secs: float, loud: float = float("-inf")) -> None:
        if token != self.token:
            return
        if audio is None:
            self.status("render failed: see the terminal for details")
            return
        if self.pending_play == mode:
            self.pending_play = None
            if not self.player.play(audio, loop=(mode == "section")):
                self._audio_problem()
                return
            self.backend_label.setText(f"audio out: {self.player.backend}")
        elif self.play_mode == mode and self.player.playing:
            self.player.swap(audio, 0 if self._restart_pos else None)
        self._restart_pos = False
        level = f" · {loud:.1f} LUFS" if loud > -100 else ""
        self.statusBar().showMessage(f"rendered in {secs * 1000:.0f} ms{level}", 4000)

    def _audio_problem(self) -> None:
        self.play_mode = None
        self.status(self.player.error or "audio output failed", 15000)
        if not self._warned_audio:
            self._warned_audio = True
            QMessageBox.warning(self, "No audio output", (self.player.error or "Audio output failed.") +
                                "\n\nExporting to a file still works.")

    def toggle_play(self) -> None:
        if self.player.playing or self.pending_play:
            self.stop_play()
        else:
            self.play_section()

    def play_section(self) -> None:
        self.audition_player.stop()
        self.player.stop()
        self.play_mode = self.pending_play = "section"
        self.token += 1
        self.render_timer.stop()
        self._start_render()

    def play_song(self) -> None:
        self.audition_player.stop()
        self.player.stop()
        self.play_mode = self.pending_play = "song"
        self.song_start = self.sec_idx
        self.token += 1
        self.render_timer.stop()
        self._start_render()

    def stop_play(self) -> None:
        self.player.stop()
        self.play_mode = self.pending_play = None
        self.grid.set_playhead(-1)
        self.arranger.set_playhead(-1)

    def _tick(self) -> None:
        if not self.play_mode or self.pending_play:
            return
        if not self.player.playing:
            err = self.player.error
            self.stop_play()
            if err:
                self.status(err, 10000)
            return
        p = self.project
        step_frames = p.step_seconds * SR
        S = p.steps_per_bar
        offs = R.section_offsets(p)
        pos = self.player.position()
        if self.play_mode == "section":
            idx = self.sec_idx
            local = pos
        else:
            g = offs[min(self.song_start, len(offs) - 2)] + pos
            idx = max(0, min(len(p.sections) - 1, sum(1 for o in offs[1:-1] if o <= g)))
            local = g - offs[idx]
            if idx != self.sec_idx:
                self.sec_idx = idx
                self.refresh(fit=True)
        step = local / step_frames
        self.grid.set_playhead(step)
        self.arranger.set_playhead((offs[idx] / step_frames + step) / S)
        x = int(step * self.grid.cw)
        bar = self.scroll.horizontalScrollBar()
        view = self.scroll.viewport().width()
        if x < bar.value() or x > bar.value() + view - 20:
            bar.setValue(max(0, x - 40))

    # ================================================================== window events
    def dragEnterEvent(self, ev) -> None:
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev) -> None:
        files = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
        projects = [f for f in files if f.lower().endswith(".json")]
        audio = [f for f in files if Path(f).suffix.lower() in AUDIO_EXT]
        if projects:
            self.open_path(projects[0])
        elif audio:
            self.add_samples(audio)

    def closeEvent(self, ev) -> None:
        if self.dirty and self.undo_stack:
            r = QMessageBox.question(self, "Shatterbox", "Save this project before closing?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if r == QMessageBox.Cancel or (r == QMessageBox.Save and not self.save()):
                ev.ignore()
                return
        self.settings.setValue("geometry", self.saveGeometry())
        self.player.stop()
        self.audition_player.stop()
        self.pool.waitForDone(2000)
        ev.accept()

    def show_help(self) -> None:
        QMessageBox.information(self, "Keys and mouse", (
            "GRID\n"
            "  click empty cell        add a step (keep dragging to lengthen it)\n"
            "  click / ctrl-click      select / add to selection\n"
            "  shift-drag              select an area\n"
            "  drag, drag right edge   move, resize\n"
            "  right-click             delete\n"
            "  ctrl+wheel              zoom\n\n"
            "SELECTED STEPS\n"
            "  R                       re-roll\n"
            "  Up / Down               next / previous slice (breaks), pitch (others)\n"
            "  Shift+Up / Down         pitch (breaks), octave (others)\n"
            "  Left / Right            move      Shift: shorter / longer\n"
            "  1-9                     retrigger count\n"
            "  V                       reverse\n"
            "  Delete                  remove\n"
            "  Ctrl+A                  select the whole track\n\n"
            "TRANSPORT\n"
            "  Space                   loop the section / stop\n"
            "  Shift+Space             play the song from this section\n\n"
            "Double-click a section in the arranger to rename it.\n"
            "Drop audio files on the window to add them to your samples."))
