// A broadcast's picture made from the game's frame (live_picture.h), in up to five small draws on the graphics card.
#include "live_picture.h"

#include "own_gl.h"

#include <algorithm>
#include <iterator>

namespace arm32 {
void log(const char* format, ...);
}

namespace arm32::desktop_live {

namespace {

using player::own_gl::gl;

// How much the picture is sharpened, against what the encoder and a viewer's screen make softer: its brightness where it was
// made another size, and its colours always, which are half as wide and high as it.
constexpr float kSharper = 0.5f, kSharperColours = 0.5f;
// The most of the graphics card's time the pictures may take. A card that takes more for them gets the quick way, as it was
// before there was a better one: the game's frames come first. For the broadcast it is in alone (g_last_broadcast): the card may
// have been busy with something else. It stays when the capture starts over or has another context, so that a slow card tries
// the better way once a broadcast.
constexpr double kMostOfTheCard = 0.08;
bool g_quick = false;
int g_last_broadcast = 0;
// The values between the two draws run over both ends (the kernel's lobes): written down with this much room around them.
constexpr float kRoom = 0.125f;

// One triangle over the whole target, from the vertex's number alone: no buffers.
const char* kVertex = R"(#version 300 es
void main() {
    vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
)";

// One direction of the way to the stream's size: each pixel from every one of the frame's under it, weighed by a cubic as
// wide as the step (B 0, C 0.75: a little sharper than Catmull and Rom's). A plain scaled copy looks at two pixels by two, so
// a frame three times as large flickers where something thin moves, and one half as large again goes soft unevenly.
const char* kSmaller = R"(#version 300 es
precision highp float;
precision highp int;
uniform highp sampler2D picture;
uniform ivec2 axis;
uniform float ratio;
uniform vec2 from;
uniform vec2 to;
out vec4 color;
const float C = 0.75;
float weight(float x) {
    x = abs(x);
    if (x < 1.0) return ((2.0 - C) * x + C - 3.0) * x * x + 1.0;
    return x < 2.0 ? ((-C * x + 5.0 * C) * x - 8.0 * C) * x + 4.0 * C : 0.0;
}
void main() {
    ivec2 here = ivec2(gl_FragCoord.xy);
    int along = axis.x * here.x + axis.y * here.y;
    ivec2 size = textureSize(picture, 0);
    int last = axis.x * size.x + axis.y * size.y - 1;
    float wide = max(ratio, 1.0);
    float centre = (float(along) + 0.5) * ratio - 0.5;
    vec3 sum = vec3(0.0);
    float all = 0.0;
    for (int i = int(ceil(centre - 2.0 * wide)); i <= int(floor(centre + 2.0 * wide)); ++i) {
        float w = weight((float(i) - centre) / wide);
        int at = clamp(i, 0, last);
        sum += w * texelFetch(picture, axis.x == 1 ? ivec2(at, here.y) : ivec2(here.x, at), 0).rgb;
        all += w;
    }
    vec3 value = (sum / all - from.y) / from.x;
    color = vec4(value * to.x + to.y, 1.0);
}
)";

// The conversion to NV12, one draw for each plane. A texel of the luma target holds four luma samples of a row, and
// one of the chroma target two pairs of Cb and Cr, each from a 2x2 block: read back as RGBA bytes, they are NV12's rows
// as they are. The rows go top to bottom, as the encoder wants them: GL's first row is the picture's last. BT.709, in the
// limited range video uses. Each is sharpened on its way and held between its neighbours' darkest and brightest: no edge
// gets a rim it did not have.
const char* kPlanes = R"(#version 300 es
precision highp float;
precision highp int;
uniform highp sampler2D picture;
uniform int chroma;
uniform vec2 sharper;
out vec4 color;
const vec3 kY = vec3(0.2126, 0.7152, 0.0722);
// The stream's pixel (x, y), y from the top.
float bright(int x, int y) {
    ivec2 last = textureSize(picture, 0) - 1;
    return dot(texelFetch(picture, ivec2(clamp(x, 0, last.x), last.y - clamp(y, 0, last.y)), 0).rgb, kY);
}
// The colours of the block of two by two whose first pixel is (x, y): one look at its middle.
vec2 colours(int x, int y) {
    ivec2 size = textureSize(picture, 0);
    vec2 middle = vec2(float(clamp(x, 0, size.x - 2) + 1), float(size.y - clamp(y, 0, size.y - 2) - 1));
    vec3 c = textureLod(picture, middle / vec2(size), 0.0).rgb;
    float l = dot(c, kY);
    return vec2((c.b - l) / 1.8556, (c.r - l) / 1.5748);
}
void main() {
    ivec2 o = ivec2(gl_FragCoord.xy);
    int x = o.x * 4;
    if (chroma == 0) {
        float l[18];
        for (int j = 0; j < 3; ++j)
            for (int i = 0; i < 6; ++i) l[j * 6 + i] = bright(x + i - 1, o.y + j - 1);
        vec4 four;
        for (int k = 0; k < 4; ++k) {
            int m = 7 + k;
            float low = min(min(min(l[m - 7], l[m - 6]), min(l[m - 5], l[m - 1])), min(min(l[m], l[m + 1]), min(l[m + 5], min(l[m + 6], l[m + 7]))));
            float high = max(max(max(l[m - 7], l[m - 6]), max(l[m - 5], l[m - 1])), max(max(l[m], l[m + 1]), max(l[m + 5], max(l[m + 6], l[m + 7]))));
            float around = (l[m - 6] + l[m - 1] + l[m + 1] + l[m + 6]) * 0.25;
            four[k] = (16.0 + 219.0 * clamp(l[m] + sharper.x * (l[m] - around), low, high)) / 255.0;
        }
        color = four;
    } else {
        vec2 c[12];
        vec2 two[2];
        for (int j = 0; j < 3; ++j)
            for (int i = 0; i < 4; ++i) c[j * 4 + i] = colours(x + (i - 1) * 2, (o.y + j - 1) * 2);
        for (int k = 0; k < 2; ++k) {
            int m = 5 + k;
            vec2 low = min(min(min(c[m - 5], c[m - 4]), min(c[m - 3], c[m - 1])), min(min(c[m], c[m + 1]), min(c[m + 3], min(c[m + 4], c[m + 5]))));
            vec2 high = max(max(max(c[m - 5], c[m - 4]), max(c[m - 3], c[m - 1])), max(max(c[m], c[m + 1]), max(c[m + 3], max(c[m + 4], c[m + 5]))));
            vec2 around = (c[m - 4] + c[m - 1] + c[m + 1] + c[m + 4]) * 0.25;
            two[k] = (128.0 + 224.0 * clamp(c[m] + sharper.y * (c[m] - around), low, high)) / 255.0;
        }
        color = vec4(two[0], two[1]);
    }
}
)";

GLuint compile(GLenum kind, const char* text) {
    const auto& g = gl();
    const GLuint shader = g.glCreateShader(kind);
    g.glShaderSource(shader, 1, &text, nullptr);
    g.glCompileShader(shader);
    GLint ok = 0;
    g.glGetShaderiv(shader, GL_COMPILE_STATUS, &ok);
    if (ok) return shader;
    char why[512] = "";
    g.glGetShaderInfoLog(shader, sizeof why, nullptr, why);
    log("player: live: the conversion's shader does not compile: %s", why);
    g.glDeleteShader(shader);
    return 0;
}

// A program drawing over the whole target, reading the texture of unit 0; 0 where the driver will not.
GLuint program(const char* fragment_text) {
    const auto& g = gl();
    const GLuint vertex = compile(GL_VERTEX_SHADER, kVertex), fragment = vertex ? compile(GL_FRAGMENT_SHADER, fragment_text) : 0;
    GLuint made = 0;
    if (fragment) {
        made = g.glCreateProgram();
        g.glAttachShader(made, vertex);
        g.glAttachShader(made, fragment);
        g.glLinkProgram(made);
        GLint linked = 0;
        g.glGetProgramiv(made, GL_LINK_STATUS, &linked);
        if (linked) {
            g.glUseProgram(made);
            g.glUniform1i(g.glGetUniformLocation(made, "picture"), 0);
        } else {
            g.glDeleteProgram(made);
            made = 0;
        }
        g.glDeleteShader(fragment);
    }
    if (vertex) g.glDeleteShader(vertex);
    return made;
}

}  // namespace

bool PictureMaker::make() {
    const auto& g = gl();
    if (!g.ok) return false;
    smaller = program(kSmaller);
    planes = smaller ? program(kPlanes) : 0;
    if (!planes) return false;
    axis = g.glGetUniformLocation(smaller, "axis");
    ratio = g.glGetUniformLocation(smaller, "ratio");
    from = g.glGetUniformLocation(smaller, "from");
    to = g.glGetUniformLocation(smaller, "to");
    chroma = g.glGetUniformLocation(planes, "chroma");
    sharper = g.glGetUniformLocation(planes, "sharper");
    g.glGenVertexArrays(1, &vertex_array);
    return true;
}

void PictureMaker::judge_anew() {
    timer.begin_anew();
    known_ms = 0;
    known = 0;
    slow = 0;
}

// A texture with a framebuffer drawing into it. False when the driver will not.
bool PicturePlanes::Target::make(int w, int h, GLenum format, GLenum filter) {
    const auto& g = gl();
    width = w;
    height = h;
    g.glGenTextures(1, &texture);
    g.glBindTexture(GL_TEXTURE_2D, texture);
    g.glTexStorage2D(GL_TEXTURE_2D, 1, format, w, h);
    g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, static_cast<GLint>(filter));
    g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, static_cast<GLint>(filter));
    g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    g.glGenFramebuffers(1, &framebuffer);
    g.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, framebuffer);
    g.glFramebufferTexture2D(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, texture, 0);
    return g.glCheckFramebufferStatus(GL_DRAW_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE;
}

bool PicturePlanes::make(int source_width, int source_height, int width, int height, int fps, int broadcast) {
    fps_ = fps;
    broadcast_ = broadcast;
    source_width_ = source_width;
    source_height_ = source_height;
    bool ok = true;
    // A frame of the stream's own size is the picture.
    if (source_width != width || source_height != height) {
        ok = frame_.make(source_width, source_height, GL_RGBA8, GL_NEAREST);
        // Two bits more than the frame's, for the values' room and their cut.
        ok = ok && across_.make(width, source_height, GL_RGB10_A2, GL_NEAREST);
    }
    // The colours' blocks are read with one look between four pixels.
    ok = ok && picture_.make(width, height, GL_RGBA8, GL_LINEAR);
    ok = ok && luma_.make(width / 4, height, GL_RGBA8, GL_NEAREST);
    return ok && chroma_.make(width / 4, height / 2, GL_RGBA8, GL_NEAREST);
}

bool PicturePlanes::quick() { return g_quick; }
void PicturePlanes::set_quick(bool on) { g_quick = on; }

void PicturePlanes::copy(GLuint from, int w, int h, const Target& to, GLenum filter) {
    const auto& g = gl();
    g.glBindFramebuffer(GL_READ_FRAMEBUFFER, from);
    g.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, to.framebuffer);
    g.glBlitFramebuffer(0, 0, w, h, 0, 0, to.width, to.height, GL_COLOR_BUFFER_BIT, filter);
}

void PicturePlanes::draw(PictureMaker& maker, GLuint frame) {
    const auto& g = gl();
    // Another broadcast than the last picture's: the better way again, and the card judged by these pictures alone.
    if (broadcast_ != g_last_broadcast) {
        g_last_broadcast = broadcast_;
        g_quick = false;
        maker.judge_anew();
    }
    const bool scaled = frame_.texture != 0, fine = scaled && !g_quick;
    if (fine) {
        // Not timed at all: not known to be quick enough.
        if (!player::own_gl::queries().ok) g_quick = true;
        else maker.timer.begin();
    }
    if (fine || !scaled) {
        // The frame into a texture, as it is: a window's own cannot be read in a shader.
        copy(frame, source_width_, source_height_, fine ? frame_ : picture_, GL_NEAREST);
    } else if (source_width_ >= picture_.width * 2 && source_height_ >= picture_.height * 2) {
        // Four looks at the frame for each pixel: one alone would pass over most of a frame this large.
        if (!twice_.texture) twice_.make(picture_.width * 2, picture_.height * 2, GL_RGBA8, GL_NEAREST);
        copy(frame, source_width_, source_height_, twice_, GL_LINEAR);
        copy(twice_.framebuffer, twice_.width, twice_.height, picture_, GL_LINEAR);
    } else {
        copy(frame, source_width_, source_height_, picture_, GL_LINEAR);
    }
    g.glBindVertexArray(maker.vertex_array);
    g.glActiveTexture(GL_TEXTURE0);
    g.glBindSampler(0, 0);
    auto step = [&g](const Target& in, const Target& out) {
        g.glBindTexture(GL_TEXTURE_2D, in.texture);
        g.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, out.framebuffer);
        g.glViewport(0, 0, out.width, out.height);
        g.glDrawArrays(GL_TRIANGLES, 0, 3);
    };
    if (fine) {
        // Across, then down.
        g.glUseProgram(maker.smaller);
        g.glUniform2i(maker.axis, 1, 0);
        g.glUniform1f(maker.ratio, static_cast<float>(source_width_) / static_cast<float>(picture_.width));
        g.glUniform2f(maker.from, 1.0f, 0.0f);
        g.glUniform2f(maker.to, 1.0f - 2.0f * kRoom, kRoom);
        step(frame_, across_);
        g.glUniform2i(maker.axis, 0, 1);
        g.glUniform1f(maker.ratio, static_cast<float>(source_height_) / static_cast<float>(picture_.height));
        g.glUniform2f(maker.from, 1.0f - 2.0f * kRoom, kRoom);
        g.glUniform2f(maker.to, 1.0f, 0.0f);
        step(across_, picture_);
    }
    // Its two planes.
    g.glUseProgram(maker.planes);
    g.glUniform2f(maker.sharper, scaled ? kSharper : 0.0f, kSharperColours);
    g.glUniform1i(maker.chroma, 0);
    step(picture_, luma_);
    g.glUniform1i(maker.chroma, 1);
    step(picture_, chroma_);
    if (!fine || g_quick) return;
    maker.timer.end();
    // One more picture's time is known, or none: the one of 64 pictures ago is not there yet.
    if (maker.timer.swaps == maker.known) return;
    maker.took[maker.known % PictureMaker::kJudged] = maker.timer.ms - maker.known_ms;
    maker.known = maker.timer.swaps;
    maker.known_ms = maker.timer.ms;
    // After every thirty: what one of them took of the card, twice in a row over the most and it is too much for it. One that a
    // quarter of them are quicker than, and not all together: they are all the same work, and while the game loads up to half of
    // them have the card wait for its next commands in between, a whole frame of the game's on the quickest card.
    if (maker.known % PictureMaker::kJudged) return;
    double* const one = maker.took + PictureMaker::kJudged / 4;
    std::nth_element(std::begin(maker.took), one, std::end(maker.took));
    const double each = *one;
    maker.slow = each * fps_ / 1000 > kMostOfTheCard ? maker.slow + 1 : 0;
    if (maker.slow < 2) return;
    g_quick = true;
    log("player: live: the graphics card takes %.2f ms for a picture, %d a second: made the quick way for the rest of this broadcast", each, fps_);
}

void PicturePlanes::end() {
    const auto& g = gl();
    for (Target* t : {&frame_, &across_, &picture_, &twice_, &luma_, &chroma_}) {
        if (t->framebuffer) g.glDeleteFramebuffers(1, &t->framebuffer);
        if (t->texture) g.glDeleteTextures(1, &t->texture);
        *t = Target{};
    }
}

}  // namespace arm32::desktop_live
