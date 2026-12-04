// Tests of the desktop player's mixer (mixer.h), on the host alone: the resampler's accuracy (a tone in the band comes
// out as the same tone with everything else far below it, a tone above the output's band does not fold back into it),
// a stream's formats, its write waiting while the buffer is full and its underrun counter, a game's thread whose blocks
// come late and how long a sound it starts waits, the mix of two streams and what holds it under full scale, no step in
// the sound where a control moves, and the null output keeping real time. Prints one line per check, then "ALL CHECKS PASSED".
#include "hit_moment.h"
#include "mixer.h"
#include "music_follow.h"
#include "openal_rate.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <random>
#include <string>
#include <thread>
#include <vector>

using namespace player::audio;

namespace {

int g_checks = 0, g_failures = 0;

void check(bool ok, const char* what) {
    ++g_checks;
    if (!ok) ++g_failures;
    std::printf("%s %s\n", ok ? "ok  " : "FAIL", what);
}

constexpr double kPi = 3.14159265358979323846;

// A tone of `freq` Hz at `rate`, `seconds` long, as interleaved stereo.
std::vector<float> tone(double freq, int rate, double seconds, double amplitude) {
    std::size_t frames = static_cast<std::size_t>(rate * seconds);
    std::vector<float> v(frames * kChannels);
    for (std::size_t n = 0; n < frames; ++n) {
        float x = static_cast<float>(amplitude * std::sin(2 * kPi * freq * static_cast<double>(n) / rate));
        v[n * 2] = x;
        v[n * 2 + 1] = x;
    }
    return v;
}

// `input` through a resampler, a period of output at a time as the mixer asks for it.
std::vector<float> resample(const std::vector<float>& input, int in_rate, int out_rate) {
    Resampler r(in_rate, out_rate);
    std::size_t at = 0, in_frames = input.size() / kChannels;
    std::vector<float> out;
    std::vector<float> period(240 * kChannels);
    for (;;) {
        std::size_t made = r.run(period.data(), 240, [&](float* dst, std::size_t max) {
            std::size_t n = std::min(max, in_frames - at);
            std::memcpy(dst, input.data() + at * kChannels, n * kChannels * sizeof(float));
            at += n;
            return n;
        });
        out.insert(out.end(), period.begin(), period.begin() + static_cast<std::ptrdiff_t>(made * kChannels));
        if (made < 240) break;
    }
    return out;
}

// The ratio of a tone's power to that of everything else in `out` (the tone `freq` at `rate` it should be), in dB, left
// channel, away from the ends where the input starts and stops.
double snr_db(const std::vector<float>& out, double freq, int rate, double amplitude) {
    double signal = 0, noise = 0;
    std::size_t frames = out.size() / kChannels;
    for (std::size_t n = 500; n + 500 < frames; ++n) {
        double want = amplitude * std::sin(2 * kPi * freq * static_cast<double>(n) / rate);
        double got = out[n * 2];
        signal += want * want;
        noise += (got - want) * (got - want);
    }
    return 10 * std::log10(signal / std::max(noise, 1e-30));
}

// The level of `out` against `amplitude`, in dB, away from the ends.
double level_db(const std::vector<float>& out, double amplitude) {
    double power = 0;
    std::size_t frames = out.size() / kChannels, n0 = 500, count = 0;
    for (std::size_t n = n0; n + 500 < frames; ++n, ++count) power += static_cast<double>(out[n * 2]) * out[n * 2];
    double rms = std::sqrt(power / std::max<std::size_t>(count, 1));
    return 20 * std::log10(std::max(rms, 1e-30) / (amplitude / std::sqrt(2.0)));
}

// An output for the tests: keeps what the mixer writes, a period every millisecond. Made shut, it holds the mixer at
// its first write until the test opens it: what the test sets up meanwhile starts in one and the same period.
class Capture : public Output {
public:
    Capture(int rate, bool open) : rate_(rate), open_(open) {}
    const char* name() const override { return "capture"; }
    int rate() const override { return rate_; }
    double buffer_ms() const override { return 1000; }
    bool write(const float* data, std::size_t frames) override {
        std::unique_lock<std::mutex> l(lock_);
        frames_.insert(frames_.end(), data, data + frames * kChannels);
        opened_.wait(l, [this] { return open_; });
        l.unlock();
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
        return true;
    }
    void open() {
        {
            std::lock_guard<std::mutex> l(lock_);
            open_ = true;
        }
        opened_.notify_all();
    }
    std::vector<float> taken() {
        std::lock_guard<std::mutex> l(lock_);
        return frames_;
    }

private:
    int rate_;
    std::mutex lock_;
    std::condition_variable opened_;
    bool open_;
    std::vector<float> frames_;
};

// What an output got of two streams, once it has the last of both: `length` frames of each. A stream counts a period as the mixer takes
// it, before the output has it, and on a busy computer the mixer's thread may stand between the two: the sound is there as a whole
// when there is silence behind it.
std::vector<float> all_of(Capture* out, const Stream& a, const Stream& b, std::uint64_t length) {
    for (int k = 0; k < 2000; ++k) {
        const bool mixed = a.played() >= length && b.played() >= length;
        std::vector<float> got = out->taken();
        if (mixed && !got.empty() && got.back() == 0.0f) return got;
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }
    return out->taken();
}

// An output as WASAPI reports itself for the last game's result: shared, a 10 ms engine period, 22 ms buffered, and
// latencies of 17, 18 and 22 ms measured (its clock's); a period's time a write, as a device keeps it.
class Measured : public Output {
public:
    const char* name() const override { return "WASAPI"; }
    int rate() const override { return 48000; }
    double buffer_ms() const override { return 22; }
    const char* mode() const override { return "shared"; }
    double period_ms() const override { return 10; }
    Latency take_latency() override {
        std::lock_guard<std::mutex> l(lock_);
        Latency out = latency_;
        latency_ = {};
        return out;
    }
    bool write(const float*, std::size_t frames) override {
        std::this_thread::sleep_for(std::chrono::microseconds(static_cast<long long>(frames) * 1000000 / 48000));
        std::lock_guard<std::mutex> l(lock_);
        // Three measures once, then none: the result's mean and extremes are known.
        if (!measured_) {
            for (double ms : {17.0, 18.0, 22.0}) latency_.add(ms);
            measured_ = true;
        }
        return true;
    }

private:
    std::mutex lock_;
    Latency latency_;
    bool measured_ = false;
};

// A key's value in a result's text ("" when it has none).
std::string value_of(const std::string& text, const std::string& key) {
    const std::string at = "\n" + key + "=";
    const std::size_t i = text.find(at);
    if (i == std::string::npos) return "";
    const std::size_t from = i + at.size(), end = text.find('\n', from);
    return text.substr(from, end == std::string::npos ? std::string::npos : end - from);
}

}  // namespace

int main() {
    char what[200];

    // Tones well inside the band, through each change of rate the game's streams need: FMOD at 24000 Hz and OpenAL at
    // 44100 Hz to the output's 48000 Hz, and a 48000 Hz stream to a 44100 Hz sound card.
    struct Case {
        int in, out;
        double freq;
    } cases[] = {{24000, 48000, 1000}, {24000, 48000, 9000}, {44100, 48000, 1000}, {44100, 48000, 17000},
                 {48000, 44100, 1000}, {48000, 44100, 17000}, {22050, 48000, 8000}};
    for (const Case& k : cases) {
        std::vector<float> out = resample(tone(k.freq, k.in, 1.0, 0.5), k.in, k.out);
        double snr = snr_db(out, k.freq, k.out, 0.5);
        std::snprintf(what, sizeof what, "%d Hz to %d Hz, a %.0f Hz tone: %.1f dB above the rest (want 80)", k.in, k.out, k.freq, snr);
        check(snr >= 80, what);
        // As long as the input says: a second in, a second out.
        std::size_t frames = out.size() / kChannels;
        std::snprintf(what, sizeof what, "%d Hz to %d Hz: %zu frames from a second (want %d, less the filter's reach)", k.in, k.out, frames, k.out);
        check(frames <= static_cast<std::size_t>(k.out) && frames + 100 >= static_cast<std::size_t>(k.out), what);
    }
    // Above the output's band: a 23000 Hz tone at 48000 Hz has no place at 44100 Hz, and must not fold back to 21100 Hz.
    {
        std::vector<float> out = resample(tone(23000, 48000, 1.0, 0.5), 48000, 44100);
        double level = level_db(out, 0.5);
        std::snprintf(what, sizeof what, "48000 Hz to 44100 Hz, a 23000 Hz tone: %.1f dB (want -80 or less)", level);
        check(level <= -80, what);
    }
    // The same rate in and out: the very samples.
    {
        std::vector<float> in = tone(440, 48000, 0.1, 0.5);
        std::vector<float> out = resample(in, 48000, 48000);
        check(out == in, "48000 Hz to 48000 Hz: the input as it is");
    }

    // A stream's formats: one channel is both, 8-bit is unsigned, 16-bit and float as they are. Streams of no mixer,
    // which the test mixes itself.
    {
        Stream s16(48000, 1, Encoding::S16, 1000, "s16", 48000), u8(48000, 2, Encoding::U8, 1000, "u8", 48000),
            f32(48000, 2, Encoding::F32, 1000, "f32", 48000);
        const std::int16_t mono[2] = {16384, -32768};
        const std::uint8_t bytes[4] = {192, 64, 128, 255};
        const float floats[4] = {0.25f, -0.5f, 0.0f, 1.0f};
        check(s16.write(mono, 2) == 2 && u8.write(bytes, 2) == 2 && f32.write(floats, 2) == 2, "writes of each format take every frame");
        std::vector<float> out(2 * kChannels, 0.0f);
        s16.play();
        s16.mix_into(out.data(), 2);
        check(out[0] == 0.5f && out[1] == 0.5f && out[2] == -1.0f && out[3] == -1.0f, "16-bit mono: each sample on both channels");
        std::fill(out.begin(), out.end(), 0.0f);
        u8.play();
        u8.mix_into(out.data(), 2);
        check(out[0] == 0.5f && out[1] == -0.5f && out[2] == 0.0f && out[3] == 127.0f / 128.0f, "8-bit stereo: 128 is silence");
        std::fill(out.begin(), out.end(), 0.0f);
        f32.play();
        f32.volume(0.5f, 1.0f);
        f32.mix_into(out.data(), 2);
        check(out[0] == 0.125f && out[1] == -0.5f && out[2] == 0.0f && out[3] == 1.0f, "float stereo, with each channel's gain");
    }

    // A write waits while the buffer is full, and goes on as the mixer takes frames; a stop lets it go.
    {
        Mixer mixer(std::make_unique<Capture>(48000, true));
        auto s = mixer.open(48000, 2, Encoding::F32, 100, "blocking");
        std::vector<float> data(300 * kChannels, 0.25f);
        std::atomic<std::size_t> taken{0};
        // Until a thread that writes is in its wait: the buffer is full. A busy computer may take longer to begin it than any fixed time.
        const auto full = [](const Stream& of) {
            for (int k = 0; k < 2000 && of.written() < 100; ++k) std::this_thread::sleep_for(std::chrono::milliseconds(5));
            std::this_thread::sleep_for(std::chrono::milliseconds(20));
        };
        std::thread writer([&] { taken = s->write(data.data(), 300); });
        full(*s);
        std::snprintf(what, sizeof what, "a write of 300 frames into a buffer of 100 waits: %zu frames in", static_cast<std::size_t>(s->written()));
        check(taken.load() == 0 && s->written() == 100, what);
        // Playing: the mixer takes a period at a time, and the rest goes in.
        s->play();
        writer.join();
        check(taken.load() == 300, "once the stream plays, the write takes all 300");
        // A stop lets a waiting write go with what it got in.
        auto t = mixer.open(48000, 2, Encoding::F32, 100, "stopped");
        // (A stop before the write would leave it waiting for the next one.)
        std::thread second([&] { taken = t->write(data.data(), 300); });
        full(*t);
        t->stop();
        second.join();
        std::snprintf(what, sizeof what, "a stop lets a waiting write go: %zu frames taken (want 100)", taken.load());
        check(taken.load() == 100, what);
        mixer.close(s);
        mixer.close(t);
    }

    // Underruns: a playing stream that had frames and runs out counts the period and the frames it was short; one
    // that never had any does not. A stream's start waits one period for a period's worth (as Android's mixer waits for
    // a track's first buffer), and what its first period lacks is silence before its first frames: a first write
    // shorter than a period is a later start, not a gap.
    {
        Stream fed(48000, 2, Encoding::F32, 1000, "fed", 48000), empty(48000, 2, Encoding::F32, 1000, "never fed", 48000);
        std::vector<float> data(100 * kChannels, 0.25f);
        fed.write(data.data(), 100);
        std::vector<float> out(240 * kChannels, 0.0f);
        fed.play();
        empty.play();
        fed.mix_into(out.data(), 240);
        check(fed.underruns() == 0 && fed.played() == 0, "a start with less than a period waits a period, no underrun");
        fed.mix_into(out.data(), 240);
        check(fed.underruns() == 0 && fed.played() == 100 && out[0] == 0.0f && out[139 * kChannels] == 0.0f && out[140 * kChannels] == 0.25f &&
                  out[239 * kChannels] == 0.25f,
              "the start's period: 140 frames of silence, then the 100 written, to the period's end");
        fed.mix_into(out.data(), 240);
        empty.mix_into(out.data(), 240);
        std::snprintf(what, sizeof what, "then a period with nothing: %llu underrun, %llu frames short", static_cast<unsigned long long>(fed.underruns()),
                      static_cast<unsigned long long>(fed.short_frames()));
        check(fed.underruns() == 1 && fed.short_frames() == 240 && fed.played() == 100, what);
        check(empty.underruns() == 0, "a stream nothing was written to is not short");
        // The game's second write coming while the start waited: the whole period from it, no gap at all.
        Stream later(48000, 2, Encoding::F32, 1000, "later", 48000);
        later.write(data.data(), 100);
        later.play();
        later.mix_into(out.data(), 240);
        std::vector<float> more(300 * kChannels, 0.25f);
        later.write(more.data(), 300);
        later.mix_into(out.data(), 240);
        std::snprintf(what, sizeof what, "a first write shorter than the period, the next one before it is needed: %llu underruns, %llu played",
                      static_cast<unsigned long long>(later.underruns()), static_cast<unsigned long long>(later.played()));
        check(later.underruns() == 0 && later.played() == 240, what);
        // A stream at a rate of its own (22050 Hz into 192 kHz, as the game's AudioTrack on a 192 kHz device with 20 ms
        // periods): its start waits for 20 ms of its own frames, then plays without a gap.
        Stream song(22050, 2, Encoding::F32, 4096, "song", 192000);
        std::vector<float> song_data(400 * kChannels, 0.25f);
        song.write(song_data.data(), 400);
        song.play();
        std::vector<float> period(3840 * kChannels, 0.0f);
        song.mix_into(period.data(), 3840);
        check(song.played() == 0 && song.underruns() == 0, "22050 Hz into 20 ms periods at 192 kHz: 400 frames wait for the 441 a period takes");
        song.write(song_data.data(), 400);
        song.mix_into(period.data(), 3840);
        std::snprintf(what, sizeof what, "then a whole period from the next write: %llu underruns, %llu played", static_cast<unsigned long long>(song.underruns()),
                      static_cast<unsigned long long>(song.played()));
        check(song.underruns() == 0 && song.played() > 400, what);
        // The game's AudioTrack at 22050 Hz with the smallest buffer it is given (20 ms, 441 frames: getMinBufferSize)
        // on a 192 kHz device alone with 20 ms periods, the game filling the buffer again as soon as there is room: the
        // buffer can never hold a period's worth with the filter's reach beside it. The stream starts the filter's
        // reach into its first period, with silence before it, and no period after it is short.
        Stream track(22050, 2, Encoding::F32, 441, "track", 192000);
        std::vector<float> fill(441 * kChannels, 0.25f);
        track.write(fill.data(), 441);
        track.play();
        std::vector<float> first(3840 * kChannels, 0.0f);
        track.mix_into(first.data(), 3840);
        std::size_t silent = 0;
        while (silent < 3840 && first[silent * kChannels] == 0.0f) ++silent;
        bool ends_in_sound = std::abs(first[3839 * kChannels] - 0.25f) < 1e-3f;
        bool gapless = track.underruns() == 0;
        for (int p = 0; p < 50; ++p) {
            // What the mix took, written again (the game's write waits for room, then fills it).
            const std::size_t room = 441 - static_cast<std::size_t>(track.written() - track.played());
            track.write(fill.data(), room);
            std::vector<float> next(3840 * kChannels, 0.0f);
            track.mix_into(next.data(), 3840);
            for (std::size_t k = 0; k < 3840; ++k) gapless = gapless && std::abs(next[k * kChannels] - 0.25f) < 1e-3f;
        }
        std::snprintf(what, sizeof what,
                      "a 22050 Hz track with a 441-frame buffer into 20 ms periods at 192 kHz: %zu frames of silence first (want 300 to 330), "
                      "%llu underruns in 51 periods, every frame after the start sound",
                      silent, static_cast<unsigned long long>(track.underruns()));
        check(silent >= 300 && silent <= 330 && ends_in_sound && gapless && track.underruns() == 0, what);
        // A sound shorter than a period, and nothing after it: it waits one period, then plays (short, as it is).
        Stream click(48000, 2, Encoding::F32, 1000, "click", 48000);
        click.write(data.data(), 100);
        click.play();
        click.mix_into(out.data(), 240);
        click.mix_into(out.data(), 240);
        check(click.played() == 100, "a sound shorter than a period still plays, one period later");
        // After a stop the next start waits again.
        click.stop();
        click.write(data.data(), 100);
        click.play();
        click.mix_into(out.data(), 240);
        check(click.played() == 100, "after a stop, the next start waits a period again");
    }

    // The mix: two streams add up, and a sum beyond full scale is held under it.
    {
        // Shut until both streams play, so that they start in the same period.
        auto capture = std::make_unique<Capture>(48000, false);
        Capture* cap = capture.get();
        Mixer mixer(std::move(capture));
        auto a = mixer.open(48000, 2, Encoding::F32, 4800, "a");
        auto b = mixer.open(48000, 2, Encoding::F32, 4800, "b");
        std::vector<float> quarter(2400 * kChannels, 0.25f), loud(2400 * kChannels, 0.9f);
        a->write(quarter.data(), 2400);
        b->write(quarter.data(), 2400);
        b->write(loud.data(), 2400);
        a->write(loud.data(), 2400);
        // The mixer's first period, made before either plays, is in and holds it at the shut output: on a busy machine its thread
        // starts late, and that period would have the one stream that plays already.
        for (int k = 0; k < 400 && cap->taken().empty(); ++k) std::this_thread::sleep_for(std::chrono::milliseconds(5));
        a->play();
        b->play();
        cap->open();
        const std::vector<float> got = all_of(cap, *a, *b, 4800);
        // Somewhere in the first half both quarters, in the second both loud ones.
        std::size_t halves = 0, clipped = 0, over = 0;
        for (std::size_t n = 0; n < got.size(); ++n) {
            if (got[n] == 0.5f) ++halves;
            if (got[n] > 0.998f && got[n] <= 1.0f) ++clipped;
            if (got[n] > 1.0f) ++over;
        }
        std::snprintf(what, sizeof what, "two streams mixed: %zu samples at 0.25 + 0.25, %zu at 0.9 + 0.9 held at full scale (want 4800 each), %zu over it", halves, clipped, over);
        check(halves == 4800 && clipped == 4800 && over == 0, what);
        mixer.close(a);
        mixer.close(b);
    }

    // The null output keeps real time: a second of periods in a second, give or take its 20 ms buffer and a period.
    {
        Mixer mixer(open_null(48000));
        auto s = mixer.open(48000, 2, Encoding::F32, 96000, "timed");
        std::vector<float> data(96000 * kChannels, 0.0f);
        s->write(data.data(), 96000);
        auto t0 = std::chrono::steady_clock::now();
        s->play();
        std::this_thread::sleep_for(std::chrono::milliseconds(1000));
        double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
        double mixed_s = static_cast<double>(s->played()) / 48000;
        std::snprintf(what, sizeof what, "the null output: %.3f s of sound in %.3f s (want the same, give or take 40 ms)", mixed_s, seconds);
        check(std::abs(mixed_s - seconds) < 0.04, what);
        mixer.close(s);
    }

    // The sound panel's controls while the mix runs (set_levels): the master at once, the effects' share on Unity's own
    // stream (FMOD) and not on the game's AudioTrack (its OpenAL's music and effects are shared out inside it).
    {
        auto capture = std::make_unique<Capture>(48000, false);
        Capture* cap = capture.get();
        Mixer mixer(std::move(capture));
        auto fmod = mixer.open(48000, 2, Encoding::F32, 10800, "FMOD");
        auto track = mixer.open(48000, 2, Encoding::F32, 10800, "AudioTrack 1");
        std::vector<float> half(4800 * kChannels, 0.5f), none(4800 * kChannels, 0.0f);
        // 25 ms of silence while the master goes to its new place (20 ms at the most), then Unity's stream at 0.5 for 4800
        // frames, then the game's track at 0.5 for 4800.
        fmod->write(none.data(), 1200);
        track->write(none.data(), 1200);
        fmod->write(half.data(), 4800);
        fmod->write(none.data(), 4800);
        track->write(none.data(), 4800);
        track->write(half.data(), 4800);
        Levels l;
        l.master = 50;
        l.effects = 50;
        l.music = 0;
        mixer.set_levels(l);
        // The mixer held at the shut output first, as above: both streams then start in one period.
        for (int k = 0; k < 400 && cap->taken().empty(); ++k) std::this_thread::sleep_for(std::chrono::milliseconds(5));
        fmod->play();
        track->play();
        cap->open();
        const std::vector<float> got = all_of(cap, *fmod, *track, 10800);
        // Master 50 % is 0.25 of amplitude; effects 50 % another 0.25 on Unity's stream: 0.5 x 0.25 x 0.25; the track
        // 0.5 x 0.25 (its music share is OpenAL's own, not the mixer's).
        std::size_t unity = 0, game = 0;
        for (const float v : got) {
            if (std::fabs(v - 0.5f * 0.25f * 0.25f) < 1e-6f) ++unity;
            if (std::fabs(v - 0.5f * 0.25f) < 1e-6f) ++game;
        }
        std::snprintf(what, sizeof what, "master 50 %% and effects 50 %% at run time: %zu samples of Unity's stream at 1/32, %zu of the game's track at 1/8 (want 9600 each)",
                      unity, game);
        check(unity == 9600 && game == 9600, what);
        mixer.close(fmod);
        mixer.close(track);
    }

    // No step in the sound where a control moves: the master from full to 30 % and back, Unity's own share, the equaliser
    // from flat to treble and back, while a tone plays. A step of the sound is what a click is: the most the tone itself
    // goes between two frames is 2 pi f / rate of its height, so anything well over that came from the control.
    {
        auto capture = std::make_unique<Capture>(48000, false);
        Capture* cap = capture.get();
        Mixer mixer(std::move(capture));
        auto fmod = mixer.open(48000, 2, Encoding::F32, 96000, "FMOD");
        const std::vector<float> hum = tone(100, 48000, 2.0, 0.8);
        fmod->write(hum.data(), 96000);
        fmod->play();
        cap->open();
        Levels l;
        const auto settle = [&](std::uint64_t frames) {
            for (int k = 0; k < 2000 && fmod->played() < frames; ++k) std::this_thread::sleep_for(std::chrono::milliseconds(1));
        };
        // One control after another, each some 20 periods after the last, at whatever place of the tone it falls.
        std::uint64_t at = 4800;
        for (const int move : {0, 1, 2, 3, 4, 5}) {
            settle(at);
            if (move == 0) l.master = 30;
            if (move == 1) l.master = 100;
            if (move == 2) l.effects = 40;
            if (move == 3) l.eq = EqPreset::kTreble;
            if (move == 4) l.eq = EqPreset::kBass;
            if (move == 5) l.eq = EqPreset::kFlat;
            mixer.set_levels(l);
            at += 4800;
        }
        settle(48000);
        const std::vector<float> got = cap->taken();
        double most = 0;
        std::size_t n = 2, began = 0;
        while (began < got.size() && got[began] == 0.0f) began += 2;
        for (n = began + 2; n + 2 < got.size() && n < began + 2 * 40000; n += 2) most = std::max(most, static_cast<double>(std::fabs(got[n] - got[n - 2])));
        // The tone's own steepest, and an equaliser's 6 dB on it.
        const double own = 0.8 * 2 * kPi * 100 / 48000;
        std::snprintf(what, sizeof what, "six moves of the controls over a tone: the most between two frames %.4f (the tone's own is %.4f, want 2.5 times that at most)", most, own);
        check(n > began + 2 * 30000 && most < own * 2.5, what);
        mixer.close(fmod);
    }

    // What holds a sum under full scale (sound_mix.h, Limiter): nothing done to what is within it; a sum half as much again
    // comes out within it as the same tone, where cutting its tops off would leave a buzz 20 dB under it.
    {
        Limiter quiet(48000);
        std::vector<float> full = tone(1000, 48000, 0.1, 0.999);
        const std::vector<float> was = full;
        std::size_t over = 0;
        for (std::size_t at = 0; at + 240 * kChannels <= full.size(); at += 240 * kChannels) over += quiet.run(full.data() + at, 240);
        check(full == was && over == 0, "a mix within full scale passes the limiter as it is, bit for bit");
        Limiter held(48000);
        std::vector<float> loud = tone(1000, 48000, 1.0, 1.5), cut = loud;
        for (std::size_t at = 0; at + 240 * kChannels <= loud.size(); at += 240 * kChannels) over += held.run(loud.data() + at, 240);
        for (float& v : cut) v = std::clamp(v, -1.0f, 1.0f);
        float most = 0;
        for (const float v : loud) most = std::max(most, std::fabs(v));
        // The second half: the tone that fits it best against the rest (a tone's own frequency, so a plain projection).
        const auto rest = [](const std::vector<float>& v) {
            double a = 0, b = 0, power = 0;
            const std::size_t from = 24000, to = 48000;
            for (std::size_t n = from; n < to; ++n) {
                a += v[n * 2] * std::sin(2 * kPi * 1000 * static_cast<double>(n) / 48000);
                b += v[n * 2] * std::cos(2 * kPi * 1000 * static_cast<double>(n) / 48000);
                power += static_cast<double>(v[n * 2]) * v[n * 2];
            }
            const double own = 2 * (a * a + b * b) / static_cast<double>(to - from);
            return 10 * std::log10(std::max(power - own, 1e-30) / own);
        };
        std::snprintf(what, sizeof what, "a tone 3.5 dB over full scale: held at %.4f with %.1f dB of distortion (want 1 at most, -35 dB; cut off it is %.1f dB)",
                      static_cast<double>(most), rest(loud), rest(cut));
        check(over > 0 && most <= 1.0f && rest(loud) < -35, what);
        std::snprintf(what, sizeof what, "and the gain it was held with: %.2f (want 0.67)", static_cast<double>(held.take_least()));
        check(held.take_least() == 1.0f, what);
    }

    // The moment a hit counts best (hit_moment.h): moved once for each song, however often it is looked at, whatever the
    // options say, and again when the game sets it for the next song on the same object or for another.
    {
        using player::sooner_ms;
        player::HitMoment m;
        const int low = sooner_ms("shared-low", 0);
        int offset = -100;
        for (int i = 0; i < 100; ++i) offset = m.moved(0x1000, offset, low);
        check(offset == -100 + low, "a song's judged time is moved once, not once an update");
        // RESTART: the game sets its own again, on the same object.
        offset = -100;
        for (int i = 0; i < 100; ++i) offset = m.moved(0x1000, offset, low);
        check(offset == -100 + low, "and again when the game sets it again for a restart");
        // Another song, with the options changed to 40 ms less.
        offset = -60;
        for (int i = 0; i < 100; ++i) offset = m.moved(0x2000, offset, low);
        check(offset == -60 + low, "what the person set in the game's options is kept, moved by as much");
        // The device lost and had in another way in the middle of a song: the moment stays what the person plays to.
        for (int i = 0; i < 100; ++i) offset = m.moved(0x2000, offset, sooner_ms("shared", 1));
        check(offset == -60 + low, "a song goes on with the moment it began with when the output is had in another way");
        // The next song's score player where the last one was, with an offset that is by chance the one left there: moved, as any.
        offset = -100 + low;
        m.moved(0x3000, -100, low);
        m.forget();
        for (int i = 0; i < 100; ++i) offset = m.moved(0x3000, offset, low);
        check(offset == -100 + 2 * low, "a new score player in the last one's place is not taken for it");
        // No device: nothing came sooner.
        check(sooner_ms("none", 0) == 0 && sooner_ms("none", 1) == 0 && sooner_ms("none", 2) == 0, "without a device the moment stays the game's");
        // Each way of having the device has its own: one number for all would put a calibration off in some of them. A low
        // buffer on a device without a shorter period is had as the normal one is.
        check(sooner_ms("shared", 0) == sooner_ms("shared", 1) && sooner_ms("shared", 1) != low &&
                  sooner_ms("shared", 2) != sooner_ms("shared", 1) && sooner_ms("exclusive", 0) < sooner_ms("exclusive", 1) &&
                  sooner_ms("exclusive", 1) < sooner_ms("exclusive", 2) && sooner_ms("exclusive", 9) == sooner_ms("exclusive", 2),
              "the moment moves by what the sound gained in the way the device is had");
    }

    // A song's music held to its clock (music_follow.h): a game of 60 frames a second, whose music goes on 220 frames at a
    // time, over a card that is slow, a moment without sound, a pause and the game putting the music elsewhere; what it asks
    // for goes to the music as the mixer gives it, a hundred-thousandth a period at the most.
    {
        struct Song {
            player::MusicFollow follow;
            double clock = 0, music = 0, hurry = 0, most_speed = 0, late = 0;
            // `seconds` of it with a card `card` faster than the computer's clock; how far apart the two really are at the end.
            double go(double seconds, double card) {
                double next = 0;
                for (double t = 0; t < seconds; t += 0.005) {
                    const double want = follow.speed();
                    hurry += std::clamp(want - hurry, -1e-5, 1e-5);
                    music += 5 * (1 + card) * (1 + hurry);
                    clock += 5;
                    most_speed = std::max(most_speed, std::fabs(hurry));
                    if (t < next) continue;
                    next += 1.0 / 60;
                    // The music's place as OpenAL says it, whole blocks; the clock in whole milliseconds.
                    follow.look(10 + clock / 1000, std::floor(clock), std::floor(music / 4.9887) * 4.9887 + 2.5, late);
                }
                return music - clock;
            }
        };
        Song slow;
        const double held = slow.go(180, -200e-6);
        std::snprintf(what, sizeof what, "three minutes of a song on a card 200 ppm slow: the music %.1f ms from its clock (want 2 at most; left alone 36)", held);
        check(std::fabs(held) < 2, what);
        // A gap of 30 ms in the music.
        slow.music -= 30;
        const double soon = slow.go(5, -200e-6), later = slow.go(25, -200e-6);
        std::snprintf(what, sizeof what, "30 ms without sound: the music %.1f ms behind after 5 s, %.1f after 30 (want 2 at most), %.4f faster at the most (5 cents: 0.0029)",
                      -soon, -later, slow.most_speed);
        check(std::fabs(later) < 2 && -soon < 26 && slow.most_speed <= 0.003, what);
        // The game put the music elsewhere at once (it was 150 ms off): nothing more to take away than there is.
        slow.music -= 150;
        slow.go(0.2, 0);
        slow.music += 150;
        const double put = slow.go(20, 0);
        std::snprintf(what, sizeof what, "put right by the game after 150 ms: the music %.1f ms from its clock 20 s later (want 2 at most)", put);
        check(std::fabs(put) < 2, what);
        // The output's own delay 28 ms longer from now on: the music goes ahead by it, and is heard with its notes again.
        slow.late = 28;
        const double ahead = slow.go(25, 0);
        std::snprintf(what, sizeof what, "an output 28 ms later than it was: the music heard %.1f ms from its clock 25 s later (want 2 at most)", ahead - slow.late);
        check(std::fabs(ahead - slow.late) < 2, what);
        // The resampler goes by what it is told: a minute at 44.1 kHz a ten-thousandth faster is 288 frames less of 48 kHz.
        const auto frames = [](double hurry) {
            Resampler r(44100, 48000);
            r.hurry(hurry);
            std::size_t left = 44100 * 60, made = 0;
            std::vector<float> period(480 * kChannels);
            for (;;) {
                const std::size_t n = r.run(period.data(), 480, [&](float* dst, std::size_t most) {
                    const std::size_t k = std::min(most, left);
                    std::fill(dst, dst + k * kChannels, 0.25f);
                    left -= k;
                    return k;
                });
                made += n;
                if (n < 480) return made;
            }
        };
        const std::size_t plain = frames(0), fast = frames(100e-6);
        std::snprintf(what, sizeof what, "a minute at 44.1 kHz made %zu frames at 48 kHz, and %zu a ten-thousandth faster (want 288 less)", plain, fast);
        check(plain - fast >= 286 && plain - fast <= 290, what);
    }
    // At the output's own rate too (a device Windows mixes at 44,100 Hz, the game's rate): the very samples until a sound is to go
    // by faster, then the tone that much higher and clean, and no step from the one into the other or back.
    {
        const int rate = 44100;
        char what[400];
        // `frames` of `in` made from `at` on, a period of 5 ms at a time.
        const auto go_on = [](Resampler& r, const std::vector<float>& in, std::size_t& at, std::size_t frames, std::vector<float>& out) {
            std::vector<float> period(220 * kChannels);
            for (std::size_t done = 0; done < frames; done += 220) {
                const std::size_t n = r.run(period.data(), 220, [&](float* dst, std::size_t most) {
                    const std::size_t k = std::min(most, in.size() / kChannels - at);
                    std::memcpy(dst, in.data() + at * kChannels, k * kChannels * sizeof(float));
                    at += k;
                    return k;
                });
                out.insert(out.end(), period.begin(), period.begin() + static_cast<std::ptrdiff_t>(n * kChannels));
            }
        };
        for (const double freq : {1000.0, 15000.0, 19000.0}) {
            Resampler r(rate, rate);
            r.hurry(0.003);
            std::size_t at = 0;
            std::vector<float> out;
            go_on(r, tone(freq, rate, 2.0, 0.5), at, static_cast<std::size_t>(rate), out);
            const double clean = snr_db(out, freq * 1.003, rate, 0.5);
            std::snprintf(what, sizeof what, "44100 Hz into 44100 Hz 3 thousandths faster, a %.0f Hz tone: %.1f dB above the rest (want 80)", freq, clean);
            check(clean >= 80, what);
        }
        Resampler r(rate, rate);
        const double freq = 441;
        const std::vector<float> in = tone(freq, rate, 6.0, 0.5);
        std::size_t at = 0;
        std::vector<float> out;
        go_on(r, in, at, 22000, out);
        const bool same = std::equal(out.begin(), out.end(), in.begin());
        r.hurry(0.003);
        go_on(r, in, at, 44000, out);
        const std::size_t faster = at;
        r.hurry(0);
        go_on(r, in, at, 44000, out);
        // Each sample of a tone follows from the two before it; one that does not is a step.
        double most = 0;
        for (std::size_t i = 2; i < out.size() / kChannels; ++i)
            most = std::max(most, std::fabs(static_cast<double>(out[i * 2]) - 2 * std::cos(2 * kPi * freq / rate) * static_cast<double>(out[(i - 1) * 2]) + static_cast<double>(out[(i - 2) * 2])));
        std::snprintf(what, sizeof what, "44100 Hz into 44100 Hz: the very samples, then %zu of them in the time of 44000 at 3 thousandths faster (want 44132 and the filter's reach), the "
                      "furthest a sample was from what the two before it say %.6f (want under 0.0003; a step of a thousandth is 0.0005)", faster - 22000, most);
        check(same && faster - 22000 >= 44130 && faster - 22000 <= 44170 && most < 0.0003, what);
    }

    // The sound's time without a device (mixer.h, KeptTime): periods of 7 ms slept through by a timer that ends only every
    // 15.6 ms take as long as they play, not a tick each; after a second away nothing is caught up with.
    {
        using Clock = player::audio::KeptTime::Clock;
        player::audio::KeptTime kept;
        const Clock::time_point began{std::chrono::seconds(1000)};
        const std::chrono::nanoseconds tick(15625000), period(7000000);
        Clock::time_point now = began;
        for (int i = 0; i < 1000; ++i) {
            const Clock::time_point until = kept.until(now, period);
            // Not over yet: asleep to the timer's next tick after it.
            if (until > now) now = began + tick * ((until - began + tick - std::chrono::nanoseconds(1)) / tick);
        }
        const double took = std::chrono::duration<double>(now - began).count();
        char what[160];
        std::snprintf(what, sizeof what, "without a device 7 s of sound go by in 7 s on a slow timer: %.3f s", took);
        check(std::fabs(took - 7.0) < 0.02, what);
        now += std::chrono::seconds(1);
        check(kept.until(now, period) == now + period, "and a second away is not made up by going faster");
    }

    // A wait for another thread's word that ends when it is to (mixer.h, Bell): 3 ms are not the 16 of Windows' timer, and a word in
    // between ends it at once. On a thread as the mixer's is, one for sound: another may wait for its turn behind busy programs.
    std::thread([&] {
        hurry_this_thread();
        Bell bell;
        std::vector<double> over;
        for (int i = 0; i < 21; ++i) {
            const auto until = std::chrono::steady_clock::now() + std::chrono::milliseconds(3);
            bell.wait(until);
            over.push_back(std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - until).count());
        }
        std::nth_element(over.begin(), over.begin() + 10, over.end());
        const auto began = std::chrono::steady_clock::now();
        std::thread other([&bell] {
            std::this_thread::sleep_for(std::chrono::milliseconds(20));
            bell.ring();
        });
        bell.wait(began + std::chrono::seconds(5));
        const double rung = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - began).count();
        other.join();
        char what[240];
        std::snprintf(what, sizeof what, "a wait of 3 ms ends %.2f ms after its time in the middle (want under 1.5), and one of 5 s at the word 20 ms later (%.0f ms)", over[10], rung);
        check(over[10] >= -0.05 && over[10] < 1.5 && rung < 1000, what);
    }).join();

    // Whether a device was left without sound (mixer.h, Supply), from when it is seen to take its periods and from what it holds.
    {
        using At = Supply::Clock::time_point;
        const auto ms = [](double v) { return std::chrono::duration_cast<Supply::Clock::duration>(std::chrono::duration<double, std::milli>(v)); };
        const At begun{std::chrono::seconds(1000)};
        // Three minutes of a device had alone in buffers of `length`, its clock 200 ppm off the computer's, a thread that is told of
        // each taking up to 0.8 of a buffer late, and from time to time not woken for `away` buffers: the gaps counted, and those there are.
        // It comes for its first one when it is ready, more than four buffers after it was told to begin, which is none.
        const auto play = [&](double length, double ppm, int away, int& there) {
            Supply s;
            std::mt19937 random(7);
            const double period = length * (1 + ppm * 1e-6);
            s.begin(begun, length);
            s.holds(begun, length);
            int counted = 0;
            there = 0;
            // The buffers the device has come for: one at `at`, and the one for the next must be in by then.
            for (double at = 4.4 * length; at < 180000;) {
                const bool late = away && random() % 1000 == 0;
                const double told = at + length * (late ? away + 0.3 : 0.8 * static_cast<double>(random() % 1000) / 1000 * (random() % 20 == 0 ? 1 : 0.05));
                s.taken(begun + ms(told));
                if (s.ran_dry(begun + ms(told))) ++counted;
                // Told later than the taking after this one: that one found nothing.
                if (told > at + period) ++there;
                s.holds(begun + ms(told), length);
                while (at <= told) at += period;
            }
            return counted;
        };
        char what[240];
        for (const double length : {3.0, 10.0, 20.0}) {
            int none = 0, some = 0;
            const int slow = play(length, 200, 0, none), fast = play(length, -200, 0, none), gone = play(length, 200, 3, some);
            std::snprintf(what, sizeof what, "three minutes of buffers of %.0f ms: %d gaps counted on a slow clock and %d on a fast one (want 0), %d where the mixer was away %d times", length, slow,
                          fast, gone, some);
            check(slow == 0 && fast == 0 && some > 0 && gone == some, what);
        }
        // Shared: 20 ms in hand, periods of 10. Both are found; the third comes too late for what is written after it.
        Supply s;
        s.begin(begun, 10);
        s.taken(begun + ms(10));
        s.holds(begun + ms(10.2), 20);
        const bool before = s.ran_dry(begun + ms(39)), after = s.ran_dry(begun + ms(41)), again = s.ran_dry(begun + ms(45));
        check(!before && after && !again, "20 ms in hand last for two periods of 10: a gap from the third on, counted once");
    }

    // An output whose delay has grown, for a moment the computer was too busy in (mixer.h, Delay): opened anew in a silence
    // of the game's, never under a sound, and once.
    {
        Delay d;
        const auto seconds = [&d](int n, double ms) {
            for (int i = 0; i < n * 200; ++i) d.add(ms + (i & 1 ? 2.5 : -2.5), 0.005);
        };
        seconds(20, 37);
        const double before = d.grown_ms();
        seconds(1, 52);
        seconds(1, 62);
        const double after = d.grown_ms();
        seconds(3, 37);
        std::snprintf(what, sizeof what, "an output's delay of 37 ms that is 62 ms for seconds has grown by %.1f ms (want 25), and not before it (%.1f) or once it is 37 ms again (%.1f)",
                      after, before, d.grown_ms());
        check(before == 0 && std::fabs(after - 25) < 0.5 && d.grown_ms() == 0, what);
        struct Late : Output {
            std::unique_ptr<Output> paced = open_null(48000);
            std::atomic<bool> late{false};
            std::atomic<int> opened{0}, under_sound{0};
            // The frames since the last with something in it.
            std::size_t quiet = 0;
            const char* name() const override { return "late"; }
            int rate() const override { return 48000; }
            double buffer_ms() const override { return paced->buffer_ms(); }
            double wait_room(std::size_t frames) override { return paced->wait_room(frames); }
            double late_ms() const override { return late.load() ? 25 : 0; }
            void open_again() override {
                if (quiet < 48000 / 5) ++under_sound;
                ++opened;
                late = false;
            }
            bool write(const float* data, std::size_t frames) override {
                for (std::size_t i = 0; i < frames; ++i) quiet = data[i * 2] != 0 || data[i * 2 + 1] != 0 ? 0 : quiet + 1;
                return paced->write(data, frames);
            }
        };
        auto output = std::make_unique<Late>();
        Late* late = output.get();
        Mixer mixer(std::move(output));
        auto s = mixer.open(48000, 2, Encoding::F32, 48000, "AudioTrack 1");
        const std::vector<float> sound = tone(500, 48000, 1.0, 0.1);
        s->write(sound.data(), 48000);
        s->play();
        late->late = true;
        std::this_thread::sleep_for(std::chrono::milliseconds(700));
        const int during = late->opened.load();
        // The sound is over, and a song's music goes on with a silence in it.
        for (int i = 0; i < 100; ++i) {
            song_plays();
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }
        const int in_song = late->opened.load() - during;
        const double told = output_late_ms();
        std::this_thread::sleep_for(std::chrono::milliseconds(1500));
        std::snprintf(what, sizeof what, "an output that is late: opened again %d times under a sound (want 0), %d in a song's silence (want 0), %d after the song (want 1)",
                      during + late->under_sound.load(), in_song, late->opened.load() - during - in_song);
        check(during == 0 && in_song == 0 && late->under_sound == 0 && late->opened == 1, what);
        check(told == 25 && output_late_ms() == 0, "and the mixer says how late it is until then");
        mixer.close(s);
    }

    // A game's thread as its OpenAL's is: it mixes a block, writes it (waiting while the buffer, one block long, is full),
    // and mixes the next, into an output with a sound card's 20 ms. Each sample is the moment its block was mixed, so what
    // comes out says how long a sound that the game starts waits before it is in the mix.
    {
        struct Clocked : Output {
            std::chrono::steady_clock::time_point t0 = std::chrono::steady_clock::now();
            std::unique_ptr<Output> paced = open_null(48000);
            std::mutex lock;
            std::vector<double> ages;
            double now() const { return std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count(); }
            const char* name() const override { return "clocked"; }
            int rate() const override { return 48000; }
            double buffer_ms() const override { return paced->buffer_ms(); }
            double wait_room(std::size_t frames) override { return paced->wait_room(frames); }
            bool write(const float* data, std::size_t frames) override {
                {
                    std::lock_guard<std::mutex> l(lock);
                    // A period's first and last frame: their age in milliseconds (the moments are kept as parts of 100 s).
                    for (const std::size_t f : {std::size_t{0}, frames - 1}) {
                        if (data[f * 2] > 0) ages.push_back(1000 * (now() - 100.0 * static_cast<double>(data[f * 2])));
                    }
                }
                return paced->write(data, frames);
            }
        };
        // Blocks of 5 ms, as the player asks of the game's OpenAL; each made 1 ms late; and the 20 ms it once asked.
        struct Run {
            std::size_t block;
            int late_us;
        };
        double middle[3] = {};
        int which = 0;
        for (const Run& run : {Run{240, 0}, Run{240, 1000}, Run{960, 0}}) {
            auto clocked = std::make_unique<Clocked>();
            Clocked* c = clocked.get();
            Mixer mixer(std::move(clocked));
            auto s = mixer.open(48000, 2, Encoding::F32, run.block, "AudioTrack 1");
            std::atomic<bool> going{true};
            std::thread game([&] {
                std::vector<float> block(run.block * kChannels);
                // A millisecond is one here: a sleep of it is up to 16 on Windows, longer than three of the blocks.
                Bell late;
                s->play();
                while (going.load()) {
                    if (run.late_us) late.wait(std::chrono::steady_clock::now() + std::chrono::microseconds(run.late_us));
                    std::fill(block.begin(), block.end(), static_cast<float>(c->now() / 100.0));
                    s->write(block.data(), run.block);
                }
            });
            std::this_thread::sleep_for(std::chrono::milliseconds(1500));
            const std::uint64_t gaps = s->underruns(), periods = 1500 / Mixer::kPeriodMs;
            going = false;
            mixer.close(s);
            game.join();
            std::lock_guard<std::mutex> l(c->lock);
            std::sort(c->ages.begin(), c->ages.end());
            middle[which] = c->ages.empty() ? 1000 : c->ages[c->ages.size() / 2];
            std::snprintf(what, sizeof what, "blocks of %zu frames%s: in the mix %.1f ms after they were made in the middle, %llu of %llu periods short, %llu waited for (%.1f ms the longest)",
                          run.block, run.late_us ? ", each a millisecond late" : "", middle[which], static_cast<unsigned long long>(gaps),
                          static_cast<unsigned long long>(periods), static_cast<unsigned long long>(s->waits()), s->longest_wait_ms());
            // A busy machine may hold a thread up for longer than a sound card's buffer: a period in a hundred.
            check(gaps <= periods / 100 && !c->ages.empty(), what);
            ++which;
        }
        std::snprintf(what, sizeof what, "blocks of 5 ms wait %.1f ms, blocks of 20 ms %.1f ms (want 12 ms less at least)", middle[0], middle[2]);
        check(middle[0] + 12 < middle[2], what);
    }

    // A stream whose game stopped writing without stopping it: waited for once, and the other streams' sound goes on in
    // time; a stop while the mixer waits for a stream lets it go at once, and the next start is a start.
    {
        Mixer mixer(open_null(48000));
        auto dead = mixer.open(48000, 2, Encoding::F32, 240, "dead"), live = mixer.open(48000, 2, Encoding::F32, 96000, "live");
        const std::vector<float> data(96000 * kChannels, 0.1f);
        dead->write(data.data(), 240);
        live->write(data.data(), 96000);
        dead->play();
        live->play();
        const auto t0 = std::chrono::steady_clock::now();
        std::this_thread::sleep_for(std::chrono::milliseconds(600));
        const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count(), played = static_cast<double>(live->played()) / 48000;
        std::snprintf(what, sizeof what, "a stream left alone by its game: waited for %llu times (want 1 or 2), and the other played %.3f s in %.3f s",
                      static_cast<unsigned long long>(dead->waits()), played, seconds);
        check(dead->waits() >= 1 && dead->waits() <= 2 && std::abs(played - seconds) < 0.05, what);
        // Written to and stopped over and over while it is mixed, as a game that seeks does.
        std::uint64_t before = dead->played();
        for (int i = 0; i < 200; ++i) {
            dead->write(data.data(), 200);
            dead->stop();
            dead->play();
            if (i % 10 == 0) std::this_thread::sleep_for(std::chrono::milliseconds(3));
        }
        dead->write(data.data(), 240);
        for (int k = 0; k < 200 && dead->played() < before + 240; ++k) std::this_thread::sleep_for(std::chrono::milliseconds(2));
        check(dead->played() >= before + 240, "stopped and started again 200 times while it plays: the last start plays");
        mixer.close(dead);
        mixer.close(live);
    }

    // The equaliser (sound_mix.h): flat passes the mix as it is; each preset lifts its band against the others by its
    // dB; a raised band takes its headroom first, so a full scale tone there never clips; custom bands as chosen.
    {
        const int rate = 48000;
        auto through = [&](EqBands bands, double freq, double amplitude) {
            Equalizer eq;
            eq.set(rate, bands);
            std::vector<float> v = tone(freq, rate, 1.0, amplitude);
            eq.run(v.data(), v.size() / kChannels);
            // The last half second, settled: its level against the tone's in.
            std::vector<float> tail(v.begin() + static_cast<std::ptrdiff_t>(v.size() / 2), v.end());
            float most = 0;
            for (const float x : tail) most = std::max(most, std::fabs(x));
            return std::make_pair(level_db(tail, amplitude), most);
        };
        const auto flat = through({0, 0, 0}, 1000, 0.5);
        check(std::fabs(flat.first) < 0.01, "flat leaves a 1 kHz tone as it is");
        Equalizer eq;
        eq.set(rate, {0, 0, 0});
        check(eq.flat(), "flat is no filter at all");
        const auto bass_low = through(preset_bands(EqPreset::kBass, {}), 50, 0.5), bass_high = through(preset_bands(EqPreset::kBass, {}), 10000, 0.5);
        std::snprintf(what, sizeof what, "bass: 50 Hz %.2f dB against 10 kHz %.2f dB (want 6 dB more, within 0.7)", bass_low.first, bass_high.first);
        check(std::fabs((bass_low.first - bass_high.first) - 6) < 0.7, what);
        const auto treble_low = through(preset_bands(EqPreset::kTreble, {}), 50, 0.5), treble_high = through(preset_bands(EqPreset::kTreble, {}), 14000, 0.5);
        std::snprintf(what, sizeof what, "treble: 14 kHz %.2f dB against 50 Hz %.2f dB (want 6 dB more, within 0.7)", treble_high.first, treble_low.first);
        check(std::fabs((treble_high.first - treble_low.first) - 6) < 0.7, what);
        const auto vocal_mid = through(preset_bands(EqPreset::kVocal, {}), 1000, 0.5), vocal_low = through(preset_bands(EqPreset::kVocal, {}), 50, 0.5);
        std::snprintf(what, sizeof what, "vocal: 1 kHz %.2f dB against 50 Hz %.2f dB (want 6 dB more, within 0.7)", vocal_mid.first, vocal_low.first);
        check(std::fabs((vocal_mid.first - vocal_low.first) - 6) < 0.7, what);
        // Full scale at the raised band: its headroom keeps it within full scale.
        const auto loud = through({12, 0, 0}, 50, 1.0);
        std::snprintf(what, sizeof what, "+12 dB at the low end with a full scale 50 Hz tone: peak %.3f (want 1.05 at most)", static_cast<double>(loud.second));
        check(loud.second <= 1.05f, what);
        const auto cut = through({0, -12, 0}, 1000, 0.5);
        std::snprintf(what, sizeof what, "custom -12 dB in the middle: a 1 kHz tone %.2f dB (want -12, within 1)", cut.first);
        check(std::fabs(cut.first + 12) < 1.0, what);
        // What it costs: a 5 ms period of 48 kHz stereo, a thousand times.
        Equalizer timed;
        timed.set(rate, {6, -3, 4});
        std::vector<float> period = tone(440, rate, 0.005, 0.5);
        // Each period's output summed, so that none of the work can be left out.
        volatile float sink = 0;
        const auto t0 = std::chrono::steady_clock::now();
        for (int i = 0; i < 1000; ++i) {
            timed.run(period.data(), period.size() / kChannels);
            sink = sink + period[static_cast<std::size_t>(i) % period.size()];
        }
        const double us = std::chrono::duration<double, std::micro>(std::chrono::steady_clock::now() - t0).count() / 1000;
        std::snprintf(what, sizeof what, "the equaliser costs %.2f us for a 5 ms period (want under 100 us: 2 %% of the period)", us);
        check(us < 100 && std::isfinite(static_cast<float>(sink)), what);
    }

    // The last game's sound result (Mixer::result, write_result): how the device was had, its period and buffer, the
    // latency its clock measured, the gaps of the device and of the game's own streams; written beside the settings as
    // the PC client reads it, by a temporary file then a rename.
    {
        Mixer mixer(std::make_unique<Measured>());
        auto track = mixer.open(48000, 2, Encoding::F32, 960, "AudioTrack 1");
        std::vector<float> some(960 * kChannels, 0.1f);
        track->write(some.data(), 960);
        track->play();
        // The track's 20 ms play out and nothing more comes: the game's stream falls behind once it was fed.
        for (int k = 0; k < 100 && track->underruns() == 0; ++k) std::this_thread::sleep_for(std::chrono::milliseconds(5));
        const std::string text = mixer.result();
        std::snprintf(what, sizeof what, "the result says shared, a 10 ms period, 22 ms buffered, at 48000 Hz (%s %s %s %s)", value_of(text, "mode").c_str(),
                      value_of(text, "period_ms").c_str(), value_of(text, "buffer_ms").c_str(), value_of(text, "rate").c_str());
        check(value_of(text, "mode") == "shared" && value_of(text, "period_ms") == "10.00" && value_of(text, "buffer_ms") == "22.0" &&
                  value_of(text, "rate") == "48000" && value_of(text, "output") == "WASAPI",
              what);
        std::snprintf(what, sizeof what, "the result's latency: the mean of 17, 18 and 22 ms is 19.0, from 17.0 to 22.0, 3 measures (%s, %s to %s, %s)",
                      value_of(text, "latency_ms").c_str(), value_of(text, "latency_min_ms").c_str(), value_of(text, "latency_max_ms").c_str(),
                      value_of(text, "latency_measures").c_str());
        check(value_of(text, "latency_ms") == "19.0" && value_of(text, "latency_min_ms") == "17.0" && value_of(text, "latency_max_ms") == "22.0" &&
                  value_of(text, "latency_measures") == "3",
              what);
        std::snprintf(what, sizeof what, "the result's gaps: the device's %s, the game's own stream's %s (want 0 and 1 or more)", value_of(text, "gaps").c_str(),
                      value_of(text, "game_gaps").c_str());
        check(value_of(text, "gaps") == "0" && std::atoi(value_of(text, "game_gaps").c_str()) >= 1, what);
        check(value_of(text, "asked") == "shared normal" && value_of(text, "time").size() == 19, "the result says what the settings asked and when");
        // Beside the settings, by its own name, read back as written; no temporary file left.
        const std::string path = std::string("audiotest-") + kResultFile;
        std::remove(path.c_str());
        set_result_path(path);
        mixer.write_result();
        std::string back;
        if (std::FILE* f = std::fopen(path.c_str(), "rb")) {
            char buf[2048];
            const std::size_t n = std::fread(buf, 1, sizeof buf, f);
            back.assign(buf, n);
            std::fclose(f);
        }
        std::FILE* temp = std::fopen((path + ".player.tmp").c_str(), "rb");
        check(value_of(back, "mode") == "shared" && value_of(back, "latency_ms") == "19.0" && !temp, "the result's file reads back as written, no temporary file left");
        if (temp) std::fclose(temp);
        set_result_path("");
        std::remove(path.c_str());
        mixer.close(track);
    }

    // The game's OpenAL context (openal_rate.h): on its AudioTrack device, the one the player has, a phone's rate where the
    // game asks for none, in place of one it asks for, the rest of its attributes kept; on OpenSL ES as the game asked.
    {
        const std::vector<std::uint32_t> none = context_attributes("Android Legacy", {});
        check(none == std::vector<std::uint32_t>{kAlcFrequency, 44100}, "the game's AudioTrack OpenAL context with no attributes: 44100 Hz, a phone's rate");
        const std::vector<std::uint32_t> asked = context_attributes("Android Legacy", {0x1010, 32, kAlcFrequency, 22050, 0x1011, 4});
        check(asked == std::vector<std::uint32_t>{0x1010, 32, kAlcFrequency, 44100, 0x1011, 4}, "22050 Hz asked for: 44100 Hz in its place, the rest kept");
        const std::vector<std::uint32_t> others = context_attributes("Android Legacy", {0x1010, 32});
        check(others == std::vector<std::uint32_t>{0x1010, 32, kAlcFrequency, 44100}, "other attributes kept, the rate after them");
        check(context_attributes("OpenSL", {}).empty() && context_attributes("OpenSL", {kAlcFrequency, 22050}) == std::vector<std::uint32_t>{kAlcFrequency, 22050},
              "OpenSL ES (a phone's, which sets 44100 Hz itself) as the game asked");
        // What that rate keeps: a 15 kHz tone (the octave above 11 kHz a 22,050 Hz mix cannot hold) at 44,100 Hz into a
        // 48 kHz device comes out whole, where at 22,050 Hz it cannot be made at all.
        std::vector<float> top = resample(tone(15000, 44100, 1.0, 0.5), 44100, 48000);
        const double top_snr = snr_db(top, 15000, 48000, 0.5);
        std::snprintf(what, sizeof what, "a 15 kHz tone at 44100 Hz into 48 kHz: %.1f dB above the rest (want 80)", top_snr);
        check(top_snr >= 80, what);
    }

    // A whole sound of the game's at another rate than its OpenAL mixes at, brought to it: an older song's key sounds.
    {
        const auto tone16 = [](double freq, int rate, std::size_t frames, int channels, double amplitude) {
            std::vector<std::int16_t> v(frames * static_cast<std::size_t>(channels));
            for (std::size_t n = 0; n < frames; ++n) {
                for (int c = 0; c < channels; ++c) v[n * static_cast<std::size_t>(channels) + static_cast<std::size_t>(c)] = static_cast<std::int16_t>(std::lrint(32767 * amplitude * std::sin(2 * kPi * freq * static_cast<double>(n) / rate)));
            }
            return v;
        };
        const auto floats = [](const std::vector<std::int16_t>& v, int channels) {
            std::vector<float> f;
            for (std::size_t i = 0; i < v.size(); i += static_cast<std::size_t>(channels)) f.insert(f.end(), {static_cast<float>(v[i]) / 32768.0f, static_cast<float>(v[i + static_cast<std::size_t>(channels) - 1]) / 32768.0f});
            return f;
        };
        const std::vector<std::int16_t> low = at_rate(tone16(8000, 22050, 22050, 1, 0.5).data(), 22050, 1, 22050, 44100);
        const double low_snr = snr_db(floats(low, 1), 8000, 44100, 0.5);
        std::snprintf(what, sizeof what, "a sound at 22050 Hz brought to 44100 Hz: %zu frames of a second (want 44100), an 8 kHz tone in it %.1f dB above the rest (want 80)", low.size(), low_snr);
        check(low.size() == 44100 && low_snr >= 80, what);
        const std::vector<std::int16_t> mid = at_rate(tone16(12000, 32000, 32000, 2, 0.5).data(), 32000, 2, 32000, 44100);
        const double mid_snr = snr_db(floats(mid, 2), 12000, 44100, 0.5);
        std::snprintf(what, sizeof what, "a stereo sound at 32000 Hz brought to 44100 Hz: %zu frames of a second (want 44100), a 12 kHz tone in it %.1f dB above the rest (want 80)", mid.size() / 2, mid_snr);
        check(mid.size() == 44100 * 2 && mid_snr >= 80, what);
        // Full scale both ways, a square: its edges ring over full scale, and stay at it. A sound of one frame is two.
        std::vector<std::int16_t> square(2205);
        for (std::size_t i = 0; i < square.size(); ++i) square[i] = i / 50 % 2 ? 32767 : -32768;
        const std::vector<std::int16_t> loud = at_rate(square.data(), square.size(), 1, 22050, 44100);
        bool turned = false;
        // In the middle of each half a sample on the other side would be one that went round.
        for (std::size_t i = 0; i < loud.size(); ++i) turned = turned || (i % 100 > 10 && i % 100 < 90 && (loud[i] > 0) != (i / 100 % 2 == 1));
        check(!turned && at_rate(square.data(), 1, 1, 22050, 44100).size() == 2, "a sound at full scale brought to another rate stays within it, and one of a single frame is two");
    }

    std::printf("%d checks\n", g_checks);
    if (g_failures == 0) std::printf("ALL CHECKS PASSED\n");
    return g_failures == 0 ? 0 : 1;
}
