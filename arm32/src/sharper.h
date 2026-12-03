// The game's pictures (its textures) exchanged for larger ones a computer player makes of them (sharper.cpp): the game
// uploads its picture and binds it as it always did, and once the larger one is there the bridge binds that instead. The
// player's side, which makes them, is desktop/sharper_win32.cpp. On a phone none of this is on, and the bridge's texture
// calls pass through as they always did.
#pragma once

#include <EGL/egl.h>
#include <GLES3/gl3.h>

#include <atomic>
#include <cstdint>
#include <vector>

namespace arm32 {

// Whether the game's pictures are watched: set by a computer player before the game's first picture.
extern std::atomic<bool> g_sharper;
// Whether the larger ones are shown in their place: changed at any time, by any thread. Off, the ones there are let go over
// the next swaps and the game has its own back; on again, the player's side hands them out anew.
extern std::atomic<bool> g_sharper_show;

// A larger picture: BC7's blocks, the first level first, each half the one before.
struct SharperResult {
    std::uint64_t id = 0;
    struct Level {
        int w, h;
        std::vector<std::uint8_t> blocks;
    };
    std::vector<Level> levels;
};
// The player's side, set before g_sharper. An upload is known by its number: a picture written again is another.
struct SharperMaker {
    // A picture the game uploaded, whole: its internal format (a compressed one, or GL_RGBA8) and its bytes, there for the
    // call alone. On the game's thread.
    void (*take)(std::uint64_t id, GLenum format, int w, int h, const std::uint8_t* bytes, std::size_t size);
    void (*gone)(std::uint64_t id);
    // A larger one that is ready; false: none now.
    bool (*ready)(SharperResult&);
    // Before each swap, on the game's thread, its context current: work of its own there. `name` gives the game's own
    // picture for an upload, 0 once it is gone.
    void (*swap)(GLuint (*name)(std::uint64_t id));
    // The game's context went, and what the player's side made there.
    void (*lost)();
    // A larger one the graphics card did not take: no memory for it now, or (`never`) none of its kind at all.
    void (*refused)(std::uint64_t id, bool never);
};
extern std::atomic<const SharperMaker*> g_sharper_maker;

// The player's side for a song's film (desktop/film.cpp), which the game plays from three planes it writes anew for each of
// the film's frames: all called on the game's thread, its context current.
struct FilmMaker {
    void (*planes)(GLuint y, GLuint u, GLuint v, int w, int h);  // the three, just written
    void (*swap)();                                              // its work, a share at a swap
    bool (*ready)(GLuint out[3]);                                // the finer three, to be bound in their place, or none (any more)
    void (*ended)();                                             // the film's planes are gone
    void (*lost)();                                              // and all it made itself, with the context
};
extern std::atomic<const FilmMaker*> g_film_maker;

// The name to bind for the game's: the larger picture's once it is there (gl_special_glBindTexture's work).
GLuint sharper_bound(GLuint name);
// The game's own name for what is bound (its glGetIntegerv asks), and for the calls that attach a texture: those write to
// the game's own picture, whose larger one is then let go.
GLuint sharper_own(GLuint name);
void sharper_written(GLuint name);
// Before each swap, the game's context current: a level of a larger picture that is ready is uploaded, or a few of the small
// ones, with a rest after it, and the last exchanges the two. The larger one starts at its level of the game's own size and
// comes to its first within a quarter of a second: the change is no jump.
void sharper_swap(EGLContext current);
// A context went, and its pictures with it: the game's, when it is the one its frames are drawn in, so that a name it gives
// out again in a new one stands for itself.
void sharper_context_destroyed(EGLContext context);
// For the player's log: pictures exchanged now and their bytes on the graphics card; what the work here took of the game's
// own thread since the last line, and its longest piece.
extern std::atomic<std::uint64_t> g_sharper_pictures, g_sharper_bytes, g_sharper_thread_ns, g_sharper_longest_ns;

}  // namespace arm32
