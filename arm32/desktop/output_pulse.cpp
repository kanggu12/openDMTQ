// The sound output on Linux: PulseAudio, which PipeWire serves as well, through its simple API. The library is loaded
// when the player starts rather than linked, so that the player still runs, without sound, on a computer without it.
#include "mixer.h"

#include "jvm.h"

#include <dlfcn.h>
#include <pulse/error.h>
#include <pulse/simple.h>

namespace player::audio {

namespace {

// What the player takes from the libraries.
struct Pulse {
    decltype(&pa_simple_new) simple_new = nullptr;
    decltype(&pa_simple_write) simple_write = nullptr;
    decltype(&pa_simple_free) simple_free = nullptr;
    decltype(&pa_strerror) error_text = nullptr;
};

// The server's buffer for the player's stream: how far ahead of what plays the mixer writes. Short, for a rhythm game's
// sounds: normally four of the mixer's periods, so that a late period has three more to come in time; two for a low
// buffer, ten for a safe one (Options::buffer).
double chosen_buffer_ms() {
    const int choice = options().buffer;
    return choice == 0 ? 10 : choice == 2 ? 50 : 20;
}

class PulseOutput : public Output {
public:
    PulseOutput(const Pulse& api, pa_simple* stream, int rate, double buffer) : api_(api), stream_(stream), rate_(rate), buffer_(buffer) {}
    ~PulseOutput() override { api_.simple_free(stream_); }
    const char* name() const override { return "PulseAudio"; }
    int rate() const override { return rate_; }
    double buffer_ms() const override { return buffer_; }
    std::uint64_t gaps() const override { return gaps_.load(std::memory_order_relaxed); }
    bool write(const float* data, std::size_t frames) override {
        int error = 0;
        // Away from a server whose buffer was full for longer than that lasts: it ran dry. (A write waits for the room it needs, so
        // the time between two of them is the mixer's own.)
        const auto now = std::chrono::steady_clock::now();
        if (wrote_ != std::chrono::steady_clock::time_point{} && now - wrote_ > std::chrono::duration<double, std::milli>(buffer_))
            gaps_.fetch_add(1, std::memory_order_relaxed);
        // Waits while the server's buffer for the stream is full.
        if (api_.simple_write(stream_, data, frames * kChannels * sizeof(float), &error) < 0) {
            jvm::log("player: PulseAudio: %s", api_.error_text(error));
            return false;
        }
        wrote_ = std::chrono::steady_clock::now();
        return true;
    }

private:
    Pulse api_;
    pa_simple* stream_;
    int rate_;
    double buffer_;
    // When the last write was over, and the times it ran dry.
    std::chrono::steady_clock::time_point wrote_{};
    std::atomic<std::uint64_t> gaps_{0};
};

}  // namespace

// The sound server keeps its own list and picks the device: none of the player's.
std::string list_devices() { return ""; }

// Linux gives a program's threads no better place without its user's leave: they stay as they are.
void hurry_this_thread() {}

// The C++ library's own keeps its time here.
struct Bell::Own {
    std::mutex lock;
    std::condition_variable word;
    bool rung = false;
};
Bell::Bell() : own_(std::make_unique<Own>()) {}
Bell::~Bell() = default;
void Bell::ring() {
    {
        std::lock_guard<std::mutex> l(own_->lock);
        own_->rung = true;
    }
    own_->word.notify_one();
}
void Bell::wait(std::chrono::steady_clock::time_point until) {
    std::unique_lock<std::mutex> l(own_->lock);
    own_->word.wait_until(l, until, [this] { return own_->rung; });
    own_->rung = false;
}

std::unique_ptr<Output> open_pulse(int rate) {
    // A device by its id and the device alone are Windows' (WASAPI): the server here has its own default and mixes.
    if (!options().device.empty() || options().exclusive) jvm::log("player: PulseAudio: the sound server's own device, shared (the settings' device and mode are Windows')");
    // pa_strerror is in libpulse itself, which libpulse-simple uses.
    void* simple = dlopen("libpulse-simple.so.0", RTLD_NOW | RTLD_LOCAL);
    void* pulse = simple ? dlopen("libpulse.so.0", RTLD_NOW | RTLD_LOCAL) : nullptr;
    if (!simple || !pulse) return nullptr;
    Pulse api;
    api.simple_new = reinterpret_cast<decltype(api.simple_new)>(dlsym(simple, "pa_simple_new"));
    api.simple_write = reinterpret_cast<decltype(api.simple_write)>(dlsym(simple, "pa_simple_write"));
    api.simple_free = reinterpret_cast<decltype(api.simple_free)>(dlsym(simple, "pa_simple_free"));
    api.error_text = reinterpret_cast<decltype(api.error_text)>(dlsym(pulse, "pa_strerror"));
    if (!api.simple_new || !api.simple_write || !api.simple_free || !api.error_text) return nullptr;
    // The mixer's own format: stereo floats at its rate; the server converts for the sound card if it must.
    pa_sample_spec spec{};
    spec.format = PA_SAMPLE_FLOAT32LE;
    spec.rate = static_cast<std::uint32_t>(rate);
    spec.channels = kChannels;
    const auto bytes = [rate](double ms) { return static_cast<std::uint32_t>(rate * ms / 1000) * kChannels * sizeof(float); };
    pa_buffer_attr attr{};
    // The server's defaults for what the simple API leaves to it; the target fill and the smallest request ours.
    attr.maxlength = static_cast<std::uint32_t>(-1);
    const double buffer = chosen_buffer_ms();
    attr.tlength = bytes(buffer);
    attr.prebuf = static_cast<std::uint32_t>(-1);
    attr.minreq = bytes(static_cast<double>(Mixer::kPeriodMs));
    attr.fragsize = static_cast<std::uint32_t>(-1);
    int error = 0;
    pa_simple* stream = api.simple_new(nullptr, "OpenDMTQ", PA_STREAM_PLAYBACK, nullptr, "game", &spec, nullptr, &attr, &error);
    if (!stream) {
        jvm::log("player: PulseAudio: %s", api.error_text(error));
        return nullptr;
    }
    return std::make_unique<PulseOutput>(api, stream, rate, buffer);
}

}  // namespace player::audio
