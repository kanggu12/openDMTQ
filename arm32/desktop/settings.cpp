// The player's PC settings (player.h): what a computer chooses for the picture and the sound, where a phone's app has
// its own. The PC client writes them to a file before a start and names it with --settings; each line is key=value,
// and a line that starts with # is a note. Keys and the names of values are read in any case, around the spaces of a
// hand-made line, and past a byte order mark at the file's start (Windows' Notepad saves one). A key it does not know,
// or a value it cannot read, keeps the default and is said in the log: an older player reads a newer client's file.
//
//   display       window | fullscreen        the window, or the whole display it is on (the bar's full screen button
//                                            over the game switches either way)
//   window        auto | WxH                 the game's area in a window: fitted to the display, or this size (480x270
//                                            at least; the window holds no area smaller than 480x270 at Windows'
//                                            scale, 720x405 at 150 %, and opens at that for a size below it)
//   vsync         on | off                   frames on the display's refreshes, or as soon as they are drawn
//   fps           auto | N | unlimited       the most frames a second: the display's own rate, N (30 to 1000; with vsync
//                                            on, a whole fraction of the display's rate when one is within 10 % below
//                                            N, else N held by the clock with each frame on a refresh), or as many as
//                                            the computer makes (1000 at most)
//   render_scale  50..100                    the share of the game's area, in percent, the game draws at; the picture
//                                            is stretched to the area (less for the graphics card to draw)
//   upscaler      bilinear | fsr1 | nis      below 100 %, how the picture reaches the area's size: the plain stretch,
//                                            AMD FidelityFX Super Resolution 1 (EASU then RCAS), or NVIDIA Image Scaling
//   anti_aliasing off | cmaa2 | smaa         the edges of the game's shapes smoothed: not at all, or by Intel's CMAA 2 or
//                                            SMAA 1x over the finished picture (msaa2, msaa4 and msaa8, which earlier
//                                            launchers wrote, read as cmaa2: MSAA left the game's picture as it was)
//   hd_textures   on | off                   the game's pictures (notes, jackets, menus) made twice as wide and high on
//                                            the graphics card, for a window of 800 lines or more, or as the game
//                                            has them
//   brightness    -100..100                  the finished picture's brightness, contrast, saturation and gamma on this
//   contrast                                 PC's display, 0 the game's own (a number out of it held to it); a broadcast
//   saturation                               keeps the game's own (picture_colour.h)
//   gamma
//   show_fps      off | on | top_left |      the frames a second and the frame time in that corner of the game; on is
//                 top_right | bottom_left |  the bottom right, where it covers the fewest of the game's own labels and
//                 bottom_right               buttons (measured on its screens; the launcher puts it there unless its
//                                            position is chosen)
//   audio_device  default | <endpoint id>    the sound's device: Windows' default output, or one by its id
//                                            (player --audio-devices lists them)
//   audio_mode    shared | exclusive         with the computer's other sound, or the device alone (less latency)
//   audio_buffer  low | normal | safe        how much sound is kept ahead of the device: less latency, or fewer breaks
//                                            (low unless chosen)
//   volume        0..100                     the game's sound, in percent (a number out of it held to it)
//   music_volume  0..100                     the game's music (a song's own, the menus', a song's preview), as a share of
//                                            volume, in percent (100 unless chosen)
//   effects_volume 0..100                    the game's effects (the notes' key sounds, the judgement's and the menus'
//                                            sounds), as a share of volume, in percent (100 unless chosen)
//   eq            flat | bass | vocal |      the equaliser on the whole sound: a preset, or the three bands below
//                 treble | custom
//   eq_low        -12..12                    with eq=custom, the low shelf (120 Hz), the middle (1 kHz) and the high
//   eq_mid                                   shelf (6 kHz) in dB, 0 unless chosen (a number out of it held to it); the
//   eq_high                                  presets set their own
//   language      en | ko                    the language the launcher chose for the game and the player's own words, in
//                                            place of the computer's (host_locale); none: the computer's
//   keyboard      on | off                   keyboard play: while a song is played, its lanes' keys play them, each press
//                                            where the game judges it (keyplay.cpp); off, every key is the game's as it
//                                            was
//   keys_2line    <lanes>                    the keys of a mode's lanes (2, 3 and 4 LINE), from the top, separated by
//   keys_3line                               spaces; a lane's keys joined by / (one or two, to alternate on quick
//   keys_4line                               notes); each key by the name of the key a US layout has at its place: A to
//                                            Z, 0 to 9, Space, Semicolon, Quote, Comma, Period, Slash, LeftBracket,
//                                            RightBracket, Backslash, Minus, Equals, Grave. Played by that place on any
//                                            layout. F J, D F J and D F J K unless chosen (keyboard_play.h)
//
// On Linux, a developer's player, the window takes only its size (it reads no display timing and has no full screen),
// and the sound server picks the device and shares it: the buffer and the volume apply.
#include "player.h"

#include "jvm.h"
#include "mixer.h"
#include "sound_mix.h"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace player {

Settings& settings() {
    static Settings s;
    return s;
}

namespace {

// How often, and how far apart, a step with the settings file that Windows refuses is tried again.
constexpr int kTries = 9;
constexpr std::chrono::milliseconds kMoment{10};

// The text without the spaces and tabs around it.
std::string trim(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r");
    if (b == std::string::npos) return "";
    const auto e = s.find_last_not_of(" \t\r");
    return s.substr(b, e - b + 1);
}

// A whole number in [lo, hi] from the whole text, or false.
bool number(const std::string& v, int lo, int hi, int& out) {
    char* end = nullptr;
    const long n = std::strtol(v.c_str(), &end, 10);
    if (v.empty() || *end != '\0' || n < lo || n > hi) return false;
    out = static_cast<int>(n);
    return true;
}

// The text in lower case, for keys and the names of values (ASCII: the names are).
std::string lower(std::string s) {
    for (char& c : s) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return s;
}

// The UTF-8 byte order mark, which Notepad puts at a file's start.
const std::string kBom = "\xEF\xBB\xBF";

// One line of the file as key and value: the mark of the first line gone, spaces around both, the key in lower case;
// false for a note, an empty line or a line with no '='.
bool key_value(std::string line, bool first, std::string& key, std::string& value) {
    if (first && line.compare(0, kBom.size(), kBom) == 0) line.erase(0, kBom.size());
    line = trim(line);
    if (line.empty() || line[0] == '#') return false;
    const auto eq = line.find('=');
    if (eq == std::string::npos) return false;
    key = lower(trim(line.substr(0, eq)));
    value = trim(line.substr(eq + 1));
    return true;
}

// Where a key of the picture's colour is kept, or null for another key.
int* colour_key(const std::string& key, picture::Colour& c) {
    return key == "brightness" ? &c.brightness : key == "contrast" ? &c.contrast : key == "saturation" ? &c.saturation : key == "gamma" ? &c.gamma : nullptr;
}

// The settings file, open to be read; `there`: whether there is one. While the launcher puts a new one in its place,
// Windows refuses to open it: tried again for a tenth of a second, so that the launcher's settings are never taken for none.
std::ifstream open_settings(const std::string& path, bool& there) {
    for (int i = 0;; ++i) {
        std::ifstream f(utf8_path(path), std::ios::binary);
        std::error_code error;
        there = f || std::filesystem::exists(utf8_path(path), error) || error;
        if (f || !there || i == kTries) return f;
        std::this_thread::sleep_for(kMoment);
    }
}

// What the settings file last held of the picture, as far as this player read or wrote it. A change is what differs from it:
// what is shown may be newer than the file, a slider being moved.
std::mutex g_file_lock;
picture::Colour g_file_colour;
bool g_file_hd = Settings{}.sharper_pictures;

}  // namespace

bool settings_picture_changed(const std::string& path, picture::Colour& colour, bool& hd_textures) {
    std::lock_guard lock(g_file_lock);
    picture::Colour c;
    bool hd = true;
    if (!settings_picture(path, c, hd)) return false;
    if (c.brightness != g_file_colour.brightness) colour.brightness = c.brightness;
    if (c.contrast != g_file_colour.contrast) colour.contrast = c.contrast;
    if (c.saturation != g_file_colour.saturation) colour.saturation = c.saturation;
    if (c.gamma != g_file_colour.gamma) colour.gamma = c.gamma;
    if (hd != g_file_hd) hd_textures = hd;
    g_file_colour = c;
    g_file_hd = hd;
    return true;
}

bool settings_picture(const std::string& path, picture::Colour& colour, bool& hd_textures) {
    bool there = false;
    std::ifstream f = open_settings(path, there);
    if (!f) return false;
    picture::Colour c;
    bool hd = Settings{}.sharper_pictures;
    std::string line, key, value;
    bool first = true;
    while (std::getline(f, line)) {
        const bool read = key_value(line, first, key, value);
        first = false;
        // The names of values in any case, as load_settings reads them.
        value = lower(value);
        if (read && key == "hd_textures" && (value == "on" || value == "off")) hd = value == "on";
        int n = 0;
        int* one = read ? colour_key(key, c) : nullptr;
        if (one && number(value, -2000000000, 2000000000, n)) *one = std::clamp(n, picture::kColourLeast, picture::kColourMost);
    }
    colour = c;
    hd_textures = hd;
    return true;
}

bool load_settings(const std::string& path) {
    bool there = false;
    std::ifstream f = open_settings(path, there);
    if (!f) {
        jvm::log("player: %s %s: the defaults", there ? "the settings cannot be read, at" : "no settings at", path.c_str());
        return false;
    }
    Settings& s = settings();
    std::string line, key, raw;
    bool first = true;
    while (std::getline(f, line)) {
        const bool read = key_value(line, first, key, raw);
        first = false;
        if (!read) continue;
        // The names of values in any case; a device's id as it was written.
        const std::string value = key == "audio_device" ? raw : lower(raw);
        bool ok = true;
        int n = 0;
        if (key == "display") {
            ok = value == "window" || value == "fullscreen";
            if (ok) s.fullscreen = value == "fullscreen";
        } else if (key == "window") {
            // The whole value two numbers: "1280x720x2" is not a size.
            int w = 0, h = 0, used = 0;
            if (value == "auto") {
                s.window_w = s.window_h = 0;
            } else if (std::sscanf(value.c_str(), "%dx%d%n", &w, &h, &used) == 2 && used == static_cast<int>(value.size()) && w >= 480 &&
                       h >= 270 && w <= 16384 && h <= 16384) {
                s.window_w = w;
                s.window_h = h;
            } else {
                ok = false;
            }
        } else if (key == "vsync") {
            ok = value == "on" || value == "off";
            if (ok) s.vsync = value == "on";
        } else if (key == "fps") {
            if (value == "auto") s.fps = 0;
            else if (value == "unlimited") s.fps = 1000;
            else if ((ok = number(value, 30, 1000, n))) s.fps = static_cast<float>(n);
        } else if (key == "render_scale") {
            if ((ok = number(value, 50, 100, n))) s.render_scale = n;
        } else if (key == "upscaler") {
            // The three names the client writes; anything else keeps the plain stretch.
            ok = value == "bilinear" || value == "fsr1" || value == "nis";
            if (ok) s.upscaler = value == "fsr1" ? Settings::Upscaler::kFsr1 : value == "nis" ? Settings::Upscaler::kNis : Settings::Upscaler::kBilinear;
        } else if (key == "anti_aliasing") {
            // Each name to its kind, in the order of the enum; a name it does not know keeps it off.
            static const char* const kNames[] = {"off", "cmaa2", "smaa"};
            ok = false;
            for (int i = 0; i < 3; ++i) {
                if (value != kNames[i]) continue;
                s.anti_aliasing = static_cast<Settings::AntiAliasing>(i);
                ok = true;
            }
            // MSAA, which earlier launchers offered, is gone: it left the game's picture as it was (its screens' pixels no
            // further from the picture without it than two runs without it are). The smoothing it was chosen for is CMAA 2's.
            if (value == "msaa2" || value == "msaa4" || value == "msaa8") {
                s.anti_aliasing = Settings::AntiAliasing::kCmaa2;
                jvm::log("player: settings: anti_aliasing=%s is no choice any more (MSAA left the game's picture as it was): CMAA 2 in its place",
                         value.c_str());
                ok = true;
            }
        } else if (key == "hd_textures") {
            ok = value == "on" || value == "off";
            if (ok) s.sharper_pictures = value == "on";
        } else if (int* one = colour_key(key, s.colour)) {
            // Each of the picture's four, a number out of -100 to 100 held to it.
            if ((ok = number(value, -2000000000, 2000000000, n))) {
                *one = std::clamp(n, picture::kColourLeast, picture::kColourMost);
                if (*one != n) jvm::log("player: settings: %s=%s is out of -100 to 100: %d", key.c_str(), value.c_str(), *one);
            }
        } else if (key == "show_fps") {
            // Each corner's name to its kind, in the order of the enum, and on for the bottom right, the counter's own
            // place; a name it does not know shows none.
            static const char* const kCorners[] = {"off", "top_left", "top_right", "bottom_left", "bottom_right"};
            ok = value == "on";
            if (ok) s.show_fps = Settings::ShowFps::kBottomRight;
            for (int i = 0; i < 5; ++i) {
                if (value != kCorners[i]) continue;
                s.show_fps = static_cast<Settings::ShowFps>(i);
                ok = true;
            }
        } else if (key == "audio_device") {
            s.audio_device = lower(value) == "default" ? "" : value;
        } else if (key == "audio_mode") {
            ok = value == "shared" || value == "exclusive";
            if (ok) s.audio_exclusive = value == "exclusive";
        } else if (key == "audio_buffer") {
            ok = value == "low" || value == "normal" || value == "safe";
            if (ok) s.audio_buffer = value == "low" ? 0 : value == "normal" ? 1 : 2;
        } else if (key == "volume") {
            // A number out of 0 to 100 held to it (a hand-made -5 is silence, not the default's full sound).
            if ((ok = number(value, -2000000000, 2000000000, n))) {
                s.volume = std::clamp(n, 0, 100);
                if (s.volume != n) jvm::log("player: settings: volume=%s is out of 0 to 100: %d", value.c_str(), s.volume);
            }
        } else if (key == "music_volume" || key == "effects_volume") {
            // A share of the volume, a number out of 0 to 100 held to it as the volume's is.
            if ((ok = number(value, -2000000000, 2000000000, n))) {
                const int held = std::clamp(n, 0, 100);
                (key == "music_volume" ? s.music_volume : s.effects_volume) = held;
                if (held != n) jvm::log("player: settings: %s=%s is out of 0 to 100: %d", key.c_str(), value.c_str(), held);
            }
        } else if (key == "eq") {
            // A preset by its name; another keeps flat.
            audio::EqPreset p;
            ok = audio::eq_from_name(value, p);
            if (ok) s.eq = value;
        } else if (key == "eq_low" || key == "eq_mid" || key == "eq_high") {
            // A band in dB, a number out of -12 to 12 held to it.
            if ((ok = number(value, -2000000000, 2000000000, n))) {
                const int held = audio::clamp_band(n);
                (key == "eq_low" ? s.eq_low : key == "eq_mid" ? s.eq_mid : s.eq_high) = held;
                if (held != n) jvm::log("player: settings: %s=%s is out of -12 to 12: %d", key.c_str(), value.c_str(), held);
            }
        } else if (key == "language") {
            // The launcher's languages; another keeps the computer's (host_locale).
            ok = value == "en" || value == "ko";
            if (ok) s.language = value;
        } else if (key == "keyboard") {
            // Keyboard play on or off.
            ok = value == "on" || value == "off";
            if (ok) s.keyboard = value == "on";
        } else if (key == "keys_2line" || key == "keys_3line" || key == "keys_4line") {
            // The mode by the digit in its key; its lanes as written (the names are read in any case), so that the log
            // names a key it does not know as it was written.
            const int count = key[5] - '0';
            keys::Lanes lanes;
            std::string why;
            if (!keys::parse(raw, count, lanes, why)) {
                // As written, with why: a person who edits the file sees what to change. The mode's default stays.
                jvm::log("player: settings: %s=%s cannot be read (%s): the default stays", key.c_str(), raw.c_str(), why.c_str());
                continue;
            }
            s.lanes[count - 2] = lanes;
        } else {
            jvm::log("player: settings: %s is no setting of this player's: left out", key.c_str());
            continue;
        }
        if (!ok) jvm::log("player: settings: %s=%s cannot be read: the default stays", key.c_str(), value.c_str());
    }
    {
        std::lock_guard lock(g_file_lock);
        g_file_colour = s.colour;
        g_file_hd = s.sharper_pictures;
    }
    // The picture's passes by the names the file uses, for the line below.
    static const char* const kUpscalers[] = {"bilinear", "fsr1", "nis"};
    static const char* const kAntiAliasing[] = {"off", "cmaa2", "smaa"};
    static const char* const kCorners[] = {"off", "top left", "top right", "bottom left", "bottom right"};
    jvm::log("player: settings: %s, %s, vsync %s, fps %s, render %d%% (upscaler %s), anti-aliasing %s, frame counter %s; sound %s, %s, %s buffer, "
             "volume %d%%",
             s.fullscreen ? "full screen" : "a window",
             s.window_w ? (std::to_string(s.window_w) + "x" + std::to_string(s.window_h)).c_str() : "sized to the display",
             s.vsync ? "on" : "off", s.fps > 0 ? std::to_string(static_cast<int>(s.fps)).c_str() : "the display's",
             s.render_scale, kUpscalers[static_cast<int>(s.upscaler)], kAntiAliasing[static_cast<int>(s.anti_aliasing)],
             kCorners[static_cast<int>(s.show_fps)],
             s.audio_device.empty() ? "the default device" : "a chosen device", s.audio_exclusive ? "exclusive" : "shared",
             s.audio_buffer == 0 ? "a low" : s.audio_buffer == 1 ? "a normal" : "a safe", s.volume);
    jvm::log("player: settings: high-resolution textures %s", s.sharper_pictures ? "on" : "off");
    // The picture's colour on a line of its own, when it is not the game's.
    if (!s.colour.own())
        jvm::log("player: settings: brightness %+d, contrast %+d, saturation %+d, gamma %+d", s.colour.brightness, s.colour.contrast, s.colour.saturation,
                 s.colour.gamma);
    // The rest of the sound on a line of its own.
    jvm::log("player: settings: music %d%%, effects %d%% of the volume; equaliser %s (low %+d, middle %+d, high %+d dB)", s.music_volume,
             s.effects_volume, s.eq.c_str(), s.eq_low, s.eq_mid, s.eq_high);
    // The language on a line of its own: the launcher's when it chose one, else the computer's.
    jvm::log("player: settings: language %s", s.language.empty() ? "the computer's" : s.language.c_str());
    // Keyboard play on a line of its own too: each mode's keys as the file names them, or off.
    if (s.keyboard) {
        jvm::log("player: settings: keyboard play on: 2 LINE %s, 3 LINE %s, 4 LINE %s", keys::text(s.lanes[0]).c_str(), keys::text(s.lanes[1]).c_str(),
                 keys::text(s.lanes[2]).c_str());
    } else {
        jvm::log("player: settings: keyboard play off: every key is the game's");
    }
    return true;
}

std::string& settings_path() {
    static std::string path;
    return path;
}

bool save_settings_keys(const std::string& path, const std::vector<std::pair<std::string, std::string>>& changes) {
    if (path.empty() || changes.empty()) return false;
    std::lock_guard lock(g_file_lock);
    // The file as it is now, read just before writing: every line kept but the keys changed, which take their new values
    // in their places, so that what the launcher wrote meanwhile (another key, or one of these the panel did not
    // change) stays. One that is there and cannot be read is left alone: written from here it would lose all the others.
    std::vector<std::string> lines;
    {
        bool there = false;
        std::ifstream in = open_settings(path, there);
        if (!in && there) return false;
        std::string line;
        while (in && std::getline(in, line)) lines.push_back(line);
        if (in.bad()) return false;
    }
    // Windows' line ends when the file has them (the launcher writes either; the whole file keeps what it had).
    bool crlf = false;
    for (std::string& line : lines) {
        if (!line.empty() && line.back() == '\r') {
            crlf = true;
            line.pop_back();
        }
    }
    // The sound's keys in the contract's order, for where one the file has not goes: after the last of the sound's keys
    // before it in that order that the file has (volume first), else at the end.
    static const char* const kOrder[] = {"volume", "music_volume", "effects_volume", "eq", "eq_low", "eq_mid", "eq_high"};
    auto rank = [](const std::string& key) {
        for (int i = 0; i < 7; ++i) {
            if (key == kOrder[i]) return i;
        }
        return -1;
    };
    for (const auto& [key, value] : changes) {
        bool found = false;
        std::size_t after = std::string::npos;
        int after_rank = -1;
        for (std::size_t i = 0; i < lines.size(); ++i) {
            std::string k, raw;
            if (!key_value(lines[i], i == 0, k, raw)) continue;
            if (k == key) {
                // Its value now, past a byte order mark on the first line; a later line of the same key too (a file read
                // takes the last one).
                const bool bom = i == 0 && lines[i].compare(0, kBom.size(), kBom) == 0;
                lines[i] = (bom ? kBom : std::string()) + key + "=" + value;
                found = true;
                continue;
            }
            // The latest of the sound's keys before this one in the order: the new line goes after it.
            const int r = rank(k);
            if (r >= 0 && r < rank(key) && r >= after_rank) {
                after_rank = r;
                after = i;
            }
        }
        if (found) continue;
        const std::size_t at = after == std::string::npos ? lines.size() : after + 1;
        lines.insert(lines.begin() + static_cast<std::ptrdiff_t>(at), key + "=" + value);
    }
    // A temporary file beside it, then a rename over it: a reader sees the old file or the new one, never half.
    const std::string temp = path + ".player.tmp";
    std::error_code error;
    {
        std::ofstream out(utf8_path(temp), std::ios::binary | std::ios::trunc);
        for (const std::string& line : lines) out << line << (crlf ? "\r\n" : "\n");
        out.close();
        if (!out) {
            // A full disk: the file as it was, and nothing half written beside it.
            std::filesystem::remove(utf8_path(temp), error);
            return false;
        }
    }
    // std::filesystem::rename replaces the file there (MoveFileEx's replace on Windows, rename(2) elsewhere); Windows refuses
    // it while another program has the file open: again, for a moment.
    for (int i = 0;; ++i) {
        std::filesystem::rename(utf8_path(temp), utf8_path(path), error);
        if (!error) break;
        if (i == kTries) {
            std::filesystem::remove(utf8_path(temp), error);
            return false;
        }
        std::this_thread::sleep_for(kMoment);
    }
    // The file holds these now: no change of the launcher's.
    for (const auto& [key, value] : changes) {
        int n = 0;
        int* one = colour_key(key, g_file_colour);
        if (one && number(value, picture::kColourLeast, picture::kColourMost, n)) *one = n;
        if (key == "hd_textures") g_file_hd = value == "on";
    }
    return true;
}

void sound_options(const Settings& s, audio::Options& out) {
    out.device = s.audio_device;
    out.exclusive = s.audio_exclusive;
    out.buffer = s.audio_buffer;
    out.volume = s.volume;
    // The rest of the sound's controls (sound_mix.h): music and effects as shares of the volume, the equaliser's preset
    // and the bands a custom one has.
    out.levels.master = s.volume;
    out.levels.music = s.music_volume;
    out.levels.effects = s.effects_volume;
    audio::eq_from_name(s.eq, out.levels.eq);
    out.levels.custom = {s.eq_low, s.eq_mid, s.eq_high};
}

std::string settings_language(const std::string& path) {
    bool there = false;
    std::ifstream f = open_settings(path, there);
    std::string line, key, raw, found;
    bool first = true;
    // The last language= line, as load_settings reads them (a later line wins), and nothing said: the log is not yet
    // in its place.
    while (f && std::getline(f, line)) {
        const bool read = key_value(line, first, key, raw);
        first = false;
        if (!read || key != "language") continue;
        const std::string value = lower(raw);
        // Only a language the player speaks; another leaves the computer's.
        if (value == "en" || value == "ko") found = value;
    }
    return found;
}

}  // namespace player
