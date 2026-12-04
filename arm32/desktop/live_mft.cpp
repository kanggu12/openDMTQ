// Windows' own encoders for a broadcast: see live_mft.h.
#include "live_mft.h"

#include <codecapi.h>
#include <mferror.h>

#include <algorithm>
#include <cstring>

namespace arm32::desktop_live {

const Functions* mf() {
    static const Functions* loaded = []() -> const Functions* {
        HMODULE dll = LoadLibraryW(L"mfplat.dll");
        if (!dll) return nullptr;
        static Functions f;
        auto get = [dll](const char* name) { return reinterpret_cast<void*>(GetProcAddress(dll, name)); };
        f.startup = reinterpret_cast<decltype(f.startup)>(get("MFStartup"));
        f.enumerate = reinterpret_cast<decltype(f.enumerate)>(get("MFTEnumEx"));
        f.media_type = reinterpret_cast<decltype(f.media_type)>(get("MFCreateMediaType"));
        f.sample = reinterpret_cast<decltype(f.sample)>(get("MFCreateSample"));
        f.memory_buffer = reinterpret_cast<decltype(f.memory_buffer)>(get("MFCreateMemoryBuffer"));
        if (!f.startup || !f.enumerate || !f.media_type || !f.sample || !f.memory_buffer) return nullptr;
        return &f;
    }();
    return loaded;
}

// The first synchronous encoder of `category` from `in` to `out`: Windows' own (H.264, AAC), which runs on the CPU and
// answers each input at once, so this thread can feed it and take what comes out in turn.
IMFTransform* find_encoder(const GUID& category, const GUID& major, const GUID& in, const GUID& out) {
    MFT_REGISTER_TYPE_INFO input{major, in}, output{major, out};
    IMFActivate** found = nullptr;
    UINT32 count = 0;
    if (FAILED(mf()->enumerate(category, MFT_ENUM_FLAG_SYNCMFT | MFT_ENUM_FLAG_LOCALMFT | MFT_ENUM_FLAG_SORTANDFILTER, &input, &output, &found, &count)) ||
        !count)
        return nullptr;
    IMFTransform* t = nullptr;
    found[0]->ActivateObject(IID_PPV_ARGS(&t));
    for (UINT32 i = 0; i < count; ++i) found[i]->Release();
    CoTaskMemFree(found);
    return t;
}

// A sample of `size` bytes copied from `data`, at `time` for `duration` (100-nanosecond units).
IMFSample* make_sample(const void* data, std::size_t size, LONGLONG time, LONGLONG duration) {
    IMFMediaBuffer* buffer = nullptr;
    IMFSample* sample = nullptr;
    if (FAILED(mf()->memory_buffer(static_cast<DWORD>(size), &buffer))) return nullptr;
    BYTE* to = nullptr;
    if (SUCCEEDED(buffer->Lock(&to, nullptr, nullptr))) {
        std::memcpy(to, data, size);
        buffer->Unlock();
        buffer->SetCurrentLength(static_cast<DWORD>(size));
    }
    if (SUCCEEDED(mf()->sample(&sample))) {
        sample->AddBuffer(buffer);
        sample->SetSampleTime(time);
        sample->SetSampleDuration(duration);
    }
    release(buffer);
    return sample;
}

// Everything the transform has ready, into `out`; false when it broke. A transform that does not make its own samples
// gets one of the size it asks for.
bool drain(IMFTransform* t, std::vector<Output>& out) {
    for (;;) {
        MFT_OUTPUT_STREAM_INFO info{};
        if (FAILED(t->GetOutputStreamInfo(0, &info))) return false;
        const bool provides = info.dwFlags & (MFT_OUTPUT_STREAM_PROVIDES_SAMPLES | MFT_OUTPUT_STREAM_CAN_PROVIDE_SAMPLES);
        MFT_OUTPUT_DATA_BUFFER data{};
        IMFSample* own = nullptr;
        if (!provides) {
            IMFMediaBuffer* buffer = nullptr;
            if (FAILED(mf()->memory_buffer(std::max<DWORD>(info.cbSize, 1 << 16), &buffer))) return false;
            // No sample from Windows (out of memory): this round's output waits, as for no buffer.
            if (FAILED(mf()->sample(&own)) || !own) {
                release(buffer);
                return false;
            }
            own->AddBuffer(buffer);
            release(buffer);
            data.pSample = own;
        }
        DWORD status = 0;
        const HRESULT hr = t->ProcessOutput(0, 1, &data, &status);
        if (data.pEvents) data.pEvents->Release();
        if (hr == MF_E_TRANSFORM_NEED_MORE_INPUT) {
            release(own);
            return true;
        }
        if (hr == MF_E_TRANSFORM_STREAM_CHANGE) {
            // The encoder's output type changed (its stream headers came): take its new one and go on.
            release(own);
            IMFMediaType* type = nullptr;
            if (FAILED(t->GetOutputAvailableType(0, 0, &type)) || FAILED(t->SetOutputType(0, type, 0))) {
                release(type);
                return false;
            }
            release(type);
            continue;
        }
        if (FAILED(hr)) {
            release(own);
            if (data.pSample && data.pSample != own) data.pSample->Release();
            return false;
        }
        IMFSample* sample = data.pSample;
        IMFMediaBuffer* buffer = nullptr;
        if (sample && SUCCEEDED(sample->ConvertToContiguousBuffer(&buffer))) {
            BYTE* bytes = nullptr;
            DWORD length = 0;
            if (SUCCEEDED(buffer->Lock(&bytes, nullptr, &length))) {
                Output o;
                o.bytes.assign(bytes, bytes + length);
                sample->GetSampleTime(&o.time);
                UINT32 clean = 0;
                o.key = SUCCEEDED(sample->GetUINT32(MFSampleExtension_CleanPoint, &clean)) && clean;
                out.push_back(std::move(o));
                buffer->Unlock();
            }
            release(buffer);
        }
        if (sample && sample != own) sample->Release();
        release(own);
    }
}

// A UINT32 value of the encoder's settings (ICodecAPI); a setting it does not have stays its own.
void set_codec(ICodecAPI* api, const GUID& what, ULONG value) {
    VARIANT v;
    VariantInit(&v);
    v.vt = VT_UI4;
    v.ulVal = value;
    api->SetValue(&what, &v);
}

// One of its switches.
void set_switch(ICodecAPI* api, const GUID& what, bool on) {
    VARIANT v;
    VariantInit(&v);
    v.vt = VT_BOOL;
    v.boolVal = on ? VARIANT_TRUE : VARIANT_FALSE;
    api->SetValue(&what, &v);
}

bool set_quantizer(ICodecAPI* api, int quantizer) {
    VARIANT v;
    VariantInit(&v);
    v.vt = VT_UI8;
    v.ullVal = static_cast<ULONGLONG>(quantizer);
    return SUCCEEDED(api->SetValue(&CODECAPI_AVEncVideoEncodeQP, &v));
}

IMFTransform* open_h264(const H264& wanted, ICodecAPI*& codec, bool& told, const char*& why) {
    codec = nullptr;
    told = false;
    IMFTransform* t = find_encoder(MFT_CATEGORY_VIDEO_ENCODER, MFMediaType_Video, MFVideoFormat_NV12, MFVideoFormat_H264);
    if (!t) {
        why = "Windows has no H.264 encoder here";
        return nullptr;
    }
    auto failed = [&](const char* what) {
        why = what;
        release(codec);
        release(t);
        return nullptr;
    };
    const auto width = static_cast<UINT32>(wanted.width), height = static_cast<UINT32>(wanted.height), fps = static_cast<UINT32>(wanted.fps);
    // The encoder's own settings before its output's type, which it sets itself up by: given after that they read back as
    // set and change nothing, and the stream had pictures held back and sent out of their order, with no time in it for
    // when to decode them. No picture held back and a key frame every segment: a stream watched live, encoded beside a game.
    if (SUCCEEDED(t->QueryInterface(IID_PPV_ARGS(&codec)))) {
        // Each picture's quantizer from here (live_quantizer.h), or a steady bitrate of the encoder's own where it takes none.
        set_codec(codec, CODECAPI_AVEncCommonRateControlMode, eAVEncCommonRateControlMode_Quality);
        told = set_quantizer(codec, 31);
        if (!told) set_codec(codec, CODECAPI_AVEncCommonRateControlMode, eAVEncCommonRateControlMode_CBR);
        set_codec(codec, CODECAPI_AVEncCommonMeanBitRate, static_cast<ULONG>(wanted.bitrate));
        set_codec(codec, CODECAPI_AVEncMPVGOPSize, static_cast<ULONG>(wanted.key_every));
        // Its faster end of quality against speed; a step up from there where that is a twentieth of a processor and not half.
        const bool many = static_cast<long long>(wanted.width) * wanted.height * wanted.fps > 1280LL * 736 * 30;
        set_codec(codec, CODECAPI_AVEncCommonQualityVsSpeed, many ? 33 : 50);
        // The colour description again, as the encoder's own settings, for an encoder that reads it from there.
        set_codec(codec, CODECAPI_AVEncVideoOutputColorPrimaries, eAVEncVideoColorPrimaries_BT709);
        set_codec(codec, CODECAPI_AVEncVideoOutputColorTransferFunction, eAVEncVideoColorTransferFunction_22_709);
        set_codec(codec, CODECAPI_AVEncVideoOutputColorTransferMatrix, eAVEncVideoColorTransferMatrix_BT709);
        set_switch(codec, CODECAPI_AVLowLatencyMode, true);
        // With no picture held back its threads share one picture, each a strip of its own: nothing is taken over from the strip
        // above and nothing smoothed where they meet, a fine line right across the dark. It makes seven strips of 720 lines and
        // eleven of 1080 where the PC has the threads. Two meet where the game has its own line, and are soon enough at 30
        // pictures a second; four for more than that.
        set_codec(codec, CODECAPI_AVEncNumWorkerThreads, many ? 4 : 2);
        // The better of the two ways of writing its numbers: some three points of VMAF at the same bits, for a tenth more
        // of the processor. Every browser's H.264 reads it.
        set_switch(codec, CODECAPI_AVEncH264CABACEnable, true);
    }
    // The output's type before the input's, as the encoder asks: H.264, this profile, size, rate and bitrate.
    IMFMediaType* out = nullptr;
    mf()->media_type(&out);
    out->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
    out->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_H264);
    out->SetUINT32(MF_MT_AVG_BITRATE, static_cast<UINT32>(wanted.bitrate));
    MFSetAttributeSize(out, MF_MT_FRAME_SIZE, width, height);
    MFSetAttributeRatio(out, MF_MT_FRAME_RATE, fps, 1);
    MFSetAttributeRatio(out, MF_MT_PIXEL_ASPECT_RATIO, 1, 1);
    out->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive);
    out->SetUINT32(MF_MT_MPEG2_PROFILE, eAVEncH264VProfile_Main);
    // The colours as the conversion makes them (BT.709, limited range), in the stream for players to read: all four,
    // as the stream's colour description has them together.
    out->SetUINT32(MF_MT_VIDEO_PRIMARIES, MFVideoPrimaries_BT709);
    out->SetUINT32(MF_MT_TRANSFER_FUNCTION, MFVideoTransFunc_709);
    out->SetUINT32(MF_MT_YUV_MATRIX, MFVideoTransferMatrix_BT709);
    out->SetUINT32(MF_MT_VIDEO_NOMINAL_RANGE, MFNominalRange_16_235);
    HRESULT hr = t->SetOutputType(0, out, 0);
    release(out);
    if (FAILED(hr)) return failed("the H.264 encoder takes no such stream");
    IMFMediaType* in = nullptr;
    mf()->media_type(&in);
    in->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
    in->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_NV12);
    MFSetAttributeSize(in, MF_MT_FRAME_SIZE, width, height);
    MFSetAttributeRatio(in, MF_MT_FRAME_RATE, fps, 1);
    MFSetAttributeRatio(in, MF_MT_PIXEL_ASPECT_RATIO, 1, 1);
    in->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive);
    in->SetUINT32(MF_MT_YUV_MATRIX, MFVideoTransferMatrix_BT709);
    in->SetUINT32(MF_MT_VIDEO_NOMINAL_RANGE, MFNominalRange_16_235);
    hr = t->SetInputType(0, in, 0);
    release(in);
    if (FAILED(hr)) return failed("the H.264 encoder takes no NV12 pictures of this size");
    t->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0);
    t->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0);
    return t;
}

}  // namespace arm32::desktop_live
