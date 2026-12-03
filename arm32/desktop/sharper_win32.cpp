// The player's side of the larger pictures (sharper.h; the bridge's is src/sharper.h): a thread that takes the game's
// pictures as the game uploads them, newest first (what is on the screen now), reads each from the folder where it was kept
// when it was made before, and otherwise makes it (picture_enlarger.h) and keeps it there.
//
// The game's frames and sound come first. The thread runs at Windows' lowest priority and holds nothing the game waits for;
// the graphics card's work waits behind the game's, in pieces of about a millisecond, and none of it is done while a song
// is played: a picture new to this PC that a song brings is made after it. What is kept is read in a song too (a file read
// and a few small uploads).
//
// And they come by what this PC has room for at the moment, looked at once a second (card_room.h): where Windows gives the
// game little of the graphics card's memory, or takes it back for another program, the game's own pictures show.
//
// Switched on while the game runs, or with room again: a picture the game uploaded before is known by its bytes' digest, and
// one that was never made here is read back from the graphics card (picture_reader.h), so that nothing of the game's
// pictures is held in memory for it.
#include "sharper.h"

#include "card_room.h"
#include "etc2.h"
#include "film.h"
#include "keyplay.h"
#include "picture_enlarger.h"
#include "picture_reader.h"
#include "player.h"
#include "sharper_names.h"

#include "../src/sharper.h"

#include <dxgi1_4.h>
#include <windows.h>

#include <algorithm>
#include <condition_variable>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <deque>
#include <filesystem>
#include <fstream>
#include <map>
#include <mutex>
#include <thread>
#include <vector>

namespace player {

namespace {

using arm32::SharperResult;

// The most the folder keeps: the least lately used go first, at a start. And what stays free of the disk it is on.
constexpr std::uintmax_t kFolderMost = 1500ull << 20, kDiskFree = 1024ull << 20;
// The most ready pictures held in memory at once before the thread waits for the game's thread to take some, and the most
// read back and not made yet.
constexpr std::size_t kReadyMost = 3, kPixelsMost = 2;
// The network and its pictures leave the graphics card after this long without work; they come back in a tenth of a second.
constexpr ULONGLONG kIdleMs = 20000;
// What a song's film takes of the graphics card's memory, its programs and its networks' pictures.
constexpr std::uint64_t kFilmBytes = 90 * room::kMB;

// One of the game's pictures, from its upload until the game lets it go.
struct Known {
    GLenum format = 0;
    int w = 0, h = 0;
    std::uint64_t digest[2] = {};
    bool digested = false;
    bool out = false;     // its larger one was handed out
    bool cannot = false;  // it cannot be made
    int refused = 0;      // how often the graphics card did not make or take it, though there was room by the numbers
};
// So often and no more: then the game's own for as long as it has it.
constexpr int kRefusedMost = 3;
// One to be looked after: with its bytes as the game uploaded them, with its own pixels read back, or with neither.
struct Work {
    std::uint64_t id = 0;
    std::vector<std::uint8_t> bytes;
    bool pixels = false;
};

std::mutex g_lock;
std::condition_variable g_more;
std::map<std::uint64_t, Known> g_known;  // by number, so the newest last
std::deque<Work> g_waiting;
std::deque<std::uint64_t> g_wants;  // to be read back from the graphics card
std::atomic<bool> g_wants_any{false};
std::deque<SharperResult> g_ready;
std::atomic<std::size_t> g_ready_count{0};
std::filesystem::path g_folder, g_result;
// As the settings have it; as there is room for it, and on a graphics card at all; and the two with the window's size, when
// larger ones are handed out.
std::atomic<bool> g_on{false}, g_held{false}, g_software{false}, g_active{false};
// The thread is to look at all of it now: something was switched.
std::atomic<bool> g_look_now{false}, g_was_off{false};
// No larger one can be made here (the ones kept from before still come), and there was no room for one.
std::atomic<bool> g_cannot{false}, g_short{false};
// A refused one's bytes, for the thread's next look; and that the card takes none at all.
std::atomic<std::uint64_t> g_refused{0};
std::atomic<bool> g_never{false};
int g_scale = 2;

// About what the larger one of a picture takes on the graphics card: a byte a pixel, and its smaller levels.
std::uint64_t larger_bytes(int w, int h) { return static_cast<std::uint64_t>(w) * static_cast<std::uint64_t>(h) * static_cast<std::uint64_t>(g_scale * g_scale) * 4 / 3; }

bool in_song() {
    // For a check: the work in songs too (PLAYER_SHARPER_IN_SONGS=1).
    static const bool always = [] {
        const char* v = std::getenv("PLAYER_SHARPER_IN_SONGS");
        return v && *v == '1';
    }();
    if (always) return false;
    // A client whose songs the player does not know of: where a film plays.
    const int song = keyplay_in_song();
    return song < 0 ? film_plays() : song == 1;
}

// ---- what the bridge calls

void take(std::uint64_t id, GLenum format, int w, int h, const std::uint8_t* bytes, std::size_t size) {
    Known k;
    k.format = format;
    k.w = w;
    k.h = h;
    // Not one the network takes: it is neither read back nor tried.
    k.cannot = g_never || !sharper::takes(w, h, g_scale);
    if (k.cannot) {
        std::lock_guard lock(g_lock);
        g_known[id] = k;
        return;
    }
    if (!g_active.load(std::memory_order_acquire)) {
        // No larger one now: its digest alone, a fraction of a millisecond, so that it is known once one is wanted.
        names::digest(bytes, size, k.digest);
        k.digested = true;
        std::lock_guard lock(g_lock);
        g_known[id] = k;
        return;
    }
    Work work{id, {bytes, bytes + size}, false};
    {
        std::lock_guard lock(g_lock);
        g_known[id] = k;
        g_waiting.push_back(std::move(work));
    }
    g_more.notify_all();
}

void gone(std::uint64_t id) {
    std::lock_guard lock(g_lock);
    // Waiting still: not made. Being made, or made: dropped when it is done (it is not known any more).
    g_known.erase(id);
    std::erase_if(g_waiting, [id](const Work& w) { return w.id == id; });
    std::erase(g_wants, id);
}

bool ready(SharperResult& out) {
    // Asked at every swap: one load while there is none.
    if (!g_ready_count.load(std::memory_order_acquire)) return false;
    {
        std::lock_guard lock(g_lock);
        if (g_ready.empty()) return false;
        out = std::move(g_ready.front());
        g_ready.pop_front();
        g_ready_count.store(g_ready.size(), std::memory_order_release);
    }
    g_more.notify_all();
    return true;
}

// One of the game's pictures read back, a strip at a swap, when the thread wants its pixels; none in a song.
void swap(GLuint (*name_of)(std::uint64_t)) {
    static std::uint64_t reading = 0;
    if (!reading && !g_wants_any.load(std::memory_order_acquire)) return;
    if (!reading) {
        int w = 0, h = 0;
        {
            std::lock_guard lock(g_lock);
            const auto pixels = std::count_if(g_waiting.begin(), g_waiting.end(), [](const Work& work) { return work.pixels; });
            if (g_wants.empty() || static_cast<std::size_t>(pixels) >= kPixelsMost) return;
            reading = g_wants.back();
            g_wants.pop_back();
            g_wants_any.store(!g_wants.empty(), std::memory_order_release);
            const auto k = g_known.find(reading);
            if (k != g_known.end()) w = k->second.w, h = k->second.h;
        }
        if (!w) {
            reading = 0;
            return;
        }
        reader::begin(w, h);
    }
    const GLuint name = name_of(reading);
    // Gone meanwhile, or not wanted any more, or a song has begun (its frames have the card; it is asked for again after).
    if (!name || !g_active.load(std::memory_order_relaxed) || in_song()) {
        reader::end();
        reading = 0;
        return;
    }
    Work work{reading, {}, true};
    bool failed = false;
    const bool whole = reader::step(name, work.bytes, failed);
    if (!whole && !failed) return;
    reader::end();
    reading = 0;
    if (!whole) return;
    {
        std::lock_guard lock(g_lock);
        if (!g_known.count(work.id)) return;
        g_waiting.push_back(std::move(work));
    }
    g_more.notify_all();
}

void lost() { reader::lost(); }

void refused(std::uint64_t id, bool never) {
    std::lock_guard lock(g_lock);
    if (never) {
        g_never = g_cannot = true;
        for (auto& [each, k] : g_known) k.cannot = true;
        return;
    }
    const auto at = g_known.find(id);
    if (at == g_known.end()) return;
    Known& k = at->second;
    k.out = false;
    k.cannot = ++k.refused >= kRefusedMost;
    g_refused = larger_bytes(k.w, k.h);
}

// The lines the game draws now.
int lines() { return app().height; }

// ---- the folder

// A picture kept before, or false.
bool read_kept(const std::filesystem::path& path, SharperResult& r) {
    std::ifstream f(path, std::ios::binary);
    if (!f) return false;
    names::Head head{};
    if (!f.read(reinterpret_cast<char*>(&head), sizeof head) || !names::sound(head)) return false;
    r.levels.clear();
    for (std::uint32_t l = 0; l < head.levels; ++l) {
        SharperResult::Level level{static_cast<int>(head.w >> l), static_cast<int>(head.h >> l), {}};
        level.blocks.resize(static_cast<std::size_t>(level.w / 4) * static_cast<std::size_t>(level.h / 4) * 16);
        if (!f.read(reinterpret_cast<char*>(level.blocks.data()), static_cast<std::streamsize>(level.blocks.size()))) return false;
        r.levels.push_back(std::move(level));
    }
    f.close();
    // Used now: the folder keeps it the longest.
    std::error_code error;
    std::filesystem::last_write_time(path, std::filesystem::file_time_type::clock::now(), error);
    return true;
}

// Kept for the next time: a whole file or none (a temporary one of this player's own, then a rename). The folder may have
// gone meanwhile; a disk nearly full keeps none, which the log says once: the picture is then made again at the next start.
void keep(const std::filesystem::path& path, const SharperResult& r) {
    std::error_code error;
    std::filesystem::create_directories(g_folder, error);
    const auto disk = std::filesystem::space(g_folder, error);
    bool kept = !error && disk.available >= kDiskFree;
    std::filesystem::path temporary = path;
    temporary += "." + std::to_string(GetCurrentProcessId()) + ".part";
    if (kept) {
        std::ofstream f(temporary, std::ios::binary | std::ios::trunc);
        const names::Head head = names::head(static_cast<std::uint32_t>(r.levels[0].w), static_cast<std::uint32_t>(r.levels[0].h),
                                             static_cast<std::uint32_t>(r.levels.size()));
        f.write(reinterpret_cast<const char*>(&head), sizeof head);
        for (const auto& l : r.levels) f.write(reinterpret_cast<const char*>(l.blocks.data()), static_cast<std::streamsize>(l.blocks.size()));
        f.close();
        kept = static_cast<bool>(f);
    }
    if (kept) {
        std::filesystem::rename(temporary, path, error);
        // Another player that kept the same one first, and reads it now, is as good.
        kept = !error || std::filesystem::exists(path, error);
    }
    if (kept) return;
    std::filesystem::remove(temporary, error);
    static bool said = false;
    if (!std::exchange(said, true)) arm32::log("player: sharper pictures: they cannot be kept in their folder (a full disk, or one that cannot be written to): made again each time");
}

// The folder within its size: the least lately used files go.
void trim_folder() {
    std::error_code error;
    struct File {
        std::filesystem::path path;
        std::filesystem::file_time_type used;
        std::uintmax_t size;
    };
    std::vector<File> files;
    std::uintmax_t all = 0;
    for (const auto& e : std::filesystem::directory_iterator(g_folder, error)) {
        File f{e.path(), e.last_write_time(error), e.file_size(error)};
        if (f.path.extension() == ".part") {
            // Left half written by a player that was ended; one of these last minutes may be another player's, at it now.
            if (std::filesystem::file_time_type::clock::now() - f.used > std::chrono::minutes(10)) std::filesystem::remove(f.path, error);
            continue;
        }
        // The compiled shaders are small, and wanted at the next picture new to this PC.
        if (f.path.extension() != ".odqs") continue;
        all += f.size;
        files.push_back(std::move(f));
    }
    std::sort(files.begin(), files.end(), [](const File& a, const File& b) { return a.used < b.used; });
    for (const File& f : files) {
        if (all <= kFolderMost) break;
        std::filesystem::remove(f.path, error);
        all -= f.size;
    }
}

// ---- the room

// What Windows gives this game of the graphics card's memory now, and the PC's own that is free.
class Card {
public:
    Card() {
        const HMODULE lib = LoadLibraryExW(L"dxgi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        const auto create = lib ? reinterpret_cast<HRESULT(WINAPI*)(REFIID, void**)>(reinterpret_cast<void*>(GetProcAddress(lib, "CreateDXGIFactory1"))) : nullptr;
        IDXGIFactory1* factory = nullptr;
        IDXGIAdapter1* first = nullptr;
        // The first adapter, the one ANGLE draws the game on.
        if (create && SUCCEEDED(create(__uuidof(IDXGIFactory1), reinterpret_cast<void**>(&factory)))) {
            if (SUCCEEDED(factory->EnumAdapters1(0, &first))) {
                DXGI_ADAPTER_DESC1 d{};
                first->GetDesc1(&d);
                own_ = d.DedicatedVideoMemory;
                shared_ = d.SharedSystemMemory;
                // Windows' software renderer, in the place of a graphics card: its time is the processor's, which the game needs.
                software = (d.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) || (d.VendorId == 0x1414 && d.DeviceId == 0x8c);
                first->QueryInterface(__uuidof(IDXGIAdapter3), reinterpret_cast<void**>(&adapter_));
                first->Release();
            }
            factory->Release();
        }
        // For a check: no more of the graphics card's memory than this, in MB (PLAYER_VIDEO_MEMORY; 0: not known), or what a
        // file says from one look to the next (PLAYER_VIDEO_MEMORY=@<file>).
        if (const char* most = std::getenv("PLAYER_VIDEO_MEMORY")) most_ = most;
    }
    // `ours`: what the larger pictures and the finer film take of it now.
    room::Look look(std::uint64_t ours) const {
        room::Look l;
        DXGI_QUERY_VIDEO_MEMORY_INFO info{};
        if (!adapter_ || FAILED(adapter_->QueryVideoMemoryInfo(0, DXGI_MEMORY_SEGMENT_GROUP_LOCAL, &info))) info = {};
        std::string most = most_;
        if (!most.empty() && most[0] == '@') {
            std::ifstream f(most.substr(1));
            most.clear();
            f >> most;
        }
        if (!most.empty()) info.Budget = std::min<std::uint64_t>(info.Budget, std::strtoull(most.c_str(), nullptr, 10) * room::kMB);
        room::told(l, info.Budget, info.CurrentUsage, own_, shared_, ours);
        MEMORYSTATUSEX m{};
        m.dwLength = sizeof m;
        if (GlobalMemoryStatusEx(&m)) l.free = m.ullAvailPhys;
        return l;
    }
    bool software = false;

private:
    IDXGIAdapter3* adapter_ = nullptr;
    std::uint64_t own_ = 0, shared_ = 0;
    std::string most_;
};

// What came of it, written for the PC client when it changed: a whole file or none.
void write_result(int made, int kept) {
    if (g_result.empty()) return;
    // Held back once in the game is held back: what came later does not unsay it.
    static std::string pictures = "ok", films = "ok";
    const FilmState film = film_state();
    if (g_software) pictures = "software";
    else if (g_held || g_short) pictures = "memory";
    else if (g_cannot && pictures == "ok") pictures = "cannot";
    if (film == FilmState::kSlow) films = "slow";
    else if (film == FilmState::kBusy) films = "busy";
    else if (film == FilmState::kCannot) films = "cannot";
    static std::string before;
    const std::string now = std::string("hd_textures=") + (g_on ? "on" : "off") + "\npictures=" + pictures + "\nfilm=" + films + "\nmade=" + std::to_string(made) +
                            "\nkept=" + std::to_string(kept) + "\n";
    if (now == before) return;
    before = now;
    char when[32] = "";
    const std::time_t t = std::time(nullptr);
    std::tm local{};
    if (localtime_s(&local, &t) == 0) std::strftime(when, sizeof when, "%Y-%m-%dT%H:%M:%S", &local);
    std::filesystem::path temporary = g_result;
    temporary += ".player.tmp";
    std::ofstream f(temporary, std::ios::binary | std::ios::trunc);
    f << "# The last game's HD textures, as the player had them: the game's pictures and a song's film, each ok or why its own\n"
         "# showed, and how many were made in it and kept from before. The PC client's Screen page shows it.\ntime="
      << when << "\n" << now;
    f.close();
    std::error_code error;
    if (f) std::filesystem::rename(temporary, g_result, error);
    if (!f || error) std::filesystem::remove(temporary, error);
}

// ---- the thread

class Worker {
public:
    explicit Worker(int scale) : scale_(scale) {}

    void run() {
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_LOWEST);
        trim_folder();
        look();
        for (;;) {
            Work work;
            const bool some = next(work);
            if (g_look_now.exchange(false) || GetTickCount64() - looked_ >= 1000) look();
            if (some) one(std::move(work));
        }
    }

private:
    // The newest that waits, or none within a moment.
    bool next(Work& out) {
        std::unique_lock lock(g_lock);
        g_more.wait_for(lock, std::chrono::milliseconds(500), [] { return g_look_now || (!g_waiting.empty() && g_ready.size() < kReadyMost); });
        if (g_waiting.empty() || g_ready.size() >= kReadyMost) return false;
        out = std::move(g_waiting.back());
        g_waiting.pop_back();
        worked_ = GetTickCount64();
        return true;
    }

    void look_at_card() { card_look_ = card_.look(arm32::g_sharper_bytes.load() + (film_there_ ? kFilmBytes : 0)); }

    // Once a second: the room there is, the window, the settings; and what they come to.
    void look() {
        const ULONGLONG now = GetTickCount64();
        looked_ = now;
        look_at_card();
        g_software = card_.software;
        const bool song = in_song();
        if (g_on && room_.look(card_look_, arm32::g_sharper_bytes.load() + kFilmBytes, song)) {
            g_held = room_.held();
            arm32::log("player: sharper pictures: %s (the graphics card's memory: %llu MB of the %llu there are for the game; %llu MB of the PC's free)",
                       room_.held() ? "the game's own again, the memory is wanted" : "there is room for them again", static_cast<unsigned long long>(card_look_.used / room::kMB),
                       static_cast<unsigned long long>(card_look_.budget / room::kMB), static_cast<unsigned long long>(card_look_.free / room::kMB));
        }
        // One that the graphics card refused, though there was room by the numbers: as one that there was none for.
        if (const std::uint64_t bytes = g_refused.exchange(0)) {
            short_ = std::max(short_, bytes);
            short_looks_ = 0;
            g_short = true;
        }
        // There was no room for one: again once there is for it and more, ten seconds long.
        short_looks_ = g_short && room::fits(card_look_, short_ + room::spare(card_look_.budget)) ? short_looks_ + 1 : 0;
        const bool show = g_on && !g_held && !g_software, active = show && lines() >= kSharperLines;
        // Switched off since the last look, whatever it is now: the game's swaps have let some of them go.
        const bool was_off = g_was_off.exchange(false);
        bool again = short_looks_ >= 10 || was_off;
        if (short_looks_ >= 10) g_short = false;
        if (shown_ && (!show || was_off)) drop();
        shown_ = show;
        arm32::g_sharper_show.store(show);
        again = (active && again) || (active && !g_active) || (active && song_ && !song);
        song_ = song;
        g_active = active;
        film_wanted(show && (film_there_ || room::fits(card_look_, kFilmBytes)));
        film_there_ = film_state() != FilmState::kNotWanted;
        if (again) all_again();
        // The network goes once there has been nothing to do for a while.
        if (enlarger_ && now - worked_ > kIdleMs) enlarger_.reset();
        // A burst is done (nothing waits): what it was, in one line.
        if (made_ + kept_ && now - worked_ > 900) {
            arm32::log("player: sharper pictures: %d made (%.0f ms each, the graphics card's own %.0f, %.1f at once at the most), %d kept from before; "
                       "%llu on the graphics card now, %.0f MB; %.1f ms of the game's own thread, %.1f at once at the most",
                       made_, made_ ? made_ms_ / made_ : 0.0, made_ ? card_ms_ / made_ : 0.0, longest_, kept_,
                       static_cast<unsigned long long>(arm32::g_sharper_pictures.load()), static_cast<double>(arm32::g_sharper_bytes.load()) / 1e6,
                       static_cast<double>(arm32::g_sharper_thread_ns.exchange(0)) / 1e6, static_cast<double>(arm32::g_sharper_longest_ns.exchange(0)) / 1e6);
            all_made_ += made_;
            all_kept_ += kept_;
            made_ = kept_ = 0;
            made_ms_ = card_ms_ = longest_ = 0;
        }
        write_result(all_made_ + made_, all_kept_ + kept_);
    }

    // No longer shown: nothing waits or is on its way, and all are to be handed out anew.
    void drop() {
        // What they held is freed after the lock, which the game's thread wants: tens of MB take Windows a while.
        std::deque<SharperResult> ready;
        std::vector<std::vector<std::uint8_t>> pixels;
        std::lock_guard lock(g_lock);
        ready.swap(g_ready);
        g_ready_count.store(0, std::memory_order_release);
        g_wants.clear();
        g_wants_any.store(false, std::memory_order_release);
        for (Work& w : g_waiting)
            if (w.pixels) pixels.push_back(std::move(w.bytes));
        std::erase_if(g_waiting, [](const Work& w) { return w.bytes.empty() || w.pixels; });
        for (auto& [id, k] : g_known) k.out = false;
    }

    // Every picture that has no larger one yet, the newest first.
    void all_again() {
        std::lock_guard lock(g_lock);
        std::deque<Work> all;
        for (const auto& [id, k] : g_known) {
            if (k.out || k.cannot) continue;
            const bool waits = std::any_of(g_waiting.begin(), g_waiting.end(), [id = id](const Work& w) { return w.id == id; });
            const bool wanted = std::find(g_wants.begin(), g_wants.end(), id) != g_wants.end();
            if (!waits && !wanted) all.push_back({id, {}, false});
        }
        // Behind those that wait with their bytes: the game brings those now.
        g_waiting.insert(g_waiting.begin(), std::make_move_iterator(all.begin()), std::make_move_iterator(all.end()));
    }

    void one(Work work) {
        Known k;
        {
            std::lock_guard lock(g_lock);
            const auto at = g_known.find(work.id);
            if (at == g_known.end() || at->second.cannot) return;
            k = at->second;
        }
        if (!k.digested) {
            names::digest(work.bytes.data(), work.bytes.size(), k.digest);
            k.digested = true;
            set(work.id, [&k](Known& known) {
                std::copy(std::begin(k.digest), std::end(k.digest), std::begin(known.digest));
                known.digested = true;
            });
        }
        // Switched off, held, or the window made small, since it was uploaded: later, by its digest.
        if (!g_active) return;
        const std::uint64_t need = larger_bytes(k.w, k.h);
        look_at_card();
        if (!room::fits(card_look_, need)) {
            if (!g_short.exchange(true))
                arm32::log("player: sharper pictures: no room for more on the graphics card now (%llu MB of the %llu there are for the game, %llu MB of the PC's free): the game's own",
                           static_cast<unsigned long long>(card_look_.used / room::kMB), static_cast<unsigned long long>(card_look_.budget / room::kMB),
                           static_cast<unsigned long long>(card_look_.free / room::kMB));
            short_ = std::max(short_, need);
            return;
        }
        SharperResult r;
        r.id = work.id;
        const std::filesystem::path path = g_folder / names::file(k.format, k.w, k.h, scale_, k.digest);
        if (read_kept(path, r)) {
            ++kept_;
        } else {
            // New to this PC. In a song it waits for its end; without its bytes they are read back first.
            if (in_song()) return;
            if (!make_ready()) return set(work.id, [](Known& known) { known.cannot = true; });
            if (work.bytes.empty()) {
                std::lock_guard lock(g_lock);
                g_wants.push_front(work.id);
                g_wants_any.store(true, std::memory_order_release);
                return;
            }
            if (!make(work, k, path, r)) return;
        }
        std::lock_guard lock(g_lock);
        const auto at = g_known.find(work.id);
        if (at == g_known.end() || !arm32::g_sharper_show.load()) return;
        at->second.out = true;
        g_ready.push_back(std::move(r));
        g_ready_count.store(g_ready.size(), std::memory_order_release);
    }

    // The network, made ready at the first picture that needs it.
    bool make_ready() {
        if (enlarger_) return true;
        if (g_cannot) return false;
        std::string why;
        const ULONGLONG began = GetTickCount64();
        enlarger_ = sharper::Enlarger::make(g_folder, why);
        if (enlarger_ && !std::exchange(said_, true))
            arm32::log("player: sharper pictures: made on %s, ready in %llu ms", enlarger_->card().c_str(), static_cast<unsigned long long>(GetTickCount64() - began));
        if (!enlarger_) {
            arm32::log("player: sharper pictures: none can be made here (%s): the game's own, and the ones kept from before", why.c_str());
            g_cannot = true;
        }
        return enlarger_ != nullptr;
    }

    bool make(Work& work, const Known& k, const std::filesystem::path& path, SharperResult& r) {
        // Its pixels: read back, plain ones, or one of the phone's compressed kinds.
        const bool plain = work.pixels || k.format == GL_RGBA8;
        const std::vector<std::uint8_t> rgba =
            plain ? std::move(work.bytes) : etc2::decode(work.bytes.data(), work.bytes.size(), k.w, k.h, k.format == GL_COMPRESSED_RGBA8_ETC2_EAC);
        std::vector<sharper::Level> levels;
        sharper::Took took;
        // Between the pieces: a song that begins has the graphics card to itself (the picture is made after it), a picture that
        // went is left, and so is all of it when it is switched off.
        bool later = false;
        const auto go_on = [&] {
            std::lock_guard lock(g_lock);
            later = !g_on || in_song() || !g_known.count(work.id);
            return !later;
        };
        if (rgba.empty()) return set(work.id, [](Known& known) { known.cannot = true; }), false;
        if (!enlarger_->enlarge(rgba.data(), k.w, k.h, scale_, go_on, levels, &took)) {
            // The device went (its driver was replaced) or has no memory for it: another is made for the next picture.
            if (!later) {
                enlarger_.reset();
                set(work.id, [](Known& known) { known.cannot = ++known.refused >= kRefusedMost; });
            }
            return false;
        }
        for (auto& l : levels) r.levels.push_back({l.w, l.h, std::move(l.blocks)});
        keep(path, r);
        ++made_;
        made_ms_ += took.ms;
        card_ms_ += took.gpu_ms;
        longest_ = std::max(longest_, took.longest_ms);
        return true;
    }

    template <class F>
    void set(std::uint64_t id, F&& f) {
        std::lock_guard lock(g_lock);
        const auto at = g_known.find(id);
        if (at != g_known.end()) f(at->second);
    }

    const int scale_;
    Card card_;
    room::Look card_look_;
    room::Room room_;
    std::unique_ptr<sharper::Enlarger> enlarger_;
    ULONGLONG looked_ = 0, worked_ = 0;
    bool said_ = false, song_ = false, film_there_ = false, shown_ = false;
    int short_looks_ = 0;
    std::uint64_t short_ = 0;
    int made_ = 0, kept_ = 0, all_made_ = 0, all_kept_ = 0;
    double made_ms_ = 0, card_ms_ = 0, longest_ = 0;
};

constexpr arm32::SharperMaker kMaker{take, gone, ready, swap, lost, refused};
constexpr arm32::FilmMaker kFilm{film_planes, film_swap, film_ready, film_ended, film_lost};

}  // namespace

void sharper_start(const std::string& folder, const std::string& result, bool on) {
    g_folder = utf8_path(folder);
    if (!result.empty()) g_result = utf8_path(result);
    std::error_code error;
    if (on) std::filesystem::create_directories(g_folder, error);
    g_on = on;
    // Shown and handed out from the first picture on, where the window is large enough: the first look, within half a
    // second, says what there is room for.
    g_active = on && lines() >= kSharperLines;
    arm32::g_sharper_show.store(on);
    film_wanted(on);
    // A check can have the film as the game plays it (PLAYER_FILM=0), and four times instead of twice (PLAYER_SHARPER_SCALE=4).
    const char* film = std::getenv("PLAYER_FILM");
    const char* four = std::getenv("PLAYER_SHARPER_SCALE");
    g_scale = four && *four == '4' ? 4 : 2;
    arm32::g_sharper_maker.store(&kMaker, std::memory_order_release);
    if (!film || *film != '0') {
        film_start(g_folder, lines);
        arm32::g_film_maker.store(&kFilm, std::memory_order_release);
    }
    arm32::g_sharper.store(true);
    std::thread([] { Worker(g_scale).run(); }).detach();
    arm32::log("player: sharper pictures: %s, kept in %s", on ? "on" : "off", folder.c_str());
}

void sharper_on(bool on) {
    if (g_on.exchange(on) == on) return;
    arm32::log("player: sharper pictures: switched %s", on ? "on" : "off");
    // Off takes effect at the game's next frames; what follows from on is the thread's.
    if (!on) arm32::g_sharper_show.store(false), g_was_off = true;
    g_look_now = true;
    g_more.notify_all();
}

SharperSays sharper_says() {
    if (!g_on) return SharperSays::kNothing;
    if (g_software) return SharperSays::kSoftware;
    if (g_held || g_short) return SharperSays::kMemory;
    const FilmState film = film_state();
    if (g_cannot) return SharperSays::kCannot;
    return film == FilmState::kSlow || film == FilmState::kBusy || film == FilmState::kCannot ? SharperSays::kFilmSlow : SharperSays::kNothing;
}

}  // namespace player
