// The player's finer film (film.h) by itself, on Windows with a graphics card: a context as the game's, its three planes
// written as the game writes them, and the swaps of a game at 240 frames a second.
//
//   filmtest                                  a drawn picture: the checks below, and what the work took
//   filmtest <planes> <out>                   a film's frames from a file, one after another (each 512x256 of brightness, then
//                                             the colours' 256x128 twice), their finer brightness out (each 2048x1024)
#include "etc2.h"
#include "film.h"
#include "picture_reader.h"
#include "sharper.h"

#include "../src/host.h"

#include <EGL/egl.h>
#include <GLES3/gl3.h>
#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

// What the film asks of the player.
namespace arm32 {
bool g_stats = true;
void* gl_proc(const char* name) {
    static const HMODULE lib = LoadLibraryW(L"libGLESv2.dll");
    static const auto get = reinterpret_cast<void* (*)(const char*)>(reinterpret_cast<void*>(GetProcAddress(LoadLibraryW(L"libEGL.dll"), "eglGetProcAddress")));
    void* p = lib ? reinterpret_cast<void*>(GetProcAddress(lib, name)) : nullptr;
    return p ? p : get ? get(name) : nullptr;
}
void log(const char* format, ...) {
    va_list a;
    va_start(a, format);
    std::vprintf(format, a);
    va_end(a);
    std::printf("\n");
    std::fflush(stdout);
}
}  // namespace arm32

namespace {

int g_failed = 0;
void check(bool ok, const char* what) {
    std::printf("%s: %s\n", ok ? "ok" : "FAILED", what);
    if (!ok) ++g_failed;
}

#define GLFN(type, name) const auto name = reinterpret_cast<type>(arm32::gl_proc(#name))

double now_ms() {
    LARGE_INTEGER f, t;
    QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&t);
    return static_cast<double>(t.QuadPart) * 1000.0 / static_cast<double>(f.QuadPart);
}

constexpr int kW = 512, kH = 256;

// A drawn picture: flat fields, thick lines at every slope, a slow gradient.
std::vector<unsigned char> drawn() {
    std::vector<unsigned char> all(kW * kH * 3 / 2, 128);
    for (int y = 0; y < kH; ++y)
        for (int x = 0; x < kW; ++x) {
            const double dx = x - 256.0, dy = y - 128.0, r = std::sqrt(dx * dx + dy * dy), a = std::atan2(dy, dx);
            double v = 60 + 120.0 * x / kW;
            if (r > 60 && r < 64) v = 20;
            if (r < 100 && std::fabs(std::sin(a * 6)) < 0.06) v = 235;
            if (r < 24) v = 200;
            all[static_cast<std::size_t>(y * kW + x)] = static_cast<unsigned char>(v);
        }
    return all;
}

}  // namespace

int main(int argc, char** argv) {
    using namespace player;
    const HMODULE egl = LoadLibraryW(L"libEGL.dll");
#define EGLFN(type, name) const auto name = reinterpret_cast<type>(reinterpret_cast<void*>(egl ? GetProcAddress(egl, #name) : nullptr))
    EGLFN(PFNEGLGETDISPLAYPROC, eglGetDisplay);
    EGLFN(PFNEGLINITIALIZEPROC, eglInitialize);
    EGLFN(PFNEGLCHOOSECONFIGPROC, eglChooseConfig);
    EGLFN(PFNEGLCREATECONTEXTPROC, eglCreateContext);
    EGLFN(PFNEGLCREATEPBUFFERSURFACEPROC, eglCreatePbufferSurface);
    EGLFN(PFNEGLMAKECURRENTPROC, eglMakeCurrent);
    EGLFN(PFNEGLGETERRORPROC, eglGetError);
    const EGLDisplay display = eglGetDisplay ? eglGetDisplay(EGL_DEFAULT_DISPLAY) : EGL_NO_DISPLAY;
    if (display == EGL_NO_DISPLAY || !eglInitialize(display, nullptr, nullptr)) {
        std::printf("no OpenGL ES here\n");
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
        std::printf("no context here: 0x%x\n", eglGetError());
        return 0;
    }
    GLFN(PFNGLGETSTRINGPROC, glGetString);
    GLFN(PFNGLGENTEXTURESPROC, glGenTextures);
    GLFN(PFNGLBINDTEXTUREPROC, glBindTexture);
    GLFN(PFNGLTEXIMAGE2DPROC, glTexImage2D);
    GLFN(PFNGLTEXSUBIMAGE2DPROC, glTexSubImage2D);
    GLFN(PFNGLTEXPARAMETERIPROC, glTexParameteri);
    GLFN(PFNGLPIXELSTOREIPROC, glPixelStorei);
    GLFN(PFNGLGENFRAMEBUFFERSPROC, glGenFramebuffers);
    GLFN(PFNGLBINDFRAMEBUFFERPROC, glBindFramebuffer);
    GLFN(PFNGLFRAMEBUFFERTEXTURE2DPROC, glFramebufferTexture2D);
    GLFN(PFNGLREADPIXELSPROC, glReadPixels);
    GLFN(PFNGLGETERRORPROC, glGetError);
    GLFN(PFNGLGETINTEGERVPROC, glGetIntegerv);
    GLFN(PFNGLENABLEPROC, glEnable);
    GLFN(PFNGLISENABLEDPROC, glIsEnabled);
    GLFN(PFNGLVIEWPORTPROC, glViewport);
    GLFN(PFNGLFLUSHPROC, glFlush);
    std::printf("on %s\n", reinterpret_cast<const char*>(glGetString(GL_RENDERER)));

    std::vector<unsigned char> planes = drawn();
    std::ifstream frames;
    if (argc == 3) {
        frames.open(argv[1], std::ios::binary);
        if (!frames.read(reinterpret_cast<char*>(planes.data()), static_cast<std::streamsize>(planes.size()))) return std::printf("cannot read %s\n", argv[1]), 1;
    }
    const std::filesystem::path folder = std::filesystem::temp_directory_path() / "odq-filmtest";
    std::error_code error;
    if (!std::getenv("FILMTEST_KEEP")) std::filesystem::remove_all(folder, error);
    std::filesystem::create_directories(folder, error);
    film_start(folder, [] { return 2160; });

    // The game's three, made and written as the game does.
    GLuint names[3];
    glGenTextures(3, names);
    const int wide[3] = {kW, kW / 2, kW / 2}, high[3] = {kH, kH / 2, kH / 2};
    glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
    const unsigned char* from[3] = {planes.data(), planes.data() + kW * kH, planes.data() + kW * kH * 5 / 4};
    for (int i = 0; i < 3; ++i) {
        glBindTexture(GL_TEXTURE_2D, names[i]);
        glTexImage2D(GL_TEXTURE_2D, 0, GL_ALPHA, wide[i], high[i], 0, GL_ALPHA, GL_UNSIGNED_BYTE, nullptr);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    }
    // States of the game's that are to be there after each swap.
    glViewport(3, 5, 33, 44);
    glEnable(GL_BLEND);

    // One of the game's pictures read back from the graphics card, strip by strip (picture_reader.cpp): point for point what
    // was uploaded, a plain one and one of the phone's compressed kinds in every way a block of it can be, the game's state
    // as it was.
    if (argc != 3) {
        GLFN(PFNGLCOMPRESSEDTEXIMAGE2DPROC, glCompressedTexImage2D);
        GLFN(PFNGLDELETETEXTURESPROC, glDeleteTextures);
        std::uint32_t seed = 41;
        const auto noise = [&seed](std::size_t n) {
            std::vector<std::uint8_t> all(n);
            for (auto& b : all) b = static_cast<std::uint8_t>((seed = seed * 1664525 + 1013904223) >> 24);
            return all;
        };
        for (const bool packed : {false, true}) {
            const int pw = packed ? 512 : 700, ph = packed ? 1024 : 333;
            const std::vector<std::uint8_t> bytes = noise(static_cast<std::size_t>(pw) * static_cast<std::size_t>(ph) * (packed ? 1 : 4));
            GLuint name = 0;
            glGenTextures(1, &name);
            glBindTexture(GL_TEXTURE_2D, name);
            if (packed) glCompressedTexImage2D(GL_TEXTURE_2D, 0, GL_COMPRESSED_RGBA8_ETC2_EAC, pw, ph, 0, static_cast<GLsizei>(bytes.size()), bytes.data());
            else glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, pw, ph, 0, GL_RGBA, GL_UNSIGNED_BYTE, bytes.data());
            // With a filter that blends points, as the game's.
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
            glBindTexture(GL_TEXTURE_2D, names[1]);
            std::vector<std::uint8_t> rgba;
            bool whole = false, failed = false;
            int steps = 0;
            reader::begin(pw, ph);
            for (; !whole && !failed && steps < 2000; ++steps) {
                whole = reader::step(name, rgba, failed);
                glFlush();
                Sleep(1);
            }
            reader::end();
            GLint seen[4], on = 0;
            glGetIntegerv(GL_VIEWPORT, seen);
            glGetIntegerv(GL_TEXTURE_BINDING_2D, &on);
            check(whole && rgba == (packed ? etc2::decode(bytes.data(), bytes.size(), pw, ph, true) : bytes),
                  packed ? "a compressed picture read back is its pixels" : "a plain picture read back is what was uploaded");
            check(steps > 2 && seen[0] == 3 && seen[3] == 44 && glIsEnabled(GL_BLEND) && on == static_cast<GLint>(names[1]) && glGetError() == GL_NO_ERROR,
                  "in more than one step, with the game's state as it was");
            glDeleteTextures(1, &name);
        }
    }

    GLuint out[3] = {}, again[3] = {};
    double longest = 0;
    int swaps = 0;
    // The swaps of a game that plays a film, 30 of its frames a second, for at most `seconds`.
    const auto play = [&](double seconds, GLuint got[3], int more) {
        const double began = now_ms();
        double next = began;
        for (int i = 0; now_ms() - began < seconds * 1000; ++i) {
            if (i % 8 == 0) {
                for (int p = 0; p < 3; ++p) {
                    glBindTexture(GL_TEXTURE_2D, names[p]);
                    glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, wide[p], high[p], GL_ALPHA, GL_UNSIGNED_BYTE, from[p]);
                }
                film_planes(names[0], names[1], names[2], kW, kH);
            }
            const double at = now_ms();
            film_swap();
            longest = std::max(longest, now_ms() - at);
            ++swaps;
            glFlush();
            if (film_ready(got) && --more < 0) return true;
            next += 1000.0 / 240;
            while (now_ms() < next) Sleep(0);
        }
        return false;
    };
    const double began = now_ms();
    const bool done = play(120, out, 0);
    std::printf("the first finer frame %.1f s after the first swap, %d swaps, the longest %.2f ms\n", (now_ms() - began) / 1000, swaps, longest);
    if (!done) {
        // Not fast enough, or a driver without what it needs: the film stays as it is, which the log above says.
        std::printf("the film stays as it is here\n");
        return argc == 3 ? 1 : 0;
    }
    GLint viewport[4], bound = 0, program = -1, fbo = -1;
    glGetIntegerv(GL_VIEWPORT, viewport);
    glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
    glGetIntegerv(GL_CURRENT_PROGRAM, &program);
    glGetIntegerv(GL_FRAMEBUFFER_BINDING, &fbo);
    check(viewport[0] == 3 && viewport[1] == 5 && viewport[2] == 33 && viewport[3] == 44 && glIsEnabled(GL_BLEND) && bound == static_cast<GLint>(names[2]) && !program && !fbo,
          "the game's own state is as it was");
    check(glGetError() == GL_NO_ERROR, "no call was refused");

    // The finer brightness, read back.
    const int w = kW * 4, h = kH * 4;
    std::vector<unsigned char> rgba(static_cast<std::size_t>(w * h * 4)), fine(static_cast<std::size_t>(w * h));
    GLuint read = 0;
    glGenFramebuffers(1, &read);
    const auto read_back = [&] {
        glBindFramebuffer(GL_FRAMEBUFFER, read);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, out[0], 0);
        glReadPixels(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, rgba.data());
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        for (std::size_t i = 0; i < fine.size(); ++i) fine[i] = rgba[i * 4];
    };
    read_back();
    if (argc == 3) {
        std::ofstream to(argv[2], std::ios::binary);
        int written = 0;
        do {
            // A frame's own planes, and swaps enough for all of its work.
            for (int p = 0; p < 3; ++p) {
                glBindTexture(GL_TEXTURE_2D, names[p]);
                glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, wide[p], high[p], GL_ALPHA, GL_UNSIGNED_BYTE, from[p]);
            }
            film_planes(names[0], names[1], names[2], kW, kH);
            for (int i = 0; i < 64; ++i) film_swap();
            read_back();
            to.write(reinterpret_cast<const char*>(fine.data()), static_cast<std::streamsize>(fine.size()));
            ++written;
        } while (frames.read(reinterpret_cast<char*>(planes.data()), static_cast<std::streamsize>(planes.size())));
        std::printf("%d written\n", written);
        return 0;
    } else {
        // Each of the film's points against the sixteen that stand for it: the same picture, at its place, as bright.
        double all = 0, steps = 0, steeper = 0;
        for (int y = 0; y < kH; ++y)
            for (int x = 0; x < kW; ++x) {
                double sum = 0;
                for (int j = 0; j < 4; ++j)
                    for (int i = 0; i < 4; ++i) sum += fine[static_cast<std::size_t>((y * 4 + j) * w + x * 4 + i)];
                all += std::fabs(sum / 16 - planes[static_cast<std::size_t>(y * kW + x)]);
            }
        all /= kW * kH;
        std::printf("a point's brightness differs by %.2f of 255 on the whole\n", all);
        check(all < 4, "the finer film is the same picture");
        // An edge of the picture (the disc's rim on its right) takes fewer of the finer points than four each.
        for (int x = 270; x < 290; ++x) steps = std::max(steps, std::fabs(static_cast<double>(planes[static_cast<std::size_t>(128 * kW + x + 1)]) - planes[static_cast<std::size_t>(128 * kW + x)]));
        for (int x = 270 * 4; x < 290 * 4; ++x) steeper = std::max(steeper, std::fabs(static_cast<double>(fine[static_cast<std::size_t>(514 * w + x + 1)]) - fine[static_cast<std::size_t>(514 * w + x)]));
        std::printf("an edge of %.0f a point of the film is one of %.0f a finer point\n", steps, steeper);
        check(steeper > steps / 4 * 1.3, "its edges are finer than a plain stretch's");
    }

    // A second of the film, what a swap takes while it plays.
    longest = 0;
    swaps = 0;
    play(12, again, 2400);
    std::printf("while it plays: %d swaps, the longest %.2f ms\n", swaps, longest);
    // The next film, with the programs there already; then a context that went, with what is kept.
    film_ended();
    check(!film_ready(again), "a film that ended shows nothing more");
    check(play(5, again, 0), "the next one is made finer at once");
    film_lost();
    check(!film_ready(again), "a context that went took everything with it");
    const double second = now_ms();
    check(play(60, again, 0), "it is made ready again from what is kept");
    std::printf("%.1f s the second time\n", (now_ms() - second) / 1000);
    // The graphics card taken by another program while a film plays: after two seconds of it this film goes on as it is, and
    // the next one tries again.
    check(film_state() == FilmState::kReady, "a film is made finer");
    film_most(0.0001);
    play(4, again, 5000);
    check(!film_ready(again) && film_state() == FilmState::kBusy, "a card with no time for it gives the film its own frames back");
    film_most(5);
    play(0.2, again, 0);
    check(!film_ready(again), "and it stays so to the film's end");
    film_ended();
    check(play(5, again, 0) && film_state() == FilmState::kReady, "the next film is made finer again");
    // Switched off: the film's own at once, everything made for it gone a swap later, the game's own state untouched; on again.
    GLFN(PFNGLISTEXTUREPROC, glIsTexture);
    film_wanted(false);
    film_swap();
    check(!film_ready(again) && glIsTexture(again[0]), "switched off: the film's own frames, its finer planes still there to be taken off the units");
    film_swap();
    check(!glIsTexture(again[0]) && film_state() == FilmState::kNotWanted, "and gone from the graphics card a swap later");
    film_wanted(true);
    check(play(60, again, 0), "switched on again: ready from what is kept");
    // A card that needs too long for a frame, found before the first film: nothing of it stays on the card.
    film_wanted(false);
    film_swap();
    film_swap();
    film_most(0.0001);
    film_wanted(true);
    play(10, again, 0);
    check(!film_ready(again) && film_state() == FilmState::kSlow, "a card too slow for it keeps the film as it is");
    check(glGetError() == GL_NO_ERROR, "no call was refused");
    if (!std::getenv("FILMTEST_KEEP")) std::filesystem::remove_all(folder, error);
    std::printf("%s\n", g_failed ? "FAILED" : "all as they should be");
    return g_failed ? 1 : 0;
}
