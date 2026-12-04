// A song's music held to the song's clock. The game's notes go by the computer's clock and its music by the sound card's:
// a card calls 48,000 frames a second what is a little more or less, a moment without sound (a busy computer, another
// output) leaves the music behind, and the game only looks whether they are 100 ms apart and then puts the music elsewhere
// at once, which is heard. Here they are brought together while they are milliseconds apart, by making the sound go by a
// little faster or slower: 5 cents at the most, which no ear tells, and nothing once they are together.
#pragma once

#include <algorithm>
#include <cmath>

namespace player {

class MusicFollow {
public:
    // The music begins, or goes on elsewhere.
    void start() { *this = MusicFollow(); }
    // A look at both, once an update of the game: the computer's seconds, the song's clock and the music's own place, both in
    // milliseconds from the music's beginning, and by how much all sound comes later at the output than it did at first
    // (audio::output_late_ms), which the music is to be ahead by. How much faster the sound is to go by from now on.
    double look(double now, double clock_ms, double music_ms, double late_ms = 0) {
        const double apart = music_ms - late_ms - clock_ms;
        // The first look, or one after the game put the music elsewhere: from there on.
        if (looks_ == 0 || std::fabs(apart - apart_) > kJump) {
            from_ = last_ = now;
            apart_ = apart;
            looks_ = 1;
            return speed_ = 0;
        }
        const double dt = std::clamp(now - last_, 0.0, 0.1);
        last_ = now;
        ++looks_;
        // The music's place goes on a block at a time and the clock a frame at a time: their middle over a second or so is
        // what they are apart by, at first the middle of what there is.
        const double part = std::max(dt / kMiddle, 1.0 / looks_);
        apart_ += (apart - apart_) * std::min(part, 1.0);
        if (now - from_ < kSettle) return speed_ = 0;
        // As much faster as takes the difference away in some seconds.
        return speed_ = std::clamp(-apart_ / 1000.0 / kAway, -kMost, kMost);
    }
    // How far the music is ahead of the song's clock (behind it below 0), in milliseconds, and what is done about it.
    double apart_ms() const { return apart_; }
    double speed() const { return speed_; }

private:
    // The middle's length, the time before anything is done, the time a difference is taken away in (to a third), in
    // seconds; the most the sound is made faster by (5 cents); a step between two looks that is the game's own doing, in ms.
    static constexpr double kMiddle = 1.0, kSettle = 0.5, kAway = 4.0, kMost = 0.003, kJump = 40;
    double from_ = 0, last_ = 0, apart_ = 0, speed_ = 0;
    double looks_ = 0;
};

}  // namespace player
