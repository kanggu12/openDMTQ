// The player's own sound controls over the game's (the settings file's volume, music_volume, effects_volume, eq,
// eq_low, eq_mid and eq_high; the in-game sound panel changes them as the game plays): the gains they make and the
// equaliser on the whole mix. Plain arithmetic apart from any device, so that a check (audiotest.cpp) runs tones
// through it.
//
// - Master (volume), music and effects in percent, each a gain of the square of its share (half way is about half as
//   loud, as the master always was). Music and effects are shares of the master: the game's music (the song's own
//   stream, the menus' music, a song's preview) and its effects (the notes' key sounds, the judgement's and the menus'
//   sounds).
// - The equaliser: three bands, a low shelf at 120 Hz, a peak at 1 kHz an octave and a half wide, a high shelf at 6 kHz
//   (RBJ's biquads, Audio EQ Cookbook), each -12 to +12 dB; presets for flat, bass, vocal and treble, or the bands as
//   chosen (custom). A band raised takes the same off the whole first, so that a raised band never clips where the mix
//   was full. Flat is no filter at all: the mix passes as it is.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <string>
#include <vector>

namespace player::audio {

// The equaliser's presets, as the settings file names them, and the bands each sets (dB: low, mid, high).
enum class EqPreset { kFlat, kBass, kVocal, kTreble, kCustom };
struct EqBands {
    int low = 0, mid = 0, high = 0;
};
inline const char* eq_name(EqPreset p) {
    switch (p) {
    case EqPreset::kFlat: return "flat";
    case EqPreset::kBass: return "bass";
    case EqPreset::kVocal: return "vocal";
    case EqPreset::kTreble: return "treble";
    case EqPreset::kCustom: return "custom";
    }
    return "flat";
}
// A preset by its name, false for none.
inline bool eq_from_name(const std::string& name, EqPreset& out) {
    for (EqPreset p : {EqPreset::kFlat, EqPreset::kBass, EqPreset::kVocal, EqPreset::kTreble, EqPreset::kCustom}) {
        if (name == eq_name(p)) {
            out = p;
            return true;
        }
    }
    return false;
}
// The bands a preset sets: bass lifts the low end, vocal the voices' middle (a little off the low end so that the voice
// stands out), treble the top; custom keeps the bands chosen.
inline EqBands preset_bands(EqPreset p, EqBands custom) {
    switch (p) {
    case EqPreset::kFlat: return {0, 0, 0};
    case EqPreset::kBass: return {6, 0, 0};
    case EqPreset::kVocal: return {-2, 4, 1};
    case EqPreset::kTreble: return {0, 0, 6};
    case EqPreset::kCustom: return custom;
    }
    return {0, 0, 0};
}
// The band limits, in dB.
constexpr int kEqMost = 12;
inline int clamp_band(int db) { return std::clamp(db, -kEqMost, kEqMost); }

// A share in percent as a gain: its square, 0 to 1 (the master's rule since it began).
inline float percent_gain(int percent) {
    const float share = static_cast<float>(std::clamp(percent, 0, 100)) / 100.0f;
    return share * share;
}

// What the controls are now: the master, music and effects in percent, and the equaliser.
struct Levels {
    int master = 100, music = 100, effects = 100;
    EqPreset eq = EqPreset::kFlat;
    // The bands as chosen for custom (presets set their own).
    EqBands custom;
    // The bands in use: the preset's, or the custom ones.
    EqBands bands() const { return preset_bands(eq, custom); }
};

// One biquad's coefficients (normalised: a0 is 1) and its two samples of state per channel. Doubles: at 192 kHz a filter
// at 120 Hz has its poles so near 1 that floats' rounding, fed back through them, is noise of its own.
struct Biquad {
    double b0 = 1, b1 = 0, b2 = 0, a1 = 0, a2 = 0;
    // Direct form I's past: x[n-1], x[n-2], y[n-1], y[n-2] for each of two channels.
    double x1[2] = {}, x2[2] = {}, y1[2] = {}, y2[2] = {};
    double run(int c, double x) {
        const double y = b0 * x + b1 * x1[c] + b2 * x2[c] - a1 * y1[c] - a2 * y2[c];
        x2[c] = x1[c];
        x1[c] = x;
        y2[c] = y1[c];
        y1[c] = y;
        return y;
    }
};

// RBJ's shelves and peak (the Audio EQ Cookbook), at `rate` frames a second: `low` for the low shelf, else the high,
// with a shelf slope of 1; the peak with the bandwidth `octaves`. Gains in dB; 0 dB is a pass-through.
inline Biquad shelf(double rate, double freq, double db, bool low) {
    const double A = std::pow(10.0, db / 40.0);
    const double w0 = 2.0 * 3.14159265358979323846 * freq / rate;
    const double cw = std::cos(w0), sw = std::sin(w0);
    // Slope S = 1: alpha = sin(w0)/2 * sqrt(2).
    const double alpha = sw / 2.0 * std::sqrt(2.0);
    const double sa = 2.0 * std::sqrt(A) * alpha;
    double b0, b1, b2, a0, a1, a2;
    if (low) {
        b0 = A * ((A + 1) - (A - 1) * cw + sa);
        b1 = 2 * A * ((A - 1) - (A + 1) * cw);
        b2 = A * ((A + 1) - (A - 1) * cw - sa);
        a0 = (A + 1) + (A - 1) * cw + sa;
        a1 = -2 * ((A - 1) + (A + 1) * cw);
        a2 = (A + 1) + (A - 1) * cw - sa;
    } else {
        b0 = A * ((A + 1) + (A - 1) * cw + sa);
        b1 = -2 * A * ((A - 1) + (A + 1) * cw);
        b2 = A * ((A + 1) + (A - 1) * cw - sa);
        a0 = (A + 1) - (A - 1) * cw + sa;
        a1 = 2 * ((A - 1) - (A + 1) * cw);
        a2 = (A + 1) - (A - 1) * cw - sa;
    }
    Biquad q;
    q.b0 = b0 / a0;
    q.b1 = b1 / a0;
    q.b2 = b2 / a0;
    q.a1 = a1 / a0;
    q.a2 = a2 / a0;
    return q;
}
inline Biquad peak(double rate, double freq, double db, double octaves) {
    const double A = std::pow(10.0, db / 40.0);
    const double w0 = 2.0 * 3.14159265358979323846 * freq / rate;
    const double cw = std::cos(w0), sw = std::sin(w0);
    const double alpha = sw * std::sinh(std::log(2.0) / 2.0 * octaves * w0 / sw);
    const double a0 = 1 + alpha / A;
    Biquad q;
    q.b0 = (1 + alpha * A) / a0;
    q.b1 = (-2 * cw) / a0;
    q.b2 = (1 - alpha * A) / a0;
    q.a1 = (-2 * cw) / a0;
    q.a2 = (1 - alpha / A) / a0;
    return q;
}

// The equaliser's corners: the low shelf's, the peak's centre and width, the high shelf's.
constexpr double kLowHz = 120, kMidHz = 1000, kMidOctaves = 1.5, kHighHz = 6000;

// The three bands over interleaved stereo frames, with the headroom a raised band takes first. Set again on any change
// (its state kept, so that a change mid-sound makes no click beyond the curve's own change).
class Equalizer {
public:
    // At `rate` frames a second, the bands in dB. Flat leaves the frames as they are.
    void set(int rate, EqBands b) {
        b = {clamp_band(b.low), clamp_band(b.mid), clamp_band(b.high)};
        flat_ = b.low == 0 && b.mid == 0 && b.high == 0;
        const Biquad low = shelf(rate, kLowHz, b.low, true), mid = peak(rate, kMidHz, b.mid, kMidOctaves), high = shelf(rate, kHighHz, b.high, false);
        // The coefficients new, the past kept.
        copy_coefficients(low_, low);
        copy_coefficients(mid_, mid);
        copy_coefficients(high_, high);
        // The most a band raises, taken off the whole first.
        const int most = std::max({0, b.low, b.mid, b.high});
        pre_ = std::pow(10.0, -most / 20.0);
        bands_ = b;
    }
    // Runs `frames` stereo frames in place.
    void run(float* stereo, std::size_t frames) {
        if (flat_) return;
        for (std::size_t i = 0; i < frames; ++i) {
            for (int c = 0; c < 2; ++c) {
                double x = static_cast<double>(stereo[i * 2 + static_cast<std::size_t>(c)]) * pre_;
                x = low_.run(c, x);
                x = mid_.run(c, x);
                x = high_.run(c, x);
                stereo[i * 2 + static_cast<std::size_t>(c)] = static_cast<float>(x);
            }
        }
    }
    bool flat() const { return flat_; }
    EqBands bands() const { return bands_; }
    float headroom() const { return static_cast<float>(pre_); }

private:
    static void copy_coefficients(Biquad& to, const Biquad& from) {
        to.b0 = from.b0;
        to.b1 = from.b1;
        to.b2 = from.b2;
        to.a1 = from.a1;
        to.a2 = from.a2;
    }
    bool flat_ = true;
    double pre_ = 1;
    EqBands bands_;
    Biquad low_, mid_, high_;
};

// Holds a mix that is louder than full scale under it by turning it down around its peaks, where cutting the peaks off
// (as a phone's mixer does) puts a buzz on them: many key sounds at once over a song made as loud as full scale allows,
// a band raised, and the peaks between the samples of a loud song, which come out when it is brought to the device's
// rate. The gain falls to what a peak needs over the millisecond before it, as far as that is within the frames given
// (the mixer gives a period at a time, and waits for none after it: the limiter adds no delay), and comes back after it.
// Frames that stay within full scale while nothing is held down pass as they are, bit for bit.
class Limiter {
public:
    explicit Limiter(int rate) : fall_(static_cast<float>(1.0 / (kFallMs * rate / 1000.0))), back_(static_cast<float>(1.0 - std::exp(-1000.0 / (kBackMs * rate)))) {}
    // Runs `frames` stereo frames in place; how many samples were over full scale.
    std::size_t run(float* stereo, std::size_t frames) {
        // The loudest of the two channels says the gain of both, so that the stereo picture stays where it was.
        float most = 0;
        for (std::size_t i = 0; i < frames * 2; ++i) most = std::max(most, std::fabs(stereo[i]));
        if (most <= kFull && gain_ >= kWhole) {
            gain_ = 1;
            return 0;
        }
        std::size_t over = 0;
        need_.resize(frames);
        // Backwards: what each frame needs, and the way down to what comes after it.
        float ahead = 1;
        for (std::size_t i = frames; i-- > 0;) {
            const float loud = std::max(std::fabs(stereo[i * 2]), std::fabs(stereo[i * 2 + 1]));
            over += static_cast<std::size_t>(std::fabs(stereo[i * 2]) > 1.0f) + static_cast<std::size_t>(std::fabs(stereo[i * 2 + 1]) > 1.0f);
            ahead = std::min({1.0f, ahead + fall_, loud > kFull ? kFull / loud : 1.0f});
            need_[i] = ahead;
        }
        // Forwards: back up slowly, never above what is needed.
        for (std::size_t i = 0; i < frames; ++i) {
            gain_ = std::min(need_[i], gain_ + (1.0f - gain_) * back_);
            stereo[i * 2] *= gain_;
            stereo[i * 2 + 1] *= gain_;
            least_ = std::min(least_, gain_);
        }
        return over;
    }
    // The least gain since the last look (1: nothing was held down).
    float take_least() {
        const float l = least_;
        least_ = 1;
        return l;
    }

private:
    // Just under full scale, so that a device's integers do not step over it; a gain so near 1 that it is 1.
    static constexpr float kFull = 0.9995f, kWhole = 0.99995f;
    // The way down from full to nothing, and the time back up (to a third of the rest).
    static constexpr double kFallMs = 2, kBackMs = 60;
    float fall_, back_, gain_ = 1, least_ = 1;
    std::vector<float> need_;
};

}  // namespace player::audio
