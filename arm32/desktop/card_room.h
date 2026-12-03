// Whether there is room for the larger pictures (sharper_win32.cpp): by what Windows gives this game of the graphics card's
// memory at this moment, which it makes smaller when other programs want it, and by the PC's own memory. Plain arithmetic,
// so that a check (settingstest.cpp) can take it through small cards and busy ones.
#pragma once

#include <algorithm>
#include <cstdint>

namespace player::room {

constexpr std::uint64_t kMB = 1ull << 20;

// What a look finds: the graphics card's memory this game may take and takes (a processor's own graphics: the share of the
// PC's memory it may take), not known on a Windows that does not say; and the PC's memory that is free.
struct Look {
    bool known = false;
    std::uint64_t budget = 0, used = 0;
    std::uint64_t free = ~0ull;
};

// What stays free of the card's memory for the game itself, which takes more for its next scene: an eighth, within bounds.
inline std::uint64_t spare(std::uint64_t budget) { return std::clamp<std::uint64_t>(budget / 8, 192 * kMB, 1024 * kMB); }
// And of the PC's: under kFreeLeast nothing more comes, under half of it what there is goes.
constexpr std::uint64_t kFreeLeast = 700 * kMB;

// Whether `need` more bytes fit.
inline bool fits(const Look& l, std::uint64_t need) {
    return (!l.known || l.used + need + spare(l.budget) <= l.budget) && l.free >= kFreeLeast + need;
}

// A look a second, and what it comes to: the larger pictures there, or let go. They go when the game is over what Windows
// gives it, or the PC has hardly any memory left, at two looks in a row; they come back when there has been room for them,
// and as much again to spare, for ten seconds, not in a song, and not a fourth time.
class Room {
public:
    bool held() const { return held_; }
    // `ours`: what the larger pictures took when they went. True when held() changed.
    bool look(const Look& l, std::uint64_t ours, bool in_song) {
        if (!held_) {
            const bool over = (l.known && l.used > l.budget) || l.free < kFreeLeast / 2;
            looks_ = over ? looks_ + 1 : 0;
            if (looks_ < 2) return false;
            held_ = true;
            needs_ = std::max<std::uint64_t>(ours, 100 * kMB);
            ++times_;
        } else {
            looks_ = fits(l, needs_ + spare(l.budget)) ? looks_ + 1 : 0;
            if (looks_ < 10 || in_song || times_ > 3) return false;
            held_ = false;
        }
        looks_ = 0;
        return true;
    }

private:
    bool held_ = false;
    int looks_ = 0, times_ = 0;
    std::uint64_t needs_ = 0;
};

}  // namespace player::room
