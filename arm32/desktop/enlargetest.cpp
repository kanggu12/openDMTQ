// The pictures' enlarger (picture_enlarger.h) by itself, on Windows with a graphics card: a picture of bytes in, the
// enlarged one out as plain colours beside its blocks, with what it took. A check compares it with the network run
// elsewhere on the same picture.
//
//   enlargetest <rgba file> <width> <height> <2 or 4> <out file>     out: each level's BC7 blocks, one after another
//   enlargetest                                                      a drawn picture: the checks below
#include "picture_enlarger.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

namespace {

int g_failed = 0;
void check(bool ok, const char* what) {
    std::printf("%s: %s\n", ok ? "ok" : "FAILED", what);
    if (!ok) ++g_failed;
}

// A block of BC7 in mode 6 or 5, as the enlarger writes them, to its sixteen colours; false for another mode.
bool block_colours(const std::uint8_t* b, int out[16][4]) {
    unsigned at = 0;
    auto take = [&](unsigned bits) {
        unsigned v = 0;
        for (unsigned i = 0; i < bits; ++i, ++at) v |= static_cast<unsigned>(b[at / 8] >> (at % 8) & 1) << i;
        return v;
    };
    int ends[2][4];
    if (b[0] % 64 == 32) {
        // Mode 5: the mode, no channel traded for the alpha, the colours' ends, the alpha's, then the steps of each.
        if (take(8) != 32) return false;
        for (int c = 0; c < 3; ++c)
            for (auto& end : ends) end[c] = static_cast<int>(take(7));
        for (auto& end : ends)
            for (int c = 0; c < 3; ++c) end[c] = end[c] * 2 + end[c] / 64;
        for (auto& end : ends) end[3] = static_cast<int>(take(8));
        static const int four[4] = {0, 21, 43, 64};
        for (int c = 2; c < 4; ++c)
            for (int i = 0; i < 16; ++i) {
                const int s = four[take(i == 0 ? 1 : 2)];
                // The first row of steps is for the three colours, the second for the alpha.
                for (int k = c == 2 ? 0 : 3; k < (c == 2 ? 3 : 4); ++k) out[i][k] = (ends[0][k] * (64 - s) + ends[1][k] * s + 32) >> 6;
            }
        return true;
    }
    if (take(7) != 64) return false;
    for (int c = 0; c < 4; ++c)
        for (auto& end : ends) end[c] = static_cast<int>(take(7)) << 1;
    for (auto& end : ends) {
        const int last = static_cast<int>(take(1));
        for (int& v : end) v |= last;
    }
    static const int steps[16] = {0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64};
    for (int i = 0; i < 16; ++i) {
        const int s = steps[take(i == 0 ? 3 : 4)];
        for (int c = 0; c < 4; ++c) out[i][c] = (ends[0][c] * (64 - s) + ends[1][c] * s + 32) >> 6;
    }
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    std::string why;
    const auto began = std::chrono::steady_clock::now();
    auto enlarger = player::sharper::Enlarger::make({}, why);
    if (!enlarger) {
        std::printf("no enlarger here: %s\n", why.c_str());
        return argc > 1 ? 1 : 0;
    }
    std::printf("on %s, ready in %lld ms\n", enlarger->card().c_str(),
                static_cast<long long>(std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - began).count()));
    const auto go_on = [] { return true; };
    std::vector<player::sharper::Level> levels;
    player::sharper::Took took;
    if (argc == 6) {
        const int w = std::atoi(argv[2]), h = std::atoi(argv[3]), scale = std::atoi(argv[4]);
        std::vector<std::uint8_t> rgba(static_cast<std::size_t>(w) * static_cast<std::size_t>(h) * 4);
        std::FILE* f = std::fopen(argv[1], "rb");
        if (!f || std::fread(rgba.data(), 1, rgba.size(), f) != rgba.size()) return 2;
        std::fclose(f);
        for (int round = 0; round < 3; ++round) {
            if (!enlarger->enlarge(rgba.data(), w, h, scale, go_on, levels, &took)) return 1;
            std::printf("%dx%d by %d: %.0f ms, the graphics card's own %.0f (%.2f at once at the most), %d slices\n", w, h, scale, took.ms, took.gpu_ms,
                        took.longest_ms, took.slices);
        }
        f = std::fopen(argv[5], "wb");
        if (!f) return 2;
        for (const auto& l : levels) std::fwrite(l.blocks.data(), 1, l.blocks.size(), f);
        std::fclose(f);
        return 0;
    }
    // A drawn picture: a white ring on nothing, a red square, a grey ramp.
    const int n = 300;
    std::vector<std::uint8_t> rgba(static_cast<std::size_t>(n * n * 4));
    for (int y = 0; y < n; ++y) {
        for (int x = 0; x < n; ++x) {
            std::uint8_t* p = &rgba[static_cast<std::size_t>((y * n + x) * 4)];
            const double r = std::hypot(x - 80.0, y - 80.0);
            if (x >= 160 && y < 140) p[0] = 200, p[1] = 30, p[2] = 40, p[3] = 255;
            else if (y >= 160) p[0] = p[1] = p[2] = static_cast<std::uint8_t>(x * 255 / (n - 1)), p[3] = 255;
            else if (r > 50 && r < 60) p[0] = p[1] = p[2] = p[3] = 255;
            else p[0] = p[1] = p[2] = p[3] = 0;
        }
    }
    check(enlarger->enlarge(rgba.data(), n, n, 2, go_on, levels, &took), "a picture of 300x300 enlarged by two");
    check(!levels.empty() && levels[0].w == 2 * n && levels[0].h == 2 * n && levels[0].blocks.size() == static_cast<std::size_t>(n / 2 * (n / 2) * 16),
          "its first level is 600x600, sixteen bytes a block");
    check(levels.size() >= 2 && levels[1].w == n, "the next is the picture's own size");
    if (g_failed) return 1;
    // A pixel of the first level.
    auto at = [&](int x, int y, int c) {
        int colours[16][4];
        if (!block_colours(&levels[0].blocks[static_cast<std::size_t>((y / 4 * (n / 2) + x / 4) * 16)], colours)) return -1;
        return colours[y % 4 * 4 + x % 4][c];
    };
    check(std::abs(at(420, 100, 0) - 200) <= 3 && std::abs(at(420, 100, 1) - 30) <= 3 && std::abs(at(420, 100, 2) - 40) <= 3 && at(420, 100, 3) >= 254,
          "a flat colour stays that colour, and opaque");
    check(at(160, 160, 3) <= 2 && at(160 + 110, 160, 3) >= 250, "the ring's inside stays see-through, the ring opaque");
    bool even = true;
    for (int x = 40; x < 560; x += 8) even = even && std::abs(at(x, 460, 1) - (x / 2) * 255 / (n - 1)) <= 5;
    check(even, "a grey ramp stays the ramp it was");
    // A note's rim: light grey, a thin black line around it, and nothing after a soft step. In a block of the rim there are
    // three things that lie on no one line, and the line is to stay dark all the way round.
    const int m = 120;
    std::vector<std::uint8_t> note(static_cast<std::size_t>(m * m * 4));
    for (int y = 0; y < m; ++y) {
        for (int x = 0; x < m; ++x) {
            std::uint8_t* p = &note[static_cast<std::size_t>((y * m + x) * 4)];
            const double r = std::hypot(x + 0.5 - m / 2, y + 0.5 - m / 2);
            p[0] = p[1] = p[2] = static_cast<std::uint8_t>(std::clamp(50.5 - r, 0.0, 1.0) * 227);
            p[3] = static_cast<std::uint8_t>(std::clamp((53 - r) / 2, 0.0, 1.0) * 255);
        }
    }
    check(enlarger->enlarge(note.data(), m, m, 2, go_on, levels, nullptr) && !levels.empty(), "a note enlarged by two");
    if (g_failed) return 1;
    double lightest = 0;
    for (int i = 0; i < 720; ++i) {
        // At each half degree the darkest there is across the line, as it is seen over white.
        const double angle = i * 3.14159265358979 / 360;
        double darkest = 255;
        for (double r = 98; r < 108; r += 0.5) {
            const int x = static_cast<int>(m + r * std::cos(angle)), y = static_cast<int>(m + r * std::sin(angle));
            int colours[16][4];
            if (!block_colours(&levels[0].blocks[static_cast<std::size_t>((y / 4 * (m / 2) + x / 4) * 16)], colours)) return 1;
            const int* c = colours[y % 4 * 4 + x % 4];
            darkest = std::min(darkest, (c[1] * c[3] + 255.0 * (255 - c[3])) / 255);
        }
        lightest = std::max(lightest, darkest);
    }
    std::printf("the line around the note is at the lightest %.0f of 255\n", lightest);
    check(lightest < 40, "the dark line around a note is dark all the way round");
    bool asked = false;
    check(!enlarger->enlarge(rgba.data(), n, n, 2, [&] { asked = true; return false; }, levels, nullptr) && asked, "told to stop, it stops");
    std::printf("%s\n", g_failed ? "failed" : "all checks passed");
    return g_failed ? 1 : 0;
}
