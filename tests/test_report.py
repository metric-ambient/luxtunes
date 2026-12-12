"""Help → Report a Problem… (core/report.py): the logs gathered, with personal
details taken out."""

import os

from luxtunes.core import db, report


def made_up_cleaner():
    return report.Cleaner(
        home="/home/sam", user="sam", computer="sam-laptop", library_name="Sam's Library",
        media_folder="/mnt/Big Drive/Music/LuxTunes/LuxTunes Media",
        devices={"Sam's iPod", "000A27001234ABCD", "8K012XYZ9ZU", "Living Room TV"},
        names={"Example Show", "Why Rain Sounds Like Rain", "Copper Hour", "The Brass Owls",
               "Road Trip"})


def test_personal_details_are_taken_out():
    log = (
        "21:03 player: starting 'Why Rain Sounds Like Rain' (repeat=off)\n"
        "Input #0, mp3, from '/mnt/Big Drive/Music/LuxTunes/LuxTunes Media/Podcasts/"
        "Example Show/Why Rain Sounds Like Rain.mp3':\n"
        "    title           : Why Rain Sounds Like Rain\n"
        "21:05 sync: copied /home/sam/Music/The Brass Owls/Copper Hour/01 Copper Hour.flac "
        "(31.2 MB) to /media/sam/Sam's iPod/iPod_Control/Music/F12/ABCD.m4a\n"
        "21:06 ipod: Sam's iPod (serial 8K012XYZ9ZU, guid 000A27001234ABCD) on sam-laptop\n"
        "21:07 wifi: phone at 192.168.1.44; loopback 127.0.0.1; version 1.0.0.1\n"
        "21:08 tv: Living Room TV; playlist 'Road Trip' in Sam's Library; mail sam@example.com\n"
        "  File \"/home/sam/apps/luxtunes/src/luxtunes/ui/main_window.py\", line 3215\n"
        "sqlite3.OperationalError: database is locked\n")
    cleaned = made_up_cleaner().clean(log)
    for personal in ("Why Rain", "Example Show", "Brass Owls", "Copper Hour", "Big Drive",
                     "sam", "Sam", "8K012XYZ9ZU", "000A27001234ABCD", "Living Room",
                     "192.168.1.44", "example.com", "Road Trip"):
        assert personal not in cleaned, personal
    for kept in ("starting '<name>' (repeat=off)", "<media folder>/….mp3", "title           : <tag>",
                 "~/Music/<name>/<name>/<name>.flac (31.2 MB)", "/media/<user>/<device>/iPod_Control",
                 "serial <device>", "on <computer>", "loopback 127.0.0.1", "version 1.0.0.1",
                 "'<name>' in <library>", "<e-mail>", "~/apps/luxtunes/src/luxtunes/ui/main_window.py",
                 "database is locked"):
        assert kept in cleaned, kept


def test_phone_addresses_and_serials_are_taken_out():
    """A phone's desktop address carries its maker, model, and serial; a
    Windows device path its serial. System folders keep their names, even
    when a song shares one."""
    cleaner = report.Cleaner(home="/home/sam", user="sam", devices={"Sam's Phone", "ZZ11A2BCD3"},
                             names={"Run"})
    cleaned = cleaner.clean(
        "syncing Sam's Phone (ZZ11A2BCD3), folder /run/user/1000/gvfs/"
        "mtp:host=motorola_motorola_one_ZZ11A2BCD3/Internal shared storage/LuxTunes\n"
        "another at /run/user/1000/gvfs/mtp:host=Example_Phone_QQ99XYZ123/Internal shared "
        "storage, serial QQ99XYZ123\n"
        "windows: \\\\?\\usb#vid_22b8&pid_2e82#QQ99XYZ123#{6ac27878}\n"
        "starting 'Run' from /home/sam/Music/Run/Run.mp3\n")
    for personal in ("Sam", "ZZ11A2BCD3", "QQ99XYZ123", "motorola_one", "Example_Phone", "'Run'"):
        assert personal not in cleaned, personal
    for kept in ("/run/user/1000/gvfs/mtp:host=<device>/Internal shared storage/LuxTunes",
                 "serial <device>", "pid_2e82#<device>#", "~/Music/<name>/<name>.mp3"):
        assert kept in cleaned, kept


def test_the_report_gathers_the_logs(tmp_path):
    conn = db.connect(tmp_path / "library.db")
    conn.execute("INSERT INTO tracks (persistent_id, name, artist, media_kind) VALUES "
                 "('AAAA000000000001', 'Northern Glow', 'Example Band', 'music')")
    conn.commit()
    folder = tmp_path / "Sync logs"
    folder.mkdir()
    (folder / "LuxTunes log.txt").write_text("starting 'Northern Glow'\n")
    (tmp_path / "crash.log").write_text("Fatal Python error\n")
    (folder / "TV log - Den.txt").write_text("tv started\n")
    for n in range(5):
        path = folder / f"2026-12-0{n + 1} Phone.{'txt' if n < 2 else 'log'}"
        path.write_text(f"sync {n}\n")
        os.utime(path, (1_800_000_000 + n, 1_800_000_000 + n))
    logs = report.log_files(conn)
    titles = [title for title, _ in logs]
    assert titles[:3] == ["LuxTunes log", "Crash log", "TV log - Den"]
    assert len(titles) == 3 + report.SYNC_LOGS                        # the newest syncs only
    assert logs[3][1].name == "2026-12-05 Phone.log" and logs[3][0].startswith("Sync log (")
    check = folder / "2026-12-06 Old iPod (song check).log"
    check.write_text("left out\n")
    os.utime(check, (1_800_000_010, 1_800_000_010))
    assert report.log_files(conn)[3][0].startswith("Song check log (")
    text = report.build(logs, report.cleaner_for(conn), "It stopped.")
    assert "Northern Glow" not in text and "starting '<name>'" in text
    assert "What happened:\nIt stopped." in text and "Fatal Python error" in text
    assert "sync 0" not in text and "sync 4" in text
    saved = report.save(text, tmp_path / "Reports")
    assert saved.read_text() == text and saved.name.startswith("LuxTunes report ")
