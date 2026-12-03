// What the player draws in the game's own context beside the game (a song's film, film.cpp; a picture read back,
// picture_reader.h): the calls of the host's OpenGL ES, and the game's state put back after.
#pragma once

#include <GLES3/gl3.h>

#include <algorithm>
#include <cstddef>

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
    X(PFNGLFENCESYNCPROC, glFenceSync) X(PFNGLDELETESYNCPROC, glDeleteSync) X(PFNGLCLIENTWAITSYNCPROC, glClientWaitSync)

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

}  // namespace player::own_gl
