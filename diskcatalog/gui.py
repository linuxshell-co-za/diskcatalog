"""Qt 6 user interface. Qt follows the desktop's theme and icons on KDE, and
looks at home on GNOME, XFCE, Cinnamon, MATE and others too."""
from __future__ import annotations

import html as htmlmod
import os
import subprocess
import sys

from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QSettings, QSize, Qt,
                            QThread, QTimer, QUrl, Signal)
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                               QProgressDialog, QPushButton, QSplitter, QStyle, QTableView,
                               QToolBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from PySide6.QtCore import QMimeDatabase

from . import APP_NAME, __version__, db, media
from .media_ui import (GenreDialog, LookupThread, MatchDialog, SettingsDialog,
                       open_tmdb_page, tmdb_client)
from .scanner import ScanCancelled, find_existing, scan
from .util import fmt_time, human_size, parse_size
from .volumes import current_location, list_mounts, mount_for_path, mounted_uuids

ROLE = Qt.UserRole + 1


# --------------------------------------------------------------------- icons
class Icons:
    def __init__(self, style: QStyle):
        self.style = style
        self.mime = QMimeDatabase()
        self._cache: dict[str, QIcon] = {}
        self.folder = self.theme("folder", QStyle.SP_DirIcon)
        self.file = self.theme("text-x-generic", QStyle.SP_FileIcon)
        self.link = self.theme("emblem-symbolic-link", QStyle.SP_FileLinkIcon)
        self.drive = self.theme("drive-harddisk", QStyle.SP_DriveHDIcon)
        self.drive_removable = self.theme("drive-removable-media", QStyle.SP_DriveHDIcon)
        self.offline = self.theme("drive-harddisk", QStyle.SP_DriveNetIcon)

    def theme(self, name: str, fallback) -> QIcon:
        return QIcon.fromTheme(name, self.style.standardIcon(fallback))

    def for_row(self, row) -> QIcon:
        if row["kind"] == db.KIND_DIR:
            return self.folder
        if row["kind"] == db.KIND_LINK:
            return self.link
        ext = row["ext"] or ""
        if ext not in self._cache:
            mt = self.mime.mimeTypeForFile("x." + ext, QMimeDatabase.MatchExtension)
            icon = QIcon.fromTheme(mt.iconName())
            if icon.isNull():
                icon = QIcon.fromTheme(mt.genericIconName(), self.file)
            self._cache[ext] = icon
        return self._cache[ext]

    def type_name(self, row) -> str:
        if row["kind"] == db.KIND_DIR:
            return "Folder"
        if row["kind"] == db.KIND_LINK:
            return "Link"
        ext = row["ext"]
        if not ext:
            return "File"
        return self.mime.mimeTypeForFile("x." + ext, QMimeDatabase.MatchExtension).comment() \
            or ext.upper() + " file"


# ---------------------------------------------------------------- file table
class FileModel(QAbstractTableModel):
    BROWSE_COLS = ["Name", "Size", "Modified", "Type", "Genres"]
    SEARCH_COLS = ["Name", "Size", "Modified", "Type", "Genres", "Volume", "Folder"]

    def __init__(self, catalog: db.Catalog, icons: Icons):
        super().__init__()
        self.catalog = catalog
        self.icons = icons
        self.rows: list = []
        self.search_mode = False
        self.vol_names: dict[int, str] = {}

    @property
    def cols(self):
        return self.SEARCH_COLS if self.search_mode else self.BROWSE_COLS

    def set_rows(self, rows, search_mode: bool):
        self.beginResetModel()
        self.rows = list(rows)
        self.search_mode = search_mode
        self.vol_names = {v["id"]: v["name"] for v in self.catalog.volumes()}
        self.genres = self.catalog.genres_for_files(r["id"] for r in self.rows)
        self.endResetModel()

    def refresh_genres(self):
        self.genres = self.catalog.genres_for_files(r["id"] for r in self.rows)
        if self.rows:
            c = self.cols.index("Genres")
            self.dataChanged.emit(self.index(0, c), self.index(len(self.rows) - 1, c))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.cols)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.cols[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        col = self.cols[index.column()]
        if role == Qt.DisplayRole:
            if col == "Name":
                return r["name"]
            if col == "Size":
                return human_size(r["size"])
            if col == "Modified":
                return fmt_time(r["mtime"])
            if col == "Type":
                return self.icons.type_name(r)
            if col == "Volume":
                return self.vol_names.get(r["volume_id"], "?")
            if col == "Folder":
                return "/" + self.catalog.dir_path(r["parent_id"])
            if col == "Genres":
                return ", ".join(self.genres.get(r["id"], ()))
        elif role == Qt.DecorationRole and col == "Name":
            return self.icons.for_row(r)
        elif role == Qt.TextAlignmentRole and col == "Size":
            return int(Qt.AlignRight | Qt.AlignVCenter)
        elif role == Qt.ToolTipRole and col == "Genres":
            return ", ".join(self.genres.get(r["id"], ())) or None
        elif role == Qt.ToolTipRole and col in ("Name", "Folder"):
            return self.catalog.entry_path(r)
        elif role == ROLE:
            return r
        return None

    def sort(self, column, order=Qt.AscendingOrder):
        col = self.cols[column]
        keys = {
            "Name": lambda r: (r["kind"] != db.KIND_DIR, r["name"].lower()),
            "Size": lambda r: r["size"] or 0,
            "Modified": lambda r: r["mtime"] or 0,
            "Type": lambda r: (r["kind"] != db.KIND_DIR, r["ext"] or ""),
            "Volume": lambda r: self.vol_names.get(r["volume_id"], "").lower(),
            "Folder": lambda r: self.catalog.dir_path(r["parent_id"]).lower(),
            "Genres": lambda r: (not self.genres.get(r["id"]),
                                 ", ".join(self.genres.get(r["id"], ())).lower()),
        }
        self.layoutAboutToBeChanged.emit()
        self.rows.sort(key=keys[col], reverse=(order == Qt.DescendingOrder))
        self.layoutChanged.emit()


# -------------------------------------------------------------- scan worker
class ScanThread(QThread):
    progress = Signal(int, str)
    done = Signal(int)
    failed = Signal(str)

    def __init__(self, db_path, root, volume_id=None, name=None):
        super().__init__()
        self.args = (db_path, root, volume_id, name)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        db_path, root, volume_id, name = self.args
        try:
            vid = scan(db_path, root, volume_id=volume_id, name=name,
                       progress=lambda n, p: self.progress.emit(n, p),
                       cancelled=lambda: self._cancel)
            self.done.emit(vid)
        except ScanCancelled:
            self.failed.emit("")
        except Exception as e:  # noqa: BLE001 - shown to the user
            self.failed.emit(f"{type(e).__name__}: {e}")


class ScanDialog(QDialog):
    """Pick a mounted disk (or any folder) to add to the catalogue."""

    def __init__(self, parent, catalog: db.Catalog, icons: Icons):
        super().__init__(parent)
        self.setWindowTitle("Scan Disk")
        self.resize(640, 420)
        self.catalog = catalog
        self.path: str | None = None

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Choose a mounted disk to catalogue:"))
        self.list = QListWidget()
        self.list.setIconSize(QSize(32, 32))
        lay.addWidget(self.list)
        for m in list_mounts():
            known = find_existing(catalog.con, m, "", m.target)
            label = m.label or (m.model or "Disk")
            text = (f"{label}  —  {m.target}\n"
                    f"{m.fstype}, {human_size(m.size)} ({human_size(m.avail)} free)"
                    f"{'   ·   already catalogued, will rescan' if known else ''}")
            it = QListWidgetItem(icons.drive_removable if m.removable else icons.drive, text)
            it.setData(ROLE, m.target)
            self.list.addItem(it)
        self.list.itemDoubleClicked.connect(lambda _: self.accept_selected())
        self.list.currentItemChanged.connect(self._sync_name)

        row = QHBoxLayout()
        folder_btn = QPushButton(QIcon.fromTheme("folder-open"), "Scan a folder instead…")
        folder_btn.clicked.connect(self.pick_folder)
        row.addWidget(folder_btn)
        row.addStretch()
        lay.addLayout(row)

        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Defaults to the disk label")
        form.addRow("Catalogue name:", self.name)
        lay.addLayout(form)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Scan")
        bb.accepted.connect(self.accept_selected)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _sync_name(self, cur, _prev):
        self.name.clear()

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Folder to catalogue", os.path.expanduser("~"))
        if d:
            self.path = d
            self.done(QDialog.Accepted)

    def accept_selected(self):
        it = self.list.currentItem()
        if it:
            self.path = it.data(ROLE)
            self.done(QDialog.Accepted)


# --------------------------------------------------------------- main window
class MainWindow(QMainWindow):
    def __init__(self, db_path: str):
        super().__init__()
        self.settings = QSettings("diskcatalog", "diskcatalog")
        self.icons = Icons(self.style())
        self.catalog: db.Catalog | None = None
        self.uuids: dict[str, str] = {}
        self.scan_thread: ScanThread | None = None
        self.current_dir: tuple[int, int] | None = None  # (volume_id, dir_id)

        self.setWindowIcon(QIcon.fromTheme("drive-multidisk", self.icons.drive))
        self.resize(1200, 760)
        self._build_ui()
        self.open_catalog(db_path)
        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)

        # Notice disks being plugged in/out (cheap findmnt call, works on any DE).
        self.mount_timer = QTimer(self, interval=4000, timeout=self.refresh_online)
        self.mount_timer.start()

    # ----------------------------------------------------------------- UI
    def _build_ui(self):
        tb = QToolBar("Main", movable=False)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)

        def act(text, icon, slot, shortcut=None, tip=None):
            a = QAction(QIcon.fromTheme(icon), text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if tip:
                a.setToolTip(tip)
            return a

        self.a_scan = act("Scan Disk…", "list-add", self.scan_new, "Ctrl+N",
                          "Catalogue a mounted disk or folder")
        self.a_rescan = act("Rescan", "view-refresh", self.rescan, "F5",
                            "Rescan the selected volume (it must be connected)")
        self.a_rename = act("Rename…", "edit-rename", self.rename_volume, "F2")
        self.a_notes = act("Notes…", "document-edit", self.edit_notes)
        self.a_delete = act("Remove", "edit-delete", self.delete_volume, None,
                            "Remove the volume from the catalogue (the disk is not touched)")
        self.a_open_db = act("Open Catalogue…", "document-open", self.choose_catalog, "Ctrl+O")
        self.a_new_db = act("New Catalogue…", "document-new", self.new_catalog)
        self.a_genres = act("Genres…", "tag", self.edit_genres, "Ctrl+G",
                            "Set genres for the selected files")
        self.a_identify = act("Identify Movie…", "search", self.identify_movie, "Ctrl+I",
                              "Find the selected movie on TMDb")
        self.a_lookup = act("Look Up Movies", "video-x-generic", self.lookup_movies, None,
                            "Get genres, ratings and plots from TMDb for the movies on the "
                            "selected volume")
        self.a_review = act("Review Matches…", "dialog-question", self.review_matches, None,
                            "Confirm movies TMDb could not identify with certainty")
        self.a_settings = act("Settings…", "configure", self.settings_dialog)
        self.a_hide_junk = QAction("Hide macOS ._ Files", self, checkable=True)
        self.a_hide_junk.setToolTip("Hide the ._name and .DS_Store files macOS leaves on disks")
        self.a_hide_junk.setChecked(self.settings.value("hide_junk", True, type=bool))
        self.a_hide_junk.toggled.connect(self.toggle_junk)
        self.a_about = act("About", "help-about", self.about)
        self.a_quit = act("Quit", "application-exit", self.close, "Ctrl+Q")
        for a in (self.a_scan, self.a_rescan, self.a_rename, self.a_delete, None,
                  self.a_lookup, self.a_genres):
            tb.addSeparator() if a is None else tb.addAction(a)

        m = self.menuBar().addMenu("&Catalogue")
        for a in (self.a_new_db, self.a_open_db, None, self.a_settings, None, self.a_quit):
            m.addSeparator() if a is None else m.addAction(a)
        m = self.menuBar().addMenu("&Volume")
        for a in (self.a_scan, self.a_rescan, None, self.a_rename, self.a_notes, self.a_delete):
            m.addSeparator() if a is None else m.addAction(a)
        m = self.menuBar().addMenu("&Movies")
        for a in (self.a_lookup, self.a_review, None, self.a_genres, self.a_identify):
            m.addSeparator() if a is None else m.addAction(a)
        self.menuBar().addMenu("V&iew").addAction(self.a_hide_junk)
        self.menuBar().addMenu("&Help").addAction(self.a_about)

        # search bar
        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(6, 6, 6, 6)
        sbar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(
            'Search all disks…   e.g.  holiday 2019   "exact phrase"   *.mkv   genre:comedy')
        self.search.setClearButtonEnabled(True)
        self.search.addAction(QIcon.fromTheme("edit-find"), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(lambda _: self.search_timer.start())
        self.search.returnPressed.connect(self.run_search)
        sbar.addWidget(self.search, 1)

        self.f_volume = QComboBox()
        self.f_kind = QComboBox()
        self.f_kind.addItem("Files & folders", None)
        self.f_kind.addItem("Files only", db.KIND_FILE)
        self.f_kind.addItem("Folders only", db.KIND_DIR)
        self.f_genre = QComboBox()
        self.f_genre.setMinimumWidth(150)
        self.f_genre.setToolTip("Only show items with this genre")
        self.f_min = QLineEdit(placeholderText="min size (e.g. 700M)")
        self.f_min.setMaximumWidth(150)
        self.f_max = QLineEdit(placeholderText="max size")
        self.f_max.setMaximumWidth(110)
        for w in (self.f_volume, self.f_kind, self.f_genre):
            w.currentIndexChanged.connect(lambda _: self.search_timer.start())
        for w in (self.f_min, self.f_max):
            w.textChanged.connect(lambda _: self.search_timer.start())
        for w in (self.f_volume, self.f_kind, self.f_genre, self.f_min, self.f_max):
            sbar.addWidget(w)
        outer.addLayout(sbar)

        self.search_timer = QTimer(self, singleShot=True, interval=300, timeout=self.run_search)

        # tree | table
        split = QSplitter(Qt.Horizontal)
        left = QSplitter(Qt.Vertical)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(QSize(20, 20))
        self.tree.itemExpanded.connect(self._expand_item)
        self.tree.currentItemChanged.connect(self._tree_selected)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        left.addWidget(self.tree)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.info.setMargin(8)
        left.addWidget(self.info)
        left.setSizes([520, 200])
        split.addWidget(left)

        self.table = QTableView()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionsMovable(True)
        self.table.doubleClicked.connect(self._activate)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        split.addWidget(self.table)
        split.setSizes([330, 870])
        outer.addWidget(split, 1)
        self.setCentralWidget(central)

    # ------------------------------------------------------------ catalogue
    def open_catalog(self, path: str):
        if self.catalog:
            self.catalog.close()
        self.catalog = db.Catalog(path)
        self.model = FileModel(self.catalog, self.icons)
        self.table.setModel(self.model)
        self.table.selectionModel().selectionChanged.connect(self._table_selected)
        self.catalog.hide_junk = self.a_hide_junk.isChecked()
        self.settings.setValue("last_db", str(path))
        self.setWindowTitle(f"{APP_NAME} — {os.path.basename(path)}")
        self.reload_volumes()

    def choose_catalog(self):
        p, _ = QFileDialog.getOpenFileName(self, "Open catalogue", str(self.catalog.path.parent),
                                           "Catalogues (*.db *.sqlite);;All files (*)")
        if p:
            self.open_catalog(p)

    def new_catalog(self):
        p, _ = QFileDialog.getSaveFileName(self, "New catalogue",
                                           str(self.catalog.path.parent / "catalog2.db"),
                                           "Catalogues (*.db)")
        if p:
            self.open_catalog(p)

    # -------------------------------------------------------------- volumes
    def reload_volumes(self, select_volume: int | None = None):
        self.catalog._path_cache.clear()
        self.uuids = mounted_uuids()
        sel = select_volume if select_volume is not None else self.selected_volume_id()
        self.tree.clear()
        self.f_volume.blockSignals(True)
        cur_filter = self.f_volume.currentData()
        self.f_volume.clear()
        self.f_volume.addItem("All volumes", None)
        for v in self.catalog.volumes():
            it = QTreeWidgetItem([v["name"]])
            it.setData(0, ROLE, ("vol", v["id"], v["root_id"]))
            self._style_volume_item(it, v)
            if v["root_id"] and self.catalog.has_subdirs(v["root_id"]):
                it.addChild(QTreeWidgetItem(["…"]))
            self.tree.addTopLevelItem(it)
            self.f_volume.addItem(v["name"], v["id"])
            if v["id"] == sel:
                self.tree.setCurrentItem(it)
        i = self.f_volume.findData(cur_filter)
        self.f_volume.setCurrentIndex(max(i, 0))
        self.f_volume.blockSignals(False)
        self.refresh_genre_filter()
        if self.tree.currentItem() is None and self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        if not self.tree.topLevelItemCount():
            self.model.set_rows([], False)
            self.info.setText("<b>No disks catalogued yet.</b><br><br>"
                              "Connect a disk and click <i>Scan Disk…</i> to add it. "
                              "Once scanned you can browse and search it any time, "
                              "even when it is unplugged.")
        self._update_status()

    def _style_volume_item(self, it, v):
        online = current_location(v, self.uuids) is not None
        it.setIcon(0, self.icons.drive if online else self.icons.offline)
        f = it.font(0)
        f.setBold(True)
        it.setFont(0, f)
        it.setForeground(0, self.palette().text() if online else self.palette().placeholderText())
        it.setToolTip(0, ("Connected" if online else "Not connected") +
                      f" · {v['file_count']:,} files · {human_size(v['total_size'])}")

    def refresh_online(self):
        uuids = mounted_uuids()
        if uuids == self.uuids:
            return
        self.uuids = uuids
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            v = self.catalog.volume(it.data(0, ROLE)[1])
            if v:
                self._style_volume_item(it, v)
        self._show_info()

    def selected_volume_id(self) -> int | None:
        it = self.tree.currentItem()
        while it and it.parent():
            it = it.parent()
        return it.data(0, ROLE)[1] if it else None

    def _update_status(self):
        n, files, size = self.catalog.stats()
        online = sum(1 for v in self.catalog.volumes() if current_location(v, self.uuids))
        self.statusBar().showMessage(
            f"{n} volume(s), {online} connected · {files:,} files · {human_size(size)} catalogued")

    # ---------------------------------------------------------------- tree
    def _expand_item(self, item):
        if item.childCount() == 1 and item.child(0).data(0, ROLE) is None:
            item.takeChildren()
            dir_id = item.data(0, ROLE)[2]
            for r in self.catalog.children(dir_id, dirs_only=True):
                c = QTreeWidgetItem([r["name"]])
                c.setIcon(0, self.icons.folder)
                c.setData(0, ROLE, ("dir", r["volume_id"], r["id"]))
                if self.catalog.has_subdirs(r["id"]):
                    c.addChild(QTreeWidgetItem(["…"]))
                item.addChild(c)

    def _tree_selected(self, cur, _prev=None):
        if cur is None or cur.data(0, ROLE) is None:
            return
        _, vid, dir_id = cur.data(0, ROLE)
        self.current_dir = (vid, dir_id)
        if not self.search_active():
            self.show_dir(vid, dir_id)
        self._show_info()

    def show_dir(self, vid, dir_id):
        rows = self.catalog.children(dir_id) if dir_id else []
        self.table.setSortingEnabled(False)
        self.model.set_rows(rows, False)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.table.setSortingEnabled(True)
        self._fit_columns()

    def _fit_columns(self):
        h = self.table.horizontalHeader()
        widths = ([260, 85, 125, 120, 170, 120] if self.model.search_mode
                  else [380, 100, 130, 130, 200])
        for c, wdt in enumerate(widths):
            h.resizeSection(c, wdt)

    def _show_info(self):
        vid = self.selected_volume_id()
        v = self.catalog.volume(vid) if vid else None
        if not v:
            return
        loc = current_location(v, self.uuids)
        status = (f"<span style='color:#2e7d32'>● Connected</span> at {loc}" if loc
                  else "<span style='color:#c62828'>● Not connected</span>")
        rows = [
            ("Status", status),
            ("Files", f"{v['file_count']:,} in {v['dir_count']:,} folders"),
            ("Size", human_size(v["total_size"])),
            ("Disk", f"{human_size(v['capacity'])} {v['fstype'] or ''}, "
                     f"{human_size(v['free_space'])} free at scan"),
            ("Label", v["label"] or "—"),
            ("Device", " ".join(x for x in (v["device_model"], v["device_serial"]) if x) or "—"),
            ("UUID", v["uuid"] or "—"),
            ("Folder", "/" + v["rel_root"] if v["rel_root"] else "whole disk"),
            ("Scanned", fmt_time(v["scanned_at"])),
        ]
        if v["notes"]:
            rows.append(("Notes", v["notes"].replace("\n", "<br>")))
        html = f"<b style='font-size:large'>{v['name']}</b><table cellspacing=3>"
        html += "".join(f"<tr><td style='color:gray'>{k}</td><td>{val}</td></tr>"
                        for k, val in rows)
        self.info.setText(html + "</table>")

    def select_dir(self, vid: int, dir_id: int):
        """Show a folder in the tree, expanding its parents."""
        chain = self.catalog.ancestors(dir_id)
        item = None
        for i in range(self.tree.topLevelItemCount()):
            t = self.tree.topLevelItem(i)
            if t.data(0, ROLE)[1] == vid:
                item = t
        if item is None:
            return
        for fid in chain[1:]:
            item.setExpanded(True)
            nxt = None
            for i in range(item.childCount()):
                d = item.child(i).data(0, ROLE)
                if d and d[2] == fid:
                    nxt = item.child(i)
                    break
            if nxt is None:
                break
            item = nxt
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)

    # --------------------------------------------------------------- search
    def search_active(self) -> bool:
        return bool(self.search.text().strip() or self.f_min.text().strip()
                    or self.f_max.text().strip() or self.f_genre.currentData())

    def run_search(self):
        self.search_timer.stop()
        if not self.search_active():
            if self.current_dir:
                self.show_dir(*self.current_dir)
            self._update_status()
            return
        f = db.SearchFilters(
            volume_id=self.f_volume.currentData(),
            kind=self.f_kind.currentData(),
            min_size=parse_size(self.f_min.text()),
            max_size=parse_size(self.f_max.text()),
            genres=(self.f_genre.currentData(),) if self.f_genre.currentData() else (),
            hide_junk=self.a_hide_junk.isChecked(),
        )
        rows = self.catalog.search(self.search.text(), f)
        self.table.setSortingEnabled(False)
        self.model.set_rows(rows, True)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.table.setSortingEnabled(True)
        self._fit_columns()
        more = " (showing the first results; refine the search)" if len(rows) >= f.limit else ""
        self.statusBar().showMessage(f"{len(rows):,} match(es){more}")

    # ------------------------------------------------------- opening files
    def _row_at(self, index):
        return self.model.data(self.model.index(index.row(), 0), ROLE) if index.isValid() else None

    def _real_path(self, row) -> str | None:
        v = self.catalog.volume(row["volume_id"])
        loc = current_location(v, mounted_uuids()) if v else None
        return os.path.join(loc, self.catalog.entry_path(row)) if loc else None

    def _offline_message(self, row):
        v = self.catalog.volume(row["volume_id"])
        hint = " / ".join(x for x in (v["label"], v["device_model"], v["device_serial"]) if x)
        QMessageBox.information(
            self, "Disk not connected",
            f"<b>{row['name']}</b> is on <b>{v['name']}</b>, which is not connected.<br><br>"
            f"Connect that disk{(' (' + hint + ')') if hint else ''} to open it.<br>"
            f"Location on disk: /{self.catalog.entry_path(row)}")

    def _activate(self, index):
        row = self._row_at(index)
        if row is None:
            return
        if row["kind"] == db.KIND_DIR:
            if self.search_active():
                self.search.clear()
            self.select_dir(row["volume_id"], row["id"])
            return
        self.open_entry(row)

    def open_entry(self, row, containing=False):
        p = self._real_path(row)
        if p is None:
            return self._offline_message(row)
        if containing:
            # Ask the file manager to highlight the file (KDE Dolphin, Nautilus,
            # Nemo, Thunar all implement this freedesktop D-Bus interface).
            uri = QUrl.fromLocalFile(p).toString()
            ok = subprocess.run(
                ["dbus-send", "--session", "--dest=org.freedesktop.FileManager1",
                 "--type=method_call", "/org/freedesktop/FileManager1",
                 "org.freedesktop.FileManager1.ShowItems", f"array:string:{uri}", "string:"],
                capture_output=True).returncode == 0
            if not ok:
                QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(p)))
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def _table_menu(self, pos):
        idx = self.table.indexAt(pos)
        row = self._row_at(idx)
        if row is None:
            return
        menu = QMenu(self)
        if row["kind"] == db.KIND_DIR:
            menu.addAction(QIcon.fromTheme("folder-open"), "Browse folder",
                           lambda: self._activate(idx))
        else:
            menu.addAction(QIcon.fromTheme("document-open"), "Open",
                           lambda: self.open_entry(row))
        menu.addAction(QIcon.fromTheme("system-file-manager"), "Show in file manager",
                       lambda: self.open_entry(row, containing=True))
        if self.model.search_mode:
            menu.addAction(QIcon.fromTheme("go-jump"), "Go to containing folder", lambda: (
                self.search.clear(), self.select_dir(row["volume_id"], row["parent_id"])))
        menu.addSeparator()
        menu.addAction(self.a_genres)
        if media.is_video(row):
            menu.addAction(self.a_identify)
        m = self.catalog.media_for_file(row)
        if m and m["tmdb_id"]:
            menu.addAction(QIcon.fromTheme("internet-web-browser"), "Open on TMDb",
                           lambda: open_tmdb_page(m["tmdb_id"]))
        menu.addSeparator()
        menu.addAction(QIcon.fromTheme("edit-copy"), "Copy path", lambda: self._copy_path(row))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _copy_path(self, row):
        v = self.catalog.volume(row["volume_id"])
        p = self._real_path(row) or f"[{v['name']}] /{self.catalog.entry_path(row)}"
        QGuiApplication.clipboard().setText(p)

    def _tree_menu(self, pos):
        if self.tree.itemAt(pos) is None:
            return
        menu = QMenu(self)
        for a in (self.a_rescan, self.a_rename, self.a_notes, self.a_delete, None,
                  self.a_lookup, self.a_review):
            menu.addSeparator() if a is None else menu.addAction(a)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------- scanning
    def scan_new(self):
        dlg = ScanDialog(self, self.catalog, self.icons)
        if dlg.exec() == QDialog.Accepted and dlg.path:
            self.start_scan(dlg.path, name=dlg.name.text().strip() or None)

    def rescan(self):
        vid = self.selected_volume_id()
        v = self.catalog.volume(vid) if vid else None
        if not v:
            return
        loc = current_location(v, mounted_uuids())
        if not loc:
            QMessageBox.information(self, "Disk not connected",
                                    f"Connect <b>{v['name']}</b> to rescan it.")
            return
        self.start_scan(loc, volume_id=vid)

    def start_scan(self, path, volume_id=None, name=None):
        if self.scan_thread and self.scan_thread.isRunning():
            return
        prog = QProgressDialog("Scanning…", "Cancel", 0, 0, self)
        prog.setWindowTitle("Scanning")
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumWidth(520)
        prog.setMinimumDuration(0)
        th = ScanThread(str(self.catalog.path), path, volume_id, name)
        th.progress.connect(lambda n, p: prog.setLabelText(
            f"{n:,} files and folders found\n…{p[-70:]}"))
        prog.canceled.connect(th.cancel)

        def finished(vid):
            prog.reset()
            self.reload_volumes(select_volume=vid)
            v = self.catalog.volume(vid)
            self.statusBar().showMessage(
                f"Scanned {v['name']}: {v['file_count']:,} files, {human_size(v['total_size'])}",
                10000)

        def failed(msg):
            prog.reset()
            if msg:
                QMessageBox.warning(self, "Scan failed", msg)
            else:
                self.statusBar().showMessage("Scan cancelled; catalogue unchanged.", 6000)

        th.done.connect(finished)
        th.failed.connect(failed)
        self.scan_thread = th
        th.start()

    # --------------------------------------------------------- volume edits
    def rename_volume(self):
        vid = self.selected_volume_id()
        v = self.catalog.volume(vid) if vid else None
        if not v:
            return
        name, ok = QInputDialog.getText(self, "Rename", "Catalogue name:", text=v["name"])
        if ok and name.strip():
            self.catalog.rename_volume(vid, name.strip())
            self.reload_volumes(select_volume=vid)

    def edit_notes(self):
        vid = self.selected_volume_id()
        v = self.catalog.volume(vid) if vid else None
        if not v:
            return
        text, ok = QInputDialog.getMultiLineText(
            self, "Notes", f"Notes for {v['name']} (e.g. where the disk is stored):", v["notes"])
        if ok:
            self.catalog.set_notes(vid, text)
            self._show_info()

    def delete_volume(self):
        vid = self.selected_volume_id()
        v = self.catalog.volume(vid) if vid else None
        if not v:
            return
        if QMessageBox.question(
                self, "Remove volume",
                f"Remove <b>{v['name']}</b> and its {v['file_count']:,} entries from the "
                "catalogue?<br><br>Nothing on the disk itself is touched.") == QMessageBox.Yes:
            self.catalog.delete_volume(vid)
            self.reload_volumes()

    # ------------------------------------------------------- movies/genres
    def selected_rows(self) -> list:
        return [self._row_at(i) for i in self.table.selectionModel().selectedRows()]

    def refresh_genre_filter(self):
        cur = self.f_genre.currentData()
        self.f_genre.blockSignals(True)
        self.f_genre.clear()
        self.f_genre.addItem("All genres", None)
        for name, n in self.catalog.used_genres():
            self.f_genre.addItem(f"{name} ({n})", name)
        i = self.f_genre.findData(cur)
        self.f_genre.setCurrentIndex(max(i, 0))
        self.f_genre.blockSignals(False)

    def genres_changed(self):
        self.model.refresh_genres()
        self.refresh_genre_filter()
        if self.f_genre.currentData():
            self.run_search()
        self._table_selected()

    def edit_genres(self):
        rows = self.selected_rows()
        if not rows:
            QMessageBox.information(self, "Genres", "Select one or more files first.")
            return
        if GenreDialog(self, self.catalog, rows).exec():
            self.genres_changed()

    def identify_movie(self):
        rows = [r for r in self.selected_rows() if r["kind"] == db.KIND_FILE]
        if not rows:
            QMessageBox.information(self, "Identify Movie", "Select a movie file first.")
            return
        client = tmdb_client(self)
        if client:
            dlg = MatchDialog(self, self.catalog, client, rows[:1])
            dlg.changed.connect(self.genres_changed)
            dlg.exec()

    def review_matches(self):
        vid = self.selected_volume_id()
        q = ("SELECT f.* FROM media m JOIN files f ON f.id = m.file_id "
             "WHERE m.lookup_status IN ('uncertain', 'nomatch')")
        params = []
        if vid is not None:
            q += " AND m.volume_id=?"
            params.append(vid)
        rows = self.catalog.con.execute(
            q + " ORDER BY m.lookup_status DESC, f.name COLLATE NOCASE", params).fetchall()
        if not rows:
            QMessageBox.information(self, "Review Matches",
                                    "Nothing to review: every movie looked up so far was "
                                    "identified (or marked as not a movie).")
            return
        client = tmdb_client(self)
        if client:
            dlg = MatchDialog(self, self.catalog, client, rows,
                              title=f"Review Matches — {len(rows)} to check")
            dlg.changed.connect(self.genres_changed)
            dlg.exec()

    def lookup_movies(self):
        vid = self.selected_volume_id()
        v = self.catalog.volume(vid) if vid else None
        if not v:
            return
        client = tmdb_client(self)
        if not client:
            return
        prog = QProgressDialog("Looking up movies on TMDb…", "Cancel", 0, 0, self)
        prog.setWindowTitle(f"Look Up Movies — {v['name']}")
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumWidth(520)
        prog.setMinimumDuration(0)
        th = LookupThread(str(self.catalog.path), client, volume_id=vid)

        def progress(i, n, name):
            prog.setMaximum(n)
            prog.setValue(i)
            prog.setLabelText(f"{i:,} of {n:,}\n{name[:80]}")

        def done(st):
            prog.reset()
            self.genres_changed()
            if st["total"] == 0:
                QMessageBox.information(self, "Look Up Movies",
                                        f"No new movies to look up on {v['name']}.")
                return
            msg = (f"<b>{st['matched']}</b> identified, <b>{st['uncertain']}</b> need "
                   f"checking, <b>{st['nomatch']}</b> not found, <b>{st['skipped']}</b> "
                   "TV episodes skipped.")
            if st.get("cancelled"):
                msg = "Stopped early. " + msg
            if st["uncertain"] or st["nomatch"]:
                if QMessageBox.question(self, "Look Up Movies",
                                        msg + "<br><br>Review the uncertain ones now?"
                                        ) == QMessageBox.Yes:
                    self.review_matches()
            else:
                QMessageBox.information(self, "Look Up Movies", msg)

        def failed(err):
            prog.reset()
            self.genres_changed()
            QMessageBox.warning(self, "Look Up Movies", err)

        th.progress.connect(progress)
        th.done.connect(done)
        th.failed.connect(failed)
        prog.canceled.connect(th.cancel)
        self.lookup_thread = th
        th.start()

    def settings_dialog(self):
        SettingsDialog(self).exec()

    def toggle_junk(self, on: bool):
        self.settings.setValue("hide_junk", on)
        self.catalog.hide_junk = on
        if self.search_active():
            self.run_search()
        elif self.current_dir:
            self.show_dir(*self.current_dir)

    def _table_selected(self, *_):
        rows = self.selected_rows() if self.table.selectionModel() else []
        m = self.catalog.media_for_file(rows[0]) if len(rows) == 1 else None
        if not m or not (m["title"] or m["manual_genres"]):
            self._show_info()
            return
        genres = ", ".join(self.catalog.effective_genres(m["id"])) or "—"
        own = " <span style='color:gray'>(set by you)</span>" if m["manual_genres"] else ""
        html = ""
        if m["title"]:
            html += f"<b style='font-size:large'>{htmlmod.escape(m['title'])}</b>"
            if m["year"]:
                html += f" ({m['year']})"
            if m["rating"]:
                html += f"<br>★ {m['rating']:.1f} / 10"
        else:
            html += f"<b>{htmlmod.escape(rows[0]['name'])}</b>"
        html += f"<br><span style='color:gray'>Genres:</span> {genres}{own}"
        if m["overview"]:
            html += f"<br><br>{htmlmod.escape(m['overview'])}"
        self.info.setText(html)

    def about(self):
        QMessageBox.about(self, APP_NAME,
                          f"<b>{APP_NAME}</b> {__version__}<br>Offline catalogue of your disks."
                          f"<br><br>Catalogue file:<br>{self.catalog.path}")

    def closeEvent(self, e):
        if self.scan_thread and self.scan_thread.isRunning():
            self.scan_thread.cancel()
            self.scan_thread.wait(5000)
        self.settings.setValue("geometry", self.saveGeometry())
        super().closeEvent(e)


def run(db_path: str | None = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("diskcatalog")
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName("diskcatalog")
    w = MainWindow(db_path or str(db.default_db_path()))
    w.show()
    return app.exec()
