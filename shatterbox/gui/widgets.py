"""Custom widgets: pattern grid, track headers, arranger strip, side panels."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider, QSpinBox,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..model import KNOB_INFO, ROLES, SECTION_COLORS, Event, Project, Section
from ..presets import BASS_STYLES, KICK_STYLES, LEAD_STYLES, PERC_STYLES, PRESETS, SCALES
from ..samples import CATEGORIES, Library, guess_category
from . import ACCENT, BG, DIM, TEXT

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def heading(text: str) -> QLabel:
    lab = QLabel(text.upper())
    lab.setObjectName("h")
    return lab


# ====================================================================== grid
KIND_COLORS = {"k": "#ff4d5e", "s": "#ffd23b", "g": "#9be04a", "h": "#3bc8ff", "q": "#6b7388"}
KIND_NAMES = {"k": "kick", "s": "snare", "g": "ghost", "h": "hat", "q": "tail"}


class GridView(QWidget):
    """The editable step grid for one section. One row per track, one column per 16th.

    Break rows are coloured by what each step plays (kick, snare, ghost, hat).
    Bass, lead and pad rows are small piano rolls: higher notes sit higher.
    """

    aboutToEdit = Signal()
    edited = Signal()
    selectionChanged = Signal()
    trackSelected = Signal(int)
    rerollRequested = Signal()
    stepClicked = Signal(int, object)      # track index, event: for auditioning

    RULER = 22
    ROW = 40
    NOTE_H = 7.0

    def __init__(self, lib: Library):
        super().__init__()
        self.lib = lib
        self.project: Project | None = None
        self.section: Section | None = None
        self.cw = 18.0
        self.sel: list[tuple[int, Event]] = []
        self.cur = 0
        self.cursor_step = 0
        self.playhead = -1.0
        self._drag: dict | None = None
        self._band: QRectF | None = None
        self._kinds: dict[str, str] = {}
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    # -- data ---------------------------------------------------------------
    def set_section(self, project: Project, section: Section, keep_selection: bool = False) -> None:
        self.project, self.section = project, section
        if not keep_selection:
            self.sel = []
        else:
            live = {id(e) for t in section.tracks for e in t.events}
            self.sel = [(ti, e) for ti, e in self.sel if id(e) in live]
        self.cur = min(self.cur, max(0, len(section.tracks) - 1))
        self._resize()
        self.update()
        self.selectionChanged.emit()

    @property
    def total(self) -> int:
        return self.section.bars * self.project.steps_per_bar if self.section else 0

    def _resize(self) -> None:
        n = len(self.section.tracks) if self.section else 0
        self.setFixedSize(int(self.total * self.cw) + 2, self.RULER + n * self.ROW + 2)

    def fit(self, width: int, height: int = 0) -> None:
        """Size the cells to the space available: all steps across, all tracks down."""
        if self.total:
            self.cw = float(min(30.0, max(9.0, (width - 4) / self.total)))
            n = len(self.section.tracks)
            if height > 0 and n:
                self.ROW = int(min(64, max(34, (height - self.RULER - 14) // n)))
            self._resize()
            self.update()

    def zoom(self, factor: float) -> None:
        self.cw = float(min(48.0, max(5.0, self.cw * factor)))
        self._resize()
        self.update()

    def set_playhead(self, step: float) -> None:
        if step != self.playhead:
            old = self.playhead
            self.playhead = step
            for s in (old, step):
                if s >= 0:
                    self.update(int(s * self.cw) - 3, 0, 7, self.height())

    def kinds(self, sample_id: str) -> str:
        """Hit kind per slice for a break sample ('' if it is not a break)."""
        if sample_id not in self._kinds:
            smp = self.lib.get(sample_id)
            self._kinds[sample_id] = smp.slices()[1] if smp is not None and smp.category == "break" else ""
        return self._kinds[sample_id]

    def slice_count(self, sample_id: str) -> int:
        return len(self.kinds(sample_id)) or 32

    def forget_samples(self) -> None:
        self._kinds.clear()

    # -- geometry -----------------------------------------------------------
    def _note_range(self, t) -> tuple[float, float]:
        ps = [e.pitch for e in t.events] or [0.0]
        lo, hi = min(ps), max(ps)
        if hi - lo < 11:
            mid = (lo + hi) / 2
            lo, hi = mid - 5.5, mid + 5.5
        return lo - 1, hi + 1

    def _rect(self, ti: int, t, e: Event, rng: tuple[float, float] | None = None) -> QRectF:
        y = self.RULER + ti * self.ROW
        x = e.step * self.cw + 1
        w = max(3.0, e.length * self.cw - 2)
        if t.kind != "note":
            return QRectF(x, y + 3, w, self.ROW - 6)
        lo, hi = rng or self._note_range(t)
        frac = (hi - e.pitch) / max(1e-6, hi - lo)
        return QRectF(x, y + 2 + frac * (self.ROW - 4 - self.NOTE_H), w, self.NOTE_H)

    def _pitch_at(self, t, y: float, ti: int) -> float:
        """Pitch for a click at height y in a note row, snapped to the project's scale."""
        from ..presets import SCALES

        lo, hi = self._note_range(t)
        top = self.RULER + ti * self.ROW + 2
        frac = (y - top - self.NOTE_H / 2) / max(1.0, self.ROW - 4 - self.NOTE_H)
        raw = hi - min(1.0, max(0.0, frac)) * (hi - lo)
        key = int(self.project.styles.get("key", 0))
        scale = SCALES.get(self.project.styles.get("scale", "minor"), SCALES["minor"])
        cands = [key + 12 * o + s for o in range(-4, 5) for s in scale]
        return float(min(cands, key=lambda p: abs(p - raw)))

    # -- painting -----------------------------------------------------------
    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(BG))
        if not self.section:
            return
        clip = ev.rect()
        S = self.project.steps_per_bar
        cw, total = self.cw, self.total
        rows = len(self.section.tracks)
        h = self.RULER + rows * self.ROW
        s0 = max(0, int(clip.left() / cw) - 1)
        s1 = min(total, int(clip.right() / cw) + 2)
        any_solo = any(t.solo for t in self.section.tracks)
        for r, t in enumerate(self.section.tracks):
            y = self.RULER + r * self.ROW
            base = QColor("#12121a" if r % 2 else "#0f0f16")
            if r == self.cur:
                base = QColor("#191925")
            p.fillRect(QRectF(s0 * cw, y, (s1 - s0) * cw, self.ROW), base)
        f = QFont(self.font())
        f.setPointSizeF(7.5)
        p.setFont(f)
        for s in range(s0, s1 + 1):
            x = int(s * cw)
            if s % S == 0:
                p.setPen(QPen(QColor("#4a4a60"), 1))
                p.drawLine(x, 0, x, h)
                if s < total:
                    p.setPen(QColor(DIM))
                    p.drawText(x + 4, 15, str(s // S + 1))
            elif s % 4 == 0:
                p.setPen(QPen(QColor("#2a2a3a"), 1))
                p.drawLine(x, self.RULER - 5, x, h)
            elif cw >= 8:
                p.setPen(QPen(QColor("#1a1a25"), 1))
                p.drawLine(x, self.RULER, x, h)
        selected = {id(e) for _, e in self.sel}
        dark = QColor(0, 0, 0, 150)
        for r, t in enumerate(self.section.tracks):
            kind = t.kind
            col = QColor(ROLES.get(t.role, ("", (), "#aaaaaa"))[2])
            dim = t.mute or (any_solo and not t.solo)
            kinds = self.kinds(t.sample) if kind == "break" else ""
            nsl = len(kinds) or 1
            rng = self._note_range(t) if kind == "note" else None
            for e in t.events:
                if e.end < s0 or e.step > s1:
                    continue
                rect = self._rect(r, t, e, rng)
                c = QColor(KIND_COLORS[kinds[e.slice % nsl]]) if kinds else QColor(col)
                c.setAlphaF(0.25 if dim else min(1.0, 0.45 + 0.55 * min(e.gain, 1.0)))
                p.setPen(Qt.NoPen)
                p.setBrush(c)
                p.drawRoundedRect(rect, 2, 2)
                if e.retrig > 1:
                    p.setPen(QPen(dark, 1))
                    for k in range(1, e.retrig):
                        x = rect.left() + rect.width() * k / e.retrig
                        p.drawLine(QPointF(x, rect.top() + 1), QPointF(x, rect.bottom() - 1))
                    if e.ramp and kind != "note":
                        p.setPen(QPen(QColor(255, 255, 255, 220), 1.4))
                        a, b = (rect.bottom() - 3, rect.top() + 3) if e.ramp > 0 else (rect.top() + 3, rect.bottom() - 3)
                        p.drawLine(QPointF(rect.left() + 2, a), QPointF(rect.right() - 2, b))
                if e.reverse and kind != "note":
                    p.setPen(Qt.NoPen)
                    p.setBrush(dark)
                    m = rect.center().y()
                    x = rect.right() - 2
                    p.drawPolygon(QPolygonF([QPointF(x, m - 5), QPointF(x, m + 5), QPointF(x - 7, m)]))
                if rect.width() >= 15 and kind != "note":
                    label = ""
                    if kind == "break":
                        label = str(e.slice % nsl)
                        if e.pitch:
                            label += f"{e.pitch:+.0f}"
                    elif e.pitch:
                        label = f"{e.pitch:+.0f}"
                    if label:
                        p.setPen(QColor(0, 0, 0, 215))
                        p.drawText(rect.adjusted(3, 1, -1, 0), Qt.AlignLeft | Qt.AlignTop, label)
                if id(e) in selected:
                    p.setBrush(Qt.NoBrush)
                    p.setPen(QPen(QColor("#ffffff"), 2))
                    p.drawRoundedRect(rect.adjusted(-0.5, -0.5, 0.5, 0.5), 2, 2)
                    if kind == "note" and rect.width() >= 15:
                        p.setPen(QColor(TEXT))
                        p.drawText(QPointF(rect.right() + 4, rect.bottom()), NOTE_NAMES[int(round(e.pitch)) % 12])
        p.setPen(QPen(QColor("#4a4a60"), 1))
        p.drawLine(0, self.RULER, int(total * cw), self.RULER)
        if self._band is not None:
            p.setPen(QPen(QColor(ACCENT), 1, Qt.DashLine))
            p.setBrush(QColor(184, 255, 59, 30))
            p.drawRect(self._band)
        if self.playhead >= 0:
            x = int(self.playhead * cw)
            p.setPen(QPen(QColor(ACCENT), 2))
            p.drawLine(x, 0, x, h)

    # -- hit testing --------------------------------------------------------
    def _hit(self, pos) -> tuple[int, int, Event | None, bool]:
        ti = int((pos.y() - self.RULER) // self.ROW)
        step = int(pos.x() // self.cw)
        if not self.section or ti < 0 or ti >= len(self.section.tracks) or pos.y() < self.RULER:
            return -1, step, None, False
        t = self.section.tracks[ti]
        rng = self._note_range(t) if t.kind == "note" else None
        best, best_d = None, 1e9
        for e in t.events:
            if not (e.step <= step < e.end):
                continue
            if rng is not None:
                r = self._rect(ti, t, e, rng)
                d = abs(pos.y() - r.center().y())
                if d > self.NOTE_H / 2 + 2.5:
                    continue
            else:
                d = -e.step
            if d < best_d:
                best, best_d = e, d
        edge = best is not None and pos.x() >= best.end * self.cw - max(4.0, min(7.0, self.cw * 0.35)) and best.length * self.cw > 9
        return ti, step, best, edge

    def _default_event(self, ti: int, step: int, y: float) -> Event:
        t = self.section.tracks[ti]
        if t.kind == "break":
            smp = self.lib.get(t.sample)
            n = self.slice_count(t.sample)
            bars = smp.bars if smp is not None else 2
            S = self.project.steps_per_bar
            return Event(step, 1, (((step // S) % bars) * 16 + step % S) % n)
        if t.kind == "note":
            return Event(step, 2, 0, self._pitch_at(t, y, ti))
        return Event(step, 1)

    # -- mouse --------------------------------------------------------------
    def mousePressEvent(self, ev) -> None:
        if not self.section:
            return
        self.setFocus()
        pos = ev.position()
        ti, step, e, edge = self._hit(pos)
        if ti < 0:
            return
        step = max(0, min(step, self.total - 1))
        self.cursor_step = step
        if ti != self.cur:
            self.cur = ti
            self.trackSelected.emit(ti)
        mods = ev.modifiers()
        if ev.button() == Qt.RightButton:
            if e is not None:
                self.aboutToEdit.emit()
                tr = self.section.tracks[ti]
                tr.events = [x for x in tr.events if x is not e]
                self.sel = [(a, b) for a, b in self.sel if b is not e]
                self.edited.emit()
                self.selectionChanged.emit()
            self.update()
            return
        if ev.button() != Qt.LeftButton:
            return
        if e is not None:
            if mods & (Qt.ControlModifier | Qt.ShiftModifier):
                if any(b is e for _, b in self.sel):
                    self.sel = [(a, b) for a, b in self.sel if b is not e]
                else:
                    self.sel.append((ti, e))
            elif not any(b is e for _, b in self.sel):
                self.sel = [(ti, e)]
            self._drag = {"mode": "resize" if edge else "move", "step": step, "event": e, "dirty": False,
                          "orig": {id(b): (b.step, b.length) for _, b in self.sel}}
            self.stepClicked.emit(ti, e)
        elif mods & Qt.ShiftModifier:
            self._drag = {"mode": "band", "origin": pos, "dirty": False}
        else:
            self.aboutToEdit.emit()
            new = self._default_event(ti, step, pos.y())
            t = self.section.tracks[ti]
            t.events.append(new)
            t.sort()
            self.sel = [(ti, new)]
            self._drag = {"mode": "resize", "step": step, "event": new, "dirty": True, "created": True,
                          "orig": {id(new): (new.step, new.length)}}
            self.edited.emit()
            self.stepClicked.emit(ti, new)
        self.selectionChanged.emit()
        self.update()

    def mouseMoveEvent(self, ev) -> None:
        pos = ev.position()
        d = self._drag
        if d is None:
            ti, _, e, edge = self._hit(pos)
            self.setCursor(Qt.SizeHorCursor if edge else (Qt.PointingHandCursor if e else Qt.ArrowCursor))
            tip = ""
            if e is not None:
                t = self.section.tracks[ti]
                kinds = self.kinds(t.sample) if t.kind == "break" else ""
                if kinds:
                    tip = f"slice {e.slice % len(kinds)} ({KIND_NAMES[kinds[e.slice % len(kinds)]]})"
                elif t.kind == "note":
                    tip = NOTE_NAMES[int(round(e.pitch)) % 12]
                if e.retrig > 1:
                    tip += f"  ×{e.retrig}"
                if e.reverse:
                    tip += "  reversed"
            self.setToolTip(tip)
            return
        if d["mode"] == "band":
            self._band = QRectF(d["origin"], pos).normalized()
            self.update()
            return
        step = max(0, min(int(pos.x() // self.cw), self.total - 1))
        if d["mode"] == "move":
            delta = step - d["step"]
            lo = min(o[0] for o in d["orig"].values())
            hi = max(o[0] for o in d["orig"].values())
            delta = max(-lo, min(delta, self.total - 1 - hi))
            if any(b.step != d["orig"][id(b)][0] + delta for _, b in self.sel if id(b) in d["orig"]):
                if not d["dirty"]:
                    self.aboutToEdit.emit()
                    d["dirty"] = True
                for _, b in self.sel:
                    if id(b) in d["orig"]:
                        b.step = d["orig"][id(b)][0] + delta
                self.update()
        else:
            e = d["event"]
            new_len = max(1, min(step - e.step + 1, self.total - e.step))
            if new_len != e.length:
                if not d["dirty"]:
                    self.aboutToEdit.emit()
                    d["dirty"] = True
                e.length = new_len
                self.update()

    def mouseReleaseEvent(self, ev) -> None:
        d, self._drag = self._drag, None
        if d is None:
            return
        if d["mode"] == "band":
            band, self._band = self._band, None
            if band is not None:
                picked = []
                for ti, t in enumerate(self.section.tracks):
                    rng = self._note_range(t) if t.kind == "note" else None
                    for e in t.events:
                        if self._rect(ti, t, e, rng).intersects(band):
                            picked.append((ti, e))
                self.sel = picked
                self.selectionChanged.emit()
            self.update()
            return
        if d["dirty"]:
            for t in self.section.tracks:
                t.sort()
            self.edited.emit()
            self.selectionChanged.emit()

    def wheelEvent(self, ev) -> None:
        if ev.modifiers() & Qt.ControlModifier:
            self.zoom(1.15 if ev.angleDelta().y() > 0 else 1 / 1.15)
            ev.accept()
        else:
            ev.ignore()

    # -- keyboard -----------------------------------------------------------
    def keyPressEvent(self, ev) -> None:
        if not self.section:
            return
        key, mods = ev.key(), ev.modifiers()
        shift = bool(mods & Qt.ShiftModifier)
        if key == Qt.Key_A and mods & Qt.ControlModifier:
            if 0 <= self.cur < len(self.section.tracks):
                self.sel = [(self.cur, e) for e in self.section.tracks[self.cur].events]
                self.selectionChanged.emit()
                self.update()
            return
        if key == Qt.Key_Escape:
            self.sel = []
            self.selectionChanged.emit()
            self.update()
            return
        if not self.sel:
            super().keyPressEvent(ev)
            return
        if key == Qt.Key_R and not mods:
            self.rerollRequested.emit()
            return

        def each(fn):
            self.aboutToEdit.emit()
            for ti, e in self.sel:
                fn(self.section.tracks[ti], e)
            for t in self.section.tracks:
                t.sort()
            self.edited.emit()
            self.selectionChanged.emit()
            self.update()
            if len(self.sel) == 1:
                self.stepClicked.emit(*self.sel[0])

        if key in (Qt.Key_Delete, Qt.Key_Backspace):
            self.aboutToEdit.emit()
            for ti, e in self.sel:
                tr = self.section.tracks[ti]
                tr.events = [x for x in tr.events if x is not e]
            self.sel = []
            self.edited.emit()
            self.selectionChanged.emit()
            self.update()
        elif key in (Qt.Key_Left, Qt.Key_Right):
            d = -1 if key == Qt.Key_Left else 1
            if shift:
                each(lambda t, e: setattr(e, "length", max(1, min(e.length + d, self.total - e.step))))
            elif all(0 <= e.step + d < self.total for _, e in self.sel):
                each(lambda t, e: setattr(e, "step", e.step + d))
        elif key in (Qt.Key_Up, Qt.Key_Down):
            d = 1 if key == Qt.Key_Up else -1

            def bump(t, e):
                if t.kind == "break" and not shift:
                    e.slice = (e.slice + d) % self.slice_count(t.sample)
                else:
                    e.pitch = max(-36.0, min(36.0, e.pitch + d * (12 if shift and t.kind != "break" else 1)))
            each(bump)
        elif Qt.Key_1 <= key <= Qt.Key_9 and not mods:
            n = key - Qt.Key_0
            each(lambda t, e: setattr(e, "retrig", n))
        elif key == Qt.Key_V and not mods:
            each(lambda t, e: setattr(e, "reverse", not e.reverse))
        else:
            super().keyPressEvent(ev)


# ====================================================================== break view
class BreakView(QWidget):
    """The loaded break as a waveform, cut into its slices and coloured by hit type.

    Click a slice to hear it. With steps selected on that break's track, the
    click also assigns the slice to them.
    """

    sliceClicked = Signal(int)

    def __init__(self, lib: Library):
        super().__init__()
        self.lib = lib
        self.sample_id = ""
        self.used: set[int] = set()        # slices the current section plays
        self.marked: set[int] = set()      # slices of the selected steps
        self.hover = -1
        self._peaks: tuple | None = None
        self.setFixedHeight(104)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def set_sample(self, sample_id: str, used: set[int], marked: set[int]) -> None:
        if sample_id != self.sample_id:
            self.sample_id = sample_id
            self._peaks = None
        self.used, self.marked = used, marked
        self.update()

    def _sample(self):
        s = self.lib.get(self.sample_id)
        return s if s is not None and s.category == "break" else None

    def _envelope(self, smp, width: int):
        key = (self.sample_id, width)
        if self._peaks is None or self._peaks[0] != key:
            import numpy as np

            mono = np.abs(smp.mono())
            n = len(mono)
            edges = np.linspace(0, n, width + 1).astype(int)
            pk = np.maximum.reduceat(mono, np.minimum(edges[:-1], n - 1))
            self._peaks = (key, pk / (float(pk.max()) + 1e-9))
        return self._peaks[1]

    def _slice_at(self, x: float) -> int:
        smp = self._sample()
        if smp is None or self.width() < 4:
            return -1
        starts, _ = smp.slices()
        pos = x / self.width() * starts[-1]
        import numpy as np

        return int(min(len(starts) - 2, max(0, np.searchsorted(starts, pos, side="right") - 1)))

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#0f0f16"))
        smp = self._sample()
        f = QFont(self.font())
        f.setPointSizeF(7.5)
        p.setFont(f)
        if smp is None:
            p.setPen(QColor(DIM))
            p.drawText(self.rect(), Qt.AlignCenter, "select a break track to see its slices")
            return
        starts, kinds = smp.slices()
        n = starts[-1]
        top, base = 16, h - 4
        env = self._envelope(smp, max(8, w))
        mid = (top + base) / 2
        half = (base - top) / 2
        for i, k in enumerate(kinds):
            x0, x1 = starts[i] / n * w, starts[i + 1] / n * w
            col = QColor(KIND_COLORS[k])
            if i in self.marked:
                p.fillRect(QRectF(x0, top, x1 - x0, base - top), QColor(255, 255, 255, 46))
            elif i == self.hover:
                p.fillRect(QRectF(x0, top, x1 - x0, base - top), QColor(255, 255, 255, 22))
            col.setAlphaF(1.0 if (i in self.used or not self.used) else 0.45)
            p.setPen(QPen(col, 1))
            for x in range(int(x0), max(int(x0) + 1, int(x1))):
                if 0 <= x < len(env):
                    a = env[x] * half
                    p.drawLine(QPointF(x + 0.5, mid - a), QPointF(x + 0.5, mid + a))
            p.setPen(QPen(QColor("#2a2a38" if i % 16 else "#6b6b80"), 1))
            p.drawLine(QPointF(x0, top if i % 4 else 2), QPointF(x0, base))
            if i % 4 == 0 and x1 - x0 > 4:
                p.setPen(QColor(DIM if i % 16 else TEXT))
                p.drawText(QPointF(x0 + 3, 11), str(i))
        x = w - 6
        for k in ("h", "g", "s", "k"):
            name = KIND_NAMES[k]
            tw = p.fontMetrics().horizontalAdvance(name)
            x -= tw
            p.setPen(QColor(KIND_COLORS[k]))
            p.drawText(QPointF(x, h - 7), name)
            x -= 10

    def mouseMoveEvent(self, ev) -> None:
        i = self._slice_at(ev.position().x())
        if i != self.hover:
            self.hover = i
            smp = self._sample()
            self.setToolTip(f"slice {i}: {KIND_NAMES[smp.slices()[1][i]]}" if smp is not None and i >= 0 else "")
            self.update()

    def leaveEvent(self, _ev) -> None:
        self.hover = -1
        self.update()

    def mousePressEvent(self, ev) -> None:
        i = self._slice_at(ev.position().x())
        if i >= 0:
            self.sliceClicked.emit(i)


# ====================================================================== track headers
class TrackHeaders(QWidget):
    sampleChanged = Signal(str, str)      # role, sample id
    flagToggled = Signal(int, str, bool)  # track index, "mute"/"solo", value
    trackSelected = Signal(int)

    def __init__(self, lib: Library):
        super().__init__()
        self.lib = lib
        self.setObjectName("panel")
        self.setFixedWidth(236)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, GridView.RULER, 0, 0)
        self.lay.setSpacing(0)
        self.rows: list[dict] = []
        self.cur = 0

    def build(self, section: Section) -> None:
        roles = [t.role for t in section.tracks]
        if roles != [r["role"] for r in self.rows]:
            while self.lay.count():
                item = self.lay.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            self.rows = []
            for ti, role in enumerate(roles):
                w = QWidget()
                w.setFixedHeight(GridView.ROW)
                h = QHBoxLayout(w)
                h.setContentsMargins(0, 2, 6, 2)
                h.setSpacing(4)
                strip = QLabel()
                strip.setFixedWidth(4)
                strip.setStyleSheet(f"background: {ROLES[role][2]};")
                name = QPushButton(role)
                name.setFlat(True)
                name.setFixedWidth(52)
                name.setCursor(Qt.PointingHandCursor)
                name.clicked.connect(lambda _=False, i=ti: self.trackSelected.emit(i))
                combo = QComboBox()
                combo.setMinimumWidth(60)
                combo.activated.connect(lambda _i, r=role, c=combo: self.sampleChanged.emit(r, c.currentData()))
                mute = QPushButton("M")
                solo = QPushButton("S")
                for b, flag in ((mute, "mute"), (solo, "solo")):
                    b.setObjectName("mini")
                    b.setProperty("role", flag)
                    b.setCheckable(True)
                    b.setToolTip(flag.capitalize())
                    b.setFocusPolicy(Qt.NoFocus)
                    b.toggled.connect(lambda v, i=ti, fl=flag: self.flagToggled.emit(i, fl, v))
                for x in (strip, name, combo, mute, solo):
                    h.addWidget(x, 1 if x is combo else 0)
                self.lay.addWidget(w)
                self.rows.append({"role": role, "w": w, "name": name, "combo": combo, "mute": mute, "solo": solo})
            self.lay.addStretch(1)
            self.fill_samples()
        for row, t in zip(self.rows, section.tracks):
            for key, val in (("mute", t.mute), ("solo", t.solo)):
                row[key].blockSignals(True)
                row[key].setChecked(val)
                row[key].blockSignals(False)
            c = row["combo"]
            i = c.findData(t.sample)
            c.blockSignals(True)
            if i < 0 and t.sample:
                c.addItem(f"(missing) {t.sample.split('/')[-1]}", t.sample)
                i = c.count() - 1
            c.setCurrentIndex(i)
            c.blockSignals(False)
        self.set_current(self.cur)

    def fill_samples(self) -> None:
        for row in self.rows:
            c = row["combo"]
            keep = c.currentData()
            c.blockSignals(True)
            c.clear()
            pool = self.lib.by_category(*ROLES[row["role"]][1])
            for s in sorted(pool, key=lambda s: (s.source != "user", s.category != ROLES[row["role"]][1][0], s.name)):
                c.addItem(("★ " if s.source == "user" else "") + s.name, s.id)
                tip = s.credit
                if s.category == "break":
                    tip = f"{s.meta.get('bars', '?')} bars at {s.meta.get('bpm', 0):.0f} BPM · {tip}" if s.source == "factory" else tip
                c.setItemData(c.count() - 1, tip, Qt.ToolTipRole)
            if keep:
                c.setCurrentIndex(c.findData(keep))
            c.blockSignals(False)

    def set_row_height(self, h: int) -> None:
        for row in self.rows:
            row["w"].setFixedHeight(h)

    def set_current(self, ti: int) -> None:
        self.cur = ti
        for i, row in enumerate(self.rows):
            row["name"].setStyleSheet(f"text-align: left; border: none; background: transparent; padding: 0 2px;"
                                      f"font-weight: {'bold' if i == ti else 'normal'}; color: {TEXT if i == ti else DIM};")


# ====================================================================== arranger
class Arranger(QWidget):
    selected = Signal(int)
    renameRequested = Signal(int)

    def __init__(self):
        super().__init__()
        self.project: Project | None = None
        self.cur = 0
        self.playhead = -1.0   # in bars
        self.setFixedHeight(46)
        self.setMouseTracking(True)

    def set_project(self, project: Project, cur: int) -> None:
        self.project, self.cur = project, cur
        self.update()

    def set_playhead(self, bars: float) -> None:
        if bars != self.playhead:
            self.playhead = bars
            self.update()

    def _rects(self) -> list[QRectF]:
        if not self.project or not self.project.sections:
            return []
        total = max(1, self.project.total_bars)
        w = self.width() - 2
        out, x = [], 1.0
        for s in self.project.sections:
            sw = w * s.bars / total
            out.append(QRectF(x, 3, sw, self.height() - 6))
            x += sw
        return out

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(BG))
        if not self.project:
            return
        f = QFont(self.font())
        for i, (s, r) in enumerate(zip(self.project.sections, self._rects())):
            c = QColor(SECTION_COLORS.get(s.kind, "#888888"))
            body = r.adjusted(1, 0, -1, 0)
            fill = QColor(c)
            fill.setAlphaF(0.9 if i == self.cur else 0.28)
            p.setPen(QPen(c, 1))
            p.setBrush(fill)
            p.drawRoundedRect(body, 3, 3)
            p.setPen(QColor("#0c0c11") if i == self.cur else QColor(TEXT))
            f.setBold(i == self.cur)
            p.setFont(f)
            text = f"{s.name}  {s.bars}" if body.width() > 70 else (s.name[:3] if body.width() > 26 else "")
            p.drawText(body.adjusted(5, 0, -3, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
        if self.playhead >= 0 and self.project.total_bars:
            x = 1 + (self.width() - 2) * self.playhead / self.project.total_bars
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.drawLine(QPointF(x, 0), QPointF(x, self.height()))

    def _index_at(self, x: float) -> int:
        for i, r in enumerate(self._rects()):
            if r.left() <= x < r.right():
                return i
        return -1

    def mousePressEvent(self, ev) -> None:
        i = self._index_at(ev.position().x())
        if i >= 0:
            self.selected.emit(i)

    def mouseDoubleClickEvent(self, ev) -> None:
        i = self._index_at(ev.position().x())
        if i >= 0:
            self.renameRequested.emit(i)


# ====================================================================== generator panel
class KnobRow(QWidget):
    changed = Signal(str, float)

    def __init__(self, name: str, label: str, tip: str):
        super().__init__()
        self.name = name
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        lab = QLabel(label)
        lab.setFixedWidth(58)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setPageStep(10)
        self.val = QLabel("0.50")
        self.val.setObjectName("dim")
        self.val.setFixedWidth(30)
        self.val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.setToolTip(tip)
        for w in (lab, self.slider, self.val):
            h.addWidget(w, 1 if w is self.slider else 0)
        self.slider.valueChanged.connect(self._on)

    def _on(self, v: int) -> None:
        self.val.setText(f"{v / 100:.2f}")
        self.changed.emit(self.name, v / 100)

    def set(self, v: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(v * 100)))
        self.slider.blockSignals(False)
        self.val.setText(f"{v:.2f}")

    def get(self) -> float:
        return self.slider.value() / 100


class GeneratorPanel(QWidget):
    generateLoop = Signal()
    generateSong = Signal()
    knobChanged = Signal(str, float)
    bpmChanged = Signal(float)
    loudnessChanged = Signal(float)
    presetPicked = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("panel")
        self.setFixedWidth(284)
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(5)
        logo = QLabel("SHATTERBOX")
        logo.setObjectName("logo")
        v.addWidget(logo)

        v.addWidget(heading("Style"))
        self.preset = QComboBox()
        for name in PRESETS:
            self.preset.addItem(name)
        v.addWidget(self.preset)
        self.about = QLabel()
        self.about.setObjectName("dim")
        self.about.setWordWrap(True)
        self.about.setMinimumHeight(30)
        v.addWidget(self.about)

        g = QGridLayout()
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(4)
        self.bpm = QDoubleSpinBox()
        self.bpm.setRange(60, 400)
        self.bpm.setDecimals(0)
        self.bpm.setSuffix(" bpm")
        self.sig = QComboBox()
        for n in (3, 4, 5, 6, 7):
            self.sig.addItem(f"{n}/4", n)
        self.sig.setToolTip("Beats per bar. Takes effect the next time you generate.")
        self.seed = QSpinBox()
        self.seed.setRange(1, 999999)
        self.lock = QCheckBox("lock")
        self.lock.setToolTip("Keep this seed. Unlocked, every Generate rolls a new one.")
        g.addWidget(QLabel("Tempo"), 0, 0)
        g.addWidget(self.bpm, 0, 1)
        g.addWidget(self.sig, 0, 2)
        self.loud = QDoubleSpinBox()
        self.loud.setRange(-24.0, -4.0)
        self.loud.setSingleStep(0.5)
        self.loud.setDecimals(1)
        self.loud.setSuffix(" LUFS")
        self.loud.setToolTip("How loud the master is made. Around -9 is loud and punchy; -14 is streaming level. Drive adds to it.")
        g.addWidget(QLabel("Seed"), 1, 0)
        g.addWidget(self.seed, 1, 1)
        g.addWidget(self.lock, 1, 2)
        g.addWidget(QLabel("Loud"), 2, 0)
        g.addWidget(self.loud, 2, 1, 1, 2)
        v.addLayout(g)

        v.addWidget(heading("Knobs"))
        self.knobs: dict[str, KnobRow] = {}
        for name, label, tip in KNOB_INFO:
            row = KnobRow(name, label, tip)
            row.changed.connect(self.knobChanged)
            self.knobs[name] = row
            v.addWidget(row)

        v.addWidget(heading("Playing styles"))
        g2 = QGridLayout()
        g2.setHorizontalSpacing(6)
        g2.setVerticalSpacing(4)
        self.bass = self._combo(BASS_STYLES, "reese: long held notes · sub: short notes · boom: sparse 808 · acid: busy 16ths")
        self.lead = self._combo(LEAD_STYLES, "stab / skank play chords · chip arpeggiates · bell / pluck play a melody · hoover holds")
        self.kick = self._combo(KICK_STYLES, "follow: doubles the break's kicks · sync: its own pattern · four: on every beat")
        self.perc = self._combo(PERC_STYLES, "glitch: scattered hits · hats: offbeat · ride: steady 8ths")
        self.scale = self._combo(list(SCALES), "Scale for bass, chords and melody")
        self.key = QComboBox()
        for i in range(12):
            self.key.addItem(NOTE_NAMES[i], i)
        rows = (("Bass", self.bass, "Lead", self.lead), ("Kick", self.kick, "Perc", self.perc), ("Scale", self.scale, "Key", self.key))
        for r, (lab, w, lab2, w2) in enumerate(rows):
            g2.addWidget(QLabel(lab), r, 0)
            g2.addWidget(w, r, 1)
            g2.addWidget(QLabel(lab2), r, 2)
            g2.addWidget(w2, r, 3)
        self.randkey = QCheckBox("pick the key from the seed")
        self.randkey.setChecked(True)
        g2.addWidget(self.randkey, 3, 0, 1, 4)
        g2.setColumnStretch(1, 1)
        g2.setColumnStretch(3, 1)
        v.addLayout(g2)

        v.addStretch(1)
        v.addWidget(heading("Generate"))
        row = QHBoxLayout()
        self.bars = QSpinBox()
        self.bars.setRange(1, 32)
        self.bars.setValue(4)
        self.bars.setSuffix(" bars")
        self.go_loop = QPushButton("Loop")
        self.go_loop.setObjectName("go")
        self.go_loop.setToolTip("Generate a loop (Ctrl+L)")
        row.addWidget(self.bars)
        row.addWidget(self.go_loop, 1)
        v.addLayout(row)
        row = QHBoxLayout()
        self.minutes = QDoubleSpinBox()
        self.minutes.setRange(0.25, 12)
        self.minutes.setSingleStep(0.25)
        self.minutes.setValue(1.5)
        self.minutes.setSuffix(" min")
        self.go_song = QPushButton("Song")
        self.go_song.setObjectName("hot")
        self.go_song.setToolTip("Generate a full arrangement (Ctrl+G)")
        row.addWidget(self.minutes)
        row.addWidget(self.go_song, 1)
        v.addLayout(row)

        self.preset.currentTextChanged.connect(self._load_preset)
        self.go_loop.clicked.connect(self.generateLoop)
        self.go_song.clicked.connect(self.generateSong)
        self.bpm.valueChanged.connect(self.bpmChanged)
        self.loud.valueChanged.connect(self.loudnessChanged)
        self.key.activated.connect(lambda _i: self.randkey.setChecked(False))
        self._load_preset(self.preset.currentText())

    @staticmethod
    def _combo(items: list[str], tip: str = "") -> QComboBox:
        c = QComboBox()
        for it in items:
            c.addItem(it)
        c.setToolTip(tip)
        return c

    def _load_preset(self, name: str, announce: bool = True) -> None:
        p = PRESETS.get(name)
        if not p:
            return
        self.about.setText(p["about"])
        self.bpm.blockSignals(True)
        self.bpm.setValue(p["bpm"])
        self.bpm.blockSignals(False)
        self.sig.setCurrentIndex(self.sig.findData(p["beats"]))
        for k, row in self.knobs.items():
            row.set(p["knobs"][k])
        st = p["styles"]
        self.bass.setCurrentText(st["bass"])
        self.lead.setCurrentText(st["lead"])
        self.kick.setCurrentText(st["kick"])
        self.perc.setCurrentText(st.get("perc", "glitch"))
        self.scale.setCurrentText(st["scale"])
        self.loud.blockSignals(True)
        self.loud.setValue(p.get("loudness", -9.0))
        self.loud.blockSignals(False)
        if announce:
            self.presetPicked.emit(name)

    def values(self) -> dict:
        styles = {"bass": self.bass.currentText(), "lead": self.lead.currentText(), "kick": self.kick.currentText(),
                  "perc": self.perc.currentText(), "scale": self.scale.currentText()}
        if not self.randkey.isChecked():
            styles["key"] = self.key.currentData()
        return {"preset": self.preset.currentText(), "bpm": self.bpm.value(), "beats": self.sig.currentData(),
                "seed": self.seed.value(), "lock": self.lock.isChecked(),
                "knobs": {k: r.get() for k, r in self.knobs.items()}, "styles": styles,
                "bars": self.bars.value(), "minutes": self.minutes.value(), "loudness": self.loud.value()}

    def show_project(self, project: Project) -> None:
        """Mirror a loaded/generated project in the controls without triggering anything."""
        widgets = [self.preset, self.bpm, self.sig, self.seed, self.bass, self.lead, self.kick, self.perc, self.scale,
                   self.key, self.loud]
        for w in widgets:
            w.blockSignals(True)
        if project.preset in PRESETS:
            self.preset.setCurrentText(project.preset)
            self.about.setText(PRESETS[project.preset]["about"])
        self.bpm.setValue(project.bpm)
        self.sig.setCurrentIndex(max(0, self.sig.findData(project.beats)))
        self.seed.setValue(max(1, min(999999, project.seed)))
        st = project.styles
        self.loud.setValue(project.loudness)
        for w, k in ((self.bass, "bass"), (self.lead, "lead"), (self.kick, "kick"), (self.perc, "perc"), (self.scale, "scale")):
            if st.get(k):
                w.setCurrentText(st[k])
        self.key.setCurrentIndex(max(0, self.key.findData(int(st.get("key", 0)) % 12)))
        for k, row in self.knobs.items():
            row.set(float(project.knobs.get(k, 0.5)))
        for w in widgets:
            w.blockSignals(False)


# ====================================================================== inspector
class Inspector(QWidget):
    """Right-hand panel: the selected step(s) and the current track."""

    eventEdited = Signal(str, object)   # field, value
    trackEdited = Signal(str, object)
    action = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("panel")
        self.setFixedWidth(250)
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(5)
        self._mute = False

        v.addWidget(heading("Step"))
        self.step_info = QLabel("nothing selected")
        self.step_info.setObjectName("dim")
        v.addWidget(self.step_info)
        f = QFormLayout()
        f.setVerticalSpacing(4)
        self.e_slice = self._spin(0, 255, "Which 16th of the break this step plays (Up/Down)")
        self.e_pitch = self._dspin(-36, 36, 1, "Semitones (Shift+Up/Down on breaks, Up/Down elsewhere)")
        self.e_len = self._spin(1, 256, "Length in steps (Shift+Left/Right, or drag the right edge)")
        self.e_retrig = self._spin(1, 32, "Restarts inside the step: 1 = plain hit, 8 = drill (keys 1-9)")
        self.e_ramp = self._dspin(-12, 12, 0.5, "Semitones added on every retrigger: rising or falling rolls")
        self.e_gain = self._dspin(0, 1.5, 0.05, "Level of this step")
        self.e_rev = QCheckBox("reversed")
        self.e_rev.setToolTip("Play backwards (V)")
        for lab, w, field in (("Slice", self.e_slice, "slice"), ("Pitch", self.e_pitch, "pitch"), ("Length", self.e_len, "length"),
                              ("Retrig", self.e_retrig, "retrig"), ("Ramp", self.e_ramp, "ramp"), ("Gain", self.e_gain, "gain")):
            f.addRow(lab, w)
            w.valueChanged.connect(lambda val, fl=field: self._emit_event(fl, val))
        f.addRow("", self.e_rev)
        self.e_rev.toggled.connect(lambda val: self._emit_event("reverse", val))
        v.addLayout(f)
        row = QHBoxLayout()
        self.b_reroll = QPushButton("Re-roll step")
        self.b_reroll.setToolTip("New slice / roll / pitch for the selected steps (R)")
        self.b_del = QPushButton("Delete")
        row.addWidget(self.b_reroll, 1)
        row.addWidget(self.b_del)
        v.addLayout(row)
        self.b_reroll.clicked.connect(lambda: self.action.emit("reroll_steps"))
        self.b_del.clicked.connect(lambda: self.action.emit("delete_steps"))
        self.event_widgets = [self.e_slice, self.e_pitch, self.e_len, self.e_retrig, self.e_ramp, self.e_gain, self.e_rev,
                              self.b_reroll, self.b_del]

        self.track_head = heading("Track")
        v.addWidget(self.track_head)
        f = QFormLayout()
        f.setVerticalSpacing(4)
        self.t_gain = self._dspin(0, 2, 0.05, "Track level")
        self.t_pan = self._dspin(-1, 1, 0.1, "Left / right")
        self.t_tune = self._dspin(-24, 24, 1, "Semitones for the whole track")
        self.t_drive = self._dspin(0, 1, 0.05, "Distortion")
        self.t_crush = self._dspin(0, 1, 0.05, "Bit and sample-rate reduction")
        self.t_hp = self._dspin(0, 8000, 50, "Highpass in Hz, 0 = off")
        self.t_lp = self._dspin(0, 20000, 250, "Lowpass in Hz, 0 = off")
        self.t_hp_to = self._dspin(0, 8000, 50, "Sweep the highpass to this by the end of the section (0 = no sweep). The classic build-up.")
        self.t_lp_to = self._dspin(0, 20000, 250, "Sweep the lowpass to this by the end of the section (0 = no sweep)")
        for w in (self.t_hp, self.t_lp, self.t_hp_to, self.t_lp_to):
            w.setDecimals(0)
        self.t_send = self._dspin(0, 1, 0.05, "Reverb send")
        self.t_sync = QCheckBox("fit to tempo")
        self.t_sync.setToolTip("Repitch the break so each slice fills its step. Off: original pitch, slices cut short.")
        for lab, w, field in (("Gain", self.t_gain, "gain"), ("Pan", self.t_pan, "pan"), ("Tune", self.t_tune, "tune"),
                              ("Drive", self.t_drive, "drive"), ("Crush", self.t_crush, "crush"), ("Highpass", self.t_hp, "hp"),
                              ("  sweep to", self.t_hp_to, "hp_to"), ("Lowpass", self.t_lp, "lp"),
                              ("  sweep to", self.t_lp_to, "lp_to"), ("Reverb", self.t_send, "send")):
            f.addRow(lab, w)
            w.valueChanged.connect(lambda val, fl=field: self._emit_track(fl, val))
        f.addRow("", self.t_sync)
        self.t_sync.toggled.connect(lambda val: self._emit_track("sync", val))
        v.addLayout(f)
        for text, act, tip in (("Re-roll track", "reroll_track", "Regenerate this track across the section"),
                               ("Re-roll bar on this track", "reroll_bar", "Regenerate this track in the bar you last clicked"),
                               ("Re-roll bar on all tracks", "reroll_bar_all", "Regenerate every track in the bar you last clicked"),
                               ("Clear track", "clear_track", "Remove every step on this track"),
                               ("Settings → all sections", "copy_track", "Copy level, tune and effects of this track to every section")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, a=act: self.action.emit(a))
            v.addWidget(b)
        v.addStretch(1)
        hint = QLabel("click: add step\ndrag: move / resize\nright-click: delete\nshift-drag: select area\nF1: all keys")
        hint.setObjectName("dim")
        v.addWidget(hint)
        self.show_events([], None)

    def _spin(self, lo: int, hi: int, tip: str) -> QSpinBox:
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setToolTip(tip)
        return s

    def _dspin(self, lo: float, hi: float, step: float, tip: str) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setDecimals(2 if step < 1 else 1)
        s.setToolTip(tip)
        return s

    def _emit_event(self, field: str, val) -> None:
        if not self._mute:
            self.eventEdited.emit(field, val)

    def _emit_track(self, field: str, val) -> None:
        if not self._mute:
            self.trackEdited.emit(field, val)

    def show_events(self, sel: list, section: Section | None) -> None:
        self._mute = True
        on = bool(sel)
        for w in self.event_widgets:
            w.setEnabled(on)
        if on:
            ti, e = sel[0]
            t = section.tracks[ti]
            self.step_info.setText(f"{t.role} · step {e.step + 1}" + (f"  (+{len(sel) - 1} more)" if len(sel) > 1 else ""))
            self.e_slice.setEnabled(t.kind == "break")
            self.e_slice.setValue(e.slice)
            self.e_pitch.setValue(e.pitch)
            self.e_len.setValue(e.length)
            self.e_retrig.setValue(e.retrig)
            self.e_ramp.setValue(e.ramp)
            self.e_gain.setValue(e.gain)
            self.e_rev.setChecked(e.reverse)
        else:
            self.step_info.setText("nothing selected")
        self._mute = False

    def show_track(self, t) -> None:
        self._mute = True
        self.track_head.setText(f"TRACK · {t.role.upper()}" if t else "TRACK")
        if t is not None:
            self.t_gain.setValue(t.gain)
            self.t_pan.setValue(t.pan)
            self.t_tune.setValue(t.tune)
            self.t_drive.setValue(t.drive)
            self.t_crush.setValue(t.crush)
            self.t_hp.setValue(t.hp)
            self.t_lp.setValue(t.lp)
            self.t_hp_to.setValue(t.hp_to)
            self.t_lp_to.setValue(t.lp_to)
            self.t_send.setValue(t.send)
            self.t_sync.setChecked(t.sync)
            self.t_sync.setVisible(t.kind == "break")
        self._mute = False


# ====================================================================== sample import
class ImportDialog(QDialog):
    """Pick a category (and bars / root note) for each file being added."""

    def __init__(self, paths: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add your samples")
        self.resize(640, 360)
        v = QVBoxLayout(self)
        info = QLabel("Category decides which tracks can use a sample. Breaks are sliced into 16ths: "
                      "set Bars if the guess is wrong. Root is the note a bass/stab/pad sample plays (e.g. C2), if you know it.")
        info.setWordWrap(True)
        info.setObjectName("dim")
        v.addWidget(info)
        self.table = QTableWidget(len(paths), 4)
        self.table.setHorizontalHeaderLabels(["File", "Category", "Bars", "Root"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setColumnWidth(0, 300)
        self.paths = paths
        self.rows = []
        for r, path in enumerate(paths):
            item = QTableWidgetItem(Path(path).name)
            item.setFlags(Qt.ItemIsEnabled)
            item.setToolTip(path)
            self.table.setItem(r, 0, item)
            cat = QComboBox()
            for c in CATEGORIES:
                cat.addItem(c)
            cat.setCurrentText(guess_category(Path(path)))
            bars = QSpinBox()
            bars.setRange(0, 64)
            bars.setSpecialValueText("auto")
            root = QLineEdit()
            root.setPlaceholderText("—")
            self.table.setCellWidget(r, 1, cat)
            self.table.setCellWidget(r, 2, bars)
            self.table.setCellWidget(r, 3, root)
            self.rows.append((cat, bars, root))
        v.addWidget(self.table)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Add")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def result_rows(self) -> list[tuple[str, str, int | None, str]]:
        return [(p, cat.currentText(), bars.value() or None, root.text().strip())
                for p, (cat, bars, root) in zip(self.paths, self.rows)]
