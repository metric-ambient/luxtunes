"""Which iPod is plugged in, and what it can do.

The model comes from the iPod's model number (SysInfo's ModelNumStr, looked
up in MODEL_NUMBERS below: libgpod 0.8.3's table of every model, as ZenPod
carries it) or, failing that, from its USB product ID, which tells the family
but not the exact model. Each family says
whether the iPod plays video, shows photos and album artwork, and whether
LuxTunes can write to it at all: some later iPods check a signature on their
song list. The nano 6th and 7th generation's (hashAB) is made by hashab.py.

No Qt in here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)

# Signatures the iPod checks on its song list (libgpod makes the first two).
NO_SIGNATURE, HASH58, HASH72, HASH_AB = "none", "hash58", "hash72", "hashAB"


@dataclass(frozen=True)
class Family:
    name: str
    video: bool = False
    photos: bool = False
    artwork: bool = False
    signature: str = NO_SIGNATURE
    unsupported: str = ""          # why LuxTunes can't sync it ("" = it can)
    alac: bool = True              # plays Apple Lossless
    note: str = ""                 # shown on the device page


TOUCH = ("iPod touch, iPhone, and iPad keep their music in a different way that "
         "LuxTunes does not support.")
HASH_AB_NOTE = ""

FAMILIES = {
    "first": Family("iPod (1st generation)", alac=False),
    "second": Family("iPod (2nd generation)", alac=False),
    "third": Family("iPod (3rd generation)"),
    "fourth": Family("iPod (4th generation)"),
    "photo": Family("iPod photo", photos=True, artwork=True),
    "mini_1": Family("iPod mini (1st generation)"),
    "mini_2": Family("iPod mini (2nd generation)"),
    "mini": Family("iPod mini"),
    "shuffle_1": Family("iPod shuffle (1st generation)", note="Not tested with LuxTunes yet.",
                        alac=False),
    "shuffle_2": Family("iPod shuffle (2nd generation)", note="Not tested with LuxTunes yet.",
                        alac=False),
    "shuffle_3": Family("iPod shuffle (3rd generation)", note="Not tested with LuxTunes yet."),
    "shuffle_4": Family("iPod shuffle (4th generation)", note="Not tested with LuxTunes yet."),
    "nano_1": Family("iPod nano (1st generation)", photos=True, artwork=True),
    "nano_2": Family("iPod nano (2nd generation)", photos=True, artwork=True),
    "nano_3": Family("iPod nano (3rd generation)", video=True, photos=True, artwork=True,
                     signature=HASH58),
    "nano_4": Family("iPod nano (4th generation)", video=True, photos=True, artwork=True,
                     signature=HASH58),
    "nano_5": Family("iPod nano (5th generation)", video=True, photos=True, artwork=True,
                     signature=HASH72,
                     note="Needs to have been synced with iTunes once (LuxTunes reuses that "
                          "signature). Not tested with LuxTunes yet."),
    "nano_6": Family("iPod nano (6th generation)", photos=True, artwork=True,
                     signature=HASH_AB, note=HASH_AB_NOTE),
    "nano_7": Family("iPod nano (7th generation)", video=True, photos=True, artwork=True,
                     signature=HASH_AB, note=HASH_AB_NOTE),
    "video_1": Family("iPod (5th generation)", video=True, photos=True, artwork=True),
    "video_2": Family("iPod (5.5th generation)", video=True, photos=True, artwork=True),
    "video": Family("iPod (5th generation)", video=True, photos=True, artwork=True),
    "classic_1": Family("iPod classic (6th generation)", video=True, photos=True,
                        artwork=True, signature=HASH58),
    "classic_2": Family("iPod classic (6.5th generation)", video=True, photos=True,
                        artwork=True, signature=HASH58),
    "classic_3": Family("iPod classic (7th generation)", video=True, photos=True,
                        artwork=True, signature=HASH58),
    "classic": Family("iPod classic", video=True, photos=True, artwork=True,
                      signature=HASH58),
    "touch": Family("iPod touch", video=True, photos=True, artwork=True, unsupported=TOUCH),
    "iphone": Family("iPhone", video=True, photos=True, artwork=True, unsupported=TOUCH),
    "ipad": Family("iPad", video=True, photos=True, artwork=True, unsupported=TOUCH),
    "mobile": Family("iTunes phone", unsupported="This phone is not supported."),
    # Not known: assume it can do everything (as LuxTunes always did).
    "unknown": Family("iPod", video=True, photos=True, artwork=True),
}

# libgpod's generation numbers (Itdb_IpodGeneration) -> family.
GENERATIONS = {
    1: "first", 2: "second", 3: "third", 4: "fourth", 5: "photo", 6: "mobile",
    7: "mini_1", 8: "mini_2", 9: "shuffle_1", 10: "shuffle_2", 11: "shuffle_3",
    12: "nano_1", 13: "nano_2", 14: "nano_3", 15: "nano_4", 16: "video_1", 17: "video_2",
    18: "classic_1", 19: "classic_2", 20: "touch", 21: "iphone", 22: "shuffle_4",
    23: "touch", 24: "iphone", 25: "iphone", 26: "classic_3", 27: "nano_5", 28: "touch",
    29: "ipad", 30: "iphone", 31: "touch", 32: "nano_6",
}

# Apple's USB product IDs (as /sys shows them) -> family. Some IDs cover a
# whole family (all classics are 1261), so those give the family's name only.
USB_PRODUCTS = {
    "1201": "third", "1203": "fourth", "1204": "photo", "1205": "mini", "1209": "video",
    "120a": "nano_1", "1260": "nano_2", "1261": "classic", "1262": "nano_3",
    "1263": "nano_4", "1265": "nano_5", "1266": "nano_6", "1267": "nano_7",
    "1300": "shuffle_1", "1301": "shuffle_2", "1302": "shuffle_3", "1303": "shuffle_4",
}


# The video iPods and classics, for when libgpod isn't there to ask:
# model number -> (family, capacity GB, color).
BUILT_IN = {
    "A002": ("video_1", 30, "white"), "A146": ("video_1", 30, "black"),
    "A003": ("video_1", 60, "white"), "A147": ("video_1", 60, "black"),
    "A444": ("video_2", 30, "white"), "A446": ("video_2", 30, "black"),
    "A448": ("video_2", 80, "white"), "A450": ("video_2", 80, "black"),
    "B029": ("classic_1", 80, "silver"), "B147": ("classic_1", 80, "black"),
    "B145": ("classic_1", 160, "silver"), "B150": ("classic_1", 160, "black"),
    "B562": ("classic_2", 120, "silver"), "B565": ("classic_2", 120, "black"),
    "C293": ("classic_3", 160, "silver"), "C297": ("classic_3", 160, "black"),
}


# The sizes each family was sold in (GB), to name an iPod's size from its
# disk when it doesn't say which model it is.
SIZES = {
    "first": (5, 10), "second": (10, 20), "third": (10, 15, 20, 30, 40), "fourth": (20, 40),
    "photo": (20, 30, 40, 60), "mini": (4, 6), "mini_1": (4,), "mini_2": (4, 6),
    "shuffle_1": (0.5, 1), "shuffle_2": (1, 2), "shuffle_3": (2, 4), "shuffle_4": (2,),
    "nano_1": (1, 2, 4), "nano_2": (2, 4, 8), "nano_3": (4, 8), "nano_4": (4, 8, 16),
    "nano_5": (8, 16), "nano_6": (8, 16), "nano_7": (16,),
    "video": (30, 60, 80), "video_1": (30, 60), "video_2": (30, 80),
    "classic": (80, 120, 160), "classic_1": (80, 160), "classic_2": (120,),
    "classic_3": (160,),
}


def size_from_disk(family_key: str, disk_bytes: int) -> float | None:
    """The size this iPod was sold as, from its disk's size: the family's size
    nearest to it (a "2 GB" nano has about 1.9 GB that can be used)."""
    sizes = SIZES.get(family_key)
    if not sizes or not disk_bytes or disk_bytes <= 0:
        return None
    return min(sizes, key=lambda gb: abs(gb * 1e9 - disk_bytes))


@dataclass(frozen=True)
class Identity:
    family_key: str
    family: Family
    capacity_gb: float | None = None       # as sold (None: unknown)
    color: str = ""                       # "black", "silver", "pink"...

    @property
    def name(self) -> str:
        return self.family.name

    @property
    def capacity_label(self) -> str:
        if not self.capacity_gb or self.capacity_gb <= 0:
            return ""
        if self.capacity_gb < 1:
            return f"{round(self.capacity_gb * 1024)} MB"
        return f"{self.capacity_gb:g} GB"


# Model number (the last four characters of ModelNumStr) -> (family, capacity
# in GB as sold). From libgpod 0.8.3's itdb_device.c, as ZenPod's device.rs has it.
MODEL_NUMBERS = {
    "8513": ("first", 5), "8541": ("first", 5), "8697": ("first", 5), "8709": ("first", 10),
    "8737": ("second", 10), "8740": ("second", 10), "8738": ("second", 20),
    "8741": ("second", 20), "8976": ("third", 10), "8946": ("third", 15), "9460": ("third", 15),
    "9244": ("third", 20), "8948": ("third", 30), "9245": ("third", 40), "9282": ("fourth", 20),
    "9787": ("fourth", 25), "9268": ("fourth", 40), "9160": ("mini_1", 4),
    "9436": ("mini_1", 4), "9435": ("mini_1", 4), "9434": ("mini_1", 4), "9437": ("mini_1", 4),
    "9800": ("mini_2", 4), "9802": ("mini_2", 4), "9804": ("mini_2", 4), "9806": ("mini_2", 4),
    "9801": ("mini_2", 6), "9803": ("mini_2", 6), "9805": ("mini_2", 6), "9807": ("mini_2", 6),
    "A079": ("photo", 20), "A127": ("photo", 20), "9829": ("photo", 30), "9585": ("photo", 40),
    "9830": ("photo", 60), "9586": ("photo", 60), "A350": ("nano_1", 1), "A352": ("nano_1", 1),
    "A004": ("nano_1", 2), "A099": ("nano_1", 2), "A005": ("nano_1", 4), "A107": ("nano_1", 4),
    "A002": ("video_1", 30), "A146": ("video_1", 30), "A003": ("video_1", 60),
    "A147": ("video_1", 60), "A452": ("video_1", 30), "A444": ("video_2", 30),
    "A446": ("video_2", 30), "A664": ("video_2", 30), "A448": ("video_2", 80),
    "A450": ("video_2", 80), "A477": ("nano_2", 2), "A426": ("nano_2", 4),
    "A428": ("nano_2", 4), "A487": ("nano_2", 4), "A489": ("nano_2", 4), "A725": ("nano_2", 4),
    "A726": ("nano_2", 8), "A497": ("nano_2", 8), "E436": ("fourth", 40), "S492": ("photo", 30),
    "B029": ("classic_1", 80), "B147": ("classic_1", 80), "B145": ("classic_1", 160),
    "B150": ("classic_1", 160), "B562": ("classic_2", 120), "B565": ("classic_2", 120),
    "C293": ("classic_3", 160), "C297": ("classic_3", 160), "A978": ("nano_3", 4),
    "A980": ("nano_3", 8), "B261": ("nano_3", 8), "B249": ("nano_3", 8), "B253": ("nano_3", 8),
    "B257": ("nano_3", 8), "B480": ("nano_4", 4), "B651": ("nano_4", 4), "B654": ("nano_4", 4),
    "B657": ("nano_4", 4), "B660": ("nano_4", 4), "B663": ("nano_4", 4), "B666": ("nano_4", 4),
    "B598": ("nano_4", 8), "B732": ("nano_4", 8), "B735": ("nano_4", 8), "B739": ("nano_4", 8),
    "B742": ("nano_4", 8), "B745": ("nano_4", 8), "B748": ("nano_4", 8), "B751": ("nano_4", 8),
    "B754": ("nano_4", 8), "B903": ("nano_4", 16), "B905": ("nano_4", 16),
    "B907": ("nano_4", 16), "B909": ("nano_4", 16), "B911": ("nano_4", 16),
    "B913": ("nano_4", 16), "B915": ("nano_4", 16), "B917": ("nano_4", 16),
    "B918": ("nano_4", 16), "C027": ("nano_5", 8), "C031": ("nano_5", 8), "C034": ("nano_5", 8),
    "C037": ("nano_5", 8), "C040": ("nano_5", 8), "C043": ("nano_5", 8), "C046": ("nano_5", 8),
    "C049": ("nano_5", 8), "C050": ("nano_5", 8), "C060": ("nano_5", 16),
    "C062": ("nano_5", 16), "C064": ("nano_5", 16), "C066": ("nano_5", 16),
    "C068": ("nano_5", 16), "C070": ("nano_5", 16), "C072": ("nano_5", 16),
    "C074": ("nano_5", 16), "C075": ("nano_5", 16), "C525": ("nano_6", 8),
    "C688": ("nano_6", 8), "C689": ("nano_6", 8), "C690": ("nano_6", 8), "C691": ("nano_6", 8),
    "C692": ("nano_6", 8), "C693": ("nano_6", 8), "C526": ("nano_6", 16),
    "C694": ("nano_6", 16), "C695": ("nano_6", 16), "C696": ("nano_6", 16),
    "C697": ("nano_6", 16), "C698": ("nano_6", 16), "C699": ("nano_6", 16),
    "9724": ("shuffle_1", 0.5), "9725": ("shuffle_1", 1), "A546": ("shuffle_2", 1),
    "A947": ("shuffle_2", 1), "A949": ("shuffle_2", 1), "A951": ("shuffle_2", 1),
    "A953": ("shuffle_2", 1), "C167": ("shuffle_2", 1), "B225": ("shuffle_2", 1),
    "B233": ("shuffle_2", 1), "B231": ("shuffle_2", 1), "B227": ("shuffle_2", 1),
    "B228": ("shuffle_2", 1), "B229": ("shuffle_2", 1), "B518": ("shuffle_2", 2),
    "B520": ("shuffle_2", 2), "B522": ("shuffle_2", 2), "B524": ("shuffle_2", 2),
    "B526": ("shuffle_2", 2), "C306": ("shuffle_3", 2), "C323": ("shuffle_3", 2),
    "C381": ("shuffle_3", 2), "C384": ("shuffle_3", 2), "C387": ("shuffle_3", 2),
    "B867": ("shuffle_3", 4), "C164": ("shuffle_3", 4), "C303": ("shuffle_3", 4),
    "C307": ("shuffle_3", 4), "C328": ("shuffle_3", 4), "C331": ("shuffle_3", 4),
    "C584": ("shuffle_4", 2), "C585": ("shuffle_4", 2), "C749": ("shuffle_4", 2),
    "C750": ("shuffle_4", 2), "C751": ("shuffle_4", 2),
}


# The iPod's own UpdaterFamilyID -> its generation, where a family name covers
# several (an iPod known only by its USB product: "iPod classic").
UPDATER_FAMILIES = {24: "classic_1", 33: "classic_2", 35: "classic_3", 38: "classic_3",
                    3: "mini_1", 6: "mini_1", 7: "mini_2", 13: "video_1", 25: "video_2"}


def family_from_updater(family_key: str, updater_family) -> str | None:
    """The exact generation, when only the family is known and the iPod's
    UpdaterFamilyID says which one it is; None otherwise."""
    try:
        exact = UPDATER_FAMILIES.get(int(str(updater_family).split()[0], 0))
    except (TypeError, ValueError, IndexError):
        return None
    if exact and family_key in ("classic", "mini", "video", "unknown") \
            and (family_key == "unknown" or exact.startswith(family_key)):
        return exact
    return None


def identify(model_number: str = "", usb_product: str = "") -> Identity:
    """What this iPod is, from its model number and/or USB product ID."""
    number = (model_number or "").upper()[-4:]
    if number in BUILT_IN:
        key, capacity, color = BUILT_IN[number]
        return Identity(key, FAMILIES[key], capacity, color)
    if number in MODEL_NUMBERS:
        key, capacity = MODEL_NUMBERS[number]
        return Identity(key, FAMILIES[key], capacity)
    key = USB_PRODUCTS.get((usb_product or "").lower(), "unknown")
    return Identity(key, FAMILIES[key])


def identify_device(model_number: str = "", usb_product: str = "") -> Identity:
    """identify(), except that a nano 6th or 7th generation is told by its USB
    product ID: its SysInfo may name a nano 5th generation (the stand-in older
    versions of LuxTunes wrote there for libgpod)."""
    key = USB_PRODUCTS.get((usb_product or "").lower())
    if key in ("nano_6", "nano_7"):
        return Identity(key, FAMILIES[key])
    return identify(model_number, usb_product)


