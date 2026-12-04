// The moment a hit counts best, against the music. The game judges by the song's clock put back by 100 ms, what it allows
// for a phone's delay before its sound is heard, and by what the person set in its options (calibration). A player's sound
// that comes sooner than it did would leave that moment where it was, further behind the music than the person plays it or
// set it: so the moment comes sooner by as much, and hits count as they did against what is heard, set or not.
#pragma once

#include <cstdint>
#include <string_view>

namespace player {

// By how much a song's music comes sooner than it did up to 0.13.0, in milliseconds, for the way the output has the device
// (Output::mode) and the buffer chosen (Options::buffer): since the game's OpenAL is asked for short blocks
// (openal_rate.h) and the mixer waits for room. Each is the middle of several songs' starts on a real Windows, at the
// sound card's output by its own clock; a calibration was made with one of these, so one number for all would be off.
// To five milliseconds: one start of a song differs from the next by that much. Without a device nothing came sooner.
constexpr int kSoonerLow = 20, kSoonerNormal = 45, kSoonerSafe = 30;
// The device alone, which plays whole buffers of its own: 3, 10 and 20 ms on the one measured.
constexpr int kSoonerAlone[] = {25, 35, 50};
constexpr int sooner_ms(std::string_view mode, int buffer) {
    if (mode == "shared-low") return kSoonerLow;
    if (mode == "shared") return buffer >= 2 ? kSoonerSafe : kSoonerNormal;
    if (mode != "exclusive") return 0;
    return kSoonerAlone[buffer < 0 ? 0 : buffer > 2 ? 2 : buffer];
}

// The offset the game judges with, a score player's own field, which it sets once for a song from its options: moved once
// for each time the game sets it.
class HitMoment {
public:
    // The score player's object, its offset now (0 or less for sound that comes late): what it should be. One that is as it
    // was left here is moved already.
    int moved(std::uint32_t player, int offset, int sooner) {
        if (player == player_ && offset == left_) return offset;
        player_ = player;
        left_ = offset + sooner;
        return left_;
    }
    // Another score player, which may be where the last one was: its offset is the game's own, whatever it is.
    void forget() { player_ = 0; }

private:
    std::uint32_t player_ = 0;
    int left_ = 0;
};

}  // namespace player
