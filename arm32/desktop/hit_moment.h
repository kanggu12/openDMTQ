// The moment a hit counts best, against the music. The game judges by the song's clock put back by 100 ms, what it allows
// for a phone's delay before its sound is heard, and by what the person set in its options (calibration). A player's sound
// that comes sooner than it did would leave that moment where it was, further behind the music than the person plays it or
// set it: so the moment comes sooner by as much, and hits count as they did against what is heard, set or not.
#pragma once

#include <cstdint>

namespace player {

// By how much the player's sound comes sooner since the game's OpenAL is asked for short blocks (openal_rate.h), in
// milliseconds: in the middle of many sounds, from the game's call to the sound card's output by its own clock.
constexpr int kSooner = 30;

// The offset the game judges with, a score player's own field, which it sets once for a song from its options: moved once
// for each time the game sets it.
class HitMoment {
public:
    // The score player's object, its offset now (0 or less for sound that comes late): what it should be. One that is as it
    // was left here is moved already.
    int moved(std::uint32_t player, int offset) {
        if (player == player_ && offset == left_) return offset;
        player_ = player;
        left_ = offset + kSooner;
        return left_;
    }

private:
    std::uint32_t player_ = 0;
    int left_ = 0;
};

}  // namespace player
