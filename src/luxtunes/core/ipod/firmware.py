"""Apple's iPod software (firmware), for Restore from Firmware.

LuxTunes doesn't include Apple's firmware or download it: you download the
file yourself (Apple's own servers had them; the Firmware/iPod page on The
Apple Wiki lists every one), and LuxTunes checks it's the genuine file for
your iPod before using it. Because the check is the file's SHA-1, any genuine
copy works, wherever it came from, even once Apple stops hosting it.

The checksums and sizes are the ones that page lists for the last version
of each iPod's software. Each file is named iPod_<updater family>.<version>.ipsw;
the updater family is the exact hardware (iTunes' UpdaterFamilyID), which the
iPod gives in its SysInfo. The nano 5th–7th generation's files are named by
version and build instead.

Writing the firmware onto the iPod isn't in LuxTunes yet: this module only
says which file an iPod needs and checks the one you chose.

No Qt in here.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

FIRMWARE_PAGE = "https://www.theapplewiki.com/wiki/Firmware/iPod"


@dataclass(frozen=True)
class Firmware:
    updater_family: int
    model: str                   # as The Apple Wiki names it
    version: str
    file_name: str
    sha1: str
    size: int


FIRMWARE = (
    Firmware(1, "iPod (1st and 2nd generation)", "1.5", "iPod_1.1.5.ipsw",
             "66d8c6443e024b3950aea8bb1277cc348b31c939", 2_092_355),
    Firmware(2, "iPod (3rd generation)", "2.3", "iPod_2.2.3.ipsw",
             "4bb667273e0a91b89cc1ded3b9b06b77fb08ad6c", 2_018_057),
    Firmware(4, "iPod (4th generation)", "3.1.1", "iPod_4.3.1.1.ipsw",
             "8d5f43069a0551b6c4c5e3f2517d5143ae55713e", 2_952_848),
    Firmware(10, "iPod (4th generation), Rev A", "3.1.1", "iPod_10.3.1.1.ipsw",
             "1a94b05836749487386908115f0f725f8fb6a128", 2_952_859),
    Firmware(5, "iPod photo", "1.2.1", "iPod_5.1.2.1.ipsw",
             "40748b7e340c75d91cd00a395db2639f097df49e", 3_831_893),
    Firmware(11, "iPod with color display", "1.2.1", "iPod_11.1.2.1.ipsw",
             "bde1e0e8092a1257fed7b70933b4bdd13b6d1517", 3_831_903),
    Firmware(3, "iPod mini (1st generation)", "1.4.1", "iPod_3.1.4.1.ipsw",
             "0940c6344d9284351bba927b17bc01406c01fc32", 2_917_604),
    Firmware(6, "iPod mini (1st generation), Rev A", "1.4.1", "iPod_6.1.4.1.ipsw",
             "32959018a62071a229fc5e1cf634b9205741b4fb", 2_917_611),
    Firmware(7, "iPod mini (2nd generation)", "1.4.1", "iPod_7.1.4.1.ipsw",
             "6a9b6e7169f2b3b540d458b01197ea91fe6a585a", 2_916_362),
    Firmware(13, "iPod (5th generation)", "1.3", "iPod_13.1.3.ipsw",
             "01862df4db3384247fce14aa1baa717225616c2a", 6_526_351),
    Firmware(20, "iPod (5th generation), Rev A", "1.3", "iPod_20.1.3.ipsw",
             "bf041893dbf1e0ad965bafb9a6eae0be276e164a", 6_526_335),
    Firmware(25, "iPod (5.5th generation)", "1.3", "iPod_25.1.3.ipsw",
             "0f2dd984c5d56475bdf3c14b4bc7541b799f2c85", 6_533_633),
    Firmware(24, "iPod classic (80 and 160 GB, 2007)", "1.1.2", "iPod_24.1.1.2.ipsw",
             "797fae12a97442a82fc5b078228c821bfdd1ffed", 60_444_886),
    Firmware(33, "iPod classic (120 GB, 2008)", "2.0.1", "iPod_33.2.0.1.ipsw",
             "0d4957f703464b64899d036d9d3ca7bcd6978030", 61_032_316),
    Firmware(35, "iPod classic (160 GB, 2009)", "2.0.4", "iPod_35.2.0.4.ipsw",
             "94fc68f5aad63a5dc8cf8b62408907ec050a4bc7", 61_118_350),
    Firmware(38, "iPod classic (160 GB, 2012)", "2.0.5", "iPod_38.2.0.5.ipsw",
             "19aecc92ef08d059d77c608d46ac2aaa99c58f2d", 63_515_008),
    Firmware(14, "iPod nano (1st generation)", "1.3.1", "iPod_14.1.3.1.ipsw",
             "1d8dc71302b0d2bd19545fb5ff28542b72f4dd1b", 17_699_834),
    Firmware(17, "iPod nano (1st generation), Rev A", "1.3.1", "iPod_17.1.3.1.ipsw",
             "b91f3e9a757e05af905428a16cc90f3043d145a8", 17_699_818),
    Firmware(19, "iPod nano (2nd generation)", "1.1.3", "iPod_19.1.1.3.ipsw",
             "3ec5fca74546ec83539c57dfc3df0e3e7028c286", 21_866_626),
    Firmware(29, "iPod nano (2nd generation), Rev A", "1.1.3", "iPod_29.1.1.3.ipsw",
             "3c65689f4a2d0e0815e388e66f217e27572ce5bf", 21_866_613),
    Firmware(26, "iPod nano (3rd generation)", "1.1.3", "iPod_26.1.1.3.ipsw",
             "f87a2987c30c64c99c40dd7b3e0b42b76c033def", 61_371_490),
    Firmware(31, "iPod nano (4th generation)", "1.0.4", "iPod_31.1.0.4.ipsw",
             "20b33a6812c164db49a95eb45c50a8f770db7062", 60_636_973),
    Firmware(34, "iPod nano (5th generation)", "1.0.2", "iPod_1.0.2_34A20020.ipsw",
             "fd3c14e9df79692b3b6fbaf77af1a0591996c6a4", 90_622_159),
    Firmware(36, "iPod nano (6th generation)", "1.2", "iPod_1.2_36B10147.ipsw",
             "14f204204ed0c2236fdd935ccfa2ee6204cb5feb", 112_554_060),
    Firmware(37, "iPod nano (7th generation, 2012)", "1.0.4", "iPod_1.0.4_37A40005.ipsw",
             "fc6d4346e8a0fafe700833ccd4e26b956d8fbfd5", 117_989_754),
    Firmware(39, "iPod nano (7th generation, 2015)", "1.1.2", "iPod_1.1.2_39A10023.ipsw",
             "d3496a479261bd53b53c19c9709c53db18c86787", 121_168_449),
    Firmware(128, "iPod shuffle (1st generation, 512 MB)", "1.1.5", "iPod_128.1.1.5.ipsw",
             "dcd128d7c32f9fbf6913b3d91e0b4d1dd2543f22", 477_186),
    Firmware(129, "iPod shuffle (1st generation, 1 GB)", "1.1.5", "iPod_129.1.1.5.ipsw",
             "8ec8e8e0093613ccddc622f7f4a246d63cf6cdf4", 477_165),
    Firmware(130, "iPod shuffle (2nd generation)", "1.0.4", "iPod_130.1.0.4.ipsw",
             "b93bb6ae43c059ccb4a6d71ee0bc31b549e6afb2", 750_458),
    Firmware(131, "iPod shuffle (2nd generation), Rev A", "1.0.4", "iPod_131.1.0.4.ipsw",
             "5d9fd4e725c8021efe9d627eb4909df0f53ae41d", 750_444),
    Firmware(133, "iPod shuffle (2nd generation), Rev B", "1.0.4", "iPod_133.1.0.4.ipsw",
             "484b40fdb48ce08883f32b9c82f3eb48b2b4cb45", 750_444),
    Firmware(132, "iPod shuffle (3rd generation)", "1.1", "iPod_132.1.1.ipsw",
             "6f1f90a25b4b90b779c330483d369cdbafbca5a2", 1_919_268),
    Firmware(134, "iPod shuffle (4th generation)", "1.0.1", "iPod_134.1.0.1.ipsw",
             "099f85ee4cbddc5a06355a875eeddb3a4cfa7e91", 1_811_475),
    Firmware(135, "iPod shuffle (4th generation), Rev A", "1.0.2", "iPod_135.1.0.2.ipsw",
             "7bfb683fc487beb70e614bc26b5fe226dcc6dd33", 1_813_224),
    Firmware(136, "iPod shuffle (4th generation), Rev B", "1.0.3", "iPod_136.1.0.3.ipsw",
             "68be9d254930c5cfa9833c8b5c450421785ff64e", 1_813_485),
)

# LuxTunes' families (models.py) -> the updater families each can be. Where a
# family covers several hardware revisions, the iPod's own UpdaterFamilyID
# (when its SysInfo has one) says which.
FAMILIES = {
    "first": (1,), "second": (1,), "third": (2,), "fourth": (4, 10), "photo": (5, 11),
    "mini_1": (3, 6), "mini_2": (7,), "mini": (3, 6, 7),
    "video_1": (13, 20), "video_2": (20, 25), "video": (13, 20, 25),
    "classic_1": (24,), "classic_2": (33,), "classic_3": (35, 38), "classic": (24, 33, 35, 38),
    "nano_1": (14, 17), "nano_2": (19, 29), "nano_3": (26,), "nano_4": (31,), "nano_5": (34,),
    "nano_6": (36,), "nano_7": (37, 39),
    "shuffle_1": (128, 129), "shuffle_2": (130, 131, 133), "shuffle_3": (132,),
    "shuffle_4": (134, 135, 136),
}
_BY_FAMILY = {f.updater_family: f for f in FIRMWARE}


def updater_family(sysinfo: dict) -> int | None:
    """The iPod's UpdaterFamilyID from its SysInfo (decimal or 0x hex), if it gives one."""
    for key, value in (sysinfo or {}).items():
        if key.lower() == "updaterfamilyid":
            text = str(value).split()[0] if str(value).split() else ""
            try:
                return int(text, 16) if text.lower().startswith("0x") else int(text)
            except ValueError:
                return None
    return None


def firmware_for(ipod) -> list[Firmware]:
    """The firmware this iPod can take: exactly one when the iPod says which
    hardware it is (or its family had only one), else each its family could be."""
    exact = updater_family(getattr(ipod, "sysinfo", {}) or {})
    if exact in _BY_FAMILY:
        return [_BY_FAMILY[exact]]
    return [_BY_FAMILY[n] for n in FAMILIES.get(ipod.identity.family_key, ())]


def sha1_of(path: str | Path) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_file(ipod, path: str | Path) -> tuple[Firmware | None, str]:
    """Is this the genuine firmware file for this iPod? (firmware, "") if so,
    else (None, why not)."""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError as error:
        return None, f"The file couldn't be read ({error.strerror or error})."
    wanted = firmware_for(ipod)
    if not wanted:
        return None, "LuxTunes doesn't know which firmware this iPod takes."
    by_size = [f for f in FIRMWARE if f.size == size]
    if not by_size:
        return None, ("That isn't one of Apple's iPod firmware files (or it's incomplete: "
                      "try downloading it again).")
    try:
        digest = sha1_of(path)
    except OSError as error:
        return None, f"The file couldn't be read ({error.strerror or error})."
    found = next((f for f in by_size if f.sha1 == digest), None)
    if found is None:
        return None, ("That file has been changed or is damaged: it isn't the genuine firmware. "
                      "Try downloading it again.")
    if found not in wanted:
        return None, (f"That's the firmware for the {found.model}, not this iPod. "
                      f"This one needs {_names(wanted)}.")
    return found, ""


def _names(firmwares: list[Firmware]) -> str:
    names = [f.file_name for f in firmwares]
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + (", or " if len(names) > 2 else " or ") + names[-1]
