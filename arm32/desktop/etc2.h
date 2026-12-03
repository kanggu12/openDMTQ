// The compressed pictures a phone's games carry, ETC1, ETC2 and ETC2 with EAC's alpha, to plain RGBA: the player's enlarger
// takes a picture's own pixels (sharper_win32.cpp). Khronos' Data Format Specification says the blocks; arithmetic alone.
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace player::etc2 {

inline int held(int v) { return std::clamp(v, 0, 255); }
// A colour's 4, 5, 6 or 7 bits as eight, its highest bits repeated below.
inline int from4(int v) { return v << 4 | v; }
inline int from5(int v) { return v << 3 | v >> 2; }
inline int from6(int v) { return v << 2 | v >> 4; }
inline int from7(int v) { return v << 1 | v >> 6; }

// The eight bytes of a colour block to the sixteen pixels at `out` (RGBA, `stride` bytes a row), alpha left alone.
inline void colours(const std::uint8_t* b, std::uint8_t* out, std::size_t stride) {
    // The two values each of the eight tables moves a pixel's brightness by, and the distances of the T and H kinds.
    static constexpr int kSteps[8][2] = {{2, 8}, {5, 17}, {9, 29}, {13, 42}, {18, 60}, {24, 80}, {33, 106}, {47, 183}};
    static constexpr int kDistances[8] = {3, 6, 11, 16, 23, 32, 41, 64};
    const std::uint32_t low = static_cast<std::uint32_t>(b[4]) << 24 | static_cast<std::uint32_t>(b[5]) << 16 | static_cast<std::uint32_t>(b[6]) << 8 | b[7];
    // A pixel's two bits: its place goes down the columns.
    auto index = [low](int x, int y) {
        const int n = x * 4 + y;
        return static_cast<int>((low >> (n + 16) & 1) << 1 | (low >> n & 1));
    };
    auto put = [out, stride](int x, int y, int r, int g, int bl) {
        std::uint8_t* p = out + static_cast<std::size_t>(y) * stride + static_cast<std::size_t>(x) * 4;
        p[0] = static_cast<std::uint8_t>(held(r));
        p[1] = static_cast<std::uint8_t>(held(g));
        p[2] = static_cast<std::uint8_t>(held(bl));
    };
    // Four paint colours, a pixel's two bits choosing one (the T and H kinds).
    auto paints = [&](const int (&c)[4][3]) {
        for (int y = 0; y < 4; ++y)
            for (int x = 0; x < 4; ++x) {
                const int* p = c[index(x, y)];
                put(x, y, p[0], p[1], p[2]);
            }
    };
    int base[2][3];
    if (!(b[3] & 2)) {
        // Two halves, each its own colour in four bits a channel.
        for (int c = 0; c < 3; ++c) {
            base[0][c] = from4(b[c] >> 4);
            base[1][c] = from4(b[c] & 15);
        }
    } else {
        // A colour in five bits and the second half's difference in three; a sum past five bits is another kind of block.
        int first[3], second[3];
        for (int c = 0; c < 3; ++c) {
            first[c] = b[c] >> 3;
            const int d = b[c] & 7;
            second[c] = first[c] + (d >= 4 ? d - 8 : d);
        }
        if (second[0] < 0 || second[0] > 31) {
            // T: one colour, and a second with two beside it.
            const int r1 = (b[0] >> 3 & 3) << 2 | (b[0] & 3), g1 = b[1] >> 4, b1 = b[1] & 15, r2 = b[2] >> 4, g2 = b[2] & 15, b2 = b[3] >> 4;
            const int d = kDistances[(b[3] >> 2 & 3) << 1 | (b[3] & 1)];
            const int one[3] = {from4(r1), from4(g1), from4(b1)}, two[3] = {from4(r2), from4(g2), from4(b2)};
            int c[4][3];
            for (int i = 0; i < 3; ++i) {
                c[0][i] = one[i];
                c[1][i] = held(two[i] + d);
                c[2][i] = two[i];
                c[3][i] = held(two[i] - d);
            }
            paints(c);
            return;
        }
        if (second[1] < 0 || second[1] > 31) {
            // H: two colours, each with one on either side.
            const int r1 = b[0] >> 3 & 15, g1 = (b[0] & 7) << 1 | (b[1] >> 4 & 1), b1 = (b[1] >> 3 & 1) << 3 | (b[1] & 3) << 1 | b[2] >> 7;
            const int r2 = b[2] >> 3 & 15, g2 = (b[2] & 7) << 1 | b[3] >> 7, b2 = b[3] >> 3 & 15;
            // The distance's last bit is which of the two colours is the larger number.
            const int order = (r1 << 8 | g1 << 4 | b1) >= (r2 << 8 | g2 << 4 | b2) ? 1 : 0;
            const int d = kDistances[(b[3] & 4) | (b[3] & 1) << 1 | order];
            const int one[3] = {from4(r1), from4(g1), from4(b1)}, two[3] = {from4(r2), from4(g2), from4(b2)};
            int c[4][3];
            for (int i = 0; i < 3; ++i) {
                c[0][i] = held(one[i] + d);
                c[1][i] = held(one[i] - d);
                c[2][i] = held(two[i] + d);
                c[3][i] = held(two[i] - d);
            }
            paints(c);
            return;
        }
        if (second[2] < 0 || second[2] > 31) {
            // Planar: three corners' colours and a plane through them.
            const int ro = from6(b[0] >> 1 & 63), go = from7((b[0] & 1) << 6 | (b[1] >> 1 & 63));
            const int bo = from6((b[1] & 1) << 5 | (b[2] >> 3 & 3) << 3 | (b[2] & 3) << 1 | b[3] >> 7);
            const int rh = from6((b[3] >> 2 & 31) << 1 | (b[3] & 1)), gh = from7(b[4] >> 1), bh = from6((b[4] & 1) << 5 | b[5] >> 3);
            const int rv = from6((b[5] & 7) << 3 | b[6] >> 5), gv = from7((b[6] & 31) << 2 | b[7] >> 6), bv = from6(b[7] & 63);
            for (int y = 0; y < 4; ++y)
                for (int x = 0; x < 4; ++x)
                    put(x, y, (x * (rh - ro) + y * (rv - ro) + 4 * ro + 2) >> 2, (x * (gh - go) + y * (gv - go) + 4 * go + 2) >> 2,
                        (x * (bh - bo) + y * (bv - bo) + 4 * bo + 2) >> 2);
            return;
        }
        for (int c = 0; c < 3; ++c) {
            base[0][c] = from5(first[c]);
            base[1][c] = from5(second[c]);
        }
    }
    // The halves side by side, or one over the other (the flip bit), each with a table of its own.
    const int tables[2] = {b[3] >> 5, b[3] >> 2 & 7};
    const bool flip = b[3] & 1;
    for (int y = 0; y < 4; ++y)
        for (int x = 0; x < 4; ++x) {
            const int half = (flip ? y : x) >= 2 ? 1 : 0, i = index(x, y);
            const int step = kSteps[tables[half]][i & 1] * (i & 2 ? -1 : 1);
            put(x, y, base[half][0] + step, base[half][1] + step, base[half][2] + step);
        }
}

// The eight bytes of EAC's alpha block to the sixteen pixels' alpha.
inline void alphas(const std::uint8_t* b, std::uint8_t* out, std::size_t stride) {
    static constexpr int kSteps[16][8] = {
        {-3, -6, -9, -15, 2, 5, 8, 14}, {-3, -7, -10, -13, 2, 6, 9, 12}, {-2, -5, -8, -13, 1, 4, 7, 12}, {-2, -4, -6, -13, 1, 3, 5, 12},
        {-3, -6, -8, -12, 2, 5, 7, 11}, {-3, -7, -9, -11, 2, 6, 8, 10},  {-4, -7, -8, -11, 3, 6, 7, 10}, {-3, -5, -8, -11, 2, 4, 7, 10},
        {-2, -6, -8, -10, 1, 5, 7, 9},  {-2, -5, -8, -10, 1, 4, 7, 9},   {-2, -4, -8, -10, 1, 3, 7, 9},  {-2, -5, -7, -10, 1, 4, 6, 9},
        {-3, -4, -7, -10, 2, 3, 6, 9},  {-1, -2, -3, -10, 0, 1, 2, 9},   {-4, -6, -8, -9, 3, 5, 7, 8},   {-3, -5, -7, -9, 2, 4, 6, 8}};
    const int base = b[0], times = b[1] >> 4;
    const int* steps = kSteps[b[1] & 15];
    std::uint64_t bits = 0;
    for (int i = 2; i < 8; ++i) bits = bits << 8 | b[i];
    for (int n = 0; n < 16; ++n) {
        // Three bits a pixel from the highest, down the columns.
        const int i = static_cast<int>(bits >> (45 - 3 * n) & 7), x = n / 4, y = n % 4;
        out[static_cast<std::size_t>(y) * stride + static_cast<std::size_t>(x) * 4 + 3] = static_cast<std::uint8_t>(held(base + times * steps[i]));
    }
}

// A whole picture of `w` by `h` to RGBA, `alpha` when its blocks carry one (sixteen bytes each, alpha first); empty when
// the bytes are too few.
inline std::vector<std::uint8_t> decode(const std::uint8_t* bytes, std::size_t size, int w, int h, bool alpha) {
    const int bw = (w + 3) / 4, bh = (h + 3) / 4;
    const std::size_t block = alpha ? 16 : 8;
    if (w <= 0 || h <= 0 || size < static_cast<std::size_t>(bw) * static_cast<std::size_t>(bh) * block) return {};
    std::vector<std::uint8_t> out(static_cast<std::size_t>(w) * static_cast<std::size_t>(h) * 4);
    for (int by = 0; by < bh; ++by) {
        for (int bx = 0; bx < bw; ++bx, bytes += block) {
            // Through a block of its own, so that one over the picture's edge writes nothing past it.
            std::uint8_t pixels[64];
            for (int i = 0; i < 16; ++i) pixels[i * 4 + 3] = 255;
            if (alpha) alphas(bytes, pixels, 16);
            colours(bytes + (alpha ? 8 : 0), pixels, 16);
            const int cw = std::min(4, w - bx * 4), ch = std::min(4, h - by * 4);
            for (int y = 0; y < ch; ++y)
                std::copy_n(pixels + y * 16, cw * 4,
                            out.data() + (static_cast<std::size_t>(by * 4 + y) * static_cast<std::size_t>(w) + static_cast<std::size_t>(bx) * 4) * 4);
        }
    }
    return out;
}

}  // namespace player::etc2
