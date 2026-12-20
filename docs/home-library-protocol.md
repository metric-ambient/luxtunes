# Home Library protocol, version 1

How a computer running LuxTunes keeps its library in step with the Home Library: the
library on another computer at home that keeps every song. Both sides are LuxTunes; the code
is `src/luxtunes/core/home_library.py` (the window parts are in `src/luxtunes/ui/home_ui.py`).
Example names are made up.

## 0. Ground rules

- A library is either the Home Library (**Share This Library**) or connected to one
  (**Connect to a Home Library**), never both: Preferences → Network offers them as two
  buttons side by side. Both are off at first.
- The Home Library listens only while sharing is on and LuxTunes is open: its port when a
  computer is paired and it is on the network where one was paired, and the pairing port
  only while **Pair a Computer…** is open with a code that is still valid.
- A connected computer never listens. It connects only to the Home Library it paired with,
  only while it is on the network where it paired, and only while LuxTunes is open.
- Addresses: private or link-local only (as in the TV streaming protocol). Each side
  refuses any other address.
- TLS 1.3 only. Each side has a self-signed certificate, and each pins the other's by its
  SHA-256 fingerprint (of the DER bytes, lowercase hex).
- HTTP/1.1 inside the TLS connection, with JSON bodies (UTF-8), except files. The Home
  Library may answer JSON with `Content-Encoding: gzip` when asked for it.
- No accounts, and nothing goes to the internet.
- What is kept in step: the details that live in the files' tags, the lyrics, the timed
  lyrics, the media kind, and the artwork; and each connected computer's playlists, smart
  playlists (their rules), and saved Radio Mixes, which follow that computer. Plays and
  ratings stay on each computer. Podcasts are left out.

## 1. Ports

| What | Port | Open when |
|---|---|---|
| Home Library | 52760 by default | sharing is on and a computer is paired |
| Pairing | the Home Library's port + 1 (52761) | Pair a Computer… is open, until its code is used, cancelled, or expires |

## 2. Keys

- **Home Library:** the computer's own key and self-signed certificate (the one Wi-Fi sync
  and TV streaming use).
- **Connected computer:** an EC P-256 key and a self-signed certificate made for this, with
  a random name of its own and its key identifier, so the Home Library tells the
  certificates of the computers paired with it apart.

## 3. Pairing with a one-time code

The same exchange as TV pairing (see `tv-streaming-protocol.md`, section 3), with these
differences:

- Paths: `POST /home/v1/pair/start` and `POST /home/v1/pair/finish`.
- In `start`, the connecting computer is `"client": {"id": "<32 hex digits>", "name":
  "Desk"}` (instead of `"tv"`).
- The transcript's label is `luxtunes-home-pair-1`.
- The proofs are `HMAC(K, "client" || T)` from the connecting computer and
  `HMAC(K, "home" || T)` from the Home Library.
- The Home Library refuses a certificate it knows as a phone's or a TV's
  (`403 {"error": "not a computer"}`).
- The connecting computer accepts `iterations` from 100,000 to 2,000,000 only.

The connecting computer keeps the Home Library's name, address, port, certificate (PEM),
fingerprint, and the network it paired on. The Home Library keeps the computer's id, name,
certificate, fingerprint, the network it paired on, and when.

## 4. Requests

Every request goes to the Home Library's port, with the connecting computer's certificate.
A certificate that is not paired is refused during the TLS handshake, or answered
`403 {"error": "not paired"}` if it was forgotten while connected.

Items are named by their 16-hex-digit id (the library's persistent id).

| Request | Answer |
|---|---|
| `GET /home/v1/hello` | `{"protocol": 1, "computer", "library", "app", "seq", "items"}`: `seq` is the newest change |
| `GET /home/v1/library?since=<version>` | `{"version", "unchanged": false, "items": [...], "playlists": [...], "mixes": [...]}`, or `{"version", "unchanged": true}` |
| `GET /home/v1/damaged` | `{"items": [<item>, ...]}`: the items whose files are damaged |
| `GET /home/v1/changes?since=<seq>` | `{"seq", "more", "full", "changes": {"<item>": ["genre", ...]}}` |
| `POST /home/v1/details` `{"items": [...]}` (up to 200) | `{"items": {"<item>": {details..., "artwork_count"}}}` |
| `GET /home/v1/artwork/<item>` | `{"images": ["<base64>", ...]}` (front cover first) |
| `GET /home/v1/media/<item>` | the file (`Range` works; `X-Extension` gives its extension) |
| `POST /home/v1/match` `{"songs": [...]}` (up to 1,000) | `{"found": {"<ref>": "<item>"}}` |
| `POST /home/v1/songs` (an offer) | `{"exists": "<item>"}` or `{"upload": "<token>"}` |
| `PUT /home/v1/upload/<token>` (the file) | `{"id": "<item>"}` |
| `POST /home/v1/edit` | `{"saved": true}` |
| `POST /home/v1/delete` `{"id": "<item>"}`, `{"playlist": "<id>"}`, or `{"mix": "<id>"}` | `{"deleted": true}` (`404`: not there) |
| `POST /home/v1/merge` `{"old": <item>, "new": <item>}` | `{"merged": true}`, or `409` |
| `POST /home/v1/lists` `{"playlists": [...], "mixes": [...]}` | `{"playlists", "mixes", "deleted"}` (how many) |

**Library.** Each item has its id and, when they are set: `media_kind`, `name`, `artist`,
`album_artist`, `album`, `genre`, `year`, `track_number`, `track_count`, `disc_number`,
`disc_count`, `total_time` (ms), `size`, `date_added`, `kind`, `compilation`, `show`,
`season`, `episode_number`, the sort fields, `bit_rate`, `artwork_count`, and `"damaged":
true` for an item whose file is damaged. No file paths and no lyrics. Playlists: `{"id", "name", "smart", "items": [<item>, ...]}`, without folders
(a smart playlist with its rules too, `info` and `criteria`, as under Lists). Saved Radio
Mixes: as under Lists. A connected computer can copy a playlist or mix to its own library:
it copies the songs it lacks first, then makes it with the same id (a smart playlist from
its rules, filled from its own songs).

**Changes.** Every change to an item's kept details on the Home Library (from any computer,
or made there) is numbered in order. An answer covers at most 5,000 changes (`more`: ask
again from its `seq`). `["deleted"]`: the item left the Home Library. `full`: the changes
asked for are no longer kept; take every linked item's details instead.

**Details.** `name`, `artist`, `album_artist`, `album`, `composer`, `genre`, `grouping`,
`comments`, `year`, `track_number`, `track_count`, `disc_number`, `disc_count`, `bpm`,
`compilation`, the sort fields, `show`, `season`, `episode_id`, `episode_number`,
`description`, `artists`, `featured_artist`, `lyrics`, `synced_lyrics` (LRC), `media_kind`.

**Match.** Each song: `{"ref", "key", "name", "artist", "album_artist", "album", "time"}`.
`ref` is the connecting computer's own reference (up to 64 characters). A song is found by
its sound key first (`key`, section 5), then by its name, its album artist (or artist), and
its album, compared without case and extra spaces, with a length within 2 seconds.

**Offer and upload.** The offer: `{"id", "extension", "size", "sha256"}` (the item id the
song has on the connecting computer, the file's extension, size in bytes, and SHA-256 of the
file), and to find it among the songs already there, `key`, `name`, `artist`,
`album_artist`, `album`, `time`; and `synced_lyrics` and `lyrics`, kept with it. If the Home
Library has the song, it answers `exists` with its item; `"new": true` in the offer skips
that (the computer has another song linked to that item, so this one is not it). A match by
details never pairs songs whose artists differ. Otherwise it answers a token (good
for one hour, for this computer only), or `507` if its drive lacks room. The upload sends
exactly `size` bytes; the Home Library checks the SHA-256, adds the song (keeping the item
id when it is free), files it in its media folder, and answers its item id. A damaged or
incomplete upload is answered `400` and discarded.

**Damaged files.** The Home Library checks each of its files once, and again when the file
changes. A file is damaged when it is empty, when its first 64 KiB are all zero bytes, or
when it is an audio file the tag reader cannot open. An item whose file is not there counts
as damaged too, but only while the Home Library's media folder is there (a drive that is not
plugged in does not make every item damaged). A connected computer that has
a good copy of a damaged item offers it with `"replace": "<item>"` added to the offer. The
Home Library answers `409` if the item is not damaged (it looks at the file again first).
Otherwise it takes the upload as usual, moves the damaged file to its Trash, puts the new file
in its place, and writes the item's details into it. The answer to the upload is the item's
own id.

**Merged duplicates.** After each check, a damaged item with exactly one working twin (added
after it, with the same name and a length within a second) takes the twin's file and
details and keeps its own id, plays, rating, and date added. The twin's playlist places and
saved mixes go to it, and the twin is deleted. Its change says `["deleted",
"merged:<item>"]`, and a connected computer linked to the twin is linked to that item
instead. A connected computer can also name the pair: when a damaged item's id is its own id
for a song (both libraries were made from one) that is linked to another item, it asks for
`merge` with the damaged item as `old` and its linked item as `new`. The Home Library merges
them the same way, if `old` is still damaged and `new` is not, and the computer links its
song to `old`.

**Edit.** `{"id", "fields": {details...}, "artwork": ["<base64>", ...]}` (`artwork` only
when the artwork changed; an empty list removes it). Only the details listed above are
used. The Home Library saves them, writes them into the file, and files it where it now
belongs.

**Delete.** The Home Library moves the item's file to its Trash and removes it from its
library. A playlist or saved mix is deleted (its songs stay). The Home Library keeps
everything in the libraries linked to it, so the computer that asked deletes its own copy
too, once the Home Library has.

**Lists.** All of the connected computer's playlists and saved Radio Mixes, each time they
change (folders left out; their playlists are sent on their own). A playlist:
`{"id", "name", "smart": false, "items": [<item>, ...]}` (songs not on the Home Library left
out), or `{"id", "name", "smart": true, "info": "<base64>", "criteria": "<base64>"}`, the
smart playlist's rules as LuxTunes stores them; the Home Library fills it from its own
songs. A mix: `{"id", "name", "kind", "seed": <item>, "discover", "title", "genres",
"tracks": [<item>, ...]}`. The Home Library makes or updates each one (one it has with the
same id is the same one, wherever it came from), remembers which computer sent it, and
deletes the ones that computer sent before and no longer sends.

## 5. The sound key

What identifies a file's sound whatever its tags say, so a song retagged on one side is
still found on the other: `<family>:<audio length>:<hash>`, where the audio is the part of
the file that holds the sound, and the hash is the first 24 hex digits of the SHA-256 of its
first and last 64 KiB.

| Files | The audio |
|---|---|
| MP3, AAC | after the ID3v2 tag, before an ID3v1 tag and an APEv2 tag |
| M4A, M4B, M4P, MP4, M4V, MOV | the first `mdat` atom's contents |
| WAV | the `data` chunk |
| AIFF | the `SSND` chunk |
| FLAC | `flac:<the MD5 in STREAMINFO>` when it is set; else the frames after the metadata |

Other files (Ogg, Opus) have no sound key and are found by their details.

## 6. What each side does

**Linking** (once, after pairing): the connecting computer sends its songs to `match`, then
the person chooses whose details count for the songs on both sides (each keeps its own;
this computer's are sent; the Home Library's are taken) and whether the songs only on this
computer are sent. Catching up starts from the `seq` given by `hello` at that time.

**A sync** (when something waits to be sent, every 15 minutes, and on Sync Now): edits are
sent (`edit`), then new songs (`songs` and `upload`), then the connecting computer catches
up: `changes` since its last `seq`, then `details` (and `artwork` for items whose artwork
changed) for the items it has. Details edited on this computer and not yet sent are not
replaced: they are on their way to the Home Library.

**Copying here:** `details`, then `media`; the song is added and filed, linked to its item.

**Timed lyrics** are also written beside each file on the Home Library, as a `.lrc` file
whose first line is `[re:LuxTunes]`. A `.lrc` file without that line is never changed.
