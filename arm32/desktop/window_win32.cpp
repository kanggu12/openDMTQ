// The player's window on Windows: a frame window and, inside it, the game's own window, a child that the game's EGL
// surface draws into through ANGLE. The child's handle (HWND) is what the game gets as its ANativeWindow (ndk.cpp) and
// what ANGLE's EGL takes as the native window, so the runtime's EGL bridge passes it on as it is. The Java side is an
// android.view.Surface naming it.
//
// The game's window keeps the screen's own pixels (per-monitor DPI awareness): the game renders at the size Windows
// shows, not at a smaller one stretched. It fills the frame while the frame's shape is one the game lays itself out for,
// from a tablet's 4:3 to a long phone's 21:9; a frame of another shape (a portrait monitor in full screen) gets the
// largest such area, centred, with black around it. When its size changes (the frame resized, full screen, another
// display's scaling) the game is told, as Android tells it (surface_changed).
//
// The display the window is on gives the frame rate: its exact refresh rate from the display configuration, and its
// refreshes from DXGI's wait for them, on a thread of its own (pacing.h). Both are read again when the window moves to
// another display or a display's mode changes.
//
// Input: a touch screen's fingers (several at once, through the pointer messages, with the time the screen saw each), a
// pen and the mouse's left button are the game's fingers, and the wheel a finger's drag that scrolls. Windows' own
// touch feedback and gestures stay out of the game's way (no circles, no press-and-hold, no edge swipes in full
// screen), and the UI thread takes each event as it comes. The keyboard types into the soft keyboard while the game
// asks for text, through a text field of the window's that it focuses meanwhile (Windows' touch keyboard offers itself
// there on a PC without a keyboard); otherwise its keys are the phone's, Escape the Back key (it closes what is open;
// in a song the game does nothing with it, and its own pause button pauses). While a song is being played, the lane
// keys of keyboard play are its lanes' instead (keyplay.cpp), by their places on the keyboard whatever the layout, and
// every one lets go when the window loses the keyboard, is minimised, or the question before quitting comes. No key
// switches full screen or quits: full screen is the overlay's bar's button (or the launcher's Screen page before a
// start), quitting the bar's X, which asks first; F11, Alt+Enter and Alt+F4 do nothing.
#include "player.h"

#include "keyplay.h"

#include "overlay_scale.h"
#include "overlay_win32.h"
#include "post_pass.h"
#include "sharper.h"
#include "refresh_meter.h"
#include "offscreen.h"
#include "pacing.h"

#include <windows.h>
#include <dxgi.h>
#include <imm.h>
#include <inspectable.h>
#include <propsys.h>
#include <shellapi.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <cwchar>
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <iterator>
#include <map>
#include <set>
#include <string>
#include <filesystem>
#include <thread>
#include <vector>

namespace arm32 {
// live_desktop.cpp: the game held still (the question before quitting is up, or the window is minimised), or going on.
void desktop_live_paused(bool paused);
// The player's stats (ARM32_STATS; log.cpp): the overlay says what its pictures cost with them.
extern bool g_stats;
}  // namespace arm32

namespace player {

namespace {

// The frame (title, border, the black around the game) and the game's window in it.
HWND g_frame = nullptr;
HWND g_window = nullptr;
// The close button was pressed.
bool g_closed = false;
// The window is open and the game has its surface: size changes are the game's to hear from then on.
bool g_started = false;
// Whether the mouse's left button is down (a finger on the screen).
bool g_pressed = false;
// Full screen: the frame's place and style before, to go back to.
bool g_fullscreen = false;
WINDOWPLACEMENT g_placement{};
// Whether the frame is minimised (by the bar's minimise, the taskbar or Windows), as the log tells it once each way.
bool g_minimised = false;
// A UTF-16 high surrogate from WM_CHAR, waiting for its low half.
wchar_t g_high = 0;
// The keys held down, as the phone's keys, with how often each has repeated: lifted when the window loses the keyboard.
std::map<WPARAM, int> g_keys_down;
// The UI thread, which a job posted to its looper wakes (wait_for_events), and the text field the keyboard types into
// while the game asks for text (soft_keyboard).
DWORD g_ui_thread = 0;
HWND g_edit = nullptr;
// Whether the last input on the game was a touch (a pen's too): the touch keyboard then offers itself for text.
bool g_last_touch = false;
// The game's area in the window's pixels. The game draws at app()'s size, which is the area's own or, with a render
// scale below 100 % in the PC's settings, that share of it, and ANGLE stretches its picture over the area (pacing.h's
// g_window_fixed_size). Input comes in the area's pixels and goes to the game in its own.
int g_area_w = 0, g_area_h = 0;
// Quit the game chosen on the overlay's question, to the frame: the bar's X and the window's own close ask it first.
constexpr UINT kQuitMessage = WM_APP + 1;
// A check's character for the input method (PLAYER_KEYS ime=): composed on the text field's own thread, where the input
// context lives. wParam the character, lParam 1 to compose it and 2 to finish it.
constexpr UINT kImeMessage = WM_APP + 2;
// A check's planned key (PLAYER_KEYS): when it was posted, on the steady clock in nanoseconds (0: none waits), so that
// the window says how long it waited before the UI thread took it, which is when the key is stamped for the game.
std::atomic<long long> g_key_posted{0};
// A check's trace of the mouse on the game's window (PLAYER_TRACE_INPUT=1): each press and release said in the log, where
// the game has it, so that a check sees a click reach the game through what the overlay draws over it.
bool trace_input() {
    static const bool on = [] {
        const char* v = std::getenv("PLAYER_TRACE_INPUT");
        return v && *v && *v != '0';
    }();
    return on;
}
// Which window a trace line names: its class (the overlay's are OpenDMTQBar, OpenDMTQNotice and so on), or none of
// this program's.
std::string window_class(HWND h) {
    if (!h) return "to no window of this program";
    wchar_t name[128] = {};
    GetClassNameW(h, name, 128);
    char out[256] = {};
    WideCharToMultiByte(CP_UTF8, 0, name, -1, out, sizeof out, nullptr, nullptr);
    return std::string("to ") + out;
}
// The steady clock in nanoseconds, as the planned keys' poster stamps them.
long long steady_ns() { return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count(); }
// Esc is the phone's Back key, sent when it comes up: whether it went down over the game, and whether the question took
// it (Esc answering Keep playing is no Back key when it comes up).
bool g_esc_down = false, g_esc_held = false;
// A press on the overlay's handle or the game's top edge, the bar's or the game's (bar_gesture.h): a finger's (by its
// pointer id) or the mouse's (kMousePress), where and when it came down (the game's window's pixels, the touch screen's
// own time for a finger), held from the game until it says which.
overlay::BarGesture g_gesture;
constexpr UINT32 kMousePress = 0xFFFFFFFF;
UINT32 g_gesture_id = 0;
POINT g_gesture_from{};
std::int64_t g_gesture_time = 0;
// When it came down on the steady clock the gesture reads by (its long press, a flick's speed).
std::int64_t g_gesture_t0 = 0;
// The long press's timer on the game's window: a press held still this long on the handle or the edge brings the bar.
constexpr UINT_PTR kLongPressTimer = 11;
// A check's finger (PLAYER_KEYS tap= and swipe=), posted to the game's window: wParam its phase (0 down, 1 up, 2 move)
// and id, lParam its place in the game's window. It takes the same way as a touch screen's.
constexpr UINT kTestFinger = WM_APP + 3;
// The touch screen's fingers and the pens on the game now, by their ids: with the mouse's button, whether anything is
// down on the game, which the overlay hears of with each press and release (no bar from the top while one is).
std::set<UINT32> g_contacts;
// Whether anything is down on the game: the mouse's button, a finger or a pen, or a lane key of keyboard play. The
// overlay's bar waits while it is (overlay::game_pressed).
bool anything_down() { return g_pressed || !g_contacts.empty() || keyplay_any_down(); }
// A key's place on the keyboard from its message: the scan code and the extended flag Windows gives with it (bits 16 to
// 24), or, for a key that a program sent with none, the place where the keyboard layout has its virtual key.
void key_place(WPARAM vk, LPARAM l, unsigned& scan, bool& extended) {
    scan = static_cast<unsigned>((l >> 16) & 0xff);
    extended = ((l >> 24) & 1) != 0;
    if (scan) return;
    // The extended keys come with Windows' E0 (or E1) before their scan code.
    const UINT place = MapVirtualKeyW(static_cast<UINT>(vk), MAPVK_VK_TO_VSC_EX);
    scan = place & 0xff;
    extended = (place & 0xff00) == 0xe000 || (place & 0xff00) == 0xe100;
}

// The shapes the game lays itself out for: a tablet's 4:3 to a long phone's 21:9. Beyond them its screens fall apart
// (a portrait shape squeezes its whole layout into the middle).
constexpr double kNarrowest = 4.0 / 3.0, kWidest = 21.0 / 9.0;

// The display the frame is on, for its refresh rate and refreshes, and a display's mode change for the refresh thread.
std::atomic<HMONITOR> g_monitor{nullptr};
// The refresh rate that display's mode gives (watch_display), for the log when its refreshes keep another.
std::atomic<double> g_monitor_hz{0};
// Whether that rate is the system's exact one (the display configuration's fraction), not GDI's whole hertz or a check's
// --refresh: the refresh meter takes a small difference from a rate in whole hertz alone (refresh_meter.h).
std::atomic<bool> g_monitor_exact{false};
std::atomic<bool> g_displays_changed{false};

// android.view.Surface: the window it stands for.
class Surface : public jvm::Object {
public:
    Surface(jvm::Class* cls, HWND window) : Object(cls), window(window) {}
    const HWND window;
};

jvm::Ref<jvm::Object> g_surface;

// The monotonic clock, as the runtime's pacing reads it (the Windows layer's clock_gettime).
std::int64_t now_ns() {
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<std::int64_t>(ts.tv_sec) * 1000000000 + ts.tv_nsec;
}

std::string narrow(const wchar_t* s) {
    int n = WideCharToMultiByte(CP_UTF8, 0, s, -1, nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<std::size_t>(n > 0 ? n - 1 : 0), '\0');
    if (n > 1) WideCharToMultiByte(CP_UTF8, 0, s, -1, out.data(), n, nullptr, nullptr);
    return out;
}

// A point on the game's window, in its pixels, as the game's: the same, or smaller by the render scale.
float game_x(int x) { return g_area_w > 0 ? static_cast<float>(x) * static_cast<float>(app().width) / static_cast<float>(g_area_w) : static_cast<float>(x); }
float game_y(int y) { return g_area_h > 0 ? static_cast<float>(y) * static_cast<float>(app().height) / static_cast<float>(g_area_h) : static_cast<float>(y); }

// The dpi of the display a window is on, as Windows scales it there (96 at 100 %); 0 where Windows cannot say (before
// Windows 10 1607, which has the call).
UINT window_dpi(HWND h) {
    using DpiOf = UINT(WINAPI*)(HWND);
    static HMODULE user = GetModuleHandleW(L"user32.dll");
    static auto dpi_of = reinterpret_cast<DpiOf>(user ? GetProcAddress(user, "GetDpiForWindow") : nullptr);
    return dpi_of && h ? dpi_of(h) : 0;
}

// The frame's outer size for a client area of w by h at the frame's own scaling (Windows 10 1607 has the call that
// takes it; an older Windows sizes by the system's).
SIZE frame_size(int w, int h) {
    RECT r{0, 0, w, h};
    using ForDpi = BOOL(WINAPI*)(LPRECT, DWORD, BOOL, DWORD, UINT);
    static HMODULE user = GetModuleHandleW(L"user32.dll");
    static auto for_dpi = reinterpret_cast<ForDpi>(user ? GetProcAddress(user, "AdjustWindowRectExForDpi") : nullptr);
    const DWORD style = static_cast<DWORD>(GetWindowLongW(g_frame, GWL_STYLE));
    // A tool window's title bar is a shorter one (a test's unlisted window, window_unlisted): that style is asked about
    // too, so that its game's area is the size asked for as well. A player's window never has it, and its frame is the
    // size it always was.
    const DWORD ex = static_cast<DWORD>(GetWindowLongW(g_frame, GWL_EXSTYLE)) & WS_EX_TOOLWINDOW;
    const UINT dpi = window_dpi(g_frame);
    if (for_dpi && dpi) for_dpi(&r, style, FALSE, ex, dpi);
    else AdjustWindowRectEx(&r, style, FALSE, ex);
    return SIZE{r.right - r.left, r.bottom - r.top};
}

// The game's window in the frame: all of its client area while that has a shape the game lays itself out for, else the
// largest such area in the middle. The game hears of a new size.
void place_game() {
    if (!g_frame || !g_window) return;
    RECT c{};
    GetClientRect(g_frame, &c);
    const int cw = c.right - c.left, ch = c.bottom - c.top;
    // Minimized: the game keeps its size.
    if (cw <= 0 || ch <= 0) return;
    int w = cw, h = ch;
    const double shape = static_cast<double>(cw) / static_cast<double>(ch);
    if (shape > kWidest) w = static_cast<int>(std::lround(ch * kWidest));
    else if (shape < kNarrowest) h = static_cast<int>(std::lround(cw / kNarrowest));
    MoveWindow(g_window, (cw - w) / 2, (ch - h) / 2, w, h, TRUE);
    // The text field stays under the game's window, out of sight whatever the black around it.
    if (g_edit) SetWindowPos(g_edit, HWND_BOTTOM, (cw - w) / 2, (ch - h) / 2, 1, 1, SWP_NOACTIVATE);
    // What the game draws at: the area, or its share by the render scale, of the same shape; the surface is made at
    // that size and stretched over the area (egl_bridge.cpp).
    const int scale = settings().render_scale;
    const DrawSize drawn = draw_size(w, h, scale);
    const int dw = drawn.w, dh = drawn.h;
    g_area_w = w;
    g_area_h = h;
    arm32::g_window_fixed_size.store(scale < 100 ? (static_cast<std::int64_t>(dw) << 32) | dh : 0);
    // The size the game draws at, always: a redirected frame's size with no call into EGL at each swap (offscreen.h).
    arm32::g_offscreen_size.store((static_cast<std::int64_t>(dw) << 32) | dh);
    const bool changed = dw != app().width || dh != app().height;
    app().width = dw;
    app().height = dh;
    if (changed && g_started) surface_changed();
}

// The refresh rate of a display: exact from the display configuration (240084/1000 Hz), else GDI's whole hertz; 0 when
// neither says. `signal` gets the rate of the signal the display is sent, from the same configuration's target mode (0:
// not given): the log says it where it differs, as a display on Windows 11's dynamic refresh rate may. `exact` says
// whether the rate is the configuration's.
double monitor_rate(HMONITOR m, MONITORINFOEXW& mi, double* signal = nullptr, bool* exact = nullptr) {
    if (signal) *signal = 0;
    if (exact) *exact = false;
    mi.cbSize = sizeof mi;
    if (!GetMonitorInfoW(m, &mi)) return 0;
    UINT32 np = 0, nm = 0;
    if (GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, &np, &nm) == ERROR_SUCCESS) {
        std::vector<DISPLAYCONFIG_PATH_INFO> paths(np);
        std::vector<DISPLAYCONFIG_MODE_INFO> modes(nm);
        if (QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, &np, paths.data(), &nm, modes.data(), nullptr) == ERROR_SUCCESS) {
            for (UINT32 i = 0; i < np; ++i) {
                // The path whose source is this monitor's GDI device (\\.\DISPLAY1).
                DISPLAYCONFIG_SOURCE_DEVICE_NAME source{};
                source.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME;
                source.header.size = sizeof source;
                source.header.adapterId = paths[i].sourceInfo.adapterId;
                source.header.id = paths[i].sourceInfo.id;
                if (DisplayConfigGetDeviceInfo(&source.header) != ERROR_SUCCESS) continue;
                if (std::wcscmp(source.viewGdiDeviceName, mi.szDevice) != 0) continue;
                const DISPLAYCONFIG_RATIONAL& r = paths[i].targetInfo.refreshRate;
                // The target mode's vertical rate, when the path names its mode.
                const UINT32 mode = paths[i].targetInfo.modeInfoIdx;
                if (signal && mode < nm && modes[mode].infoType == DISPLAYCONFIG_MODE_INFO_TYPE_TARGET) {
                    const DISPLAYCONFIG_RATIONAL& v = modes[mode].targetMode.targetVideoSignalInfo.vSyncFreq;
                    if (v.Numerator && v.Denominator) *signal = static_cast<double>(v.Numerator) / static_cast<double>(v.Denominator);
                }
                if (r.Numerator && r.Denominator) {
                    if (exact) *exact = true;
                    return static_cast<double>(r.Numerator) / static_cast<double>(r.Denominator);
                }
            }
        }
    }
    DEVMODEW dm{};
    dm.dmSize = sizeof dm;
    if (EnumDisplaySettingsW(mi.szDevice, ENUM_CURRENT_SETTINGS, &dm) && dm.dmDisplayFrequency > 1) return dm.dmDisplayFrequency;
    return 0;
}

// The display the frame is on, read again when that is another one or `changed` (a display's mode changed): its rate
// for the runtime (or the one --refresh named, for a display that gives none, as a test's), and the display for the
// refresh thread.
void watch_display(bool changed) {
    if (!g_frame) return;
    HMONITOR m = MonitorFromWindow(g_frame, MONITOR_DEFAULTTONEAREST);
    if (m == g_monitor.load() && !changed) return;
    MONITORINFOEXW mi{};
    double signal = 0;
    bool exact = false;
    const double hz = monitor_rate(m, mi, &signal, &exact);
    g_monitor_hz.store(hz);
    // A check's --refresh is a rate in whole hertz too.
    g_monitor_exact.store(exact && !app().refresh_set);
    // A rate below 20 Hz, or none, is no display's to pace by: frames then go as they would without one.
    const double rate = app().refresh_set ? static_cast<double>(app().refresh) : hz;
    arm32::g_display_interval.store(rate >= 20 ? std::llround(1e9 / rate) : 0);
    if (changed) g_displays_changed.store(true);
    const bool moved = g_monitor.load() && m != g_monitor.load();
    g_monitor.store(m);
    // In full screen on another display (Win+Shift+arrow): over the whole of that one.
    if (moved && g_fullscreen) {
        SetWindowPos(g_frame, nullptr, mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right - mi.rcMonitor.left, mi.rcMonitor.bottom - mi.rcMonitor.top,
                     SWP_NOZORDER | SWP_NOACTIVATE);
    }
    // The signal's rate too where it is not the mode's (a dynamic refresh rate's display, perhaps).
    char sent[64] = "";
    if (signal > 0 && std::fabs(signal - hz) > hz * 0.002) std::snprintf(sent, sizeof sent, " (its signal at %.3f Hz)", signal);
    jvm::log("player: the window is on %s, %ldx%ld at %.3f Hz%s%s", narrow(mi.szDevice).c_str(), mi.rcMonitor.right - mi.rcMonitor.left,
             mi.rcMonitor.bottom - mi.rcMonitor.top, hz, sent, app().refresh_set ? " (the rate given is used)" : "");
}

// DXGI's output that shows a display, or null (a remote session's, or one gone).
IDXGIOutput* output_for(IDXGIFactory1* factory, HMONITOR m) {
    IDXGIAdapter1* adapter = nullptr;
    for (UINT i = 0; SUCCEEDED(factory->EnumAdapters1(i, &adapter)); ++i) {
        IDXGIOutput* out = nullptr;
        for (UINT j = 0; SUCCEEDED(adapter->EnumOutputs(j, &out)); ++j) {
            DXGI_OUTPUT_DESC d{};
            if (SUCCEEDED(out->GetDesc(&d)) && d.Monitor == m) {
                adapter->Release();
                return out;
            }
            out->Release();
        }
        adapter->Release();
    }
    return nullptr;
}

// Windows 11's dynamic refresh rate (a laptop's or tablet's panel set to "Dynamic" in the display's settings, 60 Hz or
// 120, 144, 165, 180, 240 Hz): the panel runs at 60 Hz unless a program asks for its boost, and DXGI shows every program
// a steady 60 Hz from it (v-blank virtualization), its refreshes and its swaps alike, so that a game on such a panel ran
// at 60 whatever its mode said, with vsync on or off. The player sees the real refreshes (once, before any swap chain
// or wait for a refresh: DXGIDisableVBlankVirtualization) and asks for the boost while its window is shown
// (DCompositionBoostCompositorClock), and lets it go while minimised. Both from Windows 11 (build 22502) on, looked up
// by name: an older Windows has neither and no dynamic refresh rate either. Said in the log, as they were taken.
// A check's switch (PLAYER_DRR): "novirt" keeps the virtualization, "noboost" asks for no boost, "off" both.
bool drr_skips(const char* what) {
    const char* v = std::getenv("PLAYER_DRR");
    return v && (std::strcmp(v, "off") == 0 || std::strcmp(v, what) == 0);
}

void see_real_refreshes() {
    if (drr_skips("novirt")) {
        jvm::log("player: dynamic refresh rate: v-blank virtualization kept (PLAYER_DRR)");
        return;
    }
    HMODULE dxgi = LoadLibraryExW(L"dxgi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    using Disable = HRESULT(WINAPI*)();
    const auto disable = reinterpret_cast<Disable>(dxgi ? GetProcAddress(dxgi, "DXGIDisableVBlankVirtualization") : nullptr);
    if (!disable) {
        jvm::log("player: dynamic refresh rate: no v-blank virtualization to turn off on this Windows");
        return;
    }
    const HRESULT hr = disable();
    jvm::log("player: dynamic refresh rate: v-blank virtualization %s (0x%08lx)", SUCCEEDED(hr) ? "off: the display's real refreshes" : "kept",
             static_cast<unsigned long>(hr));
}

void boost_refreshes(bool on) {
    // Asked once each way: the system counts each request, and one taken back is one let go.
    static bool boosted = false;
    if (on == boosted || drr_skips("noboost")) return;
    static HMODULE dcomp = LoadLibraryExW(L"dcomp.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    using Boost = HRESULT(WINAPI*)(BOOL);
    static const auto boost = reinterpret_cast<Boost>(dcomp ? GetProcAddress(dcomp, "DCompositionBoostCompositorClock") : nullptr);
    static bool said_none = false;
    if (!boost) {
        if (!said_none) jvm::log("player: dynamic refresh rate: no boost to ask for on this Windows");
        said_none = true;
        return;
    }
    const HRESULT hr = boost(on ? TRUE : FALSE);
    if (SUCCEEDED(hr)) boosted = on;
    jvm::log("player: dynamic refresh rate: the boost %s (0x%08lx)", on ? (SUCCEEDED(hr) ? "asked for" : "not given") : "let go",
             static_cast<unsigned long>(hr));
}

// The picture's colour and its HD textures as they are set now, by the launcher or by the overlay's panel.
std::mutex g_picture_lock;
overlay::PictureSet g_picture;

overlay::PictureSet picture_now() {
    std::lock_guard<std::mutex> l(g_picture_lock);
    overlay::PictureSet p = g_picture;
    const SharperSays says = sharper_says();
    p.says = says == SharperSays::kMemory     ? overlay::PictureSays::kMemory
             : says == SharperSays::kSoftware ? overlay::PictureSays::kSoftware
             : says == SharperSays::kCannot   ? overlay::PictureSays::kCannot
             : says == SharperSays::kFilmSlow ? overlay::PictureSays::kFilmSlow
                                              : overlay::PictureSays::kNothing;
    return p;
}

// Set from now on: the game shows it at its next frames.
void set_picture(const overlay::PictureSet& p) {
    {
        std::lock_guard<std::mutex> l(g_picture_lock);
        g_picture = p;
    }
    settings().colour = p.colour;
    settings().sharper_pictures = p.hd;
    post_colour(p.colour);
    sharper_on(p.hd);
}

// The picture's settings that the launcher or its command line changes in the settings file: the game shows them at its next
// frames. The file is replaced whole each time, so it is there or it is not; a moment without it, or one it cannot be read in,
// leaves them as they are, and the next look reads it. Its first look is at the file as it is, which may have changed since
// the player read its settings.
void follow_picture() {
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL);
    const std::filesystem::path path = utf8_path(settings_path());
    std::error_code error;
    auto seen = std::filesystem::file_time_type::min();
    for (;;) {
        Sleep(250);
        const auto time = std::filesystem::last_write_time(path, error);
        if (error || time == seen) continue;
        const overlay::PictureSet now = picture_now();
        overlay::PictureSet read = now;
        if (!settings_picture_changed(settings_path(), read.colour, read.hd)) continue;
        seen = time;
        if (read.colour == now.colour && read.hd == now.hd) continue;
        set_picture(read);
        jvm::log("player: the picture from the settings: brightness %+d, contrast %+d, saturation %+d, gamma %+d, high-resolution textures %s", read.colour.brightness,
                 read.colour.contrast, read.colour.saturation, read.colour.gamma, read.hd ? "on" : "off");
    }
}

// The display's refreshes, as the runtime paces by them (pacing.h's g_display_vblank): DXGI wakes this thread at each
// one. A wake comes a little after its refresh and by a varying amount, so the time kept follows the wakes slowly (an
// eighth of each one's difference from where the last refreshes put it), and the refreshes in between are whole
// intervals. A wake far off that grid is not followed alone: three such in a row (the display changed its timing) start
// the grid over from the last of them. A wait that comes back at once (a display asleep, a remote session) is no refresh
// and leaves the time as it was; failures in a row look for the output again (refresh_meter.h keeps the grid). The
// interval the wakes keep is measured each second, from the wakes themselves: a display whose rate the system gave in
// whole hertz only (59 for 59.94) gets its measured interval instead, and so does one whose mode says 160 or 180 Hz while
// its refreshes come at 60 (a dynamic refresh rate not boosted), and again when they come back up.
void refresh_loop() {
    name_thread("refreshes");
    // Woken on time: the thread waits for a refresh and does almost nothing else.
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST);
    IDXGIFactory1* factory = nullptr;
    IDXGIOutput* output = nullptr;
    HMONITOR current = nullptr;
    // Where the refreshes fall and the interval they keep (refresh_meter.h), and the last wake.
    RefreshMeter meter;
    std::int64_t last = 0;
    int failures = 0;
    for (;;) {
        HMONITOR want = g_monitor.load();
        if (want != current || g_displays_changed.exchange(false) || failures >= 20) {
            if (output) output->Release();
            output = nullptr;
            // Adapters and outputs as they are now: a display added or taken away needs a new factory.
            if (factory) factory->Release();
            factory = nullptr;
            if (FAILED(CreateDXGIFactory1(__uuidof(IDXGIFactory1), reinterpret_cast<void**>(&factory)))) factory = nullptr;
            if (factory && want) output = output_for(factory, want);
            if (want != current || failures < 20) {
                jvm::log("player: the display's refreshes %s", output ? "are followed" : "cannot be followed: frames go by its rate");
            }
            current = want;
            meter.restart(!g_monitor_exact.load());
            last = 0;
            failures = 0;
            arm32::g_display_vblank.store(0);
        }
        // Not const: the swap below that takes a measured interval only from this one names it.
        std::int64_t interval = arm32::g_display_interval.load();
        if (!output || interval <= 0 || FAILED(output->WaitForVBlank())) {
            ++failures;
            Sleep(50);
            continue;
        }
        const std::int64_t t = now_ns();
        // Back at once, with no refresh in between (a display asleep): not one.
        if (last && t - last < interval / 2) {
            ++failures;
            Sleep(1);
            continue;
        }
        failures = 0;
        last = t;
        const std::int64_t real = meter.wake(t, interval);
        arm32::g_display_vblank.store(meter.phase());
        // The interval the wakes keep, when it is not the one in use: the display's real one (a rate the system gave in
        // whole hertz; a dynamic refresh rate's 60 Hz on a faster panel, or its boost back up). Taken only while nothing
        // else changed the interval meanwhile (the window moved to another display).
        const std::int64_t was = interval;
        if (real && arm32::g_display_interval.compare_exchange_strong(interval, real)) {
            const double mode = g_monitor_hz.load();
            jvm::log("player: the display refreshes every %.4f ms, not the %.4f ms in use: %.3f Hz from now on (its mode says %.3f Hz)",
                     static_cast<double>(real) / 1e6, static_cast<double>(was) / 1e6, 1e9 / static_cast<double>(real), mode);
        }
    }
}

// The frame's style in a window: a title bar to move it by and a frame to size it by, and no buttons on the title bar:
// without a system menu Windows draws neither minimise, maximise nor close, so that the game is minimised, put in full
// screen and quit from its own bar over the game. The minimise box stays, which Windows draws nothing for without the
// system menu: with it the taskbar minimises the window and brings it back with a click on its button, as any window's.
constexpr DWORD kWindowStyle = WS_OVERLAPPED | WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX;

// The window's title bar and border dark, as the launcher's header (client/opendmtq_client/theme.py: SIDEBAR #11151A,
// its words TEXT #EEF2F6), so that no white bar sits over the dark game: Windows' dark title bar (attribute 20, or 19
// before Windows 10 20H1), and on Windows 11 the header's own colours for the bar (35), its words (36) and the border
// (34). Best effort: an older Windows says no and keeps its own. dwmapi is looked up in System32 rather than linked, so
// the player starts wherever it did. Said in the log: whether the bar went dark, and whether it took the colours.
void dark_title_bar(HWND h) {
    using SetAttribute = HRESULT(WINAPI*)(HWND, DWORD, LPCVOID, DWORD);
    static const SetAttribute set = [] {
        HMODULE dwm = LoadLibraryExW(L"dwmapi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        return dwm ? reinterpret_cast<SetAttribute>(GetProcAddress(dwm, "DwmSetWindowAttribute")) : nullptr;
    }();
    if (!set) return;
    const BOOL dark = TRUE;
    const bool dark_ok = SUCCEEDED(set(h, 20, &dark, sizeof dark)) || SUCCEEDED(set(h, 19, &dark, sizeof dark));
    const COLORREF bar = RGB(0x11, 0x15, 0x1A), words = RGB(0xEE, 0xF2, 0xF6);
    const bool colours_ok = SUCCEEDED(set(h, 35, &bar, sizeof bar));
    set(h, 36, &words, sizeof words);
    set(h, 34, &bar, sizeof bar);
    static bool said = false;
    if (!said) {
        said = true;
        jvm::log("player: the title bar %s, %s", dark_ok ? "dark" : "as Windows has it", colours_ok ? "in the launcher's colours" : "in Windows' own colours");
    }
}

// The frame over the whole display it is on, without its border, and back.
void toggle_fullscreen(HWND h) {
    // A test's unlisted window (window_unlisted) stays a window: full screen covers the display nearest to it, which a
    // window kept off every monitor would put on the person's own. Said in the log, which the test reads.
    if (!g_fullscreen && window_unlisted()) {
        jvm::log("player: no full screen for a test's unlisted window: it would cover a monitor");
        return;
    }
    DWORD style = static_cast<DWORD>(GetWindowLongW(h, GWL_STYLE));
    if (!g_fullscreen) {
        MONITORINFO mi{};
        mi.cbSize = sizeof mi;
        g_placement.length = sizeof g_placement;
        if (GetWindowPlacement(h, &g_placement) && GetMonitorInfoW(MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST), &mi)) {
            // Full screen from the start (the PC's settings), before the frame first shows: back to a window, it shows.
            if (!IsWindowVisible(h)) g_placement.showCmd = SW_SHOWNORMAL;
            SetWindowLongW(h, GWL_STYLE, static_cast<LONG>(style & ~WS_OVERLAPPEDWINDOW));
            SetWindowPos(h, HWND_TOP, mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right - mi.rcMonitor.left, mi.rcMonitor.bottom - mi.rcMonitor.top,
                         SWP_NOOWNERZORDER | SWP_FRAMECHANGED);
            g_fullscreen = true;
        }
    } else {
        SetWindowLongW(h, GWL_STYLE, static_cast<LONG>(style | kWindowStyle));
        dark_title_bar(h);
        SetWindowPlacement(h, &g_placement);
        SetWindowPos(h, nullptr, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_FRAMECHANGED);
        g_fullscreen = false;
    }
    // Said in the log, which a check reads (the end-to-end test clicks the bar's chip).
    jvm::log("player: %s", g_fullscreen ? "full screen" : "in a window");
    // What is drawn over the game, again with the new state: the bar's chip shows the other way now, and the bar comes
    // down for a moment to say where it went.
    overlay::place();
    overlay::switched();
}

// A first size that fits the display the frame is on: three quarters of the height its taskbar leaves, at 16:9, and no
// wider than nine tenths of it, the pixels being the display's own. Where Windows put the frame stays, moved in as far
// as it would run off that area.
void fit_display() {
    MONITORINFO mi{};
    mi.cbSize = sizeof mi;
    if (!GetMonitorInfoW(MonitorFromWindow(g_frame, MONITOR_DEFAULTTONEAREST), &mi)) return;
    const RECT work = mi.rcWork;
    const int ww = work.right - work.left, wh = work.bottom - work.top;
    int h = wh * 3 / 4, w = h * 16 / 9;
    if (w > ww * 9 / 10) {
        w = ww * 9 / 10;
        h = w * 9 / 16;
    }
    const SIZE outer = frame_size(w, h);
    RECT at{};
    GetWindowRect(g_frame, &at);
    LONG x = std::max(work.left, std::min(at.left, work.right - outer.cx));
    LONG y = std::max(work.top, std::min(at.top, work.bottom - outer.cy));
    SetWindowPos(g_frame, nullptr, x, y, outer.cx, outer.cy, SWP_NOZORDER | SWP_NOACTIVATE);
}

// One character typed (WM_CHAR's UTF-16 units) as UTF-8, for the soft keyboard.
void typed(wchar_t c) {
    if (c >= 0xD800 && c <= 0xDBFF) {
        g_high = c;
        return;
    }
    wchar_t pair[2] = {c, 0};
    int n = 1;
    if (c >= 0xDC00 && c <= 0xDFFF && g_high) {
        pair[0] = g_high;
        pair[1] = c;
        n = 2;
    }
    g_high = 0;
    char out[8];
    int k = WideCharToMultiByte(CP_UTF8, 0, pair, n, out, sizeof out, nullptr, nullptr);
    if (k > 0) type_text(std::string(out, static_cast<std::size_t>(k)));
}

// The phone's key for a computer's key (0: the phone has none for it), and the character it types (0: none).
int phone_key(WPARAM vk, int& unicode) {
    unicode = 0;
    if (vk >= 'A' && vk <= 'Z') {
        unicode = static_cast<int>('a' + (vk - 'A'));
        return kKeycodeA + static_cast<int>(vk - 'A');
    }
    if (vk >= '0' && vk <= '9') {
        unicode = static_cast<int>(vk);
        return kKeycode0 + static_cast<int>(vk - '0');
    }
    switch (vk) {
    case VK_ESCAPE: return kKeycodeBack;
    case VK_RETURN: unicode = '\n'; return kKeycodeEnter;
    case VK_SPACE: unicode = ' '; return kKeycodeSpace;
    case VK_BACK: return kKeycodeDel;
    case VK_TAB: unicode = '\t'; return kKeycodeTab;
    case VK_UP: return kKeycodeDpadUp;
    case VK_DOWN: return kKeycodeDpadDown;
    case VK_LEFT: return kKeycodeDpadLeft;
    case VK_RIGHT: return kKeycodeDpadRight;
    case VK_PRIOR: return kKeycodePageUp;
    case VK_NEXT: return kKeycodePageDown;
    case VK_HOME: return kKeycodeHome;
    case VK_END: return kKeycodeEnd;
    case VK_DELETE: return kKeycodeForwardDel;
    default: return 0;
    }
}

// Every key still held, lifted: the window lost the keyboard, and would not see them go up.
void lift_keys() {
    // The lane keys of keyboard play too: a key held on another program's window plays no lane.
    keyplay_let_go("the window lost the keyboard");
    for (auto& [vk, repeat] : g_keys_down) {
        int unicode = 0;
        if (int code = phone_key(vk, unicode)) key(code, false, 0, unicode);
    }
    g_keys_down.clear();
}

// The wheel at screen point p turned by `delta` (WHEEL_DELTA a notch), sideways or not: the game's finger drag, when the
// point is on the game and no mouse button holds a finger down already.
void wheel_at(POINT p, int delta, bool sideways) {
    // While the question is up the game holds still: nothing of the wheel's piles up for it.
    if (g_pressed || !g_window || overlay::asking()) return;
    ScreenToClient(g_window, &p);
    if (p.x < 0 || p.y < 0 || p.x >= g_area_w || p.y >= g_area_h) return;
    float notches = static_cast<float>(delta) / WHEEL_DELTA;
    // Shift with the wheel turns it sideways, as in most programs: a turn down goes to the right.
    if (!sideways && (GetKeyState(VK_SHIFT) & 0x8000)) {
        sideways = true;
        notches = -notches;
    }
    wheel(game_x(p.x), game_y(p.y), sideways ? notches : 0.0f, sideways ? 0.0f : notches);
}

// A touch screen is the game's, as a phone's is: no circle under each finger, no square for a press and hold, no right
// click for it, no flicks. Windows 8 has the call for its touch feedback; the tablet service's property covers what still
// goes through it.
void quiet_touch(HWND h) {
    using SetFeedback = BOOL(WINAPI*)(HWND, FEEDBACK_TYPE, DWORD, UINT32, const VOID*);
    static auto set = reinterpret_cast<SetFeedback>(GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetWindowFeedbackSetting"));
    if (set) {
        const BOOL off = FALSE;
        for (FEEDBACK_TYPE t : {FEEDBACK_TOUCH_CONTACTVISUALIZATION, FEEDBACK_TOUCH_TAP, FEEDBACK_TOUCH_DOUBLETAP, FEEDBACK_TOUCH_PRESSANDHOLD,
                                FEEDBACK_TOUCH_RIGHTTAP, FEEDBACK_GESTURE_PRESSANDTAP, FEEDBACK_PEN_BARRELVISUALIZATION, FEEDBACK_PEN_TAP,
                                FEEDBACK_PEN_DOUBLETAP, FEEDBACK_PEN_PRESSANDHOLD, FEEDBACK_PEN_RIGHTTAP}) {
            set(h, t, 0, sizeof off, &off);
        }
    }
    // tpcshrd.h's flags: press and hold, pen tap and barrel feedback, flicks and their keys, smooth scrolling.
    constexpr ULONG_PTR kNoPressAndHold = 0x1, kNoPenTap = 0x8, kNoPenBarrel = 0x10, kNoFlicks = 0x10000, kNoSmoothScroll = 0x80000,
                        kNoFlickKeys = 0x100000;
    const ATOM atom = GlobalAddAtomW(L"MicrosoftTabletPenServiceProperty");
    SetPropW(h, L"MicrosoftTabletPenServiceProperty",
             reinterpret_cast<HANDLE>(kNoPressAndHold | kNoPenTap | kNoPenBarrel | kNoFlicks | kNoSmoothScroll | kNoFlickKeys));
    GlobalDeleteAtom(atom);
}

// In full screen, a finger that comes in from the screen's edge stays the game's: Windows keeps its edge swipes (the
// notifications, the task view) for windows that do not cover the screen.
void keep_edges(HWND h) {
    // PKEY_EdgeGesture_DisableTouchWhenFullscreen, as propkey.h names it.
    static const PROPERTYKEY key{{0x32CE38B2, 0x2C9A, 0x41B1, {0x9B, 0xC5, 0xB3, 0x78, 0x43, 0x94, 0xAA, 0x44}}, 2};
    IPropertyStore* store = nullptr;
    if (FAILED(SHGetPropertyStoreForWindow(h, IID_PPV_ARGS(&store))) || !store) return;
    PROPVARIANT on{};
    on.vt = VT_BOOL;
    on.boolVal = VARIANT_TRUE;
    store->SetValue(key, on);
    store->Release();
}

// When a touch screen saw a pointer's contact, on the monotonic clock (the performance counter, as the Windows layer's
// clock counts); now when Windows does not say.
std::int64_t contact_time(UINT32 id) {
    POINTER_INFO info{};
    if (!GetPointerInfo(id, &info) || !info.PerformanceCount) return now_ns();
    static const std::int64_t frequency = [] {
        LARGE_INTEGER f;
        QueryPerformanceFrequency(&f);
        return static_cast<std::int64_t>(f.QuadPart);
    }();
    const std::int64_t c = static_cast<std::int64_t>(info.PerformanceCount);
    return c / frequency * 1000000000LL + c % frequency * 1000000000LL / frequency;
}

// Windows' touch keyboard, shown and hidden for the text field through the input pane of the window (Windows 10's
// Windows.UI.ViewManagement.InputPane, by its interop for desktop windows): a field focused by the program, and not by a
// tap on it, does not bring the keyboard up by itself. The interfaces as the Windows SDK declares them.
struct IInputPaneInterop : IInspectable {
    virtual HRESULT STDMETHODCALLTYPE GetForWindow(HWND window, REFIID riid, void** pane) = 0;
};
struct IInputPane2 : IInspectable {
    virtual HRESULT STDMETHODCALLTYPE TryShow(boolean* shown) = 0;
    virtual HRESULT STDMETHODCALLTYPE TryHide(boolean* hidden) = 0;
};

void touch_keyboard(bool show) {
    using CreateString = HRESULT(WINAPI*)(PCWSTR, UINT32, HSTRING*);
    using DeleteString = HRESULT(WINAPI*)(HSTRING);
    using GetFactory = HRESULT(WINAPI*)(HSTRING, REFIID, void**);
    static HMODULE combase = LoadLibraryW(L"combase.dll");
    static auto create = reinterpret_cast<CreateString>(combase ? GetProcAddress(combase, "WindowsCreateString") : nullptr);
    static auto remove = reinterpret_cast<DeleteString>(combase ? GetProcAddress(combase, "WindowsDeleteString") : nullptr);
    static auto factory = reinterpret_cast<GetFactory>(combase ? GetProcAddress(combase, "RoGetActivationFactory") : nullptr);
    if (!create || !remove || !factory) return;
    static const IID kInterop{0x75CF2C57, 0x9195, 0x4931, {0x83, 0x32, 0xF0, 0xB4, 0x09, 0xE9, 0x16, 0xAF}};
    static const IID kPane2{0x8A6B3F26, 0x7090, 0x4793, {0x94, 0x4C, 0xC3, 0xF2, 0xCD, 0xE2, 0x62, 0x76}};
    static const wchar_t kClass[] = L"Windows.UI.ViewManagement.InputPane";
    HSTRING name = nullptr;
    if (FAILED(create(kClass, static_cast<UINT32>(std::wcslen(kClass)), &name))) return;
    IInputPaneInterop* interop = nullptr;
    IInputPane2* pane = nullptr;
    boolean done = 0;
    if (SUCCEEDED(factory(name, kInterop, reinterpret_cast<void**>(&interop))) && interop &&
        SUCCEEDED(interop->GetForWindow(g_frame, kPane2, reinterpret_cast<void**>(&pane))) && pane) {
        if (show) pane->TryShow(&done);
        else pane->TryHide(&done);
        jvm::log("player: the touch keyboard %s", show ? (done ? "is up" : "did not come up") : "is down");
    }
    if (pane) pane->Release();
    if (interop) interop->Release();
    remove(name);
}

// An input method's string for the text field: what it composes (GCS_COMPSTR) or what it has done (GCS_RESULTSTR).
std::string ime_string(HWND h, DWORD which) {
    std::string out;
    HIMC imc = ImmGetContext(h);
    if (!imc) return out;
    const LONG bytes = ImmGetCompositionStringW(imc, which, nullptr, 0);
    if (bytes > 0) {
        std::wstring w(static_cast<std::size_t>(bytes) / sizeof(wchar_t), L'\0');
        ImmGetCompositionStringW(imc, which, w.data(), static_cast<DWORD>(bytes));
        out = narrow(w.c_str());
    }
    ImmReleaseContext(h, imc);
    return out;
}

// The text field's input method stops composing and drops what it had: the game has it already (type_composing).
void ime_cancel(HWND h) {
    if (HIMC imc = ImmGetContext(h)) {
        ImmNotifyIME(imc, NI_COMPOSITIONSTR, CPS_CANCEL, 0);
        ImmReleaseContext(h, imc);
    }
}

// The player's window at a point of the game's window (the game's own, or a piece of the overlay over it that takes the
// pointer there), as Windows would send the mouse there; the point turned into that window's pixels. A check's click.
HWND window_at(POINT& in_game) {
    POINT screen = in_game;
    ClientToScreen(g_window, &screen);
    HWND hit = WindowFromPoint(screen);
    DWORD pid = 0;
    if (!hit || !GetWindowThreadProcessId(hit, &pid) || pid != GetCurrentProcessId()) return g_window;
    POINT local = screen;
    ScreenToClient(hit, &local);
    in_game = local;
    return hit;
}

// Checks press keys at seconds of their choosing (PLAYER_KEYS="@seconds:key[/hold_ms];...", the seconds from the window's
// first showing): esc, enter, space, up, down, left, right, tab, pageup, pagedown, home, end, f10, f11, alt+enter, alt+f4,
// each posted to the frame as Windows would send it, down, then up after hold_ms (50 when not given); f11, alt+enter and
// alt+f4 are there for a check to show that they do nothing. close, the window's own close (its X). bar, the overlay's bar
// as a finger drawn down from the game's top edge brings it (no key of a player's does), for a check of its way down and
// up. Three more act as the mouse and the keyboard do: click=x,y presses and lifts the mouse's first button at x,y of the
// game's pixels on the game's area; text=... types into whichever window has the keyboard then (the text field while the
// game asks for text), a key at a time, \uXXXX for a character cmd's own set would not carry and \b for Backspace; ime=...
// the same, each character composed and finished by the input method of the text field. The overlay's bar by touch and by
// holding (bar_gesture.h) through the same ways as a touch screen's fingers and the mouse: tap=x,y[/hold_ms] a finger down
// and up at x,y of the game's pixels (a long press with a long hold); swipe=x0,y0,x1,y1[/ms] a finger down at the first
// place, moved to the second over the time in steps of 8 ms, then up there; drag=x0,y0,x1,y1[/ms] the same with the mouse's
// first button; click=x,y/hold_ms holds the button. size=WxH sizes the window's game area as a person drags its frame, and
// fullscreen switches to full screen and back as the bar's button does. notice=Title|Line and livenotice=... (with the LIVE
// tag) show the server's notice as a broadcast's answer would; button=x|fullscreen|minimise|sound|picture presses that
// button of the bar's wherever the bar has it. Nothing goes through Windows' own input, and the keys reach the window while
// the game is held still (the planned taps follow the game's frames, which stop then). Keys by their place on the keyboard,
// as keyboard play takes them (keyboard_play.h's names, A to Z, 0 to 9, Space, Semicolon and the rest, or a scan code as
// 0x21): key=NAME[/hold_ms] down then up, keydown=NAME and keyup=NAME only the one, each posted with its scan code and the
// virtual key the keyboard layout has there, to the window with the keyboard. Those can go at a song's own time too,
// "@song+seconds:key=F/120", the seconds of the song's clock as the game judges its notes by, in each song played: keyboard
// play sends them at the first frame at or past their time (without it, they go nowhere). A list too long for a command
// line comes from a file: PLAYER_KEYS=file:PATH, the same items, one a line or separated by ';'.
void plan_keys() {
    const char* list = std::getenv("PLAYER_KEYS");
    if (!list || !*list) return;
    // The items, as given or from the file named.
    std::string items = list;
    if (items.rfind("file:", 0) == 0) {
        std::ifstream in(utf8_path(items.substr(5)), std::ios::binary);
        if (!in) {
            jvm::log("player: PLAYER_KEYS: no file %s", items.c_str() + 5);
            return;
        }
        items.assign(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
    }
    // What a press is: a key, a click, text, the window's close, the overlay's bar as a finger brings it, or a key by its
    // place (down and up, down only, up only).
    enum class Kind { key, click, text, ime, close, bar, place, place_down, place_up, tap, swipe, drag, size, full, notice, button };
    struct Press {
        double at;
        Kind kind;
        UINT vk;
        bool alt;
        int hold;
        std::string name;
        float x, y;
        std::wstring text;
        unsigned scan;
        // A swipe's or a drag's end, in the game's pixels.
        float x1 = 0, y1 = 0;
    };
    std::vector<Press> presses;
    // The keys at songs' times, for keyboard play to send.
    std::vector<SongKey> song_keys;
    for (const char* p = items.c_str();;) {
        // Between items: their ';', and a file's line ends and spaces.
        while (*p == ';' || *p == '\n' || *p == '\r' || *p == ' ' || *p == '\t') ++p;
        if (*p != '@') break;
        // At a song's time, or at seconds from the window's first showing.
        const bool at_song = std::strncmp(p + 1, "song+", 5) == 0;
        char* end = nullptr;
        const double at = std::strtod(p + 1 + (at_song ? 5 : 0), &end);
        if (*end != ':') break;
        const char* name = end + 1;
        const char* stop = name;
        // Text runs to the next item: a '/' in it is the text's, not a hold.
        const bool is_text = std::strncmp(name, "text=", 5) == 0 || std::strncmp(name, "ime=", 4) == 0;
        // A notice's words too run to the next item, a '/' in them theirs.
        const bool is_words = is_text || std::strncmp(name, "notice=", 7) == 0 || std::strncmp(name, "livenotice=", 11) == 0;
        // ime= is text the input method composes: the same reading after its shorter name.
        const bool is_ime = std::strncmp(name, "ime=", 4) == 0;
        while (*stop && *stop != ';' && *stop != '\n' && *stop != '\r' && (is_words || *stop != '/')) ++stop;
        const std::string key(name, static_cast<std::size_t>(stop - name));
        int hold = 50;
        if (*stop == '/') hold = static_cast<int>(std::strtol(stop + 1, const_cast<char**>(&stop), 10));
        // A key by its place: its name's scan code, or the scan code itself in hex.
        const bool by_place = key.rfind("key=", 0) == 0 || key.rfind("keydown=", 0) == 0 || key.rfind("keyup=", 0) == 0;
        if (by_place) {
            const std::string place = key.substr(key.find('=') + 1);
            unsigned scan = keys::scan_of(place);
            if (!scan && place.rfind("0x", 0) == 0) scan = static_cast<unsigned>(std::strtoul(place.c_str() + 2, nullptr, 16)) & 0xff;
            const Kind kind = key[3] == '=' ? Kind::place : key[3] == 'd' ? Kind::place_down : Kind::place_up;
            if (!scan) {
                jvm::log("player: PLAYER_KEYS: no key \"%s\"", key.c_str());
            } else if (at_song) {
                // At the song's time: down, and up after its hold, in the song's own clock.
                if (kind != Kind::place_up) song_keys.push_back({at * 1000.0, scan, true});
                if (kind != Kind::place_down) song_keys.push_back({at * 1000.0 + (kind == Kind::place ? hold : 0), scan, false});
            } else {
                presses.push_back({at, kind, 0, false, hold, key, 0, 0, {}, scan});
            }
            p = *stop == ';' ? stop + 1 : stop;
            continue;
        }
        // Only keys by their place go at a song's time.
        if (at_song) {
            jvm::log("player: PLAYER_KEYS: \"%s\" cannot go at a song's time (only key=, keydown= and keyup= do)", key.c_str());
            p = *stop == ';' ? stop + 1 : stop;
            continue;
        }
        // Each name's key and whether Alt is held with it. F11, Alt+Enter and Alt+F4 do nothing in the window: they stay
        // here so that a check can press them and see that nothing happens.
        static const std::map<std::string, std::pair<UINT, bool>> names = {
            {"esc", {VK_ESCAPE, false}}, {"enter", {VK_RETURN, false}}, {"space", {VK_SPACE, false}}, {"up", {VK_UP, false}},
            {"down", {VK_DOWN, false}}, {"left", {VK_LEFT, false}}, {"right", {VK_RIGHT, false}}, {"tab", {VK_TAB, false}},
            {"pageup", {VK_PRIOR, false}}, {"pagedown", {VK_NEXT, false}}, {"home", {VK_HOME, false}}, {"end", {VK_END, false}},
            {"f10", {VK_F10, false}}, {"f11", {VK_F11, false}}, {"alt+enter", {VK_RETURN, true}}, {"alt+f4", {VK_F4, true}}};
        if (auto it = names.find(key); it != names.end()) {
            presses.push_back({at, Kind::key, it->second.first, it->second.second, hold, key, 0, 0, {}, 0});
        } else if (key == "close") {
            // The window's own close, as its X or the taskbar's Close sends it.
            presses.push_back({at, Kind::close, 0, false, hold, key, 0, 0, {}, 0});
        } else if (key.rfind("size=", 0) == 0) {
            // The window's game area resized to WxH (a check's, as a person drags its frame).
            float x = 0, y = 0;
            if (std::sscanf(key.c_str() + 5, "%fx%f", &x, &y) == 2) presses.push_back({at, Kind::size, 0, false, hold, key, x, y, {}, 0});
            else jvm::log("player: PLAYER_KEYS: no size in \"%s\"", key.c_str());
        } else if (key.rfind("notice=", 0) == 0 || key.rfind("livenotice=", 0) == 0) {
            // The server's notice as the broadcast's answer gives it (its title, '|', the line under it), with the LIVE tag
            // for livenotice=: for a check of how it lies over the game and beside the bar and the sound panel.
            const bool live = key[0] == 'l';
            std::string text = key.substr(live ? 11 : 7);
            for (char& c : text) {
                if (c == '|') c = '\n';
            }
            presses.push_back({at, Kind::notice, 0, live, hold, text, 0, 0, {}, 0});
        } else if (key.rfind("button=", 0) == 0) {
            // One of the bar's buttons by its name, wherever the bar has it (x, sound, picture, minimise, fullscreen).
            static const std::map<std::string, int> buttons = {{"x", 0}, {"fullscreen", 1}, {"minimise", 2}, {"sound", 3}, {"picture", 4}};
            const auto it = buttons.find(key.substr(7));
            if (it != buttons.end()) presses.push_back({at, Kind::button, static_cast<UINT>(it->second), false, hold, key, 0, 0, {}, 0});
            else jvm::log("player: PLAYER_KEYS: no button \"%s\"", key.c_str());
        } else if (key == "fullscreen") {
            // Full screen and back, as the bar's button does.
            presses.push_back({at, Kind::full, 0, false, hold, key, 0, 0, {}, 0});
        } else if (key == "bar") {
            // The overlay's bar, as a finger drawn down from the game's top edge brings it: down for its 4 s, then up.
            presses.push_back({at, Kind::bar, 0, false, hold, key, 0, 0, {}, 0});
        } else if (key.rfind("tap=", 0) == 0) {
            // A finger's tap at x,y in the game's pixels, held its hold (a long press with a long one), through the same
            // way as a touch screen's fingers.
            float x = 0, y = 0;
            if (std::sscanf(key.c_str() + 4, "%f,%f", &x, &y) == 2) presses.push_back({at, Kind::tap, 0, false, hold, key, x, y, {}, 0});
            else jvm::log("player: PLAYER_KEYS: no tap in \"%s\"", key.c_str());
        } else if (key.rfind("swipe=", 0) == 0 || key.rfind("drag=", 0) == 0) {
            // A finger (swipe) or the mouse's button (drag) from x0,y0 to x1,y1 in the game's pixels over its hold in
            // milliseconds, a move each 8 ms, then let go there.
            const bool by_finger = key[0] == 's';
            float x0 = 0, y0 = 0, x1 = 0, y1 = 0;
            if (std::sscanf(key.c_str() + (by_finger ? 6 : 5), "%f,%f,%f,%f", &x0, &y0, &x1, &y1) == 4) {
                Press press{at, by_finger ? Kind::swipe : Kind::drag, 0, false, hold, key, x0, y0, {}, 0};
                press.x1 = x1;
                press.y1 = y1;
                presses.push_back(press);
            } else {
                jvm::log("player: PLAYER_KEYS: no way in \"%s\"", key.c_str());
            }
        } else if (key.rfind("click=", 0) == 0) {
            // x,y in the game's pixels, as PLAYER_TAPS takes them.
            float x = 0, y = 0;
            if (std::sscanf(key.c_str() + 6, "%f,%f", &x, &y) == 2) presses.push_back({at, Kind::click, 0, false, hold, key, x, y, {}, 0});
            else jvm::log("player: PLAYER_KEYS: no click in \"%s\"", key.c_str());
        } else if (is_text) {
            // UTF-8 as given, with \uXXXX read as the character it names.
            std::string utf8;
            for (std::size_t i = is_ime ? 4 : 5; i < key.size(); ++i) {
                if (key[i] == '\\' && i + 5 < key.size() && key[i + 1] == 'u') {
                    const unsigned code = static_cast<unsigned>(std::strtoul(key.substr(i + 2, 4).c_str(), nullptr, 16));
                    wchar_t one[2] = {static_cast<wchar_t>(code), 0};
                    char bytes[8] = {};
                    const int n = WideCharToMultiByte(CP_UTF8, 0, one, 1, bytes, sizeof bytes, nullptr, nullptr);
                    utf8.append(bytes, static_cast<std::size_t>(n > 0 ? n : 0));
                    i += 5;
                } else if (key[i] == '\\' && i + 1 < key.size() && key[i + 1] == 'b') {
                    // \b: the Backspace key, as when a field's text is taken back.
                    utf8 += '\b';
                    ++i;
                } else {
                    utf8 += key[i];
                }
            }
            const int n = MultiByteToWideChar(CP_UTF8, 0, utf8.c_str(), -1, nullptr, 0);
            std::wstring wide(static_cast<std::size_t>(n > 0 ? n - 1 : 0), L'\0');
            if (n > 1) MultiByteToWideChar(CP_UTF8, 0, utf8.c_str(), -1, wide.data(), n);
            presses.push_back({at, is_ime ? Kind::ime : Kind::text, 0, false, hold, (is_ime ? "composed \"" : "text \"") + utf8 + "\"", 0, 0, wide, 0});
        } else {
            // A name it does not know: said, and the rest still read.
            jvm::log("player: PLAYER_KEYS: no key \"%s\"", key.c_str());
        }
        p = *stop == ';' ? stop + 1 : stop;
    }
    std::sort(presses.begin(), presses.end(), [](const Press& a, const Press& b) { return a.at < b.at; });
    if (!song_keys.empty()) {
        // Sent by keyboard play at each song's frames; with it off, nothing would send them.
        if (settings().keyboard) jvm::log("player: PLAYER_KEYS: %zu key events at songs' times, for keyboard play to send", song_keys.size());
        else jvm::log("player: PLAYER_KEYS: %zu key events at songs' times go nowhere: keyboard play is off", song_keys.size());
        keyplay_song_keys(std::move(song_keys));
    }
    std::thread([presses] {
        const auto start = std::chrono::steady_clock::now();
        for (const Press& k : presses) {
            std::this_thread::sleep_until(start + std::chrono::milliseconds(static_cast<long long>(k.at * 1000)));
            if (k.kind == Kind::click) {
                // The game's pixels on the area's own, as the mouse would give them there.
                const int cx = g_area_w > 0 ? static_cast<int>(k.x * static_cast<float>(g_area_w) / static_cast<float>(app().width)) : static_cast<int>(k.x);
                const int cy = g_area_h > 0 ? static_cast<int>(k.y * static_cast<float>(g_area_h) / static_cast<float>(app().height)) : static_cast<int>(k.y);
                // To the window of the player's there (the game's, or a piece of the overlay over it: the bar, the
                // sound panel), as Windows sends the mouse's own; its own pixels.
                POINT at{cx, cy};
                const HWND to = window_at(at);
                jvm::log("player: %.1f s: a click at %.0f,%.0f (%d,%d on the window%s)", k.at, k.x, k.y, cx, cy, to == g_window ? "" : ", on the overlay");
                PostMessageW(to, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(at.x, at.y));
                std::this_thread::sleep_for(std::chrono::milliseconds(k.hold));
                PostMessageW(to, WM_LBUTTONUP, 0, MAKELPARAM(at.x, at.y));
                continue;
            }
            if (k.kind == Kind::tap || k.kind == Kind::swipe || k.kind == Kind::drag) {
                // The game's pixels on the window's own, as a touch screen or the mouse would give them there.
                const auto wx = [](float x) { return g_area_w > 0 ? static_cast<int>(std::lround(x * static_cast<float>(g_area_w) / static_cast<float>(app().width))) : static_cast<int>(x); };
                const auto wy = [](float y) { return g_area_h > 0 ? static_cast<int>(std::lround(y * static_cast<float>(g_area_h) / static_cast<float>(app().height))) : static_cast<int>(y); };
                // A check's finger has an id of its own, past any touch screen's.
                constexpr WPARAM kId = 0x7001;
                const bool by_finger = k.kind != Kind::drag;
                // The mouse's drag goes to the window of the player's where it starts and stays with it (as Windows'
                // capture keeps it), in that window's pixels; a check's finger to the game's window, whose way it takes.
                POINT start{wx(k.x), wy(k.y)};
                const HWND to = by_finger ? g_window : window_at(start);
                const POINT shift{start.x - wx(k.x), start.y - wy(k.y)};
                const auto send = [by_finger, to, shift](int phase, int x, int y) {
                    if (by_finger) {
                        PostMessageW(g_window, kTestFinger, (static_cast<WPARAM>(phase) << 24) | kId, MAKELPARAM(x, y));
                    } else {
                        PostMessageW(to, phase == 0 ? WM_LBUTTONDOWN : phase == 1 ? WM_LBUTTONUP : WM_MOUSEMOVE, phase == 1 ? 0 : MK_LBUTTON,
                                     MAKELPARAM(x + shift.x, y + shift.y));
                    }
                };
                jvm::log("player: %.1f s: %s", k.at, k.name.c_str());
                send(0, wx(k.x), wy(k.y));
                if (k.kind == Kind::tap) {
                    std::this_thread::sleep_for(std::chrono::milliseconds(k.hold));
                    send(1, wx(k.x), wy(k.y));
                    continue;
                }
                // The way in steps of 8 ms, the last at its end.
                const int steps = std::max(1, k.hold / 8);
                for (int i = 1; i <= steps; ++i) {
                    std::this_thread::sleep_for(std::chrono::milliseconds(8));
                    const float f = static_cast<float>(i) / static_cast<float>(steps);
                    send(2, wx(k.x + (k.x1 - k.x) * f), wy(k.y + (k.y1 - k.y) * f));
                }
                send(1, wx(k.x1), wy(k.y1));
                continue;
            }
            if (k.kind == Kind::place || k.kind == Kind::place_down || k.kind == Kind::place_up) {
                // A key by its place: down, then up after its hold, or only the one.
                jvm::log("player: %.1f s: %s", k.at, k.name.c_str());
                if (k.kind != Kind::place_up) keyplay_post_key(k.scan, true);
                if (k.kind == Kind::place) std::this_thread::sleep_for(std::chrono::milliseconds(k.hold));
                if (k.kind != Kind::place_down) keyplay_post_key(k.scan, false);
                continue;
            }
            if (k.kind == Kind::close) {
                jvm::log("player: %.1f s: the window's close", k.at);
                PostMessageW(g_frame, WM_CLOSE, 0, 0);
                continue;
            }
            if (k.kind == Kind::button) {
                jvm::log("player: %.1f s: %s", k.at, k.name.c_str());
                const int which = static_cast<int>(k.vk);
                main_looper().post([which] {
                    if (!overlay::press_bar_button(which)) jvm::log("player: the bar is not down: no button to press");
                });
                continue;
            }
            if (k.kind == Kind::notice) {
                jvm::log("player: %.1f s: a notice", k.at);
                show_notice(k.name, k.alt);
                continue;
            }
            if (k.kind == Kind::size || k.kind == Kind::full) {
                jvm::log("player: %.1f s: %s", k.at, k.name.c_str());
                const int w = static_cast<int>(k.x), h = static_cast<int>(k.y);
                const bool full = k.kind == Kind::full;
                main_looper().post([w, h, full] {
                    if (full) {
                        toggle_fullscreen(g_frame);
                        return;
                    }
                    // The frame around a client area of w by h, as its style and its display's scale make it.
                    RECT r{0, 0, w, h};
                    AdjustWindowRectEx(&r, static_cast<DWORD>(GetWindowLongPtrW(g_frame, GWL_STYLE)), FALSE, static_cast<DWORD>(GetWindowLongPtrW(g_frame, GWL_EXSTYLE)));
                    SetWindowPos(g_frame, nullptr, 0, 0, r.right - r.left, r.bottom - r.top, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
                });
                continue;
            }
            if (k.kind == Kind::bar) {
                // On the UI thread, which owns the overlay's windows.
                jvm::log("player: %.1f s: the bar, as a finger from the top edge", k.at);
                main_looper().post([] { overlay::show_bar(); });
                continue;
            }
            if (k.kind == Kind::ime) {
                // Each character composed by the input method, then finished, as a syllable typed in Hangul mode is.
                jvm::log("player: %.1f s: %s by the input method", k.at, k.name.c_str());
                for (const wchar_t c : k.text) {
                    PostMessageW(g_edit, kImeMessage, c, 1);
                    std::this_thread::sleep_for(std::chrono::milliseconds(300));
                    PostMessageW(g_edit, kImeMessage, c, 2);
                    std::this_thread::sleep_for(std::chrono::milliseconds(100));
                }
                continue;
            }
            if (k.kind == Kind::text) {
                // The window with the keyboard on the game's thread: the text field while the game asks for text.
                GUITHREADINFO gui{};
                gui.cbSize = sizeof gui;
                const HWND to = GetGUIThreadInfo(GetWindowThreadProcessId(g_frame, nullptr), &gui) && gui.hwndFocus ? gui.hwndFocus : g_frame;
                jvm::log("player: %.1f s: %s into the %s", k.at, k.name.c_str(), to == g_edit ? "text field" : "window");
                for (const wchar_t c : k.text) {
                    const SHORT scan = VkKeyScanW(c);
                    if (scan != -1 && HIBYTE(scan) == 0) {
                        // A key of its own, as typed: its character made by TranslateMessage in the window's loop.
                        const UINT vk = LOBYTE(scan);
                        const LPARAM down = 1 | (static_cast<LPARAM>(MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)) << 16);
                        PostMessageW(to, WM_KEYDOWN, vk, down);
                        std::this_thread::sleep_for(std::chrono::milliseconds(30));
                        PostMessageW(to, WM_KEYUP, vk, down | (1L << 30) | static_cast<LPARAM>(1UL << 31));
                    } else {
                        // Shifted, or no key on this layout (Hangul without its input method): the character itself.
                        PostMessageW(to, WM_CHAR, c, 1);
                    }
                    std::this_thread::sleep_for(std::chrono::milliseconds(60));
                }
                continue;
            }
            // The scan code in bits 16-23, Alt held in bit 29; coming up, bits 30 and 31 too, as Windows sets them.
            const LPARAM down = 1 | (static_cast<LPARAM>(MapVirtualKeyW(k.vk, MAPVK_VK_TO_VSC)) << 16) | (k.alt ? (1L << 29) : 0);
            const LPARAM up = down | (1L << 30) | static_cast<LPARAM>(1UL << 31);
            jvm::log("player: %.1f s: the key %s, held %d ms", k.at, k.name.c_str(), k.hold);
            // When it went: the window says how long it waited for the UI thread (frame_proc).
            g_key_posted.store(steady_ns(), std::memory_order_release);
            PostMessageW(g_frame, k.alt ? WM_SYSKEYDOWN : WM_KEYDOWN, k.vk, down);
            std::this_thread::sleep_for(std::chrono::milliseconds(k.hold));
            PostMessageW(g_frame, k.alt ? WM_SYSKEYUP : WM_KEYUP, k.vk, up);
        }
    }).detach();
}

// While the question before quitting is up the keys are its own, even with the game asking for text: Left, Right and
// Tab move its choice, Enter takes it, Esc keeps playing, the rest waits. And the bar's, from F10 on, and an open panel's Esc
// (overlay::key). True when the key was theirs.
bool ask_key(WPARAM w, LPARAM l) {
    // Enter and Esc act once per press, not again while held (a held Enter must not quit after keeping on).
    const bool repeat = (l & (1L << 30)) != 0;
    if (!overlay::asking()) {
        // F10 brings the bar only where a finger could: not into a song that is being played.
        if (w == VK_F10 && !overlay::keys() && !overlay::bar_may_come(true, false, keyplay_song_state(), overlay::game_quiet())) return true;
        // A key that went down as the game's stays the game's until it comes up.
        if (repeat && g_keys_down.count(w)) return false;
        if (!overlay::key(static_cast<UINT>(w), GetKeyState(VK_SHIFT) < 0, repeat)) return false;
        // Esc closing a panel: its coming up is no Back key.
        if (w == VK_ESCAPE) g_esc_held = true;
        return true;
    }
    if (repeat && (w == VK_RETURN || w == VK_ESCAPE)) return true;
    // Esc answering the question: its coming up is no Back key.
    if (w == VK_ESCAPE) g_esc_held = true;
    return overlay::ask_key(static_cast<UINT>(w));
}

// Whether the last key that went down was the question's or the bar's (ask_key): the character Windows makes of it, which
// comes right after it, is no text for the game then.
bool g_key_taken = false;

// The edit control's own window procedure, which edit_proc hands on to.
WNDPROC g_edit_default = nullptr;

// Whether a key moves a text field's caret: an arrow, Home or End.
bool moves_caret(WPARAM vk) { return vk == VK_LEFT || vk == VK_RIGHT || vk == VK_UP || vk == VK_DOWN || vk == VK_HOME || vk == VK_END; }

// The text field's keys and characters while the game asks for text: to the game's text as the frame's would go; the
// rest (an input method composing, a touch keyboard's own keys) as an edit control has them.
LRESULT CALLBACK edit_proc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    // A check's character for the input method: given to the field's input context, which answers with the same
    // WM_IME_COMPOSITION messages as a key typed in Hangul mode.
    if (msg == kImeMessage) {
        HIMC imc = ImmGetContext(h);
        if (!imc) {
            jvm::log("player: no input method on the text field");
            return 0;
        }
        const wchar_t one[2] = {static_cast<wchar_t>(w), 0};
        BOOL done = FALSE;
        if (l == 1) {
            // Open, then the character shown as being composed.
            ImmSetOpenStatus(imc, TRUE);
            done = ImmSetCompositionStringW(imc, SCS_SETSTR, const_cast<wchar_t*>(one), sizeof(wchar_t), nullptr, 0);
        } else {
            // Finished: the input method hands it over as its result.
            done = ImmNotifyIME(imc, NI_COMPOSITIONSTR, CPS_COMPLETE, 0);
        }
        if (!done) jvm::log("player: the input method did not take U+%04X (%s)", static_cast<unsigned>(w), l == 1 ? "compose" : "finish");
        ImmReleaseContext(h, imc);
        return 0;
    }
    switch (msg) {
    case WM_CHAR:
        if (typing() && w >= 0x20 && !overlay::asking() && !g_key_taken) typed(static_cast<wchar_t>(w));
        return 0;
    case WM_IME_COMPOSITION:
        // An input method's done text goes in as typed; what it still composes shows after it (a Hangul syllable before
        // its last key), as a phone's field shows it. Taken here, the edit control inserts none of it itself.
        if (l & GCS_RESULTSTR) type_text(ime_string(h, GCS_RESULTSTR));
        type_composing((l & GCS_COMPSTR) ? ime_string(h, GCS_COMPSTR) : std::string());
        return 0;
    case WM_IME_ENDCOMPOSITION:
        type_composing("");
        break;
    case WM_KEYDOWN:
        // The question before quitting takes every key first, as over the game.
        g_key_taken = ask_key(w, l);
        if (g_key_taken) return 0;
        // Enter takes what is being composed along (finish adds it).
        if (w == VK_RETURN) type_key(kKeyEnter);
        else if (w == VK_ESCAPE) type_key(kKeyEscape);
        else if (w == VK_BACK) type_key(kKeyBackspace);
        else if (w == VK_DELETE) type_key(kKeyDelete);
        // The rest as an edit control has them (F11 among them: nothing, as over the game); a key that moves the caret
        // first says so, the text the game opened with no longer being selected.
        else {
            if (moves_caret(w)) type_key(kKeyMove);
            break;
        }
        return 0;
    case WM_SYSKEYDOWN:
        // Alt+Enter while the game asks for text: nothing, as over the game (full screen is the bar's button); its
        // character makes no beep (WM_SYSCHAR below).
        if (w == VK_RETURN && (HIWORD(l) & KF_ALTDOWN)) return 0;
        // Alt+F4 while the game asks for text: nothing, as over the game (quitting is the bar's X's, which asks first).
        if (w == VK_F4 && (HIWORD(l) & KF_ALTDOWN)) return 0;
        // F10 alone would put the window in Windows' menu mode, which eats the next key: it is the overlay's bar's.
        if (w == VK_F10) {
            ask_key(w, l);
            return 0;
        }
        break;
    case WM_SYSKEYUP:
        if (w == VK_F10) return 0;
        break;
    case WM_SYSCHAR:
        // Alt+Enter's character: no beep for it.
        if (w == VK_RETURN) return 0;
        break;
    default:
        break;
    }
    return CallWindowProcW(g_edit_default, h, msg, w, l);
}

// Keys and window events for the frame.
LRESULT CALLBACK frame_proc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    switch (msg) {
    case WM_CLOSE:
        // The taskbar's Close window, or another program asking it to close (the window has no X of its own): asked
        // first in the overlay's question, so that a click by mistake mid-song never ends the game.
        overlay::ask_quit();
        return 0;
    case WM_SYSCOMMAND:
        // Windows' menu mode from the keyboard (Alt pressed and let go alone, F10, Alt+Space): nothing. It would hold the
        // next keys for the window's menu, so that a note's key after a lone Alt did nothing, or opened the menu.
        if ((w & 0xFFF0) == SC_KEYMENU) return 0;
        // A maximise asked for by command (a shortcut's, another program's): nothing, as the window has no maximise
        // button; full screen is the bar's.
        if ((w & 0xFFF0) == SC_MAXIMIZE) return 0;
        break;
    case kQuitMessage:
        // The question's Quit the game.
        g_closed = true;
        return 0;
    case WM_SIZE:
        // Minimised, the game holds still; back, it goes on, to its own pause screen mid-song (overlay_win32.cpp).
        if (w == SIZE_MINIMIZED) {
            // Said in the log, which the end-to-end test reads (the bar's minimise, the taskbar's restore).
            if (!g_minimised) jvm::log("player: minimised");
            g_minimised = true;
            // The lane keys of keyboard play let go at once: a key held as the window goes plays no lane after.
            keyplay_let_go("the window was minimised");
            overlay::minimised(true);
            // Nothing of it shown: the panel may go back to its low rate meanwhile.
            boost_refreshes(false);
            return 0;
        }
        if (g_minimised) jvm::log("player: back from minimised");
        g_minimised = false;
        overlay::minimised(false);
        // Shown (again): the panel's boost, for frames at its full rate.
        boost_refreshes(true);
        place_game();
        overlay::place();
        return 0;
    case WM_WINDOWPOSCHANGED:
        // Moved to another display, perhaps: its rate and refreshes from now on; what is drawn over the game follows.
        watch_display(false);
        overlay::place();
        break;
    case WM_DISPLAYCHANGE:
        // A display's mode (size, rate) changed, or a display came or went.
        watch_display(true);
        // In full screen the frame covers the display at its new size.
        if (g_fullscreen) {
            MONITORINFO mi{};
            mi.cbSize = sizeof mi;
            if (GetMonitorInfoW(MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST), &mi)) {
                SetWindowPos(h, nullptr, mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right - mi.rcMonitor.left,
                             mi.rcMonitor.bottom - mi.rcMonitor.top, SWP_NOZORDER | SWP_NOACTIVATE);
            }
        }
        return 0;
    case WM_DPICHANGED: {
        // On a display of another scaling: the size Windows proposes keeps the window's size on screen; the game then
        // draws at the pixels that has there.
        if (!g_fullscreen) {
            const RECT* r = reinterpret_cast<const RECT*>(l);
            SetWindowPos(h, nullptr, r->left, r->top, r->right - r->left, r->bottom - r->top, SWP_NOZORDER | SWP_NOACTIVATE);
        }
        return 0;
    }
    case WM_GETMINMAXINFO: {
        // The frame never so small that the game's area falls below its smallest: 480x270 of Windows' own pixels, as
        // many of the display's as its scale makes them (720x405 at 150 %), where the overlay's bar keeps its wordmark
        // and its buttons apart at any scale (overlay_scale.h). Windows' scale of the display it is on now: moved to
        // another, the smallest follows.
        const UINT dpi = window_dpi(h);
        const float scale = dpi ? static_cast<float>(dpi) / 96.0f : 1.0f;
        const SIZE least = frame_size(overlay::at_scale(overlay::kLeastAreaW, scale), overlay::at_scale(overlay::kLeastAreaH, scale));
        auto* mm = reinterpret_cast<MINMAXINFO*>(l);
        mm->ptMinTrackSize.x = least.cx;
        mm->ptMinTrackSize.y = least.cy;
        return 0;
    }
    case WM_ACTIVATE:
        // A check's trace: the frame the active window, or no longer and which window is instead (another program's, or
        // one of the overlay's, which must never be).
        if (trace_input()) {
            if (LOWORD(w) == WA_INACTIVE) jvm::log("player: input: the game's window is no longer active (%s)", window_class(reinterpret_cast<HWND>(l)).c_str());
            else jvm::log("player: input: the game's window is active");
        }
        break;
    case WM_KILLFOCUS:
        // A check's trace: the keyboard gone from the frame, and to which window.
        if (trace_input()) jvm::log("player: input: the game's window lost the keyboard (%s)", window_class(reinterpret_cast<HWND>(w)).c_str());
        lift_keys();
        // The bar's keys too: what comes next goes to another window.
        overlay::keys_gone();
        // An Esc whose coming up goes elsewhere (Ctrl+Shift+Esc, Alt+Tab while held): no Back.
        g_esc_down = false;
        return 0;
    case WM_SETFOCUS:
        // Back in the window while the game asks for text (Alt+Tab, a click): the text field has the keyboard again.
        if (typing() && g_edit) {
            SetFocus(g_edit);
            return 0;
        }
        break;
    case WM_SYSCHAR:
        // Alt+Enter's character: no beep for it.
        if (w == VK_RETURN) return 0;
        break;
    case WM_CHAR:
        // Text while the game asks for it: printable characters only; the keys that end or edit it come as keys.
        if (typing() && w >= 0x20 && !overlay::asking() && !g_key_taken) typed(static_cast<wchar_t>(w));
        return 0;
    case WM_SYSKEYUP: {
        // A lane key coming up while Alt is held (it went down without): the lane lets go all the same, and the overlay
        // hears whether anything is still down on the game.
        unsigned scan = 0;
        bool extended = false;
        key_place(w, l, scan, extended);
        if (keyplay_key(scan, extended, false, false)) {
            overlay::game_pressed(anything_down());
            return 0;
        }
        // F10's coming up: no menu mode either.
        if (w == VK_F10) return 0;
        break;
    }
    case WM_SYSKEYDOWN:
        // F10 alone would put the window in Windows' menu mode, which eats the next key (a note): it is the overlay's bar's.
        if (w == VK_F10) {
            ask_key(w, l);
            return 0;
        }
        // Alt+F4: nothing. Windows would close the window with it; quitting is the bar's X's, which asks first.
        if (w == VK_F4 && (HIWORD(l) & KF_ALTDOWN)) return 0;
        // Alt+Enter: nothing either, though many Windows games switch with it: full screen is the bar's button, which
        // nobody presses by mistake mid-song. Its character makes no beep (WM_SYSCHAR above).
        if (w == VK_RETURN && (HIWORD(l) & KF_ALTDOWN)) return 0;
        // A lane key while Alt is held (Windows then sends every key as a system key): the lane's in a song, as it is
        // without Alt and with Shift or Ctrl, so that a thumb resting on Alt loses no notes. Not while the question is
        // up or the game asks for text, which take keys first as WM_KEYDOWN has it; a key that went down as the game's
        // stays the game's.
        if (!overlay::asking() && !typing() && !g_keys_down.count(w)) {
            unsigned scan = 0;
            bool extended = false;
            key_place(w, l, scan, extended);
            if (keyplay_key(scan, extended, true, (l & (1L << 30)) != 0)) {
                // The game is being played: the overlay's bar waits, as for a finger on it.
                overlay::game_pressed(anything_down());
                return 0;
            }
        }
        break;
    case WM_KEYDOWN: {
        // A check's planned key: how long it waited for this thread, which stamps it for the game below.
        if (const long long posted = g_key_posted.exchange(0, std::memory_order_acquire)) {
            jvm::log("player: the key came to the window %.3f ms after it was posted", static_cast<double>(steady_ns() - posted) / 1e6);
        }
        g_last_touch = false;
        // The question before quitting takes every key first: none of them changes the window while it is up. F11
        // goes on to the phone's keys below, which have none for it: nothing.
        g_key_taken = ask_key(w, l);
        if (g_key_taken) return 0;
        if (typing()) {
            if (w == VK_RETURN) type_key(kKeyEnter);
            else if (w == VK_ESCAPE) type_key(kKeyEscape);
            else if (w == VK_BACK) type_key(kKeyBackspace);
            else if (w == VK_DELETE) type_key(kKeyDelete);
            else if (moves_caret(w)) type_key(kKeyMove);
            return 0;
        }
        // A lane key while a song is being played (keyplay.cpp): by its place on the keyboard, the lane's and never the
        // game's then (a press, its repeats while held, or a key held through a let go, which plays no more). A key that
        // went down as the game's before the song stays the game's until it comes up.
        if (!g_keys_down.count(w)) {
            unsigned scan = 0;
            bool extended = false;
            key_place(w, l, scan, extended);
            if (keyplay_key(scan, extended, true, (l & (1L << 30)) != 0)) {
                // The game is being played: the overlay's bar waits, as for a finger on it.
                overlay::game_pressed(anything_down());
                return 0;
            }
        }
        // Esc: the Back key when it comes up.
        if (w == VK_ESCAPE) {
            // With Ctrl, Shift or Alt it is Windows' (Ctrl+Shift+Esc), not the game's.
            if (GetKeyState(VK_CONTROL) < 0 || GetKeyState(VK_SHIFT) < 0 || GetKeyState(VK_MENU) < 0) return 0;
            if (!(l & (1L << 30))) {
                g_esc_down = true;
                g_esc_held = false;
            }
            return 0;
        }
        int unicode = 0;
        const int code = phone_key(w, unicode);
        if (!code) return 0;
        // A key that came down while the question had the keys (Enter on Keep playing, held): its repeats are no new
        // press for the game.
        if ((l & (1L << 30)) && !g_keys_down.count(w)) return 0;
        // Held, it repeats: Windows says so in bit 30 (it was down before).
        const bool again = (l & (1L << 30)) != 0 && g_keys_down.count(w);
        const int repeat = again ? ++g_keys_down[w] : (g_keys_down[w] = 0);
        key(code, true, repeat, unicode);
        return 0;
    }
    case WM_KEYUP: {
        if (w == VK_ESCAPE && g_esc_down) {
            g_esc_down = false;
            // The phone's Back key, down and up, unless the question took this Esc.
            if (!g_esc_held) {
                int unicode = 0;
                if (int code = phone_key(VK_ESCAPE, unicode)) {
                    key(code, true, 0, unicode);
                    key(code, false, 0, unicode);
                }
            }
            g_esc_held = false;
            return 0;
        }
        auto it = g_keys_down.find(w);
        if (it == g_keys_down.end()) {
            // Not the game's: a lane key coming up lets its lane go (keyplay.cpp), and the overlay hears whether
            // anything is still down on the game.
            unsigned scan = 0;
            bool extended = false;
            key_place(w, l, scan, extended);
            if (keyplay_key(scan, extended, false, false)) overlay::game_pressed(anything_down());
            return 0;
        }
        g_keys_down.erase(it);
        int unicode = 0;
        if (int code = phone_key(w, unicode)) key(code, false, 0, unicode);
        return 0;
    }
    case WM_MOUSEWHEEL:
    case WM_MOUSEHWHEEL: {
        // The point is on the screen; the turn sideways for a tilt wheel.
        POINT p{static_cast<short>(LOWORD(l)), static_cast<short>(HIWORD(l))};
        wheel_at(p, GET_WHEEL_DELTA_WPARAM(w), msg == WM_MOUSEHWHEEL);
        return 0;
    }
    default:
        break;
    }
    return DefWindowProcW(h, msg, w, l);
}

// Whether a press now may be the overlay's bar's (bar_gesture.h): nothing else down on the game before it, no question
// up, and in a song only with the game quiet. Asked before the press itself is counted as the game's.
bool bar_may_now() {
    const bool alone = g_contacts.empty() && !g_pressed && !keyplay_any_down();
    return overlay::bar_may_come(alone, overlay::asking(), keyplay_song_state(), overlay::game_quiet());
}

// What the bar does for a press's event: follows it, comes down, settles down or back up.
void gesture_act(overlay::Act act, bool by_touch, const char* why) {
    switch (act) {
    case overlay::Act::kPull:
        overlay::pull_to(g_gesture.place(), by_touch);
        break;
    case overlay::Act::kOpen:
        overlay::open_bar(by_touch, why);
        break;
    case overlay::Act::kSettleOpen:
    case overlay::Act::kSettleClosed:
        overlay::pull_end(act == overlay::Act::kSettleOpen, by_touch);
        break;
    default:
        break;
    }
}

// Whether the held press has been handed to the game (once it is the game's after all).
bool g_gesture_given = false;

// The held press handed to the game: its press from where and when it came down (the touch screen's own time for a
// finger), before whatever of it comes next. `why` for a check's trace, with how long it was held.
void gesture_to_game(const char* why) {
    if (g_gesture_given) return;
    g_gesture_given = true;
    const POINT p = g_gesture_from;
    if (g_gesture_id == kMousePress) touch(0, game_x(p.x), game_y(p.y));
    else finger(static_cast<int>(g_gesture_id), 0, game_x(p.x), game_y(p.y), g_gesture_time);
    if (trace_input()) {
        jvm::log("player: input: a press at %ld,%ld %s handed to the game after %.0f ms (%s)", static_cast<long>(p.x), static_cast<long>(p.y),
                 g_gesture.zone() == overlay::Zone::kHandle ? "on the handle" : "at the top edge", static_cast<double>(now_ns() - g_gesture_t0) / 1e6, why);
    }
}

// A press that may be the bar's begins: held from the game, its long press timed. False when it is the game's at once.
bool gesture_begin(UINT32 id, POINT p, std::int64_t contact, bool may, bool by_touch) {
    const std::int64_t t = now_ns();
    const overlay::Zone zone = overlay::press_zone(p.x, p.y);
    if (g_gesture.down(p.x, p.y, t, zone, may, overlay::gesture_sizes(g_area_h), by_touch) != overlay::Act::kNone) {
        // The game's: nothing is held, and the gesture is over at once.
        g_gesture.cancel();
        return false;
    }
    g_gesture_id = id;
    g_gesture_from = p;
    g_gesture_time = contact;
    g_gesture_t0 = t;
    g_gesture_given = false;
    // A finger's long press is timed; the mouse's press has none (bar_gesture.h).
    if (by_touch) SetTimer(g_window, kLongPressTimer, static_cast<UINT>(overlay::kLongPressNs / 1000000 + 10), nullptr);
    if (trace_input()) {
        jvm::log("player: input: a %s at %ld,%ld held (%s)", by_touch ? "finger" : "press of the mouse", static_cast<long>(p.x), static_cast<long>(p.y),
                 zone == overlay::Zone::kHandle ? "on the handle" : "at the top edge");
    }
    return true;
}

// The gesture's press over: its timer stopped.
void gesture_over() {
    KillTimer(g_window, kLongPressTimer);
    g_gesture_id = 0;
}

// A finger on the game (a touch screen's, a pen's, a check's): down (0), up (1) or moved (2) at `p` of the game's window,
// at the touch screen's time `contact`. Each one is a finger of the game's, except a press the overlay's bar takes
// (bar_gesture.h).
void on_finger(int phase, UINT32 id, POINT p, std::int64_t contact) {
    // Whether the bar may have this press: asked before it counts as down on the game.
    const bool may = phase == 0 && bar_may_now();
    if (phase == 0) {
        g_contacts.insert(id);
        overlay::game_pressed(true);
    } else if (phase == 1) {
        g_contacts.erase(id);
        // Still down: the mouse's finger, another, or a lane key of keyboard play.
        overlay::game_pressed(anything_down());
    }
    // Another finger while one is held at the edge or pulls the bar: that one is the game's after all (from where and
    // when it came down), or the bar settles where it is.
    if (phase == 0 && g_gesture.active() && id != g_gesture_id) {
        const bool touch_press = g_gesture_id != kMousePress;
        const overlay::Act act = g_gesture.other_press();
        if (act == overlay::Act::kGame) gesture_to_game("another finger came down");
        else gesture_act(act, touch_press, nullptr);
    }
    if (phase == 0 && !g_gesture.active() && gesture_begin(id, p, contact, may, true)) return;
    if (g_gesture.active() && id == g_gesture_id) {
        const std::int64_t t = now_ns();
        const overlay::Act act = phase == 2 ? g_gesture.move(p.x, p.y, t) : g_gesture.up(p.x, p.y, t);
        if (phase == 1) gesture_over();
        if (act != overlay::Act::kGame) {
            // The bar's, or still held.
            gesture_act(act, true, phase == 1 ? "a tap on the handle" : nullptr);
            return;
        }
        // The game's after all: what was held first, then this.
        gesture_to_game(phase == 1 ? "a tap" : "moved across or up");
    }
    // A check's trace: each finger's press and release as the game gets it (its moves would flood the log).
    if (trace_input() && phase != 2) {
        jvm::log("player: input: a finger %s on the game at %ld,%ld (the game's %.0f,%.0f)", phase == 0 ? "down" : "up", static_cast<long>(p.x),
                 static_cast<long>(p.y), static_cast<double>(game_x(p.x)), static_cast<double>(game_y(p.y)));
    }
    finger(static_cast<int>(id), phase == 0 ? 0 : phase == 1 ? 1 : 2, game_x(p.x), game_y(p.y), contact);
}

// Fingers, the pen and the mouse on the game's window.
LRESULT CALLBACK game_proc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    switch (msg) {
    case WM_SETCURSOR:
        // Over the game, the game's own arrow (overlay_win32.cpp), lime while the mouse's finger is down.
        if (LOWORD(l) == HTCLIENT) {
            SetCursor(overlay::cursor(g_pressed));
            return TRUE;
        }
        break;
    case WM_LBUTTONDOWN: {
        // The mouse's first button is a finger: pressed, moved while pressed, lifted; held even outside the window.
        const POINT p{static_cast<short>(LOWORD(l)), static_cast<short>(HIWORD(l))};
        // Whether the bar may have this press: asked before it counts as down on the game.
        const bool may = bar_may_now();
        SetCapture(h);
        g_pressed = true;
        // A press on the game: the overlay's bar waits for the game to be quiet.
        overlay::game_pressed(true);
        SetCursor(overlay::cursor(true));
        g_last_touch = false;
        if (trace_input()) {
            jvm::log("player: input: the mouse's button down on the game at %ld,%ld (the game's %.0f,%.0f)", static_cast<long>(p.x), static_cast<long>(p.y),
                     static_cast<double>(game_x(p.x)), static_cast<double>(game_y(p.y)));
        }
        // A finger held at the edge or pulling the bar: it is the game's after all, or the bar settles where it is.
        if (g_gesture.active() && g_gesture_id != kMousePress) {
            const overlay::Act act = g_gesture.other_press();
            if (act == overlay::Act::kGame) gesture_to_game("the mouse's button came down");
            else gesture_act(act, true, nullptr);
        }
        // On the handle or the top edge: held from the game until it says whether it is the bar's.
        if (!g_gesture.active() && gesture_begin(kMousePress, p, now_ns(), may, false)) return 0;
        touch(0, game_x(p.x), game_y(p.y));
        return 0;
    }
    case WM_MOUSEMOVE: {
        const POINT p{static_cast<short>(LOWORD(l)), static_cast<short>(HIWORD(l))};
        // The mouse moving over the game: resting at its very top edge or on the overlay's handle, the bar comes down (a
        // touch's moves are pointer messages, and their copies as mouse moves are marked).
        if ((GetMessageExtraInfo() & 0xFFFFFF00) != 0xFF515700) overlay::pointer_moved(p.x, p.y, g_pressed);
        if (!g_pressed) return 0;
        if (g_gesture.active() && g_gesture_id == kMousePress) {
            // A move that says the button is up is not this press's (every move of a held button says it is down): a move
            // Windows makes up where the pointer really is when a window under it changes, while a check's press is
            // posted elsewhere. Read as the press's, it put a pulled bar whole and back at each such move.
            if (!(w & MK_LBUTTON)) return 0;
            // A press held at the edge: drawn down, the bar follows it; across or up, it is the game's from now on.
            const overlay::Act act = g_gesture.move(p.x, p.y, now_ns());
            if (act != overlay::Act::kGame) {
                gesture_act(act, false, nullptr);
                return 0;
            }
            gesture_to_game("moved across or up");
        }
        touch(2, game_x(p.x), game_y(p.y));
        return 0;
    }
    case WM_LBUTTONUP:
        if (g_pressed) {
            const POINT p{static_cast<short>(LOWORD(l)), static_cast<short>(HIWORD(l))};
            g_pressed = false;
            // Still down: another finger, a pen, or a lane key of keyboard play.
            overlay::game_pressed(anything_down());
            SetCursor(overlay::cursor(false));
            ReleaseCapture();
            if (trace_input()) jvm::log("player: input: the mouse's button up on the game at %ld,%ld", static_cast<long>(p.x), static_cast<long>(p.y));
            if (g_gesture.active() && g_gesture_id == kMousePress) {
                // Let go: after a pull the bar settles; a click, on the handle or beside it and however long it was held,
                // is the game's from where it came down.
                const overlay::Act act = g_gesture.up(p.x, p.y, now_ns());
                gesture_over();
                if (act != overlay::Act::kGame) {
                    gesture_act(act, false, nullptr);
                    return 0;
                }
                gesture_to_game("a click");
            }
            touch(1, game_x(p.x), game_y(p.y));
        }
        return 0;
    case WM_CAPTURECHANGED:
        // The mouse taken away while pressed (another window, a system dialog): the finger lifts where it was last.
        if (g_pressed && reinterpret_cast<HWND>(l) != h) {
            g_pressed = false;
            // Still down: another finger, a pen, or a lane key of keyboard play.
            overlay::game_pressed(anything_down());
            if (g_gesture.active() && g_gesture_id == kMousePress) {
                // Held or pulling: forgotten (the game never had it), the bar back up from a pull.
                const bool given = g_gesture_given;
                gesture_act(g_gesture.cancel(), false, nullptr);
                gesture_over();
                if (!given) return 0;
            }
            touch(3, 0, 0);
        }
        return 0;
    case WM_TIMER:
        if (w == kLongPressTimer) {
            KillTimer(h, kLongPressTimer);
            // Held still on the handle or the edge long enough: the bar comes, and the rest of the press is its own.
            const overlay::Act act = g_gesture.tick(now_ns());
            gesture_act(act, g_gesture_id != kMousePress, "a long press");
            return 0;
        }
        break;
    case WM_POINTERDOWN:
    case WM_POINTERUPDATE:
    case WM_POINTERUP: {
        // A touch screen's fingers and a pen, each one a finger of the game's; the mouse keeps its own messages above.
        const UINT32 id = GET_POINTERID_WPARAM(w);
        POINTER_INPUT_TYPE type = PT_POINTER;
        if (!GetPointerType(id, &type) || type == PT_MOUSE) break;
        // A pen above the screen moves without touching it.
        if (msg == WM_POINTERUPDATE && !IS_POINTER_INCONTACT_WPARAM(w)) return 0;
        if (msg == WM_POINTERDOWN) g_last_touch = true;
        // Screen pixels, into the window's, then the game's.
        POINT p{static_cast<short>(LOWORD(l)), static_cast<short>(HIWORD(l))};
        ScreenToClient(h, &p);
        on_finger(msg == WM_POINTERDOWN ? 0 : msg == WM_POINTERUP ? 1 : 2, id, p, contact_time(id));
        return 0;
    }
    case kTestFinger: {
        // A check's finger: the same way as a touch screen's, at the time it is taken.
        const POINT p{static_cast<short>(LOWORD(l)), static_cast<short>(HIWORD(l))};
        on_finger(static_cast<int>(w >> 24), static_cast<UINT32>(w & 0xFFFFFF), p, now_ns());
        return 0;
    }
    case WM_POINTERCAPTURECHANGED:
        // The finger gone from the game either way.
        if (g_contacts.erase(GET_POINTERID_WPARAM(w))) overlay::game_pressed(anything_down());
        if (g_gesture.active() && GET_POINTERID_WPARAM(w) == g_gesture_id) {
            // Held or pulling: forgotten (the game never had it), the bar back up from a pull. Handed over already: the
            // game's gesture is cancelled below as any.
            const bool given = g_gesture_given;
            gesture_act(g_gesture.cancel(), true, nullptr);
            gesture_over();
            if (!given) return 0;
        }
        // The system took the fingers away (a gesture of its own): the game's gesture is cancelled.
        finger(static_cast<int>(GET_POINTERID_WPARAM(w)), 3, 0, 0);
        return 0;
    case WM_MOUSEWHEEL:
    case WM_MOUSEHWHEEL: {
        // Sent here when Windows scrolls the window under the pointer.
        POINT p{static_cast<short>(LOWORD(l)), static_cast<short>(HIWORD(l))};
        wheel_at(p, GET_WHEEL_DELTA_WPARAM(w), msg == WM_MOUSEHWHEEL);
        return 0;
    }
    case WM_ERASEBKGND:
        // The game draws every pixel: no flash of the background between frames.
        return 1;
    default:
        break;
    }
    return DefWindowProcW(h, msg, w, l);
}

// A test's window with no animation of its own (window_unlisted), should a check minimise or restore it: DWM's
// transitions off for it (DWMWA_TRANSITIONS_FORCEDISABLED). dwmapi is looked up in System32 rather than linked, as for the
// title bar. Best effort: false where Windows has no such call or turned it down, and the window animates as any other.
bool no_transitions(HWND h) {
    using SetAttribute = HRESULT(WINAPI*)(HWND, DWORD, LPCVOID, DWORD);
    // The call once, from System32's dwmapi.dll.
    static const SetAttribute set = [] {
        HMODULE dwm = LoadLibraryExW(L"dwmapi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        return dwm ? reinterpret_cast<SetAttribute>(GetProcAddress(dwm, "DwmSetWindowAttribute")) : nullptr;
    }();
    // Attribute 3 is DWMWA_TRANSITIONS_FORCEDISABLED; TRUE turns the window's minimise, restore, show and hide
    // animations off.
    const BOOL off = TRUE;
    return set && SUCCEEDED(set(h, 3, &off, sizeof off));
}

}  // namespace

void keyplay_post_key(unsigned scan, bool down) {
    if (!g_frame) return;
    // As Windows sends a key: the virtual key the keyboard layout has at that place, the scan code in bits 16 to 23, and
    // coming up bits 30 and 31 too.
    const UINT vk = MapVirtualKeyW(scan & 0xff, MAPVK_VSC_TO_VK);
    LPARAM l = 1 | (static_cast<LPARAM>(scan & 0xff) << 16);
    if (!down) l |= (1L << 30) | static_cast<LPARAM>(1UL << 31);
    // To the window with the keyboard on the game's UI thread (the text field while the game asks for text), as a key
    // typed goes; the frame when none of them has it (a window shown without the focus).
    GUITHREADINFO gui{};
    gui.cbSize = sizeof gui;
    const HWND to = GetGUIThreadInfo(GetWindowThreadProcessId(g_frame, nullptr), &gui) && gui.hwndFocus ? gui.hwndFocus : g_frame;
    PostMessageW(to, down ? WM_KEYDOWN : WM_KEYUP, vk, l);
}

void keyplay_released() {
    // On the UI thread, after a let go: the overlay's bar waits only while something is still down on the game.
    if (g_frame) overlay::game_pressed(anything_down());
}

bool window_unlisted() {
    // Read once: the player's environment does not change while it runs, and only "1" turns it on.
    static const bool unlisted = [] {
        const char* value = std::getenv("PLAYER_WINDOW_UNLISTED");
        const bool on = value && std::strcmp(value, "1") == 0;
        // Nor any box of Windows' own for a crash or a missing disk, from here on (main.cpp asks first thing): a test's
        // crash is in its log and its exit code, and Windows' "stopped working" box would be on the person's desktop.
        if (on) SetErrorMode(GetErrorMode() | SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
        return on;
    }();
    return unlisted;
}

bool open_window(const std::string& title) {
    // The display's real refreshes, before ANGLE makes a swap chain or the refresh thread waits for one.
    see_real_refreshes();
    // The screen's own pixels on every monitor: Windows 10's per-monitor awareness, where it has it.
    if (HMODULE user = GetModuleHandleW(L"user32.dll")) {
        using SetContext = BOOL(WINAPI*)(HANDLE);
        if (auto set = reinterpret_cast<SetContext>(GetProcAddress(user, "SetProcessDpiAwarenessContext"))) set(reinterpret_cast<HANDLE>(-4));
    }
    HINSTANCE instance = GetModuleHandleW(nullptr);
    // The frame: the program's icon, the system's arrow (IDC_ARROW is its number as a narrow-string name, which
    // LoadCursorA takes), black around the game.
    WNDCLASSEXW frame{};
    frame.cbSize = sizeof frame;
    frame.lpfnWndProc = frame_proc;
    frame.hInstance = instance;
    frame.hCursor = LoadCursorA(nullptr, IDC_ARROW);
    frame.hIcon = LoadIconW(instance, MAKEINTRESOURCEW(1));
    frame.hbrBackground = static_cast<HBRUSH>(GetStockObject(BLACK_BRUSH));
    frame.lpszClassName = L"OpenDMTQPlayer";
    RegisterClassExW(&frame);
    // The game's window: a device context of its own for the surface, the arrow, no background of its own.
    WNDCLASSEXW game{};
    game.cbSize = sizeof game;
    game.style = CS_OWNDC;
    game.lpfnWndProc = game_proc;
    game.hInstance = instance;
    game.hCursor = LoadCursorA(nullptr, IDC_ARROW);
    game.lpszClassName = L"OpenDMTQGame";
    RegisterClassExW(&game);
    int n = MultiByteToWideChar(CP_UTF8, 0, title.c_str(), -1, nullptr, 0);
    std::wstring wtitle(static_cast<std::size_t>(n > 0 ? n - 1 : 0), L'\0');
    if (n > 1) MultiByteToWideChar(CP_UTF8, 0, title.c_str(), -1, wtitle.data(), n);
    // A test's unlisted window (window_unlisted) is a tool window: Windows gives one no taskbar button and no place in
    // Alt+Tab or Task View. A player's window has no extended style.
    const DWORD ex = window_unlisted() ? WS_EX_TOOLWINDOW : 0;
    // Made hidden, where Windows places a new window (or where the program that started this one asked), and sized for
    // its display before it shows.
    g_frame = CreateWindowExW(ex, frame.lpszClassName, wtitle.c_str(), kWindowStyle | WS_CLIPCHILDREN, CW_USEDEFAULT, CW_USEDEFAULT,
                              app().width, app().height, nullptr, nullptr, instance, nullptr);
    if (!g_frame) {
        jvm::log("player: cannot make a window (error %lu)", GetLastError());
        return false;
    }
    if (window_unlisted()) {
        // Nor any animation of its own where Windows allows, then said in the log, which a test's run reads to know the
        // switch took.
        const bool still = no_transitions(g_frame);
        jvm::log("player: the window is on no taskbar and in no Alt+Tab, %s (a test's, PLAYER_WINDOW_UNLISTED, extended style %08lx)",
                 still ? "with no animation" : "its animations as Windows has them",
                 static_cast<unsigned long>(GetWindowLongW(g_frame, GWL_EXSTYLE)));
    }
    jvm::log("player: the window has a title bar and a frame, no buttons of its own (style %08lx)",
             static_cast<unsigned long>(GetWindowLongW(g_frame, GWL_STYLE)));
    dark_title_bar(g_frame);
    if (app().fit_screen) {
        fit_display();
    } else {
        // The size asked for is the game's area.
        const SIZE outer = frame_size(app().width, app().height);
        SetWindowPos(g_frame, nullptr, 0, 0, outer.cx, outer.cy, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
    }
    g_window = CreateWindowExW(0, game.lpszClassName, L"", WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS, 0, 0, app().width, app().height, g_frame,
                               nullptr, instance, nullptr);
    if (!g_window) {
        jvm::log("player: cannot make the game's window (error %lu)", GetLastError());
        return false;
    }
    place_game();
    // A touch screen's fingers are the game's alone, up to its edges in full screen.
    quiet_touch(g_frame);
    quiet_touch(g_window);
    // No input method on the game itself: keys in a Hangul mode stay keys (no composition box over a song); the text
    // field keeps its own.
    ImmAssociateContextEx(g_frame, nullptr, 0);
    ImmAssociateContextEx(g_window, nullptr, 0);
    CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    keep_edges(g_frame);
    // The text field for the game's text input: one pixel under the game's window (place_game), which it never paints
    // over, focused only while the game asks for text.
    g_edit = CreateWindowExW(0, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS | ES_AUTOHSCROLL, 0, 0, 1, 1, g_frame, nullptr, instance, nullptr);
    if (g_edit) {
        place_game();
        g_edit_default = reinterpret_cast<WNDPROC>(SetWindowLongPtrW(g_edit, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(edit_proc)));
    }
    // What is drawn over the game: the bar at its top edge, the question before quitting, the server's notice, the cursor.
    overlay::Hooks hooks;
    hooks.toggle_fullscreen = [] { toggle_fullscreen(g_frame); };
    hooks.quit = [] { PostMessageW(g_frame, kQuitMessage, 0, 0); };
    hooks.fullscreen = [] { return g_fullscreen; };
    hooks.hold = [](bool held) {
        pause_game(held);
        // The broadcast holds too: what viewers see stops with the game, and starts again with it.
        arm32::desktop_live_paused(held);
        // And keyboard play: no lane key plays while the game is held, and what was held lets go.
        keyplay_hold(held);
    };
    // The question before quitting coming: the lane keys let go at once, before the game is held for it.
    hooks.question = [] { keyplay_let_go("the question before quitting came"); };
    hooks.keys = [] { keyplay_let_go("the keys went to the bar"); };
    // The picture's panel: what is set now, and what it sets.
    hooks.picture = picture_now;
    hooks.set_picture = set_picture;
    hooks.log = [](const char* line) { jvm::log("%s", line); };
    // The count of frames shown, for the frame counter and the game's first picture.
    hooks.frames = [] {
        // The count, the last frame's time, the count again: a frame shown between the two reads is read again, so that
        // the time is the counted frame's.
        overlay::FrameCount c;
        for (int tries = 0; tries < 4; ++tries) {
            c.count = frames_shown();
            c.ns = frame_shown_ns();
            if (frames_shown() == c.count) break;
        }
        return c;
    };
    // What the overlay's pictures cost, with the player's stats.
    hooks.stats = arm32::g_stats;
    // The display's refresh interval, as the frames are paced by it (watch_display): a motion's steps fall back on it.
    hooks.refresh_ns = [] { return static_cast<long long>(arm32::g_display_interval.load()); };
    // Whether a song is going on, as keyboard play's hook follows the game's plays: the question's words and where the
    // notice and the counter stand.
    hooks.song = [] { return keyplay_in_song(); };
    overlay::start(g_frame, g_window, hooks, host_locale().first == "ko");
    // A finger on the bar's buttons, the sound panel's sliders and the question's buttons is a click and a drag as on the
    // game: no circle, no press and hold that would turn a held finger into a right click.
    for (HWND w : overlay::pressed_windows()) {
        if (w) quiet_touch(w);
    }
    // The frame counter in the corner the PC's settings name (none: no counter).
    overlay::show_fps(static_cast<int>(settings().show_fps));
    // A check's planned keys (PLAYER_KEYS), from now on.
    plan_keys();
    // This thread waits for window messages and its looper's jobs together: a job posted wakes it.
    g_ui_thread = GetCurrentThreadId();
    main_looper().wake = [] { PostThreadMessageW(g_ui_thread, WM_NULL, 0, 0); };
    // The display it is on, and its refreshes from a thread of their own.
    watch_display(false);
    std::thread(refresh_loop).detach();
    // A test's run on a person's screen (PLAYER_WINDOW_AT=x,y): the window there, shown without taking the focus from
    // what the person is doing. At a place off every monitor and unlisted (window_unlisted), nothing of it is on the
    // person's desktop.
    int show = SW_SHOW;
    bool placed = false;
    if (const char* at = std::getenv("PLAYER_WINDOW_AT")) {
        int x = 0, y = 0;
        if (std::sscanf(at, "%d,%d", &x, &y) == 2) {
            SetWindowPos(g_frame, nullptr, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
            show = SW_SHOWNOACTIVATE;
            placed = true;
        }
    }
    // Full screen from the start when the PC's settings say so (or say nothing: full screen is the default): over the
    // display it would have opened on. A check's window placed by PLAYER_WINDOW_AT stays a window where it was put, so
    // that a check whose settings name no display covers no one's screen.
    if (settings().fullscreen && placed) jvm::log("player: full screen held back: a check's window at its place (PLAYER_WINDOW_AT)");
    else if (settings().fullscreen) toggle_fullscreen(g_frame);
    ShowWindow(g_frame, show);
    UpdateWindow(g_frame);
    // The size the game's area has once shown (the frame's scaling may have changed it).
    place_game();
    // The passes over the game's frames the PC's settings ask for (post_pass.h), before the game makes its surface: an
    // upscaler below 100 %, anti-aliasing. Neither asked for, the game's frames reach the window as they always did.
    post_configure(static_cast<int>(settings().upscaler), static_cast<int>(settings().anti_aliasing), settings().render_scale);
    // The picture's brightness, contrast, saturation and gamma over all of it, when any is not the game's own.
    // The game's pictures made larger, kept beside its data: before its first picture. What came of it goes beside the
    // settings file, for the launcher.
    {
        const std::string kept = settings_path();
        const std::size_t slash = kept.find_last_of("/\\");
        sharper_start(app().host_data + "/../pictures", kept.empty() ? "" : (slash == std::string::npos ? "" : kept.substr(0, slash + 1)) + "last-game-picture.txt",
                      settings().sharper_pictures);
    }
    set_picture({settings().colour, settings().sharper_pictures, overlay::PictureSays::kNothing});
    // Changed while the game runs too, by the launcher's sliders beside it or its command line: the settings file's time
    // looked at four times a second, and the file read when it changed. A thread of its own, so that no disk holds a frame.
    if (!settings_path().empty()) std::thread(follow_picture).detach();
    if ((g_area_w != app().width || g_area_h != app().height) && settings().upscaler != Settings::Upscaler::kBilinear) {
        // The upscaler's own line follows at the first frame (post_pass.cpp), with the sizes it scales between.
        jvm::log("player: the game draws at %dx%d for an area of %dx%d (render scale %d%%), upscaled by %s", app().width, app().height, g_area_w,
                 g_area_h, settings().render_scale, settings().upscaler == Settings::Upscaler::kFsr1 ? "AMD FSR 1" : "NVIDIA NIS");
    } else if (g_area_w != app().width || g_area_h != app().height) {
        jvm::log("player: the game draws at %dx%d, stretched to %dx%d (render scale %d%%)", app().width, app().height, g_area_w, g_area_h,
                 settings().render_scale);
    } else {
        jvm::log("player: the game draws at %dx%d", app().width, app().height);
    }
    g_surface = jvm::Ref<jvm::Object>(new Surface(&jvm::define("android/view/Surface"), g_window));
    g_started = true;
    return true;
}

jvm::Object* surface() { return g_surface.get(); }

std::uintptr_t window_of(jvm::Object* surface) {
    auto* s = dynamic_cast<Surface*>(surface);
    return s ? reinterpret_cast<std::uintptr_t>(s->window) : 0;
}

bool pump_window() {
    MSG m;
    while (PeekMessageW(&m, nullptr, 0, 0, PM_REMOVE)) {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    return !g_closed;
}

void wait_for_events(Looper::Clock::time_point until) {
    // Until the next job, at most a tenth of a second (the time limit is looked at then); a window message or a posted
    // job (its wake) ends the wait at once. The time on a high-resolution timer of the thread's: a plain wait rounds
    // to the system's 15.6 ms tick, which a wheel's 8 ms steps would wait for.
    const auto now = Looper::Clock::now();
    const auto cap = now + std::chrono::milliseconds(100);
    const auto end = until <= now ? now : std::min(until, cap);
    const auto left = std::chrono::duration_cast<std::chrono::nanoseconds>(end - now).count();
    static HANDLE timer = CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
    if (left <= 0) {
        MsgWaitForMultipleObjectsEx(0, nullptr, 0, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
        return;
    }
    LARGE_INTEGER due;
    // Relative, in 100 ns units.
    due.QuadPart = -std::max<long long>(1, left / 100);
    if (timer && SetWaitableTimer(timer, &due, 0, nullptr, nullptr, FALSE)) {
        MsgWaitForMultipleObjectsEx(1, &timer, 200, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
    } else {
        MsgWaitForMultipleObjectsEx(0, nullptr, static_cast<DWORD>((left + 999999) / 1000000), QS_ALLINPUT, MWMO_INPUTAVAILABLE);
    }
}

void show_notice(const std::string& text, bool live) {
    jvm::log("player: notice: %s", text.c_str());
    // On the UI thread, which owns the windows: a card over the game (overlay_win32.cpp).
    main_looper().post([text, live] { overlay::notice(text, live); });
}

void hold_notice(const std::string& text) {
    if (text.empty()) jvm::log("player: the notice that stays goes");
    else jvm::log("player: notice that stays: %s", text.c_str());
    // On the UI thread too: the card that stays over the game, or its going (overlay_win32.cpp).
    main_looper().post([text] { overlay::hold_notice(text); });
}

void soft_keyboard(bool open) {
    // On the UI thread, which owns the windows: the text field focused while the game asks for text, the frame after.
    main_looper().post([open] {
        if (!g_edit || !g_frame) return;
        if (open) {
            // The keys type from now on: a lane key held lets go (keyboard play), and none plays while the field is open.
            keyplay_let_go("the game asks for text");
            SetWindowTextW(g_edit, L"");
            SetFocus(g_edit);
            // Asked by a touch: the touch keyboard comes up for it.
            if (g_last_touch) touch_keyboard(true);
        } else {
            // What an input method was still composing the game has already (type_composing): it goes from the field.
            ime_cancel(g_edit);
            if (GetFocus() == g_edit) SetFocus(g_frame);
            if (g_last_touch) touch_keyboard(false);
        }
    });
}

}  // namespace player
