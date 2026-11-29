"""Apple's iPod software (firmware), for Restore from Firmware.

LuxTunes doesn't include Apple's firmware: you download the file yourself,
from the Internet Archive's copy of every iPod firmware Apple released (the
"ipoddities" iPod firmware archive), and LuxTunes checks it's the genuine file
for your iPod before using it. The check is the file's size, SHA-1, and
SHA-256, all written here, so a file that's been changed anywhere (on the
archive, on the way, or on your computer) is refused, whoever changed it.

The SHA-1s are the ones The Apple Wiki's Firmware/iPod page lists; every file
in the archive was checked against them, and the SHA-256s were taken from those
same checked files. (The wiki gives the classic 2009's 2.0.2 the size of 2.0.4;
its real size is here.) Each file is named iPod_<updater family>.<version>.ipsw;
the updater family is the exact hardware (iTunes' UpdaterFamilyID), which the
iPod gives in its SysInfo. The nano 5th–7th generation's files are named by
version and build instead.

Writing the firmware onto the iPod isn't in LuxTunes yet: this module only
says which file an iPod needs, where to get it, and checks the one you chose.

No Qt in here.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

FIRMWARE_PAGE = "https://www.theapplewiki.com/wiki/Firmware/iPod"   # (where the SHA-1s are from)
ARCHIVE = "https://archive.org/download/ipoddities_firmware_archive/IPSW/"


@dataclass(frozen=True)
class Firmware:
    updater_family: int
    model: str                   # as The Apple Wiki names it
    version: str
    file_name: str
    sha1: str
    sha256: str
    size: int
    archive_path: str            # in the archive's IPSW folder

    @property
    def label(self) -> str:
        """How LuxTunes shows it: "iPod (5th generation) 1.3"."""
        return f"{self.model} {self.version}"

    @property
    def url(self) -> str:
        """Where to download it: the Internet Archive's copy."""
        from urllib.parse import quote
        return ARCHIVE + quote(self.archive_path)


FIRMWARE = (
    Firmware(1, "iPod (1st and 2nd generation)", "1.5", "iPod_1.1.5.ipsw",
             "66d8c6443e024b3950aea8bb1277cc348b31c939",
             "0edbb2d512bc84d333c0749f4d51398890b3a5934476311dd67e2314809e9103",
             2_092_355, "1 1:2g/iPod_1.1.5.ipsw"),
    Firmware(2, "iPod (3rd generation)", "2.3", "iPod_2.2.3.ipsw",
             "4bb667273e0a91b89cc1ded3b9b06b77fb08ad6c",
             "bec081f2bacd4099dcfc533048a6844c8fafb50197c60d9d7ef95075cf2c6e92",
             2_018_057, "2 3g/iPod_2.2.3.ipsw"),
    Firmware(4, "iPod (4th generation)", "3.1.1", "iPod_4.3.1.1.ipsw",
             "8d5f43069a0551b6c4c5e3f2517d5143ae55713e",
             "576e05def7800e28cfd9a28ec36518964ab7a356f3b035e3fc223b0816be9ed9",
             2_952_848, "4:10 4g/iPod_4.3.1.1.ipsw"),
    Firmware(10, "iPod (4th generation), Rev A", "3.1.1", "iPod_10.3.1.1.ipsw",
             "1a94b05836749487386908115f0f725f8fb6a128",
             "b526ccf1c99406ee5863e2aba47d9a550699bfcab72c32cc97ec70137310070f",
             2_952_859, "4:10 4g/iPod_10.3.1.1.ipsw"),
    Firmware(5, "iPod photo", "1.2.1", "iPod_5.1.2.1.ipsw",
             "40748b7e340c75d91cd00a395db2639f097df49e",
             "03643928fd4b5d180f92396382680c48e745826b8b170bf2e298bef2bbe26464",
             3_831_893, "5:11 photo/iPod_5.1.2.1.ipsw"),
    Firmware(11, "iPod with color display", "1.2.1", "iPod_11.1.2.1.ipsw",
             "bde1e0e8092a1257fed7b70933b4bdd13b6d1517",
             "d8d566b7038b59cbcb07b41875eb3fe2ddb2f53cc6bff18dd18584a39c706349",
             3_831_903, "5:11 photo/iPod_11.1.2.1.ipsw"),
    Firmware(13, "iPod (5th generation)", "1.2.1", "iPod_13.1.2.1.ipsw",
             "145a988e31c5586f8dab1e06905ca09e0a99805e",
             "fab6508c546b715ed1b4f189235ecd5fe3b8eed126ec8440a22cf2a3e0eb1a6b",
             6_403_368, "13:20 5g/iPod_13.1.2.1.ipsw"),
    Firmware(13, "iPod (5th generation)", "1.3", "iPod_13.1.3.ipsw",
             "01862df4db3384247fce14aa1baa717225616c2a",
             "66aad071f960061dcfbdfe69773a698a59b9635c18ba9cb4478f57fd69306cb7",
             6_526_351, "13:20 5g/iPod_13.1.3.ipsw"),
    Firmware(20, "iPod (5th generation), Rev A", "1.2.1", "iPod_20.1.2.1.ipsw",
             "0e78c749381de249e77b1d2eef625bc1a46155f4",
             "84f193da71cc49d832c854e9c977cff283df9f6bc9a316f0c946585037e70315",
             6_403_352, "13:20 5g/iPod_20.1.2.1.ipsw"),
    Firmware(20, "iPod (5th generation), Rev A", "1.3", "iPod_20.1.3.ipsw",
             "bf041893dbf1e0ad965bafb9a6eae0be276e164a",
             "351b19ec7f3eb6e4089a9598334a1f83aef097d88802826e51737f0420978142",
             6_526_335, "13:20 5g/iPod_20.1.3.ipsw"),
    Firmware(25, "iPod (5.5th generation)", "1.2.1", "iPod_25.1.2.1.ipsw",
             "47c59c9781f5fc5bf8c393d53f86ace6634c6c43",
             "cc647affcca06681be2a02d668b2e56bd0189ff7bd71b96217071f30de728331",
             6_410_116, "25 5.5g/iPod_25.1.2.1.ipsw"),
    Firmware(25, "iPod (5.5th generation)", "1.2.3", "iPod_25.1.2.3.ipsw",
             "6ef8101c4740b61da2b27cf46f14729e960a340d",
             "2af7eb2f6d98236cc77c522c9f3162a0c0008ff41bdbd1d37f9a5a83283d2d38",
             6_431_336, "25 5.5g/iPod_25.1.2.3.ipsw"),
    Firmware(25, "iPod (5.5th generation)", "1.3", "iPod_25.1.3.ipsw",
             "0f2dd984c5d56475bdf3c14b4bc7541b799f2c85",
             "840b2480ad5b692c098cb772c3d2bf8f58bf37557788782b596ac01c27ecdc32",
             6_533_633, "25 5.5g/iPod_25.1.3.ipsw"),
    Firmware(24, "iPod classic (80 and 160 GB, 2007)", "1.0.1", "iPod_24.1.0.1.ipsw",
             "04c971324203dd8c757ecea81b8fae2abfa3ec9a",
             "1f541660b2a7985286050c886cc10982117ca6c22e4c07a1a4c5d3247bce1b7e",
             59_268_373, "24 6g/iPod_24.1.0.1.ipsw"),
    Firmware(24, "iPod classic (80 and 160 GB, 2007)", "1.0.3", "iPod_24.1.0.3.ipsw",
             "ad319db6110d9bb142829eb009cd1c7ef80e7dda",
             "7f0638426c0e44dde1f61fa0d38cefd2b2c6c8005f49e44ac17f9866253954ad",
             60_004_790, "24 6g/iPod_24.1.0.3.ipsw"),
    Firmware(24, "iPod classic (80 and 160 GB, 2007)", "1.1", "iPod_24.1.1.ipsw",
             "a810c251a8d194b22a5b1b8ddcea2930ba2cb552",
             "e041487afb52e115e11053f5dcb4b942c58ed1647be6c69244fc983648b83fb0",
             60_383_109, "24 6g/iPod_24.1.1.0.ipsw"),
    Firmware(24, "iPod classic (80 and 160 GB, 2007)", "1.1.1", "iPod_24.1.1.1.ipsw",
             "547ff6262cb74bb07480eff2dffb3f173395315e",
             "7150f4597d64229dc228c9c37769c635145074c398830740eca921232aab5606",
             60_383_154, "24 6g/iPod_24.1.1.1.ipsw"),
    Firmware(24, "iPod classic (80 and 160 GB, 2007)", "1.1.2", "iPod_24.1.1.2.ipsw",
             "797fae12a97442a82fc5b078228c821bfdd1ffed",
             "e753abfb11aaeaa6fd1d7257e87f4e53b6b5d923b1de0e4c9c63c30e0dac9d1a",
             60_444_886, "24 6g/iPod_24.1.1.2.ipsw"),
    Firmware(33, "iPod classic (120 GB, 2008)", "2.0", "iPod_33.2.0.ipsw",
             "3b9129a6c5379780e9a043b27365914d302f40c9",
             "b9b0fed16904637210c64dd0e21e34bb5887879a853ff01a1612e9ec6908b335",
             61_028_317, "33 6.5g/iPod_33.2.0.ipsw"),
    Firmware(33, "iPod classic (120 GB, 2008)", "2.0.1", "iPod_33.2.0.1.ipsw",
             "0d4957f703464b64899d036d9d3ca7bcd6978030",
             "17b16ceb4e906cf5636e7389292c40149c503a6fe3df749b3c8447290aa181d5",
             61_032_316, "33 6.5g/iPod_33.2.0.1.ipsw"),
    Firmware(35, "iPod classic (160 GB, 2009)", "2.0.2", "iPod_35.2.0.2.ipsw",
             "5a7ab72fd7e299118bb0f25adfea1ad4808e1f0a",
             "a12f25067a821850979efe8222de6e2bb98eba985ba21f61abe386355c6655b4",
             61_033_067, "35 7g/iPod_35.2.0.2.ipsw"),
    Firmware(35, "iPod classic (160 GB, 2009)", "2.0.3", "iPod_35.2.0.3.ipsw",
             "ffad768f2f9d5cbc05b0f823fa8eaa74b6369270",
             "4366d2aaea16110f2cf4cb3ed12ee1b3c647af29567ca71dc35ee54cd777474c",
             61_092_301, "35 7g/iPod_35.2.0.3.ipsw"),
    Firmware(35, "iPod classic (160 GB, 2009)", "2.0.4", "iPod_35.2.0.4.ipsw",
             "94fc68f5aad63a5dc8cf8b62408907ec050a4bc7",
             "7ef835c74b08f0bda3566001496cb764afbe0600cb1afec1145c259bc34ad7d0",
             61_118_350, "35 7g/iPod_35.2.0.4.ipsw"),
    Firmware(38, "iPod classic (160 GB, 2012)", "2.0.5", "iPod_38.2.0.5.ipsw",
             "19aecc92ef08d059d77c608d46ac2aaa99c58f2d",
             "80f974edea54ae4c9b659578a0c4d74438ffd94b8270944ec0cfc8f10e90eb2d",
             63_515_008, "38 7.5g/iPod_38.2.0.5.ipsw"),
    Firmware(3, "iPod mini (1st generation)", "1.4.1", "iPod_3.1.4.1.ipsw",
             "0940c6344d9284351bba927b17bc01406c01fc32",
             "2fe8d980cb7d7d54adcc53ef715b2753020f24120a6eb7552a9fc1d8ae95abc2",
             2_917_604, "3:6 mini 1g/iPod_3.1.4.1.ipsw"),
    Firmware(6, "iPod mini (1st generation), Rev A", "1.4.1", "iPod_6.1.4.1.ipsw",
             "32959018a62071a229fc5e1cf634b9205741b4fb",
             "1db1cd67c939d22c4a43f6dc5674de2922af81ede0159290143a18e527eca25b",
             2_917_611, "3:6 mini 1g/iPod_6.1.4.1.ipsw"),
    Firmware(7, "iPod mini (2nd generation)", "1.4.1", "iPod_7.1.4.1.ipsw",
             "6a9b6e7169f2b3b540d458b01197ea91fe6a585a",
             "8811a6c77cd478c1051c1a3de0aef26b2f341abdd76ae040a046c49d6a949ae9",
             2_916_362, "7 mini 2g/iPod_7.1.4.1.ipsw"),
    Firmware(14, "iPod nano (1st generation)", "1.3.1", "iPod_14.1.3.1.ipsw",
             "1d8dc71302b0d2bd19545fb5ff28542b72f4dd1b",
             "ec7f464fac1a6147658a2a4c7a36d9054c66dac62d0adf164b196d635d1568e7",
             17_699_834, "14:17 nano 1g/iPod_14.1.3.1.ipsw"),
    Firmware(17, "iPod nano (1st generation), Rev A", "1.3.1", "iPod_17.1.3.1.ipsw",
             "b91f3e9a757e05af905428a16cc90f3043d145a8",
             "34233805640b1c77d94c31f293b77d0c61ff134aa2455dd5195c1dd1498eef1c",
             17_699_818, "14:17 nano 1g/iPod_17.1.3.1.ipsw"),
    Firmware(19, "iPod nano (2nd generation)", "1.1.3", "iPod_19.1.1.3.ipsw",
             "3ec5fca74546ec83539c57dfc3df0e3e7028c286",
             "5de87a36f60923dfd230f82cd42a910aabc3d924deca28f23e3dc0b5a5d3f76c",
             21_866_626, "19:29 nano 2g/iPod_19.1.1.3.ipsw"),
    Firmware(29, "iPod nano (2nd generation), Rev A", "1.1.3", "iPod_29.1.1.3.ipsw",
             "3c65689f4a2d0e0815e388e66f217e27572ce5bf",
             "a7317c697ee4498352e76be709f90c238061ed69ed68fffa3c3d96a0eb3e8171",
             21_866_613, "19:29 nano 2g/iPod_29.1.1.3.ipsw"),
    Firmware(26, "iPod nano (3rd generation)", "1.0.1", "iPod_26.1.0.1.ipsw",
             "d3f2164fe82e328bf11e122e5e61b340d0b4c29c",
             "07b2d35193ee6dd31b921a93c441b88ce8e6b5eed8dc5a97cdebfe5f3436abd8",
             60_068_899, "26 nano 3g/iPod_26.1.0.1.ipsw"),
    Firmware(26, "iPod nano (3rd generation)", "1.0.2", "iPod_26.1.0.2.ipsw",
             "0bab4166790c0975b10dfa019556466b846b56bb",
             "038dc1dd12377e44d1b4b23c5764bce3a80ef3ea8e34e91d23b328865f93f923",
             60_243_827, "26 nano 3g/iPod_26.1.0.2.ipsw"),
    Firmware(26, "iPod nano (3rd generation)", "1.0.3", "iPod_26.1.0.3.ipsw",
             "95e1e4e4ed182ef446407784f41f3446a3238356",
             "583eaf933a0f374345bbcb22d53f7f2b8152f29ee88df2692f911de06bf36804",
             60_931_586, "26 nano 3g/iPod_26.1.0.3.ipsw"),
    Firmware(26, "iPod nano (3rd generation)", "1.1", "iPod_26.1.1.ipsw",
             "4265c2950903b0f4d8bf5bd7550f63feb4fafc4f",
             "2eaafe827b4cf44fdd719ed4e6da439ea5f3b28f187414ef17e57e5297e2d05a",
             61_314_505, "26 nano 3g/iPod_26.1.1.ipsw"),
    Firmware(26, "iPod nano (3rd generation)", "1.1.2", "iPod_26.1.1.2.ipsw",
             "5778a8aafdd3d0c5e168e1309eaf3258981a0d7e",
             "c6e1d0393802b45566b07909a836c982543104310070a8335a413d14722a447b",
             61_369_352, "26 nano 3g/iPod_26.1.1.2.ipsw"),
    Firmware(26, "iPod nano (3rd generation)", "1.1.3", "iPod_26.1.1.3.ipsw",
             "f87a2987c30c64c99c40dd7b3e0b42b76c033def",
             "6d367d987d76fe0de64670eb1cc86d1c1a06f9e77259d1190b07768ebcbf03b3",
             61_371_490, "26 nano 3g/iPod_26.1.1.3.ipsw"),
    Firmware(31, "iPod nano (4th generation)", "1.0", "iPod_31.1.0.ipsw",
             "2d4e26c2f90819a89fe7cc06320f0fb94995eb00",
             "ba4c30cc0266e8e5a94be71fbde15a622194b847a5927bdafe5d1db0d08f9a41",
             61_112_027, "31 nano 4g/iPod_31.1.0.ipsw"),
    Firmware(31, "iPod nano (4th generation)", "1.0.2", "iPod_31.1.0.2.ipsw",
             "1a3ed07af0a8ff9a717c1193a2a6da990761a217",
             "1ebdb6551d0a43e551e3d9780c7dfd3a96955685903e67cd76af37075b3bea29",
             60_554_790, "31 nano 4g/iPod_31.1.0.2.ipsw"),
    Firmware(31, "iPod nano (4th generation)", "1.0.3", "iPod_31.1.0.3.ipsw",
             "859bb2ddc8c36108fb11ed8b7d5bd7c8db8d4b63",
             "5c53d02517f8fd45f6cf0f9225004b76f8aeee8d756c950b376c10d48f972f29",
             60_555_725, "31 nano 4g/iPod_31.1.0.3.ipsw"),
    Firmware(31, "iPod nano (4th generation)", "1.0.4", "iPod_31.1.0.4.ipsw",
             "20b33a6812c164db49a95eb45c50a8f770db7062",
             "fc8da31398dc153d09bf7a3d9d6888041b6bc17b43f70f7a30ad58e28b252a88",
             60_636_973, "31 nano 4g/iPod_31.1.0.4.ipsw"),
    Firmware(34, "iPod nano (5th generation)", "1.0.1", "iPod_1.0.1_34A10006.ipsw",
             "76d3fc4f1e0c849ff646febc7b47f9cb5f16dd10",
             "1ec3d5ff1b1ae6a7b96fd90ec2d431e4986d259400c67064a13290a7e69ab238",
             78_809_411, "34 nano 5g/iPod_1.0.1_34A10006.ipsw"),
    Firmware(34, "iPod nano (5th generation)", "1.0.2", "iPod_1.0.2_34A20020.ipsw",
             "fd3c14e9df79692b3b6fbaf77af1a0591996c6a4",
             "d86f4e899ee42e94c6cbf1084ae3149204c2c244fd19241c525134251d0cc188",
             90_622_159, "34 nano 5g/iPod_1.0.2_34A20020.ipsw"),
    Firmware(36, "iPod nano (6th generation)", "1.0", "iPod_1.0_36A00403.ipsw",
             "25b716de0004dd63295e6e6c641dd5b1d93076b0",
             "8c8f7c27d2f0c4e8225044d73c492c31a59b01b5d52480d8d3fff27fb54bc108",
             107_057_019, "36 nano 6g/iPod_1.0_36A00403.ipsw"),
    Firmware(36, "iPod nano (6th generation)", "1.1", "iPod_1.1_36B00109.ipsw",
             "e5f23c75db9694050752240ab7942290795bf5ee",
             "5e2adefb31f1dee9349f2cd648817da3aa95940e70583789e1d8fb29ffc32200",
             107_163_190, "36 nano 6g/iPod_1.1_36B00109.ipsw"),
    Firmware(36, "iPod nano (6th generation)", "1.2", "iPod_1.2_36B10147.ipsw",
             "14f204204ed0c2236fdd935ccfa2ee6204cb5feb",
             "84b27d59f376eaf51270f2ee7ee67016e67fc992882d518f9b294ee21122297d",
             112_554_060, "36 nano 6g/iPod_1.2_36B10147.ipsw"),
    Firmware(37, "iPod nano (7th generation, 2012)", "1.0.1", "iPod_1.0.1_37A10002.ipsw",
             "8f72f51fbe79bfe9d623022a94273d07d541c777",
             "98c29168ad78affacf4776033a4b1d8bc3832b1b24ce06d8c3e2b45265efca46",
             110_043_181, "37:39 nano 7g/iPod_1.0.1_37A10002.ipsw"),
    Firmware(37, "iPod nano (7th generation, 2012)", "1.0.2", "iPod_1.0.2_37A20067.ipsw",
             "87837f64c7d9429c5b3753657a729eba0fb25e71",
             "98032007fc4598752673df68e46ae7ef6f21500b092d34d778b27419cb30f6cd",
             115_299_463, "37:39 nano 7g/iPod_1.0.2_37A20067.ipsw"),
    Firmware(37, "iPod nano (7th generation, 2012)", "1.0.2 (37A20090)", "iPod_1.0.2_37A20090.ipsw",
             "0c432ba68735bc7d0ac4f8e68ef01a6e334bfde2",
             "4a5dcd99e5b43f715d74c9fdb88fa2237be4f517f5be7bdc60d53e6177917169",
             116_222_284, "37:39 nano 7g/iPod_1.0.2_37A20090.ipsw"),
    Firmware(37, "iPod nano (7th generation, 2012)", "1.0.3", "iPod_1.0.3_37A30172.ipsw",
             "50cfe59922c5c3cd504d8d09dfd48cb8ad1974e4",
             "c34b5cb555a519f41780789e995cc74699f29432cbc2ea24a1ed9f6e3c3357d0",
             117_956_158, "37:39 nano 7g/iPod_1.0.3_37A30172.ipsw"),
    Firmware(37, "iPod nano (7th generation, 2012)", "1.0.4", "iPod_1.0.4_37A40005.ipsw",
             "fc6d4346e8a0fafe700833ccd4e26b956d8fbfd5",
             "cf26fb17fa37b685b9ac1d8faa7aab3705e1fe04ff6f63758611f0dce87413cf",
             117_989_754, "37:39 nano 7g/iPod_1.0.4_37A40005.ipsw"),
    Firmware(39, "iPod nano (7th generation, 2015)", "1.1.1", "iPod_1.1.1_39A00025.ipsw",
             "604a419646894c52a96ca0e3d05012adf7b03ab2",
             "c83b816633f0b85d88f66a8339d807ea159cc103f80a97dcc09e1516886e9620",
             121_168_156, "37:39 nano 7g/iPod_1.1.1_39A00025.ipsw"),
    Firmware(39, "iPod nano (7th generation, 2015)", "1.1.2", "iPod_1.1.2_39A10023.ipsw",
             "d3496a479261bd53b53c19c9709c53db18c86787",
             "960d570aa073f278f21b2c99d1aa3601ef136539353492b71cc71f462870a252",
             121_168_449, "37:39 nano 7g/iPod_1.1.2_39A10023.ipsw"),
    Firmware(128, "iPod shuffle (1st generation, 512 MB)", "1.1.5", "iPod_128.1.1.5.ipsw",
             "dcd128d7c32f9fbf6913b3d91e0b4d1dd2543f22",
             "9ee98e0eea88ed1d0642506091e8b8076aa044daa8d239ee213c5ac5ba4eadda",
             477_186, "128:129 shuffle 1g/iPod_128.1.1.5.ipsw"),
    Firmware(129, "iPod shuffle (1st generation, 1 GB)", "1.1.5", "iPod_129.1.1.5.ipsw",
             "8ec8e8e0093613ccddc622f7f4a246d63cf6cdf4",
             "5e97a23d3ef4fe77ce3d446f49f264bcb5096298ebc94cd9fbdd679322d1561d",
             477_165, "128:129 shuffle 1g/iPod_129.1.1.5.ipsw"),
    Firmware(130, "iPod shuffle (2nd generation)", "1.0.3", "iPod_130.1.0.3.ipsw",
             "8702830ffd393e170242807c74537f611ccc9cc2",
             "6d4070ad1062a94bb159cef6f173ee21aafae4b1570767277d08bd95449f0674",
             750_455, "130:131:133 shuffle 2g/iPod_130.1.0.3.ipsw"),
    Firmware(130, "iPod shuffle (2nd generation)", "1.0.4", "iPod_130.1.0.4.ipsw",
             "b93bb6ae43c059ccb4a6d71ee0bc31b549e6afb2",
             "601272a6533e6f3266d400644b8368e07dd0d9167c9dc99bcf050879da721180",
             750_458, "130:131:133 shuffle 2g/iPod_130.1.0.4.ipsw"),
    Firmware(131, "iPod shuffle (2nd generation), Rev A", "1.0.3", "iPod_131.1.0.3.ipsw",
             "fb272901ac1ae15e7ceb1444510acec00c915339",
             "a9ef80e1f0820d9913b70c0df397e0b8d49880aa5dab3f5ac1905cd9edc88093",
             750_441, "130:131:133 shuffle 2g/iPod_131.1.0.3.ipsw"),
    Firmware(131, "iPod shuffle (2nd generation), Rev A", "1.0.4", "iPod_131.1.0.4.ipsw",
             "5d9fd4e725c8021efe9d627eb4909df0f53ae41d",
             "aabb2542010e94bb5e61e3463a12aa68e9134146686382baf34312415175ec18",
             750_444, "130:131:133 shuffle 2g/iPod_131.1.0.4.ipsw"),
    Firmware(133, "iPod shuffle (2nd generation), Rev B", "1.0.4", "iPod_133.1.0.4.ipsw",
             "484b40fdb48ce08883f32b9c82f3eb48b2b4cb45",
             "bbdc92047cda2163eaa47046a2cd5ac4b73685e13c591d16e2d0fb5edde68e9c",
             750_444, "130:131:133 shuffle 2g/iPod_133.1.0.4.ipsw"),
    Firmware(132, "iPod shuffle (3rd generation)", "1.1", "iPod_132.1.1.ipsw",
             "6f1f90a25b4b90b779c330483d369cdbafbca5a2",
             "25ecd9c0bd908c132bb378919ee9fae4372f672f2663bb237f0b2283d397d570",
             1_919_268, "132 shuffle 3g/iPod_132.1.1.ipsw"),
    Firmware(134, "iPod shuffle (4th generation)", "1.0", "iPod_134.1.0.ipsw",
             "4a6903935028d25952667605f6d187d43e8f70ad",
             "6ae5c2f6731923a7bc4f92ea8867be6d416c01f61f5ae5c15ca9c841b58dd3fa",
             1_769_717, "134:135:136 shuffle 4g/iPod_134.1.0.ipsw"),
    Firmware(134, "iPod shuffle (4th generation)", "1.0.1", "iPod_134.1.0.1.ipsw",
             "099f85ee4cbddc5a06355a875eeddb3a4cfa7e91",
             "99e7cb085185f947d8120a5c281cee601383b7a44dd30b22dd7890a5a360da9e",
             1_811_475, "134:135:136 shuffle 4g/iPod_134.1.0.1.ipsw"),
    Firmware(135, "iPod shuffle (4th generation), Rev A", "1.0.1", "iPod_135.1.0.1.ipsw",
             "080b5b6c34bbcd40b8017b99eed5e1a619129dea",
             "3cd400211da781773ae4cb7acf3bc47a0faf3627dd98a6b2b79ce963eb4d2ebe",
             1_811_890, "134:135:136 shuffle 4g/iPod_135.1.0.1.ipsw"),
    Firmware(135, "iPod shuffle (4th generation), Rev A", "1.0.2", "iPod_135.1.0.2.ipsw",
             "7bfb683fc487beb70e614bc26b5fe226dcc6dd33",
             "efe260482e82d40e3c53157fa14b985e94db880f0572f8ef04404be6b3b5cf30",
             1_813_224, "134:135:136 shuffle 4g/iPod_135.1.0.2.ipsw"),
    Firmware(136, "iPod shuffle (4th generation), Rev B", "1.0.3", "iPod_136.1.0.3.ipsw",
             "68be9d254930c5cfa9833c8b5c450421785ff64e",
             "8d36f4ad0dd825b218268bce5648d24b8fc1a8ac6457a838b7a326c8d2824b53",
             1_813_485, "134:135:136 shuffle 4g/iPod_136.1.0.3.ipsw"),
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
_BY_FAMILY: dict[int, list[Firmware]] = {}
for _f in FIRMWARE:
    _BY_FAMILY.setdefault(_f.updater_family, []).append(_f)          # oldest first

# Hardware IDs whose firmware files are the same, byte for byte, apart from the
# small manifest.plist naming the ID: Apple packaged one firmware once per ID
# (checked on every version of each). Each such iPod takes any of its twins'
# files, and only one of them is offered for download.
TWINS = (frozenset({4, 10}), frozenset({5, 11}), frozenset({3, 6}), frozenset({13, 20}),
         frozenset({14, 17}), frozenset({19, 29}), frozenset({130, 131, 133}))


def _twins_of(number: int) -> list[int]:
    """The other IDs whose firmware is the same as this one's."""
    for group in TWINS:
        if number in group:
            return sorted(group - {number})
    return []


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


def _families_of(ipod) -> list[int]:
    exact = updater_family(getattr(ipod, "sysinfo", {}) or {})
    if exact in _BY_FAMILY:
        return [exact, *_twins_of(exact)]
    return list(FAMILIES.get(ipod.identity.family_key, ()))


def firmware_for(ipod) -> list[Firmware]:
    """The newest firmware for this iPod, as offered for download: exactly one
    when the iPod says which hardware it is (or its family had only one), else
    one for each version of the hardware it could be, leaving out twins (the
    same firmware under another ID). Older versions, and the twins' files,
    are accepted too (all_firmware_for)."""
    offered, covered = [], set()
    for number in _families_of(ipod):
        if number in covered:
            continue
        covered.update([number, *_twins_of(number)])
        offered.append(_BY_FAMILY[number][-1])
    return offered


def all_firmware_for(ipod) -> list[Firmware]:
    """Every firmware this iPod can take, any version."""
    return [f for n in _families_of(ipod) for f in _BY_FAMILY[n]]


def checksums_of(path: str | Path) -> tuple[str, str]:
    """(SHA-1, SHA-256) of a file, read once."""
    sha1, sha256 = hashlib.sha1(), hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            sha1.update(block)
            sha256.update(block)
    return sha1.hexdigest(), sha256.hexdigest()


def check_file(ipod, path: str | Path) -> tuple[Firmware | None, str]:
    """Is this the genuine firmware file for this iPod? (firmware, "") if so,
    else (None, why not)."""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError as error:
        return None, f"The file could not be read ({error.strerror or error})."
    wanted = all_firmware_for(ipod)
    if not wanted:
        return None, "LuxTunes does not know which firmware this iPod takes."
    by_size = [f for f in FIRMWARE if f.size == size]
    if not by_size:
        return None, ("LuxTunes does not recognize this file. It is not one of Apple's iPod "
                      "firmware files, or the download did not finish. Try downloading it "
                      "again.")
    try:
        sha1, sha256 = checksums_of(path)
    except OSError as error:
        return None, f"The file could not be read ({error.strerror or error})."
    found = next((f for f in by_size if f.sha1 == sha1 and f.sha256 == sha256), None)
    if found is None:
        return None, ("This file has been changed or is damaged, so it is not the genuine "
                      "firmware. Try downloading it again.")
    if found not in wanted:
        return None, (f"This file is the {found.label} firmware, which is made for the "
                      f"{found.model}, not for this iPod. This iPod needs "
                      f"{_names(firmware_for(ipod))} (or an older version).")
    return found, ""


def _names(firmwares: list[Firmware]) -> str:
    names = [f.label for f in firmwares]
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + (", or " if len(names) > 2 else " or ") + names[-1]
