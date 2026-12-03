// The game's pictures exchanged for larger ones (sharper.h). What the game does, measured: every picture is one texture of a
// fixed size (glTexStorage2D), written once, whole, with no smaller levels, and bound by its name from then on; its engine
// remembers what it bound and does not bind it again. So:
//
//   glTexStorage2D(EXT)                  a picture's size and format are noted
//   glCompressedTexSubImage2D,           the whole of it written: a copy of its bytes goes to the player's side; a part
//   glTexSubImage2D                      of it, or a second time: the larger one is let go first (a font's, a video's)
//   glBindTexture                        the larger one's name, once it is there
//   glTexParameter*                      reach the one that is bound: its filter between levels stays the larger one's
//   glDeleteTextures                     the larger one goes with the game's
//   glGetIntegerv, glFramebufferTexture2D (offscreen.cpp) the game's own name
//
// and at the swap the larger one is uploaded, a level at a time, then bound on every unit the game's own is bound on.
//
// A song's film is three pictures of one byte a pixel, the brightness and two colours at half its size, written whole for
// each of the film's frames, one after another: those go to the player's film side, and its three are bound in their place.
#include "sharper.h"

#include "gl_bridge.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <ctime>
#include <iterator>
#include <mutex>
#include <unordered_map>

#include <GLES2/gl2ext.h>

#ifndef GL_COMPRESSED_RGBA_BPTC_UNORM_EXT
#define GL_COMPRESSED_RGBA_BPTC_UNORM_EXT 0x8E8C
#endif
// ETC1's internal format, which OpenGL ES 2's extension names.
#ifndef GL_ETC1_RGB8_OES
#define GL_ETC1_RGB8_OES 0x8D64
#endif

namespace arm32 {

std::atomic<bool> g_sharper{false}, g_sharper_show{false};
std::atomic<const SharperMaker*> g_sharper_maker{nullptr};
std::atomic<const FilmMaker*> g_film_maker{nullptr};
std::atomic<std::uint64_t> g_sharper_pictures{0}, g_sharper_bytes{0}, g_sharper_thread_ns{0}, g_sharper_longest_ns{0};

namespace {

// Pictures smaller than this on a side, or thinner, are not the kind a larger one helps: a white point, a shade's strip.
constexpr int kLeast = 32;
// What a swap uploads: a level of a picture whole, and more of the small ones up to this together. In parts a level would cost
// far more: ANGLE fetches what it has back from the graphics card before each further part, and the game's thread waits for
// the card there (measured: 4 MB whole 1 ms, in five parts 2.6 ms, a part 11 ms at the most).
constexpr std::size_t kPiece = 768 * 1024;
// And for the time a swap's took the next ones rest this many times as long, so that a slow PC's frames with a piece in them
// stand alone and nine tenths of the game's time stay its own.
constexpr std::int64_t kRest = 9;
std::int64_t g_rest_until = 0;
// The most of the larger ones a swap lets go, when they are no longer to be shown.
constexpr int kLetGo = 8;

// What is known of one of the game's textures.
struct Own {
    GLenum format = 0;
    int w = 0, h = 0;
    std::uint64_t id = 0;  // the upload the player's side has, or had; 0 none
    GLuint big = 0;        // the larger one in its place
    std::size_t bytes = 0; // and what that one takes
};
std::mutex g_lock;
std::unordered_map<GLuint, Own> g_own;          // by the game's name
std::unordered_map<std::uint64_t, GLuint> g_ids;  // an upload to the game's name
std::uint64_t g_next = 1;
// The larger one's name by the game's and back, read at every bind without a lock: names past the table's end (a driver
// that numbers far) keep the game's own picture.
constexpr GLuint kNames = 16384;
std::atomic<GLuint> g_big[kNames], g_back[kNames];

// The context the game's frames are drawn in, as its last swap had it.
std::atomic<EGLContext> g_context{EGL_NO_CONTEXT};

// The larger one being uploaded: its texture, and how far it is.
struct Upload {
    SharperResult result;
    GLuint texture = 0;
    std::size_t level = 0;
    float fade = 0;  // the level it is shown from at first
};
Upload g_upload;

// The larger ones that just came: each from its level of the game's own size (the second, or the third of a picture four
// times as large) to its first in kFadeMs, in steps few enough for the sampler states they make.
struct Fade {
    GLuint texture;
    std::int64_t began;
    float from, at;
};
std::vector<Fade> g_fades;
constexpr double kFadeMs = 250;
constexpr float kFadeSteps = 16;

// The film that plays: its three planes, and whether the finer ones stand in their place.
struct Planes {
    GLuint name[3] = {};
    int w = 0, h = 0;
    bool exchanged = false;
};
Planes g_planes;
// The last one-byte pictures written, each from its corner: three that follow each other, the second and third half as wide
// and high as the first, are a film's.
Planes g_seen;
int g_seen_count = 0;

// The calls this file makes itself, the host's own.
struct Gl {
    void (*get_integer)(GLenum, GLint*);
    void (*get_parameter)(GLenum, GLenum, GLint*);
    void (*parameter)(GLenum, GLenum, GLint);
    void (*parameter_f)(GLenum, GLenum, GLfloat);
    void (*active)(GLenum);
    void (*bind)(GLenum, GLuint);
    void (*bind_buffer)(GLenum, GLuint);
    void (*gen)(GLsizei, GLuint*);
    void (*del)(GLsizei, const GLuint*);
    void (*storage)(GLenum, GLsizei, GLenum, GLsizei, GLsizei);
    void (*compressed)(GLenum, GLint, GLint, GLint, GLsizei, GLsizei, GLenum, GLsizei, const void*);
    GLenum (*error)();
    bool ok;
};
const Gl& gl() {
    static const Gl g = [] {
        Gl x{};
        auto get = [](auto& f, const char* name) {
            f = reinterpret_cast<std::decay_t<decltype(f)>>(gl_proc(name));
            return f != nullptr;
        };
        bool ok = get(x.get_integer, "glGetIntegerv");
        ok = get(x.get_parameter, "glGetTexParameteriv") && ok;
        ok = get(x.parameter, "glTexParameteri") && ok;
        ok = get(x.parameter_f, "glTexParameterf") && ok;
        ok = get(x.active, "glActiveTexture") && ok;
        ok = get(x.bind, "glBindTexture") && ok;
        ok = get(x.bind_buffer, "glBindBuffer") && ok;
        ok = get(x.gen, "glGenTextures") && ok;
        ok = get(x.del, "glDeleteTextures") && ok;
        ok = get(x.storage, "glTexStorage2D") && ok;
        ok = get(x.compressed, "glCompressedTexSubImage2D") && ok;
        ok = get(x.error, "glGetError") && ok;
        x.ok = ok;
        return x;
    }();
    return g;
}

// The game's name of what is bound on the active unit.
GLuint bound_own() {
    GLint name = 0;
    gl().get_integer(GL_TEXTURE_BINDING_2D, &name);
    return sharper_own(static_cast<GLuint>(name));
}

std::int64_t now_ns() {
    timespec t{};
    clock_gettime(CLOCK_MONOTONIC, &t);
    return static_cast<std::int64_t>(t.tv_sec) * 1000000000 + t.tv_nsec;
}

// What a piece of the work here took of the game's own thread since `began`, for the player's log.
void count(std::int64_t began) {
    const auto took = static_cast<std::uint64_t>(now_ns() - began);
    g_sharper_thread_ns.fetch_add(took, std::memory_order_relaxed);
    if (took > g_sharper_longest_ns.load(std::memory_order_relaxed)) g_sharper_longest_ns.store(took, std::memory_order_relaxed);
}

// The errors that stand now, taken: what is asked after this is of the calls in between. A context that went says so each
// time it is asked, so not without an end.
void no_errors() {
    for (int i = 0; i < 16 && gl().error() != GL_NO_ERROR; ++i) {}
}

// The player's side no longer needs an upload (g_lock held).
void forget_upload(Own& o) {
    if (!o.id) return;
    g_ids.erase(o.id);
    if (const SharperMaker* m = g_sharper_maker.load(std::memory_order_acquire)) m->gone(o.id);
    o.id = 0;
}

// On every unit that has `from` bound: `to`.
void rebind(GLuint from, GLuint to) {
    const Gl& g = gl();
    GLint active = GL_TEXTURE0, units = 0;
    g.get_integer(GL_ACTIVE_TEXTURE, &active);
    g.get_integer(GL_MAX_COMBINED_TEXTURE_IMAGE_UNITS, &units);
    for (int u = 0; u < std::min(units, 32); ++u) {
        g.active(GL_TEXTURE0 + static_cast<GLenum>(u));
        GLint was = 0;
        g.get_integer(GL_TEXTURE_BINDING_2D, &was);
        if (static_cast<GLuint>(was) == from) g.bind(GL_TEXTURE_2D, to);
    }
    g.active(static_cast<GLenum>(active));
}

// The larger one let go, the game's own in its place on every unit (g_lock held, a context of the game's current).
void let_go(GLuint name, Own& o, bool bound) {
    if (!o.big) return;
    const Gl& g = gl();
    if (name < kNames) g_big[name].store(0, std::memory_order_release);
    if (bound) rebind(o.big, name);
    if (o.big < kNames) g_back[o.big].store(0, std::memory_order_release);
    g_fades.erase(std::remove_if(g_fades.begin(), g_fades.end(), [&o](const Fade& f) { return f.texture == o.big; }), g_fades.end());
    g.del(1, &o.big);
    g_sharper_pictures.fetch_sub(1, std::memory_order_relaxed);
    g_sharper_bytes.fetch_sub(o.bytes, std::memory_order_relaxed);
    o.big = 0;
    o.bytes = 0;
}

// The bytes a format's picture takes, for the formats the player's side reads; 0 for another.
std::size_t size_of(GLenum format, int w, int h) {
    const std::size_t blocks = static_cast<std::size_t>((w + 3) / 4) * static_cast<std::size_t>((h + 3) / 4);
    switch (format) {
    case GL_COMPRESSED_RGBA8_ETC2_EAC: return blocks * 16;
    case GL_COMPRESSED_RGB8_ETC2:
    case GL_ETC1_RGB8_OES: return blocks * 8;
    case GL_RGBA8: return static_cast<std::size_t>(w) * static_cast<std::size_t>(h) * 4;
    default: return 0;
    }
}

// Before a write to the picture bound on the active unit: the game's own is what is written to.
void before_write() {
    const GLuint name = bound_own();
    std::lock_guard lock(g_lock);
    auto it = g_own.find(name);
    if (it == g_own.end()) return;
    let_go(name, it->second, true);
}

// After a write: the whole of the first level is a picture the player's side may take; anything else is one that changes
// as it is used (a font's letters come one after another).
void after_write(GLint level, GLint x, GLint y, GLsizei w, GLsizei h, const void* bytes, std::size_t size) {
    const Gl& g = gl();
    const GLuint name = bound_own();
    std::lock_guard lock(g_lock);
    auto it = g_own.find(name);
    if (it == g_own.end()) return;
    Own& o = it->second;
    const bool again = o.id != 0;
    forget_upload(o);
    if (level != 0 || x != 0 || y != 0 || w != o.w || h != o.h || again) {
        // From now on left as the game has it.
        g_own.erase(it);
        return;
    }
    const std::size_t want = size_of(o.format, o.w, o.h);
    GLint buffer = 0;
    g.get_integer(GL_PIXEL_UNPACK_BUFFER_BINDING, &buffer);
    const SharperMaker* m = g_sharper_maker.load(std::memory_order_acquire);
    // Read from a buffer of the graphics card's, or a kind not read here: as it is.
    if (!m || buffer || !bytes || !want || size < want || name >= kNames) return;
    const std::int64_t began = now_ns();
    o.id = g_next++;
    g_ids[o.id] = name;
    m->take(o.id, o.format, o.w, o.h, static_cast<const std::uint8_t*>(bytes), want);
    count(began);
}

void note_storage(GLenum target, GLsizei levels, GLenum format, GLsizei w, GLsizei h) {
    if (target != GL_TEXTURE_2D || w < kLeast || h < kLeast || !size_of(format, w, h)) return;
    const GLuint name = bound_own();
    if (!name) return;
    std::lock_guard lock(g_lock);
    Own& o = g_own[name];
    o = Own{};
    o.format = format;
    o.w = w;
    o.h = h;
}

// The film's own planes in the finer ones' place again.
void film_own(bool bound) {
    Planes& p = g_planes;
    if (!p.exchanged) return;
    for (GLuint name : p.name) {
        const GLuint fine = g_big[name].exchange(0);
        if (fine < kNames) g_back[fine].store(0);
        if (bound) rebind(fine, name);
    }
    p.exchanged = false;
}

// The film is over: its own planes bound again, its finer ones for the next film.
void film_over(bool bound) {
    Planes& p = g_planes;
    film_own(bound);
    const bool was = p.name[0] != 0;
    p = Planes{};
    if (const FilmMaker* m = g_film_maker.load(std::memory_order_acquire); m && was) m->ended();
}

// A one-byte picture written into `name` from its corner.
void film_written(const FilmMaker& m, GLuint name, int w, int h) {
    Planes& p = g_planes;
    const auto own = std::find(std::begin(p.name), std::end(p.name), name);
    if (own != std::end(p.name)) {
        // The film's next frame: whole with its third plane.
        if (own == std::begin(p.name) + 2) m.planes(p.name[0], p.name[1], p.name[2], p.w, p.h);
        return;
    }
    if (g_seen_count && w * 2 == g_seen.w && h * 2 == g_seen.h && name != g_seen.name[0] && name != g_seen.name[1]) {
        g_seen.name[g_seen_count] = name;
        if (++g_seen_count < 3) return;
        // Another film.
        film_over(true);
        p = g_seen;
        g_seen_count = 0;
        m.planes(p.name[0], p.name[1], p.name[2], p.w, p.h);
        return;
    }
    g_seen = Planes{};
    g_seen.name[0] = name;
    g_seen.w = w;
    g_seen.h = h;
    g_seen_count = 1;
}

}  // namespace

GLuint sharper_bound(GLuint name) {
    if (name >= kNames) return name;
    const GLuint big = g_big[name].load(std::memory_order_acquire);
    return big ? big : name;
}

GLuint sharper_own(GLuint name) {
    if (name >= kNames) return name;
    const GLuint own = g_back[name].load(std::memory_order_acquire);
    return own ? own : name;
}

void sharper_written(GLuint name) {
    // Drawn into from here on: not a picture that stands.
    if (!g_sharper.load(std::memory_order_relaxed) || !name) return;
    std::lock_guard lock(g_lock);
    auto it = g_own.find(name);
    if (it == g_own.end()) return;
    forget_upload(it->second);
    let_go(name, it->second, true);
    g_own.erase(it);
}

void sharper_context_destroyed(EGLContext context) {
    if (context == EGL_NO_CONTEXT || context != g_context.load()) return;
    g_context.store(EGL_NO_CONTEXT);
    std::lock_guard lock(g_lock);
    for (auto& [name, own] : g_own) {
        forget_upload(own);
        if (own.big) g_sharper_pictures.fetch_sub(1, std::memory_order_relaxed), g_sharper_bytes.fetch_sub(own.bytes, std::memory_order_relaxed);
    }
    g_own.clear();
    for (GLuint i = 0; i < kNames; ++i) {
        g_big[i].store(0);
        g_back[i].store(0);
    }
    g_upload = Upload{};
    g_fades.clear();
    g_planes = Planes{};
    g_seen_count = 0;
    if (const FilmMaker* film = g_film_maker.load(std::memory_order_acquire)) film->lost();
    if (const SharperMaker* m = g_sharper_maker.load(std::memory_order_acquire)) m->lost();
}

// The game's own picture for an upload, for the player's side.
GLuint own_name(std::uint64_t id) {
    std::lock_guard lock(g_lock);
    const auto at = g_ids.find(id);
    return at == g_ids.end() ? 0 : at->second;
}

// The larger ones that just came, a step nearer to their first level.
void fade_step() {
    const Gl& g = gl();
    GLint was = 0;
    g.get_integer(GL_TEXTURE_BINDING_2D, &was);
    const std::int64_t now = now_ns();
    for (Fade& f : g_fades) {
        const float left = f.from * (1 - static_cast<float>(std::min(1.0, static_cast<double>(now - f.began) / 1e6 / kFadeMs)));
        const float at = std::ceil(left * kFadeSteps) / kFadeSteps;
        if (at == f.at) continue;
        f.at = at;
        g.bind(GL_TEXTURE_2D, f.texture);
        g.parameter_f(GL_TEXTURE_2D, GL_TEXTURE_MIN_LOD, at);
    }
    g.bind(GL_TEXTURE_2D, static_cast<GLuint>(was));
    g_fades.erase(std::remove_if(g_fades.begin(), g_fades.end(), [](const Fade& f) { return f.at <= 0; }), g_fades.end());
}

// No longer to be shown: a few of the larger ones let go, the rest at the next swaps.
void let_some_go() {
    const std::int64_t began = now_ns();
    std::lock_guard lock(g_lock);
    if (g_upload.texture) gl().del(1, &g_upload.texture);
    g_upload = Upload{};
    int left = kLetGo;
    for (auto& [name, own] : g_own) {
        if (!own.big) continue;
        let_go(name, own, true);
        if (!--left) break;
    }
    count(began);
}

void sharper_swap(EGLContext current) {
    if (!g_sharper.load(std::memory_order_relaxed)) return;
    g_context.store(current, std::memory_order_relaxed);
    if (const FilmMaker* film = g_film_maker.load(std::memory_order_acquire)) {
        film->swap();
        Planes& p = g_planes;
        GLuint fine[3];
        const bool there = p.name[0] && film->ready(fine);
        // The first frame of a film done: from here on its planes' names are the finer ones'. None any more (switched off,
        // or the graphics card has no time for it): its own again.
        if (p.exchanged && !there) film_own(true);
        if (!p.exchanged && there) {
            p.exchanged = true;
            for (int i = 0; i < 3; ++i) {
                if (fine[i] >= kNames || p.name[i] >= kNames) return film_over(true);
                g_back[fine[i]].store(p.name[i], std::memory_order_release);
                g_big[p.name[i]].store(fine[i], std::memory_order_release);
                rebind(p.name[i], fine[i]);
            }
        }
    }
    const SharperMaker* m = g_sharper_maker.load(std::memory_order_acquire);
    const Gl& g = gl();
    if (!g.ok) return;
    if (!g_fades.empty()) fade_step();
    if (!g_sharper_show.load(std::memory_order_acquire) && (g_sharper_pictures.load(std::memory_order_relaxed) || g_upload.result.id)) let_some_go();
    if (!m) return;
    const std::int64_t swapping = now_ns();
    m->swap(own_name);
    count(swapping);
    Upload& u = g_upload;
    if (!g_sharper_show.load(std::memory_order_acquire) || (!u.result.id && !m->ready(u.result))) return;
    const std::int64_t began = now_ns();
    if (began < g_rest_until) return;
    std::lock_guard lock(g_lock);
    GLint was = 0, buffer = 0;
    g.get_integer(GL_TEXTURE_BINDING_2D, &was);
    g.get_integer(GL_PIXEL_UNPACK_BUFFER_BINDING, &buffer);
    if (buffer) g.bind_buffer(GL_PIXEL_UNPACK_BUFFER, 0);
    // The upload's picture as the game has it now; gone, or written again, and the larger one is for nothing.
    auto id = g_ids.find(u.result.id);
    const GLuint name = id == g_ids.end() ? 0 : id->second;
    auto own = g_own.find(name);
    const bool wanted = name && own != g_own.end() && own->second.id == u.result.id && !u.result.levels.empty();
    const bool first = !u.texture;
    bool done = false;
    GLenum error = GL_NO_ERROR;
    if (wanted) no_errors();
    if (wanted && first) {
        // The larger one's texture, with the game's own way of reading the picture.
        g.gen(1, &u.texture);
        GLint min = GL_LINEAR, mag = GL_LINEAR, s = GL_CLAMP_TO_EDGE, t = GL_CLAMP_TO_EDGE;
        g.bind(GL_TEXTURE_2D, name);
        g.get_parameter(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, &min);
        g.get_parameter(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, &mag);
        g.get_parameter(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, &s);
        g.get_parameter(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, &t);
        g.bind(GL_TEXTURE_2D, u.texture);
        g.storage(GL_TEXTURE_2D, static_cast<GLsizei>(u.result.levels.size()), GL_COMPRESSED_RGBA_BPTC_UNORM_EXT, u.result.levels[0].w, u.result.levels[0].h);
        // Between its levels too where the game reads smoothly: at a size near the game's own, the level of that size.
        g.parameter(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, min == GL_NEAREST ? GL_NEAREST : GL_LINEAR_MIPMAP_LINEAR);
        g.parameter(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, mag);
        g.parameter(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, s);
        g.parameter(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, t);
        // It shows its level of the game's own size first (fade_step).
        u.fade = min != GL_NEAREST ? std::log2(static_cast<float>(u.result.levels[0].w) / static_cast<float>(own->second.w)) : 0;
        if (u.fade > 0) g.parameter_f(GL_TEXTURE_2D, GL_TEXTURE_MIN_LOD, u.fade);
        error = u.texture < kNames ? g.error() : GL_INVALID_VALUE;
    } else if (wanted) {
        g.bind(GL_TEXTURE_2D, u.texture);
    }
    if (wanted && error == GL_NO_ERROR) {
        // The next level, and the ones after it that are small enough to go with it.
        std::size_t sent = 0;
        do {
            const auto& l = u.result.levels[u.level];
            g.compressed(GL_TEXTURE_2D, static_cast<GLint>(u.level), 0, 0, l.w, l.h, GL_COMPRESSED_RGBA_BPTC_UNORM_EXT, static_cast<GLsizei>(l.blocks.size()), l.blocks.data());
            sent += l.blocks.size();
            ++u.level;
        } while (u.level < u.result.levels.size() && sent + u.result.levels[u.level].blocks.size() <= kPiece);
        // ANGLE makes the texture at its first level: a card that has no memory for it says so here.
        error = g.error();
        done = error == GL_NO_ERROR && u.level == u.result.levels.size();
    }
    if (error != GL_NO_ERROR) {
        // Not whole, and never shown: the game's own stays. No memory now, or the context is going: the player's side tries it
        // again later; anything else (no BC7 here, which ANGLE has on every Direct3D 11 card): none of them from now on.
        const bool never = error != GL_OUT_OF_MEMORY && error != GL_CONTEXT_LOST_KHR;
        log("arm32: a larger picture of %dx%d is not taken by the graphics card (0x%x): the game's own stays", u.result.levels[0].w, u.result.levels[0].h, error);
        m->refused(u.result.id, never);
        g.bind(GL_TEXTURE_2D, static_cast<GLuint>(was));
        g.del(1, &u.texture);
    } else if (done) {
        // There: the two exchanged, on every unit that has the game's own bound now too.
        Own& o = own->second;
        // One from before still there (switched off and on between two swaps): this one in its place.
        let_go(name, o, true);
        o.big = u.texture;
        for (const auto& l : u.result.levels) o.bytes += l.blocks.size();
        g_back[u.texture].store(name, std::memory_order_release);
        g_big[name].store(u.texture, std::memory_order_release);
        g_sharper_pictures.fetch_add(1, std::memory_order_relaxed);
        g_sharper_bytes.fetch_add(o.bytes, std::memory_order_relaxed);
        g.bind(GL_TEXTURE_2D, static_cast<GLuint>(was));
        rebind(name, u.texture);
        if (u.fade > 0) g_fades.push_back({u.texture, now_ns(), u.fade, u.fade});
    } else {
        g.bind(GL_TEXTURE_2D, static_cast<GLuint>(was));
        if (!wanted && u.texture) g.del(1, &u.texture);
    }
    if (buffer) g.bind_buffer(GL_PIXEL_UNPACK_BUFFER, static_cast<GLuint>(buffer));
    if (done || !wanted || error != GL_NO_ERROR) u = Upload{};
    const std::int64_t now = now_ns();
    g_rest_until = now + (now - began) * kRest;
    count(began);
}

// ---------------------------------------------------------------------------------------------------------------------
// The game's calls (gl_bridge.h's specials).

#define ARM32_FN(type, name) static auto fn = reinterpret_cast<type>(gl_proc(#name))

std::uint64_t gl_special_glBindTexture(Thread& t) {
    ARM32_FN(void (*)(GLenum, GLuint), glBindTexture);
    Words w{t};
    auto target = static_cast<GLenum>(w.u32());
    auto name = static_cast<GLuint>(w.u32());
    if (!fn) return gl_missing("glBindTexture");
    fn(target, target == GL_TEXTURE_2D ? sharper_bound(name) : name);
    return 0;
}

std::uint64_t gl_special_glTexStorage2D(Thread& t) {
    ARM32_FN(void (*)(GLenum, GLsizei, GLenum, GLsizei, GLsizei), glTexStorage2D);
    Words w{t};
    auto target = static_cast<GLenum>(w.u32());
    auto levels = static_cast<GLsizei>(w.u32());
    auto format = static_cast<GLenum>(w.u32());
    auto width = static_cast<GLsizei>(w.u32());
    auto height = static_cast<GLsizei>(w.u32());
    if (!fn) return gl_missing("glTexStorage2D");
    fn(target, levels, format, width, height);
    if (g_sharper.load(std::memory_order_relaxed)) note_storage(target, levels, format, width, height);
    return 0;
}

std::uint64_t gl_special_glTexStorage2DEXT(Thread& t) {
    ARM32_FN(void (*)(GLenum, GLsizei, GLenum, GLsizei, GLsizei), glTexStorage2DEXT);
    Words w{t};
    auto target = static_cast<GLenum>(w.u32());
    auto levels = static_cast<GLsizei>(w.u32());
    auto format = static_cast<GLenum>(w.u32());
    auto width = static_cast<GLsizei>(w.u32());
    auto height = static_cast<GLsizei>(w.u32());
    if (!fn) return gl_missing("glTexStorage2DEXT");
    fn(target, levels, format, width, height);
    if (g_sharper.load(std::memory_order_relaxed)) note_storage(target, levels, format, width, height);
    return 0;
}

std::uint64_t gl_special_glCompressedTexSubImage2D(Thread& t) {
    ARM32_FN(void (*)(GLenum, GLint, GLint, GLint, GLsizei, GLsizei, GLenum, GLsizei, const void*), glCompressedTexSubImage2D);
    Words w{t};
    auto target = static_cast<GLenum>(w.u32());
    auto level = static_cast<GLint>(w.u32());
    auto x = static_cast<GLint>(w.u32());
    auto y = static_cast<GLint>(w.u32());
    auto width = static_cast<GLsizei>(w.u32());
    auto height = static_cast<GLsizei>(w.u32());
    auto format = static_cast<GLenum>(w.u32());
    auto size = static_cast<GLsizei>(w.u32());
    const void* data = gl_ptr(w.u32());
    if (!fn) return gl_missing("glCompressedTexSubImage2D");
    const bool on = g_sharper.load(std::memory_order_relaxed) && target == GL_TEXTURE_2D;
    if (on) before_write();
    fn(target, level, x, y, width, height, format, size, data);
    if (on) after_write(level, x, y, width, height, data, static_cast<std::size_t>(std::max(0, size)));
    return 0;
}

std::uint64_t gl_special_glTexSubImage2D(Thread& t) {
    ARM32_FN(void (*)(GLenum, GLint, GLint, GLint, GLsizei, GLsizei, GLenum, GLenum, const void*), glTexSubImage2D);
    Words w{t};
    auto target = static_cast<GLenum>(w.u32());
    auto level = static_cast<GLint>(w.u32());
    auto x = static_cast<GLint>(w.u32());
    auto y = static_cast<GLint>(w.u32());
    auto width = static_cast<GLsizei>(w.u32());
    auto height = static_cast<GLsizei>(w.u32());
    auto format = static_cast<GLenum>(w.u32());
    auto type = static_cast<GLenum>(w.u32());
    const void* data = gl_ptr(w.u32());
    if (!fn) return gl_missing("glTexSubImage2D");
    const bool on = g_sharper.load(std::memory_order_relaxed) && target == GL_TEXTURE_2D;
    const FilmMaker* film = on && format == GL_ALPHA && type == GL_UNSIGNED_BYTE ? g_film_maker.load(std::memory_order_acquire) : nullptr;
    if (film) {
        // One byte a pixel: a film's plane, or the letters of a font, which come in parts. Written to the game's own
        // picture, whatever stands for it.
        GLint was = 0;
        gl().get_integer(GL_TEXTURE_BINDING_2D, &was);
        const GLuint name = sharper_own(static_cast<GLuint>(was));
        if (name != static_cast<GLuint>(was)) gl().bind(GL_TEXTURE_2D, name);
        fn(target, level, x, y, width, height, format, type, data);
        if (name < kNames && level == 0 && x == 0 && y == 0) film_written(*film, name, width, height);
        if (name != static_cast<GLuint>(was)) gl().bind(GL_TEXTURE_2D, static_cast<GLuint>(was));
        return 0;
    }
    if (on) before_write();
    fn(target, level, x, y, width, height, format, type, data);
    if (on) {
        // Plain RGBA, its rows one after another with nothing between: four bytes a pixel need no padding.
        const std::size_t size = format == GL_RGBA && type == GL_UNSIGNED_BYTE ? static_cast<std::size_t>(width) * static_cast<std::size_t>(height) * 4 : 0;
        after_write(level, x, y, width, height, data, size);
    }
    return 0;
}

std::uint64_t gl_special_glDeleteTextures(Thread& t) {
    ARM32_FN(void (*)(GLsizei, const GLuint*), glDeleteTextures);
    Words w{t};
    auto n = static_cast<GLsizei>(w.u32());
    auto* names = static_cast<const GLuint*>(gl_ptr(w.u32()));
    if (!fn) return gl_missing("glDeleteTextures");
    if (g_sharper.load(std::memory_order_relaxed) && names) {
        std::lock_guard lock(g_lock);
        for (GLsizei i = 0; i < n; ++i) {
            // A film's plane goes: the film is over.
            if (names[i] && std::find(std::begin(g_planes.name), std::end(g_planes.name), names[i]) != std::end(g_planes.name)) film_over(false);
            if (g_seen_count && names[i] == g_seen.name[0]) g_seen_count = 0;
            auto it = g_own.find(names[i]);
            if (it == g_own.end()) continue;
            forget_upload(it->second);
            // A texture deleted is unbound by OpenGL itself: the larger one's units are left at 0 as the game's would be.
            let_go(names[i], it->second, false);
            g_own.erase(it);
        }
    }
    fn(n, names);
    return 0;
}

// The larger picture's filter between its levels stays when the game sets its own picture's, which has one level.
std::uint64_t gl_special_glTexParameteri(Thread& t) {
    ARM32_FN(void (*)(GLenum, GLenum, GLint), glTexParameteri);
    Words w{t};
    auto target = static_cast<GLenum>(w.u32());
    auto what = static_cast<GLenum>(w.u32());
    auto value = static_cast<GLint>(w.u32());
    if (!fn) return gl_missing("glTexParameteri");
    if (g_sharper.load(std::memory_order_relaxed) && target == GL_TEXTURE_2D && what == GL_TEXTURE_MIN_FILTER && value != GL_NEAREST) {
        GLint name = 0;
        gl().get_integer(GL_TEXTURE_BINDING_2D, &name);
        if (static_cast<GLuint>(name) < kNames && g_back[name].load(std::memory_order_acquire)) value = GL_LINEAR_MIPMAP_LINEAR;
    }
    fn(target, what, value);
    return 0;
}

}  // namespace arm32
