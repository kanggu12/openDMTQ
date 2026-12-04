// How coarsely each picture of a computer's broadcast is written: one number a picture (H.264's quantizer, QP) that keeps the
// stream at its bitrate. Plain sums, with no Windows in them, so that a test can drive them (settingstest.cpp).
//
// Windows' encoder can keep a bitrate by itself, and does it second by second: a cut, a page that slides in and a stream's
// first second have to be written in the bits of a moment in which nothing moves, and break up into blocks, while the still
// moments after them get more than anybody sees. A viewer's player has some ten seconds in hand, so what counts is what a line
// carries over several of them. So the quantizer is told here, and hardly changes from picture to picture: it follows the last
// twelve seconds' bits, and goes up early only where the stream has run ahead of the line by the better part of a second.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>

namespace arm32::desktop_live {

class Quantizer {
public:
    // The finest one used, which nobody tells from the picture itself, and the coarsest.
    static constexpr int kFinest = 22, kCoarsest = 51;

    explicit Quantizer(int bitrate) : bitrate_(std::max(1, bitrate)) {
        // Where a stream begins: about what a song's video needs at the bits of each quality, held for as little as one second,
        // so that the stream's own pictures soon say better.
        paid_for_ = kBeginning;
        cost_ = kBeginning * bitrate_ * width(31);
    }

    // Another bitrate from the next picture on: what is known about the pictures stays.
    void bitrate(int bits) {
        bits = std::max(1, bits);
        ahead_ *= static_cast<double>(bitrate_) / bits;
        bitrate_ = bits;
    }

    // The next picture's. A key frame is written finer: the two seconds after it are made from it.
    int next(bool key) {
        // The quantizer at which the last seconds would have taken just their bits.
        const double steady = 6 * std::log2(cost_ / (paid_for_ * bitrate_));
        // The further ahead of the line, the coarser: by a hair at first, so that the line catches up within some seconds, steeply
        // past a second, and a wall before two, which also keeps a segment of two seconds under what the server takes of one
        // at the highest bitrate.
        const double over = std::max(0.0, ahead_ - 0.8);
        const double coarser = ahead_ + 2 * over + over * over + 8 * std::max(0.0, ahead_ - 1) + 40 * std::max(0.0, ahead_ - 1.5);
        now_ = std::clamp(static_cast<int>(std::lround(steady + coarser - (key ? 2.3 : 0))), kFinest, kCoarsest);
        return now_;
    }

    // What the picture took, `seconds` after the one before it.
    void wrote(std::size_t bytes, double seconds) {
        const double bits = static_cast<double>(bytes) * 8;
        // Pictures that stayed away for a while say nothing about those that come.
        const double counted = std::clamp(seconds, 0.0, 0.25), keep = std::exp(-counted / kRemembered);
        // A picture's bits fall as its quantizer's width grows: their product is what the picture itself costs.
        cost_ = cost_ * keep + bits * width(now_);
        paid_for_ = paid_for_ * keep + counted;
        // Still pictures leave it at the finest, where it is back from at once.
        cost_ = std::clamp(cost_, paid_for_ * bitrate_ * width(kFinest), paid_for_ * bitrate_ * width(kCoarsest));
        // A line saves nothing up: bits that were not needed are not there later.
        ahead_ = std::max(0.0, ahead_ + bits / bitrate_ - std::max(0.0, seconds));
    }

    // How many seconds of its line the stream is ahead.
    double ahead() const { return ahead_; }

private:
    // The width of a quantizer's steps, which doubles with every six.
    static double width(double quantizer) { return std::exp2(quantizer / 6); }

    static constexpr double kRemembered = 12, kBeginning = 1;
    int bitrate_;
    int now_ = 31;
    // The last seconds' bits, each picture's times its quantizer's width, and the seconds themselves; both fade.
    double cost_ = 0, paid_for_ = 0;
    double ahead_ = 0;
};

}  // namespace arm32::desktop_live
