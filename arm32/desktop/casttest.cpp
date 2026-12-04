// A broadcast's H.264 encoder by itself, on Windows (live_mft.h): Windows' own, as the player opens it, fed a drawn picture
// in motion, and what comes out read as a viewer's player has it. A Windows without one (Wine) has nothing to check.
#include "live_mft.h"
#include "live_quantizer.h"

#include <codecapi.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

using namespace arm32::desktop_live;

namespace {

int g_failed = 0;
int g_checks = 0;
void check(bool ok, const std::string& what) {
    std::printf("%s: %s\n", ok ? "ok" : "FAILED", what.c_str());
    ++g_checks;
    if (!ok) ++g_failed;
}

// The picture numbered `n` of a game: a dark field with a slow gradient, bars across it as lanes, round notes that move, and
// a patch of detail that changes with every picture, as an effect does.
// From `kCut` seconds on it is another scene: a bright field with a texture all over, as dear to begin with as a key frame.
constexpr int kCut = 5;
void draw(std::vector<std::uint8_t>& nv12, int w, int h, int n, bool cut) {
    nv12.resize(static_cast<std::size_t>(w) * static_cast<std::size_t>(h) * 3 / 2);
    for (int y = 0; y < h; ++y) {
        std::uint8_t* row = nv12.data() + static_cast<std::size_t>(y) * static_cast<std::size_t>(w);
        for (int x = 0; x < w; ++x)
            row[x] = static_cast<std::uint8_t>(cut ? 120 + (static_cast<unsigned>(x / 2) * 7919u ^ static_cast<unsigned>(y / 2) * 6101u) % 41 : y % (h / 4) < 3 ? 160 : 24 + (x + n) * 40 / w);
    }
    for (int k = 0; k < 8; ++k) {
        const int cx = (w * (k * 7 % 8) / 8 + n * w / 240) % w, cy = h * (2 * k + 1) / 16, r = h / 18;
        for (int y = std::max(0, cy - r); y < std::min(h, cy + r); ++y)
            for (int x = std::max(0, cx - r); x < std::min(w, cx + r); ++x)
                if ((x - cx) * (x - cx) + (y - cy) * (y - cy) < r * r) nv12[static_cast<std::size_t>(y) * static_cast<std::size_t>(w) + static_cast<std::size_t>(x)] = (x / 6 + y / 6) % 2 ? 220 : 110;
    }
    unsigned noise = static_cast<unsigned>(n) * 7919u + 1;
    for (int y = h / 3; y < h / 2; ++y)
        for (int x = w / 3; x < w / 2; ++x) {
            noise = noise * 1664525u + 1013904223u;
            nv12[static_cast<std::size_t>(y) * static_cast<std::size_t>(w) + static_cast<std::size_t>(x)] = static_cast<std::uint8_t>(60 + (noise >> 26));
        }
    std::fill(nv12.begin() + static_cast<std::ptrdiff_t>(w) * h, nv12.end(), std::uint8_t{128});
}

// A picture's bytes after a unit's own start, bit by bit, as H.264 writes its headers.
struct Bits {
    const std::vector<std::uint8_t>& b;
    std::size_t at;
    int bit() {
        const int v = at / 8 < b.size() ? b[at / 8] >> (7 - at % 8) & 1 : 1;
        ++at;
        return v;
    }
    // Exp-Golomb.
    int number() {
        int zeros = 0;
        while (zeros < 24 && !bit()) ++zeros;
        int v = 1;
        for (int k = 0; k < zeros; ++k) v = v << 1 | bit();
        return v - 1;
    }
};

// The first unit of one of two types in it, its header read past; `at` 0 without one.
Bits unit(const std::vector<std::uint8_t>& b, int type, int or_type) {
    for (std::size_t i = 0; i + 8 < b.size(); ++i)
        if (b[i] == 0 && b[i + 1] == 0 && b[i + 2] == 1 && ((b[i + 3] & 0x1f) == type || (b[i + 3] & 0x1f) == or_type)) return {b, (i + 4) * 8};
    return {b, 0};
}

// What its first slice says: 'I', 'P' or 'B' (its type, the second number of its header), '?' without one.
char slice(const std::vector<std::uint8_t>& b) {
    Bits u = unit(b, 1, 5);
    if (!u.at) return '?';
    u.number();
    return "PBIPI"[u.number() % 5];
}

// How many slices, the strips that are made on their own, the picture is of.
int strips(const std::vector<std::uint8_t>& b) {
    int n = 0;
    for (std::size_t i = 0; i + 4 < b.size(); ++i)
        if (b[i] == 0 && b[i + 1] == 0 && b[i + 2] == 1) n += (b[i + 3] & 0x1f) == 1 || (b[i + 3] & 0x1f) == 5;
    return n;
}

// Whether its numbers are written with CABAC (the picture parameters' first switch, after two numbers).
bool cabac(const std::vector<std::uint8_t>& b) {
    Bits u = unit(b, 8, 8);
    if (!u.at) return false;
    u.number();
    u.number();
    return u.bit() == 1;
}

void stream(int w, int h, int fps, int bitrate) {
    const std::string name = std::to_string(h) + "p at " + std::to_string(fps) + ", " + std::to_string(bitrate / 1000) + " kbit/s: ";
    ICodecAPI* codec = nullptr;
    const char* why = "";
    bool told = false;
    IMFTransform* t = open_h264({w, h, fps, bitrate, fps * 2}, codec, told, why);
    if (!t) {
        check(false, name + why);
        return;
    }
    check(told, name + "it takes each picture's quantizer");
    Quantizer quantizer(bitrate);
    // Ten seconds, a key frame asked for every two, as the broadcast cuts its segments.
    const int pictures = fps * 10;
    std::vector<std::uint8_t> nv12;
    std::vector<Output> all;
    std::vector<double> took;
    std::size_t most_behind = 0;
    bool works = true;
    double most_ahead = 0;
    for (int n = 0; works && n < pictures; ++n) {
        draw(nv12, w, h, n, n >= fps * kCut);
        const std::size_t had = all.size();
        if (told) set_quantizer(codec, quantizer.next(n % (fps * 2) == 0));
        if (n && n % (fps * 2) == 0 && codec) set_codec(codec, CODECAPI_AVEncVideoForceKeyFrame, 1);
        IMFSample* s = make_sample(nv12.data(), nv12.size(), n * 10000000LL / fps, 10000000LL / fps);
        const auto began = std::chrono::steady_clock::now();
        works = s && SUCCEEDED(t->ProcessInput(0, s, 0)) && drain(t, all);
        took.push_back(std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - began).count());
        release(s);
        std::size_t wrote = 0;
        for (std::size_t i = had; i < all.size(); ++i) wrote += all[i].bytes.size();
        quantizer.wrote(wrote, 1.0 / fps);
        most_ahead = std::max(most_ahead, quantizer.ahead());
        most_behind = std::max(most_behind, static_cast<std::size_t>(n) + 1 - std::min(all.size(), static_cast<std::size_t>(n) + 1));
    }
    check(works && !all.empty(), name + "pictures go in and come out");
    if (all.empty()) return;
    check(most_behind == 0, name + "each comes out as it goes in (" + std::to_string(most_behind) + " behind)");
    bool in_order = true;
    std::size_t bytes = 0;
    std::string kinds;
    int most_strips = 0;
    for (std::size_t i = 0; i < all.size(); ++i) {
        if (i && all[i].time <= all[i - 1].time) in_order = false;
        bytes += all[i].bytes.size();
        kinds += slice(all[i].bytes);
        most_strips = std::max(most_strips, strips(all[i].bytes));
    }
    check(in_order && kinds.find('B') == std::string::npos, name + "in the order they are shown, none made from a later one (" + kinds.substr(0, 12) + ")");
    bool keys = codec != nullptr;
    for (int n = 0; n < static_cast<int>(all.size()); n += fps * 2) keys = keys && all[static_cast<std::size_t>(n)].key && kinds[static_cast<std::size_t>(n)] == 'I';
    check(keys, name + "a key frame where one is asked for");
    check(cabac(all[0].bytes), name + "its numbers written with CABAC");
    check(most_strips <= (fps > 30 ? 4 : 2), name + "a picture of " + std::to_string(most_strips) + " strips");
    const double rate = static_cast<double>(bytes) * 8 / (static_cast<double>(all.size()) / fps);
    check(rate > bitrate * 0.5 && rate < bitrate * 1.15, name + "within the bits it was given (" + std::to_string(std::lround(rate / 1000)) + " kbit/s)");
    check(most_ahead < 2, name + "never two seconds ahead of its line (" + std::to_string(most_ahead).substr(0, 4) + " s)");
    // The encoder does as it is told, with the next picture: the same one again as a key frame, fine and then coarse.
    std::size_t fine_and_coarse[2] = {0, 1};
    for (int k = 0; told && k < 2; ++k) {
        std::vector<Output> one;
        set_quantizer(codec, k ? 40 : 24);
        set_codec(codec, CODECAPI_AVEncVideoForceKeyFrame, 1);
        IMFSample* again = make_sample(nv12.data(), nv12.size(), (pictures + k) * 10000000LL / fps, 10000000LL / fps);
        if (again && SUCCEEDED(t->ProcessInput(0, again, 0)) && drain(t, one) && !one.empty()) fine_and_coarse[k] = one[0].bytes.size();
        release(again);
    }
    check(fine_and_coarse[0] > 3 * fine_and_coarse[1], name + "the next picture is as fine as it is told (" + std::to_string(fine_and_coarse[0] / 1000) + " kB at 24, " + std::to_string(fine_and_coarse[1] / 1000) + " at 40)");
    std::sort(took.begin(), took.end());
    std::printf("     a picture takes %.2f ms, the slowest twentieth %.2f ms and more\n", took[took.size() / 2], took[took.size() * 95 / 100]);
    release(codec);
    release(t);
}

}  // namespace

int main() {
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (!mf() || FAILED(mf()->startup(MF_VERSION, MFSTARTUP_LITE))) {
        std::printf("no Media Foundation here: nothing to check\nALL CHECKS PASSED\n");
        return 0;
    }
    IMFTransform* any = find_encoder(MFT_CATEGORY_VIDEO_ENCODER, MFMediaType_Video, MFVideoFormat_NV12, MFVideoFormat_H264);
    // Wine names one where it has GStreamer, which is another and answers none of this one's settings.
    if (!any || GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "wine_get_version")) {
        release(any);
        std::printf("no H.264 encoder of Windows' own here: nothing to check\nALL CHECKS PASSED\n");
        return 0;
    }
    release(any);
    // The four qualities a broadcast has (live_state.cpp).
    stream(856, 480, 30, 1000000);
    stream(1280, 720, 30, 2000000);
    stream(1280, 720, 60, 4000000);
    stream(1920, 1080, 60, 8000000);
    std::printf("%d checks\n%s\n", g_checks, g_failed ? "SOME CHECKS FAILED" : "ALL CHECKS PASSED");
    return g_failed ? 1 : 0;
}
