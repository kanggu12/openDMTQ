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

// Whether the game's pictures are exchanged: set by a computer player before the game's first picture.
extern std::atomic<bool> g_sharper;

// A picture the game uploaded, as it uploaded it.
struct SharperPicture {
    std::uint64_t id = 0;  // one upload: a picture written again is another
    GLenum format = 0;     // its internal format (a compressed one, or GL_RGBA8)
    int w = 0, h = 0;
    std::vector<std::uint8_t> bytes;
};
// The larger one: BC7's blocks, the first level first, each half the one before.
struct SharperResult {
    std::uint64_t id = 0;
    struct Level {
        int w, h;
        std::vector<std::uint8_t> blocks;
    };
    std::vector<Level> levels;
};
// The player's side: takes a picture (any thread of the game's), says that one is gone, and gives a larger one that is
// ready (false: none now). Set before g_sharper.
struct SharperMaker {
    void (*take)(SharperPicture&&);
    void (*gone)(std::uint64_t id);
    bool (*ready)(SharperResult&);
};
extern std::atomic<const SharperMaker*> g_sharper_maker;

// The player's side for a song's film (desktop/film.cpp), which the game plays from three planes it writes anew for each of
// the film's frames: all called on the game's thread, its context current.
struct FilmMaker {
    void (*planes)(GLuint y, GLuint u, GLuint v, int w, int h);  // the three, just written
    void (*swap)();                                              // its work, a share at a swap
    bool (*ready)(GLuint out[3]);                                // the finer three, to be bound in their place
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
// Before each swap, the game's context current: a piece of a larger picture that is ready is uploaded, and the last piece
// exchanges the two. A piece is small, so that no frame waits for it.
void sharper_swap(EGLContext current);
// A context went, and its pictures with it: the game's, when it is the one its frames are drawn in, so that a name it gives
// out again in a new one stands for itself.
void sharper_context_destroyed(EGLContext context);
// For the player's log: pictures exchanged now and their bytes on the graphics card; what the work here took of the game's
// own thread since the last line, and its longest piece.
extern std::atomic<std::uint64_t> g_sharper_pictures, g_sharper_bytes, g_sharper_thread_ns, g_sharper_longest_ns;

}  // namespace arm32
