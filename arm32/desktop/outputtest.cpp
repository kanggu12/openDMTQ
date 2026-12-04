// The tests of the sound output on Windows (output_wasapi.cpp) and the mixer before it, on sound devices that are made up here:
// one that shares its sound in periods of 10 ms, one with a low-latency mode of 128 frames, one that can be had alone, one that
// Windows mixes at 44,100 Hz. Each takes a period of its sound when its own clock says so, like a real one, notes what was not
// there, and keeps what it played, so that what is heard is looked at itself. No real device is opened and nothing is heard.
//
// What is looked at is the player and not the computer: one that takes its processors away for a moment, as a virtual one on a
// shared host does all the time, leaves any device of 3 ms without sound, whatever plays to it. So the clock of a made-up device
// stands still while its own thread, or the player's that it has told to write, has no processor, and goes on from there. A
// player that waits while the device wants sound is as late as ever.
//
// The output's file is included here with its door to Windows' devices, CoCreateInstance, led to the made-up ones, and its waits
// for a device's event through the test, which sees there when the player's thread is back.
#include <windows.h>

#include <audioclient.h>
#include <avrt.h>
#include <ksmedia.h>
#include <mmdeviceapi.h>
#include <propidl.h>
#include <propsys.h>

#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include "jvm.h"

HRESULT WINAPI made_up_devices(REFCLSID, LPUNKNOWN, DWORD, REFIID, LPVOID* out);
DWORD WINAPI wait_for_device(HANDLE event, DWORD ms);
#define CoCreateInstance made_up_devices
#define WaitForSingleObject wait_for_device
#include "output_wasapi.cpp"
#undef WaitForSingleObject
#undef CoCreateInstance

namespace {

using Clock = std::chrono::steady_clock;

int checks = 0, failed = 0;
void check(bool ok, const char* what) {
    ++checks;
    if (!ok) ++failed;
    std::printf("%s %s\n", ok ? "ok  " : "FAIL", what);
    std::fflush(stdout);
}
void wait_ms(int ms) { std::this_thread::sleep_for(std::chrono::milliseconds(ms)); }
// Until another thread has taken up what it was asked for (and left 0 there).
void taken_up(const std::atomic<int>& asked) {
    for (int i = 0; i < 1000 && asked; ++i) wait_ms(5);
}

// A sound device: the rate Windows mixes it at, the periods of its audio engine in frames, whether a program may have it alone.
struct Device {
    Device(const char* name, int its_rate, int its_standard, int its_shortest, bool can_be_alone = false)
        : what(name), rate(its_rate), standard(its_standard), shortest(its_shortest), alone(can_be_alone) {}
    const char* const what;
    const int rate, standard, shortest;
    const bool alone;
    // Its shortest buffer alone, in frames; the usual one is the engine's period.
    const int alone_shortest = 144;
    // Another program has it alone now.
    std::atomic<bool> in_use{false};
    // What it was asked for that a real one refuses (a write past its buffer, half a buffer alone).
    std::atomic<int> refused{0};
    // Its periods, those that found too little, and the moments these came in: several in a row are one to who listens.
    std::atomic<int> periods{0}, short_periods{0}, moments{0};
    // How often its clock stood still, on a computer too busy for the test's threads: the player may take that for a gap, as a
    // real device's that comes that late is one.
    std::atomic<int> late{0};
    // How long a period is of the stream that is open to it, in milliseconds.
    std::atomic<double> period_ms{0};
    // What it played, the left side, silence where nothing was there, and what it had left after each period.
    std::mutex lock;
    std::vector<float> played;
    std::vector<std::size_t> left;
    void forget() {
        std::lock_guard<std::mutex> l(lock);
        played.clear();
        left.clear();
        periods = short_periods = moments = late = 0;
    }
};

Device g_plain{"a shared device", 48000, 480, 480};
Device g_low{"a device with a low-latency mode of 128 frames", 48000, 480, 128};
Device g_alone{"a device had alone", 48000, 480, 480, true};
Device g_cd{"a device at 44,100 Hz", 44100, 441, 441};
// Windows' default output (null: none), and who wants to hear of a change.
std::atomic<Device*> g_default{nullptr};
std::atomic<IMMNotificationClient*> g_watch{nullptr};

// COM's counting, for each of the classes below.
template <class I>
struct Counted : I {
    std::atomic<ULONG> refs{1};
    virtual ~Counted() = default;
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
    ULONG STDMETHODCALLTYPE Release() override {
        const ULONG n = --refs;
        if (!n) delete this;
        return n;
    }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID, void** out) override {
        *out = nullptr;
        return E_NOINTERFACE;
    }
};

std::int64_t now_ns() { return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count(); }

// The stream that is open: the player has one at a time.
struct Client;
std::atomic<Client*> g_client{nullptr};

// A stream to a device: the frames in it, and the thread that is the device's clock.
struct Client final : Counted<IAudioClient3> {
    Device& device;
    std::mutex lock;
    std::vector<float> in;      // what is in and not taken, the left side
    std::vector<BYTE> room;     // where GetBuffer lets the output write
    int frames = 0, period = 0, rate = 0, bytes = 8;
    bool alone = false, was_short = false;
    std::atomic<bool> over{false};
    std::uint64_t position = 0;
    HANDLE event = nullptr;
    std::thread engine;
    // The player's thread waits for the event, and the event was set (at `told_at`) and has not brought it back yet.
    std::atomic<bool> waiting{false}, told{false};
    std::atomic<std::int64_t> told_at{0};
    // How long it took to be back, in nanoseconds, where that was long: the clock stood still for as long.
    std::atomic<std::int64_t> stood{0};

    explicit Client(Device& d) : device(d) {}
    ~Client() override {
        Stop();
        Client* me = this;
        g_client.compare_exchange_strong(me, nullptr);
    }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** out) override {
        if (iid != __uuidof(IAudioClient3)) return Counted::QueryInterface(iid, out);
        *out = static_cast<IAudioClient3*>(this);
        AddRef();
        return S_OK;
    }
    void opened(const WAVEFORMATEX* w, int its_period, int its_frames) {
        rate = static_cast<int>(w->nSamplesPerSec);
        bytes = w->nBlockAlign;
        period = its_period;
        frames = its_frames;
        room.resize(static_cast<std::size_t>(frames * bytes));
        device.period_ms = 1000.0 * period / rate;
    }
    HRESULT STDMETHODCALLTYPE Initialize(AUDCLNT_SHAREMODE mode, DWORD, REFERENCE_TIME length, REFERENCE_TIME, const WAVEFORMATEX* w, LPCGUID) override {
        const int asked = static_cast<int>(std::llround(static_cast<double>(length) * w->nSamplesPerSec / 1e7));
        if (mode == AUDCLNT_SHAREMODE_EXCLUSIVE) {
            if (!device.alone) return AUDCLNT_E_EXCLUSIVE_MODE_NOT_ALLOWED;
            if (device.in_use.load()) return AUDCLNT_E_DEVICE_IN_USE;
            alone = true;
            opened(w, asked, asked);
        } else {
            // The engine's period at the stream's rate; the length asked for, two periods and a bit at least, as Windows gives it.
            const int its = static_cast<int>(static_cast<std::int64_t>(device.standard) * w->nSamplesPerSec / device.rate);
            opened(w, its, std::max(asked, its * 22 / 10));
        }
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE InitializeSharedAudioStream(DWORD, UINT32 asked, const WAVEFORMATEX* w, LPCGUID) override {
        // As much room as a real device gave: 2956 frames for a period of 1344.
        opened(w, static_cast<int>(asked), static_cast<int>(asked) * 22 / 10);
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetSharedModeEnginePeriod(const WAVEFORMATEX*, UINT32* standard, UINT32* step, UINT32* shortest, UINT32* longest) override {
        *standard = *longest = static_cast<UINT32>(device.standard);
        *step = 32;
        *shortest = static_cast<UINT32>(device.shortest);
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetMixFormat(WAVEFORMATEX** out) override {
        auto* w = static_cast<WAVEFORMATEXTENSIBLE*>(CoTaskMemAlloc(sizeof(WAVEFORMATEXTENSIBLE)));
        *w = player::audio::extensible(device.rate, 2, SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT, 4, 32, true);
        *out = &w->Format;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE IsFormatSupported(AUDCLNT_SHAREMODE, const WAVEFORMATEX* w, WAVEFORMATEX**) override {
        // Alone it takes 16-bit samples, as most do, and no other rate.
        return device.alone && w->wBitsPerSample == 16 && static_cast<int>(w->nSamplesPerSec) == device.rate ? S_OK : AUDCLNT_E_UNSUPPORTED_FORMAT;
    }
    HRESULT STDMETHODCALLTYPE GetDevicePeriod(REFERENCE_TIME* standard, REFERENCE_TIME* shortest) override {
        *standard = 10000000LL * device.standard / device.rate;
        *shortest = 10000000LL * device.alone_shortest / device.rate;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetBufferSize(UINT32* n) override {
        *n = static_cast<UINT32>(frames);
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetStreamLatency(REFERENCE_TIME* t) override {
        *t = 0;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetCurrentPadding(UINT32* n) override {
        std::lock_guard<std::mutex> l(lock);
        *n = static_cast<UINT32>(alone ? static_cast<std::size_t>(frames) : in.size());
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE SetEventHandle(HANDLE h) override {
        event = h;
        g_client = this;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE Start() override {
        engine = std::thread([this] { play(); });
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE Stop() override {
        {
            std::lock_guard<std::mutex> l(lock);
            over = true;
        }
        if (engine.joinable()) engine.join();
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE Reset() override { return S_OK; }
    HRESULT STDMETHODCALLTYPE GetService(REFIID iid, void** out) override;
    HRESULT STDMETHODCALLTYPE IsOffloadCapable(AUDIO_STREAM_CATEGORY, BOOL*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE SetClientProperties(const AudioClientProperties*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE GetBufferSizeLimits(const WAVEFORMATEX*, BOOL, REFERENCE_TIME*, REFERENCE_TIME*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE GetCurrentSharedModeEnginePeriod(WAVEFORMATEX**, UINT32*) override { return E_NOTIMPL; }

    // Until `due`, by a timer that keeps its time without the system's being made finer, which would be the player's too: it does not
    // ask for that, and what its own waits do with the timer as it is belongs to what is looked at. The last of it awake.
    static void wait_until(HANDLE timer, Clock::time_point due) {
        for (;;) {
            const std::int64_t left = std::chrono::duration_cast<std::chrono::nanoseconds>(due - Clock::now()).count() - 500000;
            if (left <= 0) break;
            LARGE_INTEGER then{};
            then.QuadPart = -std::max<std::int64_t>(left / 100, 1);
            if (timer && SetWaitableTimer(timer, &then, 0, nullptr, nullptr, FALSE)) WaitForSingleObject(timer, 50);
            else wait_ms(1);
        }
        while (Clock::now() < due) std::this_thread::yield();
    }
    // The device's clock: a period taken each time one is over, and the output told.
    void play() {
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
        HANDLE timer = CreateWaitableTimerExW(nullptr, nullptr, 0x00000002 /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */, TIMER_ALL_ACCESS);
        const auto length = std::chrono::nanoseconds(1000000000LL * period / rate);
        Clock::time_point due = Clock::now() + length;
        for (;;) {
            wait_until(timer, due);
            // The player's thread was told of the last period and has had no processor since: it has its time when it is back.
            while (waiting && told && !over) wait_until(timer, Clock::now() + std::chrono::milliseconds(1));
            if (const std::int64_t for_it = stood.exchange(0)) {
                due = std::max(due + std::chrono::nanoseconds(for_it), Clock::now());
                ++device.late;
                continue;
            }
            // This thread had none itself: its periods are not taken one upon the other for it.
            if (Clock::now() - due > length / 2) {
                due = Clock::now();
                ++device.late;
            }
            {
                std::lock_guard<std::mutex> l(lock);
                if (over) break;
                const std::size_t got = std::min(in.size(), static_cast<std::size_t>(period));
                const bool lacking = got < static_cast<std::size_t>(period);
                {
                    std::lock_guard<std::mutex> d(device.lock);
                    device.played.insert(device.played.end(), in.begin(), in.begin() + static_cast<std::ptrdiff_t>(got));
                    device.played.resize(device.played.size() + static_cast<std::size_t>(period) - got, 0.0f);
                }
                in.erase(in.begin(), in.begin() + static_cast<std::ptrdiff_t>(got));
                {
                    std::lock_guard<std::mutex> d(device.lock);
                    device.left.push_back(in.size());
                }
                // Alone its clock goes on over what was not there; a shared stream's stands still with the stream.
                position += alone ? static_cast<std::uint64_t>(period) : got;
                ++device.periods;
                if (lacking) ++device.short_periods;
                if (lacking && !was_short) ++device.moments;
                was_short = lacking;
            }
            told_at = now_ns();
            told = true;
            if (event) SetEvent(event);
            due += length;
        }
        if (timer) CloseHandle(timer);
    }
};

struct Render final : Counted<IAudioRenderClient> {
    Client* client;
    explicit Render(Client* c) : client(c) { c->AddRef(); }
    ~Render() override { client->Release(); }
    HRESULT STDMETHODCALLTYPE GetBuffer(UINT32 n, BYTE** out) override {
        std::lock_guard<std::mutex> l(client->lock);
        const std::size_t whole = static_cast<std::size_t>(client->frames);
        // Alone: whole buffers, two of them at the most. Shared: what there is room for.
        if (client->alone ? n != whole || client->in.size() > whole : client->in.size() + n > whole) {
            ++client->device.refused;
            return AUDCLNT_E_BUFFER_TOO_LARGE;
        }
        *out = client->room.data();
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE ReleaseBuffer(UINT32 n, DWORD) override {
        std::lock_guard<std::mutex> l(client->lock);
        for (UINT32 i = 0; i < n; ++i) {
            const BYTE* at = client->room.data() + static_cast<std::size_t>(i) * static_cast<std::size_t>(client->bytes);
            // Two channels of floats, or of 16 bits alone: the left one.
            float v;
            if (client->bytes == 4) v = static_cast<float>(static_cast<std::int16_t>(at[0] | at[1] << 8)) / 32767.0f;
            else std::memcpy(&v, at, 4);
            client->in.push_back(v);
        }
        return S_OK;
    }
};

struct DeviceClock final : Counted<IAudioClock> {
    Client* client;
    explicit DeviceClock(Client* c) : client(c) { c->AddRef(); }
    ~DeviceClock() override { client->Release(); }
    HRESULT STDMETHODCALLTYPE GetFrequency(UINT64* f) override {
        *f = static_cast<UINT64>(client->rate);
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetPosition(UINT64* position, UINT64* at) override {
        std::lock_guard<std::mutex> l(client->lock);
        *position = client->position;
        *at = 0;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetCharacteristics(DWORD*) override { return E_NOTIMPL; }
};

HRESULT STDMETHODCALLTYPE Client::GetService(REFIID iid, void** out) {
    if (iid == __uuidof(IAudioRenderClient)) *out = new Render(this);
    else if (iid == __uuidof(IAudioClock)) *out = new DeviceClock(this);
    else return E_NOINTERFACE;
    return S_OK;
}

struct Endpoint final : Counted<IMMDevice> {
    Device& device;
    explicit Endpoint(Device& d) : device(d) {}
    HRESULT STDMETHODCALLTYPE Activate(REFIID, DWORD, PROPVARIANT*, void** out) override {
        *out = static_cast<IAudioClient*>(new Client(device));
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE OpenPropertyStore(DWORD, IPropertyStore**) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE GetId(LPWSTR*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE GetState(DWORD* state) override {
        *state = DEVICE_STATE_ACTIVE;
        return S_OK;
    }
};

struct Enumerator final : Counted<IMMDeviceEnumerator> {
    HRESULT STDMETHODCALLTYPE EnumAudioEndpoints(EDataFlow, DWORD, IMMDeviceCollection**) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE GetDefaultAudioEndpoint(EDataFlow, ERole, IMMDevice** out) override {
        Device* now = g_default.load();
        if (!now) return E_FAIL;
        *out = new Endpoint(*now);
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetDevice(LPCWSTR, IMMDevice**) override { return E_FAIL; }
    HRESULT STDMETHODCALLTYPE RegisterEndpointNotificationCallback(IMMNotificationClient* c) override {
        g_watch = c;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE UnregisterEndpointNotificationCallback(IMMNotificationClient*) override {
        g_watch = nullptr;
        return S_OK;
    }
};

// Windows' default output from now on, and Windows saying so.
void change(Device& to) {
    g_default = &to;
    if (IMMNotificationClient* w = g_watch.load()) w->OnDefaultDeviceChanged(eRender, eConsole, L"");
}

// How long the log takes for a line, where a test has it slow: a disk may, and a reader of the player's output. (Two tenths of a
// second is what a shared computer took for one.)
std::atomic<int> g_log_ms{0};
void log_line(const char* line) {
    if (const int ms = g_log_ms) wait_ms(ms);
    std::fprintf(stderr, "%s\n", line);
}

using namespace player::audio;

// The game's OpenAL: a tone in blocks of 5 ms at 44,100 Hz into a buffer of one block, the next made at once.
constexpr int kRate = 44100, kBlock = 220;
constexpr double kTone = 441.0;
class Game {
public:
    explicit Game(Mixer& mixer) : mixer_(mixer), stream_(mixer.open(kRate, 2, Encoding::F32, kBlock, "AudioTrack 1")) {
        stream_->play();
        thread_ = std::thread([this] {
            hurry_this_thread();
            std::vector<float> block(kBlock * 2);
            for (std::uint64_t at = 0; on_.load();) {
                for (int i = 0; i < kBlock; ++i, ++at)
                    block[static_cast<std::size_t>(i) * 2] = block[static_cast<std::size_t>(i) * 2 + 1] = static_cast<float>(0.4 * std::sin(2 * 3.14159265358979 * kTone * static_cast<double>(at) / kRate));
                if (const int ms = late_.exchange(0)) wait_ms(ms);
                stream_->write(block.data(), kBlock);
            }
        });
    }
    ~Game() {
        on_ = false;
        mixer_.close(stream_);
        thread_.join();
    }
    const Stream& stream() const { return *stream_; }
    // Its next block comes this much late, as on a computer that had something else to do.
    void late(int ms) {
        late_ = ms;
        taken_up(late_);
    }

private:
    Mixer& mixer_;
    std::shared_ptr<Stream> stream_;
    std::atomic<bool> on_{true};
    std::atomic<int> late_{0};
    std::thread thread_;
};

// The breaks in what a device played: a tone's every sample follows from the two before it, whatever its beginning; one that does
// not is a break. Those within a twentieth of a second are one.
int breaks(Device& d, int rate) {
    std::lock_guard<std::mutex> l(d.lock);
    const double next = 2 * std::cos(2 * 3.14159265358979 * kTone / rate);
    int found = 0;
    std::size_t last = 0;
    for (std::size_t i = 2; i < d.played.size(); ++i) {
        const double off = static_cast<double>(d.played[i]) - next * static_cast<double>(d.played[i - 1]) + static_cast<double>(d.played[i - 2]);
        if (std::fabs(off) < 0.002) continue;
        if (!found || i - last > static_cast<std::size_t>(rate) / 20) ++found;
        last = i;
    }
    return found;
}

// What a device had left after a period, in milliseconds: the least but for one period in four, which a busy computer may have.
double in_hand_ms(Device& d, int rate) {
    std::lock_guard<std::mutex> l(d.lock);
    if (d.left.empty()) return 0;
    std::vector<std::size_t> left = d.left;
    std::nth_element(left.begin(), left.begin() + static_cast<std::ptrdiff_t>(left.size() / 4), left.end());
    return 1000.0 * static_cast<double>(left[left.size() / 4]) / rate;
}

// How fast the tone went by in what a device played, 1 for as fast as the game made it: from the time twenty of its waves took,
// the one in the middle of all such times, so that a break leaves it as it is.
double speed(Device& d, int rate) {
    std::lock_guard<std::mutex> l(d.lock);
    // Where it goes up through zero, between two samples.
    std::vector<double> ups;
    for (std::size_t i = 1; i < d.played.size(); ++i) {
        const double a = d.played[i - 1], b = d.played[i];
        if (a < 0 && b >= 0) ups.push_back(static_cast<double>(i - 1) + a / (a - b));
    }
    std::vector<double> took;
    for (std::size_t i = 20; i < ups.size(); ++i) took.push_back(ups[i] - ups[i - 20]);
    if (took.empty()) return 0;
    std::nth_element(took.begin(), took.begin() + static_cast<std::ptrdiff_t>(took.size() / 2), took.end());
    return 20.0 * rate / took[took.size() / 2] / kTone;
}

int number(const std::string& result, const char* key) {
    const std::size_t at = result.find(std::string("\n") + key + "=");
    return at == std::string::npos ? -1 : std::atoi(result.c_str() + at + std::strlen(key) + 2);
}
std::string word(const std::string& result, const char* key) {
    const std::size_t at = result.find(std::string("\n") + key + "=");
    if (at == std::string::npos) return "";
    const std::size_t from = at + std::strlen(key) + 2;
    return result.substr(from, result.find('\n', from) - from);
}

// Until a device has played `ms` more of its own time, which a busy computer makes longer than that, `meanwhile` called all the
// time; whether it did in 20 s.
bool plays_on(Device& d, int ms, const std::function<void()>& meanwhile = [] {}) {
    const int from = d.periods.load();
    const auto there = [&] { return (d.periods.load() - from) * d.period_ms.load() >= ms; };
    for (const Clock::time_point since = Clock::now(); !there() && Clock::now() - since < std::chrono::seconds(20);) {
        meanwhile();
        wait_ms(5);
    }
    return there();
}

// A device found its periods: one in twenty short at the most, and one more for ten times its clock stood still, as a computer that
// takes its processors away so often does it in the middle of the player's work too. What is wrong with a player has half of them.
bool finds_its_sound(const Device& d) { return d.short_periods.load() <= d.periods.load() / 20 + d.late.load() / 10; }

// How the settings ask for the device.
void ask(int buffer, bool alone) {
    options().buffer = buffer;
    options().exclusive = alone;
}

// The broadcast's place in the mixer, on its thread: where a test keeps the mixer away from its device for a moment of the device's.
std::atomic<int> g_hold_ms{0};
void hold(const float*, std::size_t, int) {
    if (const int ms = g_hold_ms.exchange(0)) plays_on(*g_default.load(), ms);
}

}  // namespace

HRESULT WINAPI made_up_devices(REFCLSID, LPUNKNOWN, DWORD, REFIID, LPVOID* out) {
    *out = new Enumerator;
    return S_OK;
}

// The output's wait for its device's event. A wait that is over long before its thread is back says that the computer had no
// processor for it: the player can do nothing for that, and the device's clock is told how long it was. What is over is known from
// the event alone: a player that waits for anything else, or asks for a period late, gets no time for it.
DWORD WINAPI wait_for_device(HANDLE event, DWORD ms) {
    Client* c = g_client.load();
    if (!c || c->event != event) return WaitForSingleObject(event, ms);
    const std::int64_t since = now_ns();
    c->waiting = true;
    const DWORD got = WaitForSingleObject(event, ms);
    if (got == WAIT_OBJECT_0 && c->told) {
        const std::int64_t took = now_ns() - std::max(since, c->told_at.load());
        if (took > 250000000LL * c->period / c->rate) c->stood += took;
        c->told = false;
    }
    c->waiting = false;
    return got;
}

int main(int argc, char** argv) {
    char what[500];
    jvm::set_log_sink(log_line);
    // What this computer is, for who reads of a failure: its processors, and whether Windows gives the sound's threads their place.
    std::thread([] {
        DWORD task = 0;
        const HANDLE place = AvSetMmThreadCharacteristicsW(L"Pro Audio", &task);
        std::printf("     %u processors, %s\n", std::thread::hardware_concurrency(), place ? "the sound's threads before the others" : "no place of their own for the sound's threads");
    }).join();
    // One part alone when it is named: ways, change, clock, none.
    const auto part = [&](const char* name) { return argc < 2 || std::strcmp(argv[1], name) == 0; };

    // Each way of having a device: what comes out is whole, and the player counts the gaps there are. Its count is held against the
    // device's own, which is what it is for, with one more or less at the ends of the time looked at, and one for each time the
    // device's clock stood still: to the player that is a device that came late for its sound. A tenth of the periods more is what a
    // busy computer adds to that; a count that is wrong has half of them.
    struct Way {
        Device* device;
        int buffer;
        const char* mode;
    };
    for (const Way& way : {Way{&g_plain, 1, "shared"}, Way{&g_plain, 2, "shared"}, Way{&g_plain, 0, "shared"}, Way{&g_cd, 1, "shared"}, Way{&g_low, 0, "shared-low"},
                           Way{&g_alone, 0, "exclusive"}, Way{&g_alone, 1, "exclusive"}, Way{&g_alone, 2, "exclusive"}}) {
        if (!part("ways")) break;
        g_default = way.device;
        ask(way.buffer, way.device == &g_alone);
        set_mix_tap(&hold);
        way.device->forget();
        Mixer mixer(open_wasapi(48000));
        {
            Game game(mixer);
            plays_on(*way.device, 500);
            // The beginning of the tone is no break of it.
            const int began_gaps = number(mixer.result(), "gaps"), began = way.device->moments.load();
            way.device->forget();
            plays_on(*way.device, 2000);
            const std::string result = mixer.result();
            const int gaps = number(result, "gaps") - began_gaps, moments = way.device->moments.load(), late = way.device->late.load(), rate = way.device->rate;
            // Shared, a period of the device's own is there when it has taken one, at every one of them.
            const double in_hand = in_hand_ms(*way.device, rate), want = way.device == &g_alone || way.device == &g_low ? 0 : 1000.0 * way.device->standard / rate - 0.05;
            std::snprintf(what, sizeof what, "%s, buffer %d, for 2 s: %d of its %d periods short, %.1f ms in hand after one, %d breaks in what it played, %d gaps counted (%d by the device, its clock stood still %d times; %d and %d at its beginning), %s ms out",
                          way.device->what, way.buffer, way.device->short_periods.load(), way.device->periods.load(), in_hand, breaks(*way.device, rate), gaps, moments, late,
                          began_gaps, began, word(result, "latency_ms").c_str());
            check(word(result, "mode") == way.mode && way.device->refused == 0 && gaps >= moments - moments / 4 - 1 && gaps <= moments + late + 1 + way.device->periods.load() / 10 &&
                      finds_its_sound(*way.device) && in_hand >= want,
                  what);
            // The mixer kept away three times for longer than any buffer lasts: three gaps more, whatever the device is had as.
            const int before = number(mixer.result(), "gaps");
            way.device->forget();
            for (int i = 0; i < 3; ++i) {
                g_hold_ms = 130;
                taken_up(g_hold_ms);
                plays_on(*way.device, 400);
            }
            const int more = number(mixer.result(), "gaps") - before, there = way.device->moments.load(), slow = way.device->late.load(), heard = breaks(*way.device, rate);
            std::snprintf(what, sizeof what, "the mixer away from it three times: %d gaps more, %d by the device, %d places where what it played breaks off or begins (want 3, 3 and 6, or a few more on a busy computer)", more, there, heard);
            check(more >= 3 && more <= there + slow + 1 + way.device->periods.load() / 10 && there >= 3 && heard >= 3, what);
            // The game's own sound late by 60 ms, five times: a hole in that sound, and nothing else of it. The mixer waits for a late
            // block as long as the device has sound for, and no longer: the device finds every period.
            // Where it does not, five times more and at the most twice: the end of that wait may be the one moment the computer has no
            // processor for it, but not most times again and again.
            std::uint64_t behind = 0;
            int dry = 0, own = 0, rounds = 0;
            do {
                way.device->forget();
                behind = game.stream().underruns();
                for (int i = 0; i < 5; ++i) {
                    game.late(60);
                    plays_on(*way.device, 200);
                }
                dry = way.device->moments.load();
                own = way.device->late.load();
            } while (dry > 2 && ++rounds < 3);
            std::snprintf(what, sizeof what, "the game's sound late by 60 ms five times: %d of its periods short, and the device without sound %d times (want 0, or 2 on a busy computer; its clock stood still %d times; %d times more before that)",
                          static_cast<int>(game.stream().underruns() - behind), dry, own, std::min(rounds, 2));
            check(game.stream().underruns() - behind >= 5 && dry <= 2, what);
        }
        set_mix_tap(nullptr);
    }

    // Windows' output changes in a song, between devices that take their sound in other periods. A mixer that went on in the first
    // one's 5 ms filled a buffer of 5.9 ms only once it was nearly empty, and half of the periods found too little. The device finds
    // them from its first one on, however slow the log is: the player has lines for it as it changes, and wrote them in between.
    if (part("change")) {
        g_default = &g_plain;
        ask(0, false);
        Mixer mixer(open_wasapi(48000));
        Game game(mixer);
        wait_ms(500);
        for (Device* to : {&g_low, &g_plain, &g_low}) {
            to->forget();
            g_log_ms = 200;
            change(*to);
            const bool heard = plays_on(*to, 700);
            const bool begins = finds_its_sound(*to);
            const int at_first = to->short_periods.load();
            // After one period the next is there already, as on a device that is the first.
            const double in_hand = in_hand_ms(*to, to->rate), wants = to->period_ms;
            to->forget();
            const bool on = plays_on(*to, 1500);
            g_log_ms = 0;
            std::snprintf(what, sizeof what, "Windows' output changed to %s: %.2f ms in hand after one of its periods (want %.2f), %d periods short in the first 0.7 s, then %d of %d in 1.5 s (want one in twenty at most; its clock stood still %d times), as %s",
                          to->what, in_hand, wants, at_first, to->short_periods.load(), to->periods.load(), to->late.load(), word(mixer.result(), "mode").c_str());
            check(heard && in_hand > wants - 0.01 && begins && on && finds_its_sound(*to), what);
        }
    }
    // A device another program has alone, and gives back: shared first, then had alone, whose buffers are whole ones of its own.
    if (part("change")) {
        g_default = &g_alone;
        g_alone.in_use = true;
        ask(0, true);
        Mixer mixer(open_wasapi(48000));
        Game game(mixer);
        wait_ms(500);
        const std::string before = word(mixer.result(), "mode");
        g_alone.in_use = false;
        g_log_ms = 200;
        change(g_alone);
        // What it played shared is behind it when it is had alone.
        for (int i = 0; i < 2000 && word(mixer.result(), "mode") != "exclusive"; ++i) wait_ms(1);
        g_alone.forget();
        const bool heard = plays_on(g_alone, 700);
        const bool begins = finds_its_sound(g_alone);
        const int at_first = g_alone.short_periods.load();
        g_alone.forget();
        const bool on = plays_on(g_alone, 1500);
        g_log_ms = 0;
        std::snprintf(what, sizeof what, "a device shared as another program had it, then had alone with 3 ms a buffer: %s, then %s; %d periods short in the first 0.7 s, then %d of %d (want one in twenty at most; its clock stood still %d times)",
                      before.c_str(), word(mixer.result(), "mode").c_str(), at_first, g_alone.short_periods.load(), g_alone.periods.load(), g_alone.late.load());
        check(before == "shared" && word(mixer.result(), "mode") == "exclusive" && heard && begins && on &&
                  finds_its_sound(g_alone) && g_alone.refused == 0,
              what);
    }

    // The music held to its song's clock (set_hurry) on each rate Windows mixes at: 44,100 Hz is the game's own, and what is
    // copied goes by at no other speed. From a copy into the faster sound and back there is no step.
    for (Device* d : {&g_plain, &g_cd}) {
        if (!part("clock")) break;
        g_default = d;
        ask(1, false);
        Mixer mixer(open_wasapi(48000));
        Game game(mixer);
        // The beginning of the tone is no break of it.
        plays_on(*d, 500);
        d->forget();
        plays_on(*d, 500);
        const double as_it_is = speed(*d, d->rate);
        // Said again at each look, as a song's is. Two thousandths a second towards it, then as fast as asked.
        const auto ask_for = [d](double part, int ms) { plays_on(*d, ms, [part] { set_hurry(part); }); };
        ask_for(0.003, 2000);
        // A moment without sound has a beginning and an end, whether the device or the game's own thread was too late for it.
        const auto there = [&](std::uint64_t before) { return 2 * (d->moments.load() + static_cast<int>(game.stream().underruns() - before)); };
        const std::uint64_t at_first = game.stream().underruns();
        const int under_way = breaks(*d, d->rate), dry_under_way = there(0);
        d->forget();
        ask_for(0.003, 1000);
        const double faster = speed(*d, d->rate);
        // The song is left: nobody says a speed any more, and the menus' music has its own again after a second and the way back.
        wait_ms(1000);
        plays_on(*d, 2000);
        const int back = breaks(*d, d->rate), dry_back = there(at_first);
        d->forget();
        plays_on(*d, 1000);
        const double after = speed(*d, d->rate);
        std::snprintf(what, sizeof what, "%s: the music goes by at %.5f, at %.5f when asked for 3 thousandths more, and at %.5f once nobody asks; %d and %d breaks on the way, %d and %d at the most by the device's and the game's short periods",
                      d->what, as_it_is, faster, after, under_way, back, dry_under_way, dry_back);
        check(std::fabs(as_it_is - 1) < 1e-4 && std::fabs(faster - 1.003) < 1e-4 && std::fabs(after - 1) < 1e-4 && under_way <= dry_under_way && back <= dry_back, what);
    }

    // No device when the game begins (a headset not switched on yet): the sound's time goes by, and it is heard once there is one.
    if (part("none")) {
        g_default = nullptr;
        ask(0, false);
        std::unique_ptr<Output> output = open_wasapi(48000);
        check(output != nullptr, "no sound device when the game begins: the output waits for one");
        if (output) {
            Mixer mixer(std::move(output));
            Game game(mixer);
            // How fast, in nine fifths of a second, and of these the one in the middle: a moment the computer takes for itself is in
            // some of them, a sleep that is always too long in all.
            std::vector<double> paces;
            for (int i = 0; i < 9; ++i) {
                const std::uint64_t from = game.stream().played();
                const Clock::time_point began = Clock::now();
                wait_ms(200);
                paces.push_back(static_cast<double>(game.stream().played() - from) / kRate / std::chrono::duration<double>(Clock::now() - began).count());
            }
            std::nth_element(paces.begin(), paces.begin() + 4, paces.end());
            const double pace = paces[4];
            const std::string before = word(mixer.result(), "mode");
            g_low.forget();
            g_log_ms = 200;
            change(g_low);
            const bool heard = plays_on(g_low, 1000);
            g_log_ms = 0;
            std::snprintf(what, sizeof what, "without a device the sound goes by at %.3f (want 1, within a tenth), as %s; once there is one it plays %d periods in a second of its own, %d of them short (its clock stood still %d times), as %s", pace,
                          before.c_str(), g_low.periods.load(), g_low.short_periods.load(), g_low.late.load(), word(mixer.result(), "mode").c_str());
            check(std::fabs(pace - 1) < 0.1 && before == "none" && heard && finds_its_sound(g_low) && word(mixer.result(), "mode") == "shared-low", what);
        }
    }

    std::printf("%d checks\n%s\n", checks, failed ? "SOME CHECKS FAILED" : "ALL CHECKS PASSED");
    std::fflush(stdout);
    // As the player ends: without the mixer's threads' leave.
    std::_Exit(failed ? 1 : 0);
}
