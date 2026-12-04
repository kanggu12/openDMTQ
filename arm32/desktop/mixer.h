// The desktop player's sound: every stream the game plays (FMOD's output, each android.media.AudioTrack) goes into one
// mixer, which plays them together on the computer's sound output at its rate, as a phone's audio server mixes its
// apps. Each stream keeps what was written in a buffer of the size the game asked for; a write waits while it is full,
// so the output's clock paces the game's audio threads as a phone's does. A stream at another rate than the output's
// is resampled (Resampler). Each stream counts the frames it was short when the output wanted them (an underrun, the
// game falling behind), and the mixer the times it came back to the output too late (the output running dry).
#pragma once

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include "sound_mix.h"

namespace player::audio {

// The output's channels: everything is mixed to stereo.
constexpr int kChannels = 2;

// A computer's choices for its sound (the player's settings file; a phone's app has its own): which device, the device
// alone or shared with the computer's other sound, how much is kept ahead of it, and how loud the game is. Set before the
// game's first sound, when the output starts.
struct Options {
    // A device's id as list_devices gives it ("": the system's default output).
    std::string device;
    // The device alone (WASAPI's exclusive mode: no other program's sound meanwhile, less latency); shared when it cannot.
    bool exclusive = false;
    // How much is kept ahead of the device: 0 low (less latency), 1 normal, 2 safe (fewer breaks on a busy computer).
    int buffer = 1;
    // The game's sound in percent, its amplitude the square of that share (half way is about half as loud).
    int volume = 100;
    // The rest of the sound controls at the start (sound_mix.h): music and effects as shares of the volume, and the
    // equaliser; set_levels changes them, the volume too, while the game plays.
    Levels levels;
};
Options& options();
// The sound devices this computer has, one JSON object a line, {"id": ..., "name": ..., "default": true or false}, for
// the PC client's choice; empty where the output has no list of its own (on Linux, the sound server picks).
std::string list_devices();

// Turns stereo frames at one rate into stereo frames at another with a windowed-sinc filter: a Kaiser window over 32
// zero crossings each side of the centre, the cutoff a little below the lower rate's Nyquist frequency so that what is
// above it (the images of upsampling, what downsampling would fold back) is gone; the filter comes from a table of 256
// phases, between which it is interpolated. The same rate in and out is a copy, sample for sample, for as long as the input
// does not go by faster or slower (hurry): from there on the output falls between the input's frames, and the filter, with
// nothing cut off then (flat to 20 kHz at 44,100 Hz), makes what is there. Where it falls on a frame the filter is that frame,
// so a sound goes from the one into the other without a step.
class Resampler {
public:
    Resampler(int in_rate, int out_rate);
    // Makes up to `frames` output frames into `out` (interleaved stereo floats), taking input frames as it needs them
    // from `pull(dst, max)`, which puts up to `max` stereo frames in `dst` and says how many; fewer than asked means the
    // input ran out. Returns the frames made: fewer than `frames` when the input ran out, and the next call goes on
    // from there.
    template <class Pull>
    std::size_t run(float* out, std::size_t frames, Pull&& pull);
    // Starts over, as when the stream is flushed: no input kept.
    void reset();
    // Makes the input go by faster by this part of it (0.001: a thousandth), or slower below 0 (set_hurry).
    void hurry(double part) { step_ = static_cast<double>(in_rate_) / out_rate_ * (1 + part); }
    // How far ahead of an output frame the filter reaches, in input frames: what must be in before it can be made. Nothing for
    // a sound that is copied.
    std::size_t reach() const { return copies() ? 0 : half_; }

private:
    // Whether the next output frames are input frames as they are: one for one, and the next one right on one.
    bool copies() const { return step_ == 1 && pos_ == std::floor(pos_); }
    // Makes the output frame at `pos_` from the input in `in_`.
    void make(float* out) const;
    // Drops the input frames in `in_` the filter no longer reaches.
    void trim();

    int in_rate_, out_rate_;
    // Input frames per output frame.
    double step_;
    // Taps each side of the centre, in input frames, and the table: (kPhases + 1) rows of 2 * half_ taps.
    std::size_t half_ = 0;
    std::vector<float> table_;
    // Input kept for the filter (interleaved stereo), and the position of the next output frame in it, in frames.
    std::vector<float> in_;
    double pos_ = 0;
};

// A whole sound of 16-bit samples at `rate` (`channels` of them in each frame, one or two) as one at `out_rate`: as long as it
// was, through the resampler above.
std::vector<std::int16_t> at_rate(const std::int16_t* sound, std::size_t frames, int channels, int rate, int out_rate);

// One thread waits for another's word, until a moment at the latest, and that moment is kept to a fraction of a millisecond. A
// condition variable's is not on Windows: it ends with the system's timer, up to 16 ms after it was to, in which a device with
// 7 or 14 ms in hand runs dry. (Each system's own is beside its output, as hurry_this_thread.)
class Bell {
public:
    Bell();
    ~Bell();
    Bell(const Bell&) = delete;
    Bell& operator=(const Bell&) = delete;
    // The word. One that nobody waits for is there for the next wait, which is then over at once: who waits looks again.
    void ring();
    void wait(std::chrono::steady_clock::time_point until);

private:
    struct Own;
    std::unique_ptr<Own> own_;
};

// What a stream's frames are, as AudioFormat names them.
enum class Encoding { U8, S16, F32 };

// One stream: what the game writes, at its own rate, waiting to be mixed.
class Stream {
public:
    // `capacity`: the frames the buffer holds (the game's buffer size); `name`: for the counters' report.
    Stream(int rate, int channels, Encoding encoding, std::size_t capacity, std::string name, int out_rate);
    // Puts `frames` frames of the stream's format into the buffer, waiting while it is full. Returns the frames taken:
    // all of them, unless the stream was stopped or flushed while it waited.
    std::size_t write(const void* data, std::size_t frames);
    // AudioTrack's controls: play mixes the buffer from where it is, pause holds it, stop and flush drop it (and let a
    // waiting write go).
    void play();
    void pause();
    void stop();
    void flush();
    // Each channel's gain (AudioTrack.setStereoVolume).
    void volume(float left, float right);
    // The player's own share of this stream on top of the game's gain (the music or the effects control, for a stream
    // that carries one of them alone), 0 to 1.
    void share(float gain) { share_.store(gain, std::memory_order_relaxed); }
    bool playing() const { return state_.load() == kPlaying; }
    int rate() const { return rate_; }
    const std::string& name() const { return name_; }
    // The counters, in the stream's own frames: written, and played (taken from the buffer into the mix); then the
    // output's periods the stream was short in, and the output frames it was short by.
    std::uint64_t written() const { return written_.load(); }
    std::uint64_t played() const { return played_.load(); }
    std::uint64_t underruns() const { return underruns_.load(); }
    std::uint64_t short_frames() const { return short_frames_.load(); }
    int out_rate() const { return out_rate_; }
    // The loudest sample this stream put in the mix since the last call, after its gains (a check's trace of what each
    // stream carries: PLAYER_TRACE_AUDIO); taking it starts over.
    float take_peak() { return peak_.exchange(0.0f, std::memory_order_relaxed); }

    // The mixer's side: adds up to `frames` output frames of this stream to `out`. A playing stream that has fewer is
    // waited for until `until`, the time the output can spare: the game's thread writes its next block within a moment of
    // there being room for it, and a buffer of one block is then no gap. One that let that time go by is waited for
    // again once it writes again. Not for the game's threads.
    void mix_into(float* out, std::size_t frames, std::chrono::steady_clock::time_point until = {}, double hurry = 0);
    // The periods the mixer waited in for this stream's late frames, and the longest wait so far, in milliseconds.
    std::uint64_t waits() const { return waited_.load(std::memory_order_relaxed); }
    double longest_wait_ms() const { return longest_wait_.load(std::memory_order_relaxed); }

private:
    enum State { kStopped, kPaused, kPlaying };
    // Up to `max` frames from the buffer into `dst` as stereo floats; the frames taken. Under lock_.
    std::size_t take(float* dst, std::size_t max);

    const int rate_, channels_, out_rate_;
    const Encoding encoding_;
    const std::string name_;
    // Starts the filter over, or leaves that to mix_into while it is in the middle of it. Under lock_.
    void start_over();
    std::mutex lock_;
    // Told when there is room for the game's write; rung when there is more for the mixer, or no more to wait for, while it
    // waits (under lock_).
    std::condition_variable room_;
    Bell more_;
    bool awaited_ = false;
    void tell_mixer() {
        if (awaited_) more_.ring();
    }
    // The buffer: stereo floats, a ring of `capacity` frames from `head_`, `size_` of them full.
    std::vector<float> ring_;
    std::size_t capacity_, head_ = 0, size_ = 0;
    // Bumped by stop and flush: a write that waited sees it and gives up on the rest.
    std::uint64_t epoch_ = 0;
    std::atomic<int> state_{kStopped};
    // Whether anything was written since play or flush: before that an empty buffer is not the game falling behind.
    bool fed_ = false;
    // Whether the stream has begun to play since it was fed: its first frames wait until a period of the output's worth is
    // there with what the resampler's filter reaches past it, while the game's buffer has room for more, or for one
    // period at most (a sound shorter than a period still plays), as Android's mixer waits for a track's first buffer;
    // what the first period lacks is silence before the stream's first frames, not a gap after them (the device alone
    // with the safe buffer's 20 ms periods, a game's buffer of 20 ms and the filter's 36 frames gave each stream a gap
    // of 1.6 ms). The periods waited so far.
    bool primed_ = false;
    int waits_ = 0;
    float gain_[kChannels] = {1.0f, 1.0f};
    std::atomic<float> share_{1.0f};
    // The gains the last period ended at: the next goes from them to the new ones frame by frame, as a step between two
    // periods is a click. Negative: none yet, the first period starts at its own.
    float ended_[kChannels] = {-1.0f, -1.0f};
    // The stream let the time the mixer had for it go by, and has not written since: not waited for meanwhile.
    bool starved_ = false;
    // mix_into is in the middle of the filter (it lets lock_ go while it waits): a stop or a flush then leaves the filter's
    // start over to it.
    bool mixing_ = false, start_over_ = false;
    std::atomic<std::uint64_t> waited_{0};
    std::atomic<double> longest_wait_{0};
    Resampler resampler_;
    // The mixer's scratch for this stream's frames.
    std::vector<float> scratch_;
    std::atomic<std::uint64_t> written_{0}, played_{0}, underruns_{0}, short_frames_{0};
    // The loudest sample mixed since take_peak.
    std::atomic<float> peak_{0.0f};
};

// The output's latency as the device's own clock measures it: from a write to the moment the last frame written plays,
// over the writes measured (none: no clock to ask).
struct Latency {
    std::uint64_t count = 0;
    double sum_ms = 0, min_ms = 0, max_ms = 0;
    double mean_ms() const { return count ? sum_ms / static_cast<double>(count) : 0; }
    // One more measure.
    void add(double ms) {
        min_ms = count ? std::min(min_ms, ms) : ms;
        max_ms = count ? std::max(max_ms, ms) : ms;
        sum_ms += ms;
        ++count;
    }
};

// The time a period takes while there is no device to play it on. A sleep is as long as the system's timer makes it (on
// Windows up to 16 ms for 5), so each period ends where the one before should have: what one sleep took too long the next
// ones are shorter by, and the sound goes by as fast as on a device.
class KeptTime {
public:
    using Clock = std::chrono::steady_clock;
    // When the next `length` of sound, begun now, is over. After a tenth of a second without one, time begins anew.
    Clock::time_point until(Clock::time_point now, std::chrono::nanoseconds length) {
        if (due_ + std::chrono::milliseconds(100) < now) due_ = now;
        return due_ += length;
    }

private:
    Clock::time_point due_{};
};

// An output's delay over time, from its measures (one a write): the least it has had for a second, and whether it has had
// more than that for a second now. A computer too busy for its sound for a moment leaves Windows' audio engine with two or
// three periods more in hand than before, and every sound after it comes that much later, until the output is opened anew.
class Delay {
public:
    // What a delay has to grow by to be worth it, in milliseconds: more than it moves by itself.
    static constexpr double kGrownMs = 8;
    // One measure, `seconds` after the last one.
    void add(double ms, double seconds) {
        sum_ += ms * seconds;
        time_ += seconds;
        if (time_ < 1) return;
        now_ = sum_ / time_;
        least_ = least_ > 0 ? std::min(least_, now_) : now_;
        sum_ = time_ = 0;
    }
    // By how much it has grown, where it has; else 0.
    double grown_ms() const { return least_ > 0 && now_ > least_ + kGrownMs ? now_ - least_ : 0; }

private:
    double sum_ = 0, time_ = 0, least_ = 0, now_ = 0;
};

// Whether a device was left with too little to play, from what its output knows of it. A device takes its sound a period at a
// time, by a clock of its own; a period it comes for and does not find is a gap the player hears. The mixer's own time says
// nothing of it: a mixer that waits for the device to have room is away from it for a whole period at every one.
class Supply {
public:
    using Clock = std::chrono::steady_clock;
    // The device begins to play at `now`, `period_ms` at a time.
    void begin(Clock::time_point now, double period_ms) {
        period_ = std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double, std::milli>(std::max(period_ms, 1.0)));
        at_ = now;
        seen_ = false;
        short_ = Clock::time_point::max();
    }
    // Who waited for the device saw it take a period at `now`: at that moment or some time after it (a thread is woken when the
    // computer gets to it), never before. So the earliest of these moments is right, and it may move on by a hundredth of a
    // period each time, which no difference between the device's clock and the computer's comes near.
    void taken(Clock::time_point now) {
        // The first one comes when the device is ready, which is some periods after it was told to begin: nothing was heard yet
        // that could break off.
        if (!std::exchange(seen_, true)) {
            at_ = now;
            return;
        }
        const auto periods = std::max<std::int64_t>((now - at_ + period_ / 2) / period_, 1);
        at_ = std::min(now, at_ + periods * period_ + periods * period_ / 100);
    }
    // After a write at `now` the device has `ms` of sound it has not taken yet. As many whole periods as are in that it will
    // find; the one after them not.
    void holds(Clock::time_point now, double ms) {
        if (!seen_) return;
        // Periods it took while nobody waited for it.
        if (now - at_ >= period_) at_ += (now - at_) / period_ * period_;
        const double whole = std::floor(ms / std::chrono::duration<double, std::milli>(period_).count() + 0.02);
        short_ = at_ + (static_cast<std::int64_t>(whole) + 1) * period_;
    }
    // Whether the device has come for a period that was not there by `now`. Said once, until it holds something again.
    bool ran_dry(Clock::time_point now) {
        if (now <= short_) return false;
        short_ = Clock::time_point::max();
        return true;
    }

private:
    // The length of a period, when the device last took one, and when it comes for one that is not there.
    Clock::duration period_ = std::chrono::milliseconds(10);
    Clock::time_point at_{}, short_ = Clock::time_point::max();
    bool seen_ = false;
};

// The computer's sound output, as the mixer writes to it.
class Output {
public:
    virtual ~Output() = default;
    virtual const char* name() const = 0;
    virtual int rate() const = 0;
    // How much the output holds ahead of what is playing, in milliseconds.
    virtual double buffer_ms() const = 0;
    // How many times the output had nothing more to play while it played (it ran dry: what was playing broke off), since it was
    // made. Read by the reporter's thread too.
    virtual std::uint64_t gaps() const { return 0; }
    // How the output has the device now, for the last game's result (Mixer::write_result): "shared", "shared-low" (the
    // engine's shortest period, shared), "exclusive" (the device alone), "none" (no device: the time kept alone).
    virtual const char* mode() const { return "none"; }
    // The period the device's sound is made in, in milliseconds: the audio engine's for a shared device, the device's own
    // alone; 0 where the output cannot tell.
    virtual double period_ms() const { return 0; }
    // The latency measured so far (Latency), and from now on only from here: each report says its own stretch.
    virtual Latency take_latency() { return {}; }
    // The frames the output takes at a time, which the mixer then makes a period of (0: the mixer's own 5 ms): a device
    // held alone plays whole buffers of its own size, one in its low-latency mode holds hardly more than two of its short
    // periods, and one shared otherwise takes its sound in periods that 5 ms need not be a part of. Asked before each
    // period, as the output may have gone over to another device.
    virtual std::size_t period() const { return 0; }
    // Waits until the output has room for the next `frames`, before they are mixed: frames mixed earlier would only wait
    // for that room themselves, and a sound the game starts meanwhile would have to wait behind them. Then what the output
    // still has to play, in milliseconds: how long the mixer may be about its next period.
    virtual double wait_room(std::size_t frames) {
        (void)frames;
        return buffer_ms();
    }
    // By how many milliseconds the output's delay has grown since it was opened and stays so (Delay; 0: it has not), and the
    // output opened anew, which brings it back: some hundredths of a second without sound, for the mixer to choose a silent
    // moment for.
    virtual double late_ms() const { return 0; }
    virtual void open_again() {}
    // Plays `frames` stereo float frames, waiting while the output's buffer is full: this is what paces the mixer. False
    // when the output failed and is gone.
    virtual bool write(const float* data, std::size_t frames) = 0;
};

// The mixer: one thread that mixes every playing stream, a period at a time, and writes the period to the output.
class Mixer {
public:
    // The mixer of the player, its output started on first use: PLAYER_AUDIO names it ("pulse", "wasapi", "null");
    // unset, the host's own (PulseAudio on Linux, which PipeWire also serves; WASAPI on Windows), else none: the null
    // output keeps time alone.
    static Mixer& get();
    // That mixer if the game has used sound by now, else null: a report does not start an output.
    static Mixer* started();
    // A mixer on an output of the caller's (the tests'), which it starts with.
    explicit Mixer(std::unique_ptr<Output> output);
    ~Mixer();
    Mixer(const Mixer&) = delete;
    Mixer& operator=(const Mixer&) = delete;
    // A new stream in the mix, stopped.
    std::shared_ptr<Stream> open(int rate, int channels, Encoding encoding, std::size_t capacity, const std::string& name);
    // Takes the stream out of the mix (AudioTrack.release).
    void close(const std::shared_ptr<Stream>& stream);
    int rate() const { return rate_; }
    // The counters in the log: the output's, and each stream's.
    void report();
    // The game's sound so far as the PC client's Sound page shows it (write_result's file).
    std::string result();
    // Writes result() to the file set_result_path named (by a temporary file then a rename); nothing without one.
    void write_result();
    // The player's sound controls from now on (sound_mix.h): the master at once, the equaliser from the next period.
    void set_levels(const Levels& levels);
    // A period's length, unless the output takes another (Output::period): what the mixer makes at a time.
    static constexpr std::size_t kPeriodMs = 5;
    // How long the mix is to have had nothing in it before an output that is late is opened anew, in milliseconds.
    static constexpr int kQuietMs = 250;

private:
    void run();
    // The thread that says the counters (with ARM32_STATS) and writes the last game's result every five seconds, and the lines the
    // mixer's own thread has for the log as they come, off that thread, which must never wait on a disk.
    void look_back();
    // The lines kept so far (tell), into the log; `l` holds look_lock_, and not while they are written.
    void write_lines(std::unique_lock<std::mutex>& l);
    friend void tell(const char* fmt, ...);

    std::unique_ptr<Output> output_;
    // The frames of a period for the output as it is now (Output::period).
    std::size_t period_now() const;
    // The output's rate, which stays when a failed output is replaced by the null one; the frames of a period, which go with
    // the output's, read by the reporter's thread too.
    const int rate_;
    std::atomic<std::size_t> period_;
    // The game's volume as a gain on every sample (Options::volume, then set_levels).
    std::atomic<float> gain_;
    // The gain the last period ended at, on the mixer's thread: a change goes over some periods, frame by frame.
    float ended_;
    // What holds a mix over full scale under it: the game's sum, before the broadcast takes it, then what the equaliser
    // made of it. The samples the game's sum had over full scale, and the least gain they were held down with.
    Limiter sum_, out_;
    // The frames with nothing in them in a row, up to now: a moment without sound (kQuietMs of it) to open an output in that
    // is late.
    std::uint64_t quiet_ = 0;
    std::atomic<std::uint64_t> over_{0};
    std::atomic<float> least_{1.0f};
    // The equaliser over the whole mix, on the mixer's thread; its bands as last set, picked up at a period's start.
    Equalizer eq_;
    std::mutex eq_lock_;
    EqBands eq_wanted_;
    std::atomic<bool> eq_changed_{false};
    // What the equaliser cost, for the stats: microseconds over the periods it ran in since the last report.
    std::atomic<std::uint64_t> eq_ns_{0}, eq_periods_{0};
    std::mutex lock_;
    std::vector<std::shared_ptr<Stream>> streams_;
    // Streams closed, kept for the report.
    std::vector<std::shared_ptr<Stream>> closed_;
    std::atomic<bool> running_{true};
    // The frames mixed, and the gaps of an output that failed and was replaced.
    std::atomic<std::uint64_t> mixed_{0}, gaps_before_{0};
    // The output's latency over the whole game (each report adds its stretch), under lock_.
    Latency latency_;
    std::thread thread_;
    // look_back's thread, and what wakes it when the mixer goes or has a line for the log.
    std::thread reporter_;
    std::mutex look_lock_;
    std::condition_variable looked_;
    // The mixer's thread's lines that are not in the log yet, under look_lock_.
    std::vector<std::string> lines_;
};

// Where the mixer writes the last game's sound result (Mixer::write_result): the PC client's folder, beside the settings
// file it gave (main.cpp); "" for nowhere. Set before the game's first sound.
void set_result_path(const std::string& path);
// The result's file name, beside the settings file.
constexpr const char* kResultFile = "last-game-sound.txt";

// The player's sound controls (sound_mix.h) from now on, as the in-game panel changes them: the master and the
// equaliser on the mix (the mixer's, once it is started), the effects' share on Unity's own sound (the stream named FMOD:
// its menus' and buttons' sounds); the music and effects of the game's songs and menus are its OpenAL's (soundmix.cpp).
// Kept for a mixer started later. The levels now.
void set_levels(const Levels& levels);
Levels levels();

// A line for the log from the mixer's thread, its output's lines too: kept there for the thread beside it to write, as a log waits for
// a disk or for who reads it, and a device that has just begun to play does not. From any other thread it is written at once.
void tell(const char* fmt, ...) __attribute__((format(printf, 1, 2)));

// Another taker of the mix, the computer's broadcast (live_mf.cpp): each period on the mixer's thread, before the
// player's volume, as interleaved stereo floats at the output's rate. It must not block. Null: none.
using MixTap = void (*)(const float* stereo, std::size_t frames, int rate);
void set_mix_tap(MixTap tap);
// How much faster the game's sound goes by than its rates say (0.001: a thousandth, 1.7 cents), from the next period on, towards
// it by two thousandths a second: what holds a song's music to the song's clock (music_follow.h). Said again at each look; a second
// after the last one the sound goes back to its own speed, as a song that is left has no last look.
void set_hurry(double part);
// A song's music plays, said again at each of its updates: an output that is late is not opened anew before it is over
// (what the output has in hand is lost with it, and the music would go on that much ahead of its notes).
void song_plays();
// By how many milliseconds all sound comes later than it did since a moment the computer was too busy in (Output::late_ms).
double output_late_ms();
// How the output has the device now (Output::mode), "none" before there is one.
const char* output_mode();

// The calling thread is one the sound waits for (the game's OpenAL's): the system runs it ahead of the others, as a phone
// runs its audio threads. Once a thread; nothing where the system has no such thing.
void hurry_this_thread();

// The outputs this host has, by name: nullptr when that one cannot start here. WASAPI takes the device's own rate.
std::unique_ptr<Output> open_null(int rate);
std::unique_ptr<Output> open_pulse(int rate);
std::unique_ptr<Output> open_wasapi(int rate);

// ---------------------------------------------------------------------------------------------------------------------

template <class Pull>
std::size_t Resampler::run(float* out, std::size_t frames, Pull&& pull) {
    if (frames == 0) return 0;
    // The input all of them need, and no more: what is taken early waits here, which the game would hear as delay.
    // The filter reaches `half_` frames past each output frame's position; a copy needs the frame itself.
    const std::size_t ahead = reach();
    std::size_t need = static_cast<std::size_t>(pos_ + static_cast<double>(frames - 1) * step_) + ahead + 1;
    std::size_t have = in_.size() / kChannels;
    if (have < need) {
        in_.resize(need * kChannels);
        while (have < need) {
            std::size_t got = pull(in_.data() + have * kChannels, need - have);
            if (got == 0) break;
            have += got;
        }
        in_.resize(have * kChannels);
    }
    // As many as the input allows; the rest come next time, from the same place.
    std::size_t made = 0;
    while (made < frames && static_cast<std::size_t>(pos_) + ahead + 1 <= have) {
        make(out + made * kChannels);
        pos_ += step_;
        ++made;
    }
    trim();
    return made;
}

}  // namespace player::audio
