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
    # those show, and an empty text takes no lines of the detail. The number still has to be
    # one the tables have. The messages after a play say them as well, the goal on a line of its own. A place that has no quest any
    # more is empty: the client kept the one before in it, and ended as that one was done.
    ("a quest says the server's words", {
        "1.3.4": [
            (0x8CC84C, Was(44, "c8d3f4c8507433f9d2318d54eedde080"),
             bytes.fromhex("0080a0e10030a0e3103080e5143080e5183080e5080090e5000050e31030801514308015183080151eff2fe1")),
            (0xA5B8D8, bytes.fromhex("0080a0e1"),
             bytes.fromhex("dbc3f9eb")),
            (0x8CC838, Was(20, "8343008db0cc451bf7b6edaf97d4d310"),
             bytes.fromhex("08c091e500005ce340e08e021eff2f010d3909ea")),
            (0x8F5508, bytes.fromhex("dd9508eb"),
             bytes.fromhex("ca5cffeb")),
            (0x8CC7C8, Was(112, "d7f7ddc282c344273bb9175234f43e1e"),
             bytes.fromhex(
                "70402de90040a0e10150a0e135a100eb000050e31000000a0010a0e318e019eb000050e30c00000a0c1090e5010055e1090000aa080090e5"
                "050180e0100090e5101090e5020051e30300001a140090e587ffffeb000050e37080bd180400a0e10510a0e17040bde8f0482de9169f00ea")),
            (0x8F4490, bytes.fromhex("f0482de9"),
             bytes.fromhex("cc60ffea")),
            (0x8CC6F0, Was(152, "fae54e4bd7175a2fd19497185f378443"),
             bytes.fromhex(
                "f0412de90600a0e13c9800eb010050e3f081bd180600a0e168a100eb0070a0e1100097e5141086e2ebffffeb140097e5000050e30400000a"
                "1c1086e2082090e5000052e300008105e3ffff1b288097e5000058e30d00000a0c4098e5050054e30540a0c3088098e5245096e5014054e2"
                "060000ba040188e0100090e5340090e5041185e0101081e2d3ffffebf6ffffea0100a0e3f081bde8")),
            (0x8F5230, bytes.fromhex("6ef5ffeb"),
             bytes.fromhex("2e5dffeb")),
            (0x8CC788, Was(36, "4398b3bd62b320a6555cddd73d752a18"),
             bytes.fromhex("79402de9101080e5082080e50060a0e1d4ffffeb7940bde8010053e31eff2f118ba200ea")),
            (0x8F51C8, bytes.fromhex("010053e3"),
             bytes.fromhex("6e5dffea")),
            (0x8CC7AC, Was(28, "d27627a23434ab3cf8de26500e50c7dd"),
             bytes.fromhex("07402de90100a0e10a10a0e30020a0e30b3a09eb0740bde8fea300ea")),
            (0x8F6270, bytes.fromhex("53fdffeb"),
             bytes.fromhex("4d59ffeb")),
        ],
        "1.3.5": [
            (0x994238, Was(44, "01dd44ed1394d5c58102b9306c5c2d54"),
             bytes.fromhex("0080a0e10030a0e3103080e5143080e5183080e5080090e5000050e31030801514308015183080151eff2fe1")),
            (0xB02EFC, bytes.fromhex("0080a0e1"),
             bytes.fromhex("cd44faeb")),
            (0x994224, Was(20, "8343008db0cc451bf7b6edaf97d4d310"),
             bytes.fromhex("08c091e500005ce340e08e021eff2f018f1407ea")),
            (0x9BE3C0, bytes.fromhex("2c6c06eb"),
             bytes.fromhex("9757ffeb")),
            (0x9941B4, Was(112, "4c5c26220e11048fff9658f7cd4939a9"),
             bytes.fromhex(
                "70402de90040a0e10150a0e168a600eb000050e31000000a0010a0e3201818eb000050e30c00000a0c1090e5010055e1090000aa080090e5"
                "050180e0100090e5101090e5020051e30300001a140090e587ffffeb000050e37080bd180400a0e10510a0e17040bde8f0482de949a400ea")),
            (0x9BD348, bytes.fromhex("f0482de9"),
             bytes.fromhex("995bffea")),
            (0x9940DC, Was(152, "b2dde0757fbba53bf02ed06be7a11ea3"),
             bytes.fromhex(
                "f0412de90600a0e16b9d00eb010050e3f081bd180600a0e19ba600eb0070a0e1100097e5141086e2ebffffeb140097e5000050e30400000a"
                "1c1086e2082090e5000052e300008105e3ffff1b288097e5000058e30d00000a0c4098e5050054e30540a0c3088098e5245096e5014054e2"
                "060000ba040188e0100090e5340090e5041185e0101081e2d3ffffebf6ffffea0100a0e3f081bde8")),
            (0x9BE0E8, bytes.fromhex("6af5ffeb"),
             bytes.fromhex("fb57ffeb")),
            (0x994174, Was(36, "f8e5606a009796e8fa766d23e9cfb758"),
             bytes.fromhex("79402de9101080e5082080e50060a0e1d4ffffeb7940bde8010053e31eff2f11bea700ea")),
            (0x9BE080, bytes.fromhex("010053e3"),
             bytes.fromhex("3b58ffea")),
            (0x994198, Was(28, "e68a1613ee6e2eb973f6fd19f6648bff"),
             bytes.fromhex("07402de90100a0e10a10a0e30020a0e38d1507eb0740bde831a900ea")),
            (0x9BF128, bytes.fromhex("53fdffeb"),
             bytes.fromhex("1a54ffeb")),
        ],
    }),
    # A mail from the server said "GM sent you a gift of ..." whatever it was; it says the sender's line of the reply when the
    # reply has one. One that stays, its time left below zero, says no time.
    ("a mail's row says the server's line", {
        "1.3.4": [
            (0x8CC878, Was(52, "eab4626b159d5a4d0e90b5b7d24af027"),
             bytes.fromhex("0c1090e5000051e32420d115000052130500000a102091e5000052e308309215000053130200a0116effff1af04b2de98ab418ea")),
            (0xEF9AD4, bytes.fromhex("f04b2de9"),
             bytes.fromhex("674be7ea")),
            (0x8CC8AC, Was(40, "8dda9299a54f21e605d6372c64b7a5f2"),
             bytes.fromhex("08402de9cc011deb000050e30880bda80c0094e50010a0e30020a0e3319ef7eb10d04be2f088bde8")),
            (0xEF98CC, bytes.fromhex("c54d04eb"),
             bytes.fromhex("f64be7eb")),
        ],
        "1.3.5": [
            (0x994264, Was(52, "d2d654f09ab5352e8f4b652336423fe3"),
             bytes.fromhex("0c1090e5000051e32420d115000052130500000a102091e5000052e308309215000053130200a0116effff1af04b2de97faf16ea")),
            (0xF40094, bytes.fromhex("f04b2de9"),
             bytes.fromhex("7250e9ea")),
            (0x994298, Was(40, "d3cb310c7c555aad22dfb633819f34f2"),
             bytes.fromhex("08402de98fd81aeb000050e30880bda80c0094e50010a0e30020a0e360b8f4eb10d04be2f088bde8")),
            (0xF3FE8C, bytes.fromhex("932904eb"),
             bytes.fromhex("0151e9eb")),
        ],
    }),
    # The tapped mail is kept, and the popup after it says the mail's own text in place of "Got an item".
    ("a mail opens its own words", {
        "1.3.4": [
            (0x8CC8D4, Was(32, "14de3b34e575342922f077c9ae553ed6"),
             bytes.fromhex("07402de90000a0e30010a0e341ef11eb0c1096e5a41080e50740bde81e9a1aea")),
            (0xEF8D90, bytes.fromhex("f6e801eb"),
             bytes.fromhex("cf4ee7eb")),
            (0x8CC8F4, Was(60, "6cc385629efb4f39db71a2070f6c1a26"),
             bytes.fromhex(
                "07402de90000a0e30010a0e339ef11eba40090e5000050e3140090150000501308109015000051130cd08d1204e09d144dffff1a0740bde8"
                "79f103ea")),
            (0xEF9060, bytes.fromhex("ac3febeb"),
             bytes.fromhex("234ee7eb")),
        ],
        "1.3.5": [
            (0x9942C0, Was(32, "b59e147a7e0949706d0c4d28b3d1502b"),
             bytes.fromhex("07402de90000a0e30010a0e3bbe40feb0c1096e5681080e50740bde8142b18ea")),
            (0xF3F358, bytes.fromhex("f57e01eb"),
             bytes.fromhex("d853e9eb")),
            (0x9942E0, Was(60, "16ace06e833e20e068cd400c6828f397"),
             bytes.fromhex(
                "07402de90000a0e30010a0e3b3e40feb680090e5000050e3140090150000501308109015000051130cd08d1204e09d144dffff1a0740bde8"
                "6ca606ea")),
            (0xF3F628, bytes.fromhex("a8f9efeb"),
             bytes.fromhex("2c53e9eb")),
        ],
    }),
    # After a play and after a mail the client asks again for the songs, the settings above and the charts' prices too.
    ("what a play or a mail opened shows at once", {
        "1.3.4": [
            (0x8CC930, Was(40, "60258f298e18ff37247cd0131c921375"),
             bytes.fromhex("01402de90010a0e30e9d1aeb00009de50010a0e3e7a91aeb00009de50010a0e330aa1aeb0180bde8")),
            (0x8CC958, Was(16, "e9a14cf95d1407f0da48e8d4e6f8ff34"),
             bytes.fromhex("01402de971a01aeb0140bde8f1ffffea")),
            (0x8CC968, Was(16, "2471ae544f2edefe2785d695c60701ce"),
             bytes.fromhex("01402de95b9c1aeb0140bde8edffffea")),
            (0xF9F88C, bytes.fromhex("a554ffeb"),
             bytes.fromhex("31b4e4eb")),
            (0xEF8D9C, bytes.fromhex("4feb01eb"),
             bytes.fromhex("f14ee7eb")),
        ],
        "1.3.5": [
            (0x99431C, Was(40, "7cdc73c8349b6a4778d201353744dec4"),
             bytes.fromhex("01402de90010a0e3032e18eb00009de50010a0e3613918eb00009de50010a0e3033a18eb0180bde8")),
            (0x994344, Was(16, "e9a14cf95d1407f0da48e8d4e6f8ff34"),
             bytes.fromhex("01402de96b3118eb0140bde8f1ffffea")),
            (0x994354, Was(16, "2471ae544f2edefe2785d695c60701ce"),
             bytes.fromhex("01402de9502d18eb0140bde8edffffea")),
            (0xFB61F8, bytes.fromhex("bfa9ffeb"),
             bytes.fromhex("5178e7eb")),
            (0xF3F364, bytes.fromhex("4d8101eb"),
             bytes.fromhex("fa53e9eb")),
        ],
    }),
    # In place of its price on its jacket, and in the popup of its tap, which has one button when the shop does not sell it.
    # One sold for MAX POINT is bought right there, and the shop's own list keeps to what it sells. A song's numbers are its own
    # times ten: 0 and 1 the jacket's words, 2 and 3 the popup's, 4 set when it is not sold, 5 the product it is sold as from the
    # popup, 6 set when the shop leaves it out. A song that is free by the client's own table is not while it has words, and the
    # jacket gets the dark sheet the list of downloads has.
    ("a locked song says what opens it", {
        "1.3.4": [
            (0x8CCB88, Was(52, "94ff2c2dff0d13a4836bb7414b9063c9"),
             bytes.fromhex("4810d0e5000051e30000a0031eff2f0110402de9080090e50a10a0e3900100e08bfeffeb000050e30100a0030000a0131080bde8")),
            (0xD3625C, bytes.fromhex("4800d0e5"),
             bytes.fromhex("495aeeea")),
            (0x8CC978, Was(84, "ec0e67c1128f5e891780a02319348f2e"),
             bytes.fromhex(
                "07402de9080097e50c0090e50010a0e3184a12eb0a10a0e3900100e028ffffeb000050e30800000a04008de5440098e5000050e30400000a"
                "0010a0e3f77f0feb0110a0e30020a0e319540aeb0740bde8f19df7ea")),
            (0xFA1CBC, bytes.fromhex("3449dceb"),
             bytes.fromhex("2dabe4eb")),
            (0x8CC9CC, Was(52, "7628ac7b2cac715b2decf4fdea04b496"),
             bytes.fromhex("07402de9080094e50010a0e3044a12eb0a10a0e3900100e0020080e213ffffeb000050e30cd08d1204f09d140740bde845f103ea")),
            (0xD27780, bytes.fromhex("e485f2eb"),
             bytes.fromhex("9194eeeb")),
            (0x8CCA00, Was(68, "64681b4c5d9d0413922f200713b5e8e6"),
             bytes.fromhex(
                "70402de90040a0e12c5094e50010a0e30020a0e3527011eb0010e0e32c1084e50400a0e10510a0e10120a0e30030a0e3e77911eb0400a0e1"
                "0010a0e37040bde83f7d11ea")),
            (0x8CCA44, Was(188, "72e87e0c5b899d45c7e4061dbed1fb1c"),
             bytes.fromhex(
                "010051e31eff2f01f0412de90040a0e10270a0e1080094e50010a0e3e24912eb0a10a0e3900100e0050080e2d9feffeb0060a0e1d40207e3"
                "b80040e300009fe7000090e5b3821eeb0050a0e10010a0e3b3881aeb0500a0e10610a0e10620a0e10030a0e331941aeb0500a0e10010a0e3"
                "099c1aeb0500a0e19bffffebfc0d07e3b80040e300009fe7000090e5a1821eebdc104fe2081080e5141094e5101080e5147080e50010a0e1"
                "0500a0e10120a0e30030a0e3f041bde81c891aea")),
            (0x8CCB00, Was(76, "b1c09291bdc294ebe9bad7545ef0eb85"),
             bytes.fromhex(
                "1f402de9080094e50010a0e3b74912eb0a10a0e3900104e0050084e2aefeffeb000050e30c209d15ec104fe208108215040084e2a8feffeb"
                "000050e31f40bde8d948060a0030a0e3a41f06ea")),
            (0xD277D4, bytes.fromhex("b4ddf4eb"),
             bytes.fromhex("c994eeeb")),
            (0x8CCB4C, Was(60, "073d3da6b93f0da0a330ee8427202140"),
             bytes.fromhex(
                "10402de90040a0e15b4b12eb000050e31080bd180400a0e10010a0e3a04912eb0a10a0e3900100e0060080e297feffeb000050e30100a013"
                "1080bde8")),
            (0xA53844, bytes.fromhex("1f300ceb"),
             bytes.fromhex("c0e4f9eb")),
        ],
        "1.3.5": [
            (0x994574, Was(52, "5b8e6e0e0a7c9cbc826d9aed5783fcb6"),
             bytes.fromhex("4810d0e5000051e30000a0031eff2f0110402de9080090e50a10a0e3900100e08bfeffeb000050e30100a0030000a0131080bde8")),
            (0xC34528, bytes.fromhex("4800d0e5"),
             bytes.fromhex("1180f5ea")),
            (0x994364, Was(84, "7b78608b76422f94a9f4332d1b8d65eb"),
             bytes.fromhex(
                "07402de9080097e50c0090e50010a0e37f3f10eb0a10a0e3900100e028ffffeb000050e30800000a04008de5440098e5000050e30400000a"
                "0010a0e3e1740eeb0110a0e30020a0e3a82f08eb0740bde820b8f4ea")),
            (0xFB8640, bytes.fromhex("7d27dceb"),
             bytes.fromhex("476fe7eb")),
            (0x9943B8, Was(52, "c6334960649b5b31d6a98bd490538d31"),
             bytes.fromhex("07402de9080094e50010a0e36b3f10eb0a10a0e3900100e0020080e213ffffeb000050e30cd08d1204f09d140740bde838a606ea")),
            (0xC24A68, bytes.fromhex("9864fceb"),
             bytes.fromhex("52bef5eb")),
            (0x9943EC, Was(68, "79e54665de686ed0a9f85900f79b8884"),
             bytes.fromhex(
                "70402de90040a0e1305094e50010a0e30020a0e35f460aeb0010e0e3301084e50400a0e10510a0e10120a0e30030a0e30a500aeb0400a0e1"
                "0010a0e37040bde8b8520aea")),
            (0x994430, Was(188, "6027b41383ef659a19937a4addf438cf"),
             bytes.fromhex(
                "010051e31eff2f01f0412de90040a0e10270a0e1080094e50010a0e3493f10eb0a10a0e3900100e0050080e2d9feffeb0060a0e100080fe3"
                "ac0040e300009fe7000090e5d87e1ceb0050a0e10010a0e3c01a18eb0500a0e10610a0e10620a0e10030a0e3522618eb0500a0e10010a0e3"
                "fe2c18eb0500a0e19bffffeb340300e3ad0040e300009fe7000090e5c67e1cebdc104fe2081080e5141094e5101080e5147080e50010a0e1"
                "0500a0e10120a0e30030a0e3f041bde8291b18ea")),
            (0x9944EC, Was(76, "e9403b634bf01b4f1d87a8a4d94d7ee0"),
             bytes.fromhex(
                "1f402de9080094e50010a0e31e3f10eb0a10a0e3900104e0050084e2aefeffeb000050e30c209d15ec104fe208108215040084e2a8feffeb"
                "000050e31f40bde810c8050a0030a0e32f9e05ea")),
            (0xC24ABC, bytes.fromhex("ac86fbeb"),
             bytes.fromhex("8abef5eb")),
            (0x994538, Was(60, "cac411d36d11adfbcd819bf3a8f53065"),
             bytes.fromhex(
                "10402de90040a0e1944010eb000050e31080bd180400a0e10010a0e3073f10eb0a10a0e3900100e0060080e297feffeb000050e30100a013"
                "1080bde8")),
            (0xAFAC5C, bytes.fromhex("cda60aeb"),
             bytes.fromhex("3566faeb")),
        ],
    }),
    # A chart whose price is 0x70000000 or more is locked: the price's box and START's popup say the server's words of that
    # number, 0 and 1 the box's left, 2 and 3 its right, 4 and 5 the popup.
    ("a locked chart says what opens it", {
        "1.3.4": [
            (0x8CCBBC, Was(36, "c338b9d5d30040a31d5c476cb59986c3"),
             bytes.fromhex("07402de914009de5070250e3020000ba000080e299feffeb04008de50740bde86c9df7ea")),
            (0xF9DEBC, bytes.fromhex("b458dceb"),
             bytes.fromhex("3ebbe4eb")),
            (0x8CCBE0, Was(36, "36a8df369784b1801345094553adc925"),
             bytes.fromhex("07402de914009de5070250e3020000ba020080e290feffeb04008de50740bde8639df7ea")),
            (0xF9DEE4, bytes.fromhex("aa58dceb"),
             bytes.fromhex("3dbbe4eb")),
            (0x8CCC04, Was(80, "e3a8c51ef4b6a5f3dddf045469808975"),
             bytes.fromhex(
                "0e402de90c0098e50c0090e50010a0e3080c0ceb0c0090e5140090e5070250e30e40bdb80000a0b3b01506ba040080e280feffeb0e40bde8"
                "000050e30020a0110000a0e30030a0e300008de5621f06ea")),
            (0xBCFB98, bytes.fromhex("d509faeb"),
             bytes.fromhex("19f4f3eb")),
        ],
        "1.3.5": [
            (0x9945A8, Was(36, "6466a09054e52a969489275a8209303d"),
             bytes.fromhex("07402de914009de5070250e3020000ba000080e299feffeb04008de50740bde89bb7f4ea")),
            (0xFB4828, bytes.fromhex("0337dceb"),
             bytes.fromhex("5e7fe7eb")),
            (0x9945CC, Was(36, "a449af6e99621268b85d1c72d1421b92"),
             bytes.fromhex("07402de914009de5070250e3020000ba020080e290feffeb04008de50740bde892b7f4ea")),
            (0xFB4850, bytes.fromhex("f936dceb"),
             bytes.fromhex("5d7fe7eb")),
            (0x9945F0, Was(80, "cac2021af2e493675a54c351a9661546"),
             bytes.fromhex(
                "0e402de90c0098e5100090e50010a0e38d1d0aeb0c0090e5140090e5070250e30e40bdb80000a0b33b9405ba040080e280feffeb0e40bde8"
                "000050e30020a0110000a0e30030a0e300008de5ed9d05ea")),
            (0xC1BB88, bytes.fromhex("df76fbeb"),
             bytes.fromhex("98e2f5eb")),
        ],
    }),
    # An item's numbers are its own times ten: 0 and 1 in place of its price, in the list and in the chosen item's panel, 2 and 3
    # the popup of its Purchase, 4 set while it is not for sale.
    ("the item shop says what opens an item", {
        "1.3.4": [
            (0x8CCC54, Was(44, "efcb87aa0f1a08cda9479338a06d390f"),
             bytes.fromhex("07402de90c0099e50010a0e39b5e10eb0a10a0e3900100e072feffeb000050e304008d150740bde8449df7ea")),
            (0xD31868, bytes.fromhex("490ae6eb"),
             bytes.fromhex("f96ceeeb")),
            (0x8CCC80, Was(116, "3000f098b292bd433b7c241193751088"),
             bytes.fromhex(
                "e0402de90050a0e10c0095e50010a0e38f5e10eb0a10a0e3900106e0040086e24dfeffeb000050e30500a001e040bd081a8f110a020086e2"
                "5ffeffeb0020a0e10000a0e30010a0e30030a0e308d04de200308de5411f06eb08d08de20010a0e11c0094e50020a0e3855e00eb0100a0e3"
                "e080bde8")),
            (0xD307D4, bytes.fromhex("510000eb"),
             bytes.fromhex("2971eeeb")),
            (0x8CCCF4, Was(44, "fa054500aa0d3f81ac0b61fdfda99790"),
             bytes.fromhex("07402de90c0098e50010a0e3735e10eb0a10a0e3900100e04afeffeb000050e304008d150740bde81c9df7ea")),
            (0xCE56BC, bytes.fromhex("b43ae7eb"),
             bytes.fromhex("8c9defeb")),
        ],
        "1.3.5": [
            (0x994640, Was(44, "f26ae307e63637ed1881211a9dd40ce1"),
             bytes.fromhex("07402de90c0099e50010a0e3fbc30ceb0a10a0e3900100e072feffeb000050e304008d150740bde873b7f4ea")),
            (0xC2FBB8, bytes.fromhex("1f4aeaeb"),
             bytes.fromhex("a092f5eb")),
            (0x99466C, Was(116, "883e2ae3d2656da15d925b1e314b0dcc"),
             bytes.fromhex(
                "e0402de90050a0e10c0095e50010a0e3efc30ceb0a10a0e3900106e0040086e24dfeffeb000050e30500a001e040bd08af660a0a020086e2"
                "5ffeffeb0020a0e10000a0e30010a0e30030a0e308d04de200308de5cc9d05eb08d08de20010a0e11c0094e50020a0e38d5e00eb0100a0e3"
                "e080bde8")),
            (0xC2E014, bytes.fromhex("510000eb"),
             bytes.fromhex("9499f5eb")),
            (0x9946E0, Was(44, "a7337ca46ecb601bbfa61d790e9f3fa8"),
             bytes.fromhex("07402de90c0098e50010a0e3d3c30ceb0a10a0e3900100e04afeffeb000050e304008d150740bde84bb7f4ea")),
            (0xCC6670, bytes.fromhex("71efe7eb"),
             bytes.fromhex("1a38f3eb")),
        ],
    }),
    # The lobby's two buttons and the menu's one are hidden on the screens and shown while the settings' numbers -1, -3 and -2
    # are set; the menu then has its four buttons where the game had them.
    ("QUEST, MUSIC SHOP and MESSAGE show while the server has any", {
        "1.3.4": [
            (0x8CCD20, Was(60, "d876e7811eeee752b7155f36c296d07b"),
             bytes.fromhex(
                "70402de90040a0e10100a0e12afeffeb000050e30150a0130050a0030400a0e10010a0e3137f0feb0510a0e10020a0e335530aeb0500a0e1"
                "7080bde8")),
            (0x8CCD5C, Was(80, "82ba71369f7f2078b53b0b90f0765352"),
             bytes.fromhex(
                "70402de90040a0e1826611eb140094e50010a0e3b9520aeb0010a0e32b6d1beb0040a0e10010e0e3e5ffffeb0400a0e10010a0e3256d1beb"
                "0410a0e30020a0e3f7701beb0210e0e3ddffffeb7080bde8")),
            (0x8CCDAC, Was(168, "fde8a7e47b51b19134628b2e03930495"),
             bytes.fromhex(
                "f0412de908d04de20040a0e136ad18eb080094e5080090e50010a0e3a3520aeb0010a0e3156d1beb0010a0e3136d1beb0040a0e10110e0e3"
                "cdffffeb000050e31200000a0400a0e10010a0e30b6d1beb0040a0e10150a0e338608fe20400a0e10510a0e10020a0e3d9701beb041096e4"
                "002000e3a82244e30030a0e300308de5746b1beb015085e2050055e3f2ffff1a08d08de2f081bde800c005c400002cc300003e4300400a44")),
            (0xD2667C, bytes.fromhex("3c0000eb"),
             bytes.fromhex("b699eeeb")),
            (0xEF7B6C, bytes.fromhex("c90100eb"),
             bytes.fromhex("8e54e7eb")),
        ],
        "1.3.5": [
            (0x99470C, Was(60, "d876e7811eeee752b7155f36c296d07b"),
             bytes.fromhex(
                "70402de90040a0e10100a0e12afeffeb000050e30150a0130050a0030400a0e10010a0e3fd730eeb0510a0e10020a0e3c42e08eb0500a0e1"
                "7080bde8")),
            (0x994748, Was(80, "39e9befe149a2bc4c8adc91ff7bd647b"),
             bytes.fromhex(
                "70402de90040a0e12b3c0aeb140094e50010a0e3482e08eb0010a0e3a35d19eb0040a0e10010e0e3e5ffffeb0400a0e10010a0e39d5d19eb"
                "0510a0e30020a0e36f6119eb0210e0e3ddffffeb7080bde8")),
            (0x994798, Was(168, "df01a60fa9af890f49649dbd3554afe5"),
             bytes.fromhex(
                "f0412de908d04de20040a0e109a816eb080094e5080090e50010a0e3322e08eb0010a0e38d5d19eb0010a0e38b5d19eb0040a0e10110e0e3"
                "cdffffeb000050e31200000a0400a0e10010a0e3835d19eb0040a0e10150a0e338608fe20400a0e10510a0e10020a0e3516119eb041096e4"
                "002000e3a82244e30030a0e300308de5ec5b19eb015085e2050055e3f2ffff1a08d08de2f081bde800c005c400002cc300003e4300400a44")),
            (0xC2370C, bytes.fromhex("3c0000eb"),
             bytes.fromhex("0dc4f5eb")),
            (0xF3E0A4, bytes.fromhex("c90100eb"),
             bytes.fromhex("bb59e9eb")),
        ],
    }),
    # As soon as any chart of a LINE had a price the client put up its page with price boxes, which has three buttons, and EASY was
    # not to be chosen. Four charts keep the page of four buttons, with the boxes under them and one more for EASY.
    ("a LINE with EASY keeps its four buttons beside a price or a lock", {
        "1.3.4": [
            (0x8CCE54, Was(264, "d6e902422668f4c5b5a5834c4ac5f76b"),
             bytes.fromhex(
                "f0472de908d04de2304090e50c1094e5030051e33900001a085094e5105095e50500a0e10010a0e3b1d705eb0060a0e10010a0e3141086e5"
                "080095e571520aeb0010a0e3e36c1beb0020a0e10000a0e300008de5081095e50030a0e318f118eb080086e50c70a0e3070095e70010a0e3"
                "587e0feb0080a0e10090a0e3080095e50010a0e35f520aeb0910a0e10020a0e3a5701beb080050e101908912f6ffff1a080096e50010a0e3"
                "56520aeb0910a0e10020a0e39c701beb0080a0e1070095e70010a0e3129b05eb0010a0e10800a0e10020a0e362830feb070086e7047087e2"
                "140057e3dfffff1a003094e504308de508204de20400a0e10610a0e1ed9ceaeb08d08de2f087bde8")),
            (0x8CCF5C, Was(16, "fb181b59bab6ac694d26a26eafa933f9"),
             bytes.fromhex("0f502de9bbffffeb0f50bde8ea5d11ea")),
            (0x8CCF6C, Was(284, "f5e7c88e898b72210e532eff0fb9b504"),
             bytes.fromhex(
                "ff412de908d04de20040a0e10050a0e3010051e32900001ab2ffffeb10209de5000052e30400000a0c2092e5040052e30150a0030030a003"
                "0c308d050060a0e30c0094e5010055e31c009005200090150010a0e325520aeb0070a0e1300094e5080090e5060180e0108090e5080098e5"
                "0010a0e31d520aeb0710a0e10070a0e10020a0e30030a0e31e6d1beb141098e5051181e060208fe2011192e7002000e3dd234ce30030a0e3"
                "00308de50700a0e1f86a1beb016086e2040056e3dfffff1a0c0094e51c0090e50010a0e307520aeb0010a0e30020a0e3010055e318224403"
                "0030a0e300308de5ea6a1beb08d08de2ff41bde800482de93b5811ea004005c4004005c4000000000040054400002dc4000061c300007243"
                "00803144")),
            (0xBD0374, bytes.fromhex("e75005eb"),
             bytes.fromhex("f8f2f3eb")),
            (0xD23154, bytes.fromhex("00482de9"),
             bytes.fromhex("84a7eeea")),
        ],
        "1.3.5": [
            (0x994840, Was(264, "630fece4bb23bc8f46b88bef7652bd88"),
             bytes.fromhex(
                "f0472de908d04de2304090e50c1094e5030051e33900001a085094e5105095e50500a0e10010a0e30a0a03eb0060a0e10010a0e3141086e5"
                "080095e5002e08eb0010a0e35b5d19eb0020a0e10000a0e300008de5081095e50030a0e32ae816eb080086e50c70a0e3070095e70010a0e3"
                "42730eeb0080a0e10090a0e3080095e50010a0e3ee2d08eb0910a0e10020a0e31d6119eb080050e101908912f6ffff1a080096e50010a0e3"
                "e52d08eb0910a0e10020a0e3146119eb0080a0e1070095e70010a0e36bcd02eb0010a0e10800a0e10020a0e34c780eeb070086e7047087e2"
                "140057e3dfffff1a003094e504308de508204de20400a0e10610a0e16d7fe7eb08d08de2f087bde8")),
            (0x994948, Was(16, "fb181b59bab6ac694d26a26eafa933f9"),
             bytes.fromhex("0f502de9bbffffeb0f50bde81e1f0aea")),
            (0x994958, Was(284, "3df4416aacee8298c3a1da86f6b369d9"),
             bytes.fromhex(
                "ff412de908d04de20040a0e10050a0e3010051e32900001ab2ffffeb10209de5000052e30400000a0c2092e5040052e30150a0030030a003"
                "0c308d050060a0e30c0094e5010055e31c009005200090150010a0e3b42d08eb0070a0e1300094e5080090e5060180e0108090e5080098e5"
                "0010a0e3ac2d08eb0710a0e10070a0e10020a0e30030a0e3965d19eb141098e5051181e060208fe2011192e7002000e3dd234ce30030a0e3"
                "00308de50700a0e1705b19eb016086e2040056e3dfffff1a0c0094e51c0090e50010a0e3962d08eb0010a0e30020a0e3010055e318224403"
                "0030a0e300308de5625b19eb08d08de2ff41bde800482de972140aea004005c4004005c4000000000040054400002dc4000061c300007243"
                "00803144")),
            (0xC1C4F8, bytes.fromhex("350000eb"),
             bytes.fromhex("12e1f5eb")),
            (0xC19C1C, bytes.fromhex("00482de9"),
             bytes.fromhex("4debf5ea")),
        ],
    }),
]

# What the edit is called, in the build's log and by what goes with it.
GOALS = "locks, quests and mails from the server"
# The parts call one another, so they are one edit, taken whole or not at all.
GOAL_EDITS = [(GOALS, {version: [part for _, versions in PARTS for part in versions[version]] for version in ("1.3.4", "1.3.5")})]
