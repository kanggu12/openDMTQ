// Windows' own encoders as a broadcast uses them: synchronous Media Foundation transforms that run on the CPU, each fed and
// emptied by the thread that has it. The broadcast (live_mf.cpp) and its test (casttest.cpp) open the same ones.
#pragma once

#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mftransform.h>
#include <strmif.h>

#include <cstddef>
#include <cstdint>
#include <vector>

// ICodecAPI's interface id, which this toolchain's headers leave without one for __uuidof.
__CRT_UUID_DECL(ICodecAPI, 0x901db4c7, 0x31ce, 0x41a2, 0x85, 0xdc, 0x8f, 0xa0, 0xbf, 0x41, 0xb8, 0xda)

namespace arm32::desktop_live {

// ---- Media Foundation: from mfplat.dll when Windows has it (the N editions have none until their Media Feature Pack
// is installed): without it there is no broadcast, and the game plays all the same.

struct Functions {
    decltype(&MFStartup) startup = nullptr;
    decltype(&MFTEnumEx) enumerate = nullptr;
    decltype(&MFCreateMediaType) media_type = nullptr;
    decltype(&MFCreateSample) sample = nullptr;
    decltype(&MFCreateMemoryBuffer) memory_buffer = nullptr;
};

// What Windows has of them, or nullptr.
const Functions* mf();

template <class T>
void release(T*& p) {
    if (p) p->Release();
    p = nullptr;
}

// The first synchronous encoder of `category` from `in` to `out`: Windows' own (H.264, AAC), which runs on the CPU and
// answers each input at once, so this thread can feed it and take what comes out in turn.
IMFTransform* find_encoder(const GUID& category, const GUID& major, const GUID& in, const GUID& out);

// A sample of `size` bytes copied from `data`, at `time` for `duration` (100-nanosecond units).
IMFSample* make_sample(const void* data, std::size_t size, LONGLONG time, LONGLONG duration);

// What one ProcessOutput gave: its bytes, its time, and whether a player can start on it.
struct Output {
    std::vector<std::uint8_t> bytes;
    LONGLONG time = 0;
    bool key = false;
};

// Everything the transform has ready, into `out`; false when it broke. A transform that does not make its own samples
// gets one of the size it asks for.
bool drain(IMFTransform* t, std::vector<Output>& out);

// A UINT32 value of the encoder's settings (ICodecAPI); a setting it does not have stays its own.
void set_codec(ICodecAPI* api, const GUID& what, ULONG value);
// One of its switches.
void set_switch(ICodecAPI* api, const GUID& what, bool on);
// The quantizer of the pictures from the next one on (live_quantizer.h); false where the encoder does not take one.
bool set_quantizer(ICodecAPI* api, int quantizer);

// A broadcast's pictures: their size, how many a second, the bits a second, and the pictures from one key frame to the next.
struct H264 {
    int width = 0, height = 0, fps = 0, bitrate = 0, key_every = 0;
};
// Windows' H.264 encoder for them, taking NV12 and ready for the first one, with its settings in `codec` (nullptr where it
// has none) and in `told` whether it wants each picture's quantizer (set_quantizer) or keeps the bitrate by itself; nullptr
// when there is none, and in `why` what was wrong.
IMFTransform* open_h264(const H264& wanted, ICodecAPI*& codec, bool& told, const char*& why);

}  // namespace arm32::desktop_live
