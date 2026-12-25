# Disk Catalog

An offline disk cataloguer for Linux. Scan a hard drive, USB stick or any
folder once, then browse and search its contents later, even when the disk is
unplugged.

Built with Python, Qt 6 (PySide6) and SQLite. It runs on KDE, GNOME, XFCE,
Cinnamon, MATE and other desktops. The only system requirement is
`util-linux` (`findmnt`, `lsblk`), which every major distribution ships.

## Features (v0.2)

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
- **Movie genres:**
  - **Look Up Movies** works out each movie's title and year from its file
    name (even messy ones like `12.Strong.2018.1080p.BluRay.x265-RARBG.mp4`)
    and gets its genres, rating and plot from
    [TMDb](https://www.themoviedb.org). TV episodes are skipped.
  - Matches it isn't sure of go to **Movies → Review Matches…**, where you
    pick the right film or mark the file as not a movie. **Identify Movie…**
    (Ctrl+I) fixes any single file by hand.
  - **Genres…** (Ctrl+G) sets your own genres on any files or folders,
    several at once, and you can create genres such as "Kids" or
    "Afrikaans". Your choice overrides TMDb's, and you can switch back.
  - Search by genre with the **Genre** filter or `genre:horror` in the
    search box (`genre:sci` finds Science Fiction). It combines with
    everything else, e.g. `genre:action *.mkv` with min size `2G`.
  - Genres and movie details are kept when you rescan a disk. They are
    linked to each file's path, so a file renamed on the disk loses them.
- **Hides macOS `._` and `.DS_Store` files** (toggle in the **View** menu).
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
diskcatalog search genre:comedy
diskcatalog lookup --volume 1             # identify movies on TMDb
diskcatalog genres                        # genres in use, with counts
diskcatalog --db other.db gui
```

## TMDb API key

Movie lookups need a free key from TMDb. Create an account at
themoviedb.org, then open **Settings → API** on their site. Paste either the
*API Key* or the *API Read Access Token* into **Catalogue → Settings…**
in Disk Catalog.

The key is stored in `~/.config/diskcatalog/config.json`, readable only by
you. You can also set the `TMDB_API_KEY` environment variable instead.
Only movie titles and years are sent to TMDb.

This product uses the TMDb API but is not endorsed or certified by TMDb.

## Performance

On a test run, scanning 418,000 files took about 5 seconds on an SSD, and
searching them took about 40 ms. The catalogue uses roughly 190 bytes per
entry; most of that is the substring-search index.

## Roadmap ideas

- Movie posters; genres from Kodi/Jellyfin `.nfo` files; TV series lookups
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
