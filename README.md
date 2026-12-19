# LuxTunes

**A classic desktop music manager for Linux: your own music, your own library, on your own
computer.** Play and organize your collection, rip CDs, and sync it to an iPod or an
Android phone, all without accounts, subscriptions, or anything going online behind your
back.

> **Disclaimer**
>
> LuxTunes was written entirely by Claude Opus 5.5.
> For the purpose of copyright, **metric-ambient is the author** of this software.
>
> The code has not been reviewed line by line by a person. It reads and writes your music
> files and their tags, organizes folders, writes to iPods and phones, and talks to the
> internet when you allow it. Bugs could lose or damage data: **keep backups of your music
> and your devices** before using it.
>
> LuxTunes is provided **"as is", without warranty of any kind**, express or implied,
> including fitness for a particular purpose. You run it at your own risk; the author is not
> liable for any damage or data loss. See the [GPL-3.0 license](LICENSE), sections 15 and 16.

https://github.com/user-attachments/assets/8a092738-7009-41e0-8423-287ebbcab299

LuxTunes in one minute. More screenshots are on [luxtunes.org](https://luxtunes.org/#screenshots).

## Why LuxTunes?

Plenty of people still keep their music as files: ripped CDs, purchases, years of
carefully rated songs and hand-made playlists. On Linux there was no single program that
looks after a collection like that the way the classic desktop jukeboxes did, *and* keeps
an iPod or a phone in step with it.

LuxTunes is that program:

- **Bring your library with you.** It imports a full iTunes library, so your ratings, play
  counts, dates, and playlists (smart ones too) come along, not just the files.
- **Your music stays yours.** Everything lives on your computer. No account, no streaming,
  no ads, no tracking. LuxTunes only goes online when you say so.
- **Your devices keep working.** Classic iPods sync like they always did, and Android
  phones get a tidy copy of your library that any music player can use, or that the
  [LuxTunes app for Android](https://github.com/metric-ambient/luxtunes-mobile) turns into your whole library in your pocket.

Made for Linux Mint, and it runs on most recent Linux systems.

## What it does

### The window

- **Three looks, as on the phone:** Dark, Material (the default), and Light, each with your
  own background, text, and accent colors, or an accent taken from the playing song's album
  art (View → Appearance…).
- Music, Movies, TV Shows, Podcasts, and Audiobooks are tabs in the middle of the top bar.
  Devices and a button for each device plugged in are at the left (a sync shows there), and
  the views and search are on the right.
- Along the bottom: the album art and the song playing, the playback controls, and Up Next,
  Radio Mix, the sleep timer, and the equalizer beside the volume, with the library's totals
  under them (or what LuxTunes is doing, while it adds files, for example).
- Each screen's own buttons (Radio Mix's, the podcasts') sit in a bar under its list, and
  Display All in the middle of it; an iPod's or phone's (Sync, Eject) are at the bottom of its
  page. The playlists fold away with one click (Ctrl+P) when the list needs the room.
- On Linux, LuxTunes draws its own title bar in the look's colors, with the menus in it
  (you can turn this off).

### Your library

- **List, Album, Grid, and Carousel views.** Each library section keeps its own view,
  columns, and sort. Album view shows each album's length, and its size for podcasts and
  videos.
- **Search** everything, or just artists, albums, composers, or song names. Accents and
  capitals don't matter: "lumen" finds Lümen.
- **Playlists**, playlist folders, live **smart playlists**, saved **Radio Mixes**, and an
  **Up Next** queue.
- **Get Info** edits details, artwork, and lyrics, for one song or many at once, and writes
  your edits into the files' tags. A song can have **featured artists** ("Song (ft. Ann)",
  on iPods and phones too), **several artists**, and several genres. Names already in your
  library, and about 3,300 known genres, are suggested as you type.
- **Get Track Info Online…** suggests corrections, genres, and missing covers from
  MusicBrainz, and **Get Lyrics Online…** fills in lyrics from LRCLIB. Both only work on the
  songs you choose, and only after you say yes.
- **Podcasts:** paste a podcast's feed address (no account needed). **Refresh** downloads
  new episodes, **All Episodes…** lists older ones, and old episodes can be removed on their
  own to save space.
- **Tidy files:** everything you add is copied (or moved) into one LuxTunes Media folder,
  filed as Artist / Album / Song, and follows your edits.
- **Cut, copy, paste, and Undo**, including moving songs between library sections.
- **Import CDs** as MP3, AAC, Apple Lossless, AIFF, or WAV, and **burn playlists** to audio
  CDs (Linux). Make MP3 and AAC versions of songs, and iPod-ready copies of videos.
- **Find duplicates and missing files**, and a **weekly backup** of your library (the last
  four weeks are kept).

### Listening

- A **10-band equalizer** with presets, and a preset of its own for any song.
- **Crossfade**, **gapless playback**, and **Sound Check** (every song at about the same
  volume).
- **Radio Mix:** start an endless mix of related songs from your own library, from a song,
  album, or artist. Like (♥) or skip for good (⊘) songs, turn on Discover for songs you
  rarely play, or save a mix to come back to it (it keeps growing as it plays, and syncs
  with the phone app). It's all worked out on your computer.
- A **shuffle** that spreads out artists and albums and favors what you haven't heard
  lately, plus **Up Next** (Add to Queue and Add to End of Queue).
- A **Mini Player**, a **Pop-Out Player** with big artwork and lyrics (the line being sung
  is highlighted), and a **sleep timer**.
- Podcasts, audiobooks, movies, and TV shows remember where you stopped.
- Media keys and the desktop's sound menu work as you'd expect.

### Devices

- **iPods:** every iPod classic, mini, nano, and shuffle (not the iPod touch). Sync music,
  podcasts, audiobooks, and, on models that show them, videos and photos. Play counts and
  ratings come back from the iPod.
  - Keep FLACs in your library: songs the iPod can't play are converted as they sync, to AAC
    or Apple Lossless. Your library's files are never changed.
  - An iPod from another computer? LuxTunes offers to copy its songs into your library.
  - LuxTunes writes the iPod's song list, artwork, photos, and signatures itself (its engine
    is ported from ZenPod), so nothing else needs installing. It keeps a copy of the song
    list before every sync and checks what it wrote.
  - **Rockbox** on the iPod too? One sync serves both: LuxTunes also writes your playlists
    and the songs' details for Rockbox, and adds Rockbox plays to your library. (RepriseOS
    reads Apple's song list, so it should work too, but hasn't been tested yet.)
- **Android phones,** by USB cable: songs, videos, podcasts, audiobooks, artwork, lyrics,
  playlists, and your equalizer go into one `LuxTunes` folder that any music player can use.
  With the [LuxTunes app for Android](https://github.com/metric-ambient/luxtunes-mobile),
  plays, ratings, playlists, places in podcasts, songs added on the phone, and edits made
  there come back at the next sync
  ([how the folder is laid out](docs/android-library-format.md)).
- **Wi-Fi sync** (off until you turn it on in Preferences → Network): pair a phone by syncing
  it once by cable, then sync from the LuxTunes app's Wi-Fi Sync screen. Only paired phones
  can connect, only on your own network, and the connection is encrypted (TLS 1.3, both
  sides checked). It never reaches the internet
  ([how it works](docs/wifi-sync-protocol.md)).
- **TV streaming** (off until you turn it on in Preferences → Network): the LuxTunes TV app
  on an Android TV or Google TV box plays your library from this computer, and sends back
  plays, places, ratings, and playlists made on the TV. Pair the TV once with a one-time code (Preferences → Network
  → Pair a TV…). Only paired TVs can stream (phones never can), only on your own network,
  and the connection is encrypted (TLS 1.3, both sides checked)
  ([how it works](docs/tv-streaming-protocol.md)).
- Sync everything, or just chosen playlists, artists, albums, and genres. **Stop Sync**
  works at any point; what's already copied stays, and the next sync carries on. Each sync
  keeps a log (Help → Show Sync Logs).

### Privacy

LuxTunes only goes online when you say yes, and only for CD names, Get Track Info Online…,
Get Lyrics Online…, podcasts, and checking for updates. There's no account, and nothing is
collected.

- **Preferences → Network** can let any of those go ahead without asking (all off at first).
  For podcasts, this is in Podcast Settings.
- The bottom right shows whenever LuxTunes connects, and only secure (https://)
  connections are made.
- LuxTunes accepts no connections, with three exceptions you can turn on: **Wi-Fi sync**,
  **TV streaming**, and sharing your library as the **Home Library**.

## Get LuxTunes

For **Linux Mint 21 / Ubuntu 22.04 or newer** (64-bit PC). No terminal needed:

1. Download **[LuxTunes-x86_64.AppImage](https://github.com/metric-ambient/luxtunes/releases/latest/download/LuxTunes-x86_64.AppImage)**.
2. In your Downloads folder, right-click it → **Properties** → **Permissions** → tick
   **Allow executing file as program**.
3. Double-click it. The first time, LuxTunes offers to **Add to Menu**: it then lives in the
   Applications folder in your home folder and shows up in the menu under Sound & Video.
   You can delete the downloaded file afterwards.

Then choose **File → Library → Import iTunes Library…** to bring in an existing library, or
**File → Add Folder to Library…** to add your music (it's copied into your LuxTunes Media
folder and your originals stay put; or turn off "Keep LuxTunes Media folder organized" in
Preferences → Advanced to use your music where it already is). **Help → LuxTunes Help** (F1) has
short guides to everything.

FFmpeg (for movies, conversions, and Sound Check) comes with the AppImage. To import CDs,
install `cdparanoia` from Software Manager, and to burn them, `cdrskin`.

**Updating:** Help → Check for Updates…. LuxTunes asks before it goes online, downloads
the new version, and uses it the next time you open LuxTunes. To have it check by itself
each time it starts, turn that on in Preferences → Network; it still asks before installing.

**Removing it:** Help → Remove LuxTunes from This Computer…. Your library, settings, and
music are kept.

**On your phone:** get the [LuxTunes app for Android](https://github.com/metric-ambient/luxtunes-mobile) to keep plays, ratings,
playlists, and edits in step both ways.

**Other Linux systems:** the AppImage should run on most systems at least as new as
Ubuntu 22.04, such as Fedora 36+, Debian 12+, and Arch. Phone sync needs gvfs, the
desktop's support for phones plugged in by USB. Most desktops have it; on KDE, install your distribution's `gvfs-mtp` or
`gvfs-backends` package.

LuxTunes also runs on Windows and on a Mac: see [Windows and Mac](#windows-and-mac).

## Where your things are kept

| What | Where |
|---|---|
| Your library (songs' details, ratings, plays, and playlists) | `~/.local/share/luxtunes/library.db` |
| Weekly backups of it | `~/.local/share/luxtunes/Backups/` |
| Window and preference settings | `~/.config/LuxTunes/LuxTunes.conf` |
| Your music files (by default) | `~/Music/LuxTunes/LuxTunes Media` |

**Restoring a backup:** choose **File → Library → Restore from Backup…** and pick a week.
Before it restores, LuxTunes saves your library as it is right now into the Backups folder,
so if you change your mind you can restore that copy the same way.

**Moved your music folder?** Point LuxTunes at the new location in **Edit → Preferences… →
Advanced** and it finds your songs there.

## Reporting a problem

Open an [issue](https://github.com/metric-ambient/luxtunes/issues) to say what went wrong.
Logs help most: choose **Help → Report a Problem…** in LuxTunes. It gathers the LuxTunes log,
the crash log, and the newest sync logs, and replaces your song, artist, album, podcast, and
playlist names, device names and serial numbers, file paths, user name, computer name, and
network addresses before showing you the report. Then **Copy** it into the issue, or, to
keep it off GitHub, **E-mail…** it to metric-ambient@mailbox.org.

## For developers

Run it from the source code:

```bash
git clone https://github.com/metric-ambient/luxtunes.git
cd luxtunes
python3 -m venv venv
source venv/bin/activate
pip install -e ".[dev]"
pytest
luxtunes
```

Other commands: `luxtunes import-itunes "iTunes Music Library.xml" --media-folder
"~/Music/LuxTunes/LuxTunes Media"` imports from the terminal, `luxtunes stats` shows
library totals, and `--db` picks another library file.

To install from the source folder as a normal app (its own Python environment, a
`luxtunes` command and a menu entry, all inside your home folder, no `sudo`), run
`bash packaging/install.sh`. That copy updates itself from Help → Check for Updates…
once a new version is released; to get changes from your source folder before that, run
the script again. `bash packaging/uninstall.sh` removes it and keeps your library and
music.

| Part | Built with |
|---|---|
| Language | Python 3.12+ |
| Interface and playback | Qt 6 via [PySide6](https://doc.qt.io/qtforpython-6/) (Qt Multimedia, FFmpeg) |
| Tags | [mutagen](https://mutagen.readthedocs.io/) |
| Equalizer | [NumPy](https://numpy.org/) |
| iPod | LuxTunes' own engine (`core/ipod/itdb/`, ported from [ZenPod](https://github.com/ishiichan-dayo/ZenPod)) |
| iPod nano 6th/7th generation signature | a Python translation of [hashab](https://github.com/dstaley/hashab) by Dylan Staley |
| CDs | cdparanoia and FFmpeg; names from [MusicBrainz](https://musicbrainz.org/); burning with cdrskin (or wodim) |
| Lyrics | [LRCLIB](https://lrclib.net/), only when you ask |
| Android phones on a Mac | [libmtp](https://github.com/libmtp/libmtp), through `core/android/mtp.py` |
| Android app | [luxtunes-mobile](https://github.com/metric-ambient/luxtunes-mobile), a separate project |

```
src/luxtunes/
    core/          library database, tags, organizing, smart playlists, CDs, sound, updates
    core/ipod/     iPod sync; models.py says what each model can do
    core/ipod/itdb/  LuxTunes' own iPod engine (song list, artwork, photos, signatures, shuffles, nano SQLite)
    core/android/  Android sync (over USB file transfer and Wi-Fi)
    importer/      iTunes library import
    ui/            the Qt interface
    resources/     icon and license
packaging/         install.sh / uninstall.sh, appimage/ (the ready-to-run app),
                   windows/ (the installer), macos/ (the Mac app)
docs/              the LuxTunes folder format on Android devices, and the Wi-Fi sync and
                   TV streaming protocols (used by the Android app)
tests/
    fixtures/      small test data only
```

## Windows and Mac

LuxTunes is made for Linux, but it also runs on Windows and on a Mac.

### Windows

For **Windows 10 or 11** (64-bit). FFmpeg comes with it, so movies, conversions, and CD
importing work without installing anything else.

1. Download **[LuxTunes-Setup.exe](https://github.com/metric-ambient/luxtunes/releases/latest/download/LuxTunes-Setup.exe)**,
   the newest installer (it is also on the
   **[Releases page](https://github.com/metric-ambient/luxtunes/releases/latest)**).
2. Open it. The installer is not signed, so Windows may say it protected your PC: click
   **More info**, then **Run anyway**.
3. Follow the installer. LuxTunes is then in the Start menu.

**Updating:** Help → Check for Updates…, as on Linux. It downloads the new installer, which
replaces LuxTunes and opens it again.

**Removing it:** Windows Settings → Apps → Installed apps → LuxTunes → Uninstall. Your
library, settings, and music are kept.

**Phones:** plug the phone in, unlock it, and choose **File transfer** in its USB
notification. The first sync after plugging it in can wait a few minutes before it starts
copying: the status line says "Waiting for the phone to answer" meanwhile.

### Mac

For **macOS 15 (Sequoia) or newer**, on Apple silicon or Intel. FFmpeg and phone support
come with it, so movies, conversions, CD importing, and Android phones work without
installing anything else.

> **Not tested on a real Mac yet.** The Mac version is built and checked automatically,
> but nobody has tried it on a Mac so far. If something does not work, please say what
> happened in [Issues](https://github.com/metric-ambient/luxtunes/issues), with the details
> from Help → About LuxTunes → System Info.

1. Download the app for your Mac from the
   **[Releases page](https://github.com/metric-ambient/luxtunes/releases/latest)**:
   **LuxTunes-macOS-arm64.zip** for Apple silicon (M1 or newer), or
   **LuxTunes-macOS-x86_64.zip** for Intel. (Apple menu → About This Mac shows which one you have.)
2. Open the zip and drag **LuxTunes** into your **Applications** folder.
3. Open LuxTunes. The app is not signed by Apple, so the first time macOS will not open it:
   go to **System Settings → Privacy & Security**, scroll down, and click **Open Anyway**.
4. macOS asks once for each thing LuxTunes uses: removable volumes (for iPods and CDs), and
   your local network (for Wi-Fi sync, only if you turn it on).

**Updating:** Help → Check for Updates…, as on Linux. It downloads the new app and puts it in
place of the old one.

**Removing it:** quit LuxTunes and drag it from Applications to the Trash. Your library,
settings, and music are kept.

**iPods** formatted for Mac or for Windows both work. **Phones:** only one app can use a
phone at a time, so quit Image Capture, Photos, and Android File Transfer before plugging the
phone in.

### Where things are kept on Windows and Mac

On Windows, the library and its weekly backups are in `Music\LuxTunes` (as `library.db`
and the `Backups` folder), beside your music in `Music\LuxTunes\LuxTunes Media`, and the
settings are in the registry, under `HKEY_CURRENT_USER\Software\LuxTunes`.

On a Mac, the library and its weekly backups are in `~/Music/LuxTunes`, beside your music in
`~/Music/LuxTunes/LuxTunes Media`, and the settings are in `~/Library/Preferences`.

### What is different on Windows and Mac

| | Linux | Windows | Mac |
|---|---|---|---|
| Importing CDs | needs `cdparanoia` | built in | built in (macOS reads the CD; the error correction setting does not apply) |
| Burning audio CDs | needs `cdrskin` | not yet | not yet |
| Android phones by cable | through the desktop's phone support (gvfs) | built in | built in (quit Image Capture, Photos, and Android File Transfer first) |
| iPods formatted for Mac | read only | not readable | read and synced |
| An iPod's serial number, software version, and exact generation | with the optional iPod details helper (set up once, with your password) | not yet | not yet |
| iPods formatted for Windows | read and synced | read and synced | read and synced |
| LuxTunes' own title bar, with the menus in it | yes (can be turned off) | no | no (the menus are in the Mac's menu bar) |
| Installing and updating | AppImage; updates itself | installer; updates itself | app in Applications; updates itself |

Everything else, including Wi-Fi sync, podcasts, the equalizer, and Restore from Firmware, is
the same on all three.

## Credits

Syncing the iPod nano 6th and 7th generation is possible thanks to Dylan Staley's
[hashab](https://github.com/dstaley/hashab), an open implementation of the
signature these nanos check on their song list, reverse-engineered from the nano's
firmware and released under the Unlicense. LuxTunes' `core/ipod/hashab.py` is a Python
translation of it, and its lookup tables are copied from it unchanged. hashab in turn
uses the EDON-R hash from Aleksey Kravchenko's [RHash](https://github.com/rhash/RHash).

iPod database formats ported from [ZenPod](https://github.com/ishiichan-dayo/ZenPod) by
ishiichan-dayo (GPL-3.0-or-later), which builds on
[libgpod](https://sourceforge.net/projects/gtkpod/). LuxTunes' iPod engine
(`core/ipod/itdb/`: the song list, album artwork, photos, the shuffle's song list, the hash58
and hash72 signatures, and the newer nanos' SQLite library) is a Python port of ZenPod's
code, and its output was checked against libgpod's.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
