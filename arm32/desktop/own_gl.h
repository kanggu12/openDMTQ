// What the player draws in the game's own context beside the game (a song's film, film.cpp; a picture read back,
// picture_reader.h; a broadcast's picture, live_picture.cpp): the calls of the host's OpenGL ES, the game's state put back
// after, and the graphics card's time for it.
#pragma once

#include <GLES3/gl3.h>
// After it: the extensions' names are made of its types.
#include <GLES2/gl2ext.h>

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iterator>

// The host's OpenGL ES, as src/gl_bridge.h has it; declared here alone, so that a check can do without the runtime.
namespace arm32 {
void* gl_proc(const char* name);
}

namespace player::own_gl {

// The calls of the host's OpenGL ES.
#define PLAYER_GL(X)                                                                                                                      \
    X(PFNGLGETINTEGERVPROC, glGetIntegerv) X(PFNGLGETBOOLEANVPROC, glGetBooleanv) X(PFNGLISENABLEDPROC, glIsEnabled)                     \
    X(PFNGLENABLEPROC, glEnable) X(PFNGLDISABLEPROC, glDisable) X(PFNGLCOLORMASKPROC, glColorMask) X(PFNGLVIEWPORTPROC, glViewport)       \
    X(PFNGLGENTEXTURESPROC, glGenTextures) X(PFNGLBINDTEXTUREPROC, glBindTexture) X(PFNGLACTIVETEXTUREPROC, glActiveTexture)              \
    X(PFNGLTEXSTORAGE2DPROC, glTexStorage2D) X(PFNGLTEXPARAMETERIPROC, glTexParameteri) X(PFNGLBINDSAMPLERPROC, glBindSampler)            \
    X(PFNGLGENFRAMEBUFFERSPROC, glGenFramebuffers) X(PFNGLBINDFRAMEBUFFERPROC, glBindFramebuffer)                                         \
    X(PFNGLFRAMEBUFFERTEXTURE2DPROC, glFramebufferTexture2D) X(PFNGLDRAWBUFFERSPROC, glDrawBuffers)                                       \
    X(PFNGLCHECKFRAMEBUFFERSTATUSPROC, glCheckFramebufferStatus) X(PFNGLCREATESHADERPROC, glCreateShader)                                 \
    X(PFNGLSHADERSOURCEPROC, glShaderSource) X(PFNGLCOMPILESHADERPROC, glCompileShader) X(PFNGLCREATEPROGRAMPROC, glCreateProgram)        \
    X(PFNGLATTACHSHADERPROC, glAttachShader) X(PFNGLLINKPROGRAMPROC, glLinkProgram) X(PFNGLGETPROGRAMIVPROC, glGetProgramiv)              \
    X(PFNGLGETPROGRAMINFOLOGPROC, glGetProgramInfoLog) X(PFNGLGETSHADERINFOLOGPROC, glGetShaderInfoLog)                                   \
    X(PFNGLUSEPROGRAMPROC, glUseProgram) X(PFNGLGETUNIFORMLOCATIONPROC, glGetUniformLocation) X(PFNGLUNIFORM1IPROC, glUniform1i)          \
    X(PFNGLGENVERTEXARRAYSPROC, glGenVertexArrays) X(PFNGLBINDVERTEXARRAYPROC, glBindVertexArray) X(PFNGLDRAWARRAYSPROC, glDrawArrays)    \
    X(PFNGLGETSTRINGPROC, glGetString) X(PFNGLPROGRAMBINARYPROC, glProgramBinary) X(PFNGLGETPROGRAMBINARYPROC, glGetProgramBinary)       \
    X(PFNGLPROGRAMPARAMETERIPROC, glProgramParameteri) X(PFNGLDELETEPROGRAMPROC, glDeleteProgram)                                        \
    X(PFNGLDELETETEXTURESPROC, glDeleteTextures) X(PFNGLDELETEFRAMEBUFFERSPROC, glDeleteFramebuffers)                                     \
    X(PFNGLDELETEVERTEXARRAYSPROC, glDeleteVertexArrays) X(PFNGLREADPIXELSPROC, glReadPixels) X(PFNGLPIXELSTOREIPROC, glPixelStorei)      \
    X(PFNGLGENBUFFERSPROC, glGenBuffers) X(PFNGLDELETEBUFFERSPROC, glDeleteBuffers) X(PFNGLBINDBUFFERPROC, glBindBuffer)                  \
    X(PFNGLBUFFERDATAPROC, glBufferData) X(PFNGLMAPBUFFERRANGEPROC, glMapBufferRange) X(PFNGLUNMAPBUFFERPROC, glUnmapBuffer)              \
    X(PFNGLFENCESYNCPROC, glFenceSync) X(PFNGLDELETESYNCPROC, glDeleteSync) X(PFNGLCLIENTWAITSYNCPROC, glClientWaitSync)                  \
    X(PFNGLBLITFRAMEBUFFERPROC, glBlitFramebuffer) X(PFNGLUNIFORM1FPROC, glUniform1f) X(PFNGLUNIFORM2FPROC, glUniform2f)                  \
    X(PFNGLUNIFORM2IPROC, glUniform2i) X(PFNGLDELETESHADERPROC, glDeleteShader) X(PFNGLGETSHADERIVPROC, glGetShaderiv)

struct Gl {
#define X(type, name) type name = nullptr;
    PLAYER_GL(X)
#undef X
    bool ok = true;
};
inline const Gl& gl() {
    static const Gl g = [] {
        Gl x;
#define X(type, name)                                                  \
    x.name = reinterpret_cast<type>(arm32::gl_proc(#name));            \
    x.ok = x.ok && x.name;
        PLAYER_GL(X)
#undef X
        return x;
    }();
    return g;
}

constexpr GLenum kSwitches[] = {GL_SCISSOR_TEST, GL_BLEND, GL_DEPTH_TEST, GL_STENCIL_TEST, GL_CULL_FACE, GL_RASTERIZER_DISCARD, GL_DITHER};
// The most pictures a step reads.
constexpr int kUnits = 16;

struct Saved {
    GLint draw = 0, read = 0, program = 0, active = 0, vertex_array = 0, viewport[4] = {}, textures[kUnits] = {}, samplers[kUnits] = {};
    GLboolean mask[4] = {}, on[sizeof kSwitches / sizeof kSwitches[0]] = {};
    int units = 0;
    // `own`: the caller's vertex array, made at its first time.
    void save(int how_many, GLuint& own) {
        const Gl& g = gl();
        units = how_many;
        g.glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &draw);
        g.glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &read);
        g.glGetIntegerv(GL_CURRENT_PROGRAM, &program);
        g.glGetIntegerv(GL_VERTEX_ARRAY_BINDING, &vertex_array);
        g.glGetIntegerv(GL_VIEWPORT, viewport);
        g.glGetBooleanv(GL_COLOR_WRITEMASK, mask);
        for (std::size_t i = 0; i < sizeof kSwitches / sizeof kSwitches[0]; ++i) {
            on[i] = g.glIsEnabled(kSwitches[i]);
            if (on[i]) g.glDisable(kSwitches[i]);
        }
        g.glGetIntegerv(GL_ACTIVE_TEXTURE, &active);
        for (int u = 0; u < units; ++u) {
            g.glActiveTexture(GL_TEXTURE0 + static_cast<GLenum>(u));
            g.glGetIntegerv(GL_TEXTURE_BINDING_2D, &textures[u]);
            g.glGetIntegerv(GL_SAMPLER_BINDING, &samplers[u]);
            if (samplers[u]) g.glBindSampler(static_cast<GLuint>(u), 0);
        }
        g.glColorMask(GL_TRUE, GL_TRUE, GL_TRUE, GL_TRUE);
        if (!own) g.glGenVertexArrays(1, &own);
        g.glBindVertexArray(own);
    }
    void restore() const {
        const Gl& g = gl();
        for (int u = units - 1; u >= 0; --u) {
            g.glActiveTexture(GL_TEXTURE0 + static_cast<GLenum>(u));
            g.glBindTexture(GL_TEXTURE_2D, static_cast<GLuint>(textures[u]));
            if (samplers[u]) g.glBindSampler(static_cast<GLuint>(u), static_cast<GLuint>(samplers[u]));
        }
        g.glActiveTexture(static_cast<GLenum>(active));
        for (std::size_t i = 0; i < sizeof kSwitches / sizeof kSwitches[0]; ++i)
            if (on[i]) g.glEnable(kSwitches[i]);
        g.glColorMask(mask[0], mask[1], mask[2], mask[3]);
        g.glViewport(viewport[0], viewport[1], viewport[2], viewport[3]);
        g.glBindVertexArray(static_cast<GLuint>(vertex_array));
        g.glUseProgram(static_cast<GLuint>(program));
        g.glBindFramebuffer(GL_READ_FRAMEBUFFER, static_cast<GLuint>(read));
        g.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, static_cast<GLuint>(draw));
    }
};

// The graphics card's own time for a piece of work: elapsed-time queries, each read once it is there.
struct Queries {
    PFNGLGENQUERIESEXTPROC gen = nullptr;
    PFNGLBEGINQUERYEXTPROC begin = nullptr;
    PFNGLENDQUERYEXTPROC end = nullptr;
    PFNGLGETQUERYOBJECTUIVEXTPROC available = nullptr;
    PFNGLGETQUERYOBJECTUI64VEXTPROC result = nullptr;
    bool ok = false;
};
inline const Queries& queries() {
    static const Queries q = [] {
        Queries x;
        x.gen = reinterpret_cast<PFNGLGENQUERIESEXTPROC>(arm32::gl_proc("glGenQueriesEXT"));
        x.begin = reinterpret_cast<PFNGLBEGINQUERYEXTPROC>(arm32::gl_proc("glBeginQueryEXT"));
        x.end = reinterpret_cast<PFNGLENDQUERYEXTPROC>(arm32::gl_proc("glEndQueryEXT"));
        x.available = reinterpret_cast<PFNGLGETQUERYOBJECTUIVEXTPROC>(arm32::gl_proc("glGetQueryObjectuivEXT"));
        x.result = reinterpret_cast<PFNGLGETQUERYOBJECTUI64VEXTPROC>(arm32::gl_proc("glGetQueryObjectui64vEXT"));
        const char* can = reinterpret_cast<const char*>(gl().glGetString(GL_EXTENSIONS));
        x.ok = x.gen && x.begin && x.end && x.available && x.result && can && std::strstr(can, "GL_EXT_disjoint_timer_query");
        return x;
    }();
    return q;
}
// A query's milliseconds, or less than nothing while they are not there.
inline double milliseconds(GLuint query) {
    GLuint there = 0;
    queries().available(query, GL_QUERY_RESULT_AVAILABLE_EXT, &there);
    if (!there) return -1;
    GLuint64 ns = 0;
    queries().result(query, GL_QUERY_RESULT_EXT, &ns);
    return static_cast<double>(ns) / 1e6;
}

// The time of work that is done again and again: a ring of queries, each read when its turn comes again, long after its frame.
struct Timer {
    static constexpr int kRing = 64;
    GLuint query[kRing] = {};
    bool waits[kRing] = {};
    int next = 0;
    double ms = 0, longest = 0;
    std::uint64_t swaps = 0;
    bool open = false;

    // From 0 again, in the same context: its queries are used on.
    void forget() {
        ms = longest = 0;
        swaps = 0;
    }
    // The same, and what is not read yet counts no more either: the next time is one of work begun after this.
    void begin_anew() {
        forget();
        std::fill(std::begin(waits), std::end(waits), false);
    }
    void begin() {
        if (!query[0]) queries().gen(kRing, query);
        if (waits[next]) {
            const double took = milliseconds(query[next]);
            if (took < 0) return;
            waits[next] = false;
            ms += took;
            longest = std::max(longest, took);
            ++swaps;
        }
        queries().begin(GL_TIME_ELAPSED_EXT, query[next]);
        open = true;
    }
    void end() {
        if (!open) return;
        queries().end(GL_TIME_ELAPSED_EXT);
        open = false;
        waits[next] = true;
        next = (next + 1) % kRing;
    }
};

}  // namespace player::own_gl
