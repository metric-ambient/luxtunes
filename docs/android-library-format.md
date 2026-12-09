# The LuxTunes folder on Android devices

LuxTunes syncs to an Android device over USB ("File transfer" mode). Everything goes in
one folder, `LuxTunes`, at the top of the storage chosen on the device's page (the
device's own storage or an SD card). Any music player can scan it; a player that wants
ratings, play counts, and playlists exactly as LuxTunes has them reads `library.db`.

```
LuxTunes/
    LuxTunes Media/
        Music/<Artist>/<Album>/<disc-track Name>.<ext>
        Movies/  TV Shows/  Podcasts/  Audiobooks/
        .../cover.jpg            one per album folder (or cover.png)
        .../cover-2.jpg, …       more, when an album's songs carry different pictures
    Playlists/<name>.m3u8        one per synced playlist
    library.db                   SQLite, rewritten at every sync
    changes.json                 written by a player on the device (optional)
    .luxtunes-sync.json          LuxTunes' own list of what it put here
```

Songs keep their own embedded artwork (also converted ones: "Convert higher bit rate
songs" writes the details, lyrics, and artwork back into the converted copy). Each album
folder also gets a `cover.jpg` (or `.png`) from the first of its songs (in disc and track
order) that has artwork, written as soon as a song with artwork is copied. When an album's
songs carry different pictures (say the standard edition's cover on the first 12 and the
deluxe edition's on the last 6), each further picture gets its own file, `cover-2.jpg`,
`cover-3.jpg` and so on (`.png` for a PNG), in the order they first appear; from LuxTunes
0.9.3. `tracks.artwork` in `library.db` points to the file showing each song's own
picture, so it can differ between songs of one album folder; a song without artwork points
to the folder's `cover.jpg`. Cover files no song uses any more are removed.

LuxTunes never writes or deletes anything outside the `LuxTunes` folder (it follows
links before deciding, so a link can't lead it elsewhere). With **Delete media not in this
selection** on (the default), each sync removes media that's no longer chosen, and any
other file in `LuxTunes Media` that LuxTunes didn't put there (hidden files excepted).
With it off, those stay until it's turned on. Files are never edited in place on the
device: a changed song is removed and copied again.

## Playlists

UTF-8 `.m3u8` files with `#EXTM3U`, `#PLAYLIST:<name>` and `#EXTINF:<seconds>,<artist> -
<name>` lines. Paths are relative to the `Playlists` folder, for example
`../LuxTunes Media/Music/Artist/Album/01 Song.mp3`.

## library.db

Treat it as read-only: LuxTunes replaces it at every sync, also one that's stopped
part-way or cancelled at the sync question (it then lists exactly the songs on the
phone). This page describes format version **2** (LuxTunes 0.6.0 and newer); version 1
lacked the smart playlist rules, the extra song details, and the reference tables.

| Table | Columns |
|---|---|
| `info` | `key`, `value`: `format_version` (now `2`), `library_id`, `library_name`, `library_name_declined` (only after a rename from the phone was turned down), `luxtunes_version`, `synced_at`, `equalizer_on`, `equalizer_preset`, `equalizer_from_phone`, `podcast_skips`, `podcast_skips_version` (see Sponsor segments) |
| `tracks` | `id`, `path`, `artwork`, then the song details below |
| `playlists` | `id`, `name`, `is_smart`, `position` (sidebar order), `file` (its .m3u8, relative to `LuxTunes`), `smart_info`, `smart_criteria`, `folder_id` (the folder it's in, or empty) |
| `playlist_folders` | `id`, `name`, `parent_id` (the folder it's in, or empty), `position` (A-Z) |
| `playlist_items` | `playlist_id`, `position`, `track_id` |
| `reference_playlists` | `id`, `name`, `is_smart`, `is_folder` |
| `reference_items` | `playlist_id`, `track_id` |
| `equalizer_presets` | `name`, `position`, `preamp`, `band_32`, `band_64`, `band_125`, `band_250`, `band_500`, `band_1k`, `band_2k`, `band_4k`, `band_8k`, `band_16k` |
| `podcast_feeds` | `url`, `title`, `author`, `description`, `image_url`, `added` (LuxTunes 0.9.8 and newer) |
| `podcast_episodes` | `feed_url`, `guid`, `title`, `description`, `url`, `published`, `size`, `duration` (ms), `track_id` (the episode's `id` when it's in the library, else empty), `plays`, `position` (ms: where you stopped), `removed` (when Podcast Settings removed it, else empty) (the last three from LuxTunes 0.9.9) |
| `radio_mixes` | `persistent_id`, `name`, `kind`, `seed`, `discover`, `date_modified` (LuxTunes 0.9.12 and newer; see Saved Radio Mixes) |
| `podcast_analysis` | `track_id`, `version` (LuxTunes 1.0.0 and newer; see Sponsor segments) |
| `podcast_skips` | `track_id`, `start_ms`, `end_ms`, `source` (`chapter` or `repeat`) (LuxTunes 1.0.0 and newer; see Sponsor segments) |

- `id` is the song's persistent ID: 16 hexadecimal digits that never change for that
  song. Use it to match songs between syncs and in `changes.json`.
- `path` and `artwork` are relative to the `LuxTunes` folder. `artwork` may be empty, and
  it's the song's own picture: songs of one album can point to different covers.
- `library_id` identifies the computer's library. If it changes, the folder was synced
  from a different library and stored plays should not be carried over.
- `playlist_items` lists only songs that are on the phone, also for smart playlists
  (their current songs, so players that don't understand rules still work).

### Sponsor segments

Added in LuxTunes 1.0.0, within format version 2 (`info.podcast_skips` is `1`). LuxTunes looks through
podcast episodes on the computer for sponsor segments: chapters titled as ads, and audio
that repeats across episodes. `podcast_analysis` lists the episodes on the phone that it
has looked through, and `podcast_skips` their segments, in milliseconds from the start of
the episode. An episode in `podcast_analysis` with no rows in `podcast_skips` has no
sponsor segments; an episode not in `podcast_analysis` has not been looked through yet.
A player does not need to look through those episodes itself.

An episode downloaded on the phone can be looked through there, with the rules of
`info.podcast_skips_version` (see `podcast_skips` in changes.json, below), so its
segments are skipped before it ever reaches the computer. LuxTunes takes the result, and
from then on the episode is in `podcast_analysis` like any other. When LuxTunes looks
through its episodes again later, it compares that one too, against every episode it
has.

When skipping is on, a player jumps from `start_ms` to `end_ms` when playback reaches a
segment, once each time the episode is played; a segment you seek into on purpose plays.

### Saved Radio Mixes

`radio_mixes` (LuxTunes 0.9.12 and newer) lists every saved Radio Mix: what each one starts
from. Its songs are not part of it: each device keeps a saved mix's songs itself, and goes
back to them when the mix is opened; a mix made on the other device starts fresh there the
first time, and keeps its songs from then on.

- `persistent_id`: 16 hexadecimal digits.
- `name`: stored without the " Radio" ending, which is added wherever the mix is shown
  ("Example Trio" is shown as "Example Trio Radio").
- `kind`: `song`, `album`, or `artist`. `seed`: the persistent ID of the song it starts
  from (for `album` and `artist`, a song of that album or artist). The song may not be on
  the phone, or no longer in the library.
- `discover`: `1` when Discover is on, else `0`. `date_modified`: ISO 8601, UTC.

The table being there means this LuxTunes syncs saved mixes (`changes.json`
`radio_mixes`, below). `format_version` stays `2`.

### Playlist folders

Added in LuxTunes 0.9.9, within format version 2 (`info.playlist_folders` is `1`).
`playlist_folders` lists every playlist folder in the library, A-Z, nested by
`parent_id`; `playlists.folder_id` says which folder a playlist is in (empty: the top
level). A folder may hold no synced playlists, or only other folders. Older players can
ignore both and show the playlists as one list.

### Smart playlists

`smart_info` and `smart_criteria` are the smart playlist's two binary blocks, byte for
byte as LuxTunes stores them (empty for plain playlists). The format is described at the
top of `src/luxtunes/core/smart.py`: Smart Info (112 bytes: live updating, limits,
"match only checked items") and Smart Criteria ("SLst" rules, nested groups). A player
that evaluates them sees only the songs on the phone, so a live smart playlist there can
hold fewer songs than on the computer.

A "Playlist is …" rule points to another playlist by persistent ID. If that playlist
is synced, it's in `playlists`. If not, it's in `reference_playlists` with its songs
(those on the phone) in `reference_items`: use them to evaluate the rule, but don't show
them as playlists. A folder's songs are those of all its playlists.

### Equalizer

Added in LuxTunes 0.7.0, within format version 2 (only new columns, a new table, and new
`info` keys, so earlier readers are unaffected).

- `info.equalizer_on` is `1` or `0`; `info.equalizer_preset` is the chosen preset's name,
  or `Manual`.
- `equalizer_presets` holds every preset in the computer's list, in menu order
  (`position` 0, 1, …), plus one row named `Manual` with `position` NULL: the values the
  sliders were left at. Gains are in dB, −12 to +12, for the preamp and ten bands
  (32 Hz to 16 kHz, one octave apart; each band is a peaking filter one octave wide).
- `tracks.equalizer` is a song's own preset name (empty: none). While the equalizer is
  on, a song's own preset is used instead of the chosen one. A name with no row in
  `equalizer_presets` (the preset was deleted) counts as none.
- `info.equalizer_from_phone` is `1` from LuxTunes 0.8.0 on: this LuxTunes takes the
  phone's equalizer changes (below), so a player can drop its own copy once this file
  arrives.
- `info.phone_imports` is `1` from LuxTunes 0.8.2 on: this LuxTunes takes songs added on
  the phone (`added_tracks`, below). Without it, a sync may offer to remove such songs as
  "Not synced by LuxTunes".
- `info.podcast_feeds` is `1` from LuxTunes 0.9.8 on: the podcast tables above are
  there, and this LuxTunes takes podcast subscriptions made on the phone and episodes
  downloaded there (`podcast_subscriptions`, and `added_tracks` of kind `podcast`, below).
  `podcast_feeds` lists every podcast subscribed to in LuxTunes, and `podcast_episodes`
  every episode their feeds list, downloaded or not, so a player can show them and check
  the feeds itself.
- `info.positions` is `1` from LuxTunes 0.9.9 on: this LuxTunes takes where you stopped
  in a podcast or audiobook on the phone (`tracks`' `position`, below) and Podcast
  Settings changed there (`podcast_settings`, below). `info.podcast_remove_unplayed_days`
  and `info.podcast_remove_played_days` are its Podcast Settings: after how many days an
  unplayed episode (counted from when it was downloaded) or a played one (played to the
  end; counted from when it was last played) is removed, or empty for never (both start
  empty: off). An episode
  partway through is never removed. LuxTunes removes them from its library and its disk;
  the next sync then takes them off the phone.
- `info.phone_edits` is `1` from LuxTunes 0.8.2 on: this LuxTunes takes song details
  edited on the phone (`edited_tracks`, below). A player can drop its own copy of the
  edits once a `library.db` arrives after they were sent: it already has the new values.

### Song details

Where the library has them: `media_kind` (`music`, `movie`, `tvshow`, `podcast`,
`audiobook`), `name`, `artist`, `album_artist`, `album`, `genre`, `composer`, `grouping`,
`year`, `track_number`, `track_count`, `disc_number`, `disc_count`, `total_time`
(milliseconds), `bit_rate`, `sample_rate`, `size`, `rating` and `album_rating` (0–100, 20
per star), `rating_computed` (1 if the rating is the album's, not set for this song),
`play_count`, `play_date`, `skip_count`, `skip_date`, `date_added`, `date_modified`,
`compilation`, `comments`, `lyrics`, `bookmarkable`, `bookmark_time` (milliseconds),
`skip_when_shuffling`, `start_time`, `stop_time`, `volume_adjustment` (−100 to +100, a
percentage of the playing volume), `equalizer`, `loudness` (Sound Check's correction in
dB for a −18 LUFS target, at most +6; NULL when not known yet), `synced_lyrics` (timed
lyrics in LRC form, `[mm:ss.xx]line`, from LuxTunes 0.8.5; NULL when there are none; the
words match `lyrics`, so a player can highlight the line being sung), `featured_artist`
(from LuxTunes 0.9.0: the song's featured artists, e.g. "Ann; Bo & Cy", shown
"Song (ft. Ann, Bo & Cy)"; NULL when there are none. From LuxTunes 0.9.2 names are
separated by semicolons only, since a comma or "&" can be part of a name ("Tyler, the
Creator"); 0.9.0 and 0.9.1 separated them with commas), `artists` (from LuxTunes 0.9.2:
each artist of a song by several, e.g. "Lümen; Grayfield", separated by semicolons, while `artist` keeps
the text shown, "Lümen & Grayfield"; browsing by artist files the song under each name;
NULL when the song is just by its `artist`), `part_of_gapless_album` (from LuxTunes 1.0.0: 1 when Get Info's
"Part of a gapless album" is checked: with crossfade on, a player plays the next song of
the same album straight on, with no fade, when it is marked too), `show`, `season`,
`episode_number`, the `sort_*` names, `enabled`, `bpm`, `kind` (e.g. "MPEG audio file")
and `purchased`. That's every detail a smart playlist rule can test. Dates are UTC,
written as `YYYY-MM-DDTHH:MM:SSZ`.

## changes.json (from the device back to the computer)

A player on the device writes what happened since the last sync. Version 2:

```json
{
  "version": 2,
  "library_id": "0123456789ABCDEF",
  "tracks": [
    {"id": "1A2B3C4D5E6F7081", "plays": 3, "last_played": "2026-10-18T21:04:00Z",
     "skips": 1, "last_skipped": "2026-10-17T08:30:00Z", "rating": 80}
  ],
  "playlists": [
    {"id": "9F8E7D6C5B4A3921", "action": "create", "name": "Road Trip",
     "is_smart": 0, "items": ["1A2B3C4D5E6F7081", "00FF00FF00FF00FF"]},
    {"id": "77AA77AA77AA77AA", "action": "update", "name": "Top Rated",
     "is_smart": 1, "smart_info": "<base64>", "smart_criteria": "<base64>"},
    {"id": "1234123412341234", "action": "delete"}
  ]
}
```

Version 1 files (just `version` and `tracks`) are still read the same way.

An optional `"equalizer"` key (LuxTunes 0.8.0 and newer) carries the equalizer as changed
on the phone: `{"on", "preset", "manual": {"preamp", "bands"}, "presets": [{"name",
"preamp", "bands"}, ...]}`, with `presets` the phone's whole list in menu order. For the
same `library_id`, LuxTunes makes its equalizer exactly that (presets the list no longer
has are removed, and songs using them lose their own preset); the phone's change wins
over one made on the computer since the last sync. An `"equalizer"` that can't be read
is reported in the sync's problems and changes nothing. It's removed from the file once
taken, unless the phone wrote a newer one meanwhile.

Optional `"added_tracks"` and `"edited_tracks"` keys (LuxTunes 0.8.2 and newer) list songs
added on the phone and song details edited there; see below. An optional
`"podcast_subscriptions"` key (LuxTunes 0.9.8 and newer) lists podcasts subscribed to or
unsubscribed from on the phone. An optional `"podcast_skips"` key lists sponsor segments
found on the phone; see below.

An optional `"library_name"` key (LuxTunes 0.9.4 and newer) is the library renamed on the
phone, for example `"library_name": "Lantern Valley"`. Spaces are tidied (trimmed, runs of
spaces made one) and an empty name is ignored. It can be the only thing in the file. For the
same `library_id`, LuxTunes asks whether to use the phone's name:

- **Yes:** the library is renamed, as Preferences → General → Library Name would, and the
  next `library.db` carries it in `info.library_name`. That tells the phone the rename was
  taken.
- **No:** the computer's name stays. The next `library.db` has it in `info.library_name`,
  plus `info.library_name_declined` = the name that was turned down. A phone whose pending
  rename equals `library_name_declined` should drop it and show `library_name`. LuxTunes
  also remembers the turned-down name, so sending it again doesn't ask again; a different
  name does.

The same name as the library's changes nothing and isn't asked. A different `library_id` is
ignored, and so is the key for older LuxTunes versions. If the phone renames the library
again while a sync is reading the file, the newer name stays in the file for the next sync.

### added_tracks

```json
"added_tracks": [
  {"id": "1A2B3C4D5E6F7081", "path": "LuxTunes Media/Music/Artist/Album/07 Name.mp3",
   "media_kind": "music", "name": "Name", "artist": "…", "album_artist": "…",
   "album": "…", "genre": "…", "composer": "…", "year": 2024, "track_number": 7,
   "track_count": 12, "disc_number": 1, "disc_count": 1, "total_time": 215000,
   "bit_rate": 320, "compilation": 0, "size": 8612345, "kind": "MPEG audio file",
   "date_added": "2026-10-22T18:04:11Z"}
]
```

- The player copies the file into `LuxTunes Media/` itself (filed like LuxTunes files
  songs) and gives it a new random `id` (16 hex digits). `path` is relative to the
  LuxTunes folder and must start with `LuxTunes Media/`, with no `.` or `..` parts.
- For the same `library_id`, at the start of the sync (before plays, ratings and
  playlists, which may use the new IDs), LuxTunes copies each file into the computer's
  library as Add to Library would, with `persistent_id` = `id`. It reads the file's tags
  itself; the other fields only fill in what the tags don't have. `date_added` is kept.
- The phone's file is recorded as one LuxTunes put there, so it isn't copied again or
  offered for removal, and the song is in the new `library.db` under the same ID. When
  this phone syncs selected items, the song always stays on it (until it's deleted from
  the library).
- An entry whose file is gone is skipped quietly. One whose `id` is already used by
  another song, that's already in the library, or that can't be read is listed in the
  sync's problems. A different `library_id` skips the whole section (and the sync says so).

**Podcast episodes downloaded on the phone** (LuxTunes 0.9.8 and newer) are added tracks
with `"media_kind": "podcast"`, filed under `LuxTunes Media/Podcasts/<podcast>/`, and,
when the player knows them, the feed and the episode's `guid` from the feed:

```json
{"id": "2B3C4D5E6F708192",
 "path": "LuxTunes Media/Podcasts/Example Radio Hour/Episode 12.mp3",
 "media_kind": "podcast",
 "podcast": {"feed": "https://example.com/feed.xml", "guid": "episode-12"},
 "name": "Episode 12", "album": "Example Radio Hour", "date_added": "2026-12-01T18:04:11Z"}
```

- LuxTunes brings it in as a podcast episode (genre Podcast, remembering where you
  stopped, left out of shuffle). Its `name`, `album`, `release_date`, and `description`
  (the feed's) win over the file's own tags, as for an episode LuxTunes downloads itself;
  the other fields only fill gaps. With `podcast` (an `https://` feed address), that feed's
  episode counts as downloaded in LuxTunes, so LuxTunes won't download it again; a feed
  LuxTunes doesn't know yet is remembered from it.
- An episode downloaded on the phone always stays on that phone, whatever its Podcasts
  choices in LuxTunes are (until it's deleted from the library).
- Any other `media_kind` is taken as `music`.

### podcast_subscriptions

```json
"podcast_subscriptions": [
  {"url": "https://example.com/feed.xml", "action": "subscribe", "title": "Example Radio Hour"},
  {"url": "https://example.org/other.xml", "action": "unsubscribe"}
]
```

- Podcasts subscribed to or unsubscribed from on the phone (LuxTunes 0.9.8 and newer).
  For the same `library_id`, LuxTunes does the same, without going online: a new
  subscription's episodes are read at its next Refresh. Unsubscribing keeps the
  episodes already downloaded.
- `url` must start with `https://`; an entry that isn't understood is skipped and listed
  in the sync's problems. A different `library_id` skips the whole list.
- Applied before `added_tracks`, so an episode can come from a podcast subscribed to in
  the same file. A player keeps sending an entry until a `library.db` shows it done (the
  feed is in `podcast_feeds`, or is gone from it).

### edited_tracks

```json
"edited_tracks": [
  {"id": "1A2B3C4D5E6F7081", "album": "Blue (Remastered)", "year": 1971},
  {"id": "00FF00FF00FF00FF", "artist": "Someone", "track_number": 3, "track_count": 10,
   "compilation": 0},
  {"id": "0A0B0C0D0E0F1011", "equalizer": "Jazz"}
]
```

- One entry per song (its `id`, also one from `added_tracks` in the same file), holding
  only the details that changed, merged if it was edited more than once; the latest
  value wins.
- Text: `name`, `artist`, `album_artist`, `album`, `genre`, `composer`, `grouping`,
  `comments`, `featured_artist` (LuxTunes 0.9.0 and newer), `artists` (0.9.2 and newer;
  names separated by `;`); `""` clears it (not allowed
  for `name`). Whole numbers: `year`,
  `track_number`, `track_count`, `disc_number`, `disc_count` (`0` means none) and
  `compilation` (`0` or `1`). Other keys are ignored.
- `equalizer` (LuxTunes 0.9.0 and newer; the phone's Set EQ…): the song's own preset, by
  name as in `equalizer_presets` (case doesn't matter; LuxTunes stores its own spelling).
  `""` means None: the song follows the equalizer's main setting. A name that isn't a
  preset any more (deleted on the computer, say) clears the song's preset instead of
  failing. The `"equalizer"` section of the same file is applied first, so a preset just
  made on the phone can be used. It lives only in the library, not the file's tags, and
  comes back in `tracks.equalizer` in the next `library.db`.
- For the same `library_id`, LuxTunes saves them after `added_tracks` and the
  `"equalizer"` section, and before plays,
  ratings and playlists, exactly as Get Info on the computer would: a sort name is
  cleared when its field changes, the details are written into the song's file, and
  `date_modified` is set. The phone's value wins over one changed on the computer since
  the last sync. Because the file changes, the next sync replaces the phone's copy.
- An unknown `id`, or a value that isn't text / a whole number as above, is skipped and
  listed in the sync's problems (the entry's other details are still saved). A
  different `library_id` skips the whole section (and the sync says so).

### tracks

- `plays` and `skips` are counts **since the last sync**, not totals. They're added to
  the library's counts.
- `rating` (0–100) is included only for songs rated on the device. It replaces the
  library's rating.
- `position` (milliseconds; LuxTunes 0.9.9 and newer, when `info.positions` is `1`) is
  where you stopped in an item that remembers its place (`bookmarkable`), included only
  when it changed on the device since the last sync. It replaces the library's
  `bookmark_time`; 0 means back at the start.
- Every field except `id` may be left out. Tracks merge whatever `library_id` says
  (they're matched by ID).

### podcast_skips

```json
"podcast_skips": [
  {"id": "2B3C4D5E6F708192", "version": 1,
   "segments": [{"start_ms": 61000, "end_ms": 121500, "source": "repeat"},
                {"start_ms": 1800000, "end_ms": 1830000, "source": "chapter"}]}
]
```

Sponsor segments found on the device (when `info.podcast_skips` is `1`), one entry per
episode, usually for episodes downloaded there (`added_tracks` of kind `podcast`).
`version` is the rules the episode was looked through with; LuxTunes takes the entry only
when it equals `info.podcast_skips_version`, and only when it has not looked through that
episode itself (its own result compares more episodes, so it wins). `segments` may be
empty: the episode has none. `source` is `chapter` (a chapter titled as an ad) or
`repeat` (audio heard in other episodes). Taken after `added_tracks`, so it can name an
episode added in the same file. Each entry is sent once: the file is emptied of it at the
sync, taken or not. An entry that can't be read is listed in the sync's problems. A
different `library_id` skips the section. Either way, the next `library.db` has the
episode's segments as LuxTunes keeps them.

### podcast_settings

```json
"podcast_settings": {"remove_unplayed_days": 30, "remove_played_days": null}
```

Podcast Settings changed on the device (LuxTunes 0.9.9 and newer, when `info.positions`
is `1`): whole days from 1 to 3650, or `null` for never. Taken as if set in LuxTunes.
Send it once after a change; it's emptied with the rest.

### playlists

- `library_id` must match `info.library_id` of this computer's library, or the whole
  `playlists` section is skipped (and the sync says so).
- At most one entry per playlist, with its final state since the last sync. `id` is the
  playlist's persistent ID; for `create` the player makes a new random one (16 hex
  digits) and LuxTunes keeps it, so the playlist comes back under the same ID.
- `create`: a new playlist at the top level (not in a folder). If the ID is taken by
  something LuxTunes won't change, it gets a new ID. When this phone syncs selected
  playlists, the new playlist is added to its selection, so it stays on the phone. If
  Sync Music is off for this phone, the sync says the playlist won't go back.
- `update`: name and contents of a playlist **LuxTunes sent to this phone**. If it no
  longer exists, it's created. Plain playlists: `items` is the full song order (track
  IDs; unknown IDs are ignored); songs that weren't on the phone stay, in their old
  order, after the phone's items. Smart playlists: `smart_info` / `smart_criteria`
  (base64) replace the rules and the computer re-evaluates them against the whole
  library. A playlist never switches between plain and smart.
- `delete`: deletes a playlist LuxTunes sent to this phone (its songs stay). LuxTunes
  always asks first; if the answer is no, the playlist is kept and goes back to the phone.
- `folder` (optional, when `info.playlist_folders` is `1`): the ID of the folder the
  playlist goes in, or `null` for the top level. Leave it out to keep the playlist where
  it is. An unknown folder ID means the top level.
- Only playlists LuxTunes sent are changed: never the hidden Library list or the
  library's sections (folders change through `folders`, below). Entries that can't be read (bad IDs, unreadable rules) are
  skipped and listed in the sync's problems, never stored.
- When both sides changed a playlist between syncs, the phone's version wins.

### folders

```json
"folders": [{"id": "0A0B0C0D0E0F1011", "action": "create", "name": "Road", "parent": null}]
```

Playlist folders made, renamed, moved or deleted on the device (LuxTunes 0.9.9 and newer,
when `info.playlist_folders` is `1`). Applied for the same `library_id` only, before
`playlists`, so a playlist can go into a folder made in the same file.

- `create`: a new folder (the player makes a random ID, 16 hex digits) in `parent`
  (`null`: the top level).
- `update`: rename it (`name`) and put it in `parent`. A folder can't go into itself or
  a folder inside it; then it stays where it was, and the sync says so.
- `delete`: the folder goes, and what was in it (playlists and folders) moves up one
  level. Nothing else is deleted, so LuxTunes doesn't ask first.
- At most one entry per folder, with its final state since the last sync. Entries that
  can't be read are skipped and listed in the sync's problems.

### radio_mixes

```json
"radio_mixes": [
  {"id": "9F8E7D6C5B4A3921", "action": "create", "name": "Example Trio",
   "kind": "artist", "seed": "1A2B3C4D5E6F7081", "discover": 0},
  {"id": "77AA77AA77AA77AA", "action": "update", "name": "Night Drive", "discover": 1},
  {"id": "1234123412341234", "action": "delete"}
]
```

Saved Radio Mixes made, changed, or deleted on the device (LuxTunes 0.9.12 and newer, when
`library.db` has a `radio_mixes` table). Applied for the same `library_id` only, with the
playlists; the phone's version wins.

- At most one entry per mix, with its final state since the last sync.
- `create`: a new mix with this `id` (a new one if it is taken), `kind`, `seed`, `name`,
  and `discover`. A seed song that isn't in the library is kept as it is.
- `update`: changes `name` and `discover` (either may be left out). `kind` and `seed` never
  change. A mix that no longer exists is made again when `kind` and `seed` are given, and
  skipped otherwise.
- `delete`: LuxTunes asks first, together with the playlists the phone deleted; if the
  answer is no, the mix is kept and goes back to the phone. A mix already gone is ignored.
- `name` is stored without a "Radio" ending (any case, with or without a space before it).
  An empty name becomes the default: the song, album, or artist it starts from.
- Entries that can't be read are skipped and listed in the sync's problems.

### Emptying the file

Right after merging (at the start of the sync), LuxTunes writes
`{"version": 2, "tracks": [], "playlists": [], "radio_mixes": []}`. If the player wrote to the file in
between, what it added is kept: plays and skips above what was merged, other ratings,
other playlist and Radio Mix entries, songs added since, and edits that are new or different. An empty file means everything was delivered. A player should
keep adding to the file between syncs, avoid writing while the phone is connected for
file transfer, and start from the new `library.db` afterwards.
