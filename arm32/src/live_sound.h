// The sound of a broadcast from the game's rate to the stream's, the same on a phone (live.cpp) and on a computer
// (live_mf.cpp): each keeps what its game plays in a ring, and takes a chunk for the AAC encoder by the system's clock, a
// fixed time behind what is played. Plain arithmetic apart from any encoder, so that a test (tests/host/live_sound_test.cpp)
// runs tones and clocks through it.
//
// Two things are asked of it. The rate: 44,100 Hz on most phones, 48,000 to 192,000 Hz on a computer, to 48,000 Hz, without
// taking the top off or folding what is above it back in: a windowed-sinc filter, as the computer's mixer has (a straight
// line between two samples was 3 dB down at 16 kHz and left images 30 dB under the sound). And the time: the sound device's
// clock is not the system's, which the pictures go by, so the sound is taken a hair faster or slower, never audibly, to
// stay where it belongs beside the picture for as long as a broadcast runs.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <vector>

namespace arm32::live {

// The sound's own bits a second, by the picture's as the server's quality has it: 192,000 beside 2 Mbit/s and more, 128,000
// beside less. The game's songs are coded at about 128,000 already, and coded again at that rate their top above 16 kHz goes
// and as much error comes on them as they have; at 192,000 the error is 6 dB less in every band and the top is there, for a
// thirtieth more of the stream.
constexpr int sound_bitrate(int picture_bitrate) { return picture_bitrate >= 2000000 ? 192000 : 128000; }

class SoundFeed {
public:
    // Frames a second out, and how far behind what is played the sound is taken, in seconds: what a late mixer may use.
    SoundFeed(int out_rate, double delay) : out_rate_(out_rate), delay_(delay) {}

    // What was in the ring is from another time: nothing is taken until the delay's worth is there again.
    void restart() {
        buffering_ = true;
        phase_ = 0;
    }

    // `frames` stereo frames of the stream added into `out`, from the ring's `have` frames at `rate`: `sample(i, channel)`
    // is the i-th frame from the ring's tail, -1 to 1. Returns how many frames the tail goes on by. Silence (nothing added)
    // while the ring fills up to the delay after a start or a gap.
    template <class Sample>
    std::size_t take(int rate, std::size_t have, Sample&& sample, float* out, std::size_t frames) {
        short_ = false;
        if (rate <= 0) return 0;
        if (rate != rate_) design(rate);
        // The filter reaches `half_` frames each way: those behind the place it is at stay in the ring with it, and what is
        // ahead of the place is what is in hand.
        const std::size_t behind = half_ - 1;
        const auto target = static_cast<std::size_t>(delay_ * rate);
        std::size_t ahead = have > behind ? have - behind : 0;
        std::size_t drop = 0;
        // Far ahead (the encoder's thread was held up): to the place at once, so that the sound keeps up with the picture.
        if (ahead > target + static_cast<std::size_t>(rate) * 2 / 5) {
            drop = ahead - target;
            ahead = target;
            phase_ = 0;
            buffering_ = true;
        }
        if (buffering_ && ahead < target) return drop;
        double off = static_cast<double>(ahead) / rate - delay_;
        if (buffering_) {
            // The first chunk after a gap begins at its exact place: a period of the mixer's comes at once, and what came
            // past the place is not waited for.
            drop += ahead - target;
            ahead = target;
            off = 0;
            slow_ = speed_ = 0;
        }
        buffering_ = false;
        // What is in hand goes up and down with each period the mixer writes: its middle over two seconds says whether the
        // clocks have drifted apart, or the game's sound went elsewhere at once (a moment it was held up in, an output opened
        // anew). Within half a percent, which nobody hears as a pitch: what is over two milliseconds away within some seconds,
        // the rest slowly, and the speed itself only gradually another, so that it is none on the sound.
        slow_ += (off - slow_) * std::min(1.0, static_cast<double>(frames) / out_rate_ / 2.0);
        const double over = slow_ - std::clamp(slow_, -kNear, kNear);
        const double speed = std::clamp(slow_ * kSlowly + over * kBack, -0.005, 0.005);
        speed_ += (speed - speed_) * std::min(1.0, static_cast<double>(frames) / out_rate_);
        const double step = static_cast<double>(rate) / out_rate_ * (1.0 + speed_);
        const auto needed = static_cast<std::size_t>(phase_ + static_cast<double>(frames) * step) + half_ + 1;
        if (ahead < needed) {
            // The mixer fell behind by the whole delay: silence, and the delay built up again.
            short_ = true;
            buffering_ = true;
            return drop;
        }
        // The input all of them reach, in a row, once: the filter then runs over plain memory.
        in_.resize(needed * 2 + half_ * 2);
        const std::size_t reach = std::min(needed + half_, have - drop);
        for (std::size_t i = 0; i < reach; ++i) {
            in_[i * 2] = sample(drop + i, 0);
            in_[i * 2 + 1] = sample(drop + i, 1);
        }
        double place = phase_;
        for (std::size_t n = 0; n < frames; ++n, place += step) {
            const auto whole = static_cast<std::size_t>(place);
            const double at = (place - static_cast<double>(whole)) * kPhases;
            const std::size_t row = std::min(static_cast<std::size_t>(at), kPhases - 1);
            const float way = static_cast<float>(at - static_cast<double>(row));
            const std::size_t taps = 2 * half_;
            const float *a = &table_[row * taps], *b = a + taps, *x = &in_[whole * 2];
            float left = 0, right = 0;
            for (std::size_t k = 0; k < taps; ++k) {
                const float h = a[k] + (b[k] - a[k]) * way;
                left += x[k * 2] * h;
                right += x[k * 2 + 1] * h;
            }
            out[n * 2] += left;
            out[n * 2 + 1] += right;
        }
        const auto used = static_cast<std::size_t>(place);
        phase_ = place - static_cast<double>(used);
        return drop + used;
    }
    // Whether the last take found too little (a gap in the stream's sound).
    bool was_short() const { return short_; }
    // Where the sound is against its place, in seconds, over the last two.
    double off() const { return slow_; }

private:
    // The filter's table: phases between two input frames, zero crossings each side, the cutoff as a part of the lower
    // rate's Nyquist frequency, and the Kaiser window's beta (about 90 dB down outside the band).
    static constexpr std::size_t kPhases = 256;
    static constexpr double kZeros = 32, kRolloff = 0.91, kBeta = 9.0, kPi = 3.14159265358979323846;
    // What is near its place, in seconds, and the parts taken back in a second of what the sound is off by and of what is
    // over that.
    static constexpr double kNear = 0.002, kSlowly = 0.05, kBack = 0.2;

    static double bessel(double x) {
        double sum = 1, term = 1;
        for (int k = 1; k < 64; ++k) {
            term *= (x / (2 * k)) * (x / (2 * k));
            sum += term;
            if (term < sum * 1e-17) break;
        }
        return sum;
    }
    void design(int rate) {
        rate_ = rate;
        const double cutoff = std::min(1.0, static_cast<double>(out_rate_) / rate) * kRolloff;
        half_ = static_cast<std::size_t>(std::ceil(kZeros / cutoff));
        const std::size_t taps = 2 * half_;
        table_.assign((kPhases + 1) * taps, 0.0f);
        for (std::size_t p = 0; p <= kPhases; ++p) {
            const double frac = static_cast<double>(p) / kPhases;
            float* row = &table_[p * taps];
            double sum = 0;
            for (std::size_t k = 0; k < taps; ++k) {
                // Tap k is `d` input frames from the place between two frames that is asked for.
                const double d = static_cast<double>(k) - static_cast<double>(half_) + 1 - frac, x = cutoff * d, t = d / static_cast<double>(half_);
                const double h = (x == 0 ? 1 : std::sin(kPi * x) / (kPi * x)) * (std::abs(t) < 1 ? bessel(kBeta * std::sqrt(1 - t * t)) : 0);
                row[k] = static_cast<float>(h);
                sum += h;
            }
            // A steady input comes out at its level whatever the phase.
            for (std::size_t k = 0; k < taps; ++k) row[k] = static_cast<float>(row[k] / sum);
        }
        restart();
    }

    const int out_rate_;
    const double delay_;
    int rate_ = 0;
    std::size_t half_ = 1;
    std::vector<float> table_, in_;
    // The place between two input frames, where the sound is against its place over the last seconds, and the speed it is taken at.
    double phase_ = 0, slow_ = 0, speed_ = 0;
    bool buffering_ = true, short_ = false;
};

}  // namespace arm32::live
