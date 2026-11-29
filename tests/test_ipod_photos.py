"""iPod photos written by LuxTunes itself (core/ipod/itdb/photodb.py, photos.py):
the Photo Database, its albums, and the pictures in every size, on a fake iPod."""

import numpy as np
import pytest

from luxtunes.core.ipod import photos
from luxtunes.core.ipod.itdb import artwork, photodb
from luxtunes.core.ipod.itdb.binary import rd32
from test_itdb import png

pytestmark = pytest.mark.skipif(artwork.decode(png()) is None,
                                reason="no way to read pictures here (PySide6 or Pillow)")


def picture_folder(tmp_path):
    folder = tmp_path / "Pictures"
    (folder / "Beach").mkdir(parents=True)
    (folder / "Hills").mkdir()
    (folder / "loose.png").write_bytes(png((250, 10, 10), 60, 40))
    (folder / "Beach" / "one.png").write_bytes(png((10, 250, 10), 40, 60))
    (folder / "Beach" / "two.png").write_bytes(png((10, 10, 250), 50, 50))
    (folder / "Hills" / "three.png").write_bytes(png((200, 200, 0), 80, 30))
    return folder


def ipod(tmp_path):
    mount = tmp_path / "IPOD"
    (mount / "iPod_Control" / "iTunes").mkdir(parents=True)
    return mount


def albums_of(data: bytes):
    """[(name, item count, type)] from the Photo Database's albums."""
    db = artwork.ArtworkDB.parse(data)
    out = []
    for record in db.albums:
        name_length = rd32(record, 0x94 + 0x18)
        name = bytes(record[0x94 + 0x24:0x94 + 0x24 + name_length]).decode()
        out.append((name, rd32(record, 0x10), record[0x1E]))
    return db, out


def test_photos_get_a_database_albums_and_every_size(tmp_path):
    folder, mount = picture_folder(tmp_path), ipod(tmp_path)
    albums = photos.chosen_albums(str(folder), "all", [])
    added, problems = photos.sync(str(mount), albums, False, None, "classic_1")
    assert (added, problems) == (4, [])
    data = (mount / "Photos" / "Photo Database").read_bytes()
    db, found = albums_of(data)
    assert len(db.images) == 4 and [i.id for i in db.images] == [0x40, 0x41, 0x42, 0x43]
    assert found == [("Photo Library", 4, 1), ("Beach", 2, 2), ("Hills", 1, 2)]
    formats = photodb.formats_for("classic_1")
    assert [f for f, _ in db.files] == [f.id for f in formats]
    for image in db.images:
        assert [t.format_id for t in image.thumbs] == [f.id for f in formats]
        for thumb, fmt in zip(image.thumbs, formats):
            assert thumb.size == fmt.frame_size
            assert thumb.width - thumb.hpad <= fmt.width and thumb.height - thumb.vpad <= fmt.height
    # A wide photo in a 320 × 240 frame: black bars above and below.
    loose = db.images[0].thumbs[1]
    assert (loose.hpad, loose.width) == (0, 320) and loose.vpad > 0
    sizes = {p.name: p.stat().st_size for p in (mount / "Photos" / "Thumbs").iterdir()}
    for fmt in formats:
        assert sizes[f"F{fmt.id}_1.ithmb"] == 4 * fmt.frame_size
    assert rd32(data, 0x1C) == 0x64 + 4 + 2 + 1         # the next free id after the albums


def test_unchanged_photos_are_left_and_changed_ones_rebuilt(tmp_path):
    folder, mount = picture_folder(tmp_path), ipod(tmp_path)
    albums = photos.chosen_albums(str(folder), "all", [])
    photos.sync(str(mount), albums, False, None, "video_1")
    database = mount / "Photos" / "Photo Database"
    before = database.stat().st_mtime_ns
    assert photos.sync(str(mount), albums, False, None, "video_1") == (4, [])
    assert database.stat().st_mtime_ns == before                     # nothing to do
    beach_only = photos.chosen_albums(str(folder), "selected", ["Beach"])
    assert photos.sync(str(mount), beach_only, False, None, "video_1")[0] == 2
    db, found = albums_of(database.read_bytes())
    assert len(db.images) == 2 and found == [("Photo Library", 2, 1), ("Beach", 2, 2)]
    names = sorted(p.name for p in (mount / "Photos" / "Thumbs").iterdir())
    assert names == sorted(f"F{f.id}_2.ithmb" for f in photodb.formats_for("video_1"))
    assert photos.ours_on(str(mount))
    assert photos.remove_all(str(mount))
    assert not database.exists() and not list((mount / "Photos" / "Thumbs").iterdir())
    assert not photos.ours_on(str(mount))


def test_stopping_keeps_the_old_photos(tmp_path):
    folder, mount = picture_folder(tmp_path), ipod(tmp_path)
    albums = photos.chosen_albums(str(folder), "all", [])
    photos.sync(str(mount), albums, False, None, "nano_2")
    before = (mount / "Photos" / "Photo Database").read_bytes()
    beach_only = photos.chosen_albums(str(folder), "selected", ["Beach"])
    photos.sync(str(mount), beach_only, False, lambda done, total: done < 1, "nano_2")
    assert (mount / "Photos" / "Photo Database").read_bytes() == before
    names = sorted(p.name for p in (mount / "Photos" / "Thumbs").iterdir())
    assert all(name.endswith("_1.ithmb") for name in names)          # the new ones taken away


def test_pixel_layouts():
    rgb = np.zeros((48, 64, 3), dtype=np.uint8)
    rgb[:, :] = (255, 255, 255)
    for fmt in (photodb.P(1019, 720, 480, photodb.UYVY), photodb.P(1067, 720, 480, photodb.I420),
                photodb.P(1013, 220, 176, photodb.RGB565_BE), photodb.P(1066, 64, 64),
                photodb.P(1092, 80, 80, crop=True), photodb.P(1016, 57, 57, row_align=4)):
        data, width, height, hpad, vpad = photodb.pack_photo(rgb, fmt)
        assert len(data) == fmt.frame_size, fmt
        assert width <= fmt.width and height <= fmt.height
    data, *_ = photodb.pack_photo(rgb, photodb.P(1013, 220, 176, photodb.RGB565_BE))
    middle = (88 * 220 + 110) * 2
    assert data[middle:middle + 2] == b"\xff\xff"                    # white, big-endian
    data, width, height, hpad, vpad = photodb.pack_photo(rgb, photodb.P(1092, 80, 80, crop=True))
    assert (width, height, hpad, vpad) == (80, 80, 0, 0)             # cut to fill: no bars


def test_which_ipods_show_photos():
    assert photodb.formats_for("classic_3") == photodb.FAMILY_PHOTOS["classic"]
    assert photodb.formats_for("nano_7")[0].id == 1007                # from the nano itself
    assert photodb.formats_for("shuffle_2") == () and photodb.formats_for("mini_1") == ()
    with pytest.raises(photos.IPodDatabaseError):
        photos.sync("/nowhere", [], False, None, "shuffle_2")
