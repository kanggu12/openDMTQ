// The sound output on Windows: WASAPI, shared with the computer's other sound or, as the PC's settings choose
// (Options), the device alone.
//
// Shared: at the rate the device mixes at, so that Windows resamples nothing, as stereo floats with Windows' own
// conversion to the device's channels. The buffer is 20 ms (normal) or 50 ms (safe); a low one is the shortest period
// Windows' audio engine offers for the device (Windows 10's low-latency shared mode, in the engine's own format), else
// 10 ms. Alone (exclusive mode): the device at that rate, in a format it takes (32-bit floats, then 32-, 24- and 16-bit
// integers; two channels, then its own), with its own period: its shortest for a low buffer, its default for a normal
// one, twice that for a safe one. When it cannot have the device alone (another program has it, Windows' sound settings
// do not allow it, no format suits), the output shares it instead and says so in the log.
//
// Event-driven: a write waits for the device to have room, which paces the mixer; the mixer's thread is a "Pro Audio"
// thread for Windows' scheduler (MMCSS). The device is the one the settings name by its id, or Windows' default output.
// A device can go while the game plays (headphones unplugged, another program taking it alone) and Windows' default
// output can change: the output then closes, keeps the mixer's time as if it played, and opens the device again, at once
// on a change and every second after a loss; a named device that is gone gives way to the default output until it is
// back. Its writes never fail: the mixer keeps it for the whole run.
#include "mixer.h"

#include <windows.h>
#include <audioclient.h>
#include <avrt.h>
#include <ksmedia.h>
#include <mmdeviceapi.h>
#include <propidl.h>
#include <propsys.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace player::audio {

namespace {

// The shared buffers: normal and safe, in milliseconds, and a low one where the engine has no shorter period.
constexpr double kSharedMs[] = {10, 20, 50};
// A device held alone whose buffer is shorter than this, in milliseconds, has its next buffer mixed ahead (wait_room).
constexpr double kMixedAheadMs = 5;
// How long after a loss the device is asked for again.
constexpr auto kRetry = std::chrono::seconds(1);
// How long a full buffer may stay as it is before the device counts as gone: shared, its padding the same for that long
// (write_shared); alone, that long without its event (write_alone's ten waits of 200 ms).
constexpr auto kStalled = std::chrono::seconds(2);
// A device's friendly name ("Speakers (Realtek(R) Audio)"): PKEY_Device_FriendlyName, spelled out here so that no
// translation unit has to define every property key of its header.
const PROPERTYKEY kFriendlyName = {{0xa45c254e, 0xdf1c, 0x4efd, {0x80, 0x20, 0x67, 0xd1, 0x46, 0xa8, 0x50, 0xe0}}, 14};

// COM's handles, released with the output.
template <class T>
void release(T*& p) {
    if (p) p->Release();
    p = nullptr;
}

// UTF-16 and UTF-8, for the devices' ids and names.
std::wstring wide(const std::string& s) {
    const int n = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), static_cast<int>(s.size()), nullptr, 0);
    std::wstring out(static_cast<std::size_t>(n > 0 ? n : 0), L'\0');
    if (n > 0) MultiByteToWideChar(CP_UTF8, 0, s.c_str(), static_cast<int>(s.size()), out.data(), n);
    return out;
}
std::string narrow(const wchar_t* s) {
    if (!s) return "";
    const int n = WideCharToMultiByte(CP_UTF8, 0, s, -1, nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<std::size_t>(n > 1 ? n - 1 : 0), '\0');
    if (n > 1) WideCharToMultiByte(CP_UTF8, 0, s, -1, out.data(), n, nullptr, nullptr);
    return out;
}

// What the output writes to the device: its channels, the two that left and right go to (the same one on a device of one
// channel, which gets their middle), and its samples.
struct Format {
    int channels = 2;
    int left = 0, right = 1;
    int bytes = 4;          // a sample's container: 4 (floats or 32-bit integers), 3 (packed 24-bit) or 2
    bool floats = true;
    int valid_bits = 32;    // an integer sample's bits that count (24 in a container of 32)
    // The mixer's own: stereo floats, copied as they are.
    bool plain() const { return floats && channels == 2 && left == 0 && right == 1; }
};

// The device format a WAVEFORMATEX describes, for writing to it; false for one this output cannot write.
bool format_of(const WAVEFORMATEX* w, Format& f) {
    if (!w || w->nChannels < 1) return false;
    bool floats = w->wFormatTag == WAVE_FORMAT_IEEE_FLOAT;
    int valid = w->wBitsPerSample;
    DWORD mask = 0;
    if (w->wFormatTag == WAVE_FORMAT_EXTENSIBLE && w->cbSize >= sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX)) {
        const auto* x = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(w);
        floats = IsEqualGUID(x->SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT);
        if (!floats && !IsEqualGUID(x->SubFormat, KSDATAFORMAT_SUBTYPE_PCM)) return false;
        if (x->Samples.wValidBitsPerSample) valid = x->Samples.wValidBitsPerSample;
        mask = x->dwChannelMask;
    } else if (!floats && w->wFormatTag != WAVE_FORMAT_PCM) {
        return false;
    }
    const int bytes = w->wBitsPerSample / 8;
    if (floats ? bytes != 4 : (bytes != 2 && bytes != 3 && bytes != 4)) return false;
    f.channels = w->nChannels;
    f.bytes = bytes;
    f.floats = floats;
    f.valid_bits = std::clamp(valid, 8, bytes * 8);
    // The channels come in the order of their bits in the mask: front left is the first bit, front right the second.
    f.left = 0;
    f.right = f.channels > 1 ? 1 : 0;
    if (mask && (mask & (SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT)) != (SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT)) {
        // No front pair (a centre speaker alone): both sides go to the first channel.
        f.right = 0;
    }
    return true;
}

// `frames` stereo floats from the mixer into the device's format at `out`; the device's other channels stay silent.
void put_frames(const Format& f, const float* in, std::size_t frames, BYTE* out) {
    if (f.plain()) {
        std::memcpy(out, in, frames * kChannels * sizeof(float));
        return;
    }
    const std::size_t frame = static_cast<std::size_t>(f.channels) * static_cast<std::size_t>(f.bytes);
    std::memset(out, 0, frames * frame);
    // An integer sample's full scale, and how far its bits sit up in the container.
    const double scale = std::ldexp(1.0, f.valid_bits - 1) - 1;
    const int shift = f.bytes * 8 - f.valid_bits;
    auto put = [&](BYTE* p, float v) {
        v = std::clamp(v, -1.0f, 1.0f);
        if (f.floats) {
            std::memcpy(p, &v, 4);
            return;
        }
        // Rounded to the nearest step, then moved up to the container's top bits (24 bits in 32: by 8).
        const auto n = static_cast<std::int64_t>(std::llround(static_cast<double>(v) * scale)) * (std::int64_t{1} << shift);
        for (int b = 0; b < f.bytes; ++b) p[b] = static_cast<BYTE>((n >> (8 * b)) & 0xff);
    };
    for (std::size_t k = 0; k < frames; ++k) {
        BYTE* at = out + k * frame;
        const float l = in[k * kChannels], r = in[k * kChannels + 1];
        if (f.left == f.right) {
            put(at + static_cast<std::size_t>(f.left) * static_cast<std::size_t>(f.bytes), (l + r) * 0.5f);
        } else {
            put(at + static_cast<std::size_t>(f.left) * static_cast<std::size_t>(f.bytes), l);
            put(at + static_cast<std::size_t>(f.right) * static_cast<std::size_t>(f.bytes), r);
        }
    }
}

// A WAVEFORMATEXTENSIBLE for these samples, channels and rate.
WAVEFORMATEXTENSIBLE extensible(int rate, int channels, DWORD mask, int bytes, int valid_bits, bool floats) {
    WAVEFORMATEXTENSIBLE fmt{};
    fmt.Format.wFormatTag = WAVE_FORMAT_EXTENSIBLE;
    fmt.Format.nChannels = static_cast<WORD>(channels);
    fmt.Format.nSamplesPerSec = static_cast<DWORD>(rate);
    fmt.Format.wBitsPerSample = static_cast<WORD>(bytes * 8);
    fmt.Format.nBlockAlign = static_cast<WORD>(channels * bytes);
    fmt.Format.nAvgBytesPerSec = fmt.Format.nSamplesPerSec * fmt.Format.nBlockAlign;
    fmt.Format.cbSize = sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX);
    fmt.Samples.wValidBitsPerSample = static_cast<WORD>(valid_bits);
    fmt.dwChannelMask = mask;
    fmt.SubFormat = floats ? KSDATAFORMAT_SUBTYPE_IEEE_FLOAT : KSDATAFORMAT_SUBTYPE_PCM;
    return fmt;
}

// What Windows says of its devices, read by the next write: the default output changed, or the named device came or
// went. Shared, so that a call Windows makes while the output is being closed still has it.
struct News {
    std::atomic<bool> changed{false};
    // The named device's id ("" for none), and whether the output plays on the default output now.
    std::wstring named;
    std::atomic<bool> on_default{true};
};

class Watch final : public IMMNotificationClient {
public:
    explicit Watch(std::shared_ptr<News> news) : news_(std::move(news)) {}
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** out) override {
        if (iid == __uuidof(IUnknown) || iid == __uuidof(IMMNotificationClient)) {
            *out = static_cast<IMMNotificationClient*>(this);
            AddRef();
            return S_OK;
        }
        *out = nullptr;
        return E_NOINTERFACE;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs_; }
    ULONG STDMETHODCALLTYPE Release() override {
        ULONG n = --refs_;
        if (n == 0) delete this;
        return n;
    }
    // The console's output is the one games play through; it matters while the output is on it.
    HRESULT STDMETHODCALLTYPE OnDefaultDeviceChanged(EDataFlow flow, ERole role, LPCWSTR) override {
        if (flow == eRender && role == eConsole && news_->on_default.load()) news_->changed.store(true);
        return S_OK;
    }
    // The named device plugged in again, or taken away.
    HRESULT STDMETHODCALLTYPE OnDeviceAdded(LPCWSTR id) override { return named(id); }
    HRESULT STDMETHODCALLTYPE OnDeviceRemoved(LPCWSTR id) override { return named(id); }
    HRESULT STDMETHODCALLTYPE OnDeviceStateChanged(LPCWSTR id, DWORD) override { return named(id); }
    HRESULT STDMETHODCALLTYPE OnPropertyValueChanged(LPCWSTR, const PROPERTYKEY) override { return S_OK; }

private:
    HRESULT named(LPCWSTR id) {
        if (id && !news_->named.empty() && news_->named == id) news_->changed.store(true);
        return S_OK;
    }
    std::atomic<ULONG> refs_{1};
    std::shared_ptr<News> news_;
};

class Wasapi : public Output {
public:
    ~Wasapi() override {
        close();
        if (devices_ && watch_) devices_->UnregisterEndpointNotificationCallback(watch_);
        release(watch_);
        release(devices_);
    }
    // Opens the device; false with a reason in the log when Windows has no devices to ask for. Without one now (a headset that is
    // not on yet), or with one that refuses, the sound's time goes by until there is one, at `rate`.
    bool open(int rate) {
        CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, __uuidof(IMMDeviceEnumerator), reinterpret_cast<void**>(&devices_))))
            return fail("no audio device enumerator");
        news_->named = wide(options().device);
        // The device's own mix rate, read once: the mixer runs at it for the whole run.
        if (!start(true)) {
            rate_ = rate;
            retry_at_ = Clock::now() + kRetry;
            tell("player: WASAPI: no sound until there is a device for it");
        }
        // Told when the default output changes or the named device comes and goes, to move.
        watch_ = new Watch(news_);
        devices_->RegisterEndpointNotificationCallback(watch_);
        return true;
    }
    const char* name() const override { return "WASAPI"; }
    int rate() const override { return rate_; }
    double buffer_ms() const override { return buffer_ms_.load(); }
    std::size_t period() const override { return period_; }
    std::uint64_t gaps() const override { return gaps_.load(std::memory_order_relaxed); }
    // Shared: until the device's buffer has room for the mixer's next period; alone: until the device has taken the last
    // buffer, which the next write then puts its own in at once. What the device still has to play, then. No device, a
    // device that stopped or one that goes: at once, and write finds out and says so.
    double wait_room(std::size_t frames) override {
        if (!client_ || !started_ || news_->changed.load()) return buffer_ms_.load();
        if (exclusive_) {
            // A device that wants a buffer every three milliseconds leaves no time to wait for the game's block and mix after
            // its event: the next buffer is made as soon as the last is in, while the device has both of its own to play, and
            // a sound is three milliseconds later for it.
            if (buffer_ms_.load() < kMixedAheadMs) return 2 * buffer_ms_.load();
            // The event of the last buffer, which write_alone would wait for; a quarter of a second without one is its
            // business.
            if (!event_taken_ && pending_.empty()) event_taken_ = wait_taken(250);
            return buffer_ms_.load();
        }
        const UINT32 want = std::min<UINT32>(static_cast<UINT32>(frames), frames_);
        UINT32 padding = 0;
        // As long as the device needs for its whole buffer, and no longer: past that it has stopped.
        for (const Clock::time_point since = Clock::now(); Clock::now() - since < std::chrono::milliseconds(100);) {
            if (FAILED(client_->GetCurrentPadding(&padding))) return buffer_ms_.load();
            look(padding);
            if (frames_ - std::min(padding, frames_) >= want) break;
            wait_taken(20);
            if (news_->changed.load()) break;
        }
        return 1000.0 * padding / rate_;
    }
    // How the device was last had, and the period its sound is made in then (the last game's result).
    const char* mode() const override { return mode_key_.load(); }
    double period_ms() const override { return period_ms_.load(); }
    Latency take_latency() override {
        std::lock_guard<std::mutex> l(latency_lock_);
        const Latency out = latency_;
        latency_ = {};
        return out;
    }
    // Shared alone: a device held alone plays what the mixer gives it, with no engine of Windows' between.
    double late_ms() const override { return client_ && !exclusive_ ? delay_.grown_ms() : 0; }
    void open_again() override {
        tell("player: WASAPI: the sound had come %.0f ms later than at first since a moment in which the computer was too busy for it: the output opened "
             "again while nothing plays", delay_.grown_ms());
        close();
        retry_at_ = {};
    }
    bool write(const float* data, std::size_t frames) override {
        if (!thread_ready_) {
            // The mixer's thread: in COM's shared apartment, and scheduled as audio by Windows.
            CoInitializeEx(nullptr, COINIT_MULTITHREADED);
            DWORD task = 0;
            AvSetMmThreadCharacteristicsW(L"Pro Audio", &task);
            thread_ready_ = true;
        }
        if (news_->changed.exchange(false)) {
            // The default output changed, or the named device came or went: to the one to play on now.
            tell("player: WASAPI: the devices changed: opening the output again");
            close();
            retry_at_ = {};
        }
        if (!client_ && Clock::now() >= retry_at_) {
            if (start(false)) {
                tell("player: WASAPI: sound out again");
                // These frames were made in the last device's periods, and the next ones will be in this one's. Silence before them
                // makes whole periods of them: 240 frames put into periods of 128 left 112 after each one for as long as all went
                // well, so that the device had one period in hand where it has two when it is the first. Alone, what was over
                // waited in front of every later frame.
                if (const std::size_t over = period_ ? frames % period_ : 0) {
                    whole_.assign((period_ - over) * kChannels, 0.0f);
                    whole_.insert(whole_.end(), data, data + frames * kChannels);
                    data = whole_.data();
                    frames += period_ - over;
                }
            } else {
                retry_at_ = Clock::now() + kRetry;
            }
        }
        // No device for now: the mixer's time goes on as if it played.
        if (!client_) return keep_time(frames);
        return exclusive_ ? write_alone(data, frames) : write_shared(data, frames);
    }

private:
    using Clock = std::chrono::steady_clock;

    // Said once: without a device it is asked for again every second.
    bool fail(const char* why) {
        if (why != failed_) tell("player: WASAPI: %s", why);
        failed_ = why;
        return false;
    }
    // Shared: as much as the device has room for, waiting for its event while it has none. A device whose padding stays
    // as it is for kStalled while the buffer is full has stopped taking frames, as alone (write_alone): lost. A change of
    // the devices ends the wait too, for the next write to move to the output to play on now.
    bool write_shared(const float* data, std::size_t frames) {
        std::size_t done = 0;
        // The padding last read, and since when it has been that: the device's progress.
        UINT32 last_padding = 0;
        bool read_once = false;
        Clock::time_point since = Clock::now();
        while (done < frames) {
            // The default output changed, or the named device came or went: the rest of these frames go by in time, and
            // write (which looks at the change first) opens the output again.
            if (news_->changed.load()) return keep_time(frames - done);
            UINT32 padding = 0;
            HRESULT hr = client_->GetCurrentPadding(&padding);
            if (FAILED(hr)) return lost(hr, frames - done);
            look(padding);
            // Frames taken by the device or put in by this write move the padding: the time without progress starts again.
            if (!read_once || padding != last_padding) {
                last_padding = padding;
                read_once = true;
                since = Clock::now();
            }
            UINT32 room = frames_ > padding ? frames_ - padding : 0;
            if (room == 0) {
                // Full: the device's event says when it has taken a period.
                if (!started_) begin();
                // Full and still for kStalled: no event is coming, and the wait would never end.
                if (Clock::now() - since >= kStalled) return lost(E_FAIL, frames - done);
                wait_taken(100);
                continue;
            }
            UINT32 n = static_cast<UINT32>(std::min<std::size_t>(room, frames - done));
            BYTE* out = nullptr;
            hr = render_->GetBuffer(n, &out);
            if (FAILED(hr)) return lost(hr, frames - done);
            put_frames(format_, data + done * kChannels, n, out);
            render_->ReleaseBuffer(n, 0);
            done += n;
            frames_in_ += n;
            if (started_) supply_.holds(Clock::now(), 1000.0 * (padding + n) / rate_);
        }
        // Playing once the first buffer is in, so that it starts with sound and not with an underrun.
        if (!started_) begin();
        measure();
        return true;
    }
    // Alone: the device plays whole buffers of its own size, one after each event that says it took the last. The mixer's
    // periods are that size, except after the output opened another device: what is left over waits for the next write.
    bool write_alone(const float* data, std::size_t frames) {
        pending_.insert(pending_.end(), data, data + frames * kChannels);
        while (pending_.size() >= static_cast<std::size_t>(frames_) * kChannels) {
            if (started_) {
                // Two seconds without an event: the device stopped, which its padding then says.
                int waits = 0;
                // The event wait_room had already is this buffer's.
                while (!event_taken_ && !wait_taken(200)) {
                    UINT32 padding = 0;
                    const HRESULT hr = client_->GetCurrentPadding(&padding);
                    if (FAILED(hr) || ++waits >= 10) return lost(FAILED(hr) ? hr : E_FAIL, pending_.size() / kChannels);
                }
                // The device had the buffer it took then, and this one comes before it wants the next, or too late. (Its padding
                // says nothing of it: alone that is the buffer's length.)
                look(0);
            }
            event_taken_ = false;
            BYTE* out = nullptr;
            const HRESULT hr = render_->GetBuffer(frames_, &out);
            if (FAILED(hr)) return lost(hr, pending_.size() / kChannels);
            put_frames(format_, pending_.data(), frames_, out);
            render_->ReleaseBuffer(frames_, 0);
            pending_.erase(pending_.begin(), pending_.begin() + static_cast<std::ptrdiff_t>(frames_) * kChannels);
            frames_in_ += frames_;
            // Started once the first buffer is in, as the device alone wants it.
            if (!started_) begin();
            supply_.holds(Clock::now(), buffer_ms_.load());
            measure();
        }
        return true;
    }
    // Until the device took a period (its event), `ms` at the most; whether it did. One it took while nobody waited for it is
    // there at once, and says nothing of when.
    bool wait_taken(DWORD ms) {
        if (WaitForSingleObject(event_, 0) == WAIT_OBJECT_0) return true;
        if (WaitForSingleObject(event_, ms) != WAIT_OBJECT_0) return false;
        supply_.taken(Clock::now());
        return true;
    }
    // The device has `padding` frames left: none, and it came for more meanwhile, is a gap.
    void look(UINT32 padding) {
        if (started_ && !padding && supply_.ran_dry(Clock::now())) gaps_.fetch_add(1, std::memory_order_relaxed);
    }
    // The latency now, from the device's own clock: the time from what was just written to the moment it plays, which
    // is everything written less what the device has played by now (its position as of a moment, and the time since).
    // Not in the first half second after a start, while the device fills its own buffers.
    void measure() {
        if (!clock_ || !clock_rate_ || !started_ || Clock::now() - started_at_ < std::chrono::milliseconds(500)) return;
        UINT64 position = 0, at = 0;
        if (FAILED(clock_->GetPosition(&position, &at))) return;
        LARGE_INTEGER now{}, frequency{};
        QueryPerformanceCounter(&now);
        QueryPerformanceFrequency(&frequency);
        // The performance counter now in the 100-nanosecond units GetPosition gives its moment in, and the time since
        // that moment: a moment that is none (0, ahead of now, or a second and more ago, which Wine's gives) leaves the
        // position as of now, which it was read a moment ago.
        const double now_100ns = static_cast<double>(now.QuadPart) * 1e7 / static_cast<double>(frequency.QuadPart);
        double since = (now_100ns - static_cast<double>(at)) / 1e7;
        if (!at || since < 0 || since > 1) since = 0;
        const double played = static_cast<double>(position) / static_cast<double>(clock_rate_) + since;
        const double written = static_cast<double>(frames_in_) / rate_;
        const double ms = 1000.0 * (written - played);
        // A clock that says what cannot be (its position past what was written, or more than ten seconds behind) is
        // not counted.
        if (ms < 0 || ms > 10000) return;
        // Its course over the seconds, on this thread alone.
        delay_.add(ms, std::min(std::chrono::duration<double>(Clock::now() - measured_at_).count(), 0.1));
        measured_at_ = Clock::now();
        std::lock_guard<std::mutex> l(latency_lock_);
        latency_.add(ms);
    }
    // The device to play on: the named one while it is there, else Windows' default output.
    bool find_device() {
        if (!news_->named.empty()) {
            DWORD state = 0;
            if (SUCCEEDED(devices_->GetDevice(news_->named.c_str(), &device_)) && SUCCEEDED(device_->GetState(&state)) && state == DEVICE_STATE_ACTIVE) {
                news_->on_default.store(false);
                return true;
            }
            release(device_);
            if (!named_missing_logged_) tell("player: WASAPI: the chosen device is not there: the default output until it is");
            named_missing_logged_ = true;
        }
        news_->on_default.store(true);
        return SUCCEEDED(devices_->GetDefaultAudioEndpoint(eRender, eConsole, &device_));
    }
    // A client of the device, made anew (an Initialize that fails leaves it unusable).
    bool activate() {
        release(client_);
        return SUCCEEDED(device_->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, reinterpret_cast<void**>(&client_)));
    }
    // The device opened for the mixer's rate, as the settings ask and as far as it lets: alone, in its low-latency shared
    // mode, or shared with Windows converting to the device's own format (AUTOCONVERTPCM) when it mixes at another rate.
    bool start(bool first) {
        if (!find_device()) return fail("no output device");
        if (!activate()) {
            close();
            return fail("cannot open the device");
        }
        if (first) {
            WAVEFORMATEX* mix = nullptr;
            if (FAILED(client_->GetMixFormat(&mix))) {
                close();
                return fail("no mix format");
            }
            rate_ = static_cast<int>(mix->nSamplesPerSec);
            CoTaskMemFree(mix);
        }
        const int buffer = std::clamp(options().buffer, 0, 2);
        exclusive_ = false;
        if (options().exclusive && start_alone(buffer)) return ready();
        // The low-latency mode where the device has one; a check's PLAYER_WASAPI_LOW=off asks for the short shared buffer
        // a device without it gets, to measure that on one that has it.
        const char* low_mode = std::getenv("PLAYER_WASAPI_LOW");
        if (buffer == 0 && !(low_mode && std::strcmp(low_mode, "off") == 0) && start_low()) return ready();
        // Shared: stereo 32-bit floats at the mixer's rate; Windows maps two channels to the device's own.
        if (!activate()) {
            close();
            return fail("cannot open the device");
        }
        WAVEFORMATEXTENSIBLE fmt = extensible(rate_, kChannels, SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT, 4, 32, true);
        const DWORD flags = AUDCLNT_STREAMFLAGS_EVENTCALLBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY;
        // 100-nanosecond units.
        const auto length = static_cast<REFERENCE_TIME>(kSharedMs[buffer] * 10000);
        if (FAILED(client_->Initialize(AUDCLNT_SHAREMODE_SHARED, flags, length, 0, &fmt.Format, nullptr))) {
            close();
            return fail("the device refuses stereo floats");
        }
        format_ = Format{};
        mode_ = "shared";
        mode_key_ = "shared";
        // The audio engine's own period for the device: what its sound is made in, shared.
        REFERENCE_TIME engine = 0, least = 0;
        period_ms_ = SUCCEEDED(client_->GetDevicePeriod(&engine, &least)) && engine > 0 ? static_cast<double>(engine) / 1e4 : 0.0;
        period_ = part_of(static_cast<std::size_t>(std::llround(period_ms_.load() * rate_ / 1000)), static_cast<std::size_t>(rate_) * Mixer::kPeriodMs / 1000);
        return ready();
    }
    // The mixer's period for an engine that takes `engine` frames at a time: a whole part of that, `most` frames at the most (0
    // for an engine that says none). Then the buffer is as full after each of the engine's periods as after the last. At
    // 44,100 Hz the engine takes 441, and 220 at a time left the buffer a frame emptier each time until a third 220 fitted:
    // the sound came out up to 5 ms sooner or later, over and over, and the device had 7 ms in hand at the least in place of 10.
    static std::size_t part_of(std::size_t engine, std::size_t most) {
        for (std::size_t parts = 1; parts <= engine && parts <= 16; ++parts) {
            if (engine % parts == 0 && engine / parts <= most) return engine / parts;
        }
        return 0;
    }
    // The device alone, in the first format it takes at the mixer's rate, with the period the buffer setting asks for.
    bool start_alone(int buffer) {
        WAVEFORMATEX* mix = nullptr;
        int own_channels = kChannels;
        DWORD own_mask = SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT;
        if (SUCCEEDED(client_->GetMixFormat(&mix))) {
            own_channels = mix->nChannels;
            if (mix->wFormatTag == WAVE_FORMAT_EXTENSIBLE) own_mask = reinterpret_cast<WAVEFORMATEXTENSIBLE*>(mix)->dwChannelMask;
            CoTaskMemFree(mix);
        }
        struct Samples {
            int bytes, valid;
            bool floats;
        };
        static constexpr Samples kSamples[] = {{4, 32, true}, {4, 32, false}, {4, 24, false}, {3, 24, false}, {2, 16, false}};
        WAVEFORMATEXTENSIBLE fmt{};
        bool found = false;
        // Two channels first, then the device's own (some take only theirs alone).
        for (int pass = 0; pass < 2 && !found; ++pass) {
            const int channels = pass == 0 ? kChannels : own_channels;
            const DWORD mask = pass == 0 ? SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT : own_mask;
            if (pass == 1 && channels == kChannels) break;
            for (const Samples& s : kSamples) {
                fmt = extensible(rate_, channels, mask, s.bytes, s.valid, s.floats);
                if (client_->IsFormatSupported(AUDCLNT_SHAREMODE_EXCLUSIVE, &fmt.Format, nullptr) == S_OK) {
                    found = true;
                    break;
                }
            }
        }
        if (!found || !format_of(&fmt.Format, format_)) {
            tell("player: WASAPI: the device takes no format at %d Hz alone: shared instead", rate_);
            return false;
        }
        REFERENCE_TIME standard = 0, shortest = 0;
        client_->GetDevicePeriod(&standard, &shortest);
        REFERENCE_TIME length = buffer == 0 ? shortest : buffer == 1 ? standard : 2 * standard;
        if (length <= 0) length = 100000;
        HRESULT hr = client_->Initialize(AUDCLNT_SHAREMODE_EXCLUSIVE, AUDCLNT_STREAMFLAGS_EVENTCALLBACK, length, length, &fmt.Format, nullptr);
        if (hr == AUDCLNT_E_BUFFER_SIZE_NOT_ALIGNED) {
            // The device's buffer comes in steps of its own: the frames it offered, as a length, on a new client.
            UINT32 aligned = 0;
            client_->GetBufferSize(&aligned);
            length = static_cast<REFERENCE_TIME>(std::llround(1e7 * aligned / rate_));
            hr = activate() ? client_->Initialize(AUDCLNT_SHAREMODE_EXCLUSIVE, AUDCLNT_STREAMFLAGS_EVENTCALLBACK, length, length, &fmt.Format, nullptr)
                            : E_FAIL;
        }
        if (FAILED(hr)) {
            const char* why = hr == AUDCLNT_E_DEVICE_IN_USE ? "another program has it alone"
                              : hr == AUDCLNT_E_EXCLUSIVE_MODE_NOT_ALLOWED ? "Windows' sound settings do not let programs have it alone"
                                                                           : "it refused";
            tell("player: WASAPI: the device cannot be had alone (%s, %#lx): shared instead", why, static_cast<unsigned long>(hr));
            // A failed Initialize leaves the client unusable: shared starts on a new one.
            activate();
            return false;
        }
        exclusive_ = true;
        UINT32 frames = 0;
        client_->GetBufferSize(&frames);
        period_ = frames;
        mode_ = "alone";
        mode_key_ = "exclusive";
        // The device alone plays whole buffers of this size, one an event: its period.
        period_ms_ = 1000.0 * frames / rate_;
        tell("player: WASAPI: the device alone, %d channels of %d-bit %s, %u frames a buffer", format_.channels, format_.valid_bits,
             format_.floats ? "floats" : "integers", frames);
        return true;
    }
    // The low-latency shared mode: the engine's shortest period for the device, in the engine's own format, which must be
    // at the mixer's rate (a later device may mix at another: then the plain shared mode).
    bool start_low() {
        IAudioClient3* low = nullptr;
        if (FAILED(client_->QueryInterface(__uuidof(IAudioClient3), reinterpret_cast<void**>(&low)))) return false;
        WAVEFORMATEX* mix = nullptr;
        bool ok = false;
        UINT32 standard = 0, step = 0, shortest = 0, longest = 0;
        if (SUCCEEDED(low->GetMixFormat(&mix)) && static_cast<int>(mix->nSamplesPerSec) == rate_ && format_of(mix, format_) &&
            SUCCEEDED(low->GetSharedModeEnginePeriod(mix, &standard, &step, &shortest, &longest)) && shortest > 0 && shortest < standard) {
            ok = SUCCEEDED(low->InitializeSharedAudioStream(AUDCLNT_STREAMFLAGS_EVENTCALLBACK, shortest, mix, nullptr));
        }
        if (mix) CoTaskMemFree(mix);
        release(low);
        if (!ok) {
            // No shorter period than the standard one (most drivers' case), or no such mode: the plain shared one, with
            // the low buffer, on a new client.
            tell("player: WASAPI: no low-latency mode for this device: a short shared buffer");
            return false;
        }
        period_ = shortest;
        mode_ = "shared, low latency";
        mode_key_ = "shared-low";
        // The engine's shortest period, which this stream is made in.
        period_ms_ = 1000.0 * shortest / rate_;
        tell("player: WASAPI: low-latency shared mode, %u frames a period (the standard one %u)", shortest, standard);
        return true;
    }
    // The client opened: its event, its buffer and its render client.
    bool ready() {
        event_ = CreateEventW(nullptr, FALSE, FALSE, nullptr);
        client_->SetEventHandle(event_);
        client_->GetBufferSize(&frames_);
        if (FAILED(client_->GetService(__uuidof(IAudioRenderClient), reinterpret_cast<void**>(&render_)))) {
            close();
            return fail("no render client");
        }
        buffer_ms_ = 1000.0 * frames_ / rate_;
        // The device's clock, for the latency's measure: frames counted from this start.
        frames_in_ = 0;
        clock_rate_ = 0;
        if (SUCCEEDED(client_->GetService(__uuidof(IAudioClock), reinterpret_cast<void**>(&clock_))) && FAILED(clock_->GetFrequency(&clock_rate_))) clock_rate_ = 0;
        // What Windows adds after the buffer: the stream's latency where the driver gives it; where it gives none (0), the
        // period the audio engine mixes in, which is what it adds then.
        REFERENCE_TIME latency = 0, engine = 0, shortest = 0;
        client_->GetStreamLatency(&latency);
        if (latency > 0) {
            tell("player: WASAPI: %s, %u frames buffered (%.1f ms), stream latency %.1f ms", mode_, frames_, buffer_ms_.load(), static_cast<double>(latency) / 1e4);
        } else if (SUCCEEDED(client_->GetDevicePeriod(&engine, &shortest)) && engine > 0) {
            tell("player: WASAPI: %s, %u frames buffered (%.1f ms), the audio engine's period %.1f ms (Windows gives no stream latency)", mode_,
                 frames_, buffer_ms_.load(), static_cast<double>(engine) / 1e4);
        } else {
            tell("player: WASAPI: %s, %u frames buffered (%.1f ms)", mode_, frames_, buffer_ms_.load());
        }
        started_ = false;
        event_taken_ = false;
        pending_.clear();
        delay_ = {};
        failed_ = nullptr;
        return true;
    }
    // The device, closed: its client and its event.
    void close() {
        if (client_) client_->Stop();
        release(clock_);
        release(render_);
        release(client_);
        release(device_);
        if (event_) CloseHandle(event_);
        event_ = nullptr;
        started_ = false;
        exclusive_ = false;
        pending_.clear();
    }
    // The device went (unplugged, its format changed, taken by another program alone): closed, asked for again soon,
    // and the frames left this time given their time.
    bool lost(HRESULT hr, std::size_t left) {
        tell("player: WASAPI: the output went (%#lx): opening it again soon", static_cast<unsigned long>(hr));
        close();
        retry_at_ = Clock::now() + kRetry;
        return keep_time(left);
    }
    // As long as `frames` take to play: the mixer's pace without a device.
    bool keep_time(std::size_t frames) {
        std::this_thread::sleep_until(kept_.until(Clock::now(), std::chrono::nanoseconds(static_cast<long long>(frames) * 1000000000 / rate_)));
        return true;
    }
    void begin() {
        client_->Start();
        started_ = true;
        started_at_ = Clock::now();
        // It comes for its sound every period: the engine's for a shared device, where Windows says it.
        supply_.begin(started_at_, period_ms_.load() > 0 ? period_ms_.load() : 10);
        supply_.holds(started_at_, 1000.0 * static_cast<double>(frames_in_) / rate_);
    }
    IMMDeviceEnumerator* devices_ = nullptr;
    Watch* watch_ = nullptr;
    std::shared_ptr<News> news_ = std::make_shared<News>();
    IMMDevice* device_ = nullptr;
    IAudioClient* client_ = nullptr;
    IAudioRenderClient* render_ = nullptr;
    // The device's clock (its position as it plays) and its units a second; the frames written since this start, and
    // when it started; the latency measured since the last look (take_latency, from another thread too).
    IAudioClock* clock_ = nullptr;
    UINT64 clock_rate_ = 0, frames_in_ = 0;
    Clock::time_point started_at_{};
    // The delay's course since this start, and when it was measured last.
    Delay delay_;
    Clock::time_point measured_at_{};
    std::mutex latency_lock_;
    Latency latency_;
    HANDLE event_ = nullptr;
    // The device's event for the last buffer alone came in wait_room, before the next was mixed.
    bool event_taken_ = false;
    // The device's buffer in frames, and the frames the output takes at a time as it was opened last (0: any number), which the
    // mixer then makes (Output::period).
    UINT32 frames_ = 0;
    std::size_t period_ = 0;
    // What the device has to play and when it comes for more, and the times it did not find it.
    Supply supply_;
    std::atomic<std::uint64_t> gaps_{0};
    // The device's format, and how it is had: alone, or shared (low latency or not), for the log.
    Format format_;
    bool exclusive_ = false;
    const char* mode_ = "shared";
    // The same for the result file (Output::mode), and the period the device's sound is made in: set on the mixer's
    // thread at a (re)start, read by the reporter's.
    std::atomic<const char*> mode_key_{"none"};
    std::atomic<double> period_ms_{0};
    // The first frames for a device that is not the first one (write).
    std::vector<float> whole_;
    // Alone: the mixer's frames not yet in a whole buffer.
    std::vector<float> pending_;
    int rate_ = 48000;
    // The device's buffer in milliseconds: set at a (re)start, read by the reporter's thread too.
    std::atomic<double> buffer_ms_{20};
    bool started_ = false, thread_ready_ = false, named_missing_logged_ = false;
    // Why the device could not be opened, as said last.
    const char* failed_ = nullptr;
    Clock::time_point retry_at_{};
    // The sound's time while there is no device (keep_time).
    KeptTime kept_;
};

// A JSON string's contents for `s`: quotes, backslashes and control characters escaped.
std::string json_text(const std::string& s) {
    std::string out;
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') {
            out += '\\';
            out += static_cast<char>(c);
        } else if (c < 0x20) {
            char buf[8];
            std::snprintf(buf, sizeof buf, "\\u%04x", c);
            out += buf;
        } else {
            out += static_cast<char>(c);
        }
    }
    return out;
}

}  // namespace

std::string list_devices() {
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    IMMDeviceEnumerator* devices = nullptr;
    if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, __uuidof(IMMDeviceEnumerator), reinterpret_cast<void**>(&devices))))
        return "";
    // Windows' default output, to mark it.
    std::string fallback;
    IMMDevice* standard = nullptr;
    if (SUCCEEDED(devices->GetDefaultAudioEndpoint(eRender, eConsole, &standard))) {
        LPWSTR id = nullptr;
        if (SUCCEEDED(standard->GetId(&id))) {
            fallback = narrow(id);
            CoTaskMemFree(id);
        }
        release(standard);
    }
    std::string out;
    IMMDeviceCollection* all = nullptr;
    UINT count = 0;
    if (SUCCEEDED(devices->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &all)) && SUCCEEDED(all->GetCount(&count))) {
        for (UINT i = 0; i < count; ++i) {
            IMMDevice* device = nullptr;
            if (FAILED(all->Item(i, &device))) continue;
            LPWSTR wid = nullptr;
            std::string id, name;
            if (SUCCEEDED(device->GetId(&wid))) {
                id = narrow(wid);
                CoTaskMemFree(wid);
            }
            IPropertyStore* props = nullptr;
            if (SUCCEEDED(device->OpenPropertyStore(STGM_READ, &props))) {
                PROPVARIANT v;
                PropVariantInit(&v);
                if (SUCCEEDED(props->GetValue(kFriendlyName, &v)) && v.vt == VT_LPWSTR) name = narrow(v.pwszVal);
                PropVariantClear(&v);
                release(props);
            }
            release(device);
            if (id.empty()) continue;
            out += "{\"id\": \"" + json_text(id) + "\", \"name\": \"" + json_text(name.empty() ? id : name) + "\", \"default\": " +
                   (id == fallback ? "true" : "false") + "}\n";
        }
    }
    release(all);
    release(devices);
    return out;
}

void hurry_this_thread() {
    thread_local bool done = false;
    if (done) return;
    done = true;
    // Windows' own class for sound's threads, the mixer's too; it ends with the thread.
    DWORD task = 0;
    AvSetMmThreadCharacteristicsW(L"Pro Audio", &task);
}

// An event, and a timer of the kind that keeps its time whatever the system's own does (Windows 10 1803 and later; before that,
// the system's).
struct Bell::Own {
    HANDLE word = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    HANDLE timer = CreateWaitableTimerExW(nullptr, nullptr, 0x00000002 /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */, TIMER_ALL_ACCESS);
    Own() {
        if (!timer) timer = CreateWaitableTimerExW(nullptr, nullptr, 0, TIMER_ALL_ACCESS);
    }
    ~Own() {
        if (word) CloseHandle(word);
        if (timer) CloseHandle(timer);
    }
};
Bell::Bell() : own_(std::make_unique<Own>()) {}
Bell::~Bell() = default;
void Bell::ring() { SetEvent(own_->word); }
void Bell::wait(std::chrono::steady_clock::time_point until) {
    const auto left = std::chrono::duration_cast<std::chrono::nanoseconds>(until - std::chrono::steady_clock::now()).count();
    if (left <= 0) return;
    // In 100 nanoseconds from now, below zero as Windows wants it. Setting it again takes back what an earlier wait left of it.
    LARGE_INTEGER due{};
    due.QuadPart = -std::max<LONGLONG>(left / 100, 1);
    const HANDLE both[] = {own_->word, own_->timer};
    const bool set = SetWaitableTimer(own_->timer, &due, 0, nullptr, nullptr, FALSE);
    WaitForMultipleObjects(set ? 2 : 1, both, FALSE, static_cast<DWORD>(left / 1000000) + (set ? 50 : 1));
}

std::unique_ptr<Output> open_wasapi(int rate) {
    auto out = std::make_unique<Wasapi>();
    if (!out->open(rate)) return nullptr;
    return out;
}

// No PulseAudio on Windows: the mixer asks for it by name only on Linux.
std::unique_ptr<Output> open_pulse(int) { return nullptr; }

}  // namespace player::audio
