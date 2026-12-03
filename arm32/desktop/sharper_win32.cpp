// The player's side of the larger pictures (sharper.h; the bridge's is src/sharper.h): a thread that takes the game's
// pictures as the game uploads them, newest first (what is on the screen now), reads each from the folder where it was kept
// when it was made before, and otherwise makes it (picture_enlarger.h) and keeps it there.
//
// The game's frames and sound come first. The thread runs at Windows' lowest priority and holds nothing the game waits for;
// the graphics card's work waits behind the game's, in pieces of about a millisecond, and none of it is done while a song
// is played: a picture new to this PC that a song brings is made after it. What is kept is read in a song too (a file read
// and a few small uploads).
#include "sharper.h"

#include "etc2.h"
#include "film.h"
#include "keyplay.h"
#include "picture_enlarger.h"
#include "player.h"
#include "sharper_names.h"

#include "../src/sharper.h"

#include <windows.h>

#include <algorithm>
#include <condition_variable>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <thread>
#include <unordered_set>
#include <vector>

namespace player {

namespace {

using arm32::SharperPicture;
using arm32::SharperResult;

// The most the folder keeps: the least lately used go first, at a start.
constexpr std::uintmax_t kFolderMost = 1500ull << 20;
// The most ready pictures held in memory at once before the thread waits for the game's thread to take some.
constexpr std::size_t kReadyMost = 3;

std::mutex g_lock;
std::condition_variable g_more;
std::deque<SharperPicture> g_waiting;
std::unordered_set<std::uint64_t> g_gone;
std::deque<SharperResult> g_ready;
std::atomic<std::size_t> g_ready_count{0};
std::filesystem::path g_folder;

void take(SharperPicture&& p) {
    {
        std::lock_guard lock(g_lock);
        g_waiting.push_back(std::move(p));
    }
    g_more.notify_all();
}

void gone(std::uint64_t id) {
    std::lock_guard lock(g_lock);
    // Waiting still: not made. Being made, or made: dropped when it is done (src/sharper.cpp asks whether it is wanted).
    auto at = std::find_if(g_waiting.begin(), g_waiting.end(), [id](const SharperPicture& p) { return p.id == id; });
    if (at != g_waiting.end()) g_waiting.erase(at);
    else g_gone.insert(id);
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

// The lines the game draws now.
int lines() { return app().height; }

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

// Kept for the next time: a whole file or none (a temporary one, then a rename).
void keep(const std::filesystem::path& path, const SharperResult& r) {
    std::error_code error;
    std::filesystem::path temporary = path;
    temporary += ".part";
    {
        std::ofstream f(temporary, std::ios::binary | std::ios::trunc);
        const names::Head head = names::head(static_cast<std::uint32_t>(r.levels[0].w), static_cast<std::uint32_t>(r.levels[0].h),
                                             static_cast<std::uint32_t>(r.levels.size()));
        f.write(reinterpret_cast<const char*>(&head), sizeof head);
        for (const auto& l : r.levels) f.write(reinterpret_cast<const char*>(l.blocks.data()), static_cast<std::streamsize>(l.blocks.size()));
        f.close();
        if (!f) {
            std::filesystem::remove(temporary, error);
            return;
        }
    }
    std::filesystem::rename(temporary, path, error);
    if (error) std::filesystem::remove(temporary, error);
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
            // Left half written by a player that was ended.
            std::filesystem::remove(f.path, error);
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

void worker(int scale, bool in_songs) {
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_LOWEST);
    trim_folder();
    std::unique_ptr<sharper::Enlarger> enlarger;
    bool tried = false;
    int made = 0, kept = 0;
    double made_ms = 0, card_ms = 0, longest = 0;
    for (;;) {
        SharperPicture p;
        {
            std::unique_lock lock(g_lock);
            // A burst is done (nothing waits for a second): what it was, in one line.
            while (g_waiting.empty() || g_ready.size() >= kReadyMost) {
                if (g_more.wait_for(lock, std::chrono::seconds(1)) == std::cv_status::timeout && g_waiting.empty() && made + kept) {
                    arm32::log("player: sharper pictures: %d made (%.0f ms each, the graphics card's own %.0f, %.1f at once at the most), %d kept from before; "
                               "%llu on the graphics card now, %.0f MB; %.1f ms of the game's own thread, %.1f at once at the most",
                               made, made ? made_ms / made : 0.0, made ? card_ms / made : 0.0, longest, kept,
                               static_cast<unsigned long long>(arm32::g_sharper_pictures.load()), static_cast<double>(arm32::g_sharper_bytes.load()) / 1e6,
                               static_cast<double>(arm32::g_sharper_thread_ns.exchange(0)) / 1e6, static_cast<double>(arm32::g_sharper_longest_ns.exchange(0)) / 1e6);
                    made = kept = 0;
                    made_ms = card_ms = longest = 0;
                }
            }
            p = std::move(g_waiting.back());
            g_waiting.pop_back();
        }
        // A small window shows the pictures as they are; they wait here for a larger one.
        while (lines() < kSharperLines) Sleep(200);
        const auto wanted = [&p] {
            std::lock_guard lock(g_lock);
            return !g_gone.count(p.id);
        };
        SharperResult r;
        r.id = p.id;
        const std::filesystem::path path = g_folder / names::file(p.format, p.w, p.h, scale, p.bytes.data(), p.bytes.size());
        bool have = read_kept(path, r);
        if (have) {
            ++kept;
        } else {
            if (!tried) {
                // The first picture new to this PC: the network made ready, on this thread.
                tried = true;
                std::string why;
                const ULONGLONG began = GetTickCount64();
                enlarger = sharper::Enlarger::make(g_folder, why);
                if (enlarger) arm32::log("player: sharper pictures: made on %s, ready in %llu ms", enlarger->card().c_str(), static_cast<unsigned long long>(GetTickCount64() - began));
                else arm32::log("player: sharper pictures: none can be made here (%s): the game's own, and the ones kept from before", why.c_str());
            }
            if (enlarger) {
                // Its pixels: the phone's compressed kinds, or plain ones.
                const bool alpha = p.format == GL_COMPRESSED_RGBA8_ETC2_EAC;
                std::vector<std::uint8_t> rgba = p.format == GL_RGBA8 ? std::move(p.bytes) : etc2::decode(p.bytes.data(), p.bytes.size(), p.w, p.h, alpha);
                std::vector<sharper::Level> levels;
                sharper::Took took;
                // Between the pieces: a song that is played has the graphics card to itself, and a picture that went is left.
                const auto go_on = [&] {
                    while (!in_songs && keyplay_in_song() == 1) Sleep(100);
                    return wanted();
                };
                if (!rgba.empty() && go_on() && enlarger->enlarge(rgba.data(), p.w, p.h, scale, go_on, levels, &took)) {
                    for (auto& l : levels) r.levels.push_back({l.w, l.h, std::move(l.blocks)});
                    keep(path, r);
                    have = true;
                    ++made;
                    made_ms += took.ms;
                    card_ms += took.gpu_ms;
                    longest = std::max(longest, took.longest_ms);
                }
            }
        }
        std::lock_guard lock(g_lock);
        if (g_gone.erase(p.id) || !have) continue;
        g_ready.push_back(std::move(r));
        g_ready_count.store(g_ready.size(), std::memory_order_release);
    }
}

constexpr arm32::SharperMaker kMaker{take, gone, ready};
constexpr arm32::FilmMaker kFilm{film_planes, film_swap, film_ready, film_ended, film_lost};

}  // namespace

void sharper_start(const std::string& folder) {
    g_folder = utf8_path(folder);
    std::error_code error;
    std::filesystem::create_directories(g_folder, error);
    // For a check: four times instead of twice (PLAYER_SHARPER_SCALE=4), and the work in songs too.
    const char* four = std::getenv("PLAYER_SHARPER_SCALE");
    const char* songs = std::getenv("PLAYER_SHARPER_IN_SONGS");
    arm32::g_sharper_maker.store(&kMaker, std::memory_order_release);
    // A check can have the film as the game plays it (PLAYER_FILM=0).
    const char* film = std::getenv("PLAYER_FILM");
    if (!film || *film != '0') {
        film_start(g_folder, lines);
        arm32::g_film_maker.store(&kFilm, std::memory_order_release);
    }
    arm32::g_sharper.store(true);
    std::thread(worker, four && *four == '4' ? 4 : 2, songs && *songs == '1').detach();
    arm32::log("player: sharper pictures: on, kept in %s", folder.c_str());
}

}  // namespace player
