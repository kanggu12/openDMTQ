// What the player for Windows draws over the game itself (window_win32.cpp places and feeds it), as frosted glass in the
// game's own shapes and colours: the game shows through each piece, blurred, under a charcoal tint, with a light edge
// and the game's bevel (a line of light along the top, of shade along the foot) and a soft shadow under it
// (overlay_glass.h makes the glass); its corners small as the game's, its green line along the bar's and the notice's
// foot. The game's lime marks what is lit, red what is live; the buttons are the launcher's own (overlay_glass.h). Each
// piece is a layered window of its own above the game's window, shown with UpdateLayeredWindow from a premultiplied
// 32-bit picture, so its edges are smooth and its fades cost the game nothing. The game's frame behind a piece comes from
// the render thread (glass_capture.h), read at a quarter of its size while a piece is up, at most 20 times a second; a
// piece is drawn again only when what is behind it changed. Before a frame has been read, a piece waits for one (150 ms
// at most), then shows its bare tint, solid enough to read.
//
// Two threads share the work. The window's own thread (the UI thread, which also stamps every key and click for the
// game) keeps the windows, what they show and when, and hands each finished picture to UpdateLayeredWindow. A thread of
// the overlay's own, the painter, makes the pictures: the blur and the tint of the frame behind, GDI+'s words and
// shapes. The UI thread hands it an order (what the piece shows, the game's area, the last read) and goes on at once;
// the picture comes back as a message, so a key pressed meanwhile is never stamped late for it.
//
// - The bar: a PC has no phone's buttons around the game, so a bar of glass across the top of the game's area comes down
//   when the pointer moves to the very top edge or onto the handle and rests there with its button up, or when a finger
//   is drawn down from the top edge, either only with the game quiet (no click, touch or held note) for 1.5 s; by
//   itself for 3 seconds when the game's picture first shows and after each switch between a window and full screen,
//   so that a player sees where it is. The OpenDMTQ wordmark on its left, as the launcher's header draws it;
//   on its right three of the launcher's buttons, minimise and full screen (or back to a window) as its quiet metal
//   secondary buttons, a lighter plate under the pointer, and an X that quits after asking as its lime main button from
//   the start; held, a button is sunk. The window itself has no buttons: the game is minimised, put in full screen and
//   quit from here. It stays while the pointer is on it and goes up soon after it leaves, so it never sits on the
//   game's own controls at the top while they are used. No key brings it.
// - Its motion: the bar slides down out of the game's top edge, its foot first, and back up into it (overlay_motion.h:
//   a fifth of a second, slowing into its place; a little quicker up, gathering speed), never over the window's title
//   bar above: its window shows only the part of its picture that is below the edge. A step comes with each refresh of
//   the display and only places pictures made before. The notice and a counter in a top corner move with its foot. A
//   way turned back midway (the pointer back on it, the question) goes on from where it is. Where Windows shows no
//   animations, it comes and goes at once.
// - The handle: the game's green line along its top edge at the centre (a short piece of the bar's own foot line),
//   with a small tab of glass hanging from it in the lean of the game's own tabs and a chevron pointing down in the
//   tab, which says that a bar comes down from here; with the pointer on it, lime and a little deeper. As large as the
//   game's header leaves room for, at the game's own scale, so that it covers no button and no word of the game's (it
//   stands on the top end of the header's hairline divider, which is at the centre: overlay_scale.h). Clicks go through
//   it to the game; the pointer resting on it brings the bar down, and the handle then goes down with the bar's foot,
//   fading, and comes back up with it. Hidden while the bar is down, while the question or a notice is up, while the
//   game is held, and before the game's first picture.
// - The question before quitting: the bar's X and the taskbar's Close window ask it. The game dims and blurs behind a
//   card of glass with the question, the game's green line under it, a thin X, Keep playing as the launcher's lime main
//   button and Quit the game as its secondary, red under the pointer; the keys' choice in the launcher's cyan keyboard
//   ring. The game holds still meanwhile, so a click by mistake mid-song loses nothing. Asked over a minimised window,
//   the window comes back and the game draws its picture again before it holds, so the question shows over the game,
//   not over black. Alt+F4, F11 and Alt+Enter do nothing.
// - The notice: the server's two-line notice about a broadcast (a title, then where to watch), as a glass card that
//   slides down at the top of the game, stays for a few seconds and fades, stepped with the display as the bar is. A
//   red LIVE tag with a slanted end, as the game's tags, while broadcasting; once the broadcast has ended its title
//   says so alone, with no tag.
// - The cursor: a dart in the logo's chrome and lime, all lime while the mouse's finger is down on the game.
// - The frame counter: when the PC's settings ask for it, one more card of the overlay's glass, small, as the notice's
//   (its charcoal, its light edge and bevel, its small corners), at the bottom right, where it covers the fewest of the
//   game's own labels and buttons, unless another corner is chosen (at the top left, beside a song's pause button), 8
//   pixels in at 720 lines, at the smaller of the two scales the game stretches its layout by (overlay_scale.h), as the
//   handle is; in a song only (it waits in the menus, where no place is clear of the game's own on every screen). On it
//   the frames a second as a figure in the launcher's wide face, lime while they keep the display's rate and white
//   otherwise, FPS after them on their baseline, and the mean frame time under them with ms after it, quiet grey; both
//   numbers right-aligned in one column in cells as wide as their faces' widest digits, their units in the next
//   (counter_look.h). Over the last second, from the count of frames shown that the player keeps anyway (frames.cpp;
//   frame_rate.h says how it reads it). Shown whole, as every other piece, so its words keep their contrast over any frame
//   of the game. Hidden until the game's first frame and while the game is held still, never a 0 that the overlay itself
//   caused. It lets clicks through.
#include "overlay_win32.h"

// GDI+ and the picture it draws into, which the error box before the game draws with too (error_box_win32.cpp).
#include "canvas_win32.h"
// The game's frame behind the glass, read on the render thread; the glass and the faces.
#include "glass_capture.h"
#include "overlay_glass.h"
// The overlay's scale, the game's own with a floor at Windows' scale; the handle's own scale and its tab's sizes.
#include "overlay_scale.h"
// The frame counter's sizes, its rows and columns, its figure's colour and its frame time's words.
#include "counter_look.h"
// The bar's way down and up, and the handle's part in it.
#include "overlay_motion.h"
// The sound panel's layout, and the sound it sets.
#include "picture_panel.h"
#include "sound_panel.h"
#include "mixer.h"
#include "player.h"
#include "soundmix.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cwchar>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace player::overlay {

namespace {

using namespace Gdiplus;

HWND g_frame = nullptr, g_game = nullptr;
Hooks g_hooks{};
bool g_korean = false;
ULONG_PTR g_gdiplus = 0;

// What a piece is drawn for: the game's area's size, Windows' scale of its display, the room the bar takes at the top
// while it is down, and whether the frame is in full screen. The UI thread reads them from the windows; the painter
// draws for the ones its order carries, set for its thread while it draws (Drawing below).
struct View {
    int w = 1, h = 1;
    float dpi = 1;
    int top_room = 0;
    bool full = false;
    // Whether a song is going on (the word of keyboard play's hook, which follows the songs with keyboard play off too:
    // its first frame to its end): the notice and the frame counter stand in a song's places then, clear of the menus'
    // header otherwise (also where the player cannot tell: the hook not in). And
    // whether the game is known to be in its menus (no song, by the same word): the counter waits there, where the game's
    // screens leave it no place.
    bool song = false, menus = false;
};
// What the UI thread last saw of them (view_now), for what it places itself between pictures (the counter's and the
// notice's ways with the bar, the handle beside the notice, the counter waiting in the menus).
bool g_song_now = false, g_menus_now = false;
// The view the thread draws for now (null: the windows' own, on the UI thread).
thread_local const View* t_view = nullptr;

// A view set for the thread while a piece is drawn for it.
struct Drawing {
    const View* before;
    explicit Drawing(const View& v) : before(t_view) { t_view = &v; }
    ~Drawing() { t_view = before; }
    Drawing(const Drawing&) = delete;
    Drawing& operator=(const Drawing&) = delete;
};

#ifdef OVERLAY_TEST_HOOKS
// The probe's stand-in for Windows' scale (0: Windows' own), so that 150 % can be drawn on a PC at 100 %.
float g_test_dpi = 0;
// The probe's pictures without their words: the glass under the words alone, for their contrast.
bool g_test_no_words = false;
// The probe draws only: no window is ever shown or moved.
bool g_test_quiet = false;
// Where the words of the piece being drawn went and in what colour, for the probe's measure of their contrast, and
// whether they were cut to fit their box (an ellipsis in their place), which no look may do.
struct TestText {
    Gdiplus::RectF box;
    Gdiplus::Color colour;
    bool cut = false;
};
std::vector<TestText>* g_test_texts = nullptr;
// Where the bar's last look put its name (the wordmark), for the probe's check that the chips keep clear of it.
Gdiplus::RectF g_test_bar_name;
#endif

// Whether a window may be shown: never while the probe draws.
bool showing() {
#ifdef OVERLAY_TEST_HOOKS
    return !g_test_quiet;
#else
    return true;
#endif
}

// Whether words are drawn (the probe leaves them out for the glass under them alone).
bool words() {
#ifdef OVERLAY_TEST_HOOKS
    return !g_test_no_words;
#else
    return true;
#endif
}

// Windows' scale of the frame's display now (1 at 96 dpi), as the UI thread reads it.
float window_dpi() {
#ifdef OVERLAY_TEST_HOOKS
    // The probe's scale, when it set one.
    if (g_test_dpi > 0) return g_test_dpi;
#endif
    using DpiOf = UINT(WINAPI*)(HWND);
    // Windows 10 1607 has the call; an older one is taken as 96 dpi.
    static auto dpi_of = reinterpret_cast<DpiOf>(GetProcAddress(GetModuleHandleW(L"user32.dll"), "GetDpiForWindow"));
    return (dpi_of && g_frame ? static_cast<float>(dpi_of(g_frame)) : 96.0f) / 96.0f;
}

// The scale of the game's display a piece is drawn for: the painter's order's, else the window's own.
float dpi_scale() { return t_view ? t_view->dpi : window_dpi(); }

// The game's area on the screen (the UI thread's: the windows are its own).
RECT area() {
    RECT r{};
    // The game's own window, or the frame before it is made.
    GetWindowRect(g_game ? g_game : g_frame, &r);
    return r;
}

// The game's area's size: the view's while a piece is drawn for one, else the window's now.
int area_w() {
    if (t_view) return t_view->w;
    const RECT a = area();
    return std::max(1, static_cast<int>(a.right - a.left));
}
int area_h() {
    if (t_view) return t_view->h;
    const RECT a = area();
    return std::max(1, static_cast<int>(a.bottom - a.top));
}

// A cap on the scale while one piece is laid out and drawn (0: none): the question's card, which keeps within the
// game's area (AskScale below). Each thread its own: the UI thread lays the card out for its clicks while the painter
// draws it.
thread_local float t_scale_cap = 0;

// The overlay's scale: the game's own, which lays itself out for 720 lines and grows with its area (1.5 at 1080 lines, 3
// at 4K), so that the bar, the question, the notice and the counter keep the size of the game's own words and buttons in
// a small window as in a large one, and cover no more of the game on a display at 150 % than at 100 %; never below half
// its 720-line size at Windows' scale, where the bar's buttons are still large enough to hit (overlay_scale.h). The
// painter's view and the UI thread's clicks both come here, so a chip is hit where it is drawn.
float scale() {
    const float s = scale_for(area_h(), dpi_scale());
    // The question's card within its cap while it is laid out or drawn.
    return t_scale_cap > 0 ? std::min(s, t_scale_cap) : s;
}

// The question's card at 720 lines: its width, and its height mid-song (`song`, with the line about the song's record
// under the title) or in the menus (without it: shorter by the line's row, its buttons that much higher), as
// overlay_scale.h's ask_rows lays them out.
constexpr float kCardWidth = kAskWide;
constexpr float card_height(bool song) { return ask_rows(song).card_h; }

// The question's card at most three quarters of the game's area wide and nine tenths of it high, everything in it scaled
// with it. The overlay's own scale keeps it well within that (at most 54 % of the area's width, in a 4:3 one, and 42 % of
// its height, in the smallest the window holds): a guard, so that no scale can ever set the card past the game's edges.
// Held while the card is laid out or drawn, for the card asked mid-song (`song`) or not.
struct AskScale {
    float before;
    explicit AskScale(bool song) : before(t_scale_cap) {
        t_scale_cap = std::min(0.75f * static_cast<float>(area_w()) / kCardWidth, 0.9f * static_cast<float>(area_h()) / card_height(song));
    }
    ~AskScale() { t_scale_cap = before; }
    AskScale(const AskScale&) = delete;
    AskScale& operator=(const AskScale&) = delete;
};

// The frame counter at its own scale while it is laid out and drawn: the smaller of the two the game stretches its
// layout by, never below the overlay's floor (overlay_scale.h's counter_scale_for), which is never above the overlay's
// own, so a cap gives it exactly. The notice, which keeps clear of a counter in a top corner, lays that counter out
// under it too.
struct CounterScale {
    float before;
    CounterScale() : before(t_scale_cap) { t_scale_cap = counter_scale_for(area_w(), area_h(), dpi_scale()); }
    ~CounterScale() { t_scale_cap = before; }
    CounterScale(const CounterScale&) = delete;
    CounterScale& operator=(const CounterScale&) = delete;
};
// A length of the game's at 720 lines as pixels at the overlay's scale, whole (edges on whole pixels stay sharp). Every
// size of the overlay goes through here.
int px(float at720) { return static_cast<int>(std::lround(at720 * scale())); }
// The same, unrounded: a line's width, a blur.
float fpx(float at720) { return at720 * scale(); }

// The shadow under every piece: black at 35 %, blurred 18 (a CSS blur, twice its Gaussian's sigma) and 4 lower, at 720
// lines. The room a piece's window keeps around its glass for it: to its sides, above and below.
constexpr float kShadow = 0.35f, kShadowBlur = 18, kShadowDrop = 4;
constexpr float kRoomSide = 24, kRoomTop = 20, kRoomBottom = 28;
// The glass's blur (a Gaussian's sigma at 720 lines) and its saturation; the question's dim behind its card.
constexpr float kGlassBlur = 10, kGlassSaturation = 1.15f, kDimBlur = 4, kDim = 0.40f;
// The frame counter's window as a whole: shown whole, as every other piece (counter_look.h's kCounterOpacity says why).
constexpr BYTE kCounterAlpha = static_cast<BYTE>(kCounterOpacity);
// A piece wanted on the screen waits this long for its first picture with the frame behind it, then shows its bare
// tint; the bar and the question read ahead, so they rarely wait.
constexpr UINT64 kGlassWaitMs = 150;

// A layered popup owned by the frame: above the game, never taking the focus; `see_through` lets input pass.
HWND make_window(const wchar_t* name, WNDPROC proc, bool see_through) {
    WNDCLASSEXW c{};
    c.cbSize = sizeof c;
    c.lpfnWndProc = proc;
    c.hInstance = GetModuleHandleW(nullptr);
    c.hCursor = LoadCursorA(nullptr, IDC_ARROW);
    c.lpszClassName = name;
    RegisterClassExW(&c);
    // A tool window: none of its own on the taskbar or in Alt+Tab.
    const DWORD ex = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | (see_through ? WS_EX_TRANSPARENT : 0);
    return CreateWindowExW(ex, name, L"", WS_POPUP, 0, 0, 1, 1, g_frame, nullptr, c.hInstance, nullptr);
}

// The mark Windows leaves on a mouse message it made from a touch or a pen (GetMessageExtraInfo): such a message is no
// mouse's.
bool from_touch() { return (GetMessageExtraInfo() & 0xFFFFFF00) == 0xFF515700; }

// A line for the player's log, when the window gave the overlay a way to it.
void note(const char* line) {
    if (g_hooks.log) g_hooks.log(line);
}

// ---- words (the painter's: GDI+ is used on its thread alone, apart from the cursor's own pictures)

// The words' format: set tight (no room of GDI+'s either side), on one line, its spaces measured. One for each thread
// that sets words, as the picture measure() measures on: a GDI+ object is not to be used from two threads at once
// (Windows' GDI+ refuses or worse where Wine's lets it pass). Made on the thread's first use and kept for its life,
// never freed: a thread's end may come after GDI+ has shut down.
const StringFormat& tight() {
    thread_local const StringFormat* const f = [] {
        StringFormat* s = StringFormat::GenericTypographic()->Clone();
        s->SetFormatFlags(s->GetFormatFlags() | StringFormatFlagsNoWrap | StringFormatFlagsMeasureTrailingSpaces);
        return s;
    }();
    return *f;
}

// A text's box as `font` sets it: its advance and its line's height. Only on the painter's thread (claim_words): any
// other thread gets an empty box, the refusal counted and told once in the log (overlay_glass.h).
RectF measure(const std::wstring& text, const Font& f) {
    if (!words_here("a measure of words")) return RectF();
    // A one-pixel picture to measure on, one for each thread (as tight()'s format, kept for the thread's life).
    thread_local Bitmap* const probe = new Bitmap(1, 1, PixelFormat32bppPARGB);
    Graphics g(probe);
    smooth(g);
    RectF box;
    g.MeasureString(text.c_str(), -1, &f, PointF(0, 0), &tight(), &box);
    return box;
}

// The probe's note of words drawn (or that would be), opaque ones only: a faint one under them is no words of its own;
// `cut` when they did not fit their box.
void note_words(RectF box, const Color& colour, bool cut = false) {
#ifdef OVERLAY_TEST_HOOKS
    if (g_test_texts && colour.GetA() == 255) g_test_texts->push_back(TestText{box, colour, cut});
#else
    (void)box;
    (void)colour;
    (void)cut;
#endif
}

// Words with the top left of their line at `at`. Only on the painter's thread: on any other, nothing is drawn (the
// refusal counted and told once).
void say(Graphics& g, const std::wstring& text, const Font& f, const Color& colour, PointF at) {
    if (!words_here("drawing words")) return;
    const RectF size = measure(text, f);
    note_words(RectF(at.X, at.Y, size.Width, size.Height), colour);
    if (!words()) return;
    SolidBrush brush(colour);
    g.DrawString(text.c_str(), -1, &f, at, &tight(), &brush);
}

// Words centred in a box, on one line (cut with an ellipsis where the box is too narrow). Only on the painter's thread,
// as say().
void say_centred(Graphics& g, const std::wstring& text, const Font& f, const Color& colour, RectF box) {
    if (!words_here("drawing words")) return;
    const RectF size = measure(text, f);
    const float tw = std::min(size.Width, box.Width);
    // Wider than the box by more than rounding: GDI+ cuts them with an ellipsis, which the probe reports.
    note_words(RectF(box.X + (box.Width - tw) / 2, box.Y + (box.Height - size.Height) / 2, tw, size.Height), colour, size.Width > box.Width + 0.5f);
    if (!words()) return;
    std::unique_ptr<StringFormat> centre(tight().Clone());
    centre->SetAlignment(StringAlignmentCenter);
    centre->SetLineAlignment(StringAlignmentCenter);
    centre->SetTrimming(StringTrimmingEllipsisCharacter);
    SolidBrush brush(colour);
    g.DrawString(text.c_str(), -1, &f, box, centre.get(), &brush);
}

// Text broken into lines of at most `room` pixels at its spaces, as Korean is set (GDI+ would break between any two
// Hangul syllables, leaving one alone on a line); a word longer than the room stays whole on its own line.
std::vector<std::wstring> wrap_words(const std::wstring& text, const Font& f, float room) {
    std::vector<std::wstring> lines;
    std::wstring line;
    std::size_t at = 0;
    while (at <= text.size()) {
        std::size_t space = text.find(L' ', at);
        if (space == std::wstring::npos) space = text.size();
        const std::wstring word = text.substr(at, space - at);
        const std::wstring longer = line.empty() ? word : line + L" " + word;
        if (measure(longer, f).Width <= room || line.empty()) {
            line = longer;
        } else {
            lines.push_back(line);
            line = word;
        }
        at = space + 1;
    }
    if (!line.empty()) lines.push_back(line);
    return lines;
}

// The same, its lines made as even as they can be in as few lines: the narrowest room that still takes no more lines
// than the full room does, so that a long line never leaves one word alone under it ("볼 수" / "있어요").
std::vector<std::wstring> wrap_even(const std::wstring& text, const Font& f, float room) {
    auto lines = wrap_words(text, f, room);
    if (lines.size() < 2) return lines;
    // Halving the room between what fits in that many lines and the full room, to within a pixel.
    float low = 0, high = room;
    while (high - low > 1) {
        const float mid = (low + high) / 2;
        if (wrap_words(text, f, mid).size() <= lines.size()) high = mid;
        else low = mid;
    }
    return wrap_words(text, f, high);
}

// ---- the glass's pieces, as the painter makes them

// The pictures the painter has made so far: each new one gets the next number, so that the UI thread can tell a new
// picture from one it already shows.
std::atomic<unsigned> g_made{0};

// A piece of glass as the painter keeps it: its look, its window's place in the game's area, the frame behind it as
// blurred for that place, and the picture made from them, kept with what it was made from so that it is made again only
// when one of them changed. Two pictures in turn: the one the UI thread may still show, and one to draw the next into.
struct Paint {
    Look look;
    // What its look was made for (its order's look as text: the same text, the same look).
    std::string made_for;
    // A number that changes with every new look.
    int look_serial = 0;
    // The window's place in the game's area.
    int x = 0, y = 0;
    // The handle's alone: the rows of its rail at its picture's top.
    int lip = 0;
    // The frame behind it, blurred, for the place it was made for, and the hash of what it was made from.
    Backdrop backdrop;
    std::uint64_t backdrop_from = 0;
    bool have_backdrop = false;
    // The picture made last, and the one before it (drawn into again once the UI thread has let it go).
    std::shared_ptr<Canvas> picture, spare;
    unsigned made = 0;
    // What the picture shows: its look, its frame's hash (0: the bare tint) and its place.
    int drawn_serial = -1;
    std::uint64_t drawn_hash = 1;
    int drawn_x = -1, drawn_y = -1;
};

// The blur's reach around a piece, which the reads take in as well: three sigmas.
int blur_reach() { return px(kGlassBlur * 3); }

// A picture of w by h to draw into: the spare one when the UI thread no longer holds it (only the painter hands
// pictures out, so no other thread can take it back meanwhile), else a new one.
std::shared_ptr<Canvas> free_canvas(std::shared_ptr<Canvas>& spare, int w, int h) {
    if (spare && spare.use_count() == 1 && spare->w == w && spare->h == h) {
        // The UI thread's last use of it (UpdateLayeredWindow reading its pixels) before it let it go, seen before it
        // is drawn into: the count's fall was a release, this the acquire that pairs with it.
        std::atomic_thread_fence(std::memory_order_acquire);
        return std::move(spare);
    }
    return std::make_shared<Canvas>(std::max(1, w), std::max(1, h));
}

// The piece's picture as its look, the frame behind and its place make it now, from the read `shots`; true when it
// changed. The frame behind is blurred again only when what it is made from changed.
bool paint_draw(Paint& p, const std::vector<glass::Shot>& shots) {
    Backdrop raw;
    const bool behind = backdrop_from(shots, glass::Rect{p.x, p.y, p.look.w, p.look.h}, blur_reach(), raw);
    if (behind && (!p.have_backdrop || raw.hash != p.backdrop_from)) {
        p.backdrop_from = raw.hash;
        soften(raw, fpx(kGlassBlur), kGlassSaturation, 0);
        p.backdrop = std::move(raw);
    }
    p.have_backdrop = behind;
    const std::uint64_t hash = behind ? p.backdrop_from : 0;
    if (p.picture && p.drawn_serial == p.look_serial && p.drawn_hash == hash && p.drawn_x == p.x && p.drawn_y == p.y && p.picture->w == p.look.w &&
        p.picture->h == p.look.h) {
        return false;
    }
    std::shared_ptr<Canvas> c = free_canvas(p.spare, p.look.w, p.look.h);
    if (!c->bits) return false;
    // From nothing: a piece alone over the game.
    std::memset(c->bits, 0, static_cast<std::size_t>(c->w) * static_cast<std::size_t>(c->h) * 4);
    compose(*c, 0, 0, p.look, behind ? &p.backdrop : nullptr, p.x, p.y);
    p.spare = std::move(p.picture);
    p.picture = std::move(c);
    p.made = ++g_made;
    p.drawn_serial = p.look_serial;
    p.drawn_hash = hash;
    p.drawn_x = p.x;
    p.drawn_y = p.y;
    return true;
}

// A piece's glass edge: a thin light line around it, lighter along the top, as light catches the top of a pane.
void edge(Graphics& g, RectF r, float radius) {
    GraphicsPath path;
    // On the glass's outermost pixels: half a line in.
    const float line = std::max(1.0f, fpx(1));
    rounded(path, RectF(r.X + line / 2, r.Y + line / 2, r.Width - line, r.Height - line), std::max(0.0f, radius - line / 2));
    // White at 24 % along the top, falling to 12 % by a corner's height down and staying there below.
    const Color stops[] = {Color(61, 255, 255, 255), Color(31, 255, 255, 255), Color(31, 255, 255, 255)};
    LinearGradientBrush lit(PointF(0, r.Y - 1), PointF(0, r.Y + r.Height + 1), stops[0], stops[2]);
    const float bend = std::clamp((std::max(radius, fpx(8)) + 1) / (r.Height + 2), 0.05f, 0.95f);
    const REAL at[] = {0.0f, bend, 1.0f};
    lit.SetInterpolationColors(stops, at, 3);
    Pen pen(&lit, line);
    g.DrawPath(&pen, &path);
}

// A piece's glass shape and shadow: a rounded rectangle `glass` in a window of w by h.
void pane_shape(Look& look, int w, int h, RectF glass, float radius, bool beyond = false) {
    shape(look, w, h, glass, radius, beyond, kShadow, fpx(kShadowBlur), fpx(kShadowDrop));
}

// A new picture for a look's words and lines, of the look's size, cleared.
Graphics* fresh_fore(Look& look, std::unique_ptr<Bitmap>& surface) {
    look.fore = std::make_unique<Canvas>(std::max(1, look.w), std::max(1, look.h));
    if (look.fore->bits) std::memset(look.fore->bits, 0, static_cast<std::size_t>(look.fore->w) * static_cast<std::size_t>(look.fore->h) * 4);
    surface = look.fore->surface();
    auto* g = new Graphics(surface.get());
    smooth(*g);
    return g;
}

// ---- the game's own look, as its frames show it (measured at 1080 lines; sizes here at 720)

namespace game {
// The red of its LIVE tags, light to deep (the notice's tag while a broadcast is live).
const Color kRedTop(255, 0xC4, 0x2B, 0x1C), kRedFoot(255, 0x9E, 0x1F, 0x14);
// The line under its tab row and along its notice band.
const Color kLine(255, 0x64, 0xBB, 0x3E);
}  // namespace game

// The game's bevel inside a piece's edge: a line of light along its top and a line of shade along its foot, clear of
// the corners. `light` and `dark` are their alphas.
void bevel(Graphics& g, RectF r, float radius, BYTE light, BYTE dark) {
    const float line = std::max(1.0f, fpx(1));
    // Inside the glass's own edge: the second pixel row from the top and from the foot.
    const float top = r.Y + line * 1.5f, foot = r.Y + r.Height - line * 1.5f;
    const float x0 = r.X + std::max(radius, line), x1 = r.X + r.Width - std::max(radius, line);
    Pen up(Color(light, 255, 255, 255), line), down(Color(dark, 0, 0, 0), line);
    g.DrawLine(&up, x0, top, x1, top);
    g.DrawLine(&down, x0, foot, x1, foot);
}

// The game's line along an edge: a pixel of its green (or another colour) from x0 to x1 at row y, whole in the middle
// and fading out toward both ends, as the line under its tab row does.
void game_line(Graphics& g, float x0, float x1, float y, const Color& colour) {
    if (x1 <= x0) return;
    const Color clear(0, colour.GetR(), colour.GetG(), colour.GetB());
    const Color stops[] = {clear, colour, colour, clear};
    const REAL at[] = {0.0f, 0.3f, 0.7f, 1.0f};
    // A pixel past both ends, so that the gradient's own ends do not wrap onto the line's.
    LinearGradientBrush brush(PointF(x0 - 1, 0), PointF(x1 + 1, 0), stops[0], stops[3]);
    brush.SetInterpolationColors(stops, at, 4);
    g.FillRectangle(&brush, x0, y, x1 - x0, std::max(1.0f, fpx(1)));
}

// A line's middle where a line `width` wide (a whole number of pixels) has both its edges on whole pixels: crisp, and at
// most half a pixel from where it was asked.
float crisp(float at, float width) { return std::floor(at - width / 2 + 0.5f) + width / 2; }

// ---- the bar's sizes and the room it takes (both threads: the UI thread's clicks, the painter's pictures)

// What is under the pointer on the bar: nothing, the X (at the right end), the full screen chip (left of it), the
// minimise chip (left of that), the Sound button (left of that, a word beside its speaker) or the Picture button (left of
// that, a word beside its sign).
constexpr int kNone = -1, kQuitChip = 0, kScreenChip = 1, kMinChip = 2, kSoundChip = 3, kPictureChip = 4;
// They as they stand, from the left: the order the keys go along the bar.
constexpr int kChips[] = {kPictureChip, kSoundChip, kMinChip, kScreenChip, kQuitChip};
// Whether the pieces at the game's top (the notice, a counter in a top corner) are placed under the bar (the UI
// thread's): from when the bar has come down whole until it has gone up. While the bar is on its way they keep the
// place they had and are moved with it.
bool g_bar_room = false;

// The bar's height, the chips' size, the gap between them and their room from the bar's right end, at this scale
// (overlay_scale.h's bar: 74 at 720 lines, as the game's own X at the top right of its song and music screens reaches
// row 70, its soft edge, measured on the game's frames, and the bar covers it whole with 4 to spare; the X as far in
// from the bar's right end as the wordmark from its left).
int bar_height() { return px(kBarTall); }
int chip_size() { return px(kChipSize); }
int chip_gap() { return px(kChipGap); }

// The room the bar takes at the top of the game's area once it is down (0 once it is up): what sits at the top is
// placed under it rather than being covered. The painter's view says it for the picture it draws.
int top_room() {
    if (t_view) return t_view->top_room;
    return g_bar_room ? bar_height() : 0;
}

// A chip's square on a bar `w` pixels wide: the X at the right end, the full screen chip left of it, minimise left of
// that; each centred in the bar's height.
RectF chip_rect(int which, int w) {
    const float size = static_cast<float>(chip_size());
    if (which == kSoundChip || which == kPictureChip) {
        // Left of minimise by the same gap, as tall as the others, kSoundChipWide wide (sound_panel.h); the Picture button
        // left of the Sound button likewise (picture_panel.h).
        const float wide = static_cast<float>(px(kSoundChipWide)), wide2 = static_cast<float>(px(kPictureChipWide));
        const float sound = static_cast<float>(chip_left(kMinChip, w, scale()) - chip_gap()) - wide;
        const float top = static_cast<float>((bar_height() - chip_size()) / 2);
        return which == kSoundChip ? RectF(sound, top, wide, size) : RectF(sound - static_cast<float>(chip_gap()) - wide2, top, wide2, size);
    }
    // Across: overlay_scale.h's arithmetic, which a check holds to the wordmark's end; down, in the bar's middle.
    const float x = static_cast<float>(chip_left(which, w, scale()));
    return RectF(x, static_cast<float>((bar_height() - chip_size()) / 2), size, size);
}

// The chip under a point of the bar's window, or kNone.
int chip_at(int x, int y) {
    for (int which : kChips) {
        if (chip_rect(which, area_w()).Contains(static_cast<REAL>(x), static_cast<REAL>(y))) return which;
    }
    return kNone;
}

// ---- the handle's size and place (both threads)

// The handle as drawn, at 720 lines (overlay_scale.h has its tab's and its rail's sizes, which checks hold to the game's
// header, and the reach a resting pointer brings the bar from, which keeps to the same room: the tab as drawn hangs
// inside it at rest and lit, and the ends of the rail lit beyond it lie on the game's top edge, where a resting pointer
// brings the bar as well): its rail fading out over three tenths of its length toward either end as the bar's own foot
// line does; the tab's foot corners rounded 3.6 and its outline 2 wide; in the tab a chevron pointing down, 12.6 wide
// and 5.9 deep, its top 5.4 below the edge (8.4 with the pointer on it: pulled down), 2.5 thick.
constexpr float kRailFade = 0.3f;
constexpr float kTabRound = 3.6f, kTabEdge = 2;
constexpr float kChevWide = 12.6f, kChevDeep = 5.9f, kChevTop = 5.4f, kChevTopLit = 8.4f, kChevStroke = 2.5f;
// How strong each part is: the tab's charcoal glass at 78 % with a little light at its top that is gone by its foot;
// the rail and the outline at 95 % at rest, the shade under the rail at 35 %; the chevron at 96 %.
constexpr float kTabGlass = 0.78f, kTabSheen = 0.06f, kHandleLine = 0.95f, kRailShadeAlpha = 0.35f, kChevAlpha = 0.96f;
// The room the handle's window keeps beside and below what is drawn (its smooth edges).
constexpr float kHandleRoom = 4;

// The handle's own scale: the game's exactly, with no floor (overlay_scale.h says why).
float handle_scale() { return handle_scale_for(area_w(), area_h()); }
// A length of the handle's at 720 lines as pixels at its scale, unrounded.
float hpx(float at720) { return at720 * handle_scale(); }

// Whether (x, y) of the game's area is on the handle, as the pointer rests there: its reach (overlay_scale.h), at the
// handle's own scale for the game's area now.
bool on_handle(int x, int y) { return in_handle_reach(x, y, area_w(), area_h()); }

// ---- the frame counter's look (the painter's)

// The counter's faces at this scale (counter_look.h's sizes): the figure in DMTQ Wide, the launcher's figures' face; the
// units and the frame time in Pretendard SemiBold, as the overlay sets its values (the sound panel's levels): at the
// overlay's small size a regular stroke is thinner than a pixel and shows darker than its grey (counter_look.h says by
// how much); never under their least size in a small window (counter_small_px).
std::unique_ptr<Font> counter_small() { return font(Weight::kSemiBold, counter_small_px(scale()), false); }

// What those faces measure at this scale, which the counter is laid out by: the widest digit of each (a digit's cell:
// tabular figures, which GDI+ does not set from the faces' own), the small face's full stop, its wider unit.
CounterFaces counter_faces() {
    CounterFaces f;
    auto figure = wide_font(fpx(kCounterFigure));
    auto small = counter_small();
    for (wchar_t d = L'0'; d <= L'9'; ++d) {
        f.figure_cell = std::max(f.figure_cell, measure(std::wstring(1, d), *figure).Width);
        f.small_cell = std::max(f.small_cell, measure(std::wstring(1, d), *small).Width);
    }
    f.small_point = measure(L".", *small).Width;
    f.unit_w = std::max(measure(L"FPS", *small).Width, measure(L"ms", *small).Width);
    return f;
}

// The counter's glass at this scale: the same whatever its numbers (three digits' room), so that its place never moves
// with them. Measured with GDI+ (the painter's); the UI thread lays it out by its faces' widths instead (counter_file_faces).
struct FpsMetrics {
    float w, h;
};
FpsMetrics fps_metrics() {
    const CounterLayout l = counter_layout(counter_faces(), scale());
    return FpsMetrics{l.w, l.h};
}

// Whether a song is going on for the piece being laid out, and whether the game is known to be in its menus: the painter's
// view's, the UI thread's last look otherwise.
bool song_now() { return t_view ? t_view->song : g_song_now; }
bool menus_now() { return t_view ? t_view->menus : g_menus_now; }

// The bar's whole height at the overlay's own scale, whatever cap a piece is laid out under (the counter's own scale):
// what stands under the menus' header stands under the bar too.
int bar_whole() { return static_cast<int>(std::lround(kBarTall * scale_for(area_h(), dpi_scale()))); }

// The counter's glass's top left for its corner (Settings::ShowFps's order: 1 top left, 2 top right, 3 bottom left, 4
// bottom right), as overlay_scale.h's counter_at places it: in a song in its corner, 8 pixels in at 720 lines, at the
// left 8 right of the game's pause button and the column under it (it covers nothing a song uses), at the top left under
// the bar while that is down; at the top right of a song, and where the player cannot tell a song from the menus whatever
// the corner, under the menus' header at the right, clear of the pause screen's Q and MAX (in the menus it waits:
// overlay_scale.h's counter_has_menus_place says why). The
// pause button is as wide as the game's width says in every shape, so beside it the counter keeps its 8 at 21:9, where the
// height's scale would put it on the button, and at 4:3. Laid out at the counter's own scale (CounterScale), as its look is.
POINT fps_place(int corner, int chip_w, int chip_h) {
    const CounterAt at = counter_at(corner, area_w(), area_h(), px(8), chip_w, chip_h, top_room(), song_now(), bar_whole(), px(kMenusRight));
    return POINT{at.x, at.y};
}

// A piece's window around its glass at (gx, gy) of gw by gh: the shadow's room on every side, within the game's area.
RECT window_around(int gx, int gy, int gw, int gh) {
    RECT r{gx - px(kRoomSide), gy - px(kRoomTop), gx + gw + px(kRoomSide), gy + gh + px(kRoomBottom)};
    r.left = std::max(0L, r.left);
    r.top = std::max(0L, r.top);
    r.right = std::min(static_cast<LONG>(area_w()), r.right);
    r.bottom = std::min(static_cast<LONG>(area_h()), r.bottom);
    return r;
}

// A number set in tabular figures: each digit in the middle of a cell `cell` wide, any other character (a full stop, a
// dash) in its own advance, the whole right-aligned on `right` with its baseline at `base`, the face's `ascent` above
// it (overlay_glass.h's face_ascent and wide_ascent): its digits keep their places as the number changes.
void tabular(Graphics& g, const std::wstring& text, const Font& f, float ascent, float cell, float right, float base, const Color& colour) {
    // Each character's room, and the whole's.
    std::vector<float> room;
    float whole = 0;
    for (wchar_t c : text) {
        room.push_back(c >= L'0' && c <= L'9' ? cell : measure(std::wstring(1, c), f).Width);
        whole += room.back();
    }
    // From the column's right edge back by the whole, each character on the middle of its room, its line's top above the
    // baseline by the face's ascent.
    float x = right - whole;
    const float top = base - ascent;
    for (std::size_t i = 0; i < text.size(); ++i) {
        const std::wstring one(1, text[i]);
        say(g, one, f, colour, PointF(x + (room[i] - measure(one, f).Width) / 2, top));
        x += room[i];
    }
}

// The counter's look for `fps` frames a second and `ms` a frame (fps below 0: not measured yet, dashes) in `corner`, its
// figure `lit` or not (the looks' CounterLight): one of the overlay's cards of glass (the notice's charcoal over the
// frame, its light edge and bevel, its small corners), small; on it the frames a second as a figure in the launcher's
// wide face, lime while they keep the display's rate and white otherwise, FPS after them on their baseline and the frame
// time under them with ms after it, both in the overlay's quiet grey; the two numbers right-aligned in one column, their
// units in the next (counter_look.h). Its window's place goes to the paint.
void fps_look(Paint& p, int fps, float ms, int corner, bool lit) {
    const CounterFaces faces = counter_faces();
    // The figure's words: its digits, or two dashes before the first measure.
    const std::wstring figure = fps < 0 ? std::wstring(L"--") : std::to_wstring(fps);
    const CounterLayout l = counter_layout(faces, scale());
    const POINT at = fps_place(corner, static_cast<int>(l.w), static_cast<int>(l.h));
    const RECT chip{at.x, at.y, at.x + static_cast<LONG>(l.w), at.y + static_cast<LONG>(l.h)};
    const RECT win = window_around(chip.left, chip.top, static_cast<int>(l.w), static_cast<int>(l.h));
    p.x = win.left;
    p.y = win.top;
    Look& look = p.look;
    const int w = win.right - win.left, h = win.bottom - win.top;
    const RectF glass(static_cast<REAL>(chip.left - win.left), static_cast<REAL>(chip.top - win.top), static_cast<REAL>(chip.right - chip.left),
                      static_cast<REAL>(chip.bottom - chip.top));
    // The overlay's cards' glass: their corners, their shadow, the pieces' tint in the game's charcoal top to foot.
    const float radius = fpx(kCounterRound);
    pane_shape(look, w, h, glass, radius);
    look.tint = kTintPiece;
    const std::uint8_t charcoal[3] = {kTintR, kTintG, kTintB};
    std::copy(charcoal, charcoal + 3, look.tint_top);
    std::copy(charcoal, charcoal + 3, look.tint_foot);
    std::unique_ptr<Bitmap> surface;
    std::unique_ptr<Graphics> g(fresh_fore(look, surface));
    // The light edge round it, lighter along its top, and the game's bevel inside it, as the notice has them.
    edge(*g, glass, radius);
    bevel(*g, glass, radius, 40, 90);
    auto figure_font = wide_font(fpx(kCounterFigure));
    auto small = counter_small();
    // The faces' ascents, from the families the fonts were made from (never read back from a font: overlay_glass.h).
    const float figure_ascent = wide_ascent(fpx(kCounterFigure)), small_ascent = face_ascent(Weight::kSemiBold, counter_small_px(scale()), false);
    // The frames a second: the figure, lime while they keep the display's rate.
    const Color& figure_colour = lit ? tone::kLime : tone::kPrimary;
    tabular(*g, figure, *figure_font, figure_ascent, faces.figure_cell, glass.X + l.numbers_right, glass.Y + l.figure_base, figure_colour);
    // Its unit after it on the figure's baseline, quiet.
    say(*g, L"FPS", *small, tone::kSecondary, PointF(glass.X + l.units_left, glass.Y + l.figure_base - small_ascent));
    // The mean frame time under it in the same column, and its unit in the units' column; dashes with none to give (not
    // measured yet, or no frame in the last second).
    tabular(*g, wide(counter_time(fps, ms)), *small, small_ascent, faces.small_cell, glass.X + l.numbers_right, glass.Y + l.small_base, tone::kSecondary);
    say(*g, L"ms", *small, tone::kSecondary, PointF(glass.X + l.units_left, glass.Y + l.small_base - small_ascent));
    // The words' zone: the glass's inside, as dark as its small grey words need over the frame behind it.
    const float pad_x = fpx(kCounterPadX), pad_y = fpx(kCounterPadY);
    look.zones = {Look::Zone{glass.X + pad_x / 2, glass.Y + pad_y / 2, glass.X + glass.Width - pad_x / 2, glass.Y + glass.Height - pad_y / 2, kCounterUnder}};
    look.feather = fpx(6);
    ++p.look_serial;
}

// ---- the bar's look (the painter's)

// The full screen chip's icon centred at (cx, cy): four corner brackets, their corners out (to full screen) or in (back
// to a window, when `full`), each arm on whole pixels for the pen's width (crisp).
void screen_icon(Graphics& g, Pen& line, float cx, float cy, bool full) {
    // The brackets' reach from the centre and the length of each arm, in whole pixels.
    const float outer = std::round(fpx(8)), inner = std::round(fpx(3)), arm = std::round(fpx(4.5f));
    const float width = line.GetWidth();
    for (int sx : {-1, 1}) {
        for (int sy : {-1, 1}) {
            // Out: the corner at the outer point, the arms going back in; in: the corner near the centre, the arms
            // going out, as the corners of a smaller square pushed in.
            const float corner = full ? inner : outer;
            const float back = full ? arm : -arm;
            const float x = crisp(cx + static_cast<float>(sx) * corner, width), y = crisp(cy + static_cast<float>(sy) * corner, width);
            const PointF bracket[] = {PointF(x, y + static_cast<float>(sy) * back), PointF(x, y), PointF(x + static_cast<float>(sx) * back, y)};
            g.DrawLines(&line, bracket, 3);
        }
    }
}

// An X centred at (cx, cy), `half` from its centre to each end.
void cross(Graphics& g, Pen& line, float cx, float cy, float half) {
    g.DrawLine(&line, cx - half, cy - half, cx + half, cy + half);
    g.DrawLine(&line, cx - half, cy + half, cx + half, cy - half);
}

// The minimise chip's glyph centred at (cx, cy): a short bar across, 14 long at 720 lines, on whole pixels for the pen's
// width (crisp).
void minimise_icon(Graphics& g, Pen& line, float cx, float cy) {
    const float half = std::round(fpx(7)), y = crisp(cy, line.GetWidth());
    g.DrawLine(&line, cx - half, y, cx + half, y);
}

// The bar's name: the OpenDMTQ wordmark as the launcher's header draws it (OPEN over its lime line, DMTQ in chrome with
// the Q lit; its pictures beside the player, overlay_glass.h's wordmark), 22 in from the bar's left end at 720 lines,
// as far as the X from its right end (overlay_scale.h's kBarEnds), and centred in its height as the header centres its
// own; drawn down with GDI+'s finest filter from the picture of the next larger scale when there is none of this one.
// Where the pictures are not there, "OPEN DMTQ" in the launcher's wordmark face, spaced out as its header spaces OPEN.
// Where it went, for its zone.
RectF bar_name(Graphics& g, float h) {
    float drawn_for = 0;
    if (Bitmap* mark = wordmark(scale(), drawn_for)) {
        const float k = scale() / drawn_for;
        const auto pw = static_cast<float>(mark->GetWidth()), ph = static_cast<float>(mark->GetHeight());
        // At its own size, on whole pixels: the picture's pixels as they are, nothing filtered.
        const bool own = std::fabs(k - 1.0f) < 0.001f;
        float x0 = wordmark_left(scale()), y = (h - ph * k) / 2;
        if (own) {
            x0 = std::round(x0);
            y = std::round(y);
        }
        const InterpolationMode before = g.GetInterpolationMode();
        g.SetInterpolationMode(own ? InterpolationModeNearestNeighbor : InterpolationModeHighQualityBicubic);
        // The picture's edge repeated past it as the filter reads beyond it (no dark fringe at the mark's sides).
        ImageAttributes edges;
        edges.SetWrapMode(WrapModeTileFlipXY);
        g.DrawImage(mark, RectF(x0, y, pw * k, ph * k), 0, 0, pw, ph, UnitPixel, &edges);
        g.SetInterpolationMode(before);
        return RectF(x0, y, pw * k, ph * k);
    }
    const std::wstring name = L"OPEN DMTQ";
    // 0.2 em after each letter.
    const float size = fpx(15);
    const float spacing = size * 0.2f;
    auto f = wide_font(size);
    const float line = measure(L"O", *f).Height;
    const float x0 = wordmark_left(scale()), y = (h - line) / 2;
    float x = x0;
    for (std::size_t i = 0; i < name.size(); ++i) {
        const std::wstring letter(1, name[i]);
        say(g, letter, *f, tone::kPrimary, PointF(x, y));
        x += measure(letter, *f).Width + (i + 1 < name.size() ? spacing : 0.0f);
    }
    return RectF(x0, y, x - x0, line);
}

// The bar's look for the chip under the pointer, the one held, and full screen or not (its chip's icon the other way),
// across the view's whole width.
// The Sound button's speaker centred at (cx, cy): a box and its cone, and two waves out of it, in the button's ink.
void speaker_icon(Graphics& g, Pen& line, float cx, float cy) {
    const float u = fpx(1);
    // The cone, its narrow end the box: drawn as one outline, closed.
    const PointF cone[] = {PointF(cx - 7 * u, cy - 2.5f * u), PointF(cx - 4 * u, cy - 2.5f * u), PointF(cx + 0.5f * u, cy - 6.5f * u),
                           PointF(cx + 0.5f * u, cy + 6.5f * u), PointF(cx - 4 * u, cy + 2.5f * u), PointF(cx - 7 * u, cy + 2.5f * u)};
    g.DrawPolygon(&line, cone, 6);
    // The waves: two arcs to its right, the inner shorter.
    g.DrawArc(&line, cx - 0.5f * u, cy - 4 * u, 6 * u, 8 * u, -55, 110);
    g.DrawArc(&line, cx - 0.5f * u, cy - 7.5f * u, 10 * u, 15 * u, -55, 110);
}

// The Picture button's sign centred at (cx, cy): a circle, one half of it filled, the sign of contrast.
void picture_icon(Graphics& g, Pen& line, float cx, float cy) {
    const float r = fpx(6.5f);
    g.DrawEllipse(&line, cx - r, cy - r, 2 * r, 2 * r);
    Color ink;
    line.GetColor(&ink);
    SolidBrush fill(ink);
    g.FillPie(&fill, cx - r, cy - r, 2 * r, 2 * r, -90, 180);
}

// The panels that hang from the bar, one at a time: what is open.
enum class Panel { kNone, kSound, kPicture };

// Their names in the language of the PC: on their buttons and at their tops.
const wchar_t* panel_word(Panel p) { return p == Panel::kSound ? (g_korean ? L"사운드" : L"Sound") : (g_korean ? L"화면" : L"Picture"); }

void bar_look(Paint& p, int hover, int pressed, bool full, Panel open, int keyed) {
    const int w = area_w();
    Look& look = p.look;
    const int h = bar_height();
    const int win_h = h + px(kRoomBottom);
    // Glass across the game's whole width, square, from its very top: its shape goes past the window's sides and top,
    // so that its shadow falls evenly under it (made again only for a new size: shape() keeps what it made).
    pane_shape(look, w, win_h, RectF(-1000, -1000, static_cast<REAL>(w + 2000), static_cast<REAL>(h + 1000)), 0, true);
    look.top = 0;
    look.height = static_cast<float>(h);
    look.tint = kTintPiece;
    p.x = 0;
    p.y = 0;
    std::unique_ptr<Bitmap> surface;
    std::unique_ptr<Graphics> g(fresh_fore(look, surface));
    // The game's bevel along its top (a faint line of light), then its green line along its foot, its one edge in sight
    // (the others are the game's own), fading out toward both ends as the line under the game's tab row does.
    {
        const float line = std::max(1.0f, fpx(1));
        SolidBrush light(Color(30, 255, 255, 255));
        g->FillRectangle(&light, 0.0f, 0.0f, static_cast<REAL>(w), line);
        SolidBrush shade(Color(70, 0, 0, 0));
        g->FillRectangle(&shade, 0.0f, static_cast<REAL>(h) - 2 * line, static_cast<REAL>(w), line);
        game_line(*g, 0, static_cast<float>(w), static_cast<float>(h) - line, game::kLine);
    }
    // The name on the left, in the wordmark's face.
    const RectF name = bar_name(*g, static_cast<float>(h));
#ifdef OVERLAY_TEST_HOOKS
    // Where it went, for the probe.
    g_test_bar_name = name;
#endif
    // The chips as the launcher's buttons (cut at two corners, raised, sunk while held): the X its main button, in the
    // lime from the start with a dark X, so that it stands out the moment the bar shows, a little brighter under the
    // pointer; full screen and minimise its secondary buttons, quiet metal, a lighter plate under the pointer, no lime.
    // Their glyphs bolder than the words' lines (2.5 at 720 lines, in whole pixels so that they stay crisp).
    g->Flush(FlushIntentionSync);
    for (int which : kChips) {
        const RectF r = chip_rect(which, w);
        const bool quit = which == kQuitChip;
        const bool lit = which == hover;
        // Held, or a panel's button while its panel is open (the state it marks): sunk.
        const bool in = (lit && which == pressed) || (which == kSoundChip && open == Panel::kSound) || (which == kPictureChip && open == Panel::kPicture);
        const Fill& fill = quit ? (in ? launcher::kMainPressed : lit ? launcher::kMainHover : launcher::kMain)
                                : (in ? launcher::kMetalPressed : lit ? launcher::kMetalHover : launcher::kMetal);
        launcher_face(*look.fore, static_cast<int>(r.X), static_cast<int>(r.Y), static_cast<int>(r.Width), static_cast<int>(r.Height), fill, in, scale());
        // The keys' choice, as the question marks it.
        if (which == keyed) launcher_ring(*look.fore, static_cast<int>(r.X), static_cast<int>(r.Y), static_cast<int>(r.Width), static_cast<int>(r.Height), scale());
    }
    const float stroke = std::max(2.0f, std::round(fpx(2.5f)));
    for (int which : {kQuitChip, kScreenChip, kMinChip}) {
        const RectF r = chip_rect(which, w);
        const bool quit = which == kQuitChip;
        Pen line_pen(quit ? launcher::kMainInk : launcher::kMetalInk, stroke);
        line_pen.SetLineJoin(LineJoinMiter);
        const float cx = r.X + r.Width / 2, cy = r.Y + r.Height / 2;
        if (quit) {
            line_pen.SetStartCap(LineCapRound);
            line_pen.SetEndCap(LineCapRound);
            cross(*g, line_pen, cx, cy, fpx(6.5f));
        } else if (which == kScreenChip) {
            screen_icon(*g, line_pen, cx, cy, full);
        } else {
            minimise_icon(*g, line_pen, cx, cy);
        }
    }
    // The panels' buttons: each its sign and its word, centred as a pair, the sign thinner than the chips' glyphs, the word in
    // the buttons' bold; the game's green line under the word while its panel is open.
    for (const Panel panel : {Panel::kSound, Panel::kPicture}) {
        const RectF r = chip_rect(panel == Panel::kSound ? kSoundChip : kPictureChip, w);
        Pen line_pen(launcher::kMetalInk, std::max(1.5f, std::round(fpx(1.7f))));
        line_pen.SetLineJoin(LineJoinRound);
        auto word_font = font(Weight::kBold, fpx(14), g_korean);
        const RectF word = measure(panel_word(panel), *word_font);
        const float icon = panel == Panel::kSound ? fpx(17) : fpx(15), between = fpx(6);
        const float x0 = r.X + (r.Width - icon - between - word.Width) / 2;
        if (panel == Panel::kSound) speaker_icon(*g, line_pen, x0 + fpx(7), r.Y + r.Height / 2);
        else picture_icon(*g, line_pen, x0 + fpx(7), r.Y + r.Height / 2);
        say(*g, panel_word(panel), *word_font, launcher::kMetalInk, PointF(x0 + icon + between, r.Y + (r.Height - word.Height) / 2));
        if (open == panel) game_line(*g, r.X + fpx(8), r.X + r.Width - fpx(8), r.Y + r.Height - fpx(5), game::kLine);
    }
    // The name's zone: the tint deepens there as much as the frame behind needs for it.
    look.zones = {Look::Zone{name.X - fpx(6), name.Y - fpx(4), name.X + name.Width + fpx(6), name.Y + name.Height + fpx(4), kUnderPrimary}};
    look.feather = fpx(28);
    ++p.look_serial;
}

// ---- the question's look (its layout both threads', its picture the painter's)

// The question's choices and what the mouse may be on: a button, the thin X, beside the card.
constexpr int kKeep = 0, kQuit = 1, kClose = 2, kBeside = 3;

// The question's layout in the game's area: the card in the middle, its title and the line under it, its thin X, its
// two buttons.
struct AskLayout {
    RectF card, title, text, close, keep, quit;
    // The game's line under the title: from x0 to x1 at row y.
    float line_x0 = 0, line_x1 = 0, line_y = 0;
};
// The layout asked mid-song (`song`: with the line about the song's record) or in the menus (without it).
AskLayout ask_layout(bool song) {
    // Within the game's area whatever the scale (AskScale's cap, a guard).
    const AskScale cap(song);
    AskLayout l;
    const float w = static_cast<float>(area_w()), h = static_cast<float>(area_h());
    const float width = fpx(kCardWidth), height = fpx(card_height(song));
    l.card = RectF(std::floor((w - width) / 2), std::floor((h - height) / 2), static_cast<REAL>(px(kCardWidth)), static_cast<REAL>(px(card_height(song))));
    const float x = l.card.X, y = l.card.Y, cw = l.card.Width;
    // At 720 lines (overlay_scale.h's ask_rows): the title centred 36 from the top, 28 high; the game's line 10 under it
    // (300 wide, fading to its ends); mid-song, the line of words 12 under that, 20 high (in the menus none: an empty box
    // where it would start); the buttons, 210 by 48 side by side with 16 between, centred 34 under the line of words (in
    // the menus, 34 under the game's line); 40 under the buttons.
    const AskRows rows = ask_rows(song);
    l.title = RectF(x + fpx(56), y + fpx(kAskTitleTop), cw - fpx(112), fpx(kAskTitleTall));
    l.line_x0 = x + (cw - fpx(300)) / 2;
    l.line_x1 = l.line_x0 + fpx(300);
    l.line_y = y + fpx(kAskGameLine);
    l.text = RectF(x + fpx(28), y + fpx(rows.text_top), cw - fpx(56), fpx(rows.text_h));
    // The thin X's square at the card's right, 40 to press with the glyph in its middle, on the title's middle: the
    // two read as one row.
    l.close = RectF(x + cw - fpx(52), l.title.Y + l.title.Height / 2 - fpx(20), fpx(40), fpx(40));
    const float each = static_cast<float>(px(210)), tall = static_cast<float>(px(48)), gap = static_cast<float>(px(16));
    l.keep = RectF(std::floor(x + (cw - each * 2 - gap) / 2), std::floor(y + fpx(rows.buttons_top)), each, tall);
    l.quit = RectF(l.keep.X + each + gap, l.keep.Y, each, tall);
    return l;
}

// The question's words in the language of the PC.
const wchar_t* ask_title() { return g_korean ? L"게임을 끝낼까요?" : L"Quit the game?"; }
// What quitting loses mid-song, said only when it is asked mid-song (the menus have no song's record to lose).
const wchar_t* ask_text() { return g_korean ? L"곡 도중에 끝내면 기록이 남지 않아요." : L"Quitting mid-song loses the song's record."; }
const wchar_t* keep_label() { return g_korean ? L"계속하기" : L"Keep playing"; }
const wchar_t* quit_label() { return g_korean ? L"게임 끝내기" : L"Quit the game"; }

// The card's look for the keys' choice, what is under the pointer and what is held, in a window around the card: glass
// with the game's corners (6) and bevel, its title bold and centred with the game's green line under it, its line
// regular; its buttons the launcher's, as its dialogs draw them: Keep playing its main button (the lime, dark words),
// Quit the game its secondary (quiet metal, chalk words) that fills red under the pointer as its buttons that remove do
// (dark words then), each sunk while held, the keys' choice in its keyboard ring; the thin X a plain glyph, ash and white
// under the pointer, as the launcher's menu names. Mid-song (`song`) the line about the song's record under the title.
void card_look(Look& card_look_out, const AskLayout& l, int choice, int hover, int pressed, bool song) {
    const AskScale cap(song);
    // The card's window: the card with its shadow's room, within the game's area.
    const RECT win = window_around(static_cast<int>(l.card.X), static_cast<int>(l.card.Y), static_cast<int>(l.card.Width), static_cast<int>(l.card.Height));
    const int w = win.right - win.left, h = win.bottom - win.top;
    const float ox = static_cast<float>(win.left), oy = static_cast<float>(win.top);
    auto at = [&](RectF r) { return RectF(r.X - ox, r.Y - oy, r.Width, r.Height); };
    const float radius = fpx(6);
    const RectF card = at(l.card);
    Look& look = card_look_out;
    pane_shape(look, w, h, card, radius);
    look.tint = kTintCard;
    std::unique_ptr<Bitmap> surface;
    std::unique_ptr<Graphics> g(fresh_fore(look, surface));
    edge(*g, card, radius);
    bevel(*g, card, radius, 40, 90);
    // The game's green line under the title, fading out toward its ends.
    game_line(*g, l.line_x0 - ox, l.line_x1 - ox, l.line_y - oy, game::kLine);
    // The title, bold, and the quiet line under it, regular, both centred.
    auto title_font = font(Weight::kBold, fpx(19), g_korean);
    auto text_font = font(Weight::kRegular, fpx(15), g_korean);
    say_centred(*g, ask_title(), *title_font, tone::kPrimary, at(l.title));
    if (song) say_centred(*g, ask_text(), *text_font, tone::kSecondary, at(l.text));
    // The thin X: the launcher's ash (#AEB8C3), white under the pointer.
    const RectF close = at(l.close);
    Pen thin(hover == kClose ? Color(255, 255, 255, 255) : Color(255, 0xAE, 0xB8, 0xC3), fpx(1.5f));
    thin.SetStartCap(LineCapRound);
    thin.SetEndCap(LineCapRound);
    cross(*g, thin, close.X + close.Width / 2, close.Y + close.Height / 2, fpx(7));
    // The two buttons; under the pointer each lights (Quit the game red), held each is sunk; the keys' choice ringed.
    const bool keep_lit = hover == kKeep, quit_lit = hover == kQuit;
    const bool keep_in = keep_lit && pressed == kKeep, quit_in = quit_lit && pressed == kQuit;
    const RectF keep = at(l.keep), quit = at(l.quit);
    g->Flush(FlushIntentionSync);
    auto face_at = [&](const RectF& r, const Fill& fill, bool in) {
        launcher_face(*look.fore, static_cast<int>(r.X), static_cast<int>(r.Y), static_cast<int>(r.Width), static_cast<int>(r.Height), fill, in, scale());
    };
    face_at(keep, keep_in ? launcher::kMainPressed : keep_lit ? launcher::kMainHover : launcher::kMain, keep_in);
    face_at(quit, quit_in ? launcher::kRedPressed : quit_lit ? launcher::kRed : launcher::kMetal, quit_in);
    const RectF& ringed = choice == kQuit ? quit : keep;
    launcher_ring(*look.fore, static_cast<int>(ringed.X), static_cast<int>(ringed.Y), static_cast<int>(ringed.Width), static_cast<int>(ringed.Height), scale());
    auto label = font(Weight::kBold, fpx(16), g_korean);
    say_centred(*g, keep_label(), *label, launcher::kMainInk, keep);
    say_centred(*g, quit_label(), *label, quit_lit ? launcher::kRedInk : launcher::kMetalInk, quit);
    // The words' zone: the title and the line, as dark as the quiet line needs (the buttons are solid); the title alone
    // in the menus, as dark as its bold words need.
    const RectF title = at(l.title), text = at(l.text);
    look.zones = {Look::Zone{text.X - fpx(4), title.Y - fpx(4), text.X + text.Width + fpx(4), (song ? text.Y + text.Height : title.Y + title.Height) + fpx(4),
                             song ? kUnderSecondary : kUnderPrimary}};
    look.feather = fpx(20);
}

// Whether the question up now was asked mid-song (the UI thread's, set as it is asked, from keyboard play's hook: a song
// going on, its own pause screen too): its line about the song's record and its taller card. Its order carries it to
// the painter.
bool g_ask_song = false;

// What is under a point of the question's window: a button, the thin X, or kNone.
int ask_at(int x, int y) {
    const AskLayout l = ask_layout(g_ask_song);
    const auto fx = static_cast<REAL>(x), fy = static_cast<REAL>(y);
    if (l.keep.Contains(fx, fy)) return kKeep;
    if (l.quit.Contains(fx, fy)) return kQuit;
    if (l.close.Contains(fx, fy)) return kClose;
    return kNone;
}
bool in_card(int x, int y) { return ask_layout(g_ask_song).card.Contains(static_cast<REAL>(x), static_cast<REAL>(y)); }

// ---- the panels' looks (their layouts both threads', their pictures the painter's)

// A panel's scale while it is laid out or drawn: the overlay's, held so that it fits under the bar (sound_panel.h).
struct PanelScale {
    float before;
    PanelScale() : before(t_scale_cap) { t_scale_cap = sound_scale(area_w(), area_h(), scale(), bar_height()); }
    ~PanelScale() { t_scale_cap = before; }
    PanelScale(const PanelScale&) = delete;
    PanelScale& operator=(const PanelScale&) = delete;
};

// The panel's layout in the game's area now: docked to its right edge under the bar (the bar's own height, at the
// overlay's scale; the panel at its own), its chips by their words in the PC's language.
SoundLayout sound_layout_now() { return sound_layout(area_w(), area_h(), scale(), bar_height(), g_korean); }
PictureLayout picture_layout_now() { return picture_layout(area_w(), area_h(), scale(), bar_height()); }
// The glass of the panel that is open, in the game's area.
Box panel_box(Panel p) { return p == Panel::kPicture ? picture_layout_now().panel : sound_layout_now().panel; }

// The panels' words in the language of the PC.
const wchar_t* eq_title() { return g_korean ? L"이퀄라이저" : L"Equaliser"; }
const wchar_t* control_name(int c) {
    static const wchar_t* const en[] = {L"Master", L"Music", L"Effects", L"Low", L"Mid", L"High", L"Flat", L"Bass", L"Vocal", L"Treble", L"Custom"};
    static const wchar_t* const ko[] = {L"마스터", L"음악", L"효과음", L"저음", L"중음", L"고음", L"기본", L"베이스", L"보컬", L"트레블", L"커스텀"};
    return c >= 0 && c < kSoundControls ? (g_korean ? ko[c] : en[c]) : L"";
}
// A band's corner under its name, quieter.
const wchar_t* band_hz(int c) { return c == kLow ? L"120 Hz" : c == kMid ? L"1 kHz" : L"6 kHz"; }

// A control's value in the levels: the volumes in percent, the bands in dB (the preset's bands while not custom).
int control_value(const audio::Levels& l, int c) {
    const audio::EqBands b = l.bands();
    switch (c) {
    case kMaster: return l.master;
    case kMusic: return l.music;
    case kEffects: return l.effects;
    case kLow: return b.low;
    case kMid: return b.mid;
    case kHigh: return b.high;
    default: return 0;
    }
}

// What a panel's picture is made with: the glass with the game's corners and bevel as the question's card, the words' faces,
// and the pieces both panels have. `box`: the panel's glass in the game's area.
class PanelDraw {
public:
    PanelDraw(Paint& p, const Box& box) : look_(p.look) {
        const RECT win = window_around(static_cast<int>(box.x), static_cast<int>(box.y), static_cast<int>(box.w), static_cast<int>(box.h));
        p.x = win.left;
        p.y = win.top;
        ox_ = static_cast<float>(win.left);
        oy_ = static_cast<float>(win.top);
        const float radius = fpx(6);
        glass_ = at(box);
        pane_shape(look_, win.right - win.left, win.bottom - win.top, glass_, radius);
        look_.tint = kTintCard;
        g_.reset(fresh_fore(look_, surface_));
        edge(*g_, glass_, radius);
        bevel(*g_, glass_, radius, 40, 90);
        title_font = font(Weight::kBold, fpx(17), g_korean);
        label_font = font(Weight::kRegular, fpx(14), g_korean);
        // The quiet grey words, the bands' frequencies and the values, in SemiBold and never under 10 pixels (sound_panel.h's
        // sound_grey_px): regular strokes at 11 thin out and show darker than their grey over a light frame.
        small_font = font(Weight::kSemiBold, sound_grey_px(kBandHzSize, scale()), g_korean);
        value_font = font(Weight::kSemiBold, sound_grey_px(kValueSize, scale()), false);
        chip_font = font(Weight::kBold, fpx(13), g_korean);
    }

    // A place of the game's area in the panel's window.
    RectF at(const Box& b) const { return RectF(b.x - ox_, b.y - oy_, b.w, b.h); }
    // A row's words in the middle of its height, at its left or right.
    void left(const wchar_t* text, const Font& f, const Color& c, const RectF& box) {
        const RectF m = measure(text, f);
        say(*g_, text, f, c, PointF(box.X, box.Y + (box.Height - m.Height) / 2));
    }
    void right(const wchar_t* text, const Font& f, const Color& c, const RectF& box) {
        const RectF m = measure(text, f);
        say(*g_, text, f, c, PointF(box.X + box.Width - m.Width, box.Y + (box.Height - m.Height) / 2));
    }
    // A title and the game's green line under it, from `x0` to `x1`.
    void title(const wchar_t* text, const Box& box, float x0, float x1, float line_y) {
        left(text, *title_font, tone::kPrimary, at(box));
        game_line(*g_, x0 - ox_, x1 - ox_, line_y - oy_, game::kLine);
    }
    // A label of two lines, the second quieter, as one block in its row's middle.
    void two_lines(const wchar_t* name, const wchar_t* under, const Box& box) {
        const RectF label = at(box), a = measure(name, *label_font), b = measure(under, *small_font);
        const float top = label.Y + (label.Height - a.Height - b.Height) / 2;
        say(*g_, name, *label_font, tone::kPrimary, PointF(label.X, top));
        say(*g_, under, *small_font, tone::kSecondary, PointF(label.X, top + a.Height));
    }
    // A slider: a dark groove with the game's green from `from` (its start, or its middle) to its thumb, its middle marked
    // when it has one, the thumb the launcher's metal (lighter under the pointer, ringed in lime while held), its value at
    // the right. Its places in the game's area.
    void slider(const Box& track_box, float from, float thumb, bool middle, bool lit, bool held, const wchar_t* value, const Box& value_box) {
        const RectF track = at(track_box);
        const float line = std::max(1.0f, fpx(1)), thumb_x = thumb - ox_, from_x = from - ox_;
        // The groove: dark, a line of light along its foot, its ends round.
        GraphicsPath groove;
        rounded(groove, track, track.Height / 2);
        SolidBrush deep(Color(170, 0, 0, 0));
        g_->FillPath(&deep, &groove);
        Pen lip(Color(40, 255, 255, 255), line);
        g_->DrawLine(&lip, track.X + track.Height / 2, track.Y + track.Height + line / 2, track.X + track.Width - track.Height / 2, track.Y + track.Height + line / 2);
        const float x0 = std::min(from_x, thumb_x), x1 = std::max(from_x, thumb_x);
        if (x1 - x0 >= 1) {
            SolidBrush green(game::kLine);
            g_->FillRectangle(&green, x0, track.Y, x1 - x0, track.Height);
        }
        if (middle) {
            // The middle's mark: a short line across the groove.
            Pen mark(Color(150, 255, 255, 255), line);
            const float mx = crisp(from_x, line);
            g_->DrawLine(&mark, mx, track.Y - fpx(4), mx, track.Y + track.Height + fpx(4));
        }
        const float d = fpx(kThumb), cy = track.Y + track.Height / 2;
        const RectF knob(thumb_x - d / 2, cy - d / 2, d, d);
        LinearGradientBrush metal(PointF(0, knob.Y), PointF(0, knob.Y + knob.Height), lit ? Color(255, 0xF2, 0xF5, 0xF8) : Color(255, 0xDC, 0xE1, 0xE6),
                                  lit ? Color(255, 0xA9, 0xB3, 0xBD) : Color(255, 0x96, 0xA0, 0xAA));
        g_->FillEllipse(&metal, knob);
        Pen rim(Color(200, 0x10, 0x14, 0x18), line);
        g_->DrawEllipse(&rim, knob);
        if (held) {
            Pen ring(tone::kLime, std::max(1.5f, fpx(2)));
            g_->DrawEllipse(&ring, RectF(knob.X - fpx(3), knob.Y - fpx(3), knob.Width + fpx(6), knob.Height + fpx(6)));
        }
        right(value, *value_font, held ? tone::kPrimary : tone::kSecondary, at(value_box));
    }
    // A chip of the game's: the chosen one ringed in its green and its word lit, the one under the pointer a lighter plate,
    // one with nothing to do (`idle`) its word grey.
    void chip(const Box& box, const wchar_t* word, bool chosen, bool lit, bool idle = false) {
        const RectF r = at(box);
        GraphicsPath chip;
        rounded(chip, r, fpx(5));
        SolidBrush plate(lit && !idle ? Color(235, 0x41, 0x4B, 0x57) : Color(225, 0x2A, 0x31, 0x39));
        g_->FillPath(&plate, &chip);
        Pen border(chosen ? game::kLine : Color(90, 255, 255, 255), chosen ? std::max(1.5f, fpx(2)) : std::max(1.0f, fpx(1)));
        g_->DrawPath(&border, &chip);
        const RectF m = measure(word, *chip_font);
        say(*g_, word, *chip_font, chosen ? tone::kLime : idle ? tone::kSecondary : tone::kPrimary, PointF(r.X + (r.Width - m.Width) / 2, r.Y + (r.Height - m.Height) / 2));
    }
    // The keys' choice, in the launcher's keyboard ring (its colour, width and distance, overlay_glass.cpp's launcher_ring),
    // round as what it stands around: a chip, or a slider's whole row with a little room at its sides.
    void ring(const Box& box, bool row) {
        RectF r = at(box);
        const float gap = std::max(2.0f, std::round(fpx(3))), width = std::max(2.0f, std::round(fpx(2)));
        if (row) r.Inflate(fpx(6), -fpx(2));
        else r.Inflate(gap - 0.5f, gap - 0.5f);
        GraphicsPath way;
        rounded(way, r, fpx(5) + (row ? 0 : gap));
        // The keyboard's cyan.
        Pen pen(Color(255, 0x6F, 0xD6, 0xFF), width);
        g_->DrawPath(&pen, &way);
    }
    // The words' zones: the whole inside, as dark as the quiet grey words need (sound_panel.h's kPanelGreyUnder: their
    // strokes at 10 to 13 pixels keep 4.5 to 1 over any frame under it).
    void done(Paint& p) {
        look_.zones = {Look::Zone{glass_.X + fpx(8), glass_.Y + fpx(8), glass_.X + glass_.Width - fpx(8), glass_.Y + glass_.Height - fpx(8), kPanelGreyUnder}};
        look_.feather = fpx(16);
        ++p.look_serial;
    }

    std::unique_ptr<Font> title_font, label_font, small_font, value_font, chip_font;

private:
    Look& look_;
    std::unique_ptr<Bitmap> surface_;
    std::unique_ptr<Graphics> g_;
    RectF glass_;
    float ox_ = 0, oy_ = 0;
};

// The sound panel's look for the levels, the control under the pointer, the one held and the keys' choice.
void sound_look(Paint& p, const audio::Levels& levels, int hover, int held, int keyed) {
    const PanelScale cap;
    const SoundLayout l = sound_layout_now();
    PanelDraw d(p, l.panel);
    d.title(panel_word(Panel::kSound), l.title, l.title.x, l.title.right(), l.title_line);
    d.title(eq_title(), l.eq_title, l.eq_title.x, l.eq_title.right(), l.eq_line);
    for (int c = kMaster; c <= kHigh; ++c) {
        if (is_band(c)) d.two_lines(control_name(c), band_hz(c), l.label[c]);
        else d.left(control_name(c), *d.label_font, tone::kPrimary, d.at(l.label[c]));
        // The value: percent for the volumes, dB with its sign for a band, whose green goes from its middle, its 0 dB.
        const int v = control_value(levels, c);
        wchar_t text[16];
        if (is_band(c)) std::swprintf(text, 16, v > 0 ? L"+%d dB" : L"%d dB", v);
        else std::swprintf(text, 16, L"%d %%", v);
        d.slider(l.track[c], is_band(c) ? slider_x(l, c, 0) : l.track[c].x, slider_x(l, c, v), is_band(c), c == hover || c == held, c == held, text, l.value[c]);
    }
    for (int i = 0; i < kPresets; ++i) d.chip(l.chip[i], control_name(kChipFlat + i), static_cast<int>(levels.eq) == i, kChipFlat + i == hover);
    if (keyed >= kChipFlat) d.ring(l.chip[keyed - kChipFlat], false);
    else if (keyed != kNoControl) d.ring(l.row[keyed], true);
    d.done(p);
}

// The picture panel's words.
const wchar_t* picture_name(int c) {
    static const wchar_t* const en[] = {L"Off", L"On", L"Reset colour", L"Brightness", L"Contrast", L"Saturation", L"Gamma"};
    static const wchar_t* const ko[] = {L"끄기", L"켜기", L"원래 색으로", L"밝기", L"대비", L"채도", L"감마"};
    return c >= 0 && c < kPictureControls ? (g_korean ? ko[c] : en[c]) : L"";
}
const wchar_t* hd_word() { return g_korean ? L"고해상도 텍스처" : L"HD textures"; }
const wchar_t* colour_word() { return g_korean ? L"색감" : L"Colour"; }
// Why the game's own show although they are on, in the few words there is room for under their name.
const wchar_t* says_words(PictureSays s) {
    switch (s) {
    case PictureSays::kMemory: return g_korean ? L"그래픽 메모리가 부족해요" : L"Not enough graphics memory";
    case PictureSays::kSoftware: return g_korean ? L"그래픽 카드가 없어요" : L"No graphics card for them";
    case PictureSays::kCannot: return g_korean ? L"만들어 둔 것만 나와요" : L"Only those made before";
    case PictureSays::kFilmSlow: return g_korean ? L"곡 영상은 원본 그대로" : L"A song's video stays as it is";
    default: return L"";
    }
}

// The picture panel's look: the HD textures with their two chips, the colour's Reset beside its title (its word grey while
// there is nothing to take back), and the four sliders, their green from the middle, the game's own.
void picture_look(Paint& p, const PictureSet& levels, int hover, int held, int keyed) {
    const PanelScale cap;
    const PictureLayout l = picture_layout_now();
    PanelDraw d(p, l.panel);
    const float x0 = l.title.x, x1 = l.title.right();
    d.title(panel_word(Panel::kPicture), l.title, x0, x1, l.title_line);
    // Why the game's own show, where there is room for it: in the smallest windows its least size would reach into the chips.
    const wchar_t* const says = levels.hd ? says_words(levels.says) : L"";
    if (*says && sound_grey_px(kBandHzSize, scale()) <= fpx(14) && measure(says, *d.small_font).Width <= l.hd_label.w) d.two_lines(hd_word(), says, l.hd_label);
    else d.left(hd_word(), *d.label_font, tone::kPrimary, d.at(l.hd_label));
    for (int i = 0; i < 2; ++i) d.chip(l.hd_chip[i], picture_name(kHdOff + i), levels.hd == (i == 1), kHdOff + i == hover);
    d.title(colour_word(), l.colour_title, x0, x1, l.colour_line);
    d.chip(l.reset, picture_name(kColourReset), false, kColourReset == hover, levels.colour.own());
    for (int i = 0; i < 4; ++i) {
        const int c = kBrightness + i, v = colour_part(levels.colour, c);
        d.left(picture_name(c), *d.label_font, tone::kPrimary, d.at(l.label[i]));
        wchar_t text[16];
        std::swprintf(text, 16, v > 0 ? L"+%d" : L"%d", v);
        const auto place = [&](int value) { return track_x(l.track[i], picture::kColourLeast, picture::kColourMost, value); };
        d.slider(l.track[i], place(0), place(v), true, c == hover || c == held, c == held, text, l.value[i]);
    }
    if (keyed == kHdOff || keyed == kHdOn) d.ring(l.hd_chip[keyed - kHdOff], false);
    else if (keyed == kColourReset) d.ring(l.reset, false);
    else if (keyed != kNoControl) d.ring(l.row[keyed - kBrightness], true);
    d.done(p);
}

// ---- the notice's look (the painter's)

// The notice's look for "title\ndetail": a glass card with the red LIVE tag on its left while live (once ended, the
// title says so alone: no tag), the title over where to watch; its window's place goes to the paint, centred at the top
// of the game's area (in a song 16 under its top, in the menus under their header), clear of the frame counter where it
// stands at the top (`corner`, Settings::ShowFps's order) and, in a song, of the Q and MAX of the song's pause screen and
// the pause button's column.
void notice_look(Paint& p, const std::string& text, bool live, int corner, int free_right) {
    const std::wstring all = wide(text);
    const std::size_t cut = all.find(L'\n');
    std::wstring title = all.substr(0, cut), detail = cut == std::wstring::npos ? L"" : all.substr(cut + 1);
    auto title_font = font(Weight::kBold, fpx(16), g_korean);
    // Where to watch, in the quiet grey: in SemiBold, as the overlay's values and the frame counter's small words, whose
    // strokes at 13 keep their colour where regular ones thin out (regular, the line came to 4.4 to 1 over the result's
    // light frame in the menus and 4.1 in a small window, measured by its strokes; semibold keeps 4.5 and more).
    auto detail_font = font(Weight::kSemiBold, fpx(13), g_korean);
    auto badge_font = font(Weight::kBold, fpx(11), g_korean);
    const std::wstring badge = L"LIVE";
    // The room inside the card: to the tag, between it and the words, after the words; the tag's own, the game's tag
    // (as its MY RANK), whose slanted right end takes a little more room. No tag once ended: the words start at the pad.
    const float pad = fpx(16), gap = live ? fpx(12) : 0.0f, after = fpx(20), badge_h = fpx(22), badge_pad = fpx(9);
    const float slant = badge_h * 0.36f;
    const float badge_w = live ? measure(badge, *badge_font).Width + badge_pad * 2 + fpx(0.66f) * 4 + slant : 0.0f;
    // The words' room: within 560 at 720 lines, and within the game's area however small its window; a long server name
    // wraps there, into even lines. A counter at the top (at the top left of a song; under the menus' header at the right,
    // where it stands at the top right of a song and where the player cannot tell a song from the menus whatever its
    // corner) keeps its place: the card, centred, stays clear of it. Its room across: the area's width, or up to the sound
    // panel's left edge while that is open (free_right).
    const bool song = song_now();
    const int aw = free_right > 0 ? std::min(free_right, area_w()) : area_w();
    float beside = pad + badge_w + gap + after + 2 * px(kRoomSide);
    // A counter that waits in the menus (the menus leave it no place: overlay_scale.h) is nowhere to keep clear of.
    const bool counter_waits = menus_now() && !counter_has_menus_place(area_w(), area_h(), dpi_scale());
    if (!counter_waits && (corner == 1 || corner == 2 || (corner != 0 && !song))) {
        // The counter's size and place as it is drawn, at its own scale; the notice's own lengths at the overlay's.
        FpsMetrics m{};
        POINT at{};
        {
            const CounterScale own;
            m = fps_metrics();
            at = fps_place(corner, static_cast<int>(m.w), static_cast<int>(m.h));
        }
        // How far in from its side the counter reaches, on both sides, with a gap: from the left at the top left of a
        // song, from the right under the header.
        const bool on_left = song && corner == 1;
        const float reach = on_left ? static_cast<float>(at.x) + m.w : static_cast<float>(aw - at.x);
        beside = std::max(beside, pad + badge_w + gap + after + 2.0f * (reach + fpx(8)));
    }
    // In a song, the Q and MAX its pause screen shows at the top right and the pause button's column at the left, each
    // from the area's own edge at the game's own scale (overlay_scale.h's notice_song_most): the card, centred in its
    // room, clear of both. While the sound panel narrows that room, the Q and MAX stay where the area's edge has them, so
    // the words keep the room the panel leaves (taken from the panel's edge, they had their least, 160).
    if (song) beside = std::max(beside, pad + badge_w + gap + after + (static_cast<float>(aw) - notice_song_most(aw, area_w(), area_h(), fpx(8))));
    const float room = std::max(fpx(160), std::min(fpx(560) - pad - badge_w - gap - after, static_cast<float>(aw) - beside));
    std::vector<std::wstring> title_lines = wrap_even(title, *title_font, room);
    std::vector<std::wstring> detail_lines = detail.empty() ? std::vector<std::wstring>{} : wrap_even(detail, *detail_font, room);
    float text_w = 0;
    for (const auto& line : title_lines) text_w = std::max(text_w, measure(line, *title_font).Width);
    for (const auto& line : detail_lines) text_w = std::max(text_w, measure(line, *detail_font).Width);
    const float title_line = measure(L"Ag", *title_font).Height, detail_line = measure(L"Ag", *detail_font).Height;
    const float line_gap = fpx(2);
    const float text_h = title_line * static_cast<float>(title_lines.size()) + (detail_lines.empty() ? 0 : line_gap + detail_line * static_cast<float>(detail_lines.size()));
    // The glass: about 64 high for a title and a line under it, a little more for wrapped lines.
    const float glass_w = std::ceil(pad + badge_w + gap + text_w + after);
    const float glass_h = std::ceil(std::max(fpx(64), text_h + fpx(24)));
    // Its place: centred at the top of the game's area: in a song 16 down, under the bar while that is down; in the menus
    // under their header (overlay_scale.h's notice_top), lying on none of its buttons, the bar never reaching it.
    const int gx = (aw - static_cast<int>(glass_w)) / 2, gy = notice_top(area_w(), area_h(), px(16), px(8), top_room(), bar_whole(), song);
    const RECT win = window_around(gx, gy, static_cast<int>(glass_w), static_cast<int>(glass_h));
    p.x = win.left;
    p.y = win.top;
    Look& look = p.look;
    const int w = win.right - win.left, h = win.bottom - win.top;
    const RectF glass(static_cast<REAL>(gx - win.left), static_cast<REAL>(gy - win.top), glass_w, glass_h);
    const float radius = fpx(6);
    pane_shape(look, w, h, glass, radius);
    look.tint = kTintPiece;
    std::unique_ptr<Bitmap> surface;
    std::unique_ptr<Graphics> g(fresh_fore(look, surface));
    // The tag in the middle of the glass's height while live: the game's tag, nearly square on its left, its right end
    // slanted down to the left, Windows' close red, white bold words at 5:1 and more.
    const RectF tag(glass.X + pad, glass.Y + (glass_h - badge_h) / 2, badge_w, badge_h);
    GraphicsPath tag_path;
    {
        const float corner_r = fpx(2);
        tag_path.AddLine(tag.X + corner_r, tag.Y, tag.X + tag.Width, tag.Y);
        tag_path.AddLine(tag.X + tag.Width, tag.Y, tag.X + tag.Width - slant, tag.Y + tag.Height);
        tag_path.AddLine(tag.X + tag.Width - slant, tag.Y + tag.Height, tag.X + corner_r, tag.Y + tag.Height);
        tag_path.AddArc(tag.X, tag.Y + tag.Height - corner_r * 2, corner_r * 2, corner_r * 2, 90, 90);
        tag_path.AddArc(tag.X, tag.Y, corner_r * 2, corner_r * 2, 180, 90);
        tag_path.CloseFigure();
    }
    edge(*g, glass, radius);
    bevel(*g, glass, radius, 40, 90);
    // The game's green line along its foot while live, fading out toward both ends; none once the broadcast ended.
    if (live) game_line(*g, glass.X + radius, glass.X + glass.Width - radius, glass.Y + glass.Height - std::max(1.0f, fpx(1)), game::kLine);
    if (live) {
        LinearGradientBrush fill(PointF(0, tag.Y - 1), PointF(0, tag.Y + tag.Height + 1), game::kRedTop, game::kRedFoot);
        g->FillPath(&fill, &tag_path);
    }
    // Its word, spaced a little as a badge's is, white and bold, in the part left of its slant.
    if (live) {
        const float spacing = fpx(0.66f);
        const RectF word = measure(badge, *badge_font);
        float x = tag.X + (tag.Width - slant - word.Width - spacing * static_cast<float>(badge.size() - 1)) / 2;
        const float y = tag.Y + (tag.Height - word.Height) / 2;
        for (wchar_t ch : badge) {
            const std::wstring one(1, ch);
            say(*g, one, *badge_font, Color(255, 255, 255, 255), PointF(x, y));
            x += measure(one, *badge_font).Width + spacing;
        }
    }
    // The title, and where to watch under it, in the middle of the glass's height.
    const float tx = tag.X + badge_w + gap, ty = glass.Y + (glass_h - text_h) / 2;
    float y = ty;
    for (const auto& line : title_lines) {
        say(*g, line, *title_font, tone::kPrimary, PointF(tx, y));
        y += title_line;
    }
    y += line_gap;
    for (const auto& line : detail_lines) {
        say(*g, line, *detail_font, tone::kSecondary, PointF(tx, y));
        y += detail_line;
    }
    // The words' zone, as dark as the quiet line needs.
    look.zones = {Look::Zone{tx - fpx(4), ty - fpx(2), tx + text_w + fpx(4), ty + text_h + fpx(2), detail_lines.empty() ? kUnderPrimary : kUnderSecondary}};
    look.feather = fpx(14);
    ++p.look_serial;
}

// ---- the handle's look (the painter's)

// A picture worked out a pixel at a time: each pixel's colour and opacity as floats, premultiplied, so that parts laid
// over one another keep their own colours where they meet (the green line is the same green on the glass as beside it).
struct Layers {
    int w, h;
    std::vector<float> r, g, b, a;
    Layers(int width, int height)
        : w(width), h(height), r(static_cast<std::size_t>(width) * static_cast<std::size_t>(height), 0.0f), g(r), b(r), a(r) {}
    // A part laid over what is there: `mask` its share of each pixel, in the colour (0 to 255 each) at `strength`.
    void lay(const std::vector<float>& mask, float red, float green, float blue, float strength) {
        for (std::size_t i = 0; i < mask.size(); ++i) {
            const float part = std::clamp(mask[i] * strength, 0.0f, 1.0f);
            // Nothing of it on this pixel.
            if (part <= 0.0f) continue;
            // The part over what was there, as one sheet of colour over another.
            r[i] = red * part + r[i] * (1.0f - part);
            g[i] = green * part + g[i] * (1.0f - part);
            b[i] = blue * part + b[i] * (1.0f - part);
            a[i] = part + a[i] * (1.0f - part);
        }
    }
    void lay(const std::vector<float>& mask, const Color& colour, float strength) {
        lay(mask, static_cast<float>(colour.GetR()), static_cast<float>(colour.GetG()), static_cast<float>(colour.GetB()), strength);
    }
    // The whole of it into a window's picture, as bytes: premultiplied, as the window takes them.
    void into(Canvas& c) const {
        auto* px = static_cast<std::uint32_t*>(c.bits);
        const auto byte = [](float v) { return static_cast<std::uint32_t>(std::lround(std::clamp(v, 0.0f, 255.0f))); };
        for (std::size_t i = 0; i < a.size(); ++i) px[i] = byte(a[i] * 255.0f) << 24 | byte(r[i]) << 16 | byte(g[i]) << 8 | byte(b[i]);
    }
};

// A convex outline's sides each moved in by `by` (its corners in order): each new corner where two moved sides meet.
std::vector<PointF> moved_in(const std::vector<PointF>& p, float by) {
    if (by <= 0.0f) return p;
    const std::size_t n = p.size();
    // Which way the outline turns (the sign of its area): that says which side of a side is the inside.
    float area = 0.0f;
    for (std::size_t i = 0; i < n; ++i) area += p[i].X * p[(i + 1) % n].Y - p[(i + 1) % n].X * p[i].Y;
    const float turn = area > 0.0f ? 1.0f : -1.0f;
    // Each side as a point on it, moved in, and its direction.
    struct Side {
        float x, y, dx, dy;
    };
    std::vector<Side> sides;
    for (std::size_t i = 0; i < n; ++i) {
        const PointF from = p[i], to = p[(i + 1) % n];
        float dx = to.X - from.X, dy = to.Y - from.Y;
        const float length = std::sqrt(dx * dx + dy * dy);
        dx /= length;
        dy /= length;
        // Moved along its normal toward the inside.
        sides.push_back(Side{from.X - dy * turn * by, from.Y + dx * turn * by, dx, dy});
    }
    std::vector<PointF> out;
    for (std::size_t i = 0; i < n; ++i) {
        // The corner between the side before and this one: where their lines cross.
        const Side& before = sides[(i + n - 1) % n];
        const Side& here = sides[i];
        const float cross = before.dx * here.dy - before.dy * here.dx;
        // Two sides in one line have no crossing: the moved point itself.
        if (std::fabs(cross) < 1e-6f) {
            out.push_back(PointF(here.x, here.y));
            continue;
        }
        const float along = ((here.x - before.x) * here.dy - (here.y - before.y) * here.dx) / cross;
        out.push_back(PointF(before.x + before.dx * along, before.y + before.dy * along));
    }
    return out;
}

// A convex outline with its corners rounded by `radius`, the whole of it shrunk by `shrunk` on every side, as each
// pixel's share of it: the outline's sides moved in by the larger of the two, and a round pen as wide as what is left
// of the radius drawn around that.
std::vector<float> rounded_outline(int w, int h, const std::vector<PointF>& p, float radius, float shrunk) {
    const float in = std::max(radius, shrunk), round = in - shrunk;
    const std::vector<PointF> core = moved_in(p, in);
    return coverage(w, h, [&](Graphics& g) {
        SolidBrush white(Color(255, 255, 255, 255));
        g.FillPolygon(&white, core.data(), static_cast<INT>(core.size()));
        // No radius left: its corners are sharp.
        if (round <= 0.01f) return;
        Pen pen(Color(255, 255, 255, 255), round * 2);
        pen.SetLineJoin(LineJoinRound);
        g.DrawPolygon(&pen, core.data(), static_cast<INT>(core.size()));
    });
}

// The handle, as picked from thirty drawn over the game's frames at its real sizes: the game's green line along its top
// edge at the centre (the rail: the bar's own foot line, a short piece of it in sight), fading out toward its ends, and
// a small tab of charcoal glass hanging from it, its sides leaning in as the game's own tabs' do and the line going on
// around it as its outline; in the tab a white chevron pointing down, which says that a bar comes down from here. With
// the pointer on it (`lit`) the line, the outline and the chevron are the lime, the rail longer and the tab deeper, its
// chevron lower, as if pulled. As large as the game's header leaves room for at its top centre, at the game's own
// scale: it covers none of the game's words or buttons on any of its screens. No glass is read for it: its charcoal
// lies straight on the game. Its picture is the handle's window at rest, its place in the game's area in x and y; `lip`
// the rows of its rail and the shade under it, which the bar's foot takes the place of as the bar comes down.
std::shared_ptr<Canvas> handle_picture(int& x, int& y, int& lip, bool lit) {
    const float k = handle_scale();
    const float rail_w = hpx(lit ? kRailWideLit : kRailWide), top_w = hpx(kTabTop), tall = hpx(lit ? kTabTallLit : kTabTall);
    // The window: the rail's width (the widest part) and the tab's height, with room for their smooth edges; as even or
    // odd across as the game's area, so that the tab's middle is the area's middle exactly.
    const int w = static_cast<int>(std::ceil(std::max(rail_w, top_w) / 2 + kHandleRoom)) * 2 + area_w() % 2;
    const int h = static_cast<int>(std::ceil(tall + kHandleRoom));
    x = (area_w() - w) / 2;
    y = 0;
    // The lines' widths in whole pixels, so that they stay crisp: the rail, the shade under it (overlay_scale.h's
    // rows, which a check holds within the header's rows above its buttons), the tab's outline.
    const float rail_h = static_cast<float>(rail_rows(k)), shade_h = static_cast<float>(shade_rows(k));
    const float edge = std::max(1.0f, std::round(hpx(kTabEdge)));
    lip = static_cast<int>(rail_h + shade_h);
    auto c = std::make_shared<Canvas>(w, h);
    if (!c->bits) return c;
    const float cx = static_cast<float>(area_w()) / 2 - static_cast<float>(x);
    Layers picture(w, h);
    // The tab's outline: from well above the window (so that it meets the game's edge square) down its leaning sides to
    // its foot.
    const float above = 20 * k;
    const auto half = [&](float depth) { return top_w / 2 - depth * kTabLean; };
    const std::vector<PointF> tab = {PointF(cx - half(-above), -above), PointF(cx + half(-above), -above), PointF(cx + half(tall), tall),
                                     PointF(cx - half(tall), tall)};
    const float radius = hpx(kTabRound);
    const std::vector<float> glass = rounded_outline(w, h, tab, radius, 0);
    // The glass: the overlay's charcoal, then a little light at its top that is gone by its foot.
    picture.lay(glass, static_cast<float>(kTintR), static_cast<float>(kTintG), static_cast<float>(kTintB), kTabGlass);
    {
        std::vector<float> sheen = glass;
        for (int row = 0; row < h; ++row) {
            const float light = std::max(0.0f, 1.0f - static_cast<float>(row) / std::max(1.0f, tall));
            for (int col = 0; col < w; ++col) sheen[static_cast<std::size_t>(row) * static_cast<std::size_t>(w) + static_cast<std::size_t>(col)] *= light;
        }
        picture.lay(sheen, 255, 255, 255, kTabSheen);
    }
    // The line's colour and strength: the game's green at rest, its lime, whole, with the pointer on it.
    const Color& line = lit ? tone::kLime : game::kLine;
    const float line_alpha = lit ? 1.0f : kHandleLine;
    // The outline: what the glass has that the same shape shrunk by the outline's width has not.
    {
        const std::vector<float> inside = rounded_outline(w, h, tab, radius, edge);
        std::vector<float> outline(glass.size());
        for (std::size_t i = 0; i < outline.size(); ++i) outline[i] = std::max(0.0f, glass[i] - inside[i]);
        picture.lay(outline, line, line_alpha);
    }
    // The rail along the game's top edge, either side of the tab (it stops just inside the tab's top corners, where the
    // outline takes over), whole in its middle and fading out toward both ends; a line of shade under it, which keeps
    // it seen on a white picture.
    {
        std::vector<float> rail(glass.size(), 0.0f), shade(glass.size(), 0.0f);
        const float gap = top_w - hpx(1.6f);
        for (int row = 0; row < h && static_cast<float>(row) < rail_h + shade_h; ++row) {
            for (int col = 0; col < w; ++col) {
                // The pixel's middle, from the rail's left end.
                const float at = static_cast<float>(col) + 0.5f - (cx - rail_w / 2);
                if (at < 0.0f || at > rail_w || std::fabs(at - rail_w / 2) < gap / 2) continue;
                const float along = at / rail_w;
                const float whole = std::min({1.0f, along / kRailFade, (1.0f - along) / kRailFade});
                (static_cast<float>(row) < rail_h ? rail : shade)[static_cast<std::size_t>(row) * static_cast<std::size_t>(w) + static_cast<std::size_t>(col)] = whole;
            }
        }
        picture.lay(shade, 0, 0, 0, kRailShadeAlpha);
        picture.lay(rail, line, line_alpha);
    }
    // The chevron: two strokes meeting at its point, round at their ends and where they meet.
    {
        const float wide = hpx(kChevWide), deep = hpx(kChevDeep), top = hpx(lit ? kChevTopLit : kChevTop);
        const std::vector<float> chevron = coverage(w, h, [&](Graphics& g) {
            Pen pen(Color(255, 255, 255, 255), std::max(1.0f, hpx(kChevStroke)));
            pen.SetLineJoin(LineJoinRound);
            pen.SetStartCap(LineCapRound);
            pen.SetEndCap(LineCapRound);
            const PointF arms[] = {PointF(cx - wide / 2, top), PointF(cx, top + deep), PointF(cx + wide / 2, top)};
            g.DrawLines(&pen, arms, 3);
        });
        picture.lay(chevron, lit ? tone::kLime : tone::kPrimary, lit ? 1.0f : kChevAlpha);
    }
    picture.into(*c);
    return c;
}

// ---- the painter: its orders and what it hands back

// The pieces, in the order the painter takes their orders: the question first (the game waits for it to be held).
enum Piece { kQuestionPiece, kBarPiece, kNoticePiece, kCounterPiece, kHandlePiece, kPanelPiece, kPieces };

// What one piece is to show, as the UI thread asks for it: the view it is drawn for, the frame's last read, and each
// piece's own state (the rest left as it is).
struct Order {
    bool wanted = false;
    View view;
    std::shared_ptr<const std::vector<glass::Shot>> shots;
    // The bar's chip under the pointer and the one held; the question's choice, what is under its pointer and held, and
    // whether it was asked mid-song (its line about the song's record).
    int hover = kNone, pressed = kNone, choice = kKeep;
    bool song = false;
    // The panel that is open (its button on the bar sunk); what it shows, the control under the pointer, the one held, and
    // the keys' choice on it or on the bar.
    Panel panel = Panel::kNone;
    audio::Levels levels;
    PictureSet picture;
    int panel_hover = kNoControl, panel_held = kNoControl, keyed = kNone;
    // The notice's room across: the area's right edge, or the open panel's left edge less a gap.
    int free_right = 0;
    // The notice's words and whether it is live; the counter's corner and its numbers, and whether its figure is lit (the
    // looks' CounterLight); whether the handle is lit.
    std::string text;
    bool live = false, lit = false, figure_lit = false;
    int corner = 0, fps = -1;
    float ms = 0;
    // The notice's picture where it lies under the question's dim (null: none up), and its place in the game's area.
    std::shared_ptr<Canvas> under;
    int under_x = 0, under_y = 0;
    // The look as text, which the picture handed back carries: the UI thread knows which look it got.
    std::string key;
};

// A picture made: what it shows (its order's key), its window's place in the game's area, whether the frame was behind
// it, and its number.
struct Painted {
    bool ready = false;
    std::shared_ptr<Canvas> picture;
    int x = 0, y = 0;
    bool glass = false;
    unsigned made = 0;
    std::string key;
    // The rows at the picture's top that its motion counts by: the bar's own height above its shadow, the handle's
    // rail (0 for the others).
    int rows = 0;
    // The room the bar took at the game's top in the view its place was worked out for: a piece that moves under the
    // bar is shown lower or higher by what the bar shows more or less than that.
    int room = 0;
};

// The orders waiting and the pictures made, one of each a piece (a newer order takes an older one's place), under the
// lock; the painter waits on `g_paint_wake`; the question's pictures let go of when it closes.
std::mutex g_paint_lock;
std::condition_variable g_paint_wake;
Order g_orders[kPieces];
Painted g_painted[kPieces];
bool g_drop_question = false;
// The window the painter tells of a picture made (the overlay's clock), and the message it posts.
HWND g_clock = nullptr;
constexpr UINT kPaintedMessage = WM_APP + 1;
// What the painter's pictures cost it, for the stats line: pictures made and their time, the longest.
std::atomic<std::uint64_t> g_paint_count{0}, g_paint_ns{0}, g_paint_most_ns{0};

// The steady clock in nanoseconds.
std::int64_t now_ns() { return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count(); }

// The question's pictures as the painter keeps them: the dimmed game behind the card (opaque, the area's size), the
// card's glass and the frame behind it, and the whole picture (the dim and the card over it), with what they were made
// from.
struct QuestionPaint {
    std::unique_ptr<Canvas> dim;
    std::uint64_t dim_hash = 1;
    std::string dim_for;
    Look card;
    Backdrop card_backdrop;
    bool card_have = false;
    std::shared_ptr<Canvas> picture, spare;
    std::string drawn_for;
    unsigned made = 0;
};

// The bar's picture for an order, whole, at its place when it is down (the UI thread shows the part of it in sight).
Painted paint_bar(const Order& o, Paint& p) {
    const Drawing d(o.view);
    if (p.made_for != o.key) {
        bar_look(p, o.hover, o.pressed, o.view.full, o.panel, o.keyed);
        p.made_for = o.key;
    }
    paint_draw(p, *o.shots);
    Painted made{true, p.picture, p.x, p.y, p.have_backdrop, p.made, o.key};
    // Its own rows above its shadow, at this view's scale: what its slide counts by.
    made.rows = bar_height();
    return made;
}

// The notice's picture for an order, at its resting place (the UI thread slides its window).
Painted paint_notice(const Order& o, Paint& p) {
    const Drawing d(o.view);
    if (p.made_for != o.key) {
        notice_look(p, o.text, o.live, o.corner, o.free_right);
        p.made_for = o.key;
    }
    paint_draw(p, *o.shots);
    Painted made{true, p.picture, p.x, p.y, p.have_backdrop, p.made, o.key};
    // Placed under the room the bar took in this view, in a song; under the menus' header the bar never reaches it.
    made.room = o.view.song ? o.view.top_room : 0;
    return made;
}

// The counter's picture for an order, at its own scale: its look, and its glass's blur over the frame behind.
Painted paint_counter(const Order& o, Paint& p) {
    const Drawing d(o.view);
    const CounterScale own;
    if (p.made_for != o.key) {
        fps_look(p, o.fps, o.ms, o.corner, o.figure_lit);
        p.made_for = o.key;
    }
    paint_draw(p, *o.shots);
    Painted made{true, p.picture, p.x, p.y, p.have_backdrop, p.made, o.key};
    // At the top left of a song it is placed under the room the bar took in this view; elsewhere (at the bottom, or under
    // the menus' header, which the bar never reaches) the bar never moves it.
    made.room = counter_under_bar(o.corner, o.view.song) ? o.view.top_room : 0;
    return made;
}

// The handle's picture for an order: made again only for another view, or with the pointer come on it or gone.
Painted paint_handle(const Order& o, Paint& p) {
    const Drawing d(o.view);
    if (p.made_for != o.key || !p.picture) {
        p.picture = handle_picture(p.x, p.y, p.lip, o.lit);
        p.made = ++g_made;
        p.made_for = o.key;
    }
    Painted made{true, p.picture, p.x, p.y, false, p.made, o.key};
    // Its rail's rows, which the bar's foot takes the place of as the bar comes down.
    made.rows = p.lip;
    return made;
}

// The open panel's picture for an order: its look, its glass's blur over the frame behind.
Painted paint_panel(const Order& o, Paint& p) {
    const Drawing d(o.view);
    if (p.made_for != o.key) {
        if (o.panel == Panel::kPicture) picture_look(p, o.picture, o.panel_hover, o.panel_held, o.keyed);
        else sound_look(p, o.levels, o.panel_hover, o.panel_held, o.keyed);
        p.made_for = o.key;
    }
    paint_draw(p, *o.shots);
    return Painted{true, p.picture, p.x, p.y, p.have_backdrop, p.made, o.key};
}

// The question's picture for an order: the dimmed, blurred game from a read of the whole frame (the notice laid over it,
// as it lies under the dim), made again only when that read changed, and the card over it; the bare dim without one.
Painted paint_question(const Order& o, QuestionPaint& q) {
    const Drawing d(o.view);
    const int w = area_w(), h = area_h();
    const AskScale cap(o.song);
    // The dim: made again for another read, another size or another notice under it.
    Backdrop whole;
    const bool have = backdrop_from(*o.shots, glass::Rect{0, 0, w, h}, 0, whole);
    char dim_for[96];
    std::snprintf(dim_for, sizeof dim_for, "%dx%d %.4f %llx %p %d,%d", w, h, static_cast<double>(scale()), static_cast<unsigned long long>(have ? whole.hash : 0),
                  static_cast<void*>(o.under.get()), o.under_x, o.under_y);
    if (!q.dim || q.dim_for != dim_for) {
        q.dim_for = dim_for;
        if (!q.dim || q.dim->w != w || q.dim->h != h) q.dim = std::make_unique<Canvas>(w, h);
        if (have) {
            // The notice under the dim, as the screen shows it now.
            if (o.under) stamp(whole, *o.under, o.under_x, o.under_y);
            // The card's own frame: the dim's, blurred on to the card's blur (their blurs add as squares) and pushed out.
            q.card_backdrop = whole;
            soften(q.card_backdrop, std::sqrt(fpx(kDimBlur) * fpx(kDimBlur) + fpx(kGlassBlur) * fpx(kGlassBlur)), kGlassSaturation, kDim);
            q.card_have = true;
            soften(whole, fpx(kDimBlur), 1.0f, kDim);
        } else {
            q.card_have = false;
        }
        // Without a frame, a deeper plain dim: the game shows through it unblurred.
        if (q.dim->bits) backdrop_fill(*q.dim, have ? &whole : nullptr, 0.6f);
        // The whole picture made again over the new dim.
        q.drawn_for.clear();
    }
    // The same look over the same dim at the same size: the picture made last.
    const std::string drawn_for = o.key + " " + q.dim_for;
    if (q.picture && q.drawn_for == drawn_for) return Painted{true, q.picture, 0, 0, q.card_have, q.made, o.key};
    std::shared_ptr<Canvas> c = free_canvas(q.spare, w, h);
    if (!c->bits || !q.dim || !q.dim->bits) return Painted{};
    // The dim, then the card over it, in its window.
    std::memcpy(c->bits, q.dim->bits, static_cast<std::size_t>(w) * static_cast<std::size_t>(h) * 4);
    const AskLayout l = ask_layout(o.song);
    card_look(q.card, l, o.choice, o.hover, o.pressed, o.song);
    const RECT win = window_around(static_cast<int>(l.card.X), static_cast<int>(l.card.Y), static_cast<int>(l.card.Width), static_cast<int>(l.card.Height));
    compose(*c, win.left, win.top, q.card, q.card_have ? &q.card_backdrop : nullptr, win.left, win.top);
    q.spare = std::move(q.picture);
    q.picture = std::move(c);
    q.made = ++g_made;
    q.drawn_for = drawn_for;
    return Painted{true, q.picture, 0, 0, q.card_have, q.made, o.key};
}

// The painter's thread: each order as it comes (the newest of each piece), its picture handed back, the UI thread told.
void painter_loop() {
    // Its own state, which no other thread touches.
    Paint paints[kPieces];
    QuestionPaint question;
    for (;;) {
        Order mine[kPieces];
        bool drop = false;
        {
            std::unique_lock<std::mutex> l(g_paint_lock);
            g_paint_wake.wait(l, [] {
                if (g_drop_question) return true;
                for (const Order& o : g_orders) {
                    if (o.wanted) return true;
                }
                return false;
            });
            for (int i = 0; i < kPieces; ++i) {
                mine[i] = std::move(g_orders[i]);
                g_orders[i] = Order{};
            }
            drop = g_drop_question;
            g_drop_question = false;
        }
        // The words are this thread's from its first order on (overlay_glass.h's claim_words): it alone makes fonts and
        // measures and draws words, and any other thread that tries is refused, counted and told in the log. Claimed
        // here, not as the thread starts, so that the probe, which draws on its own thread and sends the painter no
        // order, keeps them.
        claim_words();
        if (drop) {
            // The question closed: its pictures let go of (the dim and the whole picture are the area's size each, 33 MB
            // at 4K), the card's frame with them.
            question = QuestionPaint{};
        }
        Painted out[kPieces];
        for (int i = 0; i < kPieces; ++i) {
            const Order& o = mine[i];
            if (!o.wanted || !o.shots) continue;
            const std::int64_t began = now_ns();
            switch (i) {
            case kQuestionPiece: out[i] = paint_question(o, question); break;
            case kBarPiece: out[i] = paint_bar(o, paints[i]); break;
            case kNoticePiece: out[i] = paint_notice(o, paints[i]); break;
            case kCounterPiece: out[i] = paint_counter(o, paints[i]); break;
            case kHandlePiece: out[i] = paint_handle(o, paints[i]); break;
            case kPanelPiece: out[i] = paint_panel(o, paints[i]); break;
            default: break;
            }
            // Its time, for the stats line.
            const auto spent = static_cast<std::uint64_t>(now_ns() - began);
            g_paint_count.fetch_add(1, std::memory_order_relaxed);
            g_paint_ns.fetch_add(spent, std::memory_order_relaxed);
            std::uint64_t most = g_paint_most_ns.load(std::memory_order_relaxed);
            while (spent > most && !g_paint_most_ns.compare_exchange_weak(most, spent, std::memory_order_relaxed)) {
            }
        }
        bool any = false;
        {
            std::lock_guard<std::mutex> l(g_paint_lock);
            for (int i = 0; i < kPieces; ++i) {
                if (!out[i].ready) continue;
                g_painted[i] = std::move(out[i]);
                any = true;
            }
        }
        // The UI thread takes them when it gets to the message.
        if (any && g_clock) PostMessageW(g_clock, kPaintedMessage, 0, 0);
    }
}

// What the last read was, as the UI thread took it (none yet: an empty list), how many reads there have been by then
// (glass::take()), and when it came.
std::shared_ptr<const std::vector<glass::Shot>> g_shots = std::make_shared<const std::vector<glass::Shot>>();
unsigned g_shots_seen = 0;
UINT64 g_shots_at = 0;

// The view as the windows have it now, with the room the bar takes.
View view_now() {
    View v;
    v.w = area_w();
    v.h = area_h();
    v.dpi = window_dpi();
    v.top_room = top_room();
    v.full = g_hooks.fullscreen && g_hooks.fullscreen();
    // A song going on, or the menus, as keyboard play's hook follows the game's plays (neither known where it is not
    // hooked).
    const int state = g_hooks.song ? g_hooks.song() : -1;
    v.song = state == 1;
    v.menus = state == 0;
    g_song_now = v.song;
    g_menus_now = v.menus;
    return v;
}

// An order for a piece handed to the painter, the frame's last read with it; the painter wakes for it.
void order(Piece piece, Order o) {
    o.wanted = true;
    if (!o.shots) o.shots = g_shots;
    {
        std::lock_guard<std::mutex> l(g_paint_lock);
        g_orders[piece] = std::move(o);
    }
    g_paint_wake.notify_one();
}

// ---- the pieces on the screen (the UI thread's)

// A piece's window and what it shows: the picture handed back last for it, its place in the game's area, its opacity,
// whether it is on the screen, whether its picture has the frame behind it, and since when it waits for one that has.
struct Shown {
    HWND window = nullptr;
    std::shared_ptr<Canvas> picture;
    int x = 0, y = 0;
    BYTE alpha = 255;
    bool up = false;
    bool glass = false;
    unsigned made = 0;
    std::string key;
    UINT64 wanted = 0;
    // Moved (the bar came or went, the area's size changed) while on the screen: since when its new picture waits for
    // the frame behind its new place, and that place grown by the blur's reach, which the read takes in (0: none).
    UINT64 moving = 0;
    glass::Rect next{0, 0, 0, 0};
    // What its picture carries for a motion (Painted's): the rows at its top the motion counts by, and the room the
    // bar took in the view its place was worked out for.
    int rows = 0, room = 0;
    // Where a motion has it now: `down` rows lower than its picture's place, and without the top `cut` rows of its
    // picture (the bar sliding out of the game's top edge, the handle's rail under the bar's foot).
    int down = 0, cut = 0;
    // What the screen shows of it now: the picture's number, its place on the screen, its opacity and its cut.
    unsigned shown_made = 0;
    POINT at{-1, -1};
    BYTE shown_alpha = 0;
    int shown_cut = 0;
};

// The time the UI thread spends handing pictures to UpdateLayeredWindow, for the stats line.
std::uint64_t g_show_count = 0, g_show_ns = 0, g_show_most_ns = 0;

// The piece on the screen as it is now: its picture handed to UpdateLayeredWindow when anything of it changed (the
// picture, its place, its opacity, how much of its top is cut), and its window shown, without taking the focus, the
// first time. A motion's step is this one call: the picture is not made again, only placed, cut and faded.
void show(Shown& s) {
    if (!s.picture || !s.picture->bits || !showing()) return;
    const RECT a = area();
    // Never without its last row (a window has at least one): a piece cut away whole is hidden by its owner instead.
    const int cut = std::clamp(s.cut, 0, s.picture->h - 1);
    const POINT at{a.left + s.x, a.top + s.y + s.down};
    if (s.up && s.shown_made == s.made && at.x == s.at.x && at.y == s.at.y && s.alpha == s.shown_alpha && cut == s.shown_cut) return;
    const std::int64_t began = now_ns();
    s.picture->show(s.window, at.x, at.y, s.alpha, cut);
    const auto spent = static_cast<std::uint64_t>(now_ns() - began);
    ++g_show_count;
    g_show_ns += spent;
    g_show_most_ns = std::max(g_show_most_ns, spent);
    s.shown_made = s.made;
    s.at = at;
    s.shown_alpha = s.alpha;
    s.shown_cut = cut;
    if (!s.up) {
        ShowWindow(s.window, SW_SHOWNOACTIVATE);
        s.up = true;
    }
}

// The piece off the screen, at its own place the next time it comes.
void hide(Shown& s) {
    if (s.up && showing()) ShowWindow(s.window, SW_HIDE);
    s.up = false;
    s.wanted = 0;
    s.moving = 0;
    s.down = 0;
    s.cut = 0;
}

// Whether a message is Windows showing a piece's window again by itself, for a piece the overlay does not have up: such
// a showing is refused (its window procedure answers it without passing it on). Windows hides an owner's pop-ups itself
// when the owner is minimised, and when it comes back it shows again those it hid (WM_SHOWWINDOW with SW_PARENTOPENING,
// which DefWindowProc acts on). A piece put away meanwhile (the bar, the counter and the handle as the game is minimised,
// a notice whose time ran out) was already hidden then, so its own SW_HIDE changed nothing and Windows still meant to show
// it: its last picture came back over the game while the overlay held it gone, and the bar's chips let clicks through to
// the game's own X under them. Wine hides nothing at a minimise, so only Windows itself showed it. A piece that is up
// comes back as Windows brings it; one that is not stays hidden until the overlay shows it.
bool system_reshow(const Shown& s, UINT msg, WPARAM w, LPARAM l) { return msg == WM_SHOWWINDOW && w && l == SW_PARENTOPENING && !s.up; }

// Whether the piece's picture may go on the screen: one is there, with the frame behind it, or the render thread cannot
// read the frame here, or the piece has waited for one long enough.
bool ready(const Shown& s) {
    if (!s.picture) return false;
    if (s.glass || glass::refused()) return true;
    return s.wanted && GetTickCount64() - s.wanted >= kGlassWaitMs;
}

// Whether a new picture for a piece goes to it: always, unless the piece is on the screen with the frame behind it and
// the new one has none yet (it moved, and the read for its new place has not come): the one shown then stays, up to the
// glass's wait, so that a piece never flashes its bare tint as it moves.
bool accept(Shown& s, const Painted& p) {
    if (!s.up || p.glass || !s.glass || glass::refused() || !p.picture) {
        s.moving = 0;
        return true;
    }
    const UINT64 now = GetTickCount64();
    if (!s.moving) s.moving = now;
    if (now - s.moving >= kGlassWaitMs) {
        s.moving = 0;
        return true;
    }
    s.next = glass::Rect{p.x - blur_reach(), p.y - blur_reach(), p.picture->w + 2 * blur_reach(), p.picture->h + 2 * blur_reach()};
    return false;
}

// A picture handed back, taken for its piece.
void take(Shown& s, Painted& p) {
    s.picture = std::move(p.picture);
    s.x = p.x;
    s.y = p.y;
    s.glass = p.glass;
    s.made = p.made;
    s.key = std::move(p.key);
    s.rows = p.rows;
    s.room = p.room;
}

void glass_wish();

// ---- the bar (the UI thread's)

Shown g_bar;
// The handle's window too (its own part comes after the bar's): the bar is kept just under it.
Shown g_handle;
int g_bar_hover = kNone;
// When the bar last had the pointer on it (or came), and how long it stays down after that before it goes up.
UINT64 g_bar_since = 0, g_bar_stay = 0;
// The bar's one timer: a look for its picture before it comes, a look now and then while it is on its way, a look at
// the pointer while it is down.
constexpr UINT_PTR kBarTimer = 2;
// Down for 600 ms after the pointer leaves it, then up; shown by a finger, down for 4 s (a finger has no pointer that
// stays on it); by itself (the game's first picture, a switch), down for 3 s. While down it looks for the pointer ten
// times a second. Its way down and its way up take overlay_motion.h's times.
constexpr UINT64 kBarStayMs = 600, kBarTouchStayMs = 4000, kBarRevealMs = 3000, kBarLookMs = 100;
// Shown by a finger: the pointer Windows parks where the finger was is no mouse on the bar, until the mouse moves.
bool g_bar_by_touch = false;
// The panel that is open (the bar's Sound and Picture buttons): the bar stays down meanwhile. Its window's state is its own
// section's (the panels, below).
Panel g_panel = Panel::kNone;
void panel_close(const char* why);
void panel_frame();
void panel_open(Panel which);
Shown g_panel_shown;
// The keys are the overlay's (F10 brought them): the bar stays down, and their choice is ringed, on the bar or in the panel.
bool g_keys = false;
int g_bar_keyed = kNone, g_panel_keyed = kNoControl;
void keys_end(const char* why);
// A press pulling the bar down (pull_to): the bar's place is the press's, not its way's, until it is let go
// (pull_end), and then it settles from there.
bool g_pull = false;
float g_pull_place = 0;
// The chip the mouse's button (or a finger) went down on: it acts only when let go on the same chip, and looks pressed
// while it is held there.
int g_bar_pressed = kNone;
// Where the bar stood when the button went down: the rows of its picture its way had cut then. The pointer is read
// against that place until the button comes up, so that a chip pressed while the bar slides (its way moves it some 30
// rows in a tenth of a second early on) acts when let go where it was pressed, as at rest.
int g_bar_press_cut = 0;
// The pointer at the top edge or on the handle waits this long before the bar comes, and brings it only if it is still
// there: a pointer on its way to the window's title bar above, or flicked past the edge mid-song, brings nothing.
constexpr UINT_PTR kBarEdgeTimer = 4;
constexpr UINT kBarEdgeMs = 150;
// Whether the mouse's button was down at its last move over the game (it plays then: no bar).
bool g_pointer_down = false;
// The game's own input as the window reports it: whether a mouse button or a finger is down on the game now, and when
// the last press or release there was. The bar comes from the top edge or the handle only once the game has had none
// for this long: a player whose clicks or held notes are at the top of a song never brings it.
bool g_game_down = false;
UINT64 g_game_pressed = 0;
constexpr UINT64 kQuietMs = 1500;
// The pointer came to rest at the top edge or on the handle by moving there (not by a press where it already was):
// the edge's wait may bring the bar. Any press, and a move away, takes it back.
bool g_rest_armed = false;
// Where the last move put the pointer (in the game's window): a move message to the same place is no move.
int g_moved_x = -1, g_moved_y = -1;
// Until when a bar that came by itself stays down whatever the pointer does (0: none).
UINT64 g_bar_reveal_until = 0;
// The bar is wanted on the screen (from when it is asked for until it has gone up), or may come (the pointer waits at
// the edge): the frame behind it is read meanwhile, so that it comes as glass rather than its bare tint.
bool g_bar_wanted = false, g_bar_coming = false;
// Why it comes, for the log line when it does.
const char* g_bar_why = "";
// What was ordered of the painter last for it: its look and the read it was ordered with.
std::string g_bar_ordered;
const void* g_bar_ordered_shots = nullptr;
// The bar's way between up and down (overlay_motion.h), and where its last step had it.
Slide g_slide;
float g_bar_place = 0;
// Whether a way is under way: from when it began until a step has seen its end and settled the bar (down, or gone).
// The steps go on until then, whatever the clock says between two looks at it: a way is never left a step short.
bool g_bar_on_way = false;
// While on a way the bar's own timer looks this often as well: should the display's steps fail to come, the way still
// ends in its time.
constexpr UINT64 kBarWayLookMs = 50;

// Whether the frame is in full screen, as the window says.
bool full_screen() { return g_hooks.fullscreen && g_hooks.fullscreen(); }

// The rows of the bar in sight now, as its last step showed them (none while it is off the screen).
int bar_in_sight() { return g_bar.up ? std::max(0, g_bar.rows - g_bar.cut) : 0; }

// How much lower than its picture's place a piece at the game's top is shown now: the rows of the bar in sight, less
// the room the bar took where its place was worked out. Nothing once the bar has settled and the piece is placed for it.
int under_bar(const Shown& s) { return piece_down(bar_in_sight(), s.room); }

// The bar's look as text: its size, the scale, the chip under the pointer, the one held, full screen or not.
std::string bar_key(const View& v) {
    char key[96];
    std::snprintf(key, sizeof key, "bar %dx%d %.4f %d %d %d %d %d", v.w, v.h, static_cast<double>(v.dpi), g_bar_hover, g_bar_pressed, v.full ? 1 : 0,
                  static_cast<int>(g_panel), g_bar_keyed);
    return key;
}

// The bar's picture as it should look now, asked of the painter unless asked already with the same read.
void order_bar() {
    View v = view_now();
    // The bar itself never moves under itself.
    v.top_room = 0;
    const std::string key = bar_key(v);
    if (key == g_bar_ordered && g_shots.get() == g_bar_ordered_shots) return;
    // On its way with a picture of this look: that one picture is only moved, cut and shown until the bar is there (no
    // picture is made during a motion); the frame's newer reads are taken up again once it has settled.
    if (g_slide.moving(now_ns()) && g_bar.picture && g_bar.key == key) return;
    g_bar_ordered = key;
    g_bar_ordered_shots = g_shots.get();
    Order o;
    o.view = v;
    o.hover = g_bar_hover;
    o.pressed = g_bar_pressed;
    o.panel = g_panel;
    o.keyed = g_bar_keyed;
    o.key = key;
    order(kBarPiece, std::move(o));
}

void handle_update();
void counter_place();
void notice_frame();
void motion_start();
void trace_step(const Slide& way, std::int64_t now, float place, int rows);
// With the trace on (PLAYER_TRACE_MOTION=1), where a move of a pull has put the bar.
void trace_pull();
void trace_settled(std::int64_t now);
void trace_cut(std::int64_t now);
// Whether the bar is being hidden by its own way's last step (bar_step), not put away at once midway.
bool g_bar_way_over = false;

// The notice and a counter in a top corner, placed again for the bar's coming or going (under it, or back up).
void move_for_bar() {
    counter_place();
    notice_frame();
}

// The bar gone: hidden at once wherever its way had it, its timer stopped, nothing under the pointer or held on it.
void hide_bar() {
    if (!g_bar.window) return;
    // The panel hangs from it: it goes first, and the keys with it.
    panel_close("the bar went up");
    keys_end("the bar went up");
    const bool was = g_bar.up, room = g_bar_room;
    hide(g_bar);
    // Put away at once in the middle of a way (the window minimised): the trace says so.
    if (!g_bar_way_over) trace_cut(now_ns());
    // Up, at rest: the next time it comes, from the top edge again; a pull under way is over.
    g_pull = false;
    g_slide.rest(0);
    g_bar_place = 0;
    g_bar_on_way = false;
    g_bar_room = false;
    g_bar_wanted = false;
    g_bar_reveal_until = 0;
    KillTimer(g_bar.window, kBarTimer);
    g_bar_hover = kNone;
    // A chip held as it goes is let go of without acting: forgotten before the capture goes, so that the bar's
    // WM_CAPTURECHANGED finds nothing held and does not draw the bar again.
    const bool held = g_bar_pressed != kNone;
    g_bar_pressed = kNone;
    if (held && GetCapture() == g_bar.window) ReleaseCapture();
    // Its picture let go of: the next time it comes, a picture of then, never one of before.
    g_bar.picture.reset();
    g_bar.key.clear();
    g_bar_ordered.clear();
    if (was) note("player: the bar goes up");
    // The pieces that were placed under it, or moved with it, at their own place again.
    if (was || room) move_for_bar();
    glass_wish();
    handle_update();
}

// Whether the mouse's pointer is on the part of the bar in sight at the top of the game's area (shown by a finger, it
// is not until the mouse moves).
bool pointer_on_bar() {
    if (g_bar_by_touch || !g_bar.up) return false;
    POINT p{};
    GetCursorPos(&p);
    const RECT a = area();
    return p.x >= a.left && p.x < a.right && p.y >= a.top && p.y < a.top + bar_in_sight();
}

// The handle's window just above the bar's, whatever showing and hiding did to their order since they were made: on the
// bar's way the handle hangs from the bar's foot, over the bar's shadow. Only its place among the windows right above
// the bar changes: it goes under the window that is above the bar now (at the top where the bar is the top one), never
// over another program's window that the bar is under.
void handle_above_bar() {
    if (!showing() || !g_handle.window || !g_bar.window) return;
    // The window above the bar, the handle itself aside.
    HWND above = GetWindow(g_bar.window, GW_HWNDPREV);
    if (above == g_handle.window) above = GetWindow(g_handle.window, GW_HWNDPREV);
    SetWindowPos(g_handle.window, above ? above : HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
}

// How many windows above the bar's are looked at for the game's own (bar_above_game): it is put right above the bar,
// with at most the handle between.
constexpr int kOrderLook = 4;

// The bar's window above the game's, where the game's has got above it. Windows keeps a window above the one that owns
// it, and there this finds nothing to do. Wine (the checks run on it) puts a window that its screen uncovers a part of
// right above the window that covered it: the game's window above the bar, each time a step of the bar's way or the
// handle's going leaves a pixel of the game free. The bar is still seen there, but the mouse is the game's on it: its
// chips would neither light nor take a click. So each step and each look of the bar puts it back just above the
// game's window (under the window that is above that one: never over another program's), and the handle above it.
void bar_above_game() {
    // Only a bar on the screen has a place among the windows to keep.
    if (!showing() || !g_bar.window || !g_bar.up || !g_frame) return;
    // The windows above the bar's, one by one from the bar up.
    HWND above = g_bar.window;
    for (int looked = 0; looked < kOrderLook; ++looked) {
        // The next window up; none: the bar is the top one, the game's is under it.
        above = GetWindow(above, GW_HWNDPREV);
        if (!above) return;
        // Another window (the handle, the question, another program's): the one above it next.
        if (above != g_frame) continue;
        // The game's window is above the bar: the bar goes right above it, under the window that is above the game's
        // now (at the top where the game's is the top one).
        HWND over = GetWindow(g_frame, GW_HWNDPREV);
        SetWindowPos(g_bar.window, over ? over : HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
        // The handle over the bar's shadow again, wherever that left it.
        handle_above_bar();
        return;
    }
}

// The counter's window where its place and the bar have it now: in a top corner it is lower by the rows of the bar in
// sight (it moves with the bar's foot); at the bottom the bar never moves it.
void counter_show();
// The notice's window where its own slide and the bar have it now.
void notice_show();

// One step of the bar's way: the part of it that its place now leaves in sight is shown at the game's top edge (the
// foot of its picture first: it slides out of the edge and never over the window's title bar above), and the handle,
// the notice and a counter in a top corner are moved with its foot. Down, whole: the pieces at the top are placed for
// it and made again over the frame behind their new place. Up, out of sight: it is hidden. The pictures are the ones
// made before the way began: a step only places them.
void bar_step() {
    // Only a bar wanted or on the screen is on a way.
    if (!g_bar.window || !g_bar.picture || !(g_bar_wanted || g_bar.up)) return;
    const std::int64_t now = now_ns();
    // The way as it is at this step (a bar that goes is put to rest below, before its last step is told).
    const Slide way = g_slide;
    const float place = way.at(now);
    const int rows = bar_rows(place, g_bar.rows);
    if (rows <= 0) {
        // Out of sight. Headed up: gone, the handle and the pieces at the top at their own place again. Headed down: its
        // first step, nothing of it to show yet.
        const bool gone = way.to <= 0.0f && g_bar.up;
        if (gone) {
            g_bar_way_over = true;
            hide_bar();
            g_bar_way_over = false;
        }
        trace_step(way, now, place, rows);
        if (gone) trace_settled(now);
        return;
    }
    const bool coming = !g_bar.up;
    g_bar_place = place;
    // Its foot at the edge first: the picture without the rows still above the edge, whole in opacity all the way.
    g_bar.cut = g_bar.rows - rows;
    g_bar.alpha = 255;
    show(g_bar);
    // Above the game's window still: its chips take the pointer.
    bar_above_game();
    if (coming && g_bar.up) {
        g_bar_coming = false;
        char line[160];
        std::snprintf(line, sizeof line, "player: the bar comes down (%s)", g_bar_why);
        note(line);
        handle_above_bar();
        glass_wish();
    }
    // The handle on its foot, fading; the pieces at the top lower by what is in sight.
    handle_update();
    counter_show();
    notice_show();
    trace_step(way, now, place, rows);
    if (way.moving(now)) return;
    // The way's end seen: settled.
    g_bar_on_way = false;
    trace_settled(now);
    if (g_slide.to >= 1.0f && !g_bar_room) {
        // Down, whole: from now on the notice and a counter at the top are placed under it (their pictures made again
        // over the frame behind their new place, which they already stand at), and its own picture follows the frame's
        // reads again.
        g_bar_room = true;
        move_for_bar();
        order_bar();
        glass_wish();
    }
}

// Whether Windows shows animations (its "Animation effects" setting): where it does not, nothing of the overlay moves
// by steps, and the pieces come and go at once. Asked of Windows at most twice a second.
bool animations() {
    static UINT64 asked = 0;
    static bool on = true;
    const UINT64 now = GetTickCount64();
    if (!asked || now - asked >= 500) {
        asked = now;
        BOOL shown = TRUE;
        // Where Windows cannot say, as if they were on.
        on = !SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, &shown, 0) || shown;
    }
    return on;
}

// The bar where its time has it: down while the pointer is on it and for g_bar_stay after (or a reveal's own time),
// then up; up at once while the question is up. It sets out on its way down once its picture for its look now has come
// (with the frame behind it, or after the wait), and on its way up when its time is over; a way under way turns back
// from where it is. Its one timer is set for its next look.
void bar_frame() {
    if (!g_bar.window) return;
    const UINT64 now = GetTickCount64();
    if (g_pull) {
        // Pulled: the bar where the press has it, once its picture is there; the question ends the pull.
        if (asking()) {
            g_pull = false;
        } else {
            if (!g_bar_wanted) {
                // Wanted from now on: the frame behind it read, and its glass waited for.
                g_bar_wanted = true;
                g_bar.wanted = now;
                glass_wish();
            }
            order_bar();
            View v = view_now();
            v.top_room = 0;
            if (g_bar.key != bar_key(v) || !ready(g_bar)) {
                // Its picture is not there yet: a look again soon, the press's place taken then.
                SetTimer(g_bar.window, kBarTimer, 15, nullptr);
                return;
            }
            // At rest where the press is: no way of its own while it is held.
            g_slide.rest(g_pull_place);
            g_bar_on_way = false;
            bar_step();
            // A check's trace: where this move of the pull put the bar.
            trace_pull();
            // Held there: its stay starts when it is let go.
            g_bar_since = now;
            g_bar_stay = kBarStayMs;
            KillTimer(g_bar.window, kBarTimer);
            return;
        }
    }
    if (pointer_on_bar()) {
        // On it: its time starts again, and it stays down for kBarStayMs after the pointer leaves.
        g_bar_since = now;
        g_bar_stay = kBarStayMs;
    } else {
        // Off it, perhaps between two of its moves: no chip is under the pointer.
        g_bar_hover = kNone;
    }
    // Down until the later of its stay after the pointer and a reveal's own time (the pointer leaving it does not
    // shorten a reveal); the question takes it up.
    const UINT64 down_until = std::max(g_bar_since + g_bar_stay, g_bar_reveal_until);
    // Down while its time lasts, while a panel hangs from it, and while the keys are on it.
    const bool down = (now <= down_until || g_panel != Panel::kNone || g_keys) && !asking();
    if (!g_bar.up) {
        // Not on the screen, and no longer wanted there (its time ran out before its picture came, or the question
        // opened): nothing comes.
        if (!down) {
            hide_bar();
            return;
        }
        if (!g_bar_wanted) {
            // Wanted from now on: the frame behind it read, and its glass waited for.
            g_bar_wanted = true;
            g_bar.wanted = now;
            glass_wish();
        }
        order_bar();
        View v = view_now();
        v.top_room = 0;
        if (g_bar.key != bar_key(v) || !ready(g_bar)) {
            // Its picture for its look now is not there yet (or waits for the frame behind it): a look again soon.
            SetTimer(g_bar.window, kBarTimer, 15, nullptr);
            return;
        }
    } else if (down) {
        // On the screen and staying: its look now (a chip lit or held) asked for, if it changed.
        order_bar();
    }
    // Headed where it belongs from where it is (a way already headed there goes on), and its first step at once.
    g_slide.aim(down ? 1.0f : 0.0f, now_ns(), animations());
    // On a way from now until a step settles it.
    if (g_slide.moving(now_ns())) g_bar_on_way = true;
    bar_step();
    // Gone (a way up that took no time, or its last step).
    if (!g_bar.up && !g_bar_wanted) return;
    // The steps that follow come with the display's refreshes.
    if (g_bar_on_way) motion_start();
    // The next look: on a way, soon (the way's end, should no step come); down, at the pointer, or its time's end if
    // that comes first.
    const UINT64 next = g_bar_on_way ? kBarWayLookMs : std::min(kBarLookMs, down_until - std::min(down_until, now) + 1);
    SetTimer(g_bar.window, kBarTimer, static_cast<UINT>(std::max<UINT64>(1, next)), nullptr);
}

// Whether the mouse's pointer rests at the very top edge of the game's area now (within 4 pixels at 720 lines, over the
// game's own window, its button up), or on the handle while it is there: the wait is over and the bar comes.
bool pointer_at_edge();

// The bar brought down, staying `stay` ms (more while the pointer is on it); `why` for the log when it comes down.
void reveal(UINT64 stay, const char* why) {
    if (!g_bar.window || asking()) return;
    if (!g_bar.up && why) g_bar_why = why;
    g_bar_since = GetTickCount64();
    g_bar_stay = stay;
    bar_frame();
}

// The bar down by itself for `stay` ms whatever the pointer does meanwhile (the game's first picture, a switch between
// a window and full screen), then as usual.
void reveal_for(UINT64 stay, const char* why) {
    if (!g_bar.window || asking()) return;
    g_bar_reveal_until = std::max(g_bar_reveal_until, GetTickCount64() + stay);
    reveal(stay, why);
}

// The bar's rest at the top edge or on the handle let go of: no bar from it (a press, the pointer gone elsewhere).
void rest_cancel() {
    g_rest_armed = false;
    if (g_bar.window) KillTimer(g_bar.window, kBarEdgeTimer);
    if (g_bar_coming) {
        g_bar_coming = false;
        if (!g_bar.up && !g_bar_wanted) {
            // The picture made meanwhile goes too (a later bar is made over the frame then).
            g_bar.picture.reset();
            g_bar.key.clear();
            g_bar_ordered.clear();
        }
        glass_wish();
    }
}

// The chip under a point of the bar's window with the bar where `cut` says: its picture's rows start that many above the
// window's (g_bar.cut: as it is shown now; g_bar_press_cut: as it stood when the button went down).
int bar_chip_at(LPARAM l, int cut) { return chip_at(static_cast<short>(LOWORD(l)), static_cast<short>(HIWORD(l)) + cut); }

LRESULT CALLBACK bar_proc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    // Gone up while the window was minimised: Windows does not bring its last picture back over the game.
    if (system_reshow(g_bar, msg, w, l)) return 0;
    switch (msg) {
    case WM_TIMER:
        if (w == kBarTimer) bar_frame();
        if (w == kBarEdgeTimer) {
            KillTimer(h, kBarEdgeTimer);
            // Only a rest the pointer came to by moving, still where it rests, no button or finger down on the game.
            if (!g_rest_armed || !pointer_at_edge()) {
                rest_cancel();
                return 0;
            }
            // A press or a release on the game less than kQuietMs ago: the rest waits for the quiet's end (a click and a
            // held note at the top of a song are play, not a wish for the bar).
            const UINT64 since = GetTickCount64() - g_game_pressed;
            if (since < kQuietMs) {
                SetTimer(h, kBarEdgeTimer, static_cast<UINT>(kQuietMs - since), nullptr);
                return 0;
            }
            g_rest_armed = false;
            g_bar_coming = false;
            reveal(kBarStayMs, nullptr);
        }
        return 0;
    case WM_NCHITTEST: {
        // The shadow under the bar is no part of it: the game under it keeps its clicks. On the bar's way, the shadow
        // starts under the rows in sight.
        POINT p{static_cast<short>(LOWORD(l)), static_cast<short>(HIWORD(l))};
        ScreenToClient(h, &p);
        if (p.y >= bar_in_sight()) return HTTRANSPARENT;
        break;
    }
    case WM_MOUSEMOVE: {
        // A mouse's own move: the pointer is the mouse's again (a finger's moves are Windows' copies, marked).
        if (!from_touch()) g_bar_by_touch = false;
        // The chip under the pointer lights up (where the bar's way has it now); while the button is held, where the bar
        // stood when it went down, so that the chip held stays sunk under a still pointer as the bar slides on.
        const int now = bar_chip_at(l, g_bar_pressed != kNone ? g_bar_press_cut : g_bar.cut);
        if (now != g_bar_hover) {
            g_bar_hover = now;
            bar_frame();
            // On the X, the whole frame is read ahead: the question that may follow has its backdrop at once.
            glass_wish();
        }
        return 0;
    }
    case WM_LBUTTONDOWN:
        // On its way up for the question: its chips no longer take a press.
        if (asking()) return 0;
        keys_end("the pointer on the bar");
        // Held on a chip: it looks pressed, and the bar keeps the mouse until it is let go. The bar's place now kept: the
        // release is read against it, wherever the bar's way takes it meanwhile.
        g_bar_press_cut = g_bar.cut;
        g_bar_pressed = bar_chip_at(l, g_bar_press_cut);
        g_bar_hover = g_bar_pressed;
        SetCapture(h);
        bar_frame();
        glass_wish();
        return 0;
    case WM_CAPTURECHANGED:
        // The mouse taken away while held (another window, a system dialog): nothing acts.
        if (g_bar_pressed != kNone) {
            g_bar_pressed = kNone;
            bar_frame();
        }
        return 0;
    case WM_LBUTTONUP: {
        // Only a chip let go of where it was pressed acts: a press slid off it, or onto it from elsewhere, does nothing.
        // Read against the bar's place at the press: a chip pressed as the bar slides, the pointer still, is let go on
        // it, though the way has moved it from under the pointer since.
        const int pressed = g_bar_pressed;
        const int chip_now = bar_chip_at(l, g_bar_press_cut);
        g_bar_pressed = kNone;
        // From now on the pointer is read where the bar is: the chip under it now lights.
        g_bar_hover = bar_chip_at(l, g_bar.cut);
        if (GetCapture() == h) ReleaseCapture();
        bar_frame();
        // A finger's tap: the bar stays for the finger's time after it, not while Windows' parked pointer sits there.
        if (from_touch()) {
            g_bar_by_touch = true;
            g_bar_since = GetTickCount64();
            g_bar_stay = kBarTouchStayMs;
        }
        // The keyboard back to the game's window: the bar never takes it, another program may have.
        SetForegroundWindow(g_frame);
        // A check's trace (PLAYER_TRACE_INPUT=1): the button let go of, and the one pressed.
        static const bool trace = [] {
            const char* v = std::getenv("PLAYER_TRACE_INPUT");
            return v && *v && *v != '0';
        }();
        if (trace) {
            char line[160];
            std::snprintf(line, sizeof line, "player: input: the bar's button %d let go at %d,%d (pressed %d, the bar cut by %d)", chip_now,
                          static_cast<int>(static_cast<short>(LOWORD(l))), static_cast<int>(static_cast<short>(HIWORD(l))), pressed, g_bar_press_cut);
            note(line);
        }
        // The X asks before quitting; the full screen chip switches at once (the window redraws the bar for it);
        // minimise minimises the game's window, as its own button did (the window holds the game and hides all this).
        if (chip_now != pressed) return 0;
        if (chip_now == kQuitChip) ask_quit();
        else if (chip_now == kScreenChip && g_hooks.toggle_fullscreen) g_hooks.toggle_fullscreen();
        else if (chip_now == kMinChip) ShowWindow(g_frame, SW_MINIMIZE);
        else if (chip_now == kSoundChip || chip_now == kPictureChip) {
            // A panel: open (in the place of the other), or closed again.
            const Panel which = chip_now == kSoundChip ? Panel::kSound : Panel::kPicture;
            if (g_panel == which) panel_close("its button again");
            else panel_open(which);
        }
        return 0;
    }
    case WM_SETCURSOR:
        // The game's pointer over the bar too.
        SetCursor(cursor(false));
        return TRUE;
    case WM_MOUSEACTIVATE:
        // A click on the bar leaves the game's window active.
        return MA_NOACTIVATE;
    default:
        break;
    }
    return DefWindowProcW(h, msg, w, l);
}

// ---- the question before quitting (the UI thread's)

Shown g_ask;
// Whether it is up (or asked and waiting for its backdrop or its picture), the button the keys chose (Keep playing
// first) and what is under the pointer.
bool g_asking = false;
int g_choice = kKeep;
int g_ask_hover = kNone;
// What the mouse's button (or a finger) went down on: a button, the thin X, beside the card (kBeside), or kNone (the
// card's own body); only a release on the same acts, and a button held looks pressed in.
int g_ask_pressed = kNone;
// Whether the window is minimised with the game held for it, and whether the game is held now (for either).
bool g_minimised_hold = false, g_held = false;
// Asked, and waiting (at most kAskWaitMs) for the render thread's read of the whole frame, which the dim blurs: the
// question is ordered of the painter once it is there, or bare after the wait. The read's count when it was asked for.
bool g_ask_waiting = false;
// Whether the read it shows over was made ahead (the X under the pointer).
bool g_ask_ahead = false;
unsigned g_ask_after = 0;
UINT64 g_ask_asked = 0;
constexpr UINT64 kAskWaitMs = 150;
// Asked over a minimised window (the taskbar's Close on it): the game drew nothing while it was held there, so the window
// comes back and the game goes on until it has drawn its picture again, and only then holds for the question, which shows
// over the game's own picture rather than over a black window. The count of frames shown when it was asked (the log says
// how many the game showed before the question came).
bool g_ask_restoring = false;
unsigned long long g_ask_frames = 0;
// How long that waits for the game's picture at most: the game's resume takes a few frames (a slow computer's more), and
// a game that shows nothing but black meanwhile gets its question all the same.
constexpr UINT64 kAskRestoreWaitMs = 1500;
// A read of the whole frame younger than this is taken as it is: the X under the pointer had it read ahead.
constexpr UINT64 kAskFreshMs = 250;

void fps_look_now();

// The game held still while the question is up (from when its picture is being made: a read of the frame it dims is
// in hand) or the window is minimised, and let go on when neither is: the window is told only of a change. The counter
// and the handle hide while it is held.
void update_hold() {
    const bool want = (g_asking && !g_ask_waiting) || g_minimised_hold;
    if (want == g_held) return;
    g_held = want;
    if (g_hooks.hold) g_hooks.hold(want);
    fps_look_now();
    handle_update();
}

Shown g_notice;
bool g_notice_up = false;

// The question's picture as it should look now (its choice, the pointer, the press), asked of the painter, over the
// frame's last read and the notice as the screen shows it.
void order_question() {
    Order o;
    o.view = view_now();
    o.choice = g_choice;
    o.hover = g_ask_hover;
    o.pressed = g_ask_pressed;
    o.song = g_ask_song;
    if (g_notice_up && g_notice.up && g_notice.picture) {
        o.under = g_notice.picture;
        o.under_x = g_notice.x;
        // Where the screen has it now: lower than its picture's place while the bar's rows in sight say so.
        o.under_y = g_notice.y + g_notice.down;
    }
    char key[96];
    std::snprintf(key, sizeof key, "question %dx%d %.4f %d %d %d %d", o.view.w, o.view.h, static_cast<double>(o.view.dpi), g_choice, g_ask_hover, g_ask_pressed,
                  g_ask_song ? 1 : 0);
    o.key = key;
    order(kQuestionPiece, std::move(o));
}

// The question asked of the painter now that its frame was read (or waited for long enough); it shows when it comes.
void paint_ask() {
    g_ask_waiting = false;
    order_question();
    // The game held from now on (a minimised game that comes back for the question stays held).
    update_hold();
}

// The question's picture on the screen: the first time over the dimmed game and above everything else of the overlay,
// the game held then; after that, each new look.
void show_ask() {
    if (!g_asking || !g_ask.picture) return;
    const bool first = !g_ask.up;
    g_ask.x = 0;
    g_ask.y = 0;
    g_ask.alpha = 255;
    show(g_ask);
    if (!first || !g_ask.up) return;
    // Said once a question: whether the frame behind it was read (ahead, while the X was under the pointer, or once
    // asked), and how long after it was asked it showed, its picture's making included.
    const char* over = !g_ask.glass       ? "the bare dim (no read of the frame came)"
                       : g_ask_restoring ? "the game's picture drawn again after the window came back"
                       : g_ask_ahead     ? "the frame read ahead"
                                         : "the frame read for it";
    // Over a window that came back from minimised: how many frames the game showed meanwhile (its picture again, held
    // once the question was made).
    char frames[80] = "";
    if (g_ask_restoring && g_hooks.frames) {
        std::snprintf(frames, sizeof frames, ", %llu frames shown since it was asked", g_hooks.frames().count - g_ask_frames);
    }
    char line[320];
    std::snprintf(line, sizeof line, "player: glass: the question over %s, shown %llu ms after it was asked%s, %s", over,
                  static_cast<unsigned long long>(GetTickCount64() - g_ask_asked), frames,
                  g_ask_song ? "mid-song (with the line about the song's record)" : "with no song going on (no line about a song's record)");
    note(line);
    if (showing()) {
        // Above everything else of the overlay: the notice stays under its dim.
        SetWindowPos(g_ask.window, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
    }
    update_hold();
}

// A new look of the question (the keys' choice, the pointer, a press), once it is on the screen or being made.
void draw_ask() {
    if (!g_asking || g_ask_waiting) return;
    order_question();
}

// The question gone; the game goes on (unless minimised), or ends when `quit`. Its pictures go with it: the painter's
// and the window's (the area's size each).
void answer(bool quit) {
    if (!g_asking) return;
    g_asking = false;
    g_ask_waiting = false;
    g_ask_restoring = false;
    hide(g_ask);
    g_ask.picture.reset();
    g_ask.key.clear();
    {
        std::lock_guard<std::mutex> l(g_paint_lock);
        // An order not taken yet is no longer wanted, and the painter lets its pictures go.
        g_orders[kQuestionPiece] = Order{};
        g_painted[kQuestionPiece] = Painted{};
        g_drop_question = true;
    }
    g_paint_wake.notify_one();
    update_hold();
    glass_wish();
    handle_update();
    if (quit && g_hooks.quit) g_hooks.quit();
}

LRESULT CALLBACK ask_proc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    // As every piece: only a card still asked comes back with the window.
    if (system_reshow(g_ask, msg, w, l)) return 0;
    const int x = static_cast<short>(LOWORD(l)), y = static_cast<short>(HIWORD(l));
    switch (msg) {
    case WM_MOUSEMOVE: {
        // The window hears when the pointer leaves it (off the game), to light nothing then.
        TRACKMOUSEEVENT t{sizeof t, TME_LEAVE, h, 0};
        TrackMouseEvent(&t);
        // What is under the pointer is lit; the keys' choice stays where the keys put it.
        const int hover = ask_at(x, y);
        if (hover != g_ask_hover) {
            g_ask_hover = hover;
            draw_ask();
        }
        return 0;
    }
    case WM_MOUSELEAVE:
        if (g_ask_hover != kNone) {
            g_ask_hover = kNone;
            draw_ask();
        }
        return 0;
    case WM_LBUTTONDOWN:
        // Held: on a button, the thin X, beside the card or on its body; the question keeps the mouse until let go.
        g_ask_pressed = in_card(x, y) ? ask_at(x, y) : kBeside;
        g_ask_hover = ask_at(x, y);
        SetCapture(h);
        draw_ask();
        return 0;
    case WM_CAPTURECHANGED:
        // The mouse taken away while held: nothing acts.
        if (g_ask_pressed != kNone) {
            g_ask_pressed = kNone;
            if (asking()) draw_ask();
        }
        return 0;
    case WM_LBUTTONUP: {
        const int pressed = g_ask_pressed;
        g_ask_pressed = kNone;
        if (GetCapture() == h) ReleaseCapture();
        // The keyboard back to the game's window: the question never takes it, another program may have.
        SetForegroundWindow(g_frame);
        const int at = in_card(x, y) ? ask_at(x, y) : kBeside;
        // Only a release where the press was acts: a press slid from Keep playing onto Quit the game (or from the game
        // beside the card) does nothing. Quit the game quits; Keep playing, the thin X and a click beside the card keep
        // playing.
        if (at != pressed || at == kNone) {
            draw_ask();
            return 0;
        }
        if (at == kQuit) answer(true);
        else answer(false);
        return 0;
    }
    case WM_SETCURSOR:
        // The game's pointer over the question as well.
        SetCursor(cursor(false));
        return TRUE;
    case WM_MOUSEACTIVATE:
        return MA_NOACTIVATE;
    default:
        break;
    }
    return DefWindowProcW(h, msg, w, l);
}

// ---- the frame counter (the UI thread's)

Shown g_fps;
// Its corner (Settings::ShowFps's order, 0 none), its looks at the count and what they show.
int g_fps_corner = 0;
FrameRate g_rate;
Reading g_reading;
// The figure's light over the looks (counter_look.h's CounterLight), and whether it is lit after the last look.
CounterLight g_light;
bool g_lit = false;
constexpr UINT_PTR kFpsTimer = 3;
// Twice a second; ten times a second while it waits for a frame or for its first measure after one.
constexpr UINT kFpsMs = 500, kFpsWaitMs = 100;
// Whether it was up at the last look, for the log's line when it comes or goes.
bool g_fps_said_up = false;

// The display's refreshes a second the counter's figure is lit against: the interval the window keeps for the display it
// is on (the measured one where the display's own rate was not exact), 0 where none is known.
float counter_hz() {
    const long long interval = g_hooks.refresh_ns ? g_hooks.refresh_ns() : 0;
    return interval > 0 ? static_cast<float>(1e9 / static_cast<double>(interval)) : 0.0f;
}

// The counter's look as text: its numbers (the time as it shows), whether its figure is lit, its corner, its view.
std::string fps_key(const View& v) {
    char key[112];
    std::snprintf(key, sizeof key, "counter %dx%d %.4f %d %d %d %s %d %d", v.w, v.h, static_cast<double>(v.dpi), v.top_room, g_fps_corner, g_reading.fps,
                  counter_time(g_reading.fps, g_reading.ms).c_str(), g_lit ? 1 : 0, v.song ? 1 : 0);
    return key;
}

// The counter where the bar's way has it now (bar_step's part of it).
void counter_show() {
    if (!g_fps.window || !g_fps.picture) return;
    // Only on the screen already: a step never brings it up (counter_place does, once its picture is ready).
    if (!g_fps.up) return;
    g_fps.down = counter_under_bar(g_fps_corner, g_song_now) ? under_bar(g_fps) : 0;
    show(g_fps);
}

// The counter where its look and place are now: asked of the painter for a new look or a new read, on the screen once
// its picture is ready, off it while its reading hides it.
// Whether the counter's glass lies under the panel that is open: it is hidden then rather than covered.
bool counter_under_panel() {
    if (g_panel == Panel::kNone) return false;
    FpsMetrics m{};
    POINT at{};
    {
        const CounterScale own;
        // Its size from its faces' own widths (counter_look.h's counter_file_faces): this is the UI thread, which makes no
        // GDI+ object for the counter while the painter sets the overlay's words with its own.
        const CounterLayout l = counter_layout(counter_file_faces(scale()), scale());
        m = FpsMetrics{l.w, l.h};
        at = fps_place(g_fps_corner, static_cast<int>(m.w), static_cast<int>(m.h));
    }
    const PanelScale cap;
    const Box panel = panel_box(g_panel);
    const float x0 = static_cast<float>(at.x), y0 = static_cast<float>(at.y), x1 = x0 + m.w, y1 = y0 + m.h;
    return x1 > panel.x && x0 < panel.right() && y1 > panel.y && y0 < panel.bottom();
}

// Whether the counter waits in the menus now: known to be in them, where no place is clear of the game's buttons and words
// on every menu screen (overlay_scale.h's counter_has_menus_place: ALBUM's FAVORITE tab ends under the one place the
// others leave). Said in the log as it starts and stops waiting.
bool counter_waits() {
    view_now();
    const bool waits = g_menus_now && !counter_has_menus_place(area_w(), area_h(), dpi_scale());
    static bool said = false;
    if (waits != said) {
        said = waits;
        note(waits ? "player: the frame counter waits in the menus, where the game's own screens leave it no place clear of their buttons; it shows in a song"
                   : "player: the frame counter has its place again");
    }
    return waits;
}

void counter_place() {
    if (!g_fps.window || !g_fps_corner) return;
    if (!g_reading.shown || counter_under_panel() || counter_waits()) {
        if (g_fps.up) hide(g_fps);
        g_fps.wanted = 0;
        return;
    }
    if (!g_fps.wanted && !g_fps.up) {
        // Wanted on the screen from now on: its picture waits for the frame behind it.
        g_fps.wanted = GetTickCount64();
        glass_wish();
    }
    const View v = view_now();
    const std::string key = fps_key(v);
    Order o;
    o.view = v;
    o.corner = g_fps_corner;
    o.fps = g_reading.fps;
    o.ms = g_reading.ms;
    // The figure lit as the last looks have it (CounterLight), not as this one alone does.
    o.figure_lit = g_lit;
    o.key = key;
    order(kCounterPiece, std::move(o));
    g_fps.alpha = kCounterAlpha;
    // Its picture for this look on the screen; while a new look is made, the one it shows stays. In a top corner it
    // stands lower by the rows of the bar in sight that its place did not count with.
    if (g_fps.up || (g_fps.key == key && ready(g_fps))) {
        g_fps.down = counter_under_bar(g_fps_corner, g_song_now) ? under_bar(g_fps) : 0;
        show(g_fps);
    }
}

// A look at the count now: what it shows, and when to look again (sooner while it waits for frames).
void fps_look_now() {
    if (!g_fps.window || !g_fps_corner || !g_hooks.frames) return;
    // The count, then the moment of the look on the count's own clock (the steady clock frames.cpp stamps frames with).
    const FrameCount count = g_hooks.frames();
    g_reading = g_rate.look(count, now_ns(), g_held || g_minimised_hold);
    // The figure's light after this look, against the display's rate now (a reading not shown puts it out and starts it
    // again: after a hold it lights once the frames have kept the rate for its looks again).
    g_lit = g_light.look(g_reading.shown ? g_reading.fps : -1, counter_hz());
    // Said when it comes up or goes, with why.
    if (g_reading.shown != g_fps_said_up) {
        g_fps_said_up = g_reading.shown;
        if (g_reading.shown) {
            note("player: the frame counter is up");
        } else {
            note(g_held || g_minimised_hold ? "player: the frame counter hides while the game is held" : "player: the frame counter waits for the game's frames");
        }
    }
    counter_place();
    SetTimer(g_fps.window, kFpsTimer, g_rate.waiting() ? kFpsWaitMs : kFpsMs, nullptr);
    glass_wish();
}

LRESULT CALLBACK fps_proc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    // Hidden while the game was held for the minimise: Windows does not bring back its old numbers.
    if (system_reshow(g_fps, msg, w, l)) return 0;
    if (msg == WM_TIMER && w == kFpsTimer) {
        fps_look_now();
        return 0;
    }
    // Clicks go through it to the game: it only tells.
    if (msg == WM_NCHITTEST) return HTTRANSPARENT;
    return DefWindowProcW(h, msg, w, l);
}

// ---- the notice (the UI thread's)

std::string g_notice_text;
bool g_notice_live = false;
// The notice that stays (hold_notice: a ban's, while the server refuses the game): its words, "" for none, and whether
// the notice up now is it (no timer then: it stays until it is let go or another takes its place).
std::string g_notice_hold;
bool g_notice_stays = false;
// When it first went on the screen, on the steady clock in nanoseconds (0: not yet; it slides in from then).
std::int64_t g_notice_shown = 0;
constexpr UINT_PTR kNoticeTimer = 1;
// Sliding in (12 pixels down, fading in, easing out), staying, fading out.
constexpr float kSlideMs = 220, kStayMs = 6000, kFadeMs = 300;
// How often the notice that stays looks again at where it belongs while it stays, with no end of its own to wait for.
constexpr UINT kNoticeLookMs = 500;
constexpr float kSlide = 12;
// Whether it is sliding in or fading out now: the motion's clock steps it then, with the display's refreshes.
bool g_notice_stepping = false;
// How far above its resting place its slide in has it now, in pixels.
int g_notice_drop = 0;

// The notice's look as text: its words, live or not, the counter's corner beside it, its view.
// The notice's room across: up to the open panel's left edge, less a gap; else the whole area.
int notice_free_right() {
    if (g_panel == Panel::kNone) return area_w();
    const PanelScale cap;
    return static_cast<int>(panel_box(g_panel).x) - px(8);
}

std::string notice_key(const View& v) {
    char head[112];
    std::snprintf(head, sizeof head, "notice %dx%d %.4f %d %d %d %d %d ", v.w, v.h, static_cast<double>(v.dpi), v.top_room, g_fps_corner,
                  g_notice_live ? 1 : 0, notice_free_right(), v.song ? 1 : 0);
    return head + g_notice_text;
}

// The notice's picture as it should look now, asked of the painter.
void order_notice() {
    const View v = view_now();
    Order o;
    o.view = v;
    o.text = g_notice_text;
    o.live = g_notice_live;
    o.corner = g_fps_corner;
    o.free_right = notice_free_right();
    o.key = notice_key(v);
    order(kNoticePiece, std::move(o));
}

void notice_show() {
    // Only once it has gone on the screen: its first step is notice_frame's.
    if (!g_notice_up || !g_notice_shown || !g_notice.picture) return;
    // Its resting place, less its own slide in, and lower by the rows of the bar in sight that its place did not count
    // with: the window moves alone (the blur hides the difference).
    g_notice.down = (g_song_now ? under_bar(g_notice) : 0) - g_notice_drop;
    show(g_notice);
}

// A notice on its way onto the screen: its words, the LIVE tag, whether it stays (no timer: the notice that stays); from
// its first step, sliding in once its picture has come, in place of the one shown before.
void start_notice(const std::string& text, bool live, bool stays) {
    g_notice_text = text;
    g_notice_live = live;
    g_notice_stays = stays;
    // From its first step, sliding in, once its picture has come; the one shown before goes.
    g_notice_shown = 0;
    g_notice_stepping = false;
    g_notice_drop = 0;
    if (g_notice.up) hide(g_notice);
    g_notice.picture.reset();
    g_notice.key.clear();
    g_notice_up = true;
    g_notice.wanted = GetTickCount64();
    order_notice();
    // The handle goes while it is up; the frame behind it wanted once its place is known.
    handle_update();
    glass_wish();
    SetTimer(g_notice.window, kNoticeTimer, 15, nullptr);
}

// The notice off the screen, its timer stopped, its picture let go of; the one that stays comes (back) if one is held.
void notice_gone() {
    KillTimer(g_notice.window, kNoticeTimer);
    hide(g_notice);
    g_notice_up = false;
    g_notice_stays = false;
    g_notice_stepping = false;
    g_notice_drop = 0;
    g_notice.picture.reset();
    g_notice.key.clear();
    glass_wish();
    handle_update();
    // A notice for a few seconds went over the one that stays: that one is up again now.
    if (!g_notice_hold.empty()) start_notice(g_notice_hold, false, true);
}

void notice_frame() {
    if (!g_notice_up) return;
    const std::int64_t now = now_ns();
    // Its look again for a new place (the bar has come down or gone up) or a new size of the game's area.
    const View v = view_now();
    const std::string key = notice_key(v);
    if (g_notice.key != key) order_notice();
    if (!g_notice_shown) {
        // Not on the screen yet: it slides in once its picture is there (with the frame behind it, or after the wait).
        if (g_notice.key != key || !ready(g_notice)) {
            SetTimer(g_notice.window, kNoticeTimer, 15, nullptr);
            return;
        }
        g_notice_shown = now;
    }
    // Where Windows shows no animations, its slide in and its fade out take no time: it comes and goes at once.
    const bool animate = animations();
    const float slide = animate ? kSlideMs : 0.0f, fade = animate ? kFadeMs : 0.0f;
    const float t = static_cast<float>(now - g_notice_shown) / 1e6f;
    float alpha = 1, drop = 0;
    if (t < slide) {
        // In: down from a little above, fading in, easing out.
        const float ease = ease_down(t / slide);
        alpha = ease;
        drop = (1 - ease) * fpx(kSlide);
    } else if (t > slide + kStayMs && !g_notice_stays) {
        alpha = fade > 0 ? 1 - std::min(1.0f, (t - slide - kStayMs) / fade) : 0.0f;
    }
    // Gone only once the fade out is over: the first frame of the slide in is transparent as well.
    if (alpha <= 0 && t > slide) {
        notice_gone();
        return;
    }
    g_notice_drop = static_cast<int>(drop);
    g_notice.alpha = static_cast<BYTE>(alpha * 255);
    notice_show();
    // The next step: with the display's refreshes while it slides or fades (its own timer too, now and then, should
    // those fail to come); while it stays, once, when the fade begins; the notice that stays has no end to wait for (its
    // letting go starts its fade), only a look twice a second at where it belongs.
    const bool staying = t >= slide && (g_notice_stays || t <= slide + kStayMs);
    g_notice_stepping = !staying;
    if (staying && g_notice_stays) {
        SetTimer(g_notice.window, kNoticeTimer, kNoticeLookMs, nullptr);
    } else if (staying) {
        SetTimer(g_notice.window, kNoticeTimer, static_cast<UINT>(std::max(1.0f, slide + kStayMs - t + 1)), nullptr);
    } else {
        SetTimer(g_notice.window, kNoticeTimer, 50, nullptr);
        motion_start();
    }
}

LRESULT CALLBACK notice_proc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    // Faded while the window was minimised: Windows does not bring it back.
    if (system_reshow(g_notice, msg, w, l)) return 0;
    if (msg == WM_TIMER && w == kNoticeTimer) {
        notice_frame();
        return 0;
    }
    // Clicks go through it to the game: it only tells.
    if (msg == WM_NCHITTEST) return HTTRANSPARENT;
    return DefWindowProcW(h, msg, w, l);
}

// ---- the handle (the UI thread's)

// Whether the game's picture has shown yet: the handle and the bar's reveal wait for it.
bool g_first_picture = false;
// Whether the handle is drawn lit (the pointer on its reach), the view its picture was last asked for (a new view
// takes it off the screen until its picture comes, a change of light alone keeps the one shown meanwhile), and the
// look asked of the painter last (asked once, not again at every step).
bool g_handle_lit = false;
std::string g_handle_view, g_handle_ordered;
// While it is lit, the handle's window looks again every 100 ms whether the pointer is still on it: a pointer that leaves
// over the window's title bar tells the game's window nothing.
constexpr UINT_PTR kHandleTimer = 1;
constexpr UINT kHandleCheckMs = 100;

// Whether the handle may be on the screen at all: once the game's picture has shown, while no notice sits at the top (a
// song's notice, 16 under the top; the menus' stands under their header, far below the handle), no question is up and
// the game runs. Where the bar is on its way says the rest (handle_update).
bool handle_allowed() { return g_first_picture && !g_asking && !g_held && !g_minimised_hold && !(g_notice_up && g_song_now); }

// Whether the pointer is on the handle's reach now, over the game's window (the handle lets it through), with no
// button down and the game not pressed.
bool pointer_on_handle() {
    if (g_pointer_down || g_game_down) return false;
    POINT p{};
    GetCursorPos(&p);
    const RECT a = area();
    return on_handle(p.x - a.left, p.y - a.top) && WindowFromPoint(p) == g_game;
}

// The handle on the screen or off it, as it belongs now, and where the bar's way has it. At rest (no bar): whole, at the
// game's top edge, lit while the pointer is on it. As the bar comes down it hangs from the bar's foot and fades, its
// rail cut as the bar's own foot line takes its place, in the look it had when the bar set out; gone before the bar
// settles. As the bar goes up it comes back the same way. Its picture is asked of the painter for a new view or a
// change of light.
void handle_update() {
    if (!g_handle.window) return;
    if (!handle_allowed()) {
        g_handle_lit = false;
        KillTimer(g_handle.window, kHandleTimer);
        hide(g_handle);
        return;
    }
    // At rest: no bar on the screen and none wanted. Only then does the pointer light it or let it go; under a bar that
    // is down, whole, it goes unlit, so that it comes back as it rests (the pointer that lit it is on the bar, or gone).
    const bool resting = !g_bar.up && !g_bar_wanted;
    if (resting) g_handle_lit = pointer_on_handle();
    else if (g_bar.up && g_bar_place >= 1.0f) g_handle_lit = false;
    // Looked at again while lit and at rest, for a pointer that leaves without a word to the game's window.
    if (g_handle_lit && resting) {
        SetTimer(g_handle.window, kHandleTimer, kHandleCheckMs, nullptr);
    } else {
        KillTimer(g_handle.window, kHandleTimer);
    }
    View v = view_now();
    v.top_room = 0;
    v.full = false;
    char view[64], key[80];
    std::snprintf(view, sizeof view, "handle %dx%d %.4f", v.w, v.h, static_cast<double>(v.dpi));
    std::snprintf(key, sizeof key, "%s %s", view, g_handle_lit ? "lit" : "rest");
    if (g_handle.key != key) {
        if (g_handle_ordered != key) {
            g_handle_ordered = key;
            Order o;
            o.view = v;
            o.key = key;
            o.lit = g_handle_lit;
            order(kHandlePiece, std::move(o));
        }
        // Its picture for another view comes in a moment: off the screen until then. Lit or not, the one shown stays.
        if (g_handle_view != view && g_handle.up) hide(g_handle);
        g_handle_view = view;
        if (!g_handle.up) return;
    }
    // Where the bar's last step had it (up, out of sight, while there is none), and what that leaves of the handle.
    const float place = g_bar.up ? g_bar_place : 0.0f;
    const BYTE alpha = static_cast<BYTE>(std::lround(255.0f * handle_opacity(place)));
    if (alpha == 0) {
        // The bar is down, or nearly: the handle is gone until it goes up again.
        hide(g_handle);
        return;
    }
    // Not on the screen: it comes at rest, and as a bar on the screen goes up; never while a bar is wanted or coming
    // down (after the game's first picture the bar comes first, and the handle is first seen as that bar goes up).
    if (!g_handle.up && !resting && !(g_bar.up && g_slide.to <= 0.0f)) return;
    // On the bar's foot: lower by the bar's rows in sight, its rail cut as far as the bar covers it.
    const Hang hang = handle_hang(bar_in_sight(), g_handle.rows);
    const bool coming = !g_handle.up;
    g_handle.down = hang.down;
    g_handle.cut = hang.cut;
    g_handle.alpha = alpha;
    show(g_handle);
    // Come onto the screen while a bar is on it (the bar's way up): over the bar's shadow, as on the way down.
    if (coming && g_handle.up && g_bar.up) handle_above_bar();
}

LRESULT CALLBACK handle_proc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    // Hidden while the game was held for the minimise: Windows does not bring it back before the overlay does.
    if (system_reshow(g_handle, msg, w, l)) return 0;
    // Clicks go through it to the game; the game's window hears the pointer resting on it.
    if (msg == WM_NCHITTEST) return HTTRANSPARENT;
    // Lit: whether the pointer is still on it.
    if (msg == WM_TIMER && w == kHandleTimer) {
        handle_update();
        return 0;
    }
    return DefWindowProcW(h, msg, w, l);
}

bool pointer_at_edge() {
    if (asking() || g_pointer_down || g_game_down) return false;
    POINT p{};
    GetCursorPos(&p);
    const RECT a = area();
    // The top edge: within the bar's height for the wait's end (the pointer may slip a little lower meanwhile).
    const bool edge = p.x >= a.left && p.x < a.right && p.y >= a.top && p.y < a.top + bar_height();
    const bool handle = g_handle.up && on_handle(p.x - a.left, p.y - a.top);
    if (!edge && !handle) return false;
    // Another window over the game there (another program's, the title bar of none): not the game's edge. The handle
    // lets the pointer through to the game's window, as its clicks.
    return WindowFromPoint(p) == g_game;
}

// ---- the frame behind the glass, and the game's first picture (the UI thread's)

// The overlay's clock for its glass: a window of messages alone, whose timer looks for new reads while a piece is up,
// and which the painter tells of each picture made.
constexpr UINT_PTR kGlassTimer = 5, kWatchTimer = 6, kStatsTimer = 7;
// At most 20 times a second; 15 ms apart while the question waits for its read.
constexpr UINT kGlassMs = 50, kGlassWaitTickMs = 15;
bool g_glass_ticking = false;
UINT g_glass_every = 0;
// Waiting for the game's first picture: the whole frame read (at most every 100 ms) until it is no longer black, from
// the first frame on; when the first frame came. Given up after 20 s, or at once where the frame cannot be read: the
// bar comes down then anyway.
bool g_watch_first = false;
UINT64 g_first_frame_at = 0;
constexpr UINT kWatchMs = 100;
constexpr UINT64 kWatchMostMs = 20000;

// A piece's window grown by the blur's reach, in the game's window.
glass::Rect with_reach(const Shown& s) {
    if (!s.picture) return glass::Rect{0, 0, 0, 0};
    return glass::Rect{s.x - blur_reach(), s.y - blur_reach(), s.picture->w + 2 * blur_reach(), s.picture->h + 2 * blur_reach()};
}

// ---- the panels (the UI thread's): the sound's and the picture's, in one window, one open at a time

// What each shows and sets (sound_mix.h's levels; the picture's as the window has them), the control under the pointer and
// the one held (a slider being dragged, a chip pressed), and what was ordered of the painter last.
audio::Levels g_levels;
PictureSet g_picture;
int g_panel_hover = kNoControl, g_panel_held = kNoControl;
std::string g_panel_ordered;
// The settings' keys a control changed, written back to the settings file when it is let go, or a moment after the last key.
std::vector<std::pair<std::string, std::string>> g_panel_changes;
// The last write of them failed (a full disk): they wait for the next one.
bool g_panel_unsaved = false;

std::string panel_key(const View& v) {
    char key[200];
    if (g_panel == Panel::kPicture) {
        const picture::Colour& c = g_picture.colour;
        std::snprintf(key, sizeof key, "picture %dx%d %.4f %d %d %d %d %d %d %d %d %d", v.w, v.h, static_cast<double>(v.dpi), g_picture.hd ? 1 : 0,
                      static_cast<int>(g_picture.says), c.brightness, c.contrast, c.saturation, c.gamma, g_panel_hover, g_panel_held, g_panel_keyed);
        return key;
    }
    const audio::EqBands b = g_levels.bands();
    std::snprintf(key, sizeof key, "sound %dx%d %.4f %d %d %d %d %d %d %d %d %d %d", v.w, v.h, static_cast<double>(v.dpi), g_levels.master, g_levels.music,
                  g_levels.effects, static_cast<int>(g_levels.eq), b.low, b.mid, b.high, g_panel_hover, g_panel_held, g_panel_keyed);
    return key;
}

// The panel's picture as it should look now, asked of the painter unless asked already with the same read.
void order_panel() {
    const View v = view_now();
    const std::string key = panel_key(v);
    if (key == g_panel_ordered && g_panel_shown.key == key) return;
    g_panel_ordered = key;
    Order o;
    o.view = v;
    o.panel = g_panel;
    o.levels = g_levels;
    o.picture = g_picture;
    o.panel_hover = g_panel_hover;
    o.panel_held = g_panel_held;
    o.keyed = g_panel_keyed;
    o.key = key;
    order(kPanelPiece, std::move(o));
}

// The panel's timers: a look again while its first picture waits for the frame behind it; what the keys changed written once
// they have been still; the picture's settings looked at while its panel is open (the launcher's sliders beside the game).
constexpr UINT_PTR kPanelTimer = 9, kPanelSaveTimer = 10, kPanelFollowTimer = 11;
constexpr UINT kPanelSaveMs = 600, kPanelFollowMs = 250;

// The panel on the screen as it should be now: its picture for its look asked for, shown once it is there (with the
// frame behind it, or after the glass's wait).
void panel_frame() {
    if (g_panel == Panel::kNone || !g_panel_shown.window) return;
    order_panel();
    if (!g_panel_shown.up && !ready(g_panel_shown)) {
        // Not on the screen yet: a look again soon (its picture with the frame behind it, or the glass's wait over).
        SetTimer(g_panel_shown.window, kPanelTimer, 15, nullptr);
        return;
    }
    KillTimer(g_panel_shown.window, kPanelTimer);
    if (g_panel_shown.picture) show(g_panel_shown);
}

// Settings' keys a control changed, for the file: a key changed again before it is written keeps one entry, the latest value.
void panel_changed(std::vector<std::pair<std::string, std::string>> keys) {
    g_panel_unsaved = false;
    for (auto& kv : keys) {
        bool found = false;
        for (auto& had : g_panel_changes) {
            if (had.first == kv.first) {
                had.second = kv.second;
                found = true;
            }
        }
        if (!found) g_panel_changes.push_back(std::move(kv));
    }
    panel_frame();
}

// The levels set from now on: the master and the equaliser on the mix, the music's and the effects' shares in the game's
// OpenAL, and the panel's look; `keys`, the settings' keys they change.
void sound_set(const audio::Levels& l, std::vector<std::pair<std::string, std::string>> keys) {
    g_levels = l;
    audio::set_levels(l);
    soundmix_shares(audio::percent_gain(l.music), audio::percent_gain(l.effects));
    // The player's own settings follow, for the next write and the log.
    Settings& st = settings();
    st.volume = l.master;
    st.music_volume = l.music;
    st.effects_volume = l.effects;
    st.eq = audio::eq_name(l.eq);
    st.eq_low = l.custom.low;
    st.eq_mid = l.custom.mid;
    st.eq_high = l.custom.high;
    panel_changed(std::move(keys));
}

// The picture set from now on: the game shows it at its next frames.
void picture_set(const PictureSet& p, std::vector<std::pair<std::string, std::string>> keys) {
    g_picture = p;
    if (g_hooks.set_picture) g_hooks.set_picture(p);
    panel_changed(std::move(keys));
}

// The keys changed since the last write, written back to the settings file (only those: what the launcher wrote
// meanwhile stays), and said in the log. What a full disk does not take is written with the next change, or as the panel
// closes.
void panel_save() {
    if (g_panel_shown.window) KillTimer(g_panel_shown.window, kPanelSaveTimer);
    if (g_panel_changes.empty()) return;
    const bool saved = save_settings_keys(settings_path(), g_panel_changes);
    std::string said;
    for (const auto& kv : g_panel_changes) said += (said.empty() ? "" : ", ") + kv.first + "=" + kv.second;
    char line[400];
    std::snprintf(line, sizeof line, "player: %s: %s%s", g_panel == Panel::kPicture ? "the picture" : "sound", said.c_str(),
                  saved ? ", written to the settings" : " (the settings file could not be written)");
    note(line);
    g_panel_unsaved = !saved;
    if (saved) g_panel_changes.clear();
}

// A slider of the sound panel moved to `value`, or a chip pressed: the levels it makes, applied at once.
void sound_change(int control, int value) {
    audio::Levels l = g_levels;
    std::vector<std::pair<std::string, std::string>> keys;
    switch (control) {
    case kMaster:
        l.master = value;
        keys.push_back({"volume", std::to_string(value)});
        break;
    case kMusic:
        l.music = value;
        keys.push_back({"music_volume", std::to_string(value)});
        break;
    case kEffects:
        l.effects = value;
        keys.push_back({"effects_volume", std::to_string(value)});
        break;
    case kLow:
    case kMid:
    case kHigh: {
        // A band moved: custom from now on, from the bands the preset had.
        audio::EqBands b = l.bands();
        (control == kLow ? b.low : control == kMid ? b.mid : b.high) = value;
        l.eq = audio::EqPreset::kCustom;
        l.custom = b;
        keys.push_back({"eq", "custom"});
        keys.push_back({"eq_low", std::to_string(b.low)});
        keys.push_back({"eq_mid", std::to_string(b.mid)});
        keys.push_back({"eq_high", std::to_string(b.high)});
        break;
    }
    default:
        if (control >= kChipFlat && control <= kChipCustom) {
            // A preset: its bands, custom keeping the ones chosen before.
            l.eq = static_cast<audio::EqPreset>(control - kChipFlat);
            keys.push_back({"eq", audio::eq_name(l.eq)});
        }
        break;
    }
    if (control_value(l, control) == control_value(g_levels, control) && l.eq == g_levels.eq) return;
    sound_set(l, std::move(keys));
}

// The settings' key of one of the four colours.
const char* colour_setting(int c) { return c == kBrightness ? "brightness" : c == kContrast ? "contrast" : c == kSaturation ? "saturation" : "gamma"; }

// A slider of the picture panel moved to `value`, or a chip pressed.
void picture_change(int control, int value) {
    PictureSet p = g_picture;
    std::vector<std::pair<std::string, std::string>> keys;
    if (control == kHdOff || control == kHdOn) {
        p.hd = control == kHdOn;
        if (p.hd == g_picture.hd) return;
        keys.push_back({"hd_textures", p.hd ? "on" : "off"});
    } else if (control == kColourReset) {
        if (p.colour.own()) return;
        p.colour = picture::Colour{};
        for (int c = kBrightness; c <= kGamma; ++c) keys.push_back({colour_setting(c), "0"});
    } else {
        colour_part(p.colour, control) = value;
        if (p.colour == g_picture.colour) return;
        keys.push_back({colour_setting(control), std::to_string(value)});
    }
    picture_set(p, std::move(keys));
}

// ---- what both panels have, by the one that is open

bool panel_slider(int c) { return g_panel == Panel::kPicture ? is_colour(c) : is_slider(c); }
void panel_change(int c, int value) { g_panel == Panel::kPicture ? picture_change(c, value) : sound_change(c, value); }
int panel_value(int c) { return g_panel == Panel::kPicture ? colour_part(g_picture.colour, c) : control_value(g_levels, c); }
int panel_least(int c) { return g_panel == Panel::kPicture ? picture::kColourLeast : slider_least(c); }
int panel_most(int c) { return g_panel == Panel::kPicture ? picture::kColourMost : slider_most(c); }

// The control under a point of the panel's window, against the layout at the panel's own scale.
int panel_at(LPARAM l) {
    const PanelScale cap;
    // The window's point in the game's area: its window's place plus the point.
    const float x = static_cast<float>(g_panel_shown.x + static_cast<short>(LOWORD(l))), y = static_cast<float>(g_panel_shown.y + static_cast<short>(HIWORD(l)));
    return g_panel == Panel::kPicture ? picture_control_at(picture_layout_now(), x, y) : sound_control_at(sound_layout_now(), x, y);
}
// A slider's value under a point of the panel's window.
int panel_value_at(int control, LPARAM l) {
    const PanelScale cap;
    const float x = static_cast<float>(g_panel_shown.x + static_cast<short>(LOWORD(l)));
    if (g_panel == Panel::kPicture) return colour_at(picture_layout_now(), control, x);
    return slider_value_at(sound_layout_now(), control, x);
}

// The panel opened (its button on the bar), or the other one in its place: its levels as they are now, the bar kept down
// while it is open.
void panel_open(Panel which) {
    if (!g_panel_shown.window || asking() || g_panel == which) return;
    // What the other changed is written under its own name.
    panel_save();
    const bool other = g_panel != Panel::kNone;
    g_panel = which;
    if (which == Panel::kPicture) {
        if (g_hooks.picture) g_picture = g_hooks.picture();
        SetTimer(g_panel_shown.window, kPanelFollowTimer, kPanelFollowMs, nullptr);
    } else {
        g_levels = audio::levels();
        KillTimer(g_panel_shown.window, kPanelFollowTimer);
    }
    g_panel_hover = g_panel_held = g_panel_keyed = kNoControl;
    if (!other) g_panel_shown.wanted = GetTickCount64();
    note(which == Panel::kPicture ? "player: the picture panel opens" : "player: the sound panel opens");
    // The counter in the top right corner would be under it: hidden while it is open (counter_place).
    counter_place();
    // The notice keeps clear of it.
    if (g_notice_up) notice_frame();
    glass_wish();
    panel_frame();
    bar_frame();
}

void panel_close(const char* why) {
    if (g_panel == Panel::kNone) return;
    // A hold still on it is let go: what it changed is written.
    if (g_panel_held != kNoControl && GetCapture() == g_panel_shown.window) ReleaseCapture();
    g_panel_held = g_panel_hover = g_panel_keyed = kNoControl;
    panel_save();
    char line[120];
    std::snprintf(line, sizeof line, "player: the %s panel closes (%s)", g_panel == Panel::kPicture ? "picture" : "sound", why);
    note(line);
    g_panel = Panel::kNone;
    KillTimer(g_panel_shown.window, kPanelTimer);
    KillTimer(g_panel_shown.window, kPanelFollowTimer);
    hide(g_panel_shown);
    g_panel_shown.picture.reset();
    g_panel_shown.key.clear();
    g_panel_ordered.clear();
    counter_place();
    if (g_notice_up) notice_frame();
    glass_wish();
    // The bar again as the pointer has it: it stays while the pointer is on it, or goes up after its wait.
    g_bar_since = GetTickCount64();
    g_bar_stay = g_bar_by_touch ? kBarTouchStayMs : kBarStayMs;
    bar_frame();
}

// ---- the keys on the bar and in the panels, from F10 on

// A panel's controls as the keys go: from row to row, and along a row of chips.
struct KeyRow {
    int first, count;
};
std::vector<KeyRow> key_rows(Panel p) {
    if (p == Panel::kPicture) return {{kHdOff, 2}, {kColourReset, 1}, {kBrightness, 1}, {kContrast, 1}, {kSaturation, 1}, {kGamma, 1}};
    return {{kMaster, 1}, {kMusic, 1}, {kEffects, 1}, {kChipFlat, kPresets}, {kLow, 1}, {kMid, 1}, {kHigh, 1}};
}
// The control the keys come to in a row: of chips, the chosen one.
int row_start(const KeyRow& row) {
    if (row.first == kHdOff && g_panel == Panel::kPicture) return g_picture.hd ? kHdOn : kHdOff;
    if (row.count == kPresets) return kChipFlat + static_cast<int>(g_levels.eq);
    return row.first;
}

// The keys' choice on one of the bar's buttons, or on a control of the open panel (the other: none).
void keyed(int chip, int control) {
    g_bar_keyed = chip;
    g_panel_keyed = control;
    bar_frame();
    panel_frame();
}

void keys_end(const char* why) {
    if (!g_keys) return;
    g_keys = false;
    char line[100];
    std::snprintf(line, sizeof line, "player: the keys are the game's again (%s)", why);
    note(line);
    panel_save();
    // The bar goes up after its wait, as from under a pointer.
    g_bar_since = GetTickCount64();
    g_bar_stay = kBarStayMs;
    keyed(kNone, kNoControl);
}

// One of the bar's buttons pressed by a key, as by the pointer.
void key_chip(int chip) {
    if (chip == kQuitChip) {
        keys_end("the question before quitting");
        ask_quit();
    } else if (chip == kScreenChip) {
        if (g_hooks.toggle_fullscreen) g_hooks.toggle_fullscreen();
    } else if (chip == kMinChip) {
        keys_end("minimised");
        ShowWindow(g_frame, SW_MINIMIZE);
    } else {
        const Panel which = chip == kSoundChip ? Panel::kSound : Panel::kPicture;
        if (g_panel == which) {
            panel_close("its button again");
        } else {
            panel_open(which);
            keyed(kNone, row_start(key_rows(which).front()));
        }
    }
}

// A key on the bar: along its buttons, one pressed, or down into the panel that hangs from it.
void key_on_bar(UINT vk, bool back) {
    constexpr int n = static_cast<int>(sizeof kChips / sizeof kChips[0]);
    const int at = static_cast<int>(std::find(kChips, kChips + n, g_bar_keyed) - kChips);
    if (vk == VK_LEFT || (vk == VK_TAB && back)) keyed(kChips[(at + n - 1) % n], kNoControl);
    else if (vk == VK_RIGHT || vk == VK_TAB) keyed(kChips[(at + 1) % n], kNoControl);
    else if (vk == VK_DOWN && g_panel != Panel::kNone) keyed(kNone, row_start(key_rows(g_panel).front()));
    else if (vk == VK_RETURN || vk == VK_SPACE || (vk == VK_DOWN && (g_bar_keyed == kSoundChip || g_bar_keyed == kPictureChip))) key_chip(g_bar_keyed);
    else if (vk == VK_ESCAPE) keys_end("Esc");
}

// A key in the open panel: from row to row (over the first, back to its button on the bar), along a row of chips, a slider
// by one, by ten or to an end, a chip pressed; Esc closes the panel, and its button has the keys.
void key_in_panel(UINT vk, bool back) {
    const int chip = g_panel == Panel::kSound ? kSoundChip : kPictureChip, c = g_panel_keyed;
    const std::vector<KeyRow> rows = key_rows(g_panel);
    std::size_t row = 0;
    while (row + 1 < rows.size() && !(c >= rows[row].first && c < rows[row].first + rows[row].count)) ++row;
    if (vk == VK_ESCAPE) {
        panel_close("Esc");
        keyed(chip, kNoControl);
    } else if (vk == VK_UP || (vk == VK_TAB && back)) {
        if (row) keyed(kNone, row_start(rows[row - 1]));
        else keyed(chip, kNoControl);
    } else if (vk == VK_DOWN || vk == VK_TAB) {
        if (row + 1 < rows.size()) keyed(kNone, row_start(rows[row + 1]));
        else if (vk == VK_TAB) keyed(chip, kNoControl);
    } else if (panel_slider(c)) {
        const int v = panel_value(c), lo = panel_least(c), hi = panel_most(c);
        const bool known = vk == VK_LEFT || vk == VK_RIGHT || vk == VK_PRIOR || vk == VK_NEXT || vk == VK_HOME || vk == VK_END;
        if (!known) return;
        panel_change(c, nudged(v, lo, hi,
                               vk == VK_LEFT    ? Nudge::kLess
                               : vk == VK_RIGHT ? Nudge::kMore
                               : vk == VK_PRIOR ? Nudge::kTenMore
                               : vk == VK_NEXT  ? Nudge::kTenLess
                               : vk == VK_HOME  ? Nudge::kLeast
                                                : Nudge::kMost));
        // Written once the keys have been still for a moment.
        SetTimer(g_panel_shown.window, kPanelSaveTimer, kPanelSaveMs, nullptr);
    } else if (vk == VK_LEFT || vk == VK_RIGHT) {
        keyed(kNone, std::clamp(c + (vk == VK_RIGHT ? 1 : -1), rows[row].first, rows[row].first + rows[row].count - 1));
    } else if (vk == VK_RETURN || vk == VK_SPACE) {
        panel_change(c, 0);
        panel_save();
    }
}

LRESULT CALLBACK panel_proc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    if (system_reshow(g_panel_shown, msg, w, l)) return 0;
    switch (msg) {
    case WM_TIMER:
        if (w == kPanelTimer) panel_frame();
        else if (w == kPanelSaveTimer) panel_save();
        else if (w == kPanelFollowTimer && g_panel == Panel::kPicture && g_hooks.picture) {
            // As it is now, unless it is being changed here: the launcher's own sliders, and what became of the pictures.
            const PictureSet now = g_hooks.picture();
            g_picture.says = now.says;
            if (g_panel_held == kNoControl && (g_panel_changes.empty() || g_panel_unsaved)) g_picture = now;
            panel_frame();
        }
        return 0;
    case WM_NCHITTEST: {
        // Only the glass takes the pointer: its shadow's room is the game's.
        POINT p{static_cast<short>(LOWORD(l)), static_cast<short>(HIWORD(l))};
        ScreenToClient(h, &p);
        const PanelScale cap;
        const float x = static_cast<float>(g_panel_shown.x + p.x), y = static_cast<float>(g_panel_shown.y + p.y);
        if (!panel_box(g_panel).contains(x, y)) return HTTRANSPARENT;
        return HTCLIENT;
    }
    case WM_MOUSEMOVE: {
        // Held on a slider: it follows the pointer (a finger's moves too, Windows' copies); else what is under it lights.
        if (g_panel_held != kNoControl && panel_slider(g_panel_held)) {
            panel_change(g_panel_held, panel_value_at(g_panel_held, l));
            return 0;
        }
        const int now = panel_at(l);
        if (now != g_panel_hover) {
            g_panel_hover = now;
            panel_frame();
        }
        // Told when it leaves, so that nothing stays lit.
        TRACKMOUSEEVENT t{sizeof t, TME_LEAVE, h, 0};
        TrackMouseEvent(&t);
        return 0;
    }
    case WM_MOUSELEAVE:
        if (g_panel_hover != kNoControl && g_panel_held == kNoControl) {
            g_panel_hover = kNoControl;
            panel_frame();
        }
        return 0;
    case WM_LBUTTONDOWN: {
        // The pointer has it now: the keys' choice goes, and they are the game's again.
        keys_end("the pointer on the panel");
        const int c = panel_at(l);
        if (c == kNoControl) return 0;
        // A slider takes its value at once and follows the pointer while held; a chip acts when let go on it.
        g_panel_held = c;
        g_panel_hover = c;
        SetCapture(h);
        if (panel_slider(c)) panel_change(c, panel_value_at(c, l));
        panel_frame();
        return 0;
    }
    case WM_LBUTTONUP: {
        const int held = g_panel_held;
        g_panel_held = kNoControl;
        if (GetCapture() == h) ReleaseCapture();
        if (held != kNoControl && !panel_slider(held) && panel_at(l) == held) panel_change(held, 0);
        g_panel_hover = from_touch() ? kNoControl : panel_at(l);
        // Let go: what it changed goes to the settings file.
        panel_save();
        panel_frame();
        // The keyboard back to the game's window: the panel never takes it, another program may have.
        SetForegroundWindow(g_frame);
        return 0;
    }
    case WM_CAPTURECHANGED:
        // Taken away while held: let go where it is, what it changed written.
        if (g_panel_held != kNoControl && reinterpret_cast<HWND>(l) != h) {
            g_panel_held = kNoControl;
            panel_save();
            panel_frame();
        }
        return 0;
    case WM_SETCURSOR:
        SetCursor(cursor(false));
        return TRUE;
    case WM_MOUSEACTIVATE:
        // A press never takes the focus from the game.
        return MA_NOACTIVATE;
    default:
        break;
    }
    return DefWindowProcW(h, msg, w, l);
}

void glass_wish() {
    const int w = area_w(), h = area_h();
    std::vector<glass::Rect> rects;
    // The whole frame for the question, or ahead of it while the X is under the pointer or held, or while the game's
    // first picture is looked for.
    const bool whole = g_asking || (g_bar.up && (g_bar_hover == kQuitChip || g_bar_pressed == kQuitChip)) || g_watch_first;
    if (whole) {
        rects.push_back(glass::Rect{0, 0, w, h});
    } else {
        // The bar's window, down or about to come: the game's width, the bar and its shadow's room.
        if (g_bar.up || g_bar_wanted || g_bar_coming) {
            rects.push_back(glass::Rect{-blur_reach(), -blur_reach(), w + 2 * blur_reach(), bar_height() + px(kRoomBottom) + 2 * blur_reach()});
        }
        // The notice and the counter where their pictures put them (before the first, nothing: it comes bare, then
        // the read for its place).
        if (g_notice_up && g_notice.picture) {
            glass::Rect r = with_reach(g_notice);
            // Its slide's room above its resting place.
            r.y -= px(kSlide);
            r.h += px(kSlide);
            rects.push_back(r);
        }
        if (g_fps_corner && g_reading.shown && g_fps.picture) rects.push_back(with_reach(g_fps));
        // The panel that is open: its glass and its shadow's room under the bar.
        if (g_panel != Panel::kNone) {
            const PanelScale cap;
            const Box panel = panel_box(g_panel);
            rects.push_back(glass::Rect{static_cast<int>(panel.x) - blur_reach(), static_cast<int>(panel.y) - blur_reach(),
                                        static_cast<int>(panel.w) + 2 * blur_reach(), static_cast<int>(panel.h) + 2 * blur_reach()});
        }
        // A piece that moved: its new place too, until its picture there has the frame behind it.
        if (g_notice_up && g_notice.moving) rects.push_back(g_notice.next);
        if (g_fps_corner && g_reading.shown && g_fps.moving) rects.push_back(g_fps.next);
    }
    // Rectangles that touch are read as one.
    for (bool merged = true; merged;) {
        merged = false;
        for (std::size_t i = 0; i < rects.size() && !merged; ++i) {
            for (std::size_t j = i + 1; j < rects.size() && !merged; ++j) {
                const glass::Rect& a = rects[i];
                const glass::Rect& b = rects[j];
                if (a.x <= b.x + b.w && b.x <= a.x + a.w && a.y <= b.y + b.h && b.y <= a.y + a.h) {
                    const int x0 = std::min(a.x, b.x), y0 = std::min(a.y, b.y);
                    rects[i] = glass::Rect{x0, y0, std::max(a.x + a.w, b.x + b.w) - x0, std::max(a.y + a.h, b.y + b.h) - y0};
                    rects.erase(rects.begin() + static_cast<std::ptrdiff_t>(j));
                    merged = true;
                }
            }
        }
    }
    // Each within the game's window, on whole quarters (glass::want does that); none while the window is minimised.
    if (g_minimised_hold) rects.clear();
    glass::want(rects, w, h);
    // The clock runs while anything is wanted, or a piece waits for its glass: quicker while the question waits for
    // its read.
    const UINT every = g_ask_waiting ? kGlassWaitTickMs : kGlassMs;
    if (!rects.empty() && g_clock && (!g_glass_ticking || g_glass_every != every)) {
        g_glass_ticking = true;
        g_glass_every = every;
        SetTimer(g_clock, kGlassTimer, every, nullptr);
    } else if (rects.empty() && g_glass_ticking && g_clock) {
        g_glass_ticking = false;
        KillTimer(g_clock, kGlassTimer);
    }
}

// Whether the read shows the game's picture rather than its black start: one in fifty of its quarter pixels, looked at
// sparsely, brighter than black's noise.
bool picture_in(const std::vector<glass::Shot>& shots) {
    for (const glass::Shot& s : shots) {
        if (s.w <= 0 || s.h <= 0) continue;
        int seen = 0, lit = 0;
        // Every 4th quarter pixel each way: 1 in 16 of them, a few thousand at 4K.
        for (int y = 0; y < s.h; y += 4) {
            for (int x = 0; x < s.w; x += 4) {
                const std::uint8_t* p = s.rgba.data() + (static_cast<std::size_t>(y) * static_cast<std::size_t>(s.w) + static_cast<std::size_t>(x)) * 4;
                ++seen;
                if (std::max({p[0], p[1], p[2]}) > 40) ++lit;
            }
        }
        if (seen && lit * 50 >= seen) return true;
    }
    return false;
}

// The game's first picture is up: the bar comes down for a few seconds so that a player sees where it is, and the
// handle shows after it.
void first_picture(const char* how) {
    if (g_first_picture) return;
    g_first_picture = true;
    g_watch_first = false;
    if (g_clock) KillTimer(g_clock, kWatchTimer);
    char line[160];
    std::snprintf(line, sizeof line, "player: the game's first picture is up (%s)", how);
    note(line);
    glass_wish();
    reveal_for(kBarRevealMs, "the game's first picture");
    handle_update();
}

// Each piece wanted on the screen made again over the new read; the painter keeps what did not change.
void glass_redraw() {
    if (g_bar_wanted || g_bar.up || g_bar_coming) order_bar();
    if (g_notice_up) order_notice();
    if (g_fps_corner && g_reading.shown) counter_place();
}

void glass_tick() {
    // A new read: every piece over it.
    if (glass::take(g_shots_seen, g_shots)) {
        g_shots_at = GetTickCount64();
        // The first one said in the log: the glass has the game's frame behind it from now on.
        static bool said = false;
        if (!said) {
            said = true;
            char line[160];
            std::snprintf(line, sizeof line, "player: glass: the first read of the frame behind the overlay came (%zu rectangles, the first %dx%d)",
                          g_shots->size(), g_shots->empty() ? 0 : (*g_shots)[0].rect.w, g_shots->empty() ? 0 : (*g_shots)[0].rect.h);
            note(line);
        }
        // The game's picture looked for in a read of the whole frame.
        if (g_watch_first && holds(*g_shots, glass::Rect{0, 0, area_w(), area_h()}) && picture_in(*g_shots)) first_picture("the frame is no longer black");
        if (!g_asking) glass_redraw();
    }
    if (g_ask_waiting) {
        const UINT64 waited = GetTickCount64() - g_ask_asked;
        // A read of the whole frame since it was asked (one in flight as it was asked holds less).
        const bool read = glass::generation() != g_ask_after && holds(*g_shots, glass::Rect{0, 0, area_w(), area_h()});
        bool done = false;
        if (g_ask_restoring) {
            // After a minimised window: once the game has drawn its picture again, a read of it that shows more than black
            // (where the frame cannot be read, once it has shown a frame); at most kAskRestoreWaitMs, and not while the
            // window is minimised again, where the question would show nowhere.
            const bool drawn = glass::refused() ? g_hooks.frames && g_hooks.frames().count > g_ask_frames : read && picture_in(*g_shots);
            done = drawn || (waited >= kAskRestoreWaitMs && !IsIconic(g_frame));
        } else {
            // The question is made once a read of the whole frame has come, or bare after the wait.
            done = read || waited >= kAskWaitMs || glass::refused();
        }
        if (done) {
            paint_ask();
            // The clock back to its pace.
            glass_wish();
        }
    }
    // Pieces waiting for their glass past the wait show bare; a piece that moved is asked for again (its read, or the
    // end of the wait).
    if (g_bar_wanted && !g_bar.up) bar_frame();
    if (g_fps_corner && g_reading.shown && (!g_fps.up || g_fps.moving)) counter_place();
    if (g_notice_up && g_notice.moving) order_notice();
}

// The pictures the painter made since the last look, each to its piece.
void take_painted() {
    Painted got[kPieces];
    {
        std::lock_guard<std::mutex> l(g_paint_lock);
        for (int i = 0; i < kPieces; ++i) {
            got[i] = std::move(g_painted[i]);
            g_painted[i] = Painted{};
        }
    }
    if (got[kQuestionPiece].ready && g_asking) {
        take(g_ask, got[kQuestionPiece]);
        show_ask();
    }
    if (got[kBarPiece].ready && (g_bar_wanted || g_bar.up || g_bar_coming)) {
        take(g_bar, got[kBarPiece]);
        if (g_bar_wanted || g_bar.up) bar_frame();
    }
    if (got[kNoticePiece].ready && g_notice_up) {
        if (accept(g_notice, got[kNoticePiece])) {
            const bool placed = g_notice.picture != nullptr;
            take(g_notice, got[kNoticePiece]);
            notice_frame();
            // Its first picture says where it goes: the frame behind it is read for that place from now on.
            if (!placed) glass_wish();
        } else {
            // Its new place read first.
            glass_wish();
        }
    }
    if (got[kCounterPiece].ready && g_fps_corner) {
        if (accept(g_fps, got[kCounterPiece])) {
            const bool placed = g_fps.picture != nullptr;
            take(g_fps, got[kCounterPiece]);
            if (g_reading.shown && (g_fps.up || ready(g_fps))) {
                // Its new picture where the bar has it now (the same place on the screen as the one before it).
                g_fps.down = counter_under_bar(g_fps_corner, g_song_now) ? under_bar(g_fps) : 0;
                show(g_fps);
            }
            if (!placed) glass_wish();
        } else {
            glass_wish();
        }
    }
    if (got[kHandlePiece].ready) {
        take(g_handle, got[kHandlePiece]);
        handle_update();
    }
    if (got[kPanelPiece].ready && g_panel != Panel::kNone) {
        const bool placed = g_panel_shown.picture != nullptr;
        take(g_panel_shown, got[kPanelPiece]);
        panel_frame();
        // Its first picture says where it goes: the frame behind it is read for that place from now on.
        if (!placed) glass_wish();
    }
}

// Every 5 s with the stats on: what the overlay's pictures cost the painter and the UI thread, and how many times a
// thread other than the painter asked for words and was refused (0 in a player that keeps GDI+ to its painter).
void overlay_stats() {
    static std::uint64_t count0 = 0, ns0 = 0, shows0 = 0, show_ns0 = 0;
    const std::uint64_t count = g_paint_count.load(std::memory_order_relaxed), ns = g_paint_ns.load(std::memory_order_relaxed);
    const std::uint64_t most = g_paint_most_ns.exchange(0, std::memory_order_relaxed);
    if (count == count0 && g_show_count == shows0) return;
    char line[360];
    std::snprintf(line, sizeof line,
                  "stats: overlay: %llu pictures made on its painter thread (%.3f ms each, the longest %.3f ms), %llu handed to the windows on the UI thread "
                  "(%.3f ms each, the longest %.3f ms); words asked for off the painter's thread and refused, so far: %u",
                  static_cast<unsigned long long>(count - count0), count > count0 ? static_cast<double>(ns - ns0) / 1e6 / static_cast<double>(count - count0) : 0.0,
                  static_cast<double>(most) / 1e6, static_cast<unsigned long long>(g_show_count - shows0),
                  g_show_count > shows0 ? static_cast<double>(g_show_ns - show_ns0) / 1e6 / static_cast<double>(g_show_count - shows0) : 0.0,
                  static_cast<double>(g_show_most_ns) / 1e6, words_refused());
    note(line);
    count0 = count;
    ns0 = ns;
    shows0 = g_show_count;
    show_ns0 = g_show_ns;
    g_show_most_ns = 0;
}

// The watch for the game's first picture: from the first frame on, the whole frame read until it shows a picture; the
// bar comes down at the latest 20 s after the first frame, or at once where the frame cannot be read.
void watch_first() {
    if (g_first_picture || !g_hooks.frames) return;
    if (g_hooks.frames().count == 0) return;
    const UINT64 now = GetTickCount64();
    if (!g_watch_first) {
        g_watch_first = true;
        g_first_frame_at = now;
        glass_wish();
    }
    if (glass::refused()) first_picture("the frame cannot be read here");
    else if (now - g_first_frame_at >= kWatchMostMs) first_picture("no picture brighter than black in 20 s");
}

// ---- the motion's clock, and what a check reads of a motion (the UI thread's, and a thread of the overlay's own)

// While a piece is on a way, the UI thread steps it once for each refresh of the display, never by a timer's fixed
// pace: a thread of the overlay's own, the stepper, waits for the compositor's next pass (the moment a layered
// window's new place is first seen) and posts the clock a message, at most one in its queue at a time, so that a
// busy UI thread drops steps rather than piling them up. A step only places pictures made before (bar_step,
// notice_frame): it costs the UI thread a call or two and the game's render thread nothing.
std::atomic<bool> g_stepping{false}, g_step_posted{false};
HANDLE g_step_wake = nullptr;
constexpr UINT kStepMessage = WM_APP + 2;
// Where the stepper could not be started: the clock window's own timer steps instead, as often as Windows lets it.
constexpr UINT_PTR kStepTimer = 8;

// A check's trace of the motions (PLAYER_TRACE_MOTION=1): every step said in the log with its time, the rows of the bar
// in sight and where the handle hangs; after each way, the same stretch of time again with nothing moving, to compare
// the game's frames with. Without it, with the player's stats on, one line a way.
bool g_trace_motion = false;

// One way as it is watched: which way, when it began, its steps so far, when the last one was and the longest time
// between two; the game's count of frames at its start and at its last step, and the longest time between two frames.
struct Watched {
    bool on = false, down = false;
    std::int64_t began = 0, last = 0, longest = 0, until = 0;
    int steps = 0;
    FrameCount first, seen;
    long long longest_frame = 0;
};
// The bar's way being watched, and the stretch at rest after it (the trace's).
Watched g_way, g_still;

// A step of a watched stretch at `now`: counted, its time since the last one kept if it is the longest, and the game's
// frames since then looked at.
void watch_step(Watched& w, std::int64_t now) {
    ++w.steps;
    // The first step has none before it to be apart from.
    if (w.steps > 1) w.longest = std::max(w.longest, now - w.last);
    w.last = now;
    if (!g_hooks.frames) return;
    const FrameCount count = g_hooks.frames();
    if (count.count > w.seen.count) {
        // The time between the frames shown since the last look, each (one frame as a rule; the mean of several).
        w.longest_frame = std::max(w.longest_frame, (count.ns - w.seen.ns) / static_cast<long long>(count.count - w.seen.count));
        w.seen = count;
    }
}

// A watched stretch begun at `now`: the game's count of frames as it is then.
void watch_begin(Watched& w, std::int64_t now, bool down) {
    w = Watched{};
    w.on = true;
    w.down = down;
    w.began = w.last = now;
    if (g_hooks.frames) w.first = w.seen = g_hooks.frames();
}

// What a watched stretch came to, as the end of a log line: its steps and how far apart they were, and the game's
// frames meanwhile and how far apart those were.
std::string watch_said(const Watched& w, std::int64_t now) {
    const double ms = static_cast<double>(now - w.began) / 1e6;
    const unsigned long long frames = w.seen.count - w.first.count;
    char line[240];
    std::snprintf(line, sizeof line,
                  "%d steps in %.1f ms, %.2f ms apart (the longest %.2f ms); the game showed %llu frames meanwhile, %.2f ms apart (the longest %.2f ms)",
                  w.steps, ms, w.steps > 1 ? ms / (w.steps - 1) : 0.0, static_cast<double>(w.longest) / 1e6, frames,
                  frames ? static_cast<double>(w.seen.ns - w.first.ns) / 1e6 / static_cast<double>(frames) : 0.0, static_cast<double>(w.longest_frame) / 1e6);
    return line;
}

void trace_settled(std::int64_t now);

void trace_pull() {
    if (!g_trace_motion) return;
    char line[160];
    std::snprintf(line, sizeof line, "player: motion: pulled: the bar at %.3f, %d of %d rows in sight, %d cut", static_cast<double>(g_pull_place),
                  bar_in_sight(), g_bar.rows, g_bar.cut);
    note(line);
}

// A step of the bar's way `way`, for the trace and the stats: a new way watched from its first step (one cut short by
// a turn back is said as it is), and with the trace on, the step said.
void trace_step(const Slide& way, std::int64_t now, float place, int rows) {
    if (!g_trace_motion && !g_hooks.stats) return;
    // At rest with nothing watched: no way to tell of.
    if (!way.moving(now) && !g_way.on) return;
    if (g_way.on && g_way.began != way.began) {
        // Turned back midway: the way so far, then the new one from here.
        note(("player: motion: the bar turned back on its way " + std::string(g_way.down ? "down" : "up") + " after " + watch_said(g_way, now)).c_str());
        g_way.on = false;
    }
    if (!g_way.on) watch_begin(g_way, way.began, way.to > way.from);
    watch_step(g_way, now);
    if (!g_trace_motion) return;
    char line[240];
    std::snprintf(line, sizeof line,
                  "player: motion: step %d at %.2f ms: the bar at %.3f, %d of %d rows; the handle %s, %d down, %d cut, opacity %d; the top pieces %d down",
                  g_way.steps, static_cast<double>(now - g_way.began) / 1e6, static_cast<double>(place), rows, g_bar.rows, g_handle.up ? "up" : "hidden",
                  g_handle.down, g_handle.cut, g_handle.up ? g_handle.alpha : 0, bar_in_sight());
    note(line);
}

// The bar's way is over at `now`: said in a line; with the trace on, the same stretch of time is then watched with
// nothing moving, for the game's frames to be compared.
void trace_settled(std::int64_t now) {
    if (!g_way.on) return;
    g_way.on = false;
    note(("player: motion: the bar " + std::string(g_way.down ? "came down: " : "went up: ") + watch_said(g_way, now)).c_str());
    if (!g_trace_motion) return;
    watch_begin(g_still, now, g_way.down);
    g_still.until = now + (now - g_way.began);
}

// The bar was put away at once at `now` (the window minimised) with a way under way: that way is said as cut short.
void trace_cut(std::int64_t now) {
    if (!g_way.on) return;
    g_way.on = false;
    note(("player: motion: the bar was put away on its way " + std::string(g_way.down ? "down" : "up") + " after " + watch_said(g_way, now)).c_str());
}

// The stepper started (or kept going): from now on a step comes with each refresh, until nothing moves any more.
void motion_start() {
    if (!g_clock) return;
    if (!g_step_wake) {
        // No stepper: the clock window's timer steps.
        SetTimer(g_clock, kStepTimer, USER_TIMER_MINIMUM, nullptr);
        return;
    }
    if (!g_stepping.exchange(true, std::memory_order_acq_rel)) SetEvent(g_step_wake);
}

// One step, on the UI thread: everything on a way placed where it is now; with nothing left on a way, the stepper rests.
void motion_step() {
    // The bar, with the handle and the pieces at the top. On its way up with the pointer come back onto what is left
    // of it, it turns back from where it is (bar_frame sees the pointer); else its next step.
    if (g_bar.up && g_slide.to <= 0.0f && g_slide.moving(now_ns()) && pointer_on_bar()) bar_frame();
    else bar_step();
    // The notice's own slide in and fade out.
    if (g_notice_up && g_notice_stepping) notice_frame();
    const std::int64_t now = now_ns();
    if (g_still.on) {
        // The trace's stretch at rest after a way: steps that move nothing, the game's frames watched as during the way.
        watch_step(g_still, now);
        if (now >= g_still.until || g_slide.moving(now)) {
            g_still.on = false;
            note(("player: motion: at rest after it, nothing moving: " + watch_said(g_still, now)).c_str());
        }
    }
    // The bar on a way until a step has settled it (not by the clock alone: its way's end may fall between a step and
    // this look, and the step that settles it must still come).
    if (g_bar_on_way || (g_notice_up && g_notice_stepping) || g_still.on) return;
    // Nothing on a way: no more steps until a way begins.
    g_stepping.store(false, std::memory_order_release);
    KillTimer(g_clock, kStepTimer);
}

// The stepper's thread: asleep until a way begins, then a message to the clock at each refresh until none is left.
void stepper_loop() {
    // The compositor's wait for its next pass, looked up in System32 rather than linked (the player starts wherever
    // it did, as with the title bar's colours).
    using Flush = HRESULT(WINAPI*)();
    Flush flush = nullptr;
    if (HMODULE dwm = LoadLibraryExW(L"dwmapi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32)) flush = reinterpret_cast<Flush>(GetProcAddress(dwm, "DwmFlush"));
    // A timer finer than the system's tick, for where the compositor gives no pace.
    HANDLE timer = CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
    for (;;) {
        WaitForSingleObject(g_step_wake, INFINITE);
        // The waits in a row that came back at once: three, and the compositor is taken not to wait at all here.
        int quick = 0;
        while (g_stepping.load(std::memory_order_acquire)) {
            const std::int64_t before = now_ns();
            if (flush && quick < 3 && SUCCEEDED(flush())) {
                // Back within half a millisecond: just before a pass, once; again and again, no wait at all.
                quick = now_ns() - before < 500000 ? quick + 1 : 0;
            } else {
                // No pace from the compositor: the display's own interval as the window knows it (a sixtieth of a
                // second where it does not), on the finer timer or, without one, by the system's sleep.
                std::int64_t interval = g_hooks.refresh_ns ? g_hooks.refresh_ns() : 0;
                if (interval <= 0) interval = 16666667;
                LARGE_INTEGER due;
                // Relative, in 100 ns units.
                due.QuadPart = -std::max<long long>(1, interval / 100);
                if (timer && SetWaitableTimer(timer, &due, 0, nullptr, nullptr, FALSE)) WaitForSingleObject(timer, 100);
                else Sleep(static_cast<DWORD>(std::max<std::int64_t>(1, interval / 1000000)));
            }
            // One step in the UI thread's queue at a time.
            if (!g_step_posted.exchange(true, std::memory_order_acq_rel)) PostMessageW(g_clock, kStepMessage, 0, 0);
        }
    }
}

LRESULT CALLBACK clock_proc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    if (msg == WM_TIMER && w == kGlassTimer) {
        glass_tick();
        return 0;
    }
    if (msg == WM_TIMER && w == kWatchTimer) {
        watch_first();
        return 0;
    }
    if (msg == WM_TIMER && w == kStatsTimer) {
        overlay_stats();
        return 0;
    }
    if (msg == kPaintedMessage) {
        take_painted();
        return 0;
    }
    if (msg == kStepMessage || (msg == WM_TIMER && w == kStepTimer)) {
        // The stepper may post its next one from now on.
        g_step_posted.store(false, std::memory_order_release);
        motion_step();
        return 0;
    }
    return DefWindowProcW(h, msg, w, l);
}

// ---- the cursor

// The pointer over the game: a dart, its tip the hot spot, in the logo's look: the left face chrome (a silver that darkens
// downwards), the right face the lime of its Q, a dark rim around both that keeps it seen on the game's light and green
// parts, and a soft shadow under it. Pressed (the mouse's finger down on the game), both faces turn lime and the dart is a
// little smaller, as if pressed into the screen. Drawn for a canvas of `size` pixels (32 at 96 dpi).
HCURSOR make_cursor(int size, bool pressed) {
    const float k = size / 32.0f;
    // The dart at 32 pixels: symmetric along its axis (the tip, a wing either side, the notch between them on the axis),
    // leaned 22.5 degrees so that its left edge stands upright, as a pointer's does.
    const float h = pressed ? 20.0f : 22.0f, half = pressed ? 7.8f : 8.6f, notch = pressed ? 5.6f : 6.2f;
    const float lean = 22.5f * 3.14159265f / 180.0f, tip = 3.2f;
    auto at = [&](float x, float y) {
        return PointF((x * std::cos(lean) + y * std::sin(lean) + tip) * k, (-x * std::sin(lean) + y * std::cos(lean) + tip) * k);
    };
    const PointF t = at(0, 0), left = at(-half, h), mid = at(0, h - notch), right = at(half, h);
    const PointF dart[] = {t, left, mid, right};
    const PointF left_face[] = {t, left, mid}, right_face[] = {t, mid, right};
    const float top = t.Y, bottom = std::max(left.Y, right.Y);
    Canvas c(size, size);
    {
        auto bmp = c.surface();
        Graphics g(bmp.get());
        g.SetSmoothingMode(SmoothingModeAntiAlias);
        g.SetPixelOffsetMode(PixelOffsetModeHalf);
        // The shadow: the dart a little down and to the right, soft at its edge.
        GraphicsPath shadow;
        shadow.AddPolygon(dart, 4);
        Matrix down;
        down.Translate(1.0f * k, 1.6f * k);
        shadow.Transform(&down);
        Pen soft(Color(40, 0, 0, 0), 2.4f * k);
        soft.SetLineJoin(LineJoinRound);
        g.DrawPath(&soft, &shadow);
        SolidBrush shade(Color(90, 0, 0, 0));
        g.FillPath(&shade, &shadow);
        // The rim: wider than what the faces leave of it, a thin dark line outside them.
        GraphicsPath outline;
        outline.AddPolygon(dart, 4);
        Pen rim(Color(255, 7, 9, 12), 3.2f * k);
        rim.SetLineJoin(LineJoinRound);
        g.DrawPath(&rim, &outline);
        // The faces, each a gradient from the tip's height to the wings'.
        const PointF from(0, top), to(0, bottom + 0.01f);
        LinearGradientBrush chrome(from, to, pressed ? Color(255, 214, 255, 160) : Color(255, 250, 252, 255),
                                   pressed ? Color(255, 150, 240, 70) : Color(255, 150, 160, 172));
        LinearGradientBrush lime(from, to, pressed ? Color(255, 120, 215, 50) : Color(255, 165, 250, 85),
                                 pressed ? Color(255, 60, 150, 22) : Color(255, 80, 175, 28));
        chrome.SetWrapMode(WrapModeTileFlipXY);
        lime.SetWrapMode(WrapModeTileFlipXY);
        g.FillPolygon(&chrome, left_face, 3);
        g.FillPolygon(&lime, right_face, 3);
    }
    // CreateIconIndirect wants its bitmaps out of any device context.
    SelectObject(c.dc, c.old);
    std::vector<BYTE> zeros(static_cast<std::size_t>((size + 15) / 16 * 2 * size), 0);
    HBITMAP mask = CreateBitmap(size, size, 1, 1, zeros.data());
    // The hot spot: the dart's tip.
    const auto hot = static_cast<DWORD>(std::lround(tip * k));
    ICONINFO info{FALSE, hot, hot, mask, c.bitmap};
    HCURSOR cursor = CreateIconIndirect(&info);
    DeleteObject(mask);
    // Without one (Windows refused it), Windows' own arrow: a pointer all the same.
    return cursor ? cursor : LoadCursorA(nullptr, IDC_ARROW);
}

}  // namespace

void start(HWND frame, HWND game, const Hooks& hooks, bool korean) {
    g_frame = frame;
    g_game = game;
    g_hooks = hooks;
    g_korean = korean;
    // A thread that asks for words and is not the painter is told once in the player's log (overlay_glass.h).
    words_log(hooks.log);
    GdiplusStartupInput input;
    GdiplusStartup(&g_gdiplus, &input, nullptr);
    // The player's own faces and the wordmark's pictures, from its folder (Windows' own faces, and the name in words,
    // where they are not there), before the painter draws with them.
    const bool own_faces = load_fonts();
    load_art();
    // Which face the words are drawn in, said once: a log shows at a glance a player whose own faces did not load.
    {
        char line[200];
        std::snprintf(line, sizeof line, "player: the overlay's words are drawn in %s%s", words_face(Weight::kRegular, g_korean).c_str(),
                      own_faces ? "" : " (Windows' own: no Pretendard in fonts beside the player)");
        note(line);
    }
    // The notice, the frame counter and the handle let clicks through to the game; the bar and the question take
    // theirs. The counter first, so that the windows made after it are above it; the handle after the bar, above it:
    // on the bar's way it hangs from the bar's foot, over the bar's shadow, never under it; the question above all.
    g_fps.window = make_window(L"OpenDMTQFrameCounter", fps_proc, true);
    g_notice.window = make_window(L"OpenDMTQNotice", notice_proc, true);
    g_bar.window = make_window(L"OpenDMTQBar", bar_proc, false);
    // The panels' window above the notice and the counter, under the handle and the question.
    g_panel_shown.window = make_window(L"OpenDMTQPanel", panel_proc, false);
    g_handle.window = make_window(L"OpenDMTQBarHandle", handle_proc, true);
    g_ask.window = make_window(L"OpenDMTQQuestion", ask_proc, false);
    // The glass's clock: a window for messages alone, never on the screen.
    WNDCLASSEXW c{};
    c.cbSize = sizeof c;
    c.lpfnWndProc = clock_proc;
    c.hInstance = GetModuleHandleW(nullptr);
    c.lpszClassName = L"OpenDMTQGlassClock";
    RegisterClassExW(&c);
    g_clock = CreateWindowExW(0, c.lpszClassName, L"", 0, 0, 0, 0, 0, HWND_MESSAGE, nullptr, c.hInstance, nullptr);
    // The painter, for the player's life.
    std::thread(painter_loop).detach();
    // The stepper, likewise: asleep until something is on a way.
    g_step_wake = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    if (g_step_wake) std::thread(stepper_loop).detach();
    // A check's trace of the motions.
    if (const char* trace = std::getenv("PLAYER_TRACE_MOTION")) g_trace_motion = *trace && *trace != '0';
    // The game's first picture looked for from its first frame.
    if (g_clock) SetTimer(g_clock, kWatchTimer, kWatchMs, nullptr);
    // What the pictures cost, every five seconds, with the stats on.
    if (g_clock && g_hooks.stats) SetTimer(g_clock, kStatsTimer, 5000, nullptr);
}

std::vector<HWND> pressed_windows() { return {g_bar.window, g_panel_shown.window, g_ask.window}; }

bool press_bar_button(int which) {
    if (!g_bar.window || !g_bar.up || which < kQuitChip || which > kPictureChip) return false;
    // The button's middle in the bar's window, where the bar's way has it now (its picture's rows cut above the edge).
    const RectF r = chip_rect(which, area_w());
    const int x = static_cast<int>(r.X + r.Width / 2), y = static_cast<int>(r.Y + r.Height / 2) - g_bar.cut;
    PostMessageW(g_bar.window, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(x, y));
    PostMessageW(g_bar.window, WM_LBUTTONUP, 0, MAKELPARAM(x, y));
    return true;
}

void notice(const std::string& text, bool live) {
    if (!g_notice.window) return;
    // For a few seconds, over the one that stays if one is up (which comes back after it: notice_gone).
    start_notice(text, live, false);
}

void hold_notice(const std::string& text) {
    if (!g_notice.window) return;
    g_notice_hold = text;
    if (text.empty()) {
        // Let go while it is up: it fades from now, as a notice does at the end of its seconds (at once before it has
        // shown at all).
        if (g_notice_up && g_notice_stays) {
            g_notice_stays = false;
            if (!g_notice_shown) {
                notice_gone();
                return;
            }
            const float slide = animations() ? kSlideMs : 0.0f;
            g_notice_shown = now_ns() - static_cast<std::int64_t>((slide + kStayMs) * 1e6f);
            notice_frame();
        }
        return;
    }
    // A notice for a few seconds is up: the one that stays comes once it has gone (notice_gone).
    if (g_notice_up && !g_notice_stays) return;
    // Up already with these words: it stays as it is.
    if (g_notice_up && g_notice_text == text) return;
    start_notice(text, false, true);
}

void pointer_moved(int x, int y, bool pressed) {
    g_pointer_down = pressed;
    // The handle lights while the pointer is on its reach with no button down, and goes back as it leaves.
    if (g_handle.up && (on_handle(x, y) && !pressed) != g_handle_lit) handle_update();
    // A move message to where the pointer already was (Windows sends some after a click) is no move: a rest only counts
    // when the pointer came to it by moving.
    const bool moved = x != g_moved_x || y != g_moved_y;
    g_moved_x = x;
    g_moved_y = y;
    // Not while the mouse plays (its button down), not over the question, and only at the very top edge of the game
    // (within 4 pixels at 720 lines) or on the handle: the game's own controls under the bar's place stay the game's
    // while they are used.
    if (!g_bar.window || asking() || pressed) {
        rest_cancel();
        return;
    }
    if (!moved) return;
    // A mouse's move: the pointer is the mouse's again.
    g_bar_by_touch = false;
    const bool edge = y < std::max(1, px(4));
    const bool handle = g_handle.up && on_handle(x, y);
    if (!edge && !handle) {
        // Moved away from the edge and the handle: no rest there.
        if (g_rest_armed) rest_cancel();
        return;
    }
    // Down already: it stays. Else the pointer waits a moment, and the bar comes only if it rests there then, with the
    // game quiet (no press) for kQuietMs.
    if (g_bar.up) {
        reveal(kBarStayMs, nullptr);
    } else {
        g_bar_why = handle ? "the pointer on the handle" : "the pointer at the top edge";
        g_rest_armed = true;
        SetTimer(g_bar.window, kBarEdgeTimer, kBarEdgeMs, nullptr);
        // The frame behind the bar read during the wait, and its picture made meanwhile.
        if (!g_bar_coming) {
            g_bar_coming = true;
            glass_wish();
            order_bar();
        }
    }
}

void game_pressed(bool down) {
    // A press on the game outside the open panel closes it, as a press outside any open menu does, and takes the keys back;
    // the game has the press all the same.
    if (down) {
        panel_close("a press on the game");
        keys_end("a press on the game");
    }
    // A press or a release on the game: the game is played, and no rest at the edge or on the handle brings the bar
    // until the pointer moves there again with the game quiet.
    g_game_down = down;
    g_game_pressed = GetTickCount64();
    rest_cancel();
}

bool game_quiet() { return !g_game_down && GetTickCount64() - g_game_pressed >= kQuietMs; }

void show_bar() {
    if (!g_bar.window || asking()) return;
    // A finger has no pointer that stays on the bar: whole for a few seconds, then fading.
    g_bar_by_touch = true;
    reveal(kBarTouchStayMs, "a finger from the top edge");
}

Zone press_zone(int x, int y) { return zone_at(x, y, area_h(), g_handle.up, on_handle(x, y)); }

void open_bar(bool by_touch, const char* why) {
    if (!g_bar.window || asking()) return;
    if (by_touch) {
        // A finger has no pointer that stays on the bar: whole for a few seconds, then up.
        g_bar_by_touch = true;
        reveal(kBarTouchStayMs, why);
    } else {
        // The mouse: down while the pointer is on it, and a moment after it leaves.
        g_bar_by_touch = false;
        reveal(kBarStayMs, why);
    }
}

void pull_to(float place, bool by_touch) {
    if (!g_bar.window || asking()) return;
    if (!g_pull) {
        // The pull's start: the bar wanted from now on (the frame behind it read), its picture asked for.
        g_pull = true;
        if (!g_bar.up) g_bar_why = by_touch ? "a finger pulled it down" : "the mouse pulled it down";
        rest_cancel();
    }
    g_bar_by_touch = by_touch;
    g_pull_place = place;
    bar_frame();
}

void pull_end(bool open, bool by_touch) {
    if (!g_pull) return;
    g_pull = false;
    const UINT64 now = GetTickCount64();
    g_bar_by_touch = by_touch;
    if (open) {
        // Down from where the pull left it: a finger's few seconds, or while the mouse's pointer stays on it.
        g_bar_since = now;
        g_bar_stay = by_touch ? kBarTouchStayMs : kBarStayMs;
    } else {
        // Back up from where the pull left it, whatever the pointer does meanwhile (it is on the bar's part in sight).
        g_bar_since = 0;
        g_bar_stay = 0;
        g_bar_reveal_until = 0;
        g_bar_by_touch = true;
    }
    if (g_hooks.log) {
        char line[96];
        std::snprintf(line, sizeof line, "player: the bar let go at %.0f %% out: %s", static_cast<double>(g_pull_place) * 100.0, open ? "down" : "back up");
        g_hooks.log(line);
    }
    bar_frame();
}

bool asking() { return g_ask.window && g_asking; }

void ask_quit() {
    if (!g_ask.window || g_asking) return;
    // The panel and the keys' choice go before the question comes over the game.
    panel_close("the question before quitting");
    keys_end("the question before quitting");
    g_asking = true;
    // The keys pressed on the game let go now, while the game may still go on for a few frames before it is held.
    if (g_hooks.question) g_hooks.question();
    // Mid-song or not, as it is asked: the song's line comes only with a song's record at stake (keyboard play's hook says;
    // where it cannot, no song is known to go on and the line stays out). Fixed for the question's life: the game holds
    // still once it is up.
    g_ask_song = g_hooks.song && ask_mid_song(g_hooks.song());
    // Keep playing chosen first, so that Enter at once goes on; nothing lit until the pointer moves over it.
    g_choice = kKeep;
    g_ask_hover = kNone;
    g_ask_pressed = kNone;
    // Over a minimised window it would show nowhere, and the game drew nothing while it was held there: the window
    // comes back first, and the game goes on until it has drawn its picture again (a frame or a few; mid-song on its own
    // pause screen, where the song waits), then holds, and the question shows over that picture.
    g_ask_restoring = IsIconic(g_frame) || g_minimised_hold;
    g_ask_frames = g_hooks.frames ? g_hooks.frames().count : 0;
    // A read of the whole frame the X had made ahead (under the pointer a moment ago) is taken at once; else one is
    // asked for now, and the question is made when it comes (a few frames) or bare after kAskWaitMs. The game goes on
    // meanwhile, so that the read has a frame to read. After a minimised window no read is fresh: the game drew nothing.
    if (glass::take(g_shots_seen, g_shots)) g_shots_at = GetTickCount64();
    const bool fresh = !g_ask_restoring && holds(*g_shots, glass::Rect{0, 0, area_w(), area_h()}) && GetTickCount64() - g_shots_at < kAskFreshMs;
    // Where the frame cannot be read there is no read to wait for, but after a minimised window still a frame.
    g_ask_waiting = !fresh && (g_ask_restoring || !glass::refused());
    g_ask_ahead = fresh;
    g_ask_after = glass::generation();
    g_ask_asked = GetTickCount64();
    // The bar goes up from where it is (its chips take no press meanwhile); one only wanted so far never comes.
    bar_frame();
    handle_update();
    // Back from minimised: the window lets the game go on as it comes back (minimised(false)), the question waiting.
    if (IsIconic(g_frame)) ShowWindow(g_frame, SW_RESTORE);
    glass_wish();
    if (!g_ask_waiting) paint_ask();
}

void minimised(bool now) {
    if (now) {
        // Minimised mid-song: the game holds still as a phone's does when its owner leaves it; the bar goes with it.
        g_minimised_hold = true;
        hide_bar();
    } else {
        // Back: the game goes on (to its own pause screen mid-song), unless the question is up.
        g_minimised_hold = false;
        // Back while the question waits for the game's picture (asked over the minimised window, or minimised again
        // meanwhile): its wait, and the frames it waits for, from now.
        if (g_asking && g_ask_waiting && g_ask_restoring) {
            g_ask_asked = GetTickCount64();
            g_ask_after = glass::generation();
            g_ask_frames = g_hooks.frames ? g_hooks.frames().count : 0;
        }
    }
    update_hold();
    glass_wish();
}

bool ask_key(UINT vk) {
    if (!asking()) return false;
    if (vk == VK_LEFT || vk == VK_RIGHT || vk == VK_TAB) {
        // Two buttons side by side: each of these keys moves the choice to the other.
        g_choice = g_choice == kKeep ? kQuit : kKeep;
        draw_ask();
    } else if (vk == VK_RETURN) {
        answer(g_choice == kQuit);
    } else if (vk == VK_ESCAPE) {
        // Esc is keep playing, as the thin X is.
        answer(false);
    }
    // Every other key waits while the question is up.
    return true;
}

bool key(UINT vk, bool shift, bool repeat) {
    if (!g_bar.window || asking()) return false;
    if (vk == VK_F10) {
        // To the bar, or into the panel that is open; again, and all of it goes.
        if (repeat) return true;
        if (g_keys) {
            panel_close("F10");
            keys_end("F10");
            return true;
        }
        g_keys = true;
        note("player: the keys are the bar's now, by F10");
        if (g_hooks.keys) g_hooks.keys();
        g_bar_by_touch = false;
        rest_cancel();
        if (!g_bar.up) g_bar_why = "F10";
        if (g_panel != Panel::kNone) keyed(kNone, row_start(key_rows(g_panel).front()));
        else keyed(kChips[0], kNoControl);
        return true;
    }
    if (!g_keys) {
        // A panel the pointer opened: Esc closes it; every other key is the game's.
        if (vk != VK_ESCAPE || g_panel == Panel::kNone) return false;
        if (!repeat) panel_close("Esc");
        return true;
    }
    // The ones that mean something here; the others (a lane's, a letter) stay the game's.
    const bool moves = vk == VK_LEFT || vk == VK_RIGHT || vk == VK_UP || vk == VK_DOWN || vk == VK_TAB || vk == VK_PRIOR || vk == VK_NEXT || vk == VK_HOME || vk == VK_END;
    const bool acts = vk == VK_RETURN || vk == VK_SPACE || vk == VK_ESCAPE;
    if (!moves && !acts) return false;
    // Held, the first go on; the second act once a press.
    if (acts && repeat) return true;
    if (g_panel_keyed != kNoControl) key_in_panel(vk, shift);
    else key_on_bar(vk, shift);
    return true;
}

bool keys() { return g_keys; }

void keys_gone() { keys_end("the game's window lost the keyboard"); }

void place() {
    // The question over the game's area as it is now: made again for a new size, moved with the window.
    if (asking() && !g_ask_waiting) {
        if (g_ask.up) show(g_ask);
        draw_ask();
    }
    // The bar across the game's top at its new width, if it is down, and the panel hanging from it.
    if (g_bar.up || g_bar_wanted) bar_frame();
    if (g_panel != Panel::kNone) {
        panel_frame();
        glass_wish();
    }
    if (g_notice_up) notice_frame();
    // The frame counter in its corner, at the new scale (a move counts nothing: its numbers stay its timer's).
    counter_place();
    handle_update();
    // The frame behind them, where they are now.
    glass_wish();
}

void switched() {
    // The bar comes down for a few seconds after a switch, its chip the other way, so that a player sees where it went
    // (whatever the pointer does meanwhile: one that leaves the bar after the chip's click does not take it up sooner);
    // not before the game's first picture (the start switches to full screen before anything shows).
    if (!g_first_picture) return;
    reveal_for(kBarRevealMs, full_screen() ? "full screen" : "a window");
}

void show_fps(int corner) {
    if (!g_fps.window || corner <= 0 || corner > 4 || !g_hooks.frames) return;
    g_fps_corner = corner;
    // Hidden until the game's first frame, then measured: looked at ten times a second until then.
    fps_look_now();
}

HCURSOR cursor(bool pressed) {
    static std::map<std::pair<int, bool>, HCURSOR> made;
    // Windows' own cursor size at this scale: 32 pixels at 96 dpi, 48 at 150 % (Windows' scale alone, as its own
    // pointer's).
    const int size = std::max(32, static_cast<int>(std::lround(32 * window_dpi())));
    HCURSOR& c = made[{size, pressed}];
    if (!c) c = make_cursor(size, pressed);
    return c;
}

#ifdef OVERLAY_TEST_HOOKS
namespace {

// A PNG of a premultiplied picture, with its own alpha, times `opacity` (its window's, 255: none).
void save_png(Canvas& c, const std::wstring& path, BYTE opacity = 255) {
    CLSID png{0x557cf406, 0x1a04, 0x11d3, {0x9a, 0x73, 0x00, 0x00, 0xf8, 0x1e, 0xf3, 0x2e}};
    std::unique_ptr<Canvas> faded;
    Canvas* from = &c;
    if (opacity != 255 && c.bits) {
        // The window's opacity on every byte of the premultiplied picture, as UpdateLayeredWindow lays it over the game.
        faded = std::make_unique<Canvas>(c.w, c.h);
        if (faded->bits) {
            const auto* src = static_cast<const std::uint8_t*>(c.bits);
            auto* dst = static_cast<std::uint8_t*>(faded->bits);
            for (std::size_t i = 0; i < static_cast<std::size_t>(c.w) * static_cast<std::size_t>(c.h) * 4; ++i) {
                dst[i] = static_cast<std::uint8_t>((src[i] * opacity + 127) / 255);
            }
            from = faded.get();
        }
    }
    Bitmap out(from->w, from->h, PixelFormat32bppARGB);
    Graphics g(&out);
    g.Clear(Color(0, 0, 0, 0));
    g.SetCompositingMode(CompositingModeSourceCopy);
    auto picture = from->surface();
    g.DrawImage(picture.get(), 0, 0, from->w, from->h);
    out.Save(path.c_str(), &png, nullptr);
}

// How long the painter takes to make a piece's picture over a new frame behind it (the frame's blur and tint, the
// glass, its words over it), in milliseconds, the mean of a few: "time <name> <ms>" in the layout file.
void time_line(FILE* out, const char* name, Paint& p, const std::vector<glass::Shot>& shots) {
    LARGE_INTEGER f{}, a{}, b{};
    QueryPerformanceFrequency(&f);
    constexpr int kRuns = 5;
    QueryPerformanceCounter(&a);
    for (int i = 0; i < kRuns; ++i) {
        // As if a new read had come: the frame behind blurred again and the picture made again.
        p.have_backdrop = false;
        p.backdrop_from = 0;
        p.drawn_serial = -1;
        paint_draw(p, shots);
    }
    QueryPerformanceCounter(&b);
    if (out) std::fprintf(out, "time %s %.3f\n", name, static_cast<double>(b.QuadPart - a.QuadPart) * 1000.0 / static_cast<double>(f.QuadPart) / kRuns);
}

// A name of ASCII letters from wide to narrow.
std::string narrow_ascii(const std::wstring& s) {
    std::string out;
    for (wchar_t c : s) out += static_cast<char>(c);
    return out;
}

// The game's frame as the probe has it: RGBA bytes, top row first, the game's area's size.
std::vector<std::uint8_t> g_test_frame;
int g_test_frame_w = 0, g_test_frame_h = 0;

// What the render thread would read of the frame, as a read of the whole frame: at a quarter of its size as its blit
// makes it (glass_capture.cpp's read: a pass to half the size then one to a quarter, each a linear filter at exactly
// half, so that each quarter pixel is the mean of its 4 by 4). Every wanted rectangle starts on the window's multiples
// of 4, so one read of the whole frame holds the same pixels as the pieces' own reads would: the probe reads that one.
std::shared_ptr<const std::vector<glass::Shot>> test_read() {
    const int w = g_test_frame_w, h = g_test_frame_h;
    const glass::Rect r = glass::aligned(glass::Rect{0, 0, w, h}, 0, w, h);
    auto shots = std::make_shared<std::vector<glass::Shot>>();
    glass::Shot s;
    s.rect = r;
    s.w = r.w / 4;
    s.h = r.h / 4;
    s.rgba.resize(static_cast<std::size_t>(s.w) * static_cast<std::size_t>(s.h) * 4);
    for (int j = 0; j < s.h; ++j) {
        for (int i = 0; i < s.w; ++i) {
            for (int c = 0; c < 4; ++c) {
                // The half pass: each half pixel the mean of its 2 by 2 (rounded as a GPU's 8-bit target keeps it),
                // then the quarter pass the mean of 2 by 2 of those.
                int halves[4];
                for (int hy = 0; hy < 2; ++hy) {
                    for (int hx = 0; hx < 2; ++hx) {
                        int sum = 0;
                        for (int dy = 0; dy < 2; ++dy) {
                            for (int dx = 0; dx < 2; ++dx) {
                                const int x = std::min(w - 1, r.x + i * 4 + hx * 2 + dx), y = std::min(h - 1, r.y + j * 4 + hy * 2 + dy);
                                sum += g_test_frame[(static_cast<std::size_t>(y) * static_cast<std::size_t>(w) + static_cast<std::size_t>(x)) * 4 +
                                                    static_cast<std::size_t>(c)];
                            }
                        }
                        halves[hy * 2 + hx] = (sum + 2) / 4;
                    }
                }
                s.rgba[(static_cast<std::size_t>(j) * static_cast<std::size_t>(s.w) + static_cast<std::size_t>(i)) * 4 + static_cast<std::size_t>(c)] =
                    static_cast<std::uint8_t>((halves[0] + halves[1] + halves[2] + halves[3] + 2) / 4);
            }
        }
    }
    shots->push_back(std::move(s));
    return shots;
}

// The game's frame from a PNG into the probe's copy of it; false (and a word on stderr) when it is not there or not of
// the game's area's size.
bool test_frame(const std::wstring& frame_png) {
    Bitmap frame(frame_png.c_str());
    if (frame.GetLastStatus() != Ok || static_cast<int>(frame.GetWidth()) != area_w() || static_cast<int>(frame.GetHeight()) != area_h()) {
        std::fprintf(stderr, "probe: the frame is not there or not the game area's size (%dx%d)\n", area_w(), area_h());
        return false;
    }
    g_test_frame_w = area_w();
    g_test_frame_h = area_h();
    g_test_frame.assign(static_cast<std::size_t>(g_test_frame_w) * static_cast<std::size_t>(g_test_frame_h) * 4, 0);
    BitmapData data{};
    Rect all(0, 0, g_test_frame_w, g_test_frame_h);
    if (frame.LockBits(&all, ImageLockModeRead, PixelFormat32bppARGB, &data) != Ok) return false;
    for (int y = 0; y < g_test_frame_h; ++y) {
        const auto* row = static_cast<const std::uint8_t*>(data.Scan0) + static_cast<std::ptrdiff_t>(y) * data.Stride;
        for (int x = 0; x < g_test_frame_w; ++x) {
            // BGRA as GDI+ holds it, to the RGBA a read gives.
            std::uint8_t* q = g_test_frame.data() + (static_cast<std::size_t>(y) * static_cast<std::size_t>(g_test_frame_w) + static_cast<std::size_t>(x)) * 4;
            q[0] = row[x * 4 + 2];
            q[1] = row[x * 4 + 1];
            q[2] = row[x * 4 + 0];
            q[3] = 255;
        }
    }
    frame.UnlockBits(&data);
    return true;
}

// A piece's picture laid over a copy of the game's frame (RGBA, w by h) as its window lies over the game: its top left
// at (x, y) of the game's area, without its top `cut` rows, at `alpha` as a whole (what show() asks of the window).
void lay_over(std::vector<std::uint8_t>& rgba, int w, int h, const Canvas& picture, int x, int y, int cut, BYTE alpha) {
    const auto* from = static_cast<const std::uint8_t*>(picture.bits);
    for (int row = std::max(0, cut); row < picture.h; ++row) {
        // The picture's row `cut` is the window's first.
        const int ty = y + row - cut;
        if (ty < 0 || ty >= h) continue;
        for (int col = 0; col < picture.w; ++col) {
            const int tx = x + col;
            if (tx < 0 || tx >= w) continue;
            // Premultiplied BGRA, as the window takes it: over the frame, times the window's opacity.
            const std::uint8_t* p = from + (static_cast<std::size_t>(row) * static_cast<std::size_t>(picture.w) + static_cast<std::size_t>(col)) * 4;
            const float whole = static_cast<float>(alpha) / 255.0f, keep = 1.0f - static_cast<float>(p[3]) / 255.0f * whole;
            std::uint8_t* q = rgba.data() + (static_cast<std::size_t>(ty) * static_cast<std::size_t>(w) + static_cast<std::size_t>(tx)) * 4;
            for (int c = 0; c < 3; ++c) {
                q[c] = static_cast<std::uint8_t>(std::lround(std::min(255.0f, static_cast<float>(p[2 - c]) * whole + static_cast<float>(q[c]) * keep)));
            }
        }
    }
}

// The top `rows` rows of an RGBA picture (w across) as a PNG.
void save_rows(const std::vector<std::uint8_t>& rgba, int w, int rows, const std::wstring& path) {
    CLSID png{0x557cf406, 0x1a04, 0x11d3, {0x9a, 0x73, 0x00, 0x00, 0xf8, 0x1e, 0xf3, 0x2e}};
    Bitmap out(w, rows, PixelFormat32bppARGB);
    BitmapData data{};
    Rect all(0, 0, w, rows);
    if (out.LockBits(&all, ImageLockModeWrite, PixelFormat32bppARGB, &data) != Ok) return;
    for (int y = 0; y < rows; ++y) {
        auto* row = static_cast<std::uint8_t*>(data.Scan0) + static_cast<std::ptrdiff_t>(y) * data.Stride;
        for (int x = 0; x < w; ++x) {
            // RGBA to the BGRA GDI+ holds.
            const std::uint8_t* q = rgba.data() + (static_cast<std::size_t>(y) * static_cast<std::size_t>(w) + static_cast<std::size_t>(x)) * 4;
            row[x * 4 + 0] = q[2];
            row[x * 4 + 1] = q[1];
            row[x * 4 + 2] = q[0];
            row[x * 4 + 3] = 255;
        }
    }
    out.UnlockBits(&data);
    out.Save(path.c_str(), &png, nullptr);
}

// One line of the layout file: a piece's picture's name and its window's place and size in the game's area.
void layout_line(FILE* out, const char* name, int x, int y, const Canvas* c) {
    if (out) std::fprintf(out, "%s %d %d %d %d\n", name, x, y, c ? c->w : 0, c ? c->h : 0);
}

// The words the last look drew, in the game's area (its window at (x, y)): "text <picture> x y w h rrggbb" a line; then
// a fresh list for the next.
std::vector<TestText> g_test_words;
void words_lines(FILE* out, const std::string& name, int x, int y) {
    for (const TestText& t : g_test_words) {
        if (out) {
            // " cut" after the colour when the words did not fit their box.
            std::fprintf(out, "text %s %.1f %.1f %.1f %.1f %02x%02x%02x%s\n", name.c_str(), t.box.X + static_cast<float>(x), t.box.Y + static_cast<float>(y),
                         t.box.Width, t.box.Height, t.colour.GetR(), t.colour.GetG(), t.colour.GetB(), t.cut ? " cut" : "");
        }
    }
    g_test_words.clear();
}

}  // namespace

void test_save(const std::wstring& prefix, const std::wstring& frame_png, bool with_words) {
    // The probe draws every piece on its own thread, the painter's work: the words are this thread's.
    claim_words();
    g_test_quiet = true;
    g_test_no_words = !with_words;
    // The frame behind, as the window would show it: of the game's area's size exactly.
    if (!test_frame(frame_png)) return;
    // The view the probe draws for: the game's area, the scale it set, the bar up.
    View base;
    base.w = g_test_frame_w;
    base.h = g_test_frame_h;
    base.dpi = window_dpi();
    const auto shots = test_read();
    const Drawing drawing(base);
    FILE* layout = _wfopen((prefix + L"layout.txt").c_str(), L"w");
    if (layout) std::fprintf(layout, "area 0 0 %d %d\nscale %.4f\n", area_w(), area_h(), static_cast<double>(scale()));
    // The bar in a window and in full screen (its chip's icon the other way), at rest, with each chip lit, and each held.
    for (bool full : {false, true}) {
        const std::wstring state = full ? L"full" : L"window";
        struct BarLook {
            int hover, pressed;
            const wchar_t* suffix;
            // The panel that hangs from it, and the keys' choice.
            Panel panel = Panel::kNone;
            int keyed = kNone;
        };
        for (const BarLook& b : {BarLook{kNone, kNone, L""}, BarLook{kScreenChip, kNone, L"-screen"}, BarLook{kQuitChip, kNone, L"-quit"},
                                 BarLook{kMinChip, kNone, L"-min"}, BarLook{kScreenChip, kScreenChip, L"-screen-pressed"},
                                 BarLook{kQuitChip, kQuitChip, L"-quit-pressed"}, BarLook{kMinChip, kMinChip, L"-min-pressed"},
                                 BarLook{kSoundChip, kNone, L"-sound"}, BarLook{kPictureChip, kNone, L"-picture"},
                                 BarLook{kSoundChip, kNone, L"-sound-open", Panel::kSound}, BarLook{kPictureChip, kNone, L"-picture-open", Panel::kPicture},
                                 BarLook{kNone, kNone, L"-keys-picture", Panel::kNone, kPictureChip}, BarLook{kNone, kNone, L"-keys-quit", Panel::kNone, kQuitChip}}) {
            Order o;
            o.view = base;
            o.view.full = full;
            o.shots = shots;
            o.hover = b.hover;
            o.pressed = b.pressed;
            o.panel = b.panel;
            o.keyed = b.keyed;
            o.key = "probe bar " + narrow_ascii(state + b.suffix);
            Paint p;
            g_test_texts = &g_test_words;
            Painted got = paint_bar(o, p);
            g_test_texts = nullptr;
            if (!got.picture) continue;
            save_png(*got.picture, prefix + L"bar-" + state + b.suffix + L".png");
            if (!full && b.hover == kNone) {
                layout_line(layout, "bar", got.x, got.y, got.picture.get());
                // Where its name (the wordmark) went, which the chips keep clear of.
                if (layout) std::fprintf(layout, "bar-name %.1f %.1f %.1f %.1f\n", g_test_bar_name.X, g_test_bar_name.Y, g_test_bar_name.Width, g_test_bar_name.Height);
                // Whether the frame was behind it (else its bare tint): a read must hold it at every size.
                if (layout) std::fprintf(layout, "glass bar %d\n", got.glass ? 1 : 0);
                const Drawing d(o.view);
                time_line(layout, "bar", p, *shots);
            }
            words_lines(layout, "bar-" + std::string(full ? "full" : "window") + narrow_ascii(b.suffix), got.x, got.y);
        }
    }
    // The notice while live and once ended, in the server's own words (server/game/live/state.php), a server's name in
    // its place; a long name, which the card wraps within the game's width; each without the bar and under it; and the
    // long one beside a counter in either top corner.
    const std::string live_text = g_korean ? "이 플레이를 방송하고 있어요\nMy Server 사이트 LIVE에서 지금도, 끝난 뒤에도 볼 수 있어요"
                                           : "Broadcasting your play\nWatch it now or later under LIVE on My Server";
    const std::string ended_text = g_korean ? "방송을 마쳤어요\nMy Server 사이트 LIVE에서 다시 볼 수 있어요"
                                            : "Your broadcast has ended\nWatch the replay under LIVE on My Server";
    const std::string long_text = g_korean ? "이 플레이를 방송하고 있어요\nOpenDMTQ Community Server Seoul Central 사이트 LIVE에서 지금도, 끝난 뒤에도 볼 수 있어요"
                                           : "Broadcasting your play\nWatch it now or later under LIVE on OpenDMTQ Community Server Seoul Central";
    struct NoticeCase {
        const char* name;
        const std::string* text;
        bool live, bar;
        int corner;
    };
    for (const NoticeCase& n : {NoticeCase{"notice-live", &live_text, true, false, 0}, NoticeCase{"notice-ended", &ended_text, false, false, 0},
                                NoticeCase{"notice-long", &long_text, true, false, 0}, NoticeCase{"notice-live-bar", &live_text, true, true, 0},
                                NoticeCase{"notice-long-fps1", &long_text, true, false, 1}, NoticeCase{"notice-long-fps2", &long_text, true, false, 2}}) {
        Order o;
        o.view = base;
        if (n.bar) o.view.top_room = bar_height();
        o.shots = shots;
        o.text = *n.text;
        o.live = n.live;
        o.corner = n.corner;
        o.key = std::string("probe ") + n.name;
        Paint p;
        g_test_texts = &g_test_words;
        Painted got = paint_notice(o, p);
        g_test_texts = nullptr;
        if (!got.picture) continue;
        save_png(*got.picture, prefix + wide(n.name) + L".png");
        layout_line(layout, n.name, got.x, got.y, got.picture.get());
        words_lines(layout, n.name, got.x, got.y);
        if (layout) std::fprintf(layout, "glass %s %d\n", n.name, got.glass ? 1 : 0);
        if (std::string(n.name) == "notice-live") {
            const Drawing d(o.view);
            time_line(layout, "notice", p, *shots);
        }
    }
    // The frame counter in each corner, at 240 frames a second on a display at 240 Hz (its figure lit), at its window's
    // opacity; at the top, with the bar down as well; and its other numbers at the top left, its own place.
    for (int corner = 1; corner <= 4; ++corner) {
        for (bool bar : {false, true}) {
            if (bar && corner > 2) continue;
            Order o;
            o.view = base;
            if (bar) o.view.top_room = bar_height();
            o.shots = shots;
            o.corner = corner;
            o.fps = 240;
            o.ms = 4.2f;
            // Lit, as the looks of a steady 240 on a display at 240 Hz have it.
            o.figure_lit = counter_lit(240, 240);
            char name[32];
            std::snprintf(name, sizeof name, "fps%d%s", corner, bar ? "-bar" : "");
            o.key = std::string("probe ") + name;
            Paint p;
            g_test_texts = &g_test_words;
            Painted got = paint_counter(o, p);
            g_test_texts = nullptr;
            if (!got.picture) continue;
            save_png(*got.picture, prefix + wide(name) + L".png", kCounterAlpha);
            layout_line(layout, name, got.x, got.y, got.picture.get());
            words_lines(layout, name, got.x, got.y);
            if (layout) std::fprintf(layout, "glass %s %d\n", name, got.glass ? 1 : 0);
            if (corner == 1 && !bar) {
                const Drawing d(o.view);
                time_line(layout, "fps", p, *shots);
                // Its window's opacity, for the checks that lay it over the frame.
                if (layout) std::fprintf(layout, "opacity fps %d\n", kCounterAlpha);
            }
        }
    }
    // Its other numbers on a display at 240 Hz: before the first measure, a second without a frame, a loading screen's
    // few frames a second, a frame limit of 60, a menu short of the display's rate by a few frames, the display's rate,
    // more than it with VSync off (999, the counter's room); and 60 on a display at 60 Hz.
    struct Count {
        int fps;
        float ms, hz;
        const char* name;
    };
    for (const Count& n : {Count{-1, 0, 240, "fps-dash"}, Count{0, 0, 240, "fps-0"}, Count{3, 333.3f, 240, "fps-3"}, Count{60, 16.7f, 240, "fps-60"},
                           Count{227, 4.4f, 240, "fps-227"}, Count{240, 4.2f, 240, "fps-240"}, Count{999, 1.0f, 240, "fps-999"},
                           Count{60, 16.7f, 60, "fps-60at60"}}) {
        Order o;
        o.view = base;
        o.shots = shots;
        o.corner = 1;
        o.fps = n.fps;
        o.ms = n.ms;
        // Lit as the looks of a steady reading have it: the one look's verdict, held.
        o.figure_lit = counter_lit(n.fps, n.hz);
        o.key = std::string("probe ") + n.name;
        Paint p;
        g_test_texts = &g_test_words;
        Painted got = paint_counter(o, p);
        g_test_texts = nullptr;
        if (!got.picture) continue;
        save_png(*got.picture, prefix + wide(n.name) + L".png", kCounterAlpha);
        layout_line(layout, n.name, got.x, got.y, got.picture.get());
        words_lines(layout, n.name, got.x, got.y);
    }
    // The handle, at its place: at rest, and lit (the pointer on it).
    for (const bool lit : {false, true}) {
        Order o;
        o.view = base;
        o.shots = shots;
        o.key = lit ? "probe handle lit" : "probe handle";
        o.lit = lit;
        Paint p;
        Painted got = paint_handle(o, p);
        if (!got.picture) continue;
        save_png(*got.picture, prefix + (lit ? L"handle-lit.png" : L"handle.png"));
        // Each at its own place: lit, its window is wider (its rail is longer) and deeper.
        layout_line(layout, lit ? "handle-lit" : "handle", got.x, got.y, got.picture.get());
        if (lit) continue;
        // The reach a resting pointer lights it from, a row at a time: the row, its first place and its last (its rows
        // run from the top edge down without a gap, so the first row with none ends it).
        for (int y = 0; layout; ++y) {
            int first = -1, last = -1;
            for (int x = 0; x < area_w(); ++x) {
                if (!in_handle_reach(x, y, area_w(), area_h())) continue;
                if (first < 0) first = x;
                last = x;
            }
            if (first < 0) break;
            std::fprintf(layout, "handle-reach %d %d %d\n", y, first, last);
        }
    }
    // The panels under the bar, in the states a player meets: the sound's and the picture's as they come, a control under the
    // pointer, one held, the keys on a chip and on a slider, values at both ends, and the HD textures off and held back.
    struct PanelLook {
        const char* name;
        Panel panel;
        int hover, held, keyed;
        picture::Colour colour;
        bool hd = true;
        PictureSays says = PictureSays::kNothing;
    };
    const picture::Colour set{20, -35, 100, -100};
    for (const PanelLook& n : {PanelLook{"panel-sound", Panel::kSound, kNoControl, kNoControl, kNoControl, {}},
                               PanelLook{"panel-sound-keys-chip", Panel::kSound, kNoControl, kNoControl, kChipFlat, {}},
                               PanelLook{"panel-sound-keys-band", Panel::kSound, kNoControl, kNoControl, kMid, {}},
                               PanelLook{"panel-picture", Panel::kPicture, kNoControl, kNoControl, kNoControl, {}},
                               PanelLook{"panel-picture-set", Panel::kPicture, kColourReset, kNoControl, kNoControl, set},
                               PanelLook{"panel-picture-held", Panel::kPicture, kContrast, kContrast, kNoControl, set},
                               PanelLook{"panel-picture-keys-chip", Panel::kPicture, kNoControl, kNoControl, kHdOn, {}},
                               PanelLook{"panel-picture-keys-reset", Panel::kPicture, kNoControl, kNoControl, kColourReset, set},
                               PanelLook{"panel-picture-keys-slider", Panel::kPicture, kNoControl, kNoControl, kGamma, set},
                               PanelLook{"panel-picture-off", Panel::kPicture, kHdOff, kNoControl, kNoControl, {}, false},
                               PanelLook{"panel-picture-memory", Panel::kPicture, kNoControl, kNoControl, kNoControl, {}, true, PictureSays::kMemory},
                               PanelLook{"panel-picture-software", Panel::kPicture, kNoControl, kNoControl, kNoControl, {}, true, PictureSays::kSoftware},
                               PanelLook{"panel-picture-cannot", Panel::kPicture, kNoControl, kNoControl, kNoControl, {}, true, PictureSays::kCannot},
                               PanelLook{"panel-picture-film", Panel::kPicture, kNoControl, kNoControl, kNoControl, {}, true, PictureSays::kFilmSlow}}) {
        Order o;
        o.view = base;
        o.shots = shots;
        o.panel = n.panel;
        o.picture = {n.colour, n.hd, n.says};
        o.panel_hover = n.hover;
        o.panel_held = n.held;
        o.keyed = n.keyed;
        o.key = std::string("probe ") + n.name;
        Paint p;
        g_test_texts = &g_test_words;
        Painted got = paint_panel(o, p);
        g_test_texts = nullptr;
        if (!got.picture) continue;
        save_png(*got.picture, prefix + wide(n.name) + L".png");
        layout_line(layout, n.name, got.x, got.y, got.picture.get());
        words_lines(layout, n.name, got.x, got.y);
        if (layout) std::fprintf(layout, "glass %s %d\n", n.name, got.glass ? 1 : 0);
    }
    if (layout) {
        // Where the picture panel's pieces are, for the checks of the words' room.
        const PanelScale cap;
        const PictureLayout l = picture_layout_now();
        const auto line = [&](const char* name, const Box& b) { std::fprintf(layout, "%s %.1f %.1f %.1f %.1f\n", name, b.x, b.y, b.w, b.h); };
        line("picture-glass", l.panel);
        line("picture-hd-label", l.hd_label);
        line("picture-chip-off", l.hd_chip[0]);
        line("picture-chip-on", l.hd_chip[1]);
        line("picture-reset", l.reset);
        for (int i = 0; i < 4; ++i) line(("picture-label-" + std::to_string(i)).c_str(), l.label[i]);
        for (int i = 0; i < 4; ++i) line(("picture-track-" + std::to_string(i)).c_str(), l.track[i]);
        for (int i = 0; i < 4; ++i) line(("picture-value-" + std::to_string(i)).c_str(), l.value[i]);
    }
    // The question: each choice of the keys, the pointer on each button and on the thin X, each button held; over the
    // dimmed game (the dim saved once, the card's window over it for each look).
    struct Ask {
        int choice, hover, pressed;
        const char* name;
    };
    QuestionPaint question;
    bool dim_saved = false;
    // Asked mid-song (with the line about the song's record), in each state; and once asked in the menus (without it).
    for (const Ask& a : {Ask{kKeep, kNone, kNone, "ask-keep"}, Ask{kQuit, kNone, kNone, "ask-quit"}, Ask{kKeep, kKeep, kNone, "ask-hover-keep"},
                         Ask{kKeep, kQuit, kNone, "ask-hover-quit"}, Ask{kKeep, kClose, kNone, "ask-hover-close"},
                         Ask{kKeep, kKeep, kKeep, "ask-pressed-keep"}, Ask{kKeep, kQuit, kQuit, "ask-pressed-quit"}, Ask{kKeep, kNone, kNone, "ask-menus-keep"}}) {
        const bool song = std::string(a.name) != "ask-menus-keep";
        Order o;
        o.view = base;
        o.shots = shots;
        o.choice = a.choice;
        o.hover = a.hover;
        o.pressed = a.pressed;
        o.song = song;
        o.key = std::string("probe ") + a.name;
        g_test_texts = &g_test_words;
        Painted got = paint_question(o, question);
        g_test_texts = nullptr;
        if (!dim_saved && question.dim) {
            save_png(*question.dim, prefix + L"ask-dim.png");
            dim_saved = true;
            if (layout) std::fprintf(layout, "glass ask %d\n", got.glass ? 1 : 0);
        }
        // The card's window cut out of the whole picture: the rest is the dim.
        const AskScale cap(song);
        const AskLayout l = ask_layout(song);
        const RECT win = window_around(static_cast<int>(l.card.X), static_cast<int>(l.card.Y), static_cast<int>(l.card.Width), static_cast<int>(l.card.Height));
        Canvas part(win.right - win.left, win.bottom - win.top);
        if (part.bits && got.picture && got.picture->bits) {
            for (int y = 0; y < part.h; ++y) {
                std::memcpy(static_cast<std::uint8_t*>(part.bits) + static_cast<std::size_t>(y) * static_cast<std::size_t>(part.w) * 4,
                            static_cast<std::uint8_t*>(got.picture->bits) +
                                (static_cast<std::size_t>(win.top + y) * static_cast<std::size_t>(got.picture->w) + static_cast<std::size_t>(win.left)) * 4,
                            static_cast<std::size_t>(part.w) * 4);
            }
            save_png(part, prefix + wide(a.name) + L".png");
            if (layout) std::fprintf(layout, "%s %ld %ld %d %d\n", a.name, win.left, win.top, part.w, part.h);
            words_lines(layout, a.name, static_cast<int>(win.left), static_cast<int>(win.top));
        }
    }
    {
        // The question made afresh over a new read: the whole frame's dim and the card's glass, then its look.
        LARGE_INTEGER f{}, a{}, b{};
        QueryPerformanceFrequency(&f);
        QuestionPaint fresh;
        Order o;
        o.view = base;
        o.shots = shots;
        o.song = true;
        o.key = "probe ask-time";
        QueryPerformanceCounter(&a);
        paint_question(o, fresh);
        QueryPerformanceCounter(&b);
        if (layout) std::fprintf(layout, "time ask %.3f\n", static_cast<double>(b.QuadPart - a.QuadPart) * 1000.0 / static_cast<double>(f.QuadPart));
        // A new look over the same dim (the pointer onto another button).
        o.hover = kQuit;
        o.key = "probe ask-time-hover";
        QueryPerformanceCounter(&a);
        paint_question(o, fresh);
        QueryPerformanceCounter(&b);
        if (layout) std::fprintf(layout, "time ask-hover %.3f\n", static_cast<double>(b.QuadPart - a.QuadPart) * 1000.0 / static_cast<double>(f.QuadPart));
    }
    {
        // Where the card, its buttons and its X are, for the checks' clicks and the overlaps (asked mid-song).
        const AskScale cap(true);
        const AskLayout l = ask_layout(true);
        if (layout) {
            std::fprintf(layout, "card %.0f %.0f %.0f %.0f\n", l.card.X, l.card.Y, l.card.Width, l.card.Height);
            std::fprintf(layout, "keep %.0f %.0f %.0f %.0f\nquit %.0f %.0f %.0f %.0f\nclose %.0f %.0f %.0f %.0f\n", l.keep.X, l.keep.Y, l.keep.Width,
                         l.keep.Height, l.quit.X, l.quit.Y, l.quit.Width, l.quit.Height, l.close.X, l.close.Y, l.close.Width, l.close.Height);
            std::fprintf(layout, "ask-title %.0f %.0f %.0f %.0f\nask-text %.0f %.0f %.0f %.0f\n", l.title.X, l.title.Y, l.title.Width, l.title.Height, l.text.X,
                         l.text.Y, l.text.Width, l.text.Height);
        }
    }
    if (layout) {
        for (int which : kChips) {
            const RectF r = chip_rect(which, area_w());
            static const char* const names[] = {"chip-quit", "chip-screen", "chip-min", "chip-sound", "chip-picture"};
            std::fprintf(layout, "%s %.0f %.0f %.0f %.0f\n", names[which], r.X, r.Y,
                         r.Width, r.Height);
        }
        std::fclose(layout);
    }
    g_test_quiet = false;
    g_test_no_words = false;
}

void test_motion(const std::wstring& prefix, const std::wstring& frame_png) {
    // As test_save: the probe draws on its own thread.
    claim_words();
    g_test_quiet = true;
    g_test_no_words = false;
    if (!test_frame(frame_png)) return;
    View base;
    base.w = g_test_frame_w;
    base.h = g_test_frame_h;
    base.dpi = window_dpi();
    const auto shots = test_read();
    const Drawing drawing(base);
    // The pictures, each made once as the painter makes it: the bar, the handle at rest and lit, the notice and a
    // counter at the top left where they stand without the bar.
    Order o;
    o.view = base;
    o.shots = shots;
    o.key = "probe motion bar";
    Paint bar_paint, handle_paint, lit_paint, notice_paint, counter_paint;
    const Painted bar = paint_bar(o, bar_paint);
    o.key = "probe motion handle";
    o.lit = false;
    const Painted handle = paint_handle(o, handle_paint);
    o.key = "probe motion handle lit";
    o.lit = true;
    const Painted lit = paint_handle(o, lit_paint);
    o.key = "probe motion notice";
    o.text = g_korean ? "이 플레이를 방송하고 있어요\nMy Server 사이트 LIVE에서 지금도, 끝난 뒤에도 볼 수 있어요" : "Broadcasting your play\nWatch it now or later under LIVE on My Server";
    o.live = true;
    o.corner = 1;
    const Painted notice = paint_notice(o, notice_paint);
    o.key = "probe motion counter";
    o.fps = 240;
    o.ms = 4.2f;
    o.figure_lit = counter_lit(240, 240);
    const Painted counter = paint_counter(o, counter_paint);
    if (!bar.picture || !handle.picture || !lit.picture || !notice.picture || !counter.picture) return;
    FILE* numbers = _wfopen((prefix + L"motion.txt").c_str(), L"w");
    if (numbers) {
        // What every moment's numbers are read against: the area, the overlay's scale, the bar's rows, the handle's rail,
        // the ways' times.
        std::fprintf(numbers, "area %d %d\nscale %.4f\nbar-rows %d\nhandle-lip %d\ndown-ms %d\nup-ms %d\n", area_w(), area_h(), static_cast<double>(scale()),
                     bar.rows, handle.rows, kBarDownMs, kBarUpMs);
    }
    // What is saved of each: the game's top, twice the bar's own height and its shadow's room.
    const int kept = std::min(area_h(), bar.rows * 2 + px(kRoomBottom));
    for (const bool down : {true, false}) {
        // The whole way, from rest at one end to the other, on a clock that starts at 0.
        Slide way;
        way.rest(down ? 0.0f : 1.0f);
        way.aim(down ? 1.0f : 0.0f, 0, true);
        const std::int64_t whole = way.lasts;
        for (const int percent : {0, 25, 50, 75, 100}) {
            const float place = way.at(whole * percent / 100);
            const int rows = bar_rows(place, bar.rows);
            const float opacity = handle_opacity(place);
            const Hang hang = handle_hang(rows, handle.rows);
            if (numbers) {
                std::fprintf(numbers, "%s %d place %.4f rows %d handle-down %d handle-cut %d handle-opacity %.3f pieces-down %d\n", down ? "down" : "up", percent,
                             static_cast<double>(place), rows, hang.down, hang.cut, static_cast<double>(opacity), rows);
            }
            // Two sets: the handle and the bar alone (brought by the pointer on the handle: lit as the bar sets out, at
            // rest as the bar goes up), and the notice and the counter moving with the bar (no handle beside a notice).
            for (const bool busy : {false, true}) {
                std::vector<std::uint8_t> screen = g_test_frame;
                if (busy) {
                    // Lower by the rows in sight: both were placed for no bar.
                    lay_over(screen, g_test_frame_w, g_test_frame_h, *counter.picture, counter.x, counter.y + rows, 0, kCounterAlpha);
                    lay_over(screen, g_test_frame_w, g_test_frame_h, *notice.picture, notice.x, notice.y + rows, 0, 255);
                }
                // The bar over them, its foot at the edge first.
                if (rows > 0) lay_over(screen, g_test_frame_w, g_test_frame_h, *bar.picture, bar.x, bar.y, bar.rows - rows, 255);
                // The handle over the bar's shadow, on its foot (its window is above the bar's).
                if (!busy && opacity > 0.0f) {
                    const Painted& tab = down ? lit : handle;
                    lay_over(screen, g_test_frame_w, g_test_frame_h, *tab.picture, tab.x, tab.y + hang.down, hang.cut, static_cast<BYTE>(std::lround(255.0f * opacity)));
                }
                wchar_t name[64];
                std::swprintf(name, 64, L"motion-%ls-%ls-%03d.png", busy ? L"busy" : L"plain", down ? L"down" : L"up", percent);
                save_rows(screen, g_test_frame_w, kept, prefix + name);
            }
        }
    }
    if (numbers) std::fclose(numbers);
    g_test_quiet = false;
}

void test_set_dpi(float scale) { g_test_dpi = scale; }

#endif

}  // namespace player::overlay
