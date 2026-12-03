#!/usr/bin/env python3
# Makes the file the PC player's picture enlarger has its network from (desktop/third_party/realesrgan/animevideov3.half)
# out of the network as its authors publish it: realesr-animevideov3.pth of the Real-ESRGAN project (its release v0.2.5.0).
#
#   python3 arm32/tools/pack_weights.py <realesr-animevideov3.pth> <out file>
#
# The weights are the authors' own, unchanged but for their form: 16-bit floats instead of 32-bit, half the size and what
# the shaders compute in, little endian, each convolution's weights [out][in][row][column], then its biases, then the slopes
# of the PReLU after it, in the network's order and nothing else. The .pth is a zip with a pickled list of tensors in it: the
# few things it may name are stood in for here, so that nothing in the file runs and no PyTorch is needed.
import array
import collections
import hashlib
import pickle
import struct
import sys
import zipfile

# The file as it is published, and what comes out of it: the file in the repository (cli/tests/test_repo.py).
SOURCE_SHA256 = "b8a8376811077954d82ca3fcf476f1ac3da3e8a68a4f4d71363008000a18b75d"
PACKED_SHA256 = "8e2de40d60d8ec705dea0be97aa416482abf6494abb0bddfd1cd4f33c5af5b79"


class Tensors(pickle.Unpickler):
    """The pickled tensors as (storage's name, first element, shape); anything but them is refused."""

    def find_class(self, module, name):
        if (module, name) == ("collections", "OrderedDict"):
            return collections.OrderedDict
        if (module, name) == ("torch", "FloatStorage"):
            return "float"
        if (module, name) == ("torch._utils", "_rebuild_tensor_v2"):
            return lambda storage, first, shape, strides, *rest: (storage, first, shape, strides)
        raise pickle.UnpicklingError("%s.%s is no part of a network's weights" % (module, name))

    def persistent_load(self, ref):
        # ("storage", its kind, its file in the zip, where it was, how many).
        return ref[2]


def pack(path):
    with zipfile.ZipFile(path) as z:
        listed = next(n for n in z.namelist() if n.endswith("/data.pkl"))
        with z.open(listed) as f:
            tensors = Tensors(f).load()["params"]
        out = []
        for name, (storage, first, shape, strides) in tensors.items():
            # Each tensor whole and in order: rows of rows, no gap.
            count, step = 1, []
            for n in reversed(shape):
                step.insert(0, count)
                count *= n
            if tuple(strides) != tuple(step):
                raise SystemExit("%s is laid out in another order" % name)
            values = array.array("f")
            values.frombytes(z.read(listed[:-len("data.pkl")] + "data/" + storage)[4 * first:4 * (first + count)])
            if sys.byteorder != "little":
                values.byteswap()
            out.append(struct.pack("<%de" % count, *values))
    return b"".join(out)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: pack_weights.py <realesr-animevideov3.pth> <out file>")
    with open(sys.argv[1], "rb") as f:
        found = hashlib.sha256(f.read()).hexdigest()
    if found != SOURCE_SHA256:
        raise SystemExit("%s is not the file this was made from (sha256 %s)" % (sys.argv[1], found))
    packed = pack(sys.argv[1])
    if hashlib.sha256(packed).hexdigest() != PACKED_SHA256:
        raise SystemExit("what came out is not the player's file")
    with open(sys.argv[2], "wb") as f:
        f.write(packed)
    print("%s: %d weights, %d bytes, sha256 %s" % (sys.argv[2], len(packed) // 2, len(packed), PACKED_SHA256))


if __name__ == "__main__":
    main()
