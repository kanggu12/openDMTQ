// A song's film made finer, as it plays: each of its frames, 512x256, goes through three small networks for drawn pictures
// on the graphics card (Anime4K's "Restore" VL, which takes the compression's smear and steps off the lines, then its
// "Upscale x2" VL and M: third_party/anime4k, as their author wrote them) and comes out with its brightness at 2048x1024,
// which the game then stretches twice at most where it stretched eight times. The colours' two planes stay as fine as they
// are, an eye takes the edges from the brightness.
//
// The game's own frames come first:
//   - a film's frame lasts eight of the game's at 240 a second, so its thirty passes are shared out over the swaps of the
//     next sixteen milliseconds: no frame of the game carries more than a few. The colours wait for the brightness, so that
//     the three planes always belong together; the film is that much later, half of one of its own frames;
//   - the programs are made at the first start by a thread of their own, in a context of its own on a display of its own: to
//     make one takes ANGLE up to a sixth of a second, part of it only as the program is drawn with the first time. They are
//     kept in the pictures' folder and read back, one at a swap, by the game's thread;
//   - the steps are then timed on the graphics card itself, a step at a swap: a card that would need more than kMost of its
//     time for each of the film's frames keeps the film as it is.
#include "film.h"

#include "sharper.h"
#include "sharper_names.h"

#include "../src/host.h"

#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <EGL/eglext_angle.h>
#include <GLES2/gl2ext.h>
#include <GLES3/gl3.h>
#include <windows.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <map>
#include <string>
#include <thread>
#include <vector>

// The host's OpenGL ES, as src/gl_bridge.h has it; declared here alone, so that a check can have the film without the runtime.
namespace arm32 {
void* gl_proc(const char* name);
}

// The three networks' shaders as their files, put into the program by the assembler.
__asm__(".section .rdata,\"dr\"\n"
        ".globl odq_film_restore\nodq_film_restore:\n.incbin \"" ANIME4K_DIR "/Anime4K_Restore_CNN_VL.glsl\"\n.byte 0\n"
        ".globl odq_film_larger\nodq_film_larger:\n.incbin \"" ANIME4K_DIR "/Anime4K_Upscale_CNN_x2_VL.glsl\"\n.byte 0\n"
        ".globl odq_film_again\nodq_film_again:\n.incbin \"" ANIME4K_DIR "/Anime4K_Upscale_CNN_x2_M.glsl\"\n.byte 0\n"
        ".text\n");
extern "C" const char odq_film_restore[], odq_film_larger[], odq_film_again[];

namespace player {

namespace {

// The calls of the host's OpenGL ES.
#define FILM_GL(X)                                                                                                                      \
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
    X(PFNGLPROGRAMPARAMETERIPROC, glProgramParameteri) X(PFNGLDELETEPROGRAMPROC, glDeleteProgram)

struct Gl {
#define X(type, name) type name = nullptr;
    FILM_GL(X)
#undef X
    bool ok = true;
};
const Gl& gl() {
    static const Gl g = [] {
        Gl x;
#define X(type, name)                                                  \
    x.name = reinterpret_cast<type>(arm32::gl_proc(#name));            \
    x.ok = x.ok && x.name;
        FILM_GL(X)
#undef X
        return x;
    }();
    return g;
}

const char* const kVertex = R"(#version 300 es
out highp vec2 place;
void main() {
    vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    place = p;
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
)";
const char* const kHead = "#version 300 es\nprecision highp float;\nprecision highp int;\nprecision highp sampler2D;\nin vec2 place;\n";

// A picture one step writes and later ones read.
struct Shape {
    GLenum format;
    int w, h;
};
// One draw: what it reads, in its units' order, and the pictures it writes at once.
struct Step {
    std::string source;
    std::vector<std::string> in;  // the pictures' names, for its samplers
    std::vector<int> from;        // and their places among the plan's pictures; -1, -2, -3: the game's planes
    std::vector<int> to;
    int w = 0, h = 0;
};
struct Plan {
    std::vector<Shape> pictures;
    std::vector<Step> steps;
    int out[3] = {};  // the three the game binds in the end
};

// The plan's things in one context.
struct Made {
    std::vector<GLuint> pictures, programs, fbos, queries;
};

// A program as the graphics driver keeps it.
struct Kept {
    GLenum format = 0;
    std::vector<char> bytes;
};

enum class Stage { kNone, kMaking, kPictures, kPrograms, kFirst, kTiming, kReady, kOff };
struct Film {
    Stage stage = Stage::kNone;
    Plan plan;
    Made made;
    std::vector<double> ms;       // the least of the graphics card's time each step took in the trial
    std::size_t at = 0;           // the next step of the stage's own, or of the frame's
    GLuint vertex_array = 0;
    GLuint planes[3] = {};        // the game's, as written last
    bool working = false, shown = false;
    bool anew = false;            // the kept programs were refused: they are made again, once
    std::int64_t began = 0;
    // What it took, for the log.
    double longest_ms = 0, longest[8] = {};  // the second by stage, while it is made ready
    int rounds = 0;                          // of the trial
    std::uint64_t frames = 0, spent_ns = 0, swaps = 0;
};
Film g_film;

// Where the programs are kept, and what the thread that makes them has come to.
std::filesystem::path g_folder;
int (*g_lines)() = nullptr;
enum class Programs { kNone, kMaking, kThere, kCannot };
std::atomic<Programs> g_programs{Programs::kNone};
std::vector<Kept> g_kept;
std::string g_why;
bool g_from_before = false;

std::int64_t now_ns() {
    timespec t{};
    clock_gettime(CLOCK_MONOTONIC, &t);
    return static_cast<std::int64_t>(t.tv_sec) * 1000000000 + t.tv_nsec;
}

constexpr int kWide = 512, kHigh = 256;

// The most of the graphics card's time a film's frame may take, a third of the sixteen milliseconds its work is shared out
// over: a card that needs more keeps the film as it is, and the game its frames.
constexpr double kMost = 5.0;
// How often the trial times each step: the least of them counts, another program may have the card for a while.
constexpr int kRounds = 4;

// ---- the steps, from the networks' files

int picture(Plan& plan, GLenum format, int w, int h) {
    plan.pictures.push_back({format, w, h});
    return static_cast<int>(plan.pictures.size()) - 1;
}

// One of a file's own passes: "//!" lines say what it reads and writes (mpv's way of writing a shader), then its text.
struct Part {
    std::vector<std::string> binds;
    std::string save, text;
    bool twice = false;  // writes twice the width and height of what it reads
};
std::vector<Part> parts_of(const char* file) {
    std::vector<Part> out;
    const std::string all = file;
    for (std::size_t at = 0; at < all.size();) {
        const std::size_t end = std::min(all.find('\n', at), all.size());
        std::string line = all.substr(at, end - at);
        at = end + 1;
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.compare(0, 3, "//!") != 0) {
            if (!out.empty()) out.back().text += line + "\n";
            continue;
        }
        const std::size_t space = line.find(' ');
        const std::string key = line.substr(3, space - 3), value = space == std::string::npos ? "" : line.substr(space + 1);
        if (key == "DESC") out.emplace_back();
        else if (out.empty()) continue;
        else if (key == "BIND") out.back().binds.push_back(value);
        else if (key == "SAVE") out.back().save = value;
        else if (key == "WIDTH") out.back().twice = value.find(" 2 *") != std::string::npos;
    }
    return out;
}

// What a pass's text calls a picture it reads by, as mpv gives it to it.
std::string reading(const std::string& name) {
    return "uniform sampler2D " + name + ";\n#define " + name + "_pos place\n#define " + name + "_size vec2(textureSize(" + name + ", 0))\n#define " + name +
           "_pt (1.0 / " + name + "_size)\n#define " + name + "_tex(at) texture(" + name + ", at)\n#define " + name + "_texOff(by) texture(" + name +
           ", place + (by) * " + name + "_pt)\n";
}

// A file's passes as steps: those that read the same pictures and follow each other are one, writing several pictures at
// once (the networks' layers are eight or twelve numbers wide, four to a picture): half the draws, and each place read once.
void add_network(Plan& plan, const char* file, std::map<std::string, int>& names) {
    const std::vector<Part> parts = parts_of(file);
    for (std::size_t i = 0; i < parts.size();) {
        std::size_t last = i + 1;
        while (last < parts.size() && last - i < 4 && parts[last].binds == parts[i].binds && !parts[last].twice && !parts[i].twice) ++last;
        Step s;
        s.in = parts[i].binds;
        const Shape first = plan.pictures[static_cast<std::size_t>(names[s.in.back()])];
        s.w = first.w * (parts[i].twice ? 2 : 1);
        s.h = first.h * (parts[i].twice ? 2 : 1);
        s.source = kHead;
        for (const std::string& name : s.in) {
            s.from.push_back(names[name]);
            s.source += reading(name);
        }
        std::string body;
        std::vector<std::pair<std::string, int>> made;
        for (std::size_t p = i; p < last; ++p) {
            const std::string n = std::to_string(p - i);
            s.source += "layout(location = " + n + ") out vec4 out" + n + ";\n";
            std::string text = parts[p].text;
            text.replace(text.find("hook()"), 6, "hook" + n + "()");
            // Each pass names its readings the same: the ones before it are taken back first.
            if (p > i)
                for (std::size_t d = 0; (d = text.find("#define ", d)) != std::string::npos;) {
                    const std::size_t from = d + 8, to = text.find_first_of("( ", from);
                    const std::string undo = "#undef " + text.substr(from, to - from) + "\n";
                    text.insert(d, undo);
                    d += undo.size() + 8;
                }
            s.source += text;
            body += "    out" + n + " = hook" + n + "();\n";
            // The picture itself stays within 0 to 1, the layers do not.
            const int to = picture(plan, parts[p].save == "MAIN" ? GL_RGBA8 : GL_RGBA16F, s.w, s.h);
            s.to.push_back(to);
            made.emplace_back(parts[p].save, to);
        }
        s.source += "void main() {\n" + body + "}\n";
        for (const auto& [name, to] : made) names[name] = to;
        plan.steps.push_back(std::move(s));
        i = last;
    }
}

Plan make_plan() {
    Plan plan;
    std::map<std::string, int> names;
    // First, the game's planes as they are at this moment: the picture's colours for the networks (a film's numbers are
    // BT.601's, 16 to 235), and the three themselves for the last step.
    Step first;
    first.in = {"y", "u", "v"};
    first.from = {-1, -2, -3};
    first.w = kWide;
    first.h = kHigh;
    const int main = picture(plan, GL_RGBA8, kWide, kHigh), planes = picture(plan, GL_RGBA8, kWide, kHigh);
    first.to = {main, planes};
    first.source = std::string(kHead) + R"(uniform sampler2D y;
uniform sampler2D u;
uniform sampler2D v;
layout(location = 0) out vec4 colour;
layout(location = 1) out vec4 planes;
void main() {
    vec3 c = vec3(texture(y, place).a, texture(u, place).a, texture(v, place).a);
    planes = vec4(c, 1.0);
    c -= vec3(16.0, 128.0, 128.0) / 255.0;
    colour = vec4(1.164 * c.x + 1.596 * c.z, 1.164 * c.x - 0.392 * c.y - 0.813 * c.z, 1.164 * c.x + 2.017 * c.y, 1.0);
}
)";
    plan.steps.push_back(first);
    names["MAIN"] = main;
    add_network(plan, odq_film_restore, names);
    add_network(plan, odq_film_larger, names);
    add_network(plan, odq_film_again, names);
    // Last, the finer brightness back as a film's plane, then the two colours: what the game binds. Three fifths of it are the
    // networks' and the rest the film's own, stretched: they were taught drawn lines, which stay crisp at that share, and
    // whole they put a second, hard edge into what a film shows out of focus or moving fast.
    const Shape large = plan.pictures[static_cast<std::size_t>(names["MAIN"])];
    Step bright;
    bright.in = {"MAIN", "planes"};
    bright.from = {names["MAIN"], planes};
    bright.w = large.w;
    bright.h = large.h;
    const int y = picture(plan, GL_R8, large.w, large.h);
    bright.to = {y};
    bright.source = std::string(kHead) + R"(uniform sampler2D MAIN;
uniform sampler2D planes;
layout(location = 0) out float y;
void main() {
    float finer = 16.0 / 255.0 + dot(texture(MAIN, place).rgb, vec3(0.257, 0.504, 0.098));
    y = mix(texture(planes, place).r, finer, 0.6);
}
)";
    plan.steps.push_back(bright);
    Step colours;
    colours.in = {"planes"};
    colours.from = {planes};
    colours.w = kWide;
    colours.h = kHigh;
    const int u = picture(plan, GL_R8, kWide, kHigh), v = picture(plan, GL_R8, kWide, kHigh);
    colours.to = {u, v};
    colours.source = std::string(kHead) + R"(uniform sampler2D planes;
layout(location = 0) out float u;
layout(location = 1) out float v;
void main() { vec3 c = texture(planes, place).rgb; u = c.g; v = c.b; }
)";
    plan.steps.push_back(colours);
    plan.out[0] = y;
    plan.out[1] = u;
    plan.out[2] = v;
    return plan;
}

// ---- the game's state, put back after

constexpr GLenum kSwitches[] = {GL_SCISSOR_TEST, GL_BLEND, GL_DEPTH_TEST, GL_STENCIL_TEST, GL_CULL_FACE, GL_RASTERIZER_DISCARD, GL_DITHER};
// The most pictures a step reads.
constexpr int kUnits = 16;

struct Saved {
    GLint draw = 0, read = 0, program = 0, active = 0, vertex_array = 0, viewport[4] = {}, textures[kUnits] = {}, samplers[kUnits] = {};
    GLboolean mask[4] = {}, on[sizeof kSwitches / sizeof kSwitches[0]] = {};
    int units = 0;
    void save(int how_many) {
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
        if (!g_film.vertex_array) g.glGenVertexArrays(1, &g_film.vertex_array);
        g.glBindVertexArray(g_film.vertex_array);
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

// ---- the work

// The plan's picture `i` in the context that is current, bound to the unit that is active.
void make_picture(const Plan& plan, Made& made, std::size_t i) {
    const Gl& g = gl();
    const Shape& p = plan.pictures[i];
    GLuint texture = 0;
    g.glGenTextures(1, &texture);
    g.glBindTexture(GL_TEXTURE_2D, texture);
    g.glTexStorage2D(GL_TEXTURE_2D, 1, p.format, p.w, p.h);
    // The networks read their own points; the last one's, the game reads between them.
    g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    if (p.format == GL_R8) {
        // The game reads a plane's alpha, as its own planes have it.
        g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_SWIZZLE_A, GL_RED);
        g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_SWIZZLE_R, GL_ZERO);
    }
    made.pictures.push_back(texture);
}

// What step `i` draws into; false when this card cannot.
bool make_target(const Plan& plan, Made& made, std::size_t i) {
    const Gl& g = gl();
    const Step& s = plan.steps[i];
    GLuint fbo = 0;
    g.glGenFramebuffers(1, &fbo);
    made.fbos.push_back(fbo);
    g.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, fbo);
    GLenum buffers[4];
    for (std::size_t t = 0; t < s.to.size(); ++t) {
        buffers[t] = GL_COLOR_ATTACHMENT0 + static_cast<GLenum>(t);
        g.glFramebufferTexture2D(GL_DRAW_FRAMEBUFFER, buffers[t], GL_TEXTURE_2D, made.pictures[static_cast<std::size_t>(s.to[t])], 0);
    }
    g.glDrawBuffers(static_cast<GLsizei>(s.to.size()), buffers);
    if (g.glCheckFramebufferStatus(GL_DRAW_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) return false;
    g.glUseProgram(made.programs[i]);
    for (std::size_t t = 0; t < s.in.size(); ++t) g.glUniform1i(g.glGetUniformLocation(made.programs[i], s.in[t].c_str()), static_cast<GLint>(t));
    return true;
}

void run(const Plan& plan, const Made& made, std::size_t i, const GLuint planes[3]) {
    const Gl& g = gl();
    const Step& s = plan.steps[i];
    g.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, made.fbos[i]);
    g.glViewport(0, 0, s.w, s.h);
    g.glUseProgram(made.programs[i]);
    for (std::size_t t = 0; t < s.from.size(); ++t) {
        g.glActiveTexture(GL_TEXTURE0 + static_cast<GLenum>(t));
        g.glBindTexture(GL_TEXTURE_2D, s.from[t] < 0 ? planes[-1 - s.from[t]] : made.pictures[static_cast<std::size_t>(s.from[t])]);
    }
    g.glDrawArrays(GL_TRIANGLES, 0, 3);
}

// ---- the programs, made once on a PC

// A file of them: a head, then each program's kind, length and bytes.
constexpr char kMagic[4] = {'O', 'D', 'Q', 'F'};

bool read_programs(const std::filesystem::path& path, std::size_t count, std::vector<Kept>& out) {
    std::ifstream f(path, std::ios::binary);
    char magic[4];
    std::uint32_t n = 0;
    if (!f.read(magic, 4) || std::memcmp(magic, kMagic, 4) != 0 || !f.read(reinterpret_cast<char*>(&n), 4) || n != count) return false;
    out.resize(n);
    for (Kept& k : out) {
        std::uint32_t head[2];
        if (!f.read(reinterpret_cast<char*>(head), sizeof head) || !head[1] || head[1] > (16u << 20)) return false;
        k.format = head[0];
        k.bytes.resize(head[1]);
        if (!f.read(k.bytes.data(), head[1])) return false;
    }
    return true;
}

void keep_programs(const std::filesystem::path& path, const std::vector<Kept>& all) {
    std::error_code error;
    std::filesystem::path temporary = path;
    temporary += ".part";
    {
        std::ofstream f(temporary, std::ios::binary | std::ios::trunc);
        const std::uint32_t n = static_cast<std::uint32_t>(all.size());
        f.write(kMagic, 4);
        f.write(reinterpret_cast<const char*>(&n), 4);
        for (const Kept& k : all) {
            const std::uint32_t head[2] = {k.format, static_cast<std::uint32_t>(k.bytes.size())};
            f.write(reinterpret_cast<const char*>(head), sizeof head);
            f.write(k.bytes.data(), static_cast<std::streamsize>(k.bytes.size()));
        }
        f.close();
        if (!f) {
            std::filesystem::remove(temporary, error);
            return;
        }
    }
    std::filesystem::rename(temporary, path, error);
    if (error) std::filesystem::remove(temporary, error);
}

void* egl(const char* name) {
    static const HMODULE lib = GetModuleHandleW(L"libEGL.dll");
    void* p = lib ? reinterpret_cast<void*>(GetProcAddress(lib, name)) : nullptr;
    return p;
}
#define FILM_EGL(type, name) const auto name = reinterpret_cast<type>(egl(#name))

// Each step's program made and drawn once, in the context that is current, and its bytes as the driver keeps them.
bool make_programs(const Plan& plan, std::vector<Kept>& out, std::string& why) {
    const Gl& g = gl();
    Made made;
    for (std::size_t i = 0; i < plan.pictures.size(); ++i) make_picture(plan, made, i);
    GLuint vertex_array = 0;
    g.glGenVertexArrays(1, &vertex_array);
    g.glBindVertexArray(vertex_array);
    const GLuint none[3] = {};
    for (std::size_t i = 0; i < plan.steps.size(); ++i) {
        const GLuint program = g.glCreateProgram();
        made.programs.push_back(program);
        for (GLenum kind : {GL_VERTEX_SHADER, GL_FRAGMENT_SHADER}) {
            const GLuint shader = g.glCreateShader(kind);
            const char* text = kind == GL_VERTEX_SHADER ? kVertex : plan.steps[i].source.c_str();
            g.glShaderSource(shader, 1, &text, nullptr);
            g.glCompileShader(shader);
            g.glAttachShader(program, shader);
        }
        g.glProgramParameteri(program, GL_PROGRAM_BINARY_RETRIEVABLE_HINT, GL_TRUE);
        g.glLinkProgram(program);
        GLint linked = 0;
        g.glGetProgramiv(program, GL_LINK_STATUS, &linked);
        if (!linked) {
            char said[512] = "";
            g.glGetProgramInfoLog(program, sizeof said, nullptr, said);
            why = std::string("a program is refused: ") + said;
            return false;
        }
        if (!make_target(plan, made, i)) {
            why = "the graphics card cannot draw into the networks' pictures";
            return false;
        }
        // What ANGLE makes for the pictures a program draws into, it makes at the first draw, and keeps with the program.
        run(plan, made, i, none);
        GLint length = 0;
        g.glGetProgramiv(program, GL_PROGRAM_BINARY_LENGTH, &length);
        Kept k;
        k.bytes.resize(static_cast<std::size_t>(std::max(length, 0)));
        GLsizei got = 0;
        if (length > 0) g.glGetProgramBinary(program, length, &got, &k.format, k.bytes.data());
        if (got <= 0) {
            why = "the graphics driver does not hand out its programs";
            return false;
        }
        k.bytes.resize(static_cast<std::size_t>(got));
        out.push_back(std::move(k));
    }
    return true;
}

// The thread: the programs from the folder, or made here, in a context nothing else has, so that the game's thread never
// waits for one to be made. `card`: the game's own context's version and card, which the programs go with.
void programs_thread(std::string card, EGLDisplay games, bool anew) {
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_LOWEST);
    const Plan plan = make_plan();
    std::string all = card + kVertex;
    for (const Step& s : plan.steps) all += s.source;
    std::uint64_t d[2];
    names::digest(reinterpret_cast<const std::uint8_t*>(all.data()), all.size(), d);
    char name[64];
    std::snprintf(name, sizeof name, "film-%016llx%016llx.programs", static_cast<unsigned long long>(d[0]), static_cast<unsigned long long>(d[1]));
    const std::filesystem::path path = g_folder / name;
    g_kept.clear();
    g_from_before = !anew && read_programs(path, plan.steps.size(), g_kept);
    if (g_from_before) return g_programs.store(Programs::kThere, std::memory_order_release);
    g_kept.clear();
    FILM_EGL(PFNEGLGETPLATFORMDISPLAYEXTPROC, eglGetPlatformDisplayEXT);
    FILM_EGL(PFNEGLINITIALIZEPROC, eglInitialize);
    FILM_EGL(PFNEGLTERMINATEPROC, eglTerminate);
    FILM_EGL(PFNEGLCHOOSECONFIGPROC, eglChooseConfig);
    FILM_EGL(PFNEGLCREATECONTEXTPROC, eglCreateContext);
    FILM_EGL(PFNEGLCREATEPBUFFERSURFACEPROC, eglCreatePbufferSurface);
    FILM_EGL(PFNEGLMAKECURRENTPROC, eglMakeCurrent);
    FILM_EGL(PFNEGLRELEASETHREADPROC, eglReleaseThread);
    FILM_EGL(PFNEGLGETERRORPROC, eglGetError);
    const auto no_context = [](EGLint error) {
        char said[64];
        std::snprintf(said, sizeof said, "no context to make its programs in (0x%x)", error);
        return std::string(said);
    };
    std::string why;
    bool ok = false;
    if (eglGetPlatformDisplayEXT && eglInitialize && eglTerminate && eglChooseConfig && eglCreateContext && eglCreatePbufferSurface && eglMakeCurrent && eglReleaseThread && eglGetError) {
        // ANGLE gives each of Windows' drawing contexts a display of its own, with its own device on the same card: the game's
        // is the one of none, this the whole screen's, which nothing is drawn on.
        const HDC screen = GetDC(nullptr);
        const EGLint of[] = {EGL_NONE};
        const EGLDisplay display = eglGetPlatformDisplayEXT(EGL_PLATFORM_ANGLE_ANGLE, screen, of);
        if (display != EGL_NO_DISPLAY && display != games && eglInitialize(display, nullptr, nullptr)) {
            const EGLint wanted[] = {EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT, EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_NONE};
            const EGLint three[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE}, small[] = {EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE};
            EGLConfig config = nullptr;
            EGLint count = 0;
            if (eglChooseConfig(display, wanted, &config, 1, &count) && count) {
                const EGLContext context = eglCreateContext(display, config, EGL_NO_CONTEXT, three);
                const EGLSurface surface = eglCreatePbufferSurface(display, config, small);
                if (context != EGL_NO_CONTEXT && surface != EGL_NO_SURFACE && eglMakeCurrent(display, surface, surface, context)) {
                    ok = make_programs(plan, g_kept, why);
                    eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
                }
            }
            if (!ok && why.empty()) why = no_context(eglGetError());
            // With everything made in it.
            eglTerminate(display);
        }
        if (!ok && why.empty()) why = display == games ? "its programs' context would be the game's" : no_context(eglGetError());
        eglReleaseThread();
        if (screen) ReleaseDC(nullptr, screen);
    } else {
        why = no_context(0);
    }
    if (ok) {
        // The ones of a driver or a player that was before go.
        std::error_code error;
        for (const auto& e : std::filesystem::directory_iterator(g_folder, error))
            if (e.path().extension() == ".programs") std::filesystem::remove(e.path(), error);
        keep_programs(path, g_kept);
    }
    g_why = why;
    g_programs.store(ok ? Programs::kThere : Programs::kCannot, std::memory_order_release);
}

void off(const char* why, const std::string& more = "") {
    arm32::log("player: a song's film stays as it is: %s%s%s", why, more.empty() ? "" : ": ", more.c_str());
    g_film.stage = Stage::kOff;
}

// The graphics card's own time for the film's work: elapsed-time queries, each read once it is there.
struct Queries {
    PFNGLGENQUERIESEXTPROC gen = nullptr;
    PFNGLBEGINQUERYEXTPROC begin = nullptr;
    PFNGLENDQUERYEXTPROC end = nullptr;
    PFNGLGETQUERYOBJECTUIVEXTPROC available = nullptr;
    PFNGLGETQUERYOBJECTUI64VEXTPROC result = nullptr;
    bool ok = false;
};
const Queries& queries() {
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
double milliseconds(GLuint query) {
    GLuint there = 0;
    queries().available(query, GL_QUERY_RESULT_AVAILABLE_EXT, &there);
    if (!there) return -1;
    GLuint64 ns = 0;
    queries().result(query, GL_QUERY_RESULT_EXT, &ns);
    return static_cast<double>(ns) / 1e6;
}

// A step of getting ready, a little at a swap.
void prepare() {
    const Gl& g = gl();
    Film& f = g_film;
    const std::int64_t began = now_ns();
    const auto stage = static_cast<std::size_t>(f.stage);
    if (f.stage == Stage::kNone) {
        const char* can = reinterpret_cast<const char*>(g.glGetString(GL_EXTENSIONS));
        if (!can || (!std::strstr(can, "GL_EXT_color_buffer_float") && !std::strstr(can, "GL_EXT_color_buffer_half_float")))
            return off("the graphics card cannot draw the networks' numbers");
        if (!queries().ok) return off("the graphics driver does not say how long its work takes");
        std::string card;
        for (GLenum what : {GL_VERSION, GL_RENDERER})
            if (const char* said = reinterpret_cast<const char*>(g.glGetString(what))) card += said;
        FILM_EGL(PFNEGLGETCURRENTDISPLAYPROC, eglGetCurrentDisplay);
        f.began = began;
        f.stage = Stage::kMaking;
        // Not a second thread while one is at it still (the context before this one went meanwhile).
        if (g_programs.exchange(Programs::kMaking) != Programs::kMaking)
            std::thread(programs_thread, card, eglGetCurrentDisplay ? eglGetCurrentDisplay() : EGL_NO_DISPLAY, f.anew).detach();
    } else if (f.stage == Stage::kMaking) {
        const Programs now = g_programs.load(std::memory_order_acquire);
        if (now == Programs::kCannot) return off(g_why.c_str());
        if (now != Programs::kThere) return;
        if (f.plan.steps.empty()) f.plan = make_plan();
        f.at = f.made.pictures.size();
        f.stage = f.at < f.plan.pictures.size() ? Stage::kPictures : Stage::kPrograms;
        if (f.stage == Stage::kPrograms) f.at = 0;
    } else if (f.stage == Stage::kPictures) {
        GLint was = 0;
        g.glGetIntegerv(GL_TEXTURE_BINDING_2D, &was);
        make_picture(f.plan, f.made, f.at);
        g.glBindTexture(GL_TEXTURE_2D, static_cast<GLuint>(was));
        if (++f.at == f.plan.pictures.size()) {
            f.at = 0;
            f.stage = Stage::kPrograms;
        }
    } else if (f.stage == Stage::kPrograms) {
        // One as it was kept.
        const Kept& k = g_kept[f.at];
        const GLuint program = g.glCreateProgram();
        g.glProgramBinary(program, k.format, k.bytes.data(), static_cast<GLsizei>(k.bytes.size()));
        GLint linked = 0;
        g.glGetProgramiv(program, GL_LINK_STATUS, &linked);
        if (!linked) {
            g.glDeleteProgram(program);
            // Kept by another version of the driver after all: made again, once.
            if (f.anew || !g_from_before) return off("the graphics driver refuses a program it made");
            for (GLuint old : f.made.programs) g.glDeleteProgram(old);
            f.made.programs.clear();
            f.anew = true;
            f.stage = Stage::kNone;
            return;
        }
        f.made.programs.push_back(program);
        if (++f.at == f.plan.steps.size()) {
            f.at = 0;
            f.stage = Stage::kFirst;
            g_kept = {};
        }
    } else if (f.stage == Stage::kFirst) {
        // Each drawn once, so that what a driver leaves for a program's first draw is done before a film.
        Saved saved;
        saved.save(kUnits);
        const bool whole = make_target(f.plan, f.made, f.at);
        if (whole) run(f.plan, f.made, f.at, f.planes);
        saved.restore();
        if (!whole) return off("the graphics card cannot draw into the networks' pictures");
        f.made.queries.push_back(0);
        queries().gen(1, &f.made.queries.back());
        if (++f.at == f.plan.steps.size()) {
            f.at = 0;
            f.ms.assign(f.plan.steps.size(), -1);
            f.stage = Stage::kTiming;
        }
    } else if (f.stage == Stage::kTiming) {
        // Each again, timed on the graphics card: what a film's frame takes here, before any film does.
        const GLuint query = f.made.queries[f.at];
        if (f.rounds) {
            const double took = milliseconds(query);
            if (took < 0) return;
            double& least = f.ms[f.at];
            if (least < 0 || took < least) least = took;
        }
        if (f.rounds < kRounds) {
            Saved saved;
            saved.save(static_cast<int>(f.plan.steps[f.at].from.size()));
            queries().begin(GL_TIME_ELAPSED_EXT, query);
            run(f.plan, f.made, f.at, f.planes);
            queries().end(GL_TIME_ELAPSED_EXT);
            saved.restore();
        }
        if (++f.at < f.plan.steps.size()) return;
        f.at = 0;
        if (f.rounds++ < kRounds) return;
        double all = 0;
        for (double each : f.ms) all += std::max(each, 0.0);
        char said[64];
        std::snprintf(said, sizeof said, "%.1f ms of it for each of the film's frames", all);
        if (all > kMost) return off("the graphics card is not fast enough for it", said);
        f.stage = Stage::kReady;
        const auto most = [](Stage s) { return g_film.longest[static_cast<std::size_t>(s)]; };
        arm32::log("player: a song's film is made finer: %d steps (%s), %.2f ms of the graphics card for each of the film's frames; ready %.1f s after the first frame, "
                   "at a swap at the most %.1f ms for a picture, %.1f for a program, %.1f for its first draw",
                   static_cast<int>(f.plan.steps.size()), g_from_before ? "made before" : "made now", all, static_cast<double>(now_ns() - f.began) / 1e9, most(Stage::kPictures),
                   most(Stage::kPrograms), most(Stage::kFirst));
        // The plan's texts have done their part.
        for (Step& s : f.plan.steps) s.source = std::string();
    }
    f.longest[stage] = std::max(f.longest[stage], static_cast<double>(now_ns() - began) / 1e6);
}

// With the stats on, the work's time in songs: a ring of queries, each read when its turn comes again, long after its frame.
struct Timer {
    static constexpr int kRing = 64;
    GLuint query[kRing] = {};
    bool waits[kRing] = {};
    int next = 0;
    double ms = 0, longest = 0;
    std::uint64_t swaps = 0;
    bool open = false;

    void begin() {
        if (!arm32::g_stats || !queries().ok) return;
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
} g_timer;

// The next `n` steps of the film's frame.
void work(std::size_t n) {
    Film& f = g_film;
    const std::int64_t began = now_ns();
    Saved saved;
    // As many units as these steps read.
    std::size_t units = 1;
    for (std::size_t i = f.at; i < std::min(f.at + n, f.plan.steps.size()); ++i) units = std::max(units, f.plan.steps[i].from.size());
    saved.save(static_cast<int>(units));
    g_timer.begin();
    for (; n && f.at < f.plan.steps.size(); --n) run(f.plan, f.made, f.at++, f.planes);
    if (f.at == f.plan.steps.size()) {
        f.working = false;
        f.shown = true;
        ++f.frames;
    }
    g_timer.end();
    saved.restore();
    const std::int64_t took = now_ns() - began;
    f.spent_ns += static_cast<std::uint64_t>(took);
    ++f.swaps;
    f.longest_ms = std::max(f.longest_ms, static_cast<double>(took) / 1e6);
    if (arm32::g_stats && f.frames && !f.working && f.frames % 300 == 0)
        arm32::log("stats: film: %llu frames made finer in %llu swaps, each frame %.2f ms of this thread and %.2f of the graphics card, at a swap at the most %.2f and %.2f",
                   static_cast<unsigned long long>(f.frames), static_cast<unsigned long long>(f.swaps), static_cast<double>(f.spent_ns) / 1e6 / static_cast<double>(f.frames),
                   g_timer.swaps ? g_timer.ms / static_cast<double>(g_timer.swaps) * static_cast<double>(f.swaps) / static_cast<double>(f.frames) : 0.0, f.longest_ms,
                   g_timer.longest);
}

}  // namespace

void film_planes(GLuint y, GLuint u, GLuint v, int w, int h) {
    Film& f = g_film;
    if (f.stage != Stage::kReady || w != kWide || h != kHigh) return;
    // A small window shows the film as it is, unless a finer one is in its place already.
    if (!f.shown && !f.working && g_lines && g_lines() < kSharperLines) return;
    // The one before not done yet (the game draws slowly now): the rest of it at once, so that the film goes on.
    if (f.working) work(f.plan.steps.size());
    f.planes[0] = y;
    f.planes[1] = u;
    f.planes[2] = v;
    f.at = 0;
    f.working = true;
    // The planes are read now, before the game writes the next.
    work(1);
}

void film_swap() {
    Film& f = g_film;
    if (f.stage == Stage::kOff || !gl().ok) return;
    if (f.stage != Stage::kReady) return prepare();
    // How long the game's frames take now.
    static std::int64_t before = 0;
    static double each = 8.0;
    const std::int64_t now = now_ns();
    if (before) each += (std::clamp(static_cast<double>(now - before) / 1e6, 1.0, 50.0) - each) / 16;
    before = now;
    if (!f.working) return;
    // The work shared out over the swaps of sixteen milliseconds.
    const double swaps = std::clamp(std::floor(16.0 / each), 1.0, 8.0);
    work(static_cast<std::size_t>(std::ceil(static_cast<double>(f.plan.steps.size()) / swaps)));
}

bool film_ready(GLuint out[3]) {
    if (!g_film.shown) return false;
    for (int i = 0; i < 3; ++i) out[i] = g_film.made.pictures[static_cast<std::size_t>(g_film.plan.out[i])];
    return true;
}

void film_start(const std::filesystem::path& folder, int (*lines)()) {
    g_folder = folder;
    g_lines = lines;
}

void film_lost() {
    // A thread that is making the programs still is left to it: a new context asks for them again once it is done.
    g_film = Film{};
    g_timer = Timer{};
}

void film_ended() {
    g_film.working = g_film.shown = false;
    g_film.at = 0;
}

}  // namespace player
