# Wi-Fi sync protocol (version 2)

How the LuxTunes app on a phone syncs with LuxTunes on a computer over the
local network. The computer's side is `src/luxtunes/core/android/wifi.py`
(connecting), `pairing.py` (pairing over USB), and `remote.py` (a sync started
on the phone). A complete phone side in Python, used by the tests, is
`tests/wifi_phone.py`: when this document and that file disagree, the file is
right.

Over USB, LuxTunes reads and writes the phone's LuxTunes folder itself. Over
Wi-Fi it does exactly the same, by asking the phone to do each step. The app
only has to answer a few simple requests about its LuxTunes folders. All the
sync decisions stay on the computer, even when the phone starts the sync.

## Principles

- **Paired by cable, by choice.** A phone pairs with a computer during a USB
  sync, only if "Sync this phone over Wi-Fi" is ticked for it in LuxTunes, by
  swapping certificates through the phone's LuxTunes folder. Nobody on the
  Wi-Fi can take part in that. There is no code to scan or type.
- **The phone never listens.** It only connects to a paired computer, only
  when the person taps a button, and stops trying after 2 minutes. No
  background service when idle, no scheduled work, no discovery broadcasts,
  no scanning.
- **The computer answers only paired phones.** While Wi-Fi sync is on in
  LuxTunes and LuxTunes is open, it listens, but only on the network where
  its phones were paired. A connection that does not start with an opening
  message made with a paired phone's secret is closed without a single byte
  in reply.
- **Nothing reaches the internet.** Addresses are on the local network: both
  sides accept only 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, and
  169.254.0.0/16 (link-local).
- **Only the LuxTunes folders.** The app answers requests about the
  `LuxTunes` folder of each storage, and refuses everything else.
- **No accounts.** Each side is known only by its certificate.

## 1. Pairing, over USB

**The app's certificate.** The app makes a key pair by itself, once (the
first time it starts, or the first time it finds its LuxTunes folder), with
nothing for the person to turn on (EC P-256 is what LuxTunes uses; RSA 2048 or
larger also works), and a self-signed X.509 certificate for it (valid for
about 10 years). The private key stays in the phone's protected key storage
(Android Keystore) and never goes anywhere. The app keeps the certificate
(public) in the LuxTunes folder of the storage LuxTunes syncs to, as
`.luxtunes-wifi-phone.json`:

```json
{"version": 2, "id": "<16 to 64 lowercase hex digits>", "cert": "-----BEGIN CERTIFICATE-----\n...",
 "forgotten": ["<fingerprint of a computer forgotten in the app>"]}
```

- `id` is a random identifier the app makes once and keeps. It is not tied to
  the phone's hardware or to the person.
- `forgotten` lists computers the person forgot in the app. At the next USB
  sync, a computer that finds its own fingerprint there forgets the phone and
  unticks it. The app drops a fingerprint from the list once that computer's
  file is gone, or names another computer.

**The computer's side.** At a USB sync of a phone ticked for Wi-Fi sync,
LuxTunes reads that certificate and remembers it for this phone, and writes
`.luxtunes-wifi-computer.json` into the same folder:

```json
{"version": 2, "computer": "<the computer's name, for the app's screens>",
 "certificate": "-----BEGIN CERTIFICATE-----\n...",
 "fingerprint": "<SHA-256 of the certificate's DER bytes, 64 lowercase hex digits>",
 "address": "192.168.1.20", "port": 52740, "network": "192.168.1.0/24",
 "secret": "<32 random bytes, base64>"}
```

- `address`: the computer's address on the local network at that sync
  (`null` if it was not on one of the ranges above, for example behind a
  VPN). `port`: the port it listens on. `network`: the local network it was
  on (IPv4, CIDR), never wider than the range its address is in (`null` with
  the address). A file with a `null` address still pairs; the phone then
  waits for a cable sync that brings a usable one. All three are rewritten at every
  USB sync, so a new address is picked up by syncing once by cable.
- `secret`: made for this phone when it is paired, and kept until it is
  forgotten. It is used only for the opening message (section 2).
- The app copies what it needs into its own private storage, since the
  folder can be removed.

**Turning Wi-Fi sync on and off in the app follows the computer.** When a
USB sync leaves a computer file from a computer the app has not seen, the app
adds it and turns its Wi-Fi Sync on. When a USB sync removes the computer file
(the person unticked "Sync this phone over Wi-Fi" in LuxTunes, or forgot the
phone there), the app forgets that computer and turns its Wi-Fi Sync off.

**Forgetting.**
- **In LuxTunes** (untick "Sync this phone over Wi-Fi", or Network Device →
  Forget): LuxTunes forgets the phone's certificate and secret at once
  (connections are turned away from then on), and deletes
  `.luxtunes-wifi-computer.json` at the next USB sync.
- **In the app** (Forget This Computer): the app forgets the computer and
  lists its fingerprint under `forgotten`. A forgotten (or lost, or sold)
  computer can never reach the phone, because the phone only ever connects to
  computers it knows.
- **The app uninstalled:** at the next USB sync LuxTunes finds no certificate
  and stops letting the phone in, until the app is back and it syncs by cable.

## 2. Connecting

1. The person taps **Sync Now** or **Connect Only** on the app's Wi-Fi Sync
   screen for a paired computer.
2. **Check the network first.** The active network must be Wi-Fi or Ethernet
   (not mobile data), and one of the phone's IPv4 addresses must be inside
   `network`. If not, send nothing, and tell the person the phone is not on
   the network where it was paired.
3. Open a TCP connection to `address:port`. Keep trying every few seconds for
   up to 2 minutes, showing which computer the app is looking for.
4. **Send the opening message:** exactly 56 bytes, before anything else.

   | Bytes | Content |
   |---|---|
   | 0 to 15 | 16 random bytes, new for every connection |
   | 16 to 23 | The phone's clock: seconds since 1970, unsigned, big-endian |
   | 24 to 55 | HMAC-SHA256, keyed with the secret, of the ASCII text `luxtunes-wifi-2` followed by bytes 0 to 23 |

   The computer goes on only if the HMAC matches a paired phone's secret, the
   clock is within 5 minutes of its own, and those random bytes were not used
   in the last 10 minutes. Otherwise it closes the connection at once and
   sends nothing at all. The secret never crosses the network, and an opening
   message cannot be used twice.
5. Start TLS, version 1.3 only, **presenting the app's certificate** (client
   authentication). LuxTunes accepts only the certificate of the phone whose
   secret matched, during the handshake itself.
6. Do not check the computer's certificate against the phone's certificate
   authorities (it is self-signed). Instead, compute the SHA-256 of the
   certificate it presents (its DER encoding) and compare it with
   `fingerprint`. If they differ, close the connection and tell the person:
   it is not the computer this phone was paired with.
7. Send `hello` (below). The computer answers `welcome` or `refused`.

If the computer closes the connection right after the opening message, tell
the person to sync once by cable with "Sync this phone over Wi-Fi" ticked,
and to check that the phone's date and time are set automatically. If it
cannot be reached at all, say to check that LuxTunes is open with Wi-Fi sync
turned on, and that both are on the same network.

## 3. Messages

Everything after the TLS handshake is a sequence of frames:

| Bytes | Content |
|---|---|
| 1 | `J` (0x4A): a JSON object, UTF-8. `D` (0x44): a piece of a file's contents. |
| 4 | The payload's length, unsigned, big-endian. |
| n | The payload. |

Limits: a `J` frame is at most 8 MiB, and a `D` frame at most 1 MiB. A frame
over its limit, an unknown frame type, or JSON that is not an object closes
the connection. Both sides should apply the same limits.

### hello (phone → computer)

```json
{"type": "hello", "protocol": 2, "start": "sync",
 "id": "<the same id as in .luxtunes-wifi-phone.json>", "maker": "Example", "model": "Phone 1",
 "app": "LuxTunes Mobile 1.2.0",
 "storages": [{"name": "Internal shared storage", "capacity": 128000000000, "free": 64000000000}]}
```

- `start`: `"sync"` for Sync Now (the phone chooses, sees the progress, and
  answers the questions: section 5), or `"connect"` for Connect Only (the
  phone appears under DEVICES in LuxTunes, and everything happens there).
- `storages`: at most 8, named as over USB ("Internal shared storage", or the
  SD card's name), so a phone synced both ways uses the same folders.

### The answer (computer → phone)

```json
{"type": "welcome", "protocol": 2, "name": "LuxTunes 0.9.8", "library": "Example Library"}
```

or `{"type": "refused", "reason": "protocol" | "id"}`, after which the
computer closes the connection. For `protocol`, tell the person that
LuxTunes or the app needs updating.

### Requests (computer → phone) and answers (phone → computer)

After `welcome`, the computer sends requests, one at a time, and the phone
answers each before the next one comes. Every request has an `id` (a
number); the answer repeats it. An answer is either success:

```json
{"id": 7, "ok": true, ...}
```

or failure:

```json
{"id": 7, "ok": false, "error": "missing", "message": "words for the log"}
```

where `error` is one of `missing` (not there), `exists` (already there),
`notempty` (a folder that is not empty), `full` (no room left), `outside`
(refused: not in a LuxTunes folder), `unknown` (a request the app does not
know), or `io` (anything else).

A **path** is a list of names: `["Internal shared storage", "LuxTunes",
"LuxTunes Media", "Music", "Example Band", "01 Song.mp3"]`. The first name is
a storage from `hello`. Every name must be non-empty, at most 255 characters,
not `.` or `..`, and contain no `/`, `\`, or NUL. The second name must be
`LuxTunes`; refuse anything else with `outside`, except the two cases noted
below.

| Request | Fields | Success answer |
|---|---|---|
| `list` | `path` | `entries`: a list of `[name, is_folder, size, modified]` (modified: seconds since 1970). For a path of the storage alone (`["Internal shared storage"]`), list only the `LuxTunes` folder, if it is there. |
| `info` | `path` | `folder` (true or false), `size`, `modified`. |
| `read` | `path` | `size`, then the file's contents in `D` frames that add up to exactly `size` bytes. |
| `write` | `path`, `size` | Sent after all the `D` frames (see below). |
| `mkdir` | `path` | Nothing more. The folder's parent must exist (`missing` otherwise). `["<storage>", "LuxTunes"]` itself may be made. |
| `remove` | `paths` (a list of paths) | `failed`: an object from the index (as a string, `"0"`) of each path that could not be removed to `{"error", "message"}`. Files are removed; folders only when empty (`notempty` otherwise). A missing path counts as removed (or report it as `missing`). |
| `usage` | `storage` (a name) | `capacity`, `free` (bytes). |
| `bye` | (none, `id` 0) | No answer: close the connection. The computer sends it when the person ejects the phone or closes LuxTunes, or after the phone chose Disconnect. |

**Writing a file.** The computer sends the `write` request, then the file's
contents at once, in `D` frames adding up to `size` bytes. The phone must read
every one of those frames, even if it is going to refuse (the parent folder is
missing: `missing`; the file is already there: `exists`), and answer only
after the last one. Write the contents to a hidden temporary file beside the
target (for example `.01 Song.mp3.luxtunes-part`), and rename it to the
target only when all of it has arrived, so a broken connection never leaves a
half-written song. Remove the temporary file if anything goes wrong.

**Timing.** The computer waits up to 2 minutes for each answer (so a large
file has time to be written), 30 minutes for an answer a person gives
(`choices` and `ask`), and closes a connection nobody has used for 30 minutes.

## 4. While connected

The app keeps a foreground service (type `dataSync`) with a notification
while connected, holding a Wi-Fi lock, so the sync goes on with the screen
off. The notification offers Cancel (during a sync) or Disconnect.

Using the app during a sync is fine, as it is during a USB sync: plays and
edits keep going into `changes.json`. The app takes in the new library
database only after `done` (or when the connection ends), and if the sync
removes the song that is playing, the player moves on.

## 5. A sync started on the phone (`"start": "sync"`)

The computer sends these four requests only to a phone that started with
`"sync"`.

### `choices`: what to sync

```json
{"id": 3, "op": "choices",
 "settings": {"sync_music": true, "music_mode": "selected", "playlists": ["A1B2C3D4E5F60718"], "...": "..."},
 "fields": ["only_checked", "convert", "sync_music", "...", "convert_kbps"],
 "options": {"music_mode": [["all", "Entire music library"],
                            ["library_playlists", "Entire music library and selected playlists"],
                            ["selected", "Selected playlists, artists, albums, and genres"]],
             "podcasts_rule": [["all unplayed", "all unplayed"], "..."], "...": "..."},
 "catalogue": {
   "playlists": [{"id": "A1B2C3D4E5F60718", "name": "Road Trip", "smart": false}],
   "artists": ["The Example Band"],
   "albums": [{"key": "The Example Band\u001fFirst Light", "name": "The Example Band - First Light"}],
   "genres": ["Rock"],
   "movies": [{"id": "0A1B2C3D4E5F6071", "name": "An Example Film", "minutes": 95, "bytes": 1500000000}],
   "podcasts": [{"name": "Example Radio Hour", "episodes": [
       {"id": "0F1E2D3C4B5A6978", "name": "Episode 12", "date": "2026-11-20", "played": false, "bytes": 50000000}]}],
   "books": [{"key": "First Light\u001fA. Writer", "name": "First Light — A. Writer", "bytes": 300000000}],
   "tv": [{"name": "Example Show", "key": "Example Show", "episodes": [
       {"id": "1A2B3C4D5E6F7081", "name": "Pilot", "season": 1, "episode": 1, "played": false, "bytes": 700000000}]}]},
 "capacity": {"storage": "Internal shared storage", "capacity": 128000000000, "free": 40000000000},
 "estimate": {"audio": 21000000000, "video": 0, "other": 60000000000, "free": 47000000000,
              "too_big": false, "missing": 0, "songs": 2400, "movies": 0, "episodes": 0,
              "podcasts": 12, "books": 1}}
```

- `settings` holds the phone's sync choices, as LuxTunes keeps them (the
  fields of LuxTunes' sync page). `fields` lists the ones the phone may
  change; the computer ignores anything else, and any value of the wrong
  kind.
  - Ticks (`true`/`false`): `only_checked`, `convert`, `sync_music`,
    `include_music_videos`, `autofill`, `sync_movies`, `movies_auto`,
    `sync_tv`, `tv_auto`, `sync_podcasts`, `podcasts_auto`, `sync_books`,
    `android_delete_unselected`.
  - Lists of ids or keys from the catalogue: `playlists`, `artists`, `albums`,
    `genres`, `movies`, `tv_shows`, `tv_episodes`, `podcast_shows`,
    `podcast_episodes`, `books`.
  - One value from `options`: `music_mode`, `movies_rule`, `tv_rule`,
    `tv_scope`, `podcasts_rule`, `podcasts_scope`, `books_mode`,
    `convert_kbps`. Show the labels as given; do not hard-code them.
- `estimate` is the computer's calculation for these choices: the capacity
  bar's parts (`audio`, `video`, `other`, `free`), whether they fit
  (`too_big`), items that cannot be found on the computer (`missing`), and
  counts.

The phone answers when the person acts. There is no time limit beyond 30
minutes:

- `{"id": 3, "ok": true, "action": "estimate", "settings": {...}}`: the
  computer sends `choices` again with a new estimate. Nothing is saved.
- `{"id": 3, "ok": true, "action": "sync", "settings": {...}}`: the computer
  saves the choices (as Apply does in LuxTunes) and syncs.
- `{"id": 3, "ok": true, "action": "close"}`: the computer sends `bye`.

`settings` in an answer may hold only the fields that changed.

### `progress`: during the sync

```json
{"id": 12, "op": "progress", "text": "Copying 12 of 40 songs", "done": 12, "total": 40}
```

`done` and `total` are missing when there is no count (show a spinning
bar). Show `text` as given; it is short, meant for one line (for example
`Copying “First Light”` or `Writing playlists…`). Answer `{"id": 12, "ok": true}`, or, once the
person taps Cancel Sync, `{"id": 12, "ok": true, "cancel": true}`. The
computer then stops as when Stop is clicked in LuxTunes: it finishes the step
it is in, so nothing is left half-written, and sends `done`. It sends
`progress` whenever the text changes, and otherwise at most every half
second, so a cancel is noticed quickly while files are being copied.

### `ask`: a question for the person

```json
{"id": 20, "op": "ask", "title": "Sync",
 "text": "These playlists were deleted on this phone:\n\n• Road Trip\n\nDelete them from the library too? ...",
 "choices": [["delete", "Delete Playlists", "destructive"], ["keep", "Keep Playlists", "normal"]],
 "default": "keep",
 "details": ["optional lines for a Show Details list"]}
```

Show a dialog with the text and one button per choice (`destructive` in the
app's warning style), and answer `{"id": 20, "ok": true, "choice": "keep"}`.
Back, or tapping outside the dialog, chooses `default`. LuxTunes asks the
same questions it asks on the computer for a USB sync:

- the first sync that takes items off the phone (or a very large removal),
  with the items in `details` (choices `sync` and `cancel`);
- playlists deleted on the phone: delete them in the library too? (`delete`,
  `keep`);
- the library renamed on the phone: use the new name? (`use`, `keep`).

### `done`: the end

```json
{"id": 30, "op": "done", "added": 40, "removed": 3, "cancelled": false,
 "problems": ["optional lines, in words for the person"]}
```

Answer `{"id": 30, "ok": true}`, then close the connection: a connection is
never left open longer than needed. Show the result and take in the new
library database. To sync again, the person taps Sync Now again, and a new
connection starts. The computer treats the connection ending after `done` as
a normal end, the same as an Eject. (Connect Only is different: the phone
stays connected until LuxTunes sends `bye` or the person taps Disconnect.)

## 6. After a sync

The files the sync leaves are the same as over USB (the library database,
the playlists, `changes.json`, the sync record), so the app reads them the
same way it does after a USB sync.
