#include "picture_reader.h"

#include "own_gl.h"

#include <algorithm>
#include <cstring>

namespace player::reader {

namespace {

using own_gl::gl;

// The most a strip holds: a few hundred KB, drawn, read and copied in a small part of a frame's time.
constexpr int kStrip = 512 * 1024;

// The picture's own points, one for one: no filter reads between them, and a compressed picture comes out as its pixels.
const char* const kVertex = R"(#version 300 es
void main() { gl_Position = vec4(vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2)) * 2.0 - 1.0, 0.0, 1.0); }
)";
const char* const kFragment = R"(#version 300 es
precision highp float;
precision highp int;
uniform highp sampler2D picture;
uniform int row;
out vec4 colour;
void main() { colour = texelFetch(picture, ivec2(gl_FragCoord.xy) + ivec2(0, row), 0); }
)";

struct Reader {
    GLuint program = 0, vertex_array = 0;
    GLint row_at = -1;
    bool refused = false;
    // The picture being read: its strip's texture and buffer, how far it is, and the mark the graphics card passes when the
    // strip is in the buffer.
    GLuint strip = 0, fbo = 0, buffer = 0;
    GLsync done = nullptr;
    int w = 0, h = 0, rows = 0, row = 0;
    std::vector<std::uint8_t> all;
};
Reader g_reader;

// The program, made at the first picture: two lines, no time at all beside the game's own.
bool ready() {
    Reader& r = g_reader;
    if (r.program || r.refused) return !r.refused;
    const auto& g = gl();
    r.program = g.glCreateProgram();
    for (const GLenum kind : {GL_VERTEX_SHADER, GL_FRAGMENT_SHADER}) {
        const GLuint shader = g.glCreateShader(kind);
        const char* text = kind == GL_VERTEX_SHADER ? kVertex : kFragment;
        g.glShaderSource(shader, 1, &text, nullptr);
        g.glCompileShader(shader);
        g.glAttachShader(r.program, shader);
    }
    g.glLinkProgram(r.program);
    GLint linked = 0;
    g.glGetProgramiv(r.program, GL_LINK_STATUS, &linked);
    r.refused = !linked;
    r.row_at = g.glGetUniformLocation(r.program, "row");
    return !r.refused;
}

// A strip drawn and on its way into the buffer.
void ask(GLuint name) {
    Reader& r = g_reader;
    const auto& g = gl();
    own_gl::Saved saved;
    saved.save(1, r.vertex_array);
    GLint pack = 0, alignment = 4;
    g.glGetIntegerv(GL_PIXEL_PACK_BUFFER_BINDING, &pack);
    g.glGetIntegerv(GL_PACK_ALIGNMENT, &alignment);
    g.glActiveTexture(GL_TEXTURE0);
    if (!r.strip) {
        g.glGenTextures(1, &r.strip);
        g.glBindTexture(GL_TEXTURE_2D, r.strip);
        g.glTexStorage2D(GL_TEXTURE_2D, 1, GL_RGBA8, r.w, r.rows);
        g.glGenFramebuffers(1, &r.fbo);
        g.glBindFramebuffer(GL_FRAMEBUFFER, r.fbo);
        g.glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, r.strip, 0);
        g.glGenBuffers(1, &r.buffer);
        g.glBindBuffer(GL_PIXEL_PACK_BUFFER, r.buffer);
        g.glBufferData(GL_PIXEL_PACK_BUFFER, static_cast<GLsizeiptr>(r.w) * r.rows * 4, nullptr, GL_STREAM_READ);
    }
    g.glBindFramebuffer(GL_FRAMEBUFFER, r.fbo);
    g.glBindTexture(GL_TEXTURE_2D, name);
    g.glUseProgram(r.program);
    g.glUniform1i(r.row_at, r.row);
    const int rows = std::min(r.rows, r.h - r.row);
    g.glViewport(0, 0, r.w, rows);
    g.glDrawArrays(GL_TRIANGLES, 0, 3);
    g.glBindBuffer(GL_PIXEL_PACK_BUFFER, r.buffer);
    g.glPixelStorei(GL_PACK_ALIGNMENT, 4);
    g.glReadPixels(0, 0, r.w, rows, GL_RGBA, GL_UNSIGNED_BYTE, nullptr);
    r.done = g.glFenceSync(GL_SYNC_GPU_COMMANDS_COMPLETE, 0);
    g.glPixelStorei(GL_PACK_ALIGNMENT, alignment);
    g.glBindBuffer(GL_PIXEL_PACK_BUFFER, static_cast<GLuint>(pack));
    saved.restore();
}

}  // namespace

void begin(int w, int h) {
    end();
    Reader& r = g_reader;
    r.w = w;
    r.h = h;
    r.rows = std::clamp(kStrip / (w * 4), 1, h);
    r.row = 0;
    // Its room alone: the memory comes with each strip, not all of it (16 MB of a picture of 2048x2048) at one swap.
    r.all.reserve(static_cast<std::size_t>(w) * static_cast<std::size_t>(h) * 4);
}

bool step(GLuint name, std::vector<std::uint8_t>& rgba, bool& failed) {
    Reader& r = g_reader;
    const auto& g = gl();
    failed = !g.ok || !ready();
    if (failed) return false;
    if (!r.done) {
        ask(name);
        return false;
    }
    // Not waited for: a swap later it is there, or two.
    const GLenum there = g.glClientWaitSync(r.done, 0, 0);
    if (there == GL_TIMEOUT_EXPIRED) return false;
    g.glDeleteSync(r.done);
    r.done = nullptr;
    const int rows = std::min(r.rows, r.h - r.row);
    const std::size_t line = static_cast<std::size_t>(r.w) * 4, size = line * static_cast<std::size_t>(rows);
    GLint pack = 0;
    g.glGetIntegerv(GL_PIXEL_PACK_BUFFER_BINDING, &pack);
    g.glBindBuffer(GL_PIXEL_PACK_BUFFER, r.buffer);
    const void* from = there == GL_WAIT_FAILED ? nullptr : g.glMapBufferRange(GL_PIXEL_PACK_BUFFER, 0, static_cast<GLsizeiptr>(size), GL_MAP_READ_BIT);
    if (from) {
        const auto* bytes = static_cast<const std::uint8_t*>(from);
        r.all.insert(r.all.end(), bytes, bytes + size);
        g.glUnmapBuffer(GL_PIXEL_PACK_BUFFER);
    }
    g.glBindBuffer(GL_PIXEL_PACK_BUFFER, static_cast<GLuint>(pack));
    failed = !from;
    r.row += rows;
    if (failed || r.row < r.h) return false;
    rgba = std::move(r.all);
    end();
    return true;
}

void end() {
    Reader& r = g_reader;
    const auto& g = gl();
    if (r.done) g.glDeleteSync(r.done);
    if (r.strip) g.glDeleteTextures(1, &r.strip);
    if (r.fbo) g.glDeleteFramebuffers(1, &r.fbo);
    if (r.buffer) g.glDeleteBuffers(1, &r.buffer);
    r.done = nullptr;
    r.strip = r.fbo = r.buffer = 0;
    r.all = {};
    r.row = r.h = 0;
}

void lost() { g_reader = Reader{}; }

}  // namespace player::reader
