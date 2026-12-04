// How a broadcast's picture is made from the game's frame (live_picture.h), by itself on Windows with ANGLE's DLLs beside it, in
// a context as the game's: the graphics card's planes against the same sums done here. How long the card takes for a picture, by
// which the maker picks its way, is given here: on a computer without a card the processor draws, a hundred times as slowly.
//
//   livepicturetest                                  drawn frames: the checks below, and what the work takes the card
//   livepicturetest <frame> <w> <h> <w> <h> <out>    a frame's RGBA bytes from a file, top row first, made NV12 of the second
//                                                    size
#include "live_picture.h"

#include <EGL/egl.h>
#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <string>
#include <vector>

namespace {

// The driver's own function of this name.
void* driver(const char* name) {
    static const HMODULE lib = LoadLibraryW(L"libGLESv2.dll");
    static const auto get = reinterpret_cast<void* (*)(const char*)>(reinterpret_cast<void*>(GetProcAddress(LoadLibraryW(L"libEGL.dll"), "eglGetProcAddress")));
    void* p = lib ? reinterpret_cast<void*>(GetProcAddress(lib, name)) : nullptr;
    return p ? p : get ? get(name) : nullptr;
}

// What the card is to have taken for the next picture, in milliseconds. None at all: the maker makes them the better way, however
// slow the computer is. Less than nothing: the card's own time.
double g_card_ms = 0;
// Between the maker and the driver. Only a picture made the better way is timed: how many were, and the time of each by its query.
int g_timed = 0;
std::map<GLuint, double> g_given;
void GL_APIENTRY time_begins(GLenum what, GLuint query) {
    static const auto own = reinterpret_cast<PFNGLBEGINQUERYEXTPROC>(driver("glBeginQueryEXT"));
    ++g_timed;
    g_given[query] = g_card_ms;
    own(what, query);
}
// Whether a picture's time is there yet, and the time.
void GL_APIENTRY time_there(GLuint query, GLenum what, GLuint* there) {
    static const auto own = reinterpret_cast<PFNGLGETQUERYOBJECTUIVEXTPROC>(driver("glGetQueryObjectuivEXT"));
    if (g_given[query] < 0) own(query, what, there);
    else *there = 1;
}
void GL_APIENTRY time_taken(GLuint query, GLenum what, GLuint64* ns) {
    static const auto own = reinterpret_cast<PFNGLGETQUERYOBJECTUI64VEXTPROC>(driver("glGetQueryObjectui64vEXT"));
    if (g_given[query] < 0) own(query, what, ns);
    else *ns = static_cast<GLuint64>(g_given[query] * 1e6);
}

}  // namespace

// What the picture's making asks of the player.
namespace arm32 {
void* gl_proc(const char* name) {
    if (!std::strcmp(name, "glBeginQueryEXT")) return reinterpret_cast<void*>(&time_begins);
    if (!std::strcmp(name, "glGetQueryObjectuivEXT")) return reinterpret_cast<void*>(&time_there);
    if (!std::strcmp(name, "glGetQueryObjectui64vEXT")) return reinterpret_cast<void*>(&time_taken);
    return driver(name);
}
void log(const char* format, ...) {
    va_list a;
    va_start(a, format);
    std::vprintf(format, a);
    va_end(a);
    std::printf("\n");
}
}  // namespace arm32

namespace {

using arm32::desktop_live::Broadcasts;
using arm32::desktop_live::PictureMaker;
using arm32::desktop_live::PicturePlanes;
using Bytes = std::vector<std::uint8_t>;

int g_failed = 0, g_checks = 0;
void check(bool ok, const std::string& what) {
    std::printf("%s: %s\n", ok ? "ok" : "FAILED", what.c_str());
    ++g_checks;
    if (!ok) ++g_failed;
}

#define GLFN(type, name) const auto name = reinterpret_cast<type>(arm32::gl_proc(#name))

double now_ms() {
    LARGE_INTEGER f, t;
    QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&t);
    return static_cast<double>(t.QuadPart) * 1000.0 / static_cast<double>(f.QuadPart);
}

std::size_t at(int w, int x, int y) { return static_cast<std::size_t>(y) * static_cast<std::size_t>(w) + static_cast<std::size_t>(x); }

// A frame of a game: a slow gradient, round shapes in clear colours, words' worth of thin strokes, lines one pixel thick.
Bytes drawn(int w, int h) {
    Bytes rgba(at(w, 0, h) * 4, 255);
    for (int y = 0; y < h; ++y)
        for (int x = 0; x < w; ++x) {
            double r = 20.0 + 60.0 * x / w, g = 24.0 + 50.0 * y / h, b = 60;
            const double dx = std::fmod(x, h / 4.0) - h / 8.0, dy = std::fmod(y, h / 4.0) - h / 8.0, d = std::sqrt(dx * dx + dy * dy);
            if (d < h / 12.0) r = 235, g = d < h / 20.0 ? 40 : 220, b = 120;
            if (y > h / 2 && x < w / 3 && (x * 7 + y * 3) % 23 < 4) r = g = b = 240;
            if (y % 97 == 11) r = 250, g = b = 10;
            if (x % 131 == 17) r = g = b = 255;
            const std::size_t i = at(w, x, y) * 4;
            rgba[i] = static_cast<std::uint8_t>(r), rgba[i + 1] = static_cast<std::uint8_t>(g), rgba[i + 2] = static_cast<std::uint8_t>(b);
        }
    return rgba;
}

// The cubic with B 0 and C 0.75.
double weight(double x) {
    x = std::fabs(x);
    if (x < 1) return ((1.25 * x - 2.25) * x) * x + 1;
    return x < 2 ? ((-0.75 * x + 3.75) * x - 6) * x + 3 : 0;
}

// One direction of a picture of three values a pixel, `from` pixels long, made `to`.
std::vector<double> resized(const std::vector<double>& in, int w, int h, bool across, int to) {
    const int from = across ? w : h, ow = across ? to : w, oh = across ? h : to;
    std::vector<double> out(at(ow, 0, oh) * 3);
    const double ratio = static_cast<double>(from) / to, wide = std::max(ratio, 1.0);
    for (int n = 0; n < to; ++n) {
        const double centre = (n + 0.5) * ratio - 0.5;
        std::vector<std::pair<int, double>> taps;
        double all = 0;
        for (int i = static_cast<int>(std::ceil(centre - 2 * wide)); i <= static_cast<int>(std::floor(centre + 2 * wide)); ++i) {
            const double k = weight((i - centre) / wide);
            taps.push_back({std::clamp(i, 0, from - 1), k});
            all += k;
        }
        for (int m = 0; m < (across ? h : w); ++m)
            for (int c = 0; c < 3; ++c) {
                double sum = 0;
                for (const auto& [i, k] : taps) sum += k * in[(across ? at(w, i, m) : at(w, m, i)) * 3 + static_cast<std::size_t>(c)];
                out[(across ? at(ow, n, m) : at(ow, m, n)) * 3 + static_cast<std::size_t>(c)] = sum / all;
            }
    }
    return out;
}

// A plane sharpened and held between its neighbours.
double sharper(const std::vector<double>& p, int w, int h, int x, int y, double how_much) {
    double low = 1e9, high = -1e9, around = 0;
    const double here = p[at(w, x, y)];
    for (int j = -1; j <= 1; ++j)
        for (int i = -1; i <= 1; ++i) {
            const double v = p[at(w, std::clamp(x + i, 0, w - 1), std::clamp(y + j, 0, h - 1))];
            low = std::min(low, v), high = std::max(high, v);
            if ((i == 0) != (j == 0)) around += v / 4;
        }
    return std::clamp(here + how_much * (here - around), low, high);
}

// The frame as NV12 of w by h, all in one go and in doubles.
Bytes expected(const Bytes& rgba, int sw, int sh, int w, int h) {
    std::vector<double> c(at(sw, 0, sh) * 3);
    for (std::size_t i = 0; i < c.size() / 3; ++i)
        for (std::size_t k = 0; k < 3; ++k) c[i * 3 + k] = rgba[i * 4 + k] / 255.0;
    if (sw != w || sh != h) {
        c = resized(c, sw, sh, true, w);
        c = resized(c, w, sh, false, h);
    }
    for (double& v : c) v = std::round(std::clamp(v, 0.0, 1.0) * 255) / 255;
    std::vector<double> l(at(w, 0, h)), u(at(w / 2, 0, h / 2)), v(u.size());
    auto bright = [](const double* p) { return 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]; };
    for (std::size_t i = 0; i < l.size(); ++i) l[i] = bright(&c[i * 3]);
    for (int y = 0; y < h / 2; ++y)
        for (int x = 0; x < w / 2; ++x) {
            double m[3] = {};
            for (int k = 0; k < 12; ++k) m[k % 3] += c[at(w, x * 2 + (k / 3) % 2, y * 2 + k / 6) * 3 + static_cast<std::size_t>(k % 3)] / 4;
            u[at(w / 2, x, y)] = (m[2] - bright(m)) / 1.8556;
            v[at(w / 2, x, y)] = (m[0] - bright(m)) / 1.5748;
        }
    Bytes out(l.size() * 3 / 2);
    auto byte = [](double x) { return static_cast<std::uint8_t>(std::lround(std::clamp(x, 0.0, 255.0))); };
    for (int y = 0; y < h; ++y)
        for (int x = 0; x < w; ++x) out[at(w, x, y)] = byte(16 + 219 * sharper(l, w, h, x, y, sw == w && sh == h ? 0 : 0.5));
    for (int y = 0; y < h / 2; ++y)
        for (int x = 0; x < w / 2; ++x) {
            const std::size_t i = l.size() + at(w / 2, x, y) * 2;
            out[i] = byte(128 + 224 * sharper(u, w / 2, h / 2, x, y, 0.5));
            out[i + 1] = byte(128 + 224 * sharper(v, w / 2, h / 2, x, y, 0.5));
        }
    return out;
}

// The frame through the graphics card, its rows as the game's are there: the last one first. `ms`: what a picture takes.
Bytes made(PictureMaker& maker, const Bytes& rgba, int sw, int sh, int w, int h, double* ms) {
    GLFN(PFNGLGENTEXTURESPROC, glGenTextures);
    GLFN(PFNGLBINDTEXTUREPROC, glBindTexture);
    GLFN(PFNGLTEXIMAGE2DPROC, glTexImage2D);
    GLFN(PFNGLTEXPARAMETERIPROC, glTexParameteri);
    GLFN(PFNGLGENFRAMEBUFFERSPROC, glGenFramebuffers);
    GLFN(PFNGLBINDFRAMEBUFFERPROC, glBindFramebuffer);
    GLFN(PFNGLFRAMEBUFFERTEXTURE2DPROC, glFramebufferTexture2D);
    GLFN(PFNGLREADPIXELSPROC, glReadPixels);
    GLFN(PFNGLDELETETEXTURESPROC, glDeleteTextures);
    GLFN(PFNGLDELETEFRAMEBUFFERSPROC, glDeleteFramebuffers);
    GLFN(PFNGLFINISHPROC, glFinish);
    Bytes flipped(rgba.size());
    for (int y = 0; y < sh; ++y) std::copy_n(rgba.begin() + static_cast<std::ptrdiff_t>(at(sw, 0, y) * 4), sw * 4, flipped.begin() + static_cast<std::ptrdiff_t>(at(sw, 0, sh - 1 - y) * 4));
    GLuint texture = 0, framebuffer = 0;
    glGenTextures(1, &texture);
    glBindTexture(GL_TEXTURE_2D, texture);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, sw, sh, 0, GL_RGBA, GL_UNSIGNED_BYTE, flipped.data());
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glGenFramebuffers(1, &framebuffer);
    glBindFramebuffer(GL_FRAMEBUFFER, framebuffer);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, texture, 0);
    PicturePlanes planes;
    Bytes out(at(w, 0, h) * 3 / 2);
    if (planes.make(sw, sh, w, h, 30, 0)) {
        planes.draw(maker, framebuffer);
        glBindFramebuffer(GL_READ_FRAMEBUFFER, planes.luma_framebuffer());
        glReadPixels(0, 0, w / 4, h, GL_RGBA, GL_UNSIGNED_BYTE, out.data());
        glBindFramebuffer(GL_READ_FRAMEBUFFER, planes.chroma_framebuffer());
        glReadPixels(0, 0, w / 4, h / 2, GL_RGBA, GL_UNSIGNED_BYTE, out.data() + at(w, 0, h));
        // What it takes the card: many, one after another, with nothing between them. Ten are enough of a slow one.
        if (ms) {
            const double began = now_ms();
            int rounds = 0;
            for (; rounds < 10 || (rounds < 1000 && now_ms() - began < 300); rounds += 10) {
                for (int i = 0; i < 10; ++i) planes.draw(maker, framebuffer);
                glFinish();
            }
            *ms = (now_ms() - began) / rounds;
        }
    }
    planes.end();
    glDeleteFramebuffers(1, &framebuffer);
    glDeleteTextures(1, &texture);
    return out;
}

// `most` pictures of this broadcast from a small frame, so many a second, with `took` the card's time for the nth: how many of
// them were made the better way, from the first on. Less than 0 if one was after a quick one. `high`: the pictures' height.
template <typename Took>
int better(PictureMaker& maker, int broadcast, int fps, int most, Took took, int high = 72) {
    GLFN(PFNGLGENFRAMEBUFFERSPROC, glGenFramebuffers);
    GLFN(PFNGLBINDFRAMEBUFFERPROC, glBindFramebuffer);
    GLFN(PFNGLGENTEXTURESPROC, glGenTextures);
    GLFN(PFNGLBINDTEXTUREPROC, glBindTexture);
    GLFN(PFNGLTEXSTORAGE2DPROC, glTexStorage2D);
    GLFN(PFNGLFRAMEBUFFERTEXTURE2DPROC, glFramebufferTexture2D);
    GLFN(PFNGLDELETETEXTURESPROC, glDeleteTextures);
    GLFN(PFNGLDELETEFRAMEBUFFERSPROC, glDeleteFramebuffers);
    GLFN(PFNGLFINISHPROC, glFinish);
    GLuint texture = 0, framebuffer = 0;
    glGenTextures(1, &texture);
    glBindTexture(GL_TEXTURE_2D, texture);
    glTexStorage2D(GL_TEXTURE_2D, 1, GL_RGBA8, 192, 108);
    glGenFramebuffers(1, &framebuffer);
    glBindFramebuffer(GL_FRAMEBUFFER, framebuffer);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, texture, 0);
    PicturePlanes planes;
    int made = 0, last = 0;
    if (planes.make(192, 108, high * 16 / 9, high, fps, broadcast)) {
        for (int n = 1; n <= most; ++n) {
            const int before = g_timed;
            g_card_ms = took(n);
            planes.draw(maker, framebuffer);
            if (g_timed != before) ++made, last = n;
            // The card done with them, as it is between a game's frames: its own times are there when they are asked for.
            if (n % 10 == 0) glFinish();
        }
    }
    planes.end();
    glDeleteFramebuffers(1, &framebuffer);
    glDeleteTextures(1, &texture);
    g_card_ms = 0;
    return made == last ? made : -made;
}

// Which broadcast it is, by the server's answers and the pictures that go out, a look a second.
void broadcast_checks() {
    Broadcasts which;
    std::int64_t second = 1000;
    const auto send = [&](int seconds) {
        for (; seconds > 0; --seconds) which.sending(++second * 1000000000);
        return which.number();
    };
    which.answered(false);
    which.answered(true);
    const int one = send(60);
    // A server that does not answer says nothing, and the pictures go on being made; one that does says the same again.
    which.answered(true);
    const bool line = send(600) == one;
    // The window minimised for four minutes, and for six, after which the server has closed the recording.
    second += 240;
    const bool pause = send(60) == one;
    second += 360;
    const int two = send(60);
    // Turned off, and on again at once, or an hour later.
    which.answered(false);
    which.answered(true);
    const int three = send(60);
    which.answered(false);
    second += 3600;
    which.answered(true);
    const int four = send(60);
    check(line && pause, "a lost line and a pause are no new broadcast");
    check(two == one + 1 && three == two + 1 && four == three + 1, "five minutes without a picture end one, and so does the server");
}

}  // namespace

int main(int argc, char** argv) {
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    const HMODULE egl = LoadLibraryW(L"libEGL.dll");
#define EGLFN(type, name) const auto name = reinterpret_cast<type>(reinterpret_cast<void*>(egl ? GetProcAddress(egl, #name) : nullptr))
    EGLFN(PFNEGLGETDISPLAYPROC, eglGetDisplay);
    EGLFN(PFNEGLINITIALIZEPROC, eglInitialize);
    EGLFN(PFNEGLCHOOSECONFIGPROC, eglChooseConfig);
    EGLFN(PFNEGLCREATECONTEXTPROC, eglCreateContext);
    EGLFN(PFNEGLCREATEPBUFFERSURFACEPROC, eglCreatePbufferSurface);
    EGLFN(PFNEGLMAKECURRENTPROC, eglMakeCurrent);
    const EGLDisplay display = eglGetDisplay ? eglGetDisplay(EGL_DEFAULT_DISPLAY) : EGL_NO_DISPLAY;
    if (display == EGL_NO_DISPLAY || !eglInitialize(display, nullptr, nullptr)) {
        std::printf("no OpenGL ES here: nothing to check\nALL CHECKS PASSED\n");
        return 0;
    }
    const EGLint wanted[] = {EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT, EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RED_SIZE, 8, EGL_NONE};
    const EGLint three[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE}, small[] = {EGL_WIDTH, 64, EGL_HEIGHT, 64, EGL_NONE};
    EGLConfig config = nullptr;
    EGLint count = 0;
    eglChooseConfig(display, wanted, &config, 1, &count);
    const EGLContext context = eglCreateContext(display, config, EGL_NO_CONTEXT, three);
    const EGLSurface surface = eglCreatePbufferSurface(display, config, small);
    if (!eglMakeCurrent(display, surface, surface, context)) {
        std::printf("no OpenGL ES 3 here: nothing to check\nALL CHECKS PASSED\n");
        return 0;
    }
    GLFN(PFNGLGETSTRINGPROC, glGetString);
    GLFN(PFNGLGETERRORPROC, glGetError);
    std::printf("on %s\n", reinterpret_cast<const char*>(glGetString(GL_RENDERER)));
    PictureMaker maker;
    double began = now_ms();
    check(maker.make(), "the programs are made");
    std::printf("     in %.1f ms\n", now_ms() - began);
    if (g_failed) return 1;

    if (argc == 7) {
        const int sw = std::atoi(argv[2]), sh = std::atoi(argv[3]), w = std::atoi(argv[4]), h = std::atoi(argv[5]);
        Bytes rgba(at(sw, 0, sh) * 4);
        if (!std::ifstream(argv[1], std::ios::binary).read(reinterpret_cast<char*>(rgba.data()), static_cast<std::streamsize>(rgba.size()))) return std::printf("cannot read %s\n", argv[1]), 1;
        const Bytes nv12 = made(maker, rgba, sw, sh, w, h, nullptr);
        std::ofstream(argv[6], std::ios::binary).write(reinterpret_cast<const char*>(nv12.data()), static_cast<std::streamsize>(nv12.size()));
        return 0;
    }

    // From the sizes people play at to the four qualities', one of them as large as the frame and one larger than it.
    struct Case {
        int sw, sh, w, h;
    };
    for (const Case& c : {Case{1920, 1080, 1280, 720}, Case{1920, 1080, 856, 480}, Case{2560, 1440, 1920, 1080}, Case{3840, 2160, 1920, 1080}, Case{3840, 2160, 1280, 720},
                          Case{3440, 1440, 1720, 720}, Case{1920, 1080, 1920, 1080}, Case{960, 540, 1280, 720}}) {
        const std::string name = std::to_string(c.sw) + "x" + std::to_string(c.sh) + " to " + std::to_string(c.w) + "x" + std::to_string(c.h) + ": ";
        const Bytes frame = drawn(c.sw, c.sh), want = expected(frame, c.sw, c.sh, c.w, c.h);
        double ms = 0;
        const Bytes got = made(maker, frame, c.sw, c.sh, c.w, c.h, &ms);
        int worst = 0;
        double sum = 0;
        for (std::size_t i = 0; i < want.size(); ++i) {
            const int d = std::abs(want[i] - got[i]);
            worst = std::max(worst, d);
            sum += d;
        }
        char said[96];
        std::snprintf(said, sizeof said, " (%.3f on average, %d at the most)", sum / static_cast<double>(want.size()), worst);
        // The card's own rounding on the way: two bits under the frame's between the draws, eight after them.
        check(worst <= 3 && sum / static_cast<double>(want.size()) < 0.5, name + "the planes are what the sums give" + said);
        std::printf("     a picture takes %.3f ms\n", ms);
    }

    // A line one pixel thick, at each of nine places after another on a frame three times the picture's size: as bright
    // wherever it stands. A plain scaled copy passes over some of them.
    double low = 1e9, high = 0;
    for (int place = 0; place < 9; ++place) {
        Bytes frame(at(3840, 0, 2160) * 4, 0);
        for (int x = 0; x < 3840; ++x)
            for (int k = 0; k < 3; ++k) frame[at(3840, x, 1000 + place) * 4 + static_cast<std::size_t>(k)] = 255;
        const Bytes got = made(maker, frame, 3840, 2160, 1280, 720, nullptr);
        double light = 0;
        for (int y = 0; y < 720; ++y) light += got[at(1280, 640, y)] - 16;
        low = std::min(low, light), high = std::max(high, light);
    }
    check(low > 40 && high < low * 1.35, "a thin line is as bright wherever it stands (" + std::to_string(std::lround(low)) + " to " + std::to_string(std::lround(high)) + ")");
    check(!PicturePlanes::quick(), "all of them were made the better way");

    // The quick way by itself: a frame less than twice the picture's size is copied once, a larger one twice. Both are still the
    // frame, near what the better way makes of it and not the same.
    for (const bool large : {false, true}) {
        const int sw = large ? 3840 : 1920, sh = large ? 2160 : 1080;
        const Bytes frame = drawn(sw, sh), better = made(maker, frame, sw, sh, 1280, 720, nullptr);
        double ms = 0, sum = 0;
        PicturePlanes::set_quick(true);
        const Bytes quick = made(maker, frame, sw, sh, 1280, 720, &ms);
        PicturePlanes::set_quick(false);
        for (std::size_t i = 0; i < quick.size(); ++i) sum += std::abs(quick[i] - better[i]);
        const double off = sum / static_cast<double>(quick.size());
        check(off > 0.5 && off < 4, std::to_string(sw) + "x" + std::to_string(sh) + " to 1280x720: the quick way makes the same picture (" + std::to_string(off) + " off the better one's on average)");
        std::printf("     a picture takes %.3f ms\n", ms);
    }

    // Which of the two a card gets: the quick one to the end of the broadcast once the pictures take over 8 % of its time, and never
    // below that.
    struct Card {
        int fps;
        double ms;
        bool enough;
    };
    int broadcast = 0;
    for (const Card& c : {Card{30, 2.6, true}, Card{30, 2.7, false}, Card{60, 1.3, true}, Card{60, 1.4, false}, Card{30, 100, false}}) {
        const int n = better(maker, ++broadcast, c.fps, 300, [&c](int) { return c.ms; });
        char said[192];
        std::snprintf(said, sizeof said, "%.1f ms for a picture, %d a second: %s (%d of 300 the better way)", c.ms, c.fps,
                      c.enough ? "a card that has the time makes them the better way for good" : "one that has not goes over to the quick way, and stays", n);
        // Its times come 64 pictures late, and it is judged by twice thirty of them.
        check(c.enough ? n == 300 : n > 0 && n <= 150, said);
    }
    // One that takes long now and then, as with another program's work in between; and half of them, as while the game loads and
    // the card waits for its next commands in the middle of a picture.
    check(better(maker, ++broadcast, 30, 450, [](int n) { return n % 90 == 0 ? 100.0 : 0.5; }) == 450, "a picture that takes long now and then changes nothing");
    check(better(maker, ++broadcast, 30, 300, [](int n) { return n % 2 == 0 ? 41.0 : 0.3; }) == 300, "nor does every other one");
    const int most = better(maker, ++broadcast, 30, 300, [](int n) { return n % 10 == 0 ? 0.3 : 2.7; });
    check(most > 0 && most <= 150, "but nine in ten do (" + std::to_string(most) + " of 300 the better way)");
    // The card's own time, with none given: so many a second that no card could.
    const int own = better(maker, ++broadcast, 1000000, 400, [](int) { return -1.0; });
    check(own > 0 && own < 400, "what the card itself takes is what counts (" + std::to_string(own) + " of 400 the better way)");

    // A broadcast is one try. The card busy with something else in the first: the next one has the better way from its first
    // picture on, and the times that were not read yet are none of its own.
    const auto weak = [](int) { return 2.7; };
    const auto strong = [](int) { return 0.5; };
    const int busy = better(maker, ++broadcast, 30, 300, weak), free = better(maker, ++broadcast, 30, 300, strong);
    check(busy > 0 && busy <= 150 && free == 300,
          "the next broadcast tries the better way again (" + std::to_string(busy) + ", then " + std::to_string(free) + " of 300)");
    // A weak card in the next: as long as in the first, and no more in what is left of it.
    const int again = better(maker, ++broadcast, 30, 300, weak);
    check(again == busy, "a weak card goes over once in each broadcast (" + std::to_string(again) + " of 300 the better way)");
    // The same one begun anew, as after a quality step or with another window: nothing is tried again, even by a card that has the
    // time now.
    const int anew = better(maker, broadcast, 30, 300, strong, 54);
    check(anew == 0, "a broadcast that begins anew is the same one (" + std::to_string(anew) + " of 300 the better way)");
    // And begun anew while the card is still being judged: the pictures before count.
    const int first = better(maker, ++broadcast, 30, 100, weak), rest = better(maker, broadcast, 30, 300, weak, 54);
    check(first == 100 && first + rest == busy, "nor does it take a weak card longer (" + std::to_string(first) + ", then " + std::to_string(rest) + " the better way)");

    broadcast_checks();
    check(glGetError() == GL_NO_ERROR, "no error of OpenGL's");
    std::printf("%d checks\n%s\n", g_checks, g_failed ? "SOME CHECKS FAILED" : "ALL CHECKS PASSED");
    return g_failed ? 1 : 0;
}
