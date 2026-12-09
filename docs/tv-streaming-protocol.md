# TV streaming protocol, version 1

How the LuxTunes TV app pairs with LuxTunes on a computer and plays its library over the
home network. The computer's side is `src/luxtunes/core/tv_streaming.py`. Example names
are made up.

## 0. Ground rules

- Only the TV app streams. The phone app has none of this code, and the computer refuses
  to pair a certificate it knows as a phone's (from Wi-Fi sync). Paired TVs and paired
  phones are kept apart: a TV is never accepted for Wi-Fi sync, nor a phone for streaming.
- The computer listens only while **TV Streaming** is on (Preferences → Network) and
  LuxTunes is open: the streaming port when a TV is paired and the computer is on the
  network where a TV was paired, and the pairing port only while **Pair a TV…** is open
  with a code that is still valid.
- The TV never listens and never searches the network. It connects only to pair, or while
  the app is open with a paired computer.
- Addresses: IPv4, private (10/8, 172.16/12, 192.168/16) or link-local (169.254/16) only.
  Each side refuses any other address, and the TV never looks up a name.
- TLS 1.3 only. Each side has a self-signed certificate, and each pins the other's by its
  SHA-256 fingerprint (of the DER bytes, lowercase hex).
- HTTP/1.1 inside the TLS connection, with JSON bodies (UTF-8), except media and artwork.
  The computer may answer JSON with `Content-Encoding: gzip` when the request sends
  `Accept-Encoding: gzip`.
- No accounts, and nothing goes to the internet.

## 1. Ports

| What | Port | Open when |
|---|---|---|
| Streaming | 52790 by default | TV Streaming is on and a TV is paired |
| Pairing | the streaming port + 1 (52791) | Pair a TV… is open, until its code is used, cancelled, or expires |

When the streaming port is not 52790, the computer shows its address with the port
("192.168.1.20:52800"), and the TV pairs on the port after it.

## 2. Keys

- **TV:** an EC P-256 key made once in Android Keystore. It never leaves the key storage.
  A self-signed certificate for it, valid for ten years.
- **Computer:** its own key and self-signed certificate (the one Wi-Fi sync uses).

## 3. Pairing with a one-time code

**On the computer, Pair a TV…** shows:
- the computer's name and address ("Example PC · 192.168.1.20");
- a one-time code: 10 characters of Crockford's Base32 alphabet
  (`0123456789ABCDEFGHJKMNPQRSTVWXYZ`), shown in two groups (`7K3QD-XM92A`);
- how long the code lasts: 5 minutes. It works for one TV.

**On the TV, Pair with a Computer** asks for the address and the code. The code may be
typed in any case; spaces and dashes are ignored; O counts as 0, and I and L count as 1.
The result must be exactly 10 characters of the alphabet.

**The exchange.** The TV connects to `https://<address>:<pairing port>/` with TLS 1.3,
without a certificate of its own on this port. It accepts the certificate the computer
shows, and remembers its fingerprint `fp_computer`.

1. `POST /tv/v1/pair/start`
   ```json
   {"protocol": 1,
    "tv": {"id": "<32 lowercase hex: a random id made once on the TV>", "name": "Living Room TV"},
    "certificate": "<the TV's certificate, PEM>",
    "nonce": "<16 random bytes, Base64>"}
   ```
   Answer (200):
   ```json
   {"pairing": "<16 random bytes, Base64>", "nonce": "<16 random bytes, Base64>",
    "salt": "<16 random bytes, Base64>", "iterations": 100000}
   ```
   This answer says nothing about the computer: its name comes only with its proof, in
   step 3, after the TV has proved it has the code.
   Other answers: 409 `{"error": "not pairing"}` (no valid code); 400 `{"error": "protocol",
   "protocol": 1}`; 400 `{"error": "unreadable"}` or `{"error": "certificate"}`;
   403 `{"error": "not a tv"}` (a certificate known as a phone's).
   One pairing is in progress at a time: a new start replaces the one before.

2. Both sides work out:
   - `K = PBKDF2-HMAC-SHA256(normalized code as ASCII, salt, iterations, 32 bytes)`
   - `fp_tv` = the fingerprint of the certificate sent in step 1
   - `T` = the ASCII text `luxtunes-tv-pair-1`, then `fp_computer` (ASCII hex), then
     `fp_tv` (ASCII hex), then the TV's nonce bytes, then the computer's nonce bytes
   - `proof_tv = HMAC-SHA256(K, "tv" + T)` and `proof_computer = HMAC-SHA256(K, "computer" + T)`

   The computer uses its own certificate's fingerprint as `fp_computer`, so a proof made
   for any other certificate does not match.

3. `POST /tv/v1/pair/finish`
   ```json
   {"pairing": "<from step 1>", "proof": "<proof_tv, Base64>"}
   ```
   - Right: 200 `{"proof": "<proof_computer, Base64>", "computer": "Example PC",
     "port": 52790}`. The computer keeps the TV (id, name, certificate, and the network it
     paired on), and the code and the pairing port close.
   - Wrong: 403 `{"error": "code", "tries_left": 3}`. Wrong tries count against the code,
     across all pairings: after the fifth, 403 `{"error": "cancelled"}`, and a new code is
     needed.
   - Out of time, replaced, or unknown: 410 `{"error": "expired"}`.

4. The TV checks `proof_computer`. Only if it matches does it keep the computer: its name,
   address, streaming port, and `fp_computer`. Otherwise it keeps nothing.

**Example, to check an implementation** (1,000 rounds): code `7K3QDXM92A`, salt bytes 0 to
15, `fp_computer` = 64 × `a`, `fp_tv` = 64 × `b`, TV nonce 16 bytes of 1, computer nonce 16
bytes of 2. Then
K = `d8e2f7e2af0bc397963f6bcc700cae14810e7dbcf81c72e7568c6c86d228ddb4`,
proof_tv = `35dc5bd7d40fe985c0fd78669d08dd4dcfd24617d4ff70d7fda83d763bc57137`, and
proof_computer = `4f2b4015f273bb59889c263096605b98313c468db03d6064dc027fdb2de85d38`.

**Security.** The code never crosses the network. A captured proof only helps someone who
already has the code; finding the code from one means trying up to 2^50 codes at 100,000
PBKDF2 rounds each, and the code is useless once it expires. Guessing online gets five tries.
The computer sends its proof only after the TV's checks out.

**Forgetting.** On the TV, Settings → Forget This Computer deletes what it kept. On the
computer, Preferences → Network lists the paired TVs, each with Forget; a forgotten TV's next
request gets 403 `{"error": "not paired"}`, and new connections from it fail the TLS
handshake. The TV then says the computer no longer knows it, and offers to pair again.

## 4. Streaming

`https://<address>:<streaming port>/` with TLS 1.3. The computer requires a client
certificate and accepts only a paired TV's. The TV accepts only `fp_computer`.

| Request | Answer |
|---|---|
| `GET /tv/v1/hello` | `{"protocol": 1, "computer": "Example PC", "library": "Our Music", "app": "LuxTunes 1.0", "features": ["playlists", "playlist_edits"]}` |
| `GET /tv/v1/library?since=<version>` | see below |
| `GET /tv/v1/art/<item id>?size=512` | the item's artwork, JPEG or PNG, at most `size` pixels on its longer side (64 to 2048); 404 when it has none |
| `GET /tv/v1/media/<item id>` | the file as it is, with `Accept-Ranges: bytes`, a single `Range` (206), and its `Content-Type`; 416 for a range outside the file |
| `POST /tv/v1/events` | `{"accepted": 3}` |
| `POST /tv/v1/log` | `{"saved": true}` (with the `log` feature; see below) |

**The library.** `{"version": "<text>", "unchanged": false, "items": [...],
"playlists": [...], "folders": [...]}`. With `since` equal to the current version, the
answer is just `{"version": "<the same>", "unchanged": true}`. The version changes whenever
anything in the answer would.

- **Items:** `id` (the item's persistent id), `artwork` (true unless it is known to have
  none), and the same fields as the phone's `library.db` tracks table (see
  `docs/android-library-format.md`): `media_kind`, `name`, `artist`, `album_artist`,
  `album`, `genre`, `year`, `track_number`, `disc_number`, `total_time`, `rating`,
  `play_count`, `play_date`, `bookmarkable`, `bookmark_time`, `show`, `season`,
  `episode_number`, the sort names, and the rest. There are no file paths.
- **Sponsor segments:** a podcast episode in which LuxTunes found sponsor segments also
  has `"sponsor_segments": [[61000, 121500], [1800000, 1830000]]`, each a start and end in
  milliseconds from the start of the episode, in order. The TV never looks for them
  itself. A TV that skips them (a setting on the TV, on by default) jumps to the end of a
  segment when playback reaches it, once per segment each time the episode is played; a
  segment the viewer seeks into plays. New segments arrive with the next library version.
- **Gapless albums:** `part_of_gapless_album` is 1 for a song marked "Part of a gapless
  album". A TV that crossfades does not crossfade from such a song into the next song of
  the same album (same `album` and album artist, ignoring case) when that one is marked
  too; it starts it the moment the first ends.
- **Playlists:** `{"id", "name", "smart": true/false, "folder": "<folder id or null>",
  "items": ["<item id>", ...]}`, items in order. Smart playlists come as their current items.
  The library's own sections (Music, Movies, TV Shows, and the like, from an imported
  library) are not playlists and are left out.
- **Folders:** `{"id", "name", "parent": "<folder id or null>"}`.

**Events,** sent as they happen, and kept on the TV and sent later when the computer cannot
be reached (up to 500 per request):
```json
{"events": [
  {"event": "<16 random bytes, Base64>", "id": "<item id>", "type": "play", "at": "2026-12-05T20:15:00Z"},
  {"event": "...", "id": "<item id>", "type": "skip", "at": "..."},
  {"event": "...", "id": "<item id>", "type": "position", "at": "...", "ms": 412000},
  {"event": "...", "id": "<item id>", "type": "rating", "at": "...", "rating": 80}
]}
```
- `event` makes each one count once: a repeat (after a lost answer) is accepted again but
  not counted twice.
- `at` is UTC; a time in the future counts as now. `ms` is a whole number of milliseconds
  (at most the item's length); `rating` is 0 to 100 (20 per star). A place is kept only for
  items that remember their place (`bookmarkable`).
- `accepted` counts the events that were usable, repeats included; the TV may forget those.
  An unusable event is left out of the count and ignored.

**Features.** `hello` lists what this computer accepts beyond the events above. A TV sends
an event type only when its feature is listed; an older LuxTunes lists none.

- `playlists`: `playlist_create` and `playlist_add`.
- `playlist_edits` (with `playlists`): `playlist_rename`, `playlist_delete`, and
  `playlist_remove`.
- `log`: `POST /tv/v1/log` with `{"text": "<the TV's log>"}` (at most 1,000,000
  characters). The TV sends it only when the viewer chooses to (for example, Settings →
  Send Log to Computer), with personal details already taken out. The computer keeps the
  newest one from each TV as "TV log - <TV name>.txt" beside its sync logs, where Help →
  Report a Problem… includes it. Anything else is answered with 400.

**Playlist events,** in the same requests as the others:
```json
{"event": "...", "type": "playlist_create", "at": "...", "playlist": "9F8E7D6C5B4A3921",
 "name": "Friday Night", "items": ["<item id>", "..."]}
{"event": "...", "type": "playlist_add", "at": "...", "playlist": "9F8E7D6C5B4A3921",
 "items": ["<item id>", "..."]}
{"event": "...", "type": "playlist_rename", "at": "...", "playlist": "9F8E7D6C5B4A3921",
 "name": "Harbor Lights Mix"}
{"event": "...", "type": "playlist_delete", "at": "...", "playlist": "9F8E7D6C5B4A3921"}
{"event": "...", "type": "playlist_remove", "at": "...", "playlist": "9F8E7D6C5B4A3921",
 "position": 4, "item": "<item id>"}
```
- `playlist` is a playlist's `id` from the library (16 hex digits, any case). For
  `playlist_create` the TV makes a new one; if it is already taken, the computer uses another,
  and the TV gets it with the next library.
- `name`: 1 to 100 characters once spaces at either end are trimmed (control characters are
  left out). Two playlists may share a name.
- `playlist_create` makes a plain playlist at the top level with `items` in order (`items`
  may be left out for an empty one). `playlist_add` appends `items` to the end of a plain
  playlist; a song already in it may be added again. Item ids the library does not have are
  skipped.
- `playlist_rename` and `playlist_delete` work on plain and smart playlists. Deleting a
  playlist keeps its songs in the library.
- `playlist_remove` takes one song out of a plain playlist: the entry at `position` (from 0)
  if it holds `item`, otherwise the first entry with `item`.
- Folders are never changed, and smart playlists never get songs added or removed.
- Events are applied in the order they come, across requests, so a `playlist_add` or
  `playlist_delete` may follow the `playlist_create` of the same playlist in one request.
  They are applied within a moment of the answer; the library's `version` then changes.
- `accepted` counts a playlist event when its form is right. Whether its playlist can be
  changed (it exists, it is not a folder, it is not smart for `playlist_add` and
  `playlist_remove`, the song is in it) is decided when it is applied, and an event that cannot
  be used then is ignored.

**Errors:** 403 `{"error": "not paired"}`; 404 `{"error": "unknown"}` for an unknown item or
request, `{"error": "missing"}` when the item's file cannot be found, `{"error": "no
artwork"}`; 413 `{"error": "too large"}`; 400 `{"error": "unreadable"}`.

**Limits:** request bodies of at most 16 KB (pairing) and 1 MB (events); a connection
unused for 60 seconds is closed; at most 16 connections at once.

**Not reachable:** the TV shows "Cannot reach “Example PC”." with "Open LuxTunes on it, and
check that TV Streaming is on in Preferences → Network.", and **Try Again** and **Choose
Another Computer**.
