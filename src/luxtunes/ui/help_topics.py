"""The short guides in Help → LuxTunes Help: (title, what it's about, the guide).

Each guide is a few lines of simple HTML. Keep them short, friendly, and true to
the menus as they are; update a guide when its feature changes.
"""

GUIDES = [
    ("Getting started", "Bring your music in", """
<p>LuxTunes keeps your music, movies, TV shows, podcasts, and audiobooks in one library.</p>
<ul>
<li><b>Coming from iTunes?</b> Choose <b>File → Library → Import iTunes Library…</b>, pick
your <i>iTunes Music Library.xml</i>, then your <i>iTunes Media</i> folder. Songs, ratings,
play counts, and playlists (smart ones too) come along. LuxTunes then asks whether to
<b>move</b> the files into your LuxTunes Media folder, <b>leave</b> them in the iTunes Media
folder, or <b>copy</b> them in, and sets <i>Keep LuxTunes Media folder organized</i> and
<i>Move files instead of copying them</i> to match. Moving or copying shows its progress at
the bottom right; if it is stopped, every song still plays from wherever its file is.</li>
<li><b>Adding files:</b> <b>File → Add File to Library…</b> (Ctrl+O) or <b>Add Folder to
Library…</b>. The progress shows at the bottom right, with ✕ to stop.</li>
<li>Short messages show at the bottom right for a few seconds; click one to see the totals
again. The <b>↑</b> beside them lists recent messages.</li>
<li>What you add is copied into your LuxTunes Media folder, so your whole library is in one
place. The originals stay where they were. (To leave songs where they are instead, see
<i>Your LuxTunes Media folder</i>.)</li>
</ul>"""),

    ("The window", "What's where", """
<ul>
<li><b>Top left:</b> the playlists button (Ctrl+P shows or hides the playlists), then
<b>Devices</b> while an iPod, phone, or CD is plugged in (or Wi-Fi sync is on). Each device
has a button beside it when there is room; otherwise Devices lists them. A TV playing from
this computer shows there too. While a device syncs or a CD imports, its progress shows
there instead, with ✕ to stop it.</li>
<li><b>Top middle:</b> the library's sections as tabs: Music, Movies, TV Shows, Podcasts, and
Audiobooks.</li>
<li><b>Top right:</b> the views (List, Album, Grid, Carousel) and the search box.</li>
<li><b>Under the list:</b> the screen's own buttons, if it has any (Podcasts, Radio Mix,
a CD, Up Next), and <b>Display All</b> while Display Duplicates or Display Missing shows only
some songs. An iPod's or phone's buttons (<b>Sync</b>, <b>Eject</b>, and ⋯) are at the bottom
of its page.</li>
<li><b>Bottom:</b> the album art and the song playing (click its artist or album to go
there); shuffle, the playback buttons, and repeat; then <b>Up Next</b>, <b>Radio Mix</b>, the
sleep timer's moon, and the <b>Equalizer</b> beside the volume. Under them are the totals for
what's on screen, or what LuxTunes is busy with (with ✕ to stop it). The <b>↑</b> beside
them lists what is running now and the latest messages in full; drag the grip at its top left
to make the list bigger.</li>
<li><b>The album art:</b> click it for the Pop-Out Player. The arrow in its corner (or
<b>View → Large Artwork</b>, Ctrl+G) shows it large, above the playlists; the arrow on the
large art makes it small again. The art shows the song you last clicked or the song that just
started.</li>
</ul>"""),

    ("Playing music", "Play, shuffle, repeat, and Up Next", """
<ul>
<li>Double-click a song, or select it and press <b>Enter</b>. <b>Space</b> plays and
pauses. <b>Ctrl+→</b> and <b>Ctrl+←</b> go to the next or previous song, and <b>Ctrl+L</b>
(or a click on the playing song's name, beside the album art) shows the song that's playing,
in the list it's playing from. A folded folder that list is in opens.</li>
<li>Drag the position bar to move within a song: it jumps when you let go. Let go at the
very end and the song counts as played once, and the next one starts.</li>
<li><b>Shuffle</b> and <b>Repeat</b> are beside the playback buttons, with a dot under them
while they're on. Repeat goes Off → All → One. LuxTunes remembers both.</li>
<li>Shuffle spreads things out: an album or artist you just heard waits a while before it
comes back, and songs you heard in the last couple of days come last.</li>
<li>Searching while a list plays leaves what plays next alone, so you can search and edit while
the music carries on. To have what plays next follow the search instead, tick <b>Playback
follows search</b> in Preferences → Playback.</li>
<li><b>Up Next:</b> right-click songs → <b>Add to Queue</b> (plays them next) or <b>Add to
End of Queue</b>. You can also drag songs onto the <b>Up Next</b> button. When the queue is
done, LuxTunes carries on where you were.</li>
<li>The song that's playing is shown in the accent color, with a speaker beside its
name.</li>
<li>When the playing song is selected (you played it, pressed play, or used Ctrl+L), the
selection moves along to each next song and the list scrolls with it. Select another song
and the list stays where it is as the songs change; press play or Ctrl+L to follow again.</li>
</ul>"""),

    ("Radio Mix", "Endless mixes of related songs", """
<ul>
<li>Right-click a song → <b>Start Radio Mix</b> → <b>From This Song</b>, <b>From This
Album</b>, or <b>From This Artist</b>. A mix of related songs from your library starts playing.
Its button is at the bottom, beside the volume.</li>
<li>Songs are matched by genre (LuxTunes knows how about 3,300 genres relate), helped by your
playlists, plays, and ratings. A song with no genre counts as having its artist's usual
genre.</li>
<li>The mix keeps adding songs as it plays, so it never runs out. It starts empty each time
LuxTunes opens, unless you keep it: click <b>Save Mix</b>.</li>
<li>Saved mixes are listed under <b>RADIO MIXES</b> in the sidebar. Choose one to go back to
its songs; it keeps growing from there. Right-click one to rename or delete it. Saved mixes
sync with the LuxTunes app on your phone.</li>
<li>Beside each song, <b>♥</b> likes it for mixes like this one, and <b>⊘</b> skips it and
keeps it off them. Click again to undo.</li>
<li>Under the mix: <b>Save Mix</b>; <b>Refresh</b> (a new mix); <b>Discover</b>
(favors songs you rarely play); and <b>Likes &amp; Dislikes…</b>, which lists every song
you've liked or disliked.</li>
</ul>"""),

    ("Mini Player and Pop-Out Player", "Smaller ways to see what's playing", """
<ul>
<li><b>View → Mini Player</b> (Ctrl+Shift+M) hides the main window and shows a small player.
Click its arrows button, or close it, to get the main window back. It stays on top of other
windows unless you turn that off in <b>Edit → Preferences… → Playback</b>.</li>
<li><b>View → Pop-Out Player</b>, or a click on the album art, shows the art large in its own
window. Move the pointer over it for the controls, and drag a corner to resize it.</li>
<li><b>Lyrics</b> in the Pop-Out Player shows the lyrics over the art. Timed lyrics highlight
the line being sung.</li>
<li>No lyrics? Right-click songs → <b>Get Lyrics Online…</b> (also in the File menu) to fetch
them from LRCLIB, a free lyrics library. If some of the songs already have lyrics, LuxTunes always asks first:
replace them, or skip those songs.</li>
<li><b>Fixing lyrics or their timing:</b> Get Info → <b>Lyrics</b>. Type or paste the words on
the left. On the right is the time each line is sung (minutes:seconds, like 01:23 or
01:23.45): click one to change it, and press Enter to go on to the next line. Lines without a
time are simply not highlighted.</li>
<li>To see a song's art without playing it, right-click the art → <b>View Full Size Album
Art</b>.</li>
</ul>"""),

    ("Appearance", "Styles and colors (View → Appearance…)", """
<ul>
<li><b>View → Appearance…</b> has three styles, as in the LuxTunes app for Android:
<b>Dark</b>, <b>Material</b> (the one LuxTunes starts with), and <b>Light</b>.</li>
<li>Each style has a <b>background</b>, <b>text</b>, and <b>accent</b> color. Click one to
change it. Everything else is mixed from those three, so text stays readable. Right-click a
style to put its colors back.</li>
<li><b>Auto Accent</b> takes the accent from the playing song's album art, when the art has a
color that stands out.</li>
<li>On Linux, LuxTunes draws its own title bar in the style's colors. Untick <i>LuxTunes' own
title bar</i> to use your desktop's (from the next start).</li>
</ul>"""),

    ("Sleep timer", "Stop the music after a while", """
<ul>
<li>Click the moon beside the volume, or choose <b>Controls → Sleep Timer…</b>
(Ctrl+Shift+S). Pick 15, 30, or 60 minutes, or 2, 4, or 8 hours. Each shows when the music
would stop.</li>
<li>While it runs, the moon is lit and shows the time left. Click it to turn the timer
off.</li>
<li>At the end the music fades out and pauses.</li>
</ul>"""),

    ("Crossfade and Sound Check", "Edit → Preferences… → Playback", """
<ul>
<li>Songs play one after another with no gap between them.</li>
<li><b>Crossfade songs</b> (1 to 15 seconds): the next song fades in as the current one
fades out instead. Songs of an album marked <b>Part of a gapless album</b> (in Get Info,
under Options) still play straight on into each other, so live albums and mixes are not
faded.</li>
<li><b>Sound Check</b> plays songs at about the same volume. The first time, LuxTunes checks
your songs in the background.</li>
<li>None of these apply to movies and TV shows, or while Repeat One is on.</li>
</ul>"""),

    ("Playlists", "Make and fill your own lists", """
<ul>
<li>Smart playlists have their own section at the top of the sidebar, <b>SMART
PLAYLISTS</b>, and saved Radio Mixes theirs at the bottom, <b>RADIO MIXES</b>. Click one of
these headings to hide its list (a ▸ shows it's hidden), and again to show it.</li>
<li>The bolt beside <b>SMART PLAYLISTS</b> makes a new smart playlist; the buttons beside
<b>PLAYLISTS</b> make a new playlist (<b>+</b>) or playlist folder (the folder). They're
also in the File menu: <b>New Playlist</b> (Ctrl+N), <b>New Playlist from Selection</b>
(Ctrl+Shift+N), <b>New Smart Playlist…</b>, and <b>New Playlist Folder</b>. If the
playlists are hidden, they open.</li>
<li>Drag songs onto a playlist, right-click → <b>Add to Playlist</b>, or copy and paste
them. If some are already in it, LuxTunes asks whether to add them again.</li>
<li><b>Folders:</b> drag a playlist onto a folder to put it inside, and onto
<b>PLAYLISTS</b> to take it out again (a smart playlist in a folder stays in it). Click a
folder to fold it away or open it. Click its name a second time to rename it, or right-click
it to rename or delete it; deleting a folder keeps its playlists.</li>
<li>Double-click a playlist to rename it. Deleting a playlist never deletes its songs.</li>
</ul>"""),

    ("Smart playlists", "Lists that fill themselves", """
<p>A smart playlist follows rules, like "Rating is 5 stars" or "Date Added in the last
2 months", and keeps itself up to date.</p>
<ul>
<li><b>File → New Smart Playlist…</b> (Ctrl+Alt+N). To change one, select it and choose
<b>File → Edit Smart Playlist…</b>.</li>
<li>Its rules decide what's in it, so you can't drag or paste songs into it.</li>
</ul>"""),

    ("Cut, copy, paste, and undo", "The Edit menu", """
<ul>
<li><b>Copy</b> (Ctrl+C) and <b>Paste</b> (Ctrl+V) songs into a playlist or Up Next.
<b>Cut</b> (Ctrl+X) and paste moves them from one playlist to another.</li>
<li>To move songs to another section, drag them onto its tab (Podcasts, say), or cut and
paste them there. Copying and pasting into Podcasts or Audiobooks makes a second copy of the
file instead.</li>
<li>Movies and TV Shows take only videos; Podcasts and Audiobooks take only audio. Music
takes both songs and music videos.</li>
<li><b>Undo</b> (Ctrl+Z) and <b>Redo</b> (Ctrl+Shift+Z) work for playlist changes, moves,
pasted copies, and songs removed from the library. Files moved to the Trash have to be
brought back from the Trash.</li>
</ul>"""),

    ("Get Info", "Edit a song's details", """
<ul>
<li>Select songs and press <b>Ctrl+I</b> (or right-click → <b>Get Info</b>). Changes are
written into the files too.</li>
<li><b>Info</b> has the name, artist, album, genre, and more. <b>Lyrics</b> and
<b>Artwork</b> take what you type, paste, or choose. <b>Options</b> has the volume, equalizer
preset, media kind, start and stop times, and more. <b>Video</b> has the show, season, and
episode.</li>
<li>Names already in your library are suggested as you type. <b>Genre</b> also suggests
LuxTunes' list of about 3,300 genres.</li>
<li><b>Genre</b>, <b>Artists</b>, and <b>Featured Artist</b> can hold several names. Type one
and press <b>Enter</b> to add it; click its ✕ to remove it.</li>
<li><b>Artists</b> is for a song by several artists: Artist stays as you want it shown
(<i>Lümen &amp; Grayfield</i>), and Artists lists each one, so the song shows under both in
Grid → Artists and Radio Mix.</li>
<li>With several songs selected, only the fields you change are applied (a whole season of
episodes at once, say). To edit several albums, Ctrl-click or Shift-click their covers in
Album List or their tiles in Grid.</li>
<li>Right-click → <b>Get Track Info Online…</b> (also in the File menu) looks songs up on
MusicBrainz and lists every suggested change, and missing covers, for you to tick before
anything changes. The boxes above the list tick a change for every song at once.</li>
<li><b>Missing album covers:</b> right-click songs → <b>Get Album Artwork…</b>, or choose
<b>File → Get Album Artwork…</b> with nothing selected to look for every song without one.
Covers come from the Cover Art Archive, found by album name, and you tick the ones to keep.
You can also paste or drag a picture onto Get Info's Artwork tab.</li>
</ul>"""),

    ("Movies, TV Shows, Podcasts, Audiobooks", "The library's sections", """
<ul>
<li>Each section is a tab at the top left. Choose which ones show in <b>Edit →
Preferences… → General</b>.</li>
<li>Videos you add go to <b>Movies</b>. To make one a TV episode, drag it onto the <b>TV
Shows</b> tab, or change Get Info → Options → Media Kind.</li>
<li>Movies play inside the window. Press <b>F</b> for full screen and <b>Esc</b> to leave
it.</li>
<li>Podcasts, audiobooks, movies, and TV shows remember where you stopped (songs always
start at the beginning). To turn this off for one, untick Get Info → Options → Remember
playback position. The <b>Progress</b> column shows how far in you are ("40%") or
"Played".</li>
<li>In Album view, each album shows its total length, and for podcasts, movies, TV shows, and
audiobooks, how much space it takes.</li>
</ul>"""),

    ("Your LuxTunes Media folder", "Where your files live", """
<ul>
<li>With <b>Keep LuxTunes Media folder organized</b> on (Preferences → Advanced; it's on at
first), what you add is copied into the media folder and filed as Artist / Album / Song,
following your edits. Turn on <b>Move files instead of copying them</b> to move them
there.</li>
<li>Turn it off to use a folder just as it is, such as a shared drive. Songs you add then
stay where they are.</li>
<li><b>Moved the folder to another drive?</b> Change its location in Preferences →
Advanced, and LuxTunes finds the songs there.</li>
<li><b>File → Library → Organize Library…</b> tidies everything at once.</li>
<li><b>Backups:</b> once a week LuxTunes saves a copy of your library (ratings, plays,
playlists) and keeps the last four. <b>File → Library → Restore from Backup…</b> goes back
to one. It first saves your library as it is now, so you can change your mind.</li>
<li><b>Moving to another computer:</b> copy the <i>LuxTunes Media</i> folder and your
library file (<i>library.db</i>) over. Then choose <b>File → Library → Import LuxTunes
Library…</b> and pick the library file.</li>
</ul>"""),

    ("CDs", "Import CDs, and burn playlists to CDs", """
<ul>
<li>Insert a CD: it appears in <b>Devices</b>. What happens next is set in Preferences →
General (<i>Ask to Import CD</i>, for example).</li>
<li>LuxTunes asks before looking up the CD's track names online (unless Preferences →
Network allows it).</li>
<li>Choose the format (MP3, AAC, Apple Lossless, AIFF, or WAV) with <b>Import
Settings…</b> in Preferences.</li>
<li><b>Burning (Linux):</b> right-click a playlist and choose <b>Burn Playlist to Disc</b>
to make an audio CD of its checked songs, with a 2-second gap between them. Put a blank CD-R
in the drive first. It needs cdrskin (<code>sudo apt install cdrskin</code>).</li>
</ul>"""),

    ("Converting files", "MP3, AAC, and iPod versions", """
<ul>
<li>Right-click songs → <b>Create MP3 Version</b> or <b>Create AAC Version</b>. The new file
is made beside the original, never at a higher bit rate than an MP3 or AAC original. For
videos, <b>Create iPod Version</b>.</li>
<li><b>Delete original after conversion</b> (Preferences → Advanced) moves the original to
the Trash and puts the new version in its place, with its plays, rating, and
playlists.</li>
<li><b>No need to convert for an iPod:</b> songs it can't play (FLAC, Ogg, Opus) are
converted as they sync. Phones play FLAC as it is.</li>
<li><b>Videos are not converted as they sync.</b> An iPod plays videos up to 640×480. If you
tick a larger one on the iPod's Movies or TV Shows tab, LuxTunes says so and marks it with a
yellow !. Make an iPod version of it, and tick that instead.</li>
<li>Converting uses FFmpeg. It comes with the LuxTunes AppImage, the Windows installer, and
the Mac app; otherwise install it (<code>sudo apt install ffmpeg</code>).</li>
</ul>"""),

    ("Equalizer", "Shape the sound", """
<ul>
<li><b>View → Show Equalizer</b> (Ctrl+T), or the equalizer button beside the volume (lit
while it's on). Tick <b>On</b>, then pick a preset or move the sliders. Double-click a slider
to reset it.</li>
<li><b>Make Preset…</b> saves the sliders under a name; <b>Edit List…</b> renames or deletes
presets.</li>
<li>A song can have its own preset: Get Info → Options → Equalizer Preset.</li>
<li>Your equalizer goes to your phone when you sync it.</li>
</ul>"""),

    ("Syncing an iPod", "Put your music on an iPod", """
<ul>
<li>Plug the iPod in: it appears in <b>Devices</b>. Choose what to sync on its tabs (Music,
Movies, Podcasts, Audiobooks, Photos…), then click <b>Sync</b>.</li>
<li>Click anywhere on a row to tick it. The search box filters the list you're looking at,
and the box beside each list's title ticks everything in it. <b>Show selected</b> shows just
the ticked rows.</li>
<li>Works with the iPod classic, mini, shuffle, nano (1st to 7th generation), and the
original iPods, not the iPod touch. An iPod nano 5th generation must have been synced with
iTunes once.</li>
<li>Play counts and ratings from the iPod come back to your library.</li>
<li><b>Gapless playback:</b> MP3 and AAC songs go over with the details the iPod needs to
play them back to back with no gap. An MP3 has them only if its encoder wrote them (LAME and
FFmpeg do). Songs already on the iPod get them on the next sync.</li>
<li><b>An iPod from another computer?</b> LuxTunes offers to copy its songs into your
library. Do this before syncing, since a sync removes songs that aren't in your library. To
do it later: <b>⋯</b> at the bottom right of the iPod's page → <b>Add Songs to
Library…</b>. Songs on the iPod that are already in your library (same name, artist, album,
and length) are kept by the next sync, not copied again. Song files put on the iPod by other
software, which its song list does not
include, are offered too. Songs that are left out, and why, are listed in the log of the
check (<b>Help → Show Sync Logs</b>).</li>
<li>While it syncs, <b>Sync</b> becomes <b>Stop Sync</b>. Click <b>Eject</b> before unplugging
the iPod.</li>
<li><b>Format iPod…</b> (on its Summary) empties the iPod's songs, videos, and playlists, as
if it had just been restored. Your library doesn't change.</li>
<li><b>Restore from Firmware…</b> puts Apple's iPod software back on older iPods (up to the
5.5th generation, the iPod photo, mini, and nano 1st generation). It shows where to download
the firmware and checks the file before using it.</li>
<li><b>iPod details (Linux):</b> an iPod classic or nano gives its serial number, software
version, and exact generation only when asked over USB, which needs your administrator
password. LuxTunes offers, the first time such an iPod is plugged in, to set up a small
helper for this, once. It only reads these details when an iPod is plugged in. It is
optional; without it, LuxTunes may not know an iPod's generation, and Restore from Firmware
may recommend the wrong firmware. To set it up later, click <b>Get Details…</b> on the
iPod's Summary. Removing LuxTunes removes it too.</li>
<li><b>Rockbox on the iPod too?</b> One sync serves both. With <b>Make songs and playlists
work in Rockbox too</b> on, LuxTunes also copies your playlists and the songs' details for
Rockbox, and adds Rockbox plays to your library (with its Last.fm scrobbler plugin on).
In Rockbox, browse with the <b>Database</b> menu, and update the database after each
sync. The first sync of an iPod classic or a nano needs Apple's software (or Disk Mode)
running on the iPod, not Rockbox: it gives the iPod's ID that its song list is signed with,
and LuxTunes saves it on the iPod for the syncs after that, which can be done while Rockbox
runs.</li>
<li><b>FLAC, Ogg, and Opus in Rockbox:</b> Apple's software cannot play these, so they are
converted as they sync. Tick <b>Copy FLAC, Ogg, and Opus songs as they are, for Rockbox
only</b> to copy them unchanged into the <i>Rockbox Music</i> folder instead. They then play
in Rockbox but not in Apple's software, and take more space.</li>
<li><b>RepriseOS</b> uses Apple's song list, so a sync works the same as for Apple's
software.</li>
</ul>"""),

    ("Syncing an Android phone", "Put your music on your phone", """
<ul>
<li>Unlock the phone, plug it in, and choose <b>File transfer</b> in its USB notification. It
appears in <b>Devices</b>.</li>
<li><b>On a Mac:</b> only one app can use the phone at a time. If LuxTunes says another app is
using it, quit Image Capture, Photos, and Android File Transfer, then unplug the phone and
plug it in again.</li>
<li>Choose internal storage or an SD card and what to sync, then click <b>Sync</b>.
Everything goes in one <i>LuxTunes</i> folder that any music player can use.</li>
<li>With the LuxTunes app for Android on the phone, plays, ratings, playlists, places in
podcasts and audiobooks, and the equalizer come back at the next sync. Songs you add on the
phone are copied into your library.</li>
<li><b>Over Wi-Fi:</b> tick <i>Sync phones over Wi-Fi</i> in Preferences → Network. Then tick
<b>Sync this phone over Wi-Fi</b> on the phone's Summary and sync once by cable to pair it.
After that, while LuxTunes is open, use the app's <b>Wi-Fi Sync</b> screen: <b>Sync Now</b>
syncs from the phone, and <b>Connect Only</b> lets you sync from LuxTunes. <b>Devices →
Network Device</b> lists paired
phones, and if your computer has a firewall, it shows how to let them in.</li>
<li>While it syncs, <b>Sync</b> becomes <b>Stop Sync</b>. What's already copied stays, and the
next sync carries on.</li>
<li>Keep the phone unlocked with its screen on during a big sync: some phones slow down when
the screen turns off.</li>
<li>If a sync keeps failing on an SD card, the card may be worn out. Try the phone's internal
storage instead.</li>
<li>Each sync keeps a log. <b>Help → Show Sync Logs</b> opens the folder.</li>
</ul>"""),

    ("Streaming to a TV", "Play your library on the LuxTunes TV app", """
<ul>
<li>The LuxTunes TV app on an Android TV or Google TV box plays your library from this
computer over your home network, while LuxTunes is open.</li>
<li>Tick <i>Stream to TVs on your network</i> in <b>Preferences → Network</b>, click
<b>Pair a TV…</b>, and type the address and code it shows into the TV app. The code works
once, for 5 minutes.</li>
<li>If this computer's firewall is on, Pair a TV… shows the command that lets TVs in, with
<b>Copy</b>.</li>
<li>Plays, ratings, places, and playlists made on the TV come back to your library. While a
TV is playing, its name shows at the top left, beside Devices.</li>
<li>Only paired TVs can stream; phones cannot. To stop a TV, click <b>Forget</b> beside it
in Preferences → Network.</li>
</ul>"""),

    ("Home Library", "Keep every song on one computer at home", """
<p>One computer at home can keep every song (the Home Library), while each person's own
computer keeps only the songs they want. LuxTunes keeps them in step over your home network.</p>
<ul>
<li>In <b>Preferences → Network</b>, the last option is the Home Library, with two buttons:
each computer does one or the other. A click on the chosen one turns it off.</li>
<li>On the computer that keeps everything, click <b>Share This Library</b>, then <b>Pair a
Computer…</b>.</li>
<li>On your own computer, click <b>Connect to a Home Library</b>, then <b>Connect…</b>,
and type the address and code the other computer shows. LuxTunes then finds the songs you
both have and asks whose details to keep, and whether to send the songs only you have.</li>
<li>From then on, songs you add or import are sent to the Home Library, and details you edit
(names, genres, lyrics, timed lyrics, and artwork) go there too. Edits made on another
connected computer come back to the songs you have. Your playlists, smart playlists, and
saved Radio Mixes are sent too, and change or go there when you change or delete them here
(a smart playlist fills itself from the Home Library's songs). Plays and ratings stay on each
computer.</li>
<li>LuxTunes sends and checks for edits when something is waiting, and every 15 minutes,
while you are on your home network and LuxTunes is open on both computers. <b>Sync Now</b>
on the Home tab does it at once.</li>
<li><b>Home</b>, at the top left, shows the Home Library's songs, with its own Music,
Movies, TV Shows, Podcasts, and Audiobooks tabs under the Home Library's band (the tabs at
the top of the window go back to this computer's library). Songs you have already are greyed.
Double-click a song to listen to it first: it plays from the Home Library without being
added here, and its plays aren't counted. Select songs and click <b>Copy to My Library</b>
(or right-click, or drag them onto a library tab at the top) to copy them here. The totals at the bottom of the window are the Home Library's while
it is shown.</li>
<li>The Home Library's playlists, smart playlists, and Radio Mixes are listed on the left;
those you have already are greyed. Right-click one for <b>Copy to My Library</b> (its songs
you don't have are copied first; a smart playlist brings its rules and fills itself from your
songs) or <b>Delete from Home Library…</b>.</li>
<li>Right-click songs on the Home tab for <b>Get Info</b>, <b>Get Track Info Online…</b>,
<b>Get Album Artwork…</b>, and <b>Get Lyrics Online…</b>: what you change is saved on the
Home Library, even for songs that are not on this computer. <b>Delete from Home
Library…</b> deletes them there.</li>
<li>The ⌂ column shows where each song is: ⌂ on the Home Library, ↑ waiting to be sent, ○
only on this computer. Right-click a song for <b>Send to Home Library</b>, <b>Send Details to Home
Library</b> (all its details and artwork, as they are here), or <b>Delete from Home
Library…</b>.</li>
<li>Deleting a song here never deletes it from the Home Library. If it has not been sent
yet, LuxTunes offers to send it first.</li>
<li>Deleting from the Home Library also deletes the song, playlist, or mix from this
computer if you have it (the Home Library keeps everything in the libraries linked to it).
LuxTunes says so before it deletes anything.</li>
<li>The Home Library checks its files for damage, such as a copy that failed and left a file
with no sound in it, or a song whose file isn't there. On the Home tab, a damaged song has a ⚠ and is listed under
<b>Damaged</b>. If this computer has a good copy, the next sync replaces the damaged one.
Deleting such a song here asks first, so the good copy isn't lost.</li>
<li>If a damaged song has a working twin on the Home Library (the same song, sent from a
computer whose copy had other details), the two are merged: the older one gets the working
file and the newer details, and keeps its plays, rating, and date added.</li>
<li>On the Home Library, timed lyrics are also saved beside each song as a .lrc file, so
other players (such as a media server) can show them.</li>
</ul>"""),

    ("Deleting songs", "Remove from a playlist or the library", """
<ul>
<li>In a playlist, <b>Delete</b> only takes songs out of that playlist.</li>
<li>In a library section, LuxTunes asks whether to <b>Move to Trash</b> or <b>Keep
Files</b>. Keeping the files only removes the songs from LuxTunes, and Undo can bring them
back.</li>
<li>If a file can't go to the Trash (on some drives), LuxTunes says why and offers to delete
it for good.</li>
</ul>"""),

    ("Views and finding things", "List, Album, Grid, Carousel", """
<ul>
<li>Switch views with the buttons at the top right, or <b>View</b> (Ctrl+Shift+3 to 6).
<b>Album</b> shows each album's songs beside its art, with the album's length; <b>Carousel</b>
shows the covers above the list.</li>
<li><b>View Options…</b> (Ctrl+J), or a right-click on the column headers, chooses the
columns. Each library section keeps its own; playlists use Music's.</li>
<li>Click a column header to sort by it.</li>
<li>Type in the search box to filter what's shown. Accents and capitals don't matter:
<i>lumen</i> finds <i>Lümen</i>. Click the magnifier to search only artists, albums,
composers, or song names.</li>
<li><b>File → Display Duplicates</b> and <b>Display Missing</b> help clean up. <b>Display
All</b> goes back.</li>
<li>Display Duplicates shows songs with the same name and artist. Click <b>Display Exact
Duplicates</b> under the list to see only songs that also have the same album and length
(within 2 seconds), and <b>Display All Duplicates</b> to go back.</li>
</ul>"""),

    ("Podcasts", "Subscribe to podcasts and get new episodes", """
<ul>
<li>In the bar under the Podcasts list: <b>Subscribe…</b>, <b>Refresh</b>, <b>All
Episodes…</b>, and <b>Settings…</b>. The same four are in <b>File → Podcasts</b>.</li>
<li>A number on the <b>Podcasts</b> tab says how many new episodes were downloaded since you
last opened it. It goes away when you open the tab, and the new episodes have a dot by
their name until you go to another screen. In Grid view, a podcast with new episodes shows
how many in a badge on its art. Playing a new episode takes its dot away too.</li>
<li><b>Subscribe…</b>: paste the podcast's feed address (the "RSS" link on its website). No
account is needed. Its newest episode is downloaded.</li>
<li><b>Refresh</b> checks every podcast for new episodes and downloads them. While it works,
it becomes <b>Cancel</b>.</li>
<li><b>All Episodes…</b> lists every episode each podcast offers. Click the download circle in
front of an episode to download it, or <b>Download All</b>. Click as many circles as you like:
each episode waits its turn, with a spinning circle on the one downloading. Click an episode's
spinning or waiting circle to cancel just that one, or <b>Cancel</b> to stop them all.
<b>Refresh</b> there checks just the
podcast shown, and <b>Unsubscribe…</b> stops its new episodes (your downloaded episodes stay).
Right-click a podcast for <b>Copy RSS Link</b>, <b>Download All</b>, and
<b>Unsubscribe…</b>.</li>
<li><b>Settings…</b>: refresh without asking or when LuxTunes starts, and remove old
episodes to save space (unplayed ones after 30 days, played ones after 7, say). Both are off
at first. Episodes you're partway through always stay, and a removed episode can be
downloaded again with its plays and place. The LuxTunes app on your phone has the same
settings, kept the same by syncing.</li>
<li>An episode you delete isn't downloaded again.</li>
<li><b>Sponsor segments</b> are skipped as episodes play: chapters the podcast marks as ads,
and ads that repeat across your episodes (the same audio in another episode, or on another
show). LuxTunes finds them on your computer after episodes download. Skipped parts are shaded
on the position bar; click inside one to hear it. A show's own theme, which repeats at the
start or end of its episodes, is kept. Turn this off in Preferences → Playback: LuxTunes then
stops looking for them, and turning it back on looks through the episodes it has not done yet.</li>
</ul>"""),

    ("Updates", "Getting new versions of LuxTunes", """
<ul>
<li><b>Help → Check for Updates…</b> looks for a new version and offers to install it.</li>
<li>To check each time LuxTunes starts, tick <i>Check for updates when LuxTunes starts</i> in
Preferences → Network. It still asks before installing.</li>
</ul>"""),

    ("Reporting a problem", "Send your logs to the developer", """
<ul>
<li><b>Help → Report a Problem…</b> gathers LuxTunes' logs into one report: the LuxTunes log,
the crash log, the newest sync logs, and logs sent by your TVs. Choose which to include, and
say what happened if you like.</li>
<li>Before the report is shown, your song, artist, album, podcast, and playlist names, the
names and serial numbers of your devices, file paths, this computer's name, your user name,
and network addresses are replaced. What you see is exactly what is sent.</li>
<li><b>E-mail…</b> opens your e-mail program to send it to the developer. You can also
<b>Copy</b> it, or <b>Save…</b> it to attach to a report on GitHub.</li>
<li>Nothing is sent by itself: only what you send from your e-mail program.</li>
</ul>"""),

    ("Network and privacy", "What LuxTunes sends, and what it accepts", """
<p>LuxTunes has no account and sends no usage data.</p>
<p><b>Going online</b></p>
<ul>
<li>LuxTunes goes online only for CD track names, Get Track Info Online…, Get Album
Artwork…, Get Lyrics Online…, podcasts, and updates. Each one asks first, unless you allow it in Preferences →
Network (for podcasts, in Podcast Settings). The bottom right shows each connection.</li>
<li>What is sent: the names, artists, albums, and lengths of the songs you look up (to
MusicBrainz, the Cover Art Archive, and LRCLIB), a CD's track lengths (to MusicBrainz), and a
version check (to GitHub). Podcast sites see your IP address, as with any podcast app.</li>
<li>Every connection is encrypted (HTTPS), goes only to those services (or to a podcast's own
site), and closes when the request is done.</li>
<li>Updates are checked against the checksum GitHub publishes before they are
installed.</li>
</ul>
<p><b>On your home network</b></p>
<ul>
<li>LuxTunes accepts connections only for Wi-Fi sync, TV streaming, and sharing the Home
Library. All are off at first, and each works only while it is turned on and LuxTunes is
open.</li>
<li>It listens on this computer's local network address only, on its own port (by default
52740 for phones, 52790 for TVs, and 52760 for computers connected to the Home Library, plus
the port after it while Pair a TV… or Pair a Computer… is open), and only while this computer
is on the network where the device was paired. Connections from outside your local network
are refused.</li>
<li>Only devices you paired can connect: a phone by syncing it once by cable, a TV or a
computer with a one-time code that works for 5 minutes. Each side checks the other's
certificate, and everything sent is encrypted (TLS 1.3).</li>
<li>A computer connected to a Home Library connects only to the one it was paired with, only
on your home network.</li>
<li>Phones and TVs connect straight to this computer, with no server in between, so your
music and library stay on your own network.</li>
<li>Turn the option off to stop a device connecting. A TV can also be forgotten in
Preferences → Network.</li>
</ul>"""),
]
