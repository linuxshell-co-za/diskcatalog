"""Dialogs for genres and TMDb movie matching."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QSpinBox, QSplitter, QVBoxLayout,
                               QWidget)

from . import db, media

ROLE = Qt.UserRole + 1


# ------------------------------------------------------------------ genres
class GenreDialog(QDialog):
    """Tick genres for one or more files. With several files selected, a
    partially-ticked genre means 'some have it' and is left as it is."""

    def __init__(self, parent, catalog: db.Catalog, rows: list):
        super().__init__(parent)
        self.catalog, self.rows = catalog, rows
        self.setWindowTitle("Genres")
        self.resize(380, 520)
        lay = QVBoxLayout(self)
        what = rows[0]["name"] if len(rows) == 1 else f"{len(rows)} selected items"
        lay.addWidget(QLabel(f"Genres for <b>{what}</b>:"))

        self.current = []
        for r in rows:
            m = catalog.media_for_file(r)
            self.current.append(set(catalog.effective_genres(m["id"])) if m else set())

        self.list = QListWidget()
        lay.addWidget(self.list)
        for g in catalog.all_genres():
            self._add_item(g)

        row = QHBoxLayout()
        self.new = QLineEdit(placeholderText="New genre, e.g. Kids or Afrikaans")
        self.new.returnPressed.connect(self.add_genre)
        add = QPushButton("Add")
        add.clicked.connect(self.add_genre)
        row.addWidget(self.new)
        row.addWidget(add)
        lay.addLayout(row)

        any_manual = any((m := catalog.media_for_file(r)) and m["manual_genres"] for r in rows)
        self.reset = QCheckBox("Go back to the genres looked up on TMDb")
        self.reset.setVisible(bool(any_manual))
        self.reset.toggled.connect(lambda on: self.list.setEnabled(not on))
        lay.addWidget(self.reset)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add_item(self, name: str, checked: bool | None = None):
        it = QListWidgetItem(name)
        it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
        if checked is None:
            have = sum(1 for s in self.current if name in s)
            state = (Qt.Checked if have == len(self.current) and have else
                     Qt.PartiallyChecked if have else Qt.Unchecked)
            if state == Qt.PartiallyChecked:
                it.setFlags(it.flags() | Qt.ItemIsAutoTristate)
        else:
            state = Qt.Checked if checked else Qt.Unchecked
        it.setCheckState(state)
        self.list.addItem(it)
        return it

    def add_genre(self):
        name = self.new.text().strip()
        if not name:
            return
        for i in range(self.list.count()):
            if self.list.item(i).text().lower() == name.lower():
                self.list.item(i).setCheckState(Qt.Checked)
                break
        else:
            self.list.scrollToItem(self._add_item(name, True))
        self.new.clear()

    def save(self):
        if self.reset.isChecked():
            for r in self.rows:
                self.catalog.reset_manual_genres(r)
            return self.accept()
        states = {self.list.item(i).text(): self.list.item(i).checkState()
                  for i in range(self.list.count())}
        for r, cur in zip(self.rows, self.current):
            new = {g for g, st in states.items()
                   if st == Qt.Checked or (st == Qt.PartiallyChecked and g in cur)}
            if new != cur:
                self.catalog.set_manual_genres(r, sorted(new))
        self.accept()


# ---------------------------------------------------------------- settings
class SettingsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(560, 220)
        self.cfg = media.load_config()
        lay = QVBoxLayout(self)
        info = QLabel(
            "Genres, ratings and plots for movies come from "
            "<a href='https://www.themoviedb.org'>The Movie Database (TMDb)</a>. "
            "It needs a free API key: create an account, then go to "
            "<a href='https://www.themoviedb.org/settings/api'>Settings → API</a>. "
            "Either the <i>API Key</i> or the <i>API Read Access Token</i> works.<br>"
            "Only movie titles and years are sent to TMDb.")
        info.setWordWrap(True)
        info.setOpenExternalLinks(True)
        lay.addWidget(info)
        form = QFormLayout()
        row = QHBoxLayout()
        self.key = QLineEdit(self.cfg.get("tmdb_api_key", ""))
        self.key.setEchoMode(QLineEdit.Password)
        show = QCheckBox("Show")
        show.toggled.connect(lambda on: self.key.setEchoMode(
            QLineEdit.Normal if on else QLineEdit.Password))
        row.addWidget(self.key)
        row.addWidget(show)
        form.addRow("TMDb API key:", row)
        self.lang = QComboBox(editable=True)
        self.lang.addItems(["en-US", "en-GB", "af-ZA", "de-DE", "fr-FR", "es-ES", "nl-NL",
                            "pt-PT", "it-IT"])
        self.lang.setCurrentText(self.cfg.get("tmdb_language", "en-US"))
        self.lang.setToolTip("Language for titles, genres and plots")
        form.addRow("Language:", self.lang)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        test = bb.addButton("Test key", QDialogButtonBox.ActionRole)
        test.clicked.connect(self.test)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def test(self):
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            n = len(media.TMDb(self.key.text(), self.lang.currentText()).genre_map())
            QMessageBox.information(self, "TMDb", f"The key works ({n} genres available).")
        except media.TMDbError as e:
            QMessageBox.warning(self, "TMDb", str(e))
        finally:
            QGuiApplication.restoreOverrideCursor()

    def save(self):
        self.cfg["tmdb_api_key"] = self.key.text().strip()
        self.cfg["tmdb_language"] = self.lang.currentText().strip() or "en-US"
        media.save_config(self.cfg)
        self.accept()


def tmdb_client(parent) -> media.TMDb | None:
    cfg = media.load_config()
    if not cfg.get("tmdb_api_key"):
        if QMessageBox.question(parent, "TMDb API key needed",
                                "Looking up movies needs a free TMDb API key. "
                                "Open Settings to add one?") == QMessageBox.Yes:
            if SettingsDialog(parent).exec():
                cfg = media.load_config()
        if not cfg.get("tmdb_api_key"):
            return None
    return media.TMDb(cfg["tmdb_api_key"], cfg.get("tmdb_language", "en-US"))


# ------------------------------------------------------------ lookup thread
class LookupThread(QThread):
    progress = Signal(int, int, str)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, db_path, client, volume_id=None, file_ids=None, redo=False):
        super().__init__()
        self.args = dict(volume_id=volume_id, file_ids=file_ids, redo=redo)
        self.db_path, self.client = db_path, client
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            stats = media.lookup(self.db_path, self.client,
                                 progress=lambda i, n, name: self.progress.emit(i, n, name),
                                 cancelled=lambda: self._cancel, **self.args)
            stats["cancelled"] = self._cancel
            self.done.emit(stats)
        except media.TMDbError as e:
            self.failed.emit(str(e))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}")


# ------------------------------------------------------------ match dialog
class MatchDialog(QDialog):
    """Pick the right TMDb movie for files. With several files (the review
    list), work through them one by one."""

    changed = Signal()

    def __init__(self, parent, catalog: db.Catalog, client: media.TMDb, rows: list,
                 title="Identify Movie"):
        super().__init__(parent)
        self.catalog, self.client = catalog, client
        self.setWindowTitle(title)
        self.resize(1000 if len(rows) > 1 else 720, 560)
        lay = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        lay.addWidget(split, 1)

        self.items = QListWidget()
        for r in rows:
            m = catalog.media_for_file(r)
            it = QListWidgetItem(r["name"])
            it.setData(ROLE, r)
            it.setToolTip("/" + catalog.entry_path(r))
            if m and m["lookup_status"] == "nomatch":
                it.setForeground(self.palette().placeholderText())
            self.items.addItem(it)
        self.items.currentItemChanged.connect(self._load_item)
        split.addWidget(self.items)
        self.items.setVisible(len(rows) > 1)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.file_label = QLabel()
        self.file_label.setWordWrap(True)
        self.file_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        rl.addWidget(self.file_label)
        srow = QHBoxLayout()
        self.query = QLineEdit(placeholderText="Movie title")
        self.query.returnPressed.connect(self.search)
        self.year = QSpinBox()
        self.year.setRange(0, 2100)
        self.year.setSpecialValueText("any year")
        self.year.setToolTip("Year (0 = any)")
        btn = QPushButton("Search TMDb")
        btn.clicked.connect(self.search)
        srow.addWidget(self.query, 1)
        srow.addWidget(self.year)
        srow.addWidget(btn)
        rl.addLayout(srow)
        self.results = QListWidget()
        self.results.currentItemChanged.connect(self._show_result)
        self.results.itemDoubleClicked.connect(lambda _: self.use())
        rl.addWidget(self.results, 1)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.detail.setMinimumHeight(110)
        self.detail.setOpenExternalLinks(True)
        rl.addWidget(self.detail)
        split.addWidget(right)
        split.setSizes([330, 670])

        bb = QDialogButtonBox(QDialogButtonBox.Close)
        self.b_use = bb.addButton("Use this match", QDialogButtonBox.AcceptRole)
        self.b_skip = bb.addButton("Not a movie", QDialogButtonBox.ActionRole)
        self.b_skip.setToolTip("Stop trying to identify this file")
        self.b_use.clicked.connect(self.use)
        self.b_skip.clicked.connect(self.skip)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        if rows:
            self.items.setCurrentRow(0)

    # current file
    def _row(self):
        it = self.items.currentItem()
        return it.data(ROLE) if it else None

    def _load_item(self, cur, _prev=None):
        if cur is None:
            return
        r = cur.data(ROLE)
        self.file_label.setText(f"<b>{r['name']}</b><br><span style='color:gray'>/"
                                f"{self.catalog.entry_path(r)}</span>")
        title, year = media.guess_query(self.catalog, r)
        self.query.setText(title)
        self.year.setValue(year or 0)
        m = self.catalog.media_for_file(r)
        if m and m["candidates"]:
            self._fill(json.loads(m["candidates"]))
        else:
            self.results.clear()
            self.detail.clear()
            if m is None or m["lookup_status"] in (None, "error", "matched"):
                self.search()

    def search(self):
        q = self.query.text().strip()
        if not q:
            return
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            cands = self.client.search(q, self.year.value() or None)
            _, ranked = media.choose(cands, q, self.year.value() or None)
            self._fill(ranked)
            if not ranked:
                self.detail.setText("No movies found. Try a shorter title or 'any year'.")
        except media.TMDbError as e:
            QMessageBox.warning(self, "TMDb", str(e))
        finally:
            QGuiApplication.restoreOverrideCursor()

    def _fill(self, cands):
        self.results.clear()
        try:
            gmap = self.client.genre_map()
        except media.TMDbError:
            gmap = {}
        for c in cands:
            y = (c.get("release_date") or "")[:4] or "?"
            genres = ", ".join(gmap.get(g, "") for g in c.get("genre_ids") or [] if gmap.get(g))
            text = f"{c.get('title')} ({y})"
            if c.get("original_title") and c["original_title"] != c.get("title"):
                text += f" — {c['original_title']}"
            if genres:
                text += f"   ·   {genres}"
            it = QListWidgetItem(text)
            it.setData(ROLE, c)
            self.results.addItem(it)
        if self.results.count():
            self.results.setCurrentRow(0)

    def _show_result(self, cur, _prev=None):
        if cur is None:
            self.detail.clear()
            return
        c = cur.data(ROLE)
        rating = f"★ {c['vote_average']:.1f}   " if c.get("vote_average") else ""
        link = f"<a href='https://www.themoviedb.org/movie/{c['id']}'>view on TMDb</a>"
        self.detail.setText(f"{rating}{link}<br><br>{c.get('overview') or ''}")

    def use(self):
        r, it = self._row(), self.results.currentItem()
        if r is None or it is None:
            return
        con = self.catalog.con
        mid = media._ensure_media(con, r, self.catalog.entry_path(r))
        media.apply_match(con, mid, it.data(ROLE), self.client.genre_map())
        con.commit()
        self.changed.emit()
        self._next()

    def skip(self):
        r = self._row()
        if r is None:
            return
        con = self.catalog.con
        mid = media._ensure_media(con, r, self.catalog.entry_path(r))
        media.set_status(con, mid, "skipped")
        con.commit()
        self.changed.emit()
        self._next()

    def _next(self):
        row = self.items.currentRow()
        self.items.takeItem(row)
        if self.items.count() == 0:
            self.accept()
        else:
            self.items.setCurrentRow(min(row, self.items.count() - 1))


def open_tmdb_page(tmdb_id: int):
    QDesktopServices.openUrl(QUrl(f"https://www.themoviedb.org/movie/{tmdb_id}"))
