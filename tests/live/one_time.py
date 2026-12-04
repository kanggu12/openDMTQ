"""A stream with one time for each picture, as the PC client up to 0.13.0 sent it: one_time.py FROM TO, folders of .ts files.

Every picture's decode time is taken out and nothing else: the pictures stay in the order they are decoded in.
"""
import os
import sys


def without(data):
    data = bytearray(data)
    for p in range(0, len(data), 188):
        at = p + 4 + (1 + data[p + 4] if data[p + 3] & 0x20 else 0)
        # A picture's first packet: the header's start, a video stream's number, and both times in it.
        if data[p + 1] & 0x40 and data[at:at + 3] == b"\0\0\1" and data[at + 3] & 0xF0 == 0xE0 and data[at + 7] >> 6 == 3:
            data[at + 7] = data[at + 7] & 0x3F | 0x80
            data[at + 9] = data[at + 9] & 0x0F | 0x20
            # The second time's place, as the header's filling.
            data[at + 14:at + 19] = b"\xff" * 5
    return bytes(data)


if __name__ == "__main__":
    os.makedirs(sys.argv[2], exist_ok=True)
    for name in os.listdir(sys.argv[1]):
        with open(os.path.join(sys.argv[1], name), "rb") as f:
            data = f.read()
        with open(os.path.join(sys.argv[2], name), "wb") as f:
            f.write(without(data))
