# Disk Catalog

An offline disk cataloguer for Linux. Scan a hard drive, USB stick or any
folder once, then browse and search its contents later, even when the disk is
unplugged.

Built with Python, Qt 6 (PySide6) and SQLite. It runs on KDE, GNOME, XFCE,
Cinnamon, MATE and other desktops. The only system requirement is
`util-linux` (`findmnt`, `lsblk`), which every major distribution ships.

## Features (v0.1)

- **Scan a disk or folder:** mounted drives are listed with their label,
  size and model, and removable drives appear first.
- **Recognises each disk** by its filesystem UUID. Rescanning a disk
  updates its existing entry instead of adding a duplicate, and the app
  shows which catalogued disks are connected right now.
- **Browse offline:** a folder tree and a file list showing sizes (folders
  include their contents), dates and file types.
- **Search all disks at once**, case-insensitively, by part of a name:
  - `holiday 2019`: every word must appear in the name
  - `"exact phrase"`: keep spaces inside one term
  - `*.mkv` or `ext:jpg,png`: filter by file type
  - filters for volume, files or folders only, and min/max size (`700M`, `2G`)
- **When the disk is connected:** open files, show them in the file manager
  (Dolphin, Nautilus, Nemo, Thunar), and copy paths. When it is offline,
  the app tells you which disk to plug in, with its label, model and serial.
- **Notes per volume** (for example "blue box, shelf 3"), plus renaming and
  removal. Removing a volume only deletes it from the catalogue; the disk
  is never modified.
- **Safe rescans:** a cancelled or failed scan leaves the previous data intact.
- **Multiple catalogue files** (Catalogue → New/Open).
- A **command-line interface** for scripting.

The default catalogue is `~/.local/share/diskcatalog/catalog.db`, a single
SQLite file you can back up or copy to another machine.

## Run it

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m diskcatalog
```

Or install it for your user, which adds a `diskcatalog` command and an
application-menu entry:

```bash
./install.sh
```

## Command line

```bash
diskcatalog mounts                       # disks you can scan
diskcatalog scan /run/media/$USER/MyDisk --name "Photos backup"
diskcatalog volumes                      # catalogued disks, online/offline
diskcatalog search holiday *.jpg
diskcatalog --db other.db gui
```

## Performance

On a test run, scanning 418,000 files took about 5 seconds on an SSD, and
searching them took about 40 ms. The catalogue uses roughly 190 bytes per
entry; most of that is the substring-search index.

## Roadmap ideas

- Metadata: audio tags (mutagen), photo EXIF (Pillow), video details (ffprobe)
- Thumbnails stored in the catalogue
- Listing the contents of zip/rar/7z/tar archives (libarchive)
- Tags and custom fields, virtual folders
- Duplicate finder (by size, then hash)
- Reports and CSV/HTML export
- Faster incremental rescans (skip unchanged folders)
- Prompt to rescan automatically when a known disk is plugged in (udisks2)
- Packaging: Flatpak, AppImage, AUR PKGBUILD

## Licence

GPL-3.0-or-later. See [LICENSE](LICENSE).
