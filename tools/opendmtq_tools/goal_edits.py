"""What the client shows of the server's own goals, mails and locked songs: code edits beside patch_apk's, in the same form.

The added code lies in the room of an example menu of the publisher's kit, which is in no screen and never runs; each edit
turns one instruction of the game's own code into a branch there. Both versions have the same code at other places."""

import hashlib


class Was:
    """What lies where added code goes, known by its length and its digest: equal to those very bytes."""

    def __init__(self, length, digest):
        self.length, self.digest = length, digest

    def __len__(self):
        return self.length

    def __eq__(self, other):
        return len(other) == self.length and hashlib.sha256(bytes(other)).hexdigest()[:32] == self.digest

    __hash__ = None


PARTS = [
    # The client asks for a list of settings at the sign-in, text to text. Two helpers read one by its number: the first the
    # number itself, the second the number in Korean and the next one in every other language. Both answer 0 without any.
    ("the words a server sends beside the sign-in", {
        "1.3.4": [
            (0x8CC5DC, Was(96, "515895aed78d0e8a5228b01a1b5fd952"),
             bytes.fromhex(
                "31402de9b04b0fe3b64040e304409fe7004094e5504094e50c4094e5000054e30b00000a08004de20010a0e35954f6eb0010a0e10400a0e1"
                "0020a0e3cb100beb000050e30300000a081090e5000051e30000001a0000a0e304d08de23080bde8")),
            (0x8CC63C, Was(36, "b06dfa8b9b87e5acc6d20dfb03977835"),
             bytes.fromhex("d81402e3b81040e301109fe7001091e5501091e5041091e5000051e301008012deffffea")),
            (0x8CC660, Was(108, "f7f97f677128f18e76405a6ad161c99a"),
             bytes.fromhex(
                "10402de90040a0e11e10a0e30020a0e35a3ef9eb000050e30400a0b11080bdb8941402e3b81040e301109fe7001091e5501091e5041091e5"
                "000051e30500001a0020a0e10400a0e10010a0e30030a0e31040bde88738f9ea011080e20400a0e10020a0e31040bde8513ef9ea")),
            (0x8CC6CC, Was(36, "f35d43a382bd65b06a8238b13e127fec"),
             bytes.fromhex("000050e308209015000052131eff2f0110402de90140a0e1ddffffeb000084e51080bde8")),
        ],
        "1.3.5": [
            (0x993FC8, Was(96, "5e21b28f55bb4226aa2fa6297ca5ab91"),
             bytes.fromhex(
                "31402de91c4008e3ab4040e304409fe7004094e5504094e50c4094e5000054e30b00000a08004de20010a0e35647f3eb0010a0e10400a0e1"
                "0020a0e34a9c09eb000050e30300000a081090e5000051e30000001a0000a0e304d08de23080bde8")),
            (0x994028, Was(36, "b06dfa8b9b87e5acc6d20dfb03977835"),
             bytes.fromhex("e8190ae3ac1040e301109fe7001091e5501091e5041091e5000051e301008012deffffea")),
            (0x99404C, Was(108, "4e301f4924b3c5836a4d3d66eb5850f4"),
             bytes.fromhex(
                "10402de90040a0e11e10a0e30020a0e34425f7eb000050e30400a0b11080bdb8a4190ae3ac1040e301109fe7001091e5501091e5041091e5"
                "000051e30500001a0020a0e10400a0e10010a0e30030a0e31040bde8711ff7ea011080e20400a0e10020a0e31040bde83b25f7ea")),
            (0x9940B8, Was(36, "becebfe2acdd2277a9ea73ab5f2b5009"),
             bytes.fromhex("000050e308209015000052131eff2f0110402de90140a0e1ddffffeb000084e51080bde8")),
        ],
    }),
    # A quest's name, text and goals came from the client's own tables by its number; where the reply has words of its own,
    # those show. The number still has to be one the tables have. The messages after a play say them as well, the goal on a line
    # of its own.
    ("a quest says the server's words", {
        "1.3.4": [
            (0x8CC7B4, Was(112, "17c865fc1e59299e7fd0b687e63b740a"),
             bytes.fromhex(
                "70402de90040a0e10150a0e13aa100eb000050e31000000a0010a0e31de019eb000050e30c00000a0c1090e5010055e1090000aa080090e5"
                "050180e0100090e5101090e5020051e30300001a140090e58cffffeb000050e37080bd180400a0e10510a0e17040bde8f0482de91b9f00ea")),
            (0x8F4490, bytes.fromhex("f0482de9"),
             bytes.fromhex("c760ffea")),
            (0x8CC6F0, Was(132, "cafac79f512eaf5bc340b1a58dc76bb3"),
             bytes.fromhex(
                "f0412de90600a0e13c9800eb010050e3f081bd180600a0e168a100eb0070a0e1100097e5141086e2ebffffeb140097e51c1086e2e8ffffeb"
                "288097e5000058e30d00000a0c4098e5050054e30540a0c3088098e5245096e5014054e2060000ba040188e0100090e5340090e5041185e0"
                "101081e2d8ffffebf6ffffea0100a0e3f081bde8")),
            (0x8F5230, bytes.fromhex("6ef5ffeb"),
             bytes.fromhex("2e5dffeb")),
            (0x8CC774, Was(36, "5c910aaed852bd5d24cbadd05c0f4f0f"),
             bytes.fromhex("79402de9101080e5082080e50060a0e1d9ffffeb7940bde8010053e31eff2f1190a200ea")),
            (0x8F51C8, bytes.fromhex("010053e3"),
             bytes.fromhex("695dffea")),
            (0x8CC798, Was(28, "d46a8c726b0d50b2bb874eb325d321db"),
             bytes.fromhex("07402de90100a0e10a10a0e30020a0e3103a09eb0740bde803a400ea")),
            (0x8F6270, bytes.fromhex("53fdffeb"),
             bytes.fromhex("4859ffeb")),
        ],
        "1.3.5": [
            (0x9941A0, Was(112, "c52ad9d0f860144fb427877aac711174"),
             bytes.fromhex(
                "70402de90040a0e10150a0e16da600eb000050e31000000a0010a0e3251818eb000050e30c00000a0c1090e5010055e1090000aa080090e5"
                "050180e0100090e5101090e5020051e30300001a140090e58cffffeb000050e37080bd180400a0e10510a0e17040bde8f0482de94ea400ea")),
            (0x9BD348, bytes.fromhex("f0482de9"),
             bytes.fromhex("945bffea")),
            (0x9940DC, Was(132, "9e018852209ed8eb543ee4bc1421f563"),
             bytes.fromhex(
                "f0412de90600a0e16b9d00eb010050e3f081bd180600a0e19ba600eb0070a0e1100097e5141086e2ebffffeb140097e51c1086e2e8ffffeb"
                "288097e5000058e30d00000a0c4098e5050054e30540a0c3088098e5245096e5014054e2060000ba040188e0100090e5340090e5041185e0"
                "101081e2d8ffffebf6ffffea0100a0e3f081bde8")),
            (0x9BE0E8, bytes.fromhex("6af5ffeb"),
             bytes.fromhex("fb57ffeb")),
            (0x994160, Was(36, "0d5cfae64ebd13167cafb81a83a42bd0"),
             bytes.fromhex("79402de9101080e5082080e50060a0e1d9ffffeb7940bde8010053e31eff2f11c3a700ea")),
            (0x9BE080, bytes.fromhex("010053e3"),
             bytes.fromhex("3658ffea")),
            (0x994184, Was(28, "756eff155fa4440f5e3b10e7d981167e"),
             bytes.fromhex("07402de90100a0e10a10a0e30020a0e3921507eb0740bde836a900ea")),
            (0x9BF128, bytes.fromhex("53fdffeb"),
             bytes.fromhex("1554ffeb")),
        ],
    }),
    # A mail from the server said "GM sent you a gift of ..." whatever it was; it says the sender's line of the reply when the
    # reply has one.
    ("a mail's row says the server's line", {
        "1.3.4": [
            (0x8CC824, Was(52, "2a6d60b801d4c538b0392771c27c5468"),
             bytes.fromhex("0c1090e5000051e32420d115000052130500000a102091e5000052e308309215000053130200a01183ffff1af04b2de99fb418ea")),
            (0xEF9AD4, bytes.fromhex("f04b2de9"),
             bytes.fromhex("524be7ea")),
        ],
        "1.3.5": [
            (0x994210, Was(52, "cac9aeb21e3efb910197f6da64d3551b"),
             bytes.fromhex("0c1090e5000051e32420d115000052130500000a102091e5000052e308309215000053130200a01183ffff1af04b2de994af16ea")),
            (0xF40094, bytes.fromhex("f04b2de9"),
             bytes.fromhex("5d50e9ea")),
        ],
    }),
    # The tapped mail is kept, and the popup after it says the mail's own text in place of "Got an item".
    ("a mail opens its own words", {
        "1.3.4": [
            (0x8CC858, Was(32, "2dc2994d0b515cc1e69aa84fba52cde1"),
             bytes.fromhex("07402de90000a0e30010a0e360ef11eb0c1096e5a41080e50740bde83d9a1aea")),
            (0xEF8D90, bytes.fromhex("f6e801eb"),
             bytes.fromhex("b04ee7eb")),
            (0x8CC878, Was(60, "fe082e0e792116c21ce601fb47cfcd64"),
             bytes.fromhex(
                "07402de90000a0e30010a0e358ef11eba40090e5000050e3140090150000501308109015000051130cd08d1204e09d146cffff1a0740bde8"
                "98f103ea")),
            (0xEF9060, bytes.fromhex("ac3febeb"),
             bytes.fromhex("044ee7eb")),
        ],
        "1.3.5": [
            (0x994244, Was(32, "2dc2994d0b515cc1e69aa84fba52cde1"),
             bytes.fromhex("07402de90000a0e30010a0e3dae40feb0c1096e5681080e50740bde8332b18ea")),
            (0xF3F358, bytes.fromhex("f57e01eb"),
             bytes.fromhex("b953e9eb")),
            (0x994264, Was(60, "8937db7634562a654392e075c03c2f31"),
             bytes.fromhex(
                "07402de90000a0e30010a0e3d2e40feb680090e5000050e3140090150000501308109015000051130cd08d1204e09d146cffff1a0740bde8"
                "8ba606ea")),
            (0xF3F628, bytes.fromhex("a8f9efeb"),
             bytes.fromhex("0d53e9eb")),
        ],
    }),
    # After a play and after a mail the client asks again for the songs, the settings above and the charts' prices too.
    ("what a play or a mail opened shows at once", {
        "1.3.4": [
            (0x8CC8B4, Was(40, "d2d5005e58f33d6d9bf1f2135d142a4b"),
             bytes.fromhex("01402de90010a0e32d9d1aeb00009de50010a0e306aa1aeb00009de50010a0e34faa1aeb0180bde8")),
            (0x8CC8DC, Was(16, "e117b95103e9e16e0ef3704d6fd4bc10"),
             bytes.fromhex("01402de990a01aeb0140bde8f1ffffea")),
            (0x8CC8EC, Was(16, "9e39b28e6a34bb2616c55d0f7302d5ae"),
             bytes.fromhex("01402de97a9c1aeb0140bde8edffffea")),
            (0xF9F88C, bytes.fromhex("a554ffeb"),
             bytes.fromhex("12b4e4eb")),
            (0xEF8D9C, bytes.fromhex("4feb01eb"),
             bytes.fromhex("d24ee7eb")),
        ],
        "1.3.5": [
            (0x9942A0, Was(40, "7a63fef9ee6ded0d175717fe35f986fc"),
             bytes.fromhex("01402de90010a0e3222e18eb00009de50010a0e3803918eb00009de50010a0e3223a18eb0180bde8")),
            (0x9942C8, Was(16, "e117b95103e9e16e0ef3704d6fd4bc10"),
             bytes.fromhex("01402de98a3118eb0140bde8f1ffffea")),
            (0x9942D8, Was(16, "5ef6b99ed784231746fe551558b4f4f7"),
             bytes.fromhex("01402de96f2d18eb0140bde8edffffea")),
            (0xFB61F8, bytes.fromhex("bfa9ffeb"),
             bytes.fromhex("3278e7eb")),
            (0xF3F364, bytes.fromhex("4d8101eb"),
             bytes.fromhex("db53e9eb")),
        ],
    }),
    # In place of its price on its jacket, and in the popup of its tap, which has one button when the shop does not sell it.
    # One sold for MAX POINT is bought right there, and the shop's own list keeps to what it sells. A song's numbers are its own
    # times ten: 0 and 1 the jacket's words, 2 and 3 the popup's, 4 set when it is not sold, 5 the product it is sold as from the
    # popup, 6 set when the shop leaves it out. A song that is free by the client's own table is not while it has words, and the
    # jacket gets the dark sheet the list of downloads has.
    ("a locked song says what opens it", {
        "1.3.4": [
            (0x8CCB0C, Was(52, "179a664d4e47fce97d00ac60edec0ae5"),
             bytes.fromhex("4810d0e5000051e30000a0031eff2f0110402de9080090e50a10a0e3900100e0aafeffeb000050e30100a0030000a0131080bde8")),
            (0xD3625C, bytes.fromhex("4800d0e5"),
             bytes.fromhex("2a5aeeea")),
            (0x8CC8FC, Was(84, "f0065d0612cb82ce674d1b7ee8c959d2"),
             bytes.fromhex(
                "07402de9080097e50c0090e50010a0e3374a12eb0a10a0e3900100e047ffffeb000050e30800000a04008de5440098e5000050e30400000a"
                "0010a0e316800feb0110a0e30020a0e338540aeb0740bde8109ef7ea")),
            (0xFA1CBC, bytes.fromhex("3449dceb"),
             bytes.fromhex("0eabe4eb")),
            (0x8CC950, Was(52, "2deefd0fdac6e1228970e48d83817702"),
             bytes.fromhex("07402de9080094e50010a0e3234a12eb0a10a0e3900100e0020080e232ffffeb000050e30cd08d1204f09d140740bde864f103ea")),
            (0xD27780, bytes.fromhex("e485f2eb"),
             bytes.fromhex("7294eeeb")),
            (0x8CC984, Was(68, "2e604f525ff1a6056d975ffea6724367"),
             bytes.fromhex(
                "70402de90040a0e12c5094e50010a0e30020a0e3717011eb0010e0e32c1084e50400a0e10510a0e10120a0e30030a0e3067a11eb0400a0e1"
                "0010a0e37040bde85e7d11ea")),
            (0x8CC9C8, Was(188, "dea3c311404ec7bffb2bc44c3b775836"),
             bytes.fromhex(
                "010051e31eff2f01f0412de90040a0e10270a0e1080094e50010a0e3014a12eb0a10a0e3900100e0050080e2f8feffeb0060a0e1500307e3"
                "b80040e300009fe7000090e5d2821eeb0050a0e10010a0e3d2881aeb0500a0e10610a0e10620a0e10030a0e350941aeb0500a0e10010a0e3"
                "289c1aeb0500a0e19bffffeb780e07e3b80040e300009fe7000090e5c0821eebdc104fe2081080e5141094e5101080e5147080e50010a0e1"
                "0500a0e10120a0e30030a0e3f041bde83b891aea")),
            (0x8CCA84, Was(76, "d756b6cf0c8785ef1ad5d275cf385798"),
             bytes.fromhex(
                "1f402de9080094e50010a0e3d64912eb0a10a0e3900104e0050084e2cdfeffeb000050e30c209d15ec104fe208108215040084e2c7feffeb"
                "000050e31f40bde8f848060a0030a0e3c31f06ea")),
            (0xD277D4, bytes.fromhex("b4ddf4eb"),
             bytes.fromhex("aa94eeeb")),
            (0x8CCAD0, Was(60, "b357a3981654a47949c135dc94521f1b"),
             bytes.fromhex(
                "10402de90040a0e17a4b12eb000050e31080bd180400a0e10010a0e3bf4912eb0a10a0e3900100e0060080e2b6feffeb000050e30100a013"
                "1080bde8")),
            (0xA53844, bytes.fromhex("1f300ceb"),
             bytes.fromhex("a1e4f9eb")),
        ],
        "1.3.5": [
            (0x9944F8, Was(52, "c95848965edc32eb7c78cd1cad0d429b"),
             bytes.fromhex("4810d0e5000051e30000a0031eff2f0110402de9080090e50a10a0e3900100e0aafeffeb000050e30100a0030000a0131080bde8")),
            (0xC34528, bytes.fromhex("4800d0e5"),
             bytes.fromhex("f27ff5ea")),
            (0x9942E8, Was(84, "7387c879e75fa65f1735b01f56c39632"),
             bytes.fromhex(
                "07402de9080097e50c0090e50010a0e39e3f10eb0a10a0e3900100e047ffffeb000050e30800000a04008de5440098e5000050e30400000a"
                "0010a0e300750eeb0110a0e30020a0e3c72f08eb0740bde83fb8f4ea")),
            (0xFB8640, bytes.fromhex("7d27dceb"),
             bytes.fromhex("286fe7eb")),
            (0x99433C, Was(52, "2deefd0fdac6e1228970e48d83817702"),
             bytes.fromhex("07402de9080094e50010a0e38a3f10eb0a10a0e3900100e0020080e232ffffeb000050e30cd08d1204f09d140740bde857a606ea")),
            (0xC24A68, bytes.fromhex("9864fceb"),
             bytes.fromhex("33bef5eb")),
            (0x994370, Was(68, "faf987fb2c57d4047869ce6303da9ece"),
             bytes.fromhex(
                "70402de90040a0e1305094e50010a0e30020a0e37e460aeb0010e0e3301084e50400a0e10510a0e10120a0e30030a0e329500aeb0400a0e1"
                "0010a0e37040bde8d7520aea")),
            (0x9943B4, Was(188, "cb13392a0d98047cadda0cce1d69ecb2"),
             bytes.fromhex(
                "010051e31eff2f01f0412de90040a0e10270a0e1080094e50010a0e3683f10eb0a10a0e3900100e0050080e2f8feffeb0060a0e17c080fe3"
                "ac0040e300009fe7000090e5f77e1ceb0050a0e10010a0e3df1a18eb0500a0e10610a0e10620a0e10030a0e3712618eb0500a0e10010a0e3"
                "1d2d18eb0500a0e19bffffebb00300e3ad0040e300009fe7000090e5e57e1cebdc104fe2081080e5141094e5101080e5147080e50010a0e1"
                "0500a0e10120a0e30030a0e3f041bde8481b18ea")),
            (0x994470, Was(76, "6a25c10a99073c170274871520a68b29"),
             bytes.fromhex(
                "1f402de9080094e50010a0e33d3f10eb0a10a0e3900104e0050084e2cdfeffeb000050e30c209d15ec104fe208108215040084e2c7feffeb"
                "000050e31f40bde82fc8050a0030a0e34e9e05ea")),
            (0xC24ABC, bytes.fromhex("ac86fbeb"),
             bytes.fromhex("6bbef5eb")),
            (0x9944BC, Was(60, "142631d4c10b3561d122cc1ed0dd3b34"),
             bytes.fromhex(
                "10402de90040a0e1b34010eb000050e31080bd180400a0e10010a0e3263f10eb0a10a0e3900100e0060080e2b6feffeb000050e30100a013"
                "1080bde8")),
            (0xAFAC5C, bytes.fromhex("cda60aeb"),
             bytes.fromhex("1666faeb")),
        ],
    }),
    # A chart whose price is 0x70000000 or more is locked: the price's box and START's popup say the server's words of that
    # number, 0 and 1 the box's left, 2 and 3 its right, 4 and 5 the popup.
    ("a locked chart says what opens it", {
        "1.3.4": [
            (0x8CCB40, Was(36, "4f6864ab79f5d2cbe23570910c09f6e9"),
             bytes.fromhex("07402de914009de5070250e3020000ba000080e2b8feffeb04008de50740bde88b9df7ea")),
            (0xF9DEBC, bytes.fromhex("b458dceb"),
             bytes.fromhex("1fbbe4eb")),
            (0x8CCB64, Was(36, "020db02264355acb6680217009f395c4"),
             bytes.fromhex("07402de914009de5070250e3020000ba020080e2affeffeb04008de50740bde8829df7ea")),
            (0xF9DEE4, bytes.fromhex("aa58dceb"),
             bytes.fromhex("1ebbe4eb")),
            (0x8CCB88, Was(80, "d7b4ce1fa6991fc1fa3f3cd4a74610b8"),
             bytes.fromhex(
                "0e402de90c0098e50c0090e50010a0e3270c0ceb0c0090e5140090e5070250e30e40bdb80000a0b3cf1506ba040080e29ffeffeb0e40bde8"
                "000050e30020a0110000a0e30030a0e300008de5811f06ea")),
            (0xBCFB98, bytes.fromhex("d509faeb"),
             bytes.fromhex("faf3f3eb")),
        ],
        "1.3.5": [
            (0x99452C, Was(36, "9ee4d26d9e5f2ae68e8e0e3cad973744"),
             bytes.fromhex("07402de914009de5070250e3020000ba000080e2b8feffeb04008de50740bde8bab7f4ea")),
            (0xFB4828, bytes.fromhex("0337dceb"),
             bytes.fromhex("3f7fe7eb")),
            (0x994550, Was(36, "020db02264355acb6680217009f395c4"),
             bytes.fromhex("07402de914009de5070250e3020000ba020080e2affeffeb04008de50740bde8b1b7f4ea")),
            (0xFB4850, bytes.fromhex("f936dceb"),
             bytes.fromhex("3e7fe7eb")),
            (0x994574, Was(80, "2c88a36ecba61195155f468f14a6245a"),
             bytes.fromhex(
                "0e402de90c0098e5100090e50010a0e3ac1d0aeb0c0090e5140090e5070250e30e40bdb80000a0b35a9405ba040080e29ffeffeb0e40bde8"
                "000050e30020a0110000a0e30030a0e300008de50c9e05ea")),
            (0xC1BB88, bytes.fromhex("df76fbeb"),
             bytes.fromhex("79e2f5eb")),
        ],
    }),
    # An item's numbers are its own times ten: 0 and 1 in place of its price, in the list and in the chosen item's panel, 2 and 3
    # the popup of its Purchase, 4 set while it is not for sale.
    ("the item shop says what opens an item", {
        "1.3.4": [
            (0x8CCBD8, Was(44, "aa5372215ad5123e2e21a2415aad7c98"),
             bytes.fromhex("07402de90c0099e50010a0e3ba5e10eb0a10a0e3900100e091feffeb000050e304008d150740bde8639df7ea")),
            (0xD31868, bytes.fromhex("490ae6eb"),
             bytes.fromhex("da6ceeeb")),
            (0x8CCC04, Was(116, "7542b11b9bf79ae785df9c21d81b5b6a"),
             bytes.fromhex(
                "e0402de90050a0e10c0095e50010a0e3ae5e10eb0a10a0e3900106e0040086e26cfeffeb000050e30500a001e040bd08398f110a020086e2"
                "7efeffeb0020a0e10000a0e30010a0e30030a0e308d04de200308de5601f06eb08d08de20010a0e11c0094e50020a0e3a45e00eb0100a0e3"
                "e080bde8")),
            (0xD307D4, bytes.fromhex("510000eb"),
             bytes.fromhex("0a71eeeb")),
            (0x8CCC78, Was(44, "fe4aaaf1c2b645975e1850dec891faa8"),
             bytes.fromhex("07402de90c0098e50010a0e3925e10eb0a10a0e3900100e069feffeb000050e304008d150740bde83b9df7ea")),
            (0xCE56BC, bytes.fromhex("b43ae7eb"),
             bytes.fromhex("6d9defeb")),
        ],
        "1.3.5": [
            (0x9945C4, Was(44, "a682d4bb8014c6f5108629093dd4b360"),
             bytes.fromhex("07402de90c0099e50010a0e31ac40ceb0a10a0e3900100e091feffeb000050e304008d150740bde892b7f4ea")),
            (0xC2FBB8, bytes.fromhex("1f4aeaeb"),
             bytes.fromhex("8192f5eb")),
            (0x9945F0, Was(116, "33d0ea6c0ee2610bbe1e20cfecf8adbf"),
             bytes.fromhex(
                "e0402de90050a0e10c0095e50010a0e30ec40ceb0a10a0e3900106e0040086e26cfeffeb000050e30500a001e040bd08ce660a0a020086e2"
                "7efeffeb0020a0e10000a0e30010a0e30030a0e308d04de200308de5eb9d05eb08d08de20010a0e11c0094e50020a0e3ac5e00eb0100a0e3"
                "e080bde8")),
            (0xC2E014, bytes.fromhex("510000eb"),
             bytes.fromhex("7599f5eb")),
            (0x994664, Was(44, "63505950e8d676c77f2bac150f642918"),
             bytes.fromhex("07402de90c0098e50010a0e3f2c30ceb0a10a0e3900100e069feffeb000050e304008d150740bde86ab7f4ea")),
            (0xCC6670, bytes.fromhex("71efe7eb"),
             bytes.fromhex("fb37f3eb")),
        ],
    }),
    # The lobby's two buttons and the menu's one are hidden on the screens and shown while the settings' numbers -1, -3 and -2
    # are set; the menu then has its four buttons where the game had them.
    ("QUEST, MUSIC SHOP and MESSAGE show while the server has any", {
        "1.3.4": [
            (0x8CCCA4, Was(60, "525795ce492ab9a3cbab083525aa2a15"),
             bytes.fromhex(
                "70402de90040a0e10100a0e149feffeb000050e30150a0130050a0030400a0e10010a0e3327f0feb0510a0e10020a0e354530aeb0500a0e1"
                "7080bde8")),
            (0x8CCCE0, Was(80, "26ae755806125a17515e5a0c7de5eb7e"),
             bytes.fromhex(
                "70402de90040a0e1a16611eb140094e50010a0e3d8520aeb0010a0e34a6d1beb0040a0e10010e0e3e5ffffeb0400a0e10010a0e3446d1beb"
                "0410a0e30020a0e316711beb0210e0e3ddffffeb7080bde8")),
            (0x8CCD30, Was(168, "f9b84cf06180f7e1f4c757bdfadcc973"),
             bytes.fromhex(
                "f0412de908d04de20040a0e155ad18eb080094e5080090e50010a0e3c2520aeb0010a0e3346d1beb0010a0e3326d1beb0040a0e10110e0e3"
                "cdffffeb000050e31200000a0400a0e10010a0e32a6d1beb0040a0e10150a0e338608fe20400a0e10510a0e10020a0e3f8701beb041096e4"
                "002000e3a82244e30030a0e300308de5936b1beb015085e2050055e3f2ffff1a08d08de2f081bde800c005c400002cc300003e4300400a44")),
            (0xD2667C, bytes.fromhex("3c0000eb"),
             bytes.fromhex("9799eeeb")),
            (0xEF7B6C, bytes.fromhex("c90100eb"),
             bytes.fromhex("6f54e7eb")),
        ],
        "1.3.5": [
            (0x994690, Was(60, "ed1612f1ea79e15eeec8fb3f8c3e01ad"),
             bytes.fromhex(
                "70402de90040a0e10100a0e149feffeb000050e30150a0130050a0030400a0e10010a0e31c740eeb0510a0e10020a0e3e32e08eb0500a0e1"
                "7080bde8")),
            (0x9946CC, Was(80, "d95889cd89172991dbe6f2c661bb71db"),
             bytes.fromhex(
                "70402de90040a0e14a3c0aeb140094e50010a0e3672e08eb0010a0e3c25d19eb0040a0e10010e0e3e5ffffeb0400a0e10010a0e3bc5d19eb"
                "0510a0e30020a0e38e6119eb0210e0e3ddffffeb7080bde8")),
            (0x99471C, Was(168, "0d420323be3fa053e6463a17ec55f66d"),
             bytes.fromhex(
                "f0412de908d04de20040a0e128a816eb080094e5080090e50010a0e3512e08eb0010a0e3ac5d19eb0010a0e3aa5d19eb0040a0e10110e0e3"
                "cdffffeb000050e31200000a0400a0e10010a0e3a25d19eb0040a0e10150a0e338608fe20400a0e10510a0e10020a0e3706119eb041096e4"
                "002000e3a82244e30030a0e300308de50b5c19eb015085e2050055e3f2ffff1a08d08de2f081bde800c005c400002cc300003e4300400a44")),
            (0xC2370C, bytes.fromhex("3c0000eb"),
             bytes.fromhex("eec3f5eb")),
            (0xF3E0A4, bytes.fromhex("c90100eb"),
             bytes.fromhex("9c59e9eb")),
        ],
    }),
]

# What the edit is called, in the build's log and by what goes with it.
GOALS = "locks, quests and mails from the server"
# The parts call one another, so they are one edit, taken whole or not at all.
GOAL_EDITS = [(GOALS, {version: [part for _, versions in PARTS for part in versions[version]] for version in ("1.3.4", "1.3.5")})]
