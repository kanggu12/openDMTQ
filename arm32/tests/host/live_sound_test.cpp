// Checks how a broadcast's sound is taken from the game's (src/live_sound.h) on the build machine, with no phone and no
// encoder:
//
//   c++ -std=c++20 -O2 -Iarm32/src arm32/tests/host/live_sound_test.cpp -o /tmp/live_sound_test && /tmp/live_sound_test
//
// Tones at every rate a game's sound has come out as the same tones with everything else far below them, up to the top of
// what is heard; a tone the stream has no place for does not fold back into it; and over a long broadcast whose sound
// device runs fast or slow against the system's clock, by more than a real one does, the sound stays beside the picture
// with no gap and no jump.
#include "live_sound.h"

#include <cstdint>
#include <cstdio>
#include <vector>

using arm32::live::SoundFeed;

namespace {

int g_failures = 0;
void check(bool ok, const char* what, double got, double want) {
    std::printf("%s %s: %.2f (want %.2f)\n", ok ? "ok  " : "FAIL", what, got, want);
    if (!ok) ++g_failures;
}

constexpr double kPi = 3.14159265358979323846;
constexpr int kOut = 48000;
constexpr std::size_t kChunk = 1024;
constexpr double kDelay = 0.150;

// A game whose sound is a function of the time it is played at, mixed `period` seconds at a time by a device whose second
// is `1 + fast` of the system's; a broadcast taking it a chunk at a time by the system's clock for `seconds`.
struct Game {
    int rate;
    double fast, period;
    // What was mixed, as a running count of frames, and the ring's tail.
    std::int64_t head = 0, tail = 0;
    std::vector<float> ring = std::vector<float>(1u << 19);
    // From `jump_at` on it mixes `jump` seconds earlier than it did (later below 0), in seconds.
    double jump_at = 1e9, jump = 0;
    template <class Signal>
    void mix_until(double now, Signal&& signal) {
        const auto frames = static_cast<std::int64_t>(period * rate);
        // The n-th period is mixed when the device has come to it.
        const double by = now > jump_at ? now + jump : now;
        while (static_cast<double>(head + frames) / (rate * (1.0 + fast)) <= by) {
            for (std::int64_t i = 0; i < frames; ++i) ring[static_cast<std::size_t>((head + i) % (1 << 19))] = static_cast<float>(signal(static_cast<double>(head + i) / rate));
            head += frames;
        }
    }
};

template <class Signal>
std::vector<float> broadcast(Game& g, SoundFeed& feed, double seconds, int& gaps, double& worst_off, Signal&& signal) {
    std::vector<float> out;
    gaps = 0;
    worst_off = 0;
    for (double now = 0; now < seconds; now += static_cast<double>(kChunk) / kOut) {
        g.mix_until(now, signal);
        float chunk[kChunk * 2] = {};
        const std::size_t drop = feed.take(
            g.rate, static_cast<std::size_t>(g.head - g.tail),
            [&](std::size_t i, int) { return g.ring[static_cast<std::size_t>((g.tail + static_cast<std::int64_t>(i)) % (1 << 19))]; }, chunk, kChunk);
        g.tail += static_cast<std::int64_t>(drop);
        gaps += feed.was_short();
        if (now > 5) worst_off = std::max(worst_off, std::fabs(feed.off()));
        for (std::size_t i = 0; i < kChunk; ++i) out.push_back(chunk[i * 2]);
    }
    return out;
}

// How far a tone of `freq` stands above everything else in `x` (from `from` on), in dB: block by block the tone that fits
// best is taken out, its frequency looked for around `freq`, as the steering moves it by a hair, and the rest is left.
double tone_over_rest(const std::vector<float>& x, double freq, std::size_t from) {
    double signal = 0, rest = 0;
    constexpr std::size_t kBlock = 2048;
    for (std::size_t at = from; at + kBlock <= x.size(); at += 4 * kBlock) {
        double power = 0;
        for (std::size_t i = 0; i < kBlock; ++i) power += static_cast<double>(x[at + i]) * x[at + i];
        // What the best tone of one frequency leaves of the block.
        const auto left = [&](double f) {
            double ss = 0, cc = 0, sc = 0, xs = 0, xc = 0;
            for (std::size_t i = 0; i < kBlock; ++i) {
                const double p = 2 * kPi * f * (static_cast<double>(i) - kBlock / 2) / kOut, c = std::cos(p), n = std::sin(p);
                ss += n * n;
                cc += c * c;
                sc += n * c;
                xs += x[at + i] * n;
                xc += x[at + i] * c;
            }
            const double det = ss * cc - sc * sc, a = (xs * cc - xc * sc) / det, b = (xc * ss - xs * sc) / det;
            return power - (a * xs + b * xc);
        };
        // The least of it between half a per mille under and over: a search by thirds.
        double low = freq * (1 - 5e-4), high = freq * (1 + 5e-4);
        for (int i = 0; i < 40; ++i) {
            const double m = low + (high - low) / 3, n = high - (high - low) / 3;
            if (left(m) < left(n)) high = n;
            else low = m;
        }
        rest += std::max(left((low + high) / 2), 0.0);
        signal += power;
    }
    return 10 * std::log10(signal / std::max(rest, 1e-30));
}
double level_db(const std::vector<float>& x, std::size_t from, double amplitude) {
    double power = 0;
    for (std::size_t i = from; i < x.size(); ++i) power += static_cast<double>(x[i]) * x[i];
    return 10 * std::log10(std::max(power / static_cast<double>(x.size() - from), 1e-30) / (amplitude * amplitude / 2));
}

}  // namespace

int main() {
    char what[200];
    int gaps;
    double off;
    // The rates games' sound has: a phone's, and a computer's devices'. Mixed 10 ms at a time, as an audio engine takes it.
    for (const int rate : {44100, 48000, 96000, 192000}) {
        for (const double freq : {1000.0, 10000.0, 16000.0, 19000.0}) {
            Game g{rate, 0, 0.010};
            SoundFeed feed(kOut, kDelay);
            const std::vector<float> out = broadcast(g, feed, 4, gaps, off, [&](double t) { return 0.5 * std::sin(2 * kPi * freq * t); });
            std::snprintf(what, sizeof what, "%d Hz, a tone of %.0f Hz above the rest, dB", rate, freq);
            const double over = tone_over_rest(out, freq, kOut);
            check(over >= 58, what, over, 58);
            std::snprintf(what, sizeof what, "%d Hz, the level of %.0f Hz, dB", rate, freq);
            const double level = level_db(out, kOut, 0.5);
            // The filter lets go between 19 and 22 kHz on a phone's 44,100 Hz.
            check(std::fabs(level) < (rate == 44100 && freq > 18000 ? 0.5 : 0.1), what, level, 0);
        }
    }
    // A tone the stream has no place for.
    {
        Game g{192000, 0, 0.005};
        SoundFeed feed(kOut, kDelay);
        const std::vector<float> out = broadcast(g, feed, 3, gaps, off, [&](double t) { return 0.5 * std::sin(2 * kPi * 30000 * t); });
        const double level = level_db(out, kOut, 0.5);
        check(level < -80, "192000 Hz, a tone of 30000 Hz folded back, dB", level, -80);
    }
    // Half an hour with a device 200 ppm fast, then slow (a computer's own are within 50): the sound at its place in the
    // picture's time at every moment, and no gap. What is played says when it was: the signal is the time itself.
    for (const double fast : {200e-6, -200e-6}) {
        Game g{48000, fast, 0.010};
        SoundFeed feed(kOut, kDelay);
        const double seconds = 1800;
        // A slow ramp of the device's own time, 0 to 1 over the half hour: a frame says when the device played it.
        const std::vector<float> out = broadcast(g, feed, seconds, gaps, off, [&](double t) { return t / 2000; });
        check(gaps == 0, "half an hour, gaps", gaps, 0);
        double worst = 0, first = 0, last = 0;
        for (std::size_t i = kOut * 10; i < out.size(); i += kOut) {
            // The moment of the stream's own clock the frame stands for, against the moment it was mixed: the chunk taken
            // at `now` is said to be `delay` older.
            const double said = static_cast<double>(i) / kOut - kDelay, mixed = static_cast<double>(out[i]) * 2000 / (1 + fast);
            const double late = (mixed - said) * 1000;
            worst = std::max(worst, std::fabs(late));
            if (!first) first = late;
            last = late;
        }
        std::snprintf(what, sizeof what, "half an hour with a device %+.0f ppm off: the sound beside its moment, ms at the worst", fast * 1e6);
        check(worst < 12, what, worst, 12);
        std::snprintf(what, sizeof what, "half an hour with a device %+.0f ppm off: how far it went from the first seconds to the last, ms", fast * 1e6);
        check(std::fabs(last - first) < 6, what, last - first, 6);
    }
    // A game's sound that is mixed 40 ms earlier from a moment on (its output opened anew and filled), and 40 ms later (held up
    // in a busy moment): beside its picture again within seconds, with no gap and nothing left out.
    for (const double jump : {0.040, -0.040}) {
        Game g{192000, 0, 0.005};
        g.jump_at = 20;
        g.jump = jump;
        SoundFeed feed(kOut, kDelay);
        const std::vector<float> out = broadcast(g, feed, 60, gaps, off, [&](double t) { return t / 100; });
        double after = 0, apart = 0;
        for (std::size_t i = 0; i < out.size(); i += kOut / 10) {
            const double now = static_cast<double>(i) / kOut, mixed = static_cast<double>(out[i]) * 100 - (now - kDelay > g.jump_at ? jump : 0);
            const double late = std::fabs(mixed - (now - kDelay)) * 1000;
            if (now > 35) after = std::max(after, late);
            else if (now > 22) apart = std::max(apart, late);
        }
        std::snprintf(what, sizeof what, "the sound mixed %+.0f ms from a moment on: beside its picture 15 s later, ms at the worst", jump * 1000);
        check(after < 8 && gaps == 0 && apart < 45, what, after, 8);
    }
    // A mixer that stops for longer than the delay and comes back: silence, then the sound at its place again.
    {
        SoundFeed feed(kOut, kDelay);
        Game g{48000, 0, 0.010};
        auto signal = [](double t) { return 0.25 + 0 * t; };
        broadcast(g, feed, 2, gaps, off, signal);
        // The ring run empty: one short take, silence after it, and a new start from the delay's worth.
        float chunk[kChunk * 2] = {};
        int shorts = 0;
        for (int i = 0; i < 12; ++i) {
            const std::size_t have = static_cast<std::size_t>(g.head - g.tail);
            g.tail += static_cast<std::int64_t>(feed.take(48000, have, [](std::size_t, int) { return 0.25f; }, chunk, kChunk));
            shorts += feed.was_short();
        }
        check(shorts == 1, "a mixer that stopped, the gaps counted", shorts, 1);
        float after[kChunk * 2] = {};
        feed.take(48000, 48000 * 3 / 10, [](std::size_t, int) { return 0.25f; }, after, kChunk);
        check(std::fabs(after[kChunk] - 0.25f) < 0.001, "a mixer that came back, the sound's level", after[kChunk], 0.25);
    }
    std::printf(g_failures ? "%d FAILED\n" : "ALL CHECKS PASSED\n", g_failures);
    return g_failures ? 1 : 0;
}
