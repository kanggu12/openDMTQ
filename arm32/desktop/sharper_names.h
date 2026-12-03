// The files the larger pictures are kept in (sharper_win32.cpp): their names, by what each was made from, and their heads.
// Apart from the player, so that a check (settingstest.cpp) can read them.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>

namespace player::names {

// Raised when the way pictures are made changes: the ones made before are then made again.
constexpr std::uint32_t kWay = 1;

struct Head {
    char magic[4];
    std::uint32_t way, w, h, levels;  // the first level's size, and how many there are, each half the one before
};
inline Head head(std::uint32_t w, std::uint32_t h, std::uint32_t levels) { return {{'O', 'D', 'Q', 'S'}, kWay, w, h, levels}; }
// A head this player's files have: sizes BC7 takes, levels that stay whole blocks.
inline bool sound(const Head& h) {
    if (std::memcmp(h.magic, "ODQS", 4) != 0 || h.way != kWay || h.levels < 1 || h.levels > 8 || h.w > 16384 || h.h > 16384) return false;
    for (std::uint32_t l = 0; l < h.levels; ++l)
        if ((h.w >> l) < 4 || (h.h >> l) < 4 || (h.w >> l) % 4 || (h.h >> l) % 4) return false;
    return true;
}

// 128 bits of a picture's bytes: two runs of FNV-1a's kind over eight bytes at a time, each with a start and a factor of its
// own, stirred at the end. Not for keeping secrets: for telling a game's few hundred pictures apart.
inline void digest(const std::uint8_t* bytes, std::size_t size, std::uint64_t out[2]) {
    std::uint64_t a = 0xcbf29ce484222325ull, b = 0x9e3779b97f4a7c15ull;
    for (; size >= 8; bytes += 8, size -= 8) {
        std::uint64_t v;
        std::memcpy(&v, bytes, 8);
        a = (a ^ v) * 0x100000001b3ull;
        a ^= a >> 32;
        b = (b + v) * 0xff51afd7ed558ccdull;
        b ^= b >> 29;
    }
    for (; size; ++bytes, --size) {
        a = (a ^ *bytes) * 0x100000001b3ull;
        b = (b + *bytes) * 0xff51afd7ed558ccdull;
    }
    for (std::uint64_t* v : {&a, &b}) {
        *v ^= *v >> 33;
        *v *= 0xc4ceb9fe1a85ec53ull;
        *v ^= *v >> 33;
    }
    out[0] = a;
    out[1] = b;
}

// The file of a picture by its bytes' digest.
inline std::string file(std::uint32_t format, int w, int h, int scale, const std::uint64_t d[2]) {
    char name[96];
    std::snprintf(name, sizeof name, "%016llx%016llx-%x-%dx%d-x%d.odqs", static_cast<unsigned long long>(d[0]), static_cast<unsigned long long>(d[1]), format, w, h, scale);
    return name;
}
inline std::string file(std::uint32_t format, int w, int h, int scale, const std::uint8_t* bytes, std::size_t size) {
    std::uint64_t d[2];
    digest(bytes, size, d);
    return file(format, w, h, scale, d);
}

}  // namespace player::names
