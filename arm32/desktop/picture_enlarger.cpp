// The network is realesr-animevideov3 (Real-ESRGAN's small one for drawn pictures: 17 convolutions of 64 channels, three
// by three, then one that gives each pixel's sixteen, 621,424 weights; third_party/realesrgan, BSD 3-Clause), run by compute
// shaders of Direct3D 11 on a device of our own: the game's OpenGL state is never touched, and Windows puts this device's
// work behind the game's (the lowest priority a program may give itself).
//
// A picture goes through it in tiles, and each tile in slices that keep the graphics card for about a millisecond: between
// two the game's frames get their turn. Steps for a tile:
//   lay       the picture over black, and over white when any of it is see-through
//   conv      the network's convolutions
//   shuffle   sixteen values a pixel and colour to four by four pixels, over the plain enlarged picture
//   level     how far the result's mean is from the picture's own over each of its pixels, smoothed: taken off again, so
//             that a colour stays the colour it was and only the edges are the network's
//   join      the two grounds back to colour and alpha, at twice or four times the size
// then for the whole picture the smaller levels and BC7's blocks (mode 6: one line of colours and alpha a block, seven
// bits and a shared one a channel, sixteen steps), which the game's graphics card reads as they are.
#include "picture_enlarger.h"

#include "sharper_names.h"

#include <windows.h>

#include <d3d11.h>
#include <d3dcompiler.h>
#include <dxgi1_2.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iterator>

// The network's weights as the bytes of the file, kept in the program's read-only data.
#ifndef ANIMEVIDEO_WEIGHTS
#error "CMakeLists.txt names the weights' file"
#endif
asm(".section .rdata,\"dr\"\n.balign 16\n.globl player_sharper_weights\nplayer_sharper_weights:\n.incbin \"" ANIMEVIDEO_WEIGHTS
    "\"\n.globl player_sharper_weights_end\nplayer_sharper_weights_end:\n.byte 0\n.text\n");
extern "C" const std::uint8_t player_sharper_weights[], player_sharper_weights_end[];

namespace player::sharper {

namespace {

// The network's shape.
constexpr int kLayers = 18, kChannels = 64, kSlices = kChannels / 4, kUp = 4, kOutChannels = 3 * kUp * kUp;
// A tile's own pixels, and the ones around it the network looks at for them: one for each convolution.
constexpr int kTile = 256, kMargin = kLayers;
constexpr int kTileFull = kTile + 2 * kMargin;
// The result's margin around a tile's own pixels, in the picture's pixels: what the smoothed level reads beside them.
constexpr int kEdge = 4;
// How long one slice may keep the graphics card, about.
constexpr double kSliceMs = 1.0;

// A COM object held until it goes.
template <class T>
class Held {
public:
    Held() = default;
    Held(const Held&) = delete;
    Held& operator=(const Held&) = delete;
    ~Held() { clear(); }
    void clear() {
        if (p_) p_->Release();
        p_ = nullptr;
    }
    T** out() {
        clear();
        return &p_;
    }
    T* get() const { return p_; }
    T* operator->() const { return p_; }
    explicit operator bool() const { return p_ != nullptr; }

private:
    T* p_ = nullptr;
};

double now_ms() {
    static const double per = [] {
        LARGE_INTEGER f;
        QueryPerformanceFrequency(&f);
        return 1000.0 / static_cast<double>(f.QuadPart);
    }();
    LARGE_INTEGER t;
    QueryPerformanceCounter(&t);
    return static_cast<double>(t.QuadPart) * per;
}

// A half float (IEEE 754 binary16) as a float.
float half(std::uint16_t h) {
    const std::uint32_t sign = static_cast<std::uint32_t>(h & 0x8000) << 16, exponent = h >> 10 & 31, fraction = h & 1023;
    if (exponent == 0) {
        const float v = std::ldexp(static_cast<float>(fraction), -24);
        return sign ? -v : v;
    }
    const std::uint32_t bits = sign | (exponent == 31 ? 0x7f800000u : (exponent + 112) << 23) | fraction << 13;
    float f;
    std::memcpy(&f, &bits, 4);
    return f;
}

// What every shader is told of its dispatch.
struct Job {
    std::int32_t from_row;         // the first row of this slice
    std::int32_t w, h;             // the size it writes
    std::int32_t x, y;             // the tile's first pixel in the picture (its margin's, for lay)
    std::int32_t ground;           // lay: 0 black, 1 white; join: whether the picture is see-through
    std::int32_t scale;            // join: 2 or 4
    std::int32_t unused;           // a constant buffer is whole vectors of four
    std::int32_t inset_x, inset_y; // where what it reads starts beside what it writes, in the picture's pixels
    std::int32_t read_w, read_h;   // join: the part of the level's picture that is this tile's
};

const char* const kCommon = R"(
cbuffer Job : register(b0) { int from_row; int w; int h; int tx; int ty; int ground; int scale; int unused; int2 inset; int2 read; };
)";

// The picture over black or white, as the network takes it: a tile with its margin, nothing (black) past the picture's
// own edges, as the network was trained.
const char* const kLay = R"(
Texture2D<float4> picture : register(t0);
RWTexture2DArray<float4> dst : register(u0);
[numthreads(8, 8, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    int2 p = int2(id.x, id.y + from_row);
    if (p.x >= w || p.y >= h) return;
    float4 c = picture.Load(int3(p + int2(tx, ty), 0));
    dst[int3(p, 0)] = float4(c.rgb * c.a + ground * (1.0 - c.a), 0);
}
)";

// A convolution of three by three with its slopes (PReLU). The weights lie by the slice of four channels written, then the
// slice read, then the neighbour (0 to 8, a row after another), then the channel read: each a vector of four over the
// channels written; after them the sixteen vectors of biases and the sixteen of slopes.
//
// A thread makes two slices of four by two pixels, which read the same weights and share most of their neighbours: reading
// the weights is what a convolution waits for, and so each is read once for eight pixels (a thread a pixel, each reading all
// of them, kept the graphics card several times as long).
const char* const kConv = R"(
Texture2DArray<float4> src : register(t0);
StructuredBuffer<float4> weights : register(t1);
RWTexture2DArray<float4> dst : register(u0);
[numthreads(8, 8, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    int2 p = int2(id.x * 4, id.y * 2 + from_row);
    if (p.x >= w || p.y >= h) return;
    int o = id.z * 2, n, i, k;
    float4 sum0[8], sum1[8], f[24];
    [unroll] for (n = 0; n < 8; ++n) { sum0[n] = weights[9216 + o]; sum1[n] = weights[9216 + o + 1]; }
    [loop] for (i = 0; i < IN; ++i) {
        // The four by two pixels with the ones around them: six by four.
        [unroll] for (n = 0; n < 24; ++n) f[n] = src.Load(int4(p + int2(n % 6, n / 6) - 1, i, 0));
        int at0 = (o * 16 + i) * 36, at1 = at0 + 16 * 36;
        [unroll] for (k = 0; k < 9; ++k) {
            float4x4 a = {weights[at0 + k * 4], weights[at0 + k * 4 + 1], weights[at0 + k * 4 + 2], weights[at0 + k * 4 + 3]};
            float4x4 b = {weights[at1 + k * 4], weights[at1 + k * 4 + 1], weights[at1 + k * 4 + 2], weights[at1 + k * 4 + 3]};
            [unroll] for (n = 0; n < 8; ++n) {
                float4 v = f[(n / 4 + k / 3) * 6 + n % 4 + k % 3];
                sum0[n] += mul(v, a);
                sum1[n] += mul(v, b);
            }
        }
    }
    float4 s0 = weights[9216 + 16 + o], s1 = weights[9216 + 16 + o + 1];
    [unroll] for (n = 0; n < 8; ++n) {
        int2 q = p + int2(n % 4, n / 4);
        if (q.x < w && q.y < h) {
            dst[int3(q, o)] = max(sum0[n], 0) + min(sum0[n], 0) * s0;
            dst[int3(q, o + 1)] = max(sum1[n], 0) + min(sum1[n], 0) * s1;
        }
    }
}
)";

// Sixteen values a pixel and colour to four by four pixels, over the plain picture each pixel of which is repeated (the
// network gives the difference). `ground` is the slice written: over black 0, over white 1.
const char* const kShuffle = R"(
Texture2DArray<float4> src : register(t0);
Texture2D<float4> picture : register(t1);
RWTexture2DArray<float4> dst : register(u0);
[numthreads(8, 8, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    int2 p = int2(id.x, id.y + from_row);
    if (p.x >= w || p.y >= h) return;
    int2 small = p / 4 + inset, part = p % 4;
    int n = part.y * 4 + part.x;
    float4 c = picture.Load(int3(small + int2(tx, ty), 0));
    float3 plain = c.rgb * c.a + ground * (1.0 - c.a);
    float3 v;
    [unroll] for (int k = 0; k < 3; ++k) v[k] = src.Load(int4(small, k * 4 + n / 4, 0))[n % 4];
    dst[int3(p, ground)] = float4(saturate(plain + v), 1);
}
)";

// Over each of the picture's pixels, how far the result's mean is from it: for both grounds.
const char* const kLevel = R"(
Texture2DArray<float4> big : register(t0);
Texture2D<float4> picture : register(t1);
RWTexture2DArray<float4> dst : register(u0);
[numthreads(8, 8, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    int2 p = int2(id.x, id.y + from_row);
    if (p.x >= w || p.y >= h) return;
    float4 c = picture.Load(int3(p + int2(tx, ty), 0));
    [unroll] for (int g = 0; g < 2; ++g) {
        float3 sum = 0;
        [unroll] for (int y = 0; y < 4; ++y) [unroll] for (int x = 0; x < 4; ++x) sum += big.Load(int4(p * 4 + int2(x, y), g, 0)).rgb;
        dst[int3(p, g)] = float4(c.rgb * c.a + g * (1.0 - c.a) - sum / 16, 0);
    }
}
)";

// That difference smoothed (a binomial of five by five), so that only a colour's level moves and no edge is drawn back.
const char* const kSmooth = R"(
Texture2DArray<float4> src : register(t0);
RWTexture2DArray<float4> dst : register(u0);
[numthreads(8, 8, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    int2 p = int2(id.x, id.y + from_row);
    if (p.x >= w || p.y >= h) return;
    static const float k[5] = {1 / 16.0, 4 / 16.0, 6 / 16.0, 4 / 16.0, 1 / 16.0};
    [unroll] for (int g = 0; g < 2; ++g) {
        float3 sum = 0;
        [unroll] for (int y = -2; y <= 2; ++y) [unroll] for (int x = -2; x <= 2; ++x)
            sum += src.Load(int4(clamp(p + int2(x, y), 0, int2(w, h) - 1), g, 0)).rgb * (k[x + 2] * k[y + 2]);
        dst[int3(p, g)] = float4(sum, 0);
    }
}
)";

// The two grounds to one colour and alpha: what is the same over black and white is the picture's own, what differs shows
// how see-through it is. Where hardly anything is left of it, the picture's own colour under it, plainly enlarged (a
// picture added as light has its colour there). At half the size, the mean of four, each by its alpha.
const char* const kJoin = R"(
Texture2DArray<float4> big : register(t0);
Texture2DArray<float4> level : register(t1);
Texture2D<float4> picture : register(t2);
RWTexture2D<unorm float4> dst : register(u0);
SamplerState smooth : register(s0);
[numthreads(8, 8, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    int2 p = int2(id.x, id.y + from_row);
    if (p.x >= w || p.y >= h) return;
    int n = 4 / scale;
    // Over black and white, the mean over this pixel, with the level put right.
    float3 k = 0, l = 0;
    for (int y = 0; y < n; ++y) for (int x = 0; x < n; ++x) {
        int2 at = p * n + int2(x, y) + inset * 4;
        k += big.Load(int4(at, 0, 0)).rgb;
        l += big.Load(int4(at, 1, 0)).rgb;
    }
    k /= n * n;
    l /= n * n;
    uint sw, sh, slices;
    level.GetDimensions(sw, sh, slices);
    float2 uv = min((p + 0.5) / scale + inset, read - 0.5) / float2(sw, sh);
    k = saturate(k + level.SampleLevel(smooth, float3(uv, 0), 0).rgb);
    l = saturate(l + level.SampleLevel(smooth, float3(uv, 1), 0).rgb);
    int2 out_at = p + int2(tx, ty) * scale;
    if (!ground) {
        dst[out_at] = float4(k, 1);
        return;
    }
    float alpha = saturate(1 - dot(l - k, 1 / 3.0));
    uint pw, ph;
    picture.GetDimensions(pw, ph);
    float3 own = picture.SampleLevel(smooth, (out_at + 0.5) / (float2(pw, ph) * scale), 0).rgb;
    float there = saturate((alpha - 0.02) / 0.08);
    dst[out_at] = float4(lerp(own, saturate(k / max(alpha, 1 / 255.0)), there), alpha);
}
)";

// A level from the one above it: the mean of four, each colour by its alpha (the plain mean where all are see-through).
const char* const kHalve = R"(
Texture2D<float4> src : register(t0);
RWTexture2D<unorm float4> dst : register(u0);
[numthreads(8, 8, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    int2 p = int2(id.x, id.y + from_row);
    if (p.x >= w || p.y >= h) return;
    float4 sum = 0;
    float3 plain = 0;
    [unroll] for (int y = 0; y < 2; ++y) [unroll] for (int x = 0; x < 2; ++x) {
        float4 c = src.Load(int3(p * 2 + int2(x, y), 0));
        sum += float4(c.rgb * c.a, c.a);
        plain += c.rgb;
    }
    dst[p] = float4(sum.a > 0.02 ? sum.rgb / sum.a : plain / 4, sum.a / 4);
}
)";

// BC7 for each block of four by four, in one of two of its ways. Mode 6: one line through the block's colours and alphas
// (the main axis of their spread, by a few steps of the power method), its ends put right once by least squares from the
// steps chosen, the ends in seven bits a channel and one shared by an end's four, sixteen steps between them. Where the
// alpha changes within a block, mode 5 is tried beside it: a line for the colours and one for the alpha, four steps each.
// A note's rim needs it: white, black and nothing in one block lie on no one line, and its dark outline had dents at the
// blocks' corners. The way that is nearer over a black and a white ground together is kept.
const char* const kBlocks = R"(
Texture2D<float4> src : register(t0);
RWTexture2D<uint4> dst : register(u0);
static const float steps[16] = {0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64};
static const float four_steps[4] = {0, 21, 43, 64};
// How far a pixel is from what it should be, as it is seen: over black and over white; and a little for its colour alone,
// since the filter between two pixels takes a see-through one's colour in.
float off_by(float4 is, float4 should) {
    float3 black = (is.rgb * is.a - should.rgb * should.a) / 255;
    float3 white = black - (is.a - should.a);
    float3 plain = is.rgb - should.rgb;
    return dot(black, black) + dot(white, white) + dot(plain, plain) * 0.06;
}
// An end as eight bits a channel whose last bit all four share: the nearer of the two.
uint4 end_bits(float4 v, out uint last) {
    uint4 best = 0;
    float least = 1e9;
    last = 0;
    [unroll] for (uint p = 0; p < 2; ++p) {
        uint4 q = (uint4)clamp(round((v - p) / 2), 0, 127);
        float4 d = (float4)(q * 2 + p) - v;
        float e = dot(d, d);
        if (e < least) { least = e; best = q; last = p; }
    }
    return best;
}
void put(inout uint4 b, inout uint at, uint value, uint bits) {
    uint word = at / 32, shift = at % 32;
    b[word] |= value << shift;
    if (shift + bits > 32) b[word + 1] |= value >> (32 - shift);
    at += bits;
}
[numthreads(4, 4, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    int2 p = int2(id.x, id.y + from_row);
    if (p.x >= w || p.y >= h) return;
    float4 c[16];
    float4 mean = 0;
    int i;
    [unroll] for (i = 0; i < 16; ++i) {
        c[i] = src.Load(int3(p * 4 + int2(i % 4, i / 4), 0)) * 255;
        mean += c[i];
    }
    mean /= 16;
    float4 cx = 0, cy = 0, cz = 0, cw = 0;
    [unroll] for (i = 0; i < 16; ++i) {
        float4 d = c[i] - mean;
        cx += d * d.x; cy += d * d.y; cz += d * d.z; cw += d * d.w;
    }
    // The start: the column of the channel that spreads most.
    float most = max(max(cx.x, cy.y), max(cz.z, cw.w));
    float4 axis = most == cx.x ? cx : most == cy.y ? cy : most == cz.z ? cz : cw;
    [unroll] for (i = 0; i < 6; ++i) {
        axis = float4(dot(cx, axis), dot(cy, axis), dot(cz, axis), dot(cw, axis));
        axis /= max(max(max(abs(axis.x), abs(axis.y)), max(abs(axis.z), abs(axis.w))), 1e-6);
    }
    float len = dot(axis, axis);
    float4 a = mean, b = mean;
    if (most > 1e-3 && len > 1e-6) {
        float lo = 1e9, hi = -1e9;
        [unroll] for (i = 0; i < 16; ++i) {
            float t = dot(c[i] - mean, axis) / len;
            lo = min(lo, t);
            hi = max(hi, t);
        }
        a = clamp(mean + axis * lo, 0, 255);
        b = clamp(mean + axis * hi, 0, 255);
        // Once by least squares: the ends that fit the steps chosen best.
        float4 along = b - a;
        float l2 = dot(along, along);
        if (l2 > 1) {
            float aa = 0, ab = 0, bb = 0;
            float4 ca = 0, cb = 0;
            [unroll] for (i = 0; i < 16; ++i) {
                float t = round(saturate(dot(c[i] - a, along) / l2) * 15) / 15;
                aa += (1 - t) * (1 - t); ab += t * (1 - t); bb += t * t;
                ca += c[i] * (1 - t); cb += c[i] * t;
            }
            float det = aa * bb - ab * ab;
            if (abs(det) > 1e-3) {
                a = clamp((ca * bb - cb * ab) / det, 0, 255);
                b = clamp((cb * aa - ca * ab) / det, 0, 255);
            }
        }
    }
    uint pa, pb;
    uint4 qa = end_bits(a, pa), qb = end_bits(b, pb);
    float4 ra = qa * 2 + pa, rb = qb * 2 + pb, along = rb - ra;
    float l2 = max(dot(along, along), 1e-6);
    uint step[16];
    [unroll] for (i = 0; i < 16; ++i) {
        // The step nearest by the place along the line, then its two neighbours tried: the steps are not quite even.
        float t = saturate(dot(c[i] - ra, along) / l2) * 64;
        int near = clamp((int)round(t * 15 / 64), 0, 15);
        uint best = near;
        float least = abs(steps[near] - t);
        if (near > 0 && abs(steps[near - 1] - t) < least) { best = near - 1; least = abs(steps[near - 1] - t); }
        if (near < 15 && abs(steps[near + 1] - t) < least) best = near + 1;
        step[i] = best;
    }
    // The first step's highest bit is not kept: the ends trade places when it is set.
    if (step[0] >= 8) {
        uint4 q = qa; qa = qb; qb = q;
        uint s = pa; pa = pb; pb = s;
        [unroll] for (i = 0; i < 16; ++i) step[i] = 15 - step[i];
    }
    uint4 bits = 0;
    uint at = 0;
    float thin = 255, thick = 0;
    [unroll] for (i = 0; i < 16; ++i) { thin = min(thin, c[i].a); thick = max(thick, c[i].a); }
    [branch] if (thick - thin > 2) {
        // Mode 6 as a player reads it, against the block: what mode 5 has to be nearer than.
        float one_line = 0;
        float4 ea = qa * 2 + pa, eb = qb * 2 + pb;
        [unroll] for (i = 0; i < 16; ++i) one_line += off_by(floor((ea * (64 - steps[step[i]]) + eb * steps[step[i]] + 32) / 64), c[i]);
        // The colours' own line, each pixel counting by how much of it is seen.
        float weight[16];
        float3 centre = 0;
        float all = 0;
        [unroll] for (i = 0; i < 16; ++i) {
            weight[i] = 0.06 + c[i].a * c[i].a / 65025;
            centre += c[i].rgb * weight[i];
            all += weight[i];
        }
        centre /= all;
        float3 mx = 0, my = 0, mz = 0;
        [unroll] for (i = 0; i < 16; ++i) {
            float3 d = c[i].rgb - centre;
            mx += d * d.x * weight[i]; my += d * d.y * weight[i]; mz += d * d.z * weight[i];
        }
        float widest = max(mx.x, max(my.y, mz.z));
        float3 colours_axis = widest == mx.x ? mx : widest == my.y ? my : mz;
        [unroll] for (i = 0; i < 6; ++i) {
            colours_axis = float3(dot(mx, colours_axis), dot(my, colours_axis), dot(mz, colours_axis));
            colours_axis /= max(max(abs(colours_axis.x), max(abs(colours_axis.y), abs(colours_axis.z))), 1e-6);
        }
        float3 near_end = centre, far_end = centre;
        float along_itself = dot(colours_axis, colours_axis);
        if (widest > 1e-3 && along_itself > 1e-6) {
            float lo = 1e9, hi = -1e9;
            [unroll] for (i = 0; i < 16; ++i) {
                // A pixel hardly seen does not stretch the line: the others would lose steps to it.
                if (weight[i] < 0.08) continue;
                float t = dot(c[i].rgb - centre, colours_axis) / along_itself;
                lo = min(lo, t);
                hi = max(hi, t);
            }
            if (lo > hi) lo = hi = 0;
            near_end = clamp(centre + colours_axis * lo, 0, 255);
            far_end = clamp(centre + colours_axis * hi, 0, 255);
        }
        float2 alphas = float2(thin, thick);
        // Once by least squares, as above, for the colours and for the alpha.
        float3 span = far_end - near_end;
        float span2 = dot(span, span);
        float caa = 0, cab = 0, cbb = 0, aaa = 0, aab = 0, abb = 0;
        float3 cca = 0, ccb = 0;
        float aca = 0, acb = 0;
        [unroll] for (i = 0; i < 16; ++i) {
            float t = span2 > 1 ? round(saturate(dot(c[i].rgb - near_end, span) / span2) * 3) / 3 : 0;
            caa += (1 - t) * (1 - t) * weight[i]; cab += t * (1 - t) * weight[i]; cbb += t * t * weight[i];
            cca += c[i].rgb * (1 - t) * weight[i]; ccb += c[i].rgb * t * weight[i];
            float u = round((c[i].a - thin) / (thick - thin) * 3) / 3;
            aaa += (1 - u) * (1 - u); aab += u * (1 - u); abb += u * u;
            aca += c[i].a * (1 - u); acb += c[i].a * u;
        }
        float det3 = caa * cbb - cab * cab, det1 = aaa * abb - aab * aab;
        if (abs(det3) > 1e-3) {
            near_end = clamp((cca * cbb - ccb * cab) / det3, 0, 255);
            far_end = clamp((ccb * caa - cca * cab) / det3, 0, 255);
        }
        // Alphas at the very ends stay there: nothing stays nothing, and what covers all covers all.
        if (abs(det1) > 1e-3) {
            float2 fit = clamp(float2(aca * abb - acb * aab, acb * aaa - aca * aab) / det1, 0, 255);
            alphas = float2(thin < 1 ? 0 : fit.x, thick > 254 ? 255 : fit.y);
        }
        uint3 ka = (uint3)round(near_end * 127 / 255), kb = (uint3)round(far_end * 127 / 255);
        uint2 ks = (uint2)round(alphas);
        // Seven bits to eight as the card does it: the highest is repeated at the end.
        float3 sa = ka * 2 + ka / 64, sb = kb * 2 + kb / 64;
        uint colour_step[16], alpha_step[16];
        float two_lines = 0;
        [unroll] for (i = 0; i < 16; ++i) {
            float4 best = 0;
            float nearest = 1e9, closest = 1e9;
            colour_step[i] = alpha_step[i] = 0;
            [unroll] for (uint k = 0; k < 4; ++k) {
                float3 v = floor((sa * (64 - four_steps[k]) + sb * four_steps[k] + 32) / 64);
                float3 d = v - c[i].rgb;
                if (dot(d, d) < nearest) { nearest = dot(d, d); best.rgb = v; colour_step[i] = k; }
                float a1 = floor((ks.x * (64 - four_steps[k]) + ks.y * four_steps[k] + 32) / 64);
                if (abs(a1 - c[i].a) < closest) { closest = abs(a1 - c[i].a); best.a = a1; alpha_step[i] = k; }
            }
            two_lines += off_by(best, c[i]);
        }
        if (two_lines < one_line) {
            // As above, the first step of each is kept without its highest bit.
            if (colour_step[0] >= 2) {
                uint3 q = ka; ka = kb; kb = q;
                [unroll] for (i = 0; i < 16; ++i) colour_step[i] = 3 - colour_step[i];
            }
            if (alpha_step[0] >= 2) {
                ks = ks.yx;
                [unroll] for (i = 0; i < 16; ++i) alpha_step[i] = 3 - alpha_step[i];
            }
            put(bits, at, 32, 6);
            put(bits, at, 0, 2);
            put(bits, at, ka.x, 7); put(bits, at, kb.x, 7);
            put(bits, at, ka.y, 7); put(bits, at, kb.y, 7);
            put(bits, at, ka.z, 7); put(bits, at, kb.z, 7);
            put(bits, at, ks.x, 8); put(bits, at, ks.y, 8);
            put(bits, at, colour_step[0], 1);
            [unroll] for (i = 1; i < 16; ++i) put(bits, at, colour_step[i], 2);
            put(bits, at, alpha_step[0], 1);
            [unroll] for (i = 1; i < 16; ++i) put(bits, at, alpha_step[i], 2);
            dst[p] = bits;
            return;
        }
    }
    put(bits, at, 64, 7);
    put(bits, at, qa.x, 7); put(bits, at, qb.x, 7);
    put(bits, at, qa.y, 7); put(bits, at, qb.y, 7);
    put(bits, at, qa.z, 7); put(bits, at, qb.z, 7);
    put(bits, at, qa.w, 7); put(bits, at, qb.w, 7);
    put(bits, at, pa, 1); put(bits, at, pb, 1);
    put(bits, at, step[0], 3);
    [unroll] for (i = 1; i < 16; ++i) put(bits, at, step[i], 4);
    dst[p] = bits;
}
)";

// A texture of the device's with its views.
struct Picture {
    Held<ID3D11Texture2D> texture;
    Held<ID3D11ShaderResourceView> read;
    Held<ID3D11UnorderedAccessView> write;
};

// The pixels a group of a shader's threads covers, and how many groups deep it goes (a convolution: two slices each).
struct Group {
    int w = 8, h = 8, deep = 1;
};

class Direct3D final : public Enlarger {
public:
    std::filesystem::path folder;  // where the compiled shaders are kept
    bool start(std::string& why);
    bool enlarge(const std::uint8_t* rgba, int w, int h, int scale, const std::function<bool()>& go_on, std::vector<Level>& out,
                 Took* took) override;
    std::string card() const override { return card_; }

private:
    bool compile(const char* name, const char* text, const D3D_SHADER_MACRO* defines, Held<ID3D11ComputeShader>& out, std::string& why);
    bool weights(std::string& why);
    bool picture(int w, int h, int slices, int levels, DXGI_FORMAT format, Picture& p, const void* pixels = nullptr, int stride = 0);
    // A shader over `w` by `h` (groups of `group` by `group`), in slices of rows; false when the work is to stop.
    bool run(ID3D11ComputeShader* shader, Job job, std::initializer_list<ID3D11ShaderResourceView*> reads, ID3D11UnorderedAccessView* write, double cost,
             Group group = {});
    // The slice handed over so far, waited for; false when the work is to stop.
    bool settle();

    Held<ID3D11Device> device_;
    Held<ID3D11DeviceContext> context_;
    Held<ID3D11Buffer> job_;
    Held<ID3D11Query> clock_, from_, to_;  // a slice's own time on the graphics card
    Held<ID3D11SamplerState> smooth_;
    Held<ID3D11ComputeShader> lay_, first_, other_, shuffle_, level_, smoother_, join_, halve_, blocks_;
    std::array<Held<ID3D11ShaderResourceView>, kLayers> weights_;
    Picture features_[2], big_, levels_[2];
    HANDLE timer_ = nullptr;
    std::string card_;
    const std::function<bool()>* go_on_ = nullptr;
    // What the network's multiply-adds cost here, learnt as it runs: milliseconds for a thousand million of them.
    double per_billion_ = 4;
    double open_ = 0;  // the work handed over since the last wait, in thousand millions
    Took took_;
};

bool Direct3D::compile(const char* name, const char* text, const D3D_SHADER_MACRO* defines, Held<ID3D11ComputeShader>& out, std::string& why) {
    // Windows' own compiler, the one ANGLE compiles the game's shaders with.
    static const auto d3d_compile = [] {
        HMODULE lib = LoadLibraryExW(L"d3dcompiler_47.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        return lib ? reinterpret_cast<decltype(&D3DCompile)>(reinterpret_cast<void*>(GetProcAddress(lib, "D3DCompile"))) : nullptr;
    }();
    if (!d3d_compile) {
        why = "no Direct3D shader compiler (d3dcompiler_47.dll)";
        return false;
    }
    std::string whole = std::string(kCommon) + text;
    // Compiled before: the file named by the text it was made from.
    for (const D3D_SHADER_MACRO* d = defines; d && d->Name; ++d) whole = std::string("#define ") + d->Name + " " + d->Definition + "\n" + whole;
    std::uint64_t digest[2];
    names::digest(reinterpret_cast<const std::uint8_t*>(whole.data()), whole.size(), digest);
    char file[64];
    std::snprintf(file, sizeof file, "shader-%016llx%016llx.cso", static_cast<unsigned long long>(digest[0]), static_cast<unsigned long long>(digest[1]));
    if (!folder.empty()) {
        std::ifstream f(folder / file, std::ios::binary);
        const std::string kept((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
        // A file cut short or altered is refused here (the code carries a checksum), and made again.
        if (!kept.empty() && SUCCEEDED(device_->CreateComputeShader(kept.data(), kept.size(), nullptr, out.out()))) return true;
    }
    Held<ID3DBlob> code, errors;
    if (FAILED(d3d_compile(whole.data(), whole.size(), name, nullptr, nullptr, "main", "cs_5_0", D3DCOMPILE_OPTIMIZATION_LEVEL3, 0, code.out(), errors.out()))) {
        why = std::string(name) + " does not compile: " + (errors ? static_cast<const char*>(errors->GetBufferPointer()) : "no word why");
        return false;
    }
    if (FAILED(device_->CreateComputeShader(code->GetBufferPointer(), code->GetBufferSize(), nullptr, out.out()))) {
        why = std::string(name) + " is refused by the graphics card's driver";
        return false;
    }
    if (!folder.empty()) {
        std::ofstream f(folder / file, std::ios::binary | std::ios::trunc);
        f.write(static_cast<const char*>(code->GetBufferPointer()), static_cast<std::streamsize>(code->GetBufferSize()));
    }
    return true;
}

// The network's weights as the shaders read them, a buffer a convolution.
bool Direct3D::weights(std::string& why) {
    const std::size_t have = static_cast<std::size_t>(player_sharper_weights_end - player_sharper_weights) / 2;
    const std::uint8_t* at = player_sharper_weights;
    auto next = [&at] {
        const std::uint16_t h = static_cast<std::uint16_t>(at[0] | at[1] << 8);
        at += 2;
        return half(h);
    };
    std::size_t want = 0;
    for (int l = 0; l < kLayers; ++l) {
        const int in = l == 0 ? 3 : kChannels, out = l == kLayers - 1 ? kOutChannels : kChannels;
        want += static_cast<std::size_t>(in) * static_cast<std::size_t>(out) * 9 + static_cast<std::size_t>(out) + (l == kLayers - 1 ? 0 : kChannels);
    }
    if (have != want) {
        why = "the network's weights are not whole";
        return false;
    }
    for (int l = 0; l < kLayers; ++l) {
        const int in = l == 0 ? 3 : kChannels, out = l == kLayers - 1 ? kOutChannels : kChannels;
        // Vectors of four floats: nine neighbours of 1024 each, then the biases and the slopes.
        std::vector<float> v((9 * 1024 + 32) * 4, 0.0f);
        for (int o = 0; o < out; ++o)
            for (int i = 0; i < in; ++i)
                for (int k = 0; k < 9; ++k) v[static_cast<std::size_t>((((o / 4 * 16 + i / 4) * 9 + k) * 4 + i % 4) * 4 + o % 4)] = next();
        for (int o = 0; o < out; ++o) v[static_cast<std::size_t>(9 * 1024 * 4 + o)] = next();
        // The last convolution has no slopes: what is under 0 stays as it is.
        for (int o = 0; o < kChannels; ++o) v[static_cast<std::size_t>((9 * 1024 + 16) * 4 + o)] = l == kLayers - 1 ? 1.0f : next();
        D3D11_BUFFER_DESC d{};
        d.ByteWidth = static_cast<UINT>(v.size() * 4);
        d.Usage = D3D11_USAGE_IMMUTABLE;
        d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
        d.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;
        d.StructureByteStride = 16;
        D3D11_SUBRESOURCE_DATA s{};
        s.pSysMem = v.data();
        Held<ID3D11Buffer> buffer;
        if (FAILED(device_->CreateBuffer(&d, &s, buffer.out())) ||
            FAILED(device_->CreateShaderResourceView(buffer.get(), nullptr, weights_[static_cast<std::size_t>(l)].out()))) {
            why = "no room for the network's weights";
            return false;
        }
    }
    return true;
}

bool Direct3D::picture(int w, int h, int slices, int levels, DXGI_FORMAT format, Picture& p, const void* pixels, int stride) {
    D3D11_TEXTURE2D_DESC d{};
    d.Width = static_cast<UINT>(w);
    d.Height = static_cast<UINT>(h);
    d.MipLevels = static_cast<UINT>(levels);
    d.ArraySize = static_cast<UINT>(std::max(1, slices));
    d.Format = format;
    d.SampleDesc.Count = 1;
    d.Usage = pixels ? D3D11_USAGE_IMMUTABLE : D3D11_USAGE_DEFAULT;
    d.BindFlags = pixels ? D3D11_BIND_SHADER_RESOURCE : D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_UNORDERED_ACCESS;
    D3D11_SUBRESOURCE_DATA s{};
    s.pSysMem = pixels;
    s.SysMemPitch = static_cast<UINT>(stride);
    p.read.clear();
    p.write.clear();
    if (FAILED(device_->CreateTexture2D(&d, pixels ? &s : nullptr, p.texture.out()))) return false;
    if (levels > 1) return true;  // its levels get views of their own
    if (slices > 0) {
        // An array, however few slices: the shaders read and write it as one.
        D3D11_SHADER_RESOURCE_VIEW_DESC r{};
        r.Format = format;
        r.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2DARRAY;
        r.Texture2DArray.MipLevels = 1;
        r.Texture2DArray.ArraySize = static_cast<UINT>(slices);
        D3D11_UNORDERED_ACCESS_VIEW_DESC u{};
        u.Format = format;
        u.ViewDimension = D3D11_UAV_DIMENSION_TEXTURE2DARRAY;
        u.Texture2DArray.ArraySize = static_cast<UINT>(slices);
        return SUCCEEDED(device_->CreateShaderResourceView(p.texture.get(), &r, p.read.out())) &&
               SUCCEEDED(device_->CreateUnorderedAccessView(p.texture.get(), &u, p.write.out()));
    }
    return SUCCEEDED(device_->CreateShaderResourceView(p.texture.get(), nullptr, p.read.out())) &&
           (pixels || SUCCEEDED(device_->CreateUnorderedAccessView(p.texture.get(), nullptr, p.write.out())));
}

bool Direct3D::start(std::string& why) {
    // Loaded by name, as Windows' own: a player that never enlarges loads neither.
    HMODULE d3d = LoadLibraryExW(L"d3d11.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    auto create = d3d ? reinterpret_cast<PFN_D3D11_CREATE_DEVICE>(reinterpret_cast<void*>(GetProcAddress(d3d, "D3D11CreateDevice"))) : nullptr;
    if (!create) {
        why = "no Direct3D 11";
        return false;
    }
    // The first adapter, as ANGLE takes it; feature level 11.0 has the compute shaders.
    const D3D_FEATURE_LEVEL want = D3D_FEATURE_LEVEL_11_0;
    if (FAILED(create(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, &want, 1, D3D11_SDK_VERSION, device_.out(), nullptr, context_.out()))) {
        why = "the graphics card has no Direct3D 11.0";
        return false;
    }
    Held<IDXGIDevice> dxgi;
    Held<IDXGIAdapter> adapter;
    if (SUCCEEDED(device_->QueryInterface(__uuidof(IDXGIDevice), reinterpret_cast<void**>(dxgi.out())))) {
        // Behind the game's drawing and everything else on the card.
        dxgi->SetGPUThreadPriority(-7);
        if (SUCCEEDED(dxgi->GetAdapter(adapter.out()))) {
            DXGI_ADAPTER_DESC d{};
            adapter->GetDesc(&d);
            char name[256] = "";
            WideCharToMultiByte(CP_UTF8, 0, d.Description, -1, name, sizeof name, nullptr, nullptr);
            card_ = name;
            // Windows' software renderer (a virtual machine, a card without its driver) would take the processor.
            if (d.VendorId == 0x1414) {
                why = "only Windows' software renderer is here";
                return false;
            }
        }
    }
    D3D11_BUFFER_DESC d{};
    d.ByteWidth = sizeof(Job);
    d.Usage = D3D11_USAGE_DEFAULT;
    d.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
    D3D11_QUERY_DESC q{};
    q.Query = D3D11_QUERY_TIMESTAMP_DISJOINT;
    D3D11_QUERY_DESC stamp{};
    stamp.Query = D3D11_QUERY_TIMESTAMP;
    D3D11_SAMPLER_DESC s{};
    s.Filter = D3D11_FILTER_MIN_MAG_MIP_LINEAR;
    s.AddressU = s.AddressV = s.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
    s.MaxLOD = D3D11_FLOAT32_MAX;
    if (FAILED(device_->CreateBuffer(&d, nullptr, job_.out())) || FAILED(device_->CreateQuery(&q, clock_.out())) ||
        FAILED(device_->CreateQuery(&stamp, from_.out())) || FAILED(device_->CreateQuery(&stamp, to_.out())) ||
        FAILED(device_->CreateSamplerState(&s, smooth_.out()))) {
        why = "the graphics card's device makes no buffers";
        return false;
    }
    // The first convolution reads one slice (the picture's three colours), the others sixteen.
    const D3D_SHADER_MACRO first[] = {{"IN", "1"}, {nullptr, nullptr}}, others[] = {{"IN", "16"}, {nullptr, nullptr}};
    if (!compile("lay", kLay, nullptr, lay_, why) || !compile("the first convolution", kConv, first, first_, why) ||
        !compile("a convolution", kConv, others, other_, why) ||
        !compile("shuffle", kShuffle, nullptr, shuffle_, why) || !compile("level", kLevel, nullptr, level_, why) ||
        !compile("smooth", kSmooth, nullptr, smoother_, why) || !compile("join", kJoin, nullptr, join_, why) ||
        !compile("halve", kHalve, nullptr, halve_, why) || !compile("blocks", kBlocks, nullptr, blocks_, why) || !weights(why))
        return false;
    // The network's two pictures of 64 channels, which its convolutions go back and forth between, and a tile's results.
    const int result = kTile + 2 * kEdge;
    if (!picture(kTileFull, kTileFull, kSlices, 1, DXGI_FORMAT_R16G16B16A16_FLOAT, features_[0]) ||
        !picture(kTileFull, kTileFull, kSlices, 1, DXGI_FORMAT_R16G16B16A16_FLOAT, features_[1]) ||
        !picture(result * kUp, result * kUp, 2, 1, DXGI_FORMAT_R16G16B16A16_FLOAT, big_) ||
        !picture(result, result, 2, 1, DXGI_FORMAT_R16G16B16A16_FLOAT, levels_[0]) ||
        !picture(result, result, 2, 1, DXGI_FORMAT_R16G16B16A16_FLOAT, levels_[1])) {
        why = "no room for the network's pictures on the graphics card";
        return false;
    }
    // A wait of well under a millisecond between looks at whether a slice is done (Windows 10 1803 on; a plain one before).
    timer_ = CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
    if (!timer_) timer_ = CreateWaitableTimerExW(nullptr, nullptr, 0, TIMER_ALL_ACCESS);
    return true;
}

bool Direct3D::settle() {
    if (open_ <= 0) return (*go_on_)();
    const double began = now_ms();
    context_->End(to_.get());
    context_->End(clock_.get());
    context_->Flush();
    D3D11_QUERY_DATA_TIMESTAMP_DISJOINT clock{};
    for (;;) {
        const HRESULT r = context_->GetData(clock_.get(), &clock, sizeof clock, 0);
        if (r == S_OK) break;
        if (FAILED(r)) return false;  // the device went
        LARGE_INTEGER t;
        t.QuadPart = -1000;  // 0.1 ms: as short as Windows' clock lets a wait be
        if (timer_ && SetWaitableTimer(timer_, &t, 0, nullptr, nullptr, FALSE)) WaitForSingleObject(timer_, 10);
        else Sleep(1);
    }
    took_.wait_ms += now_ms() - began;
    ++took_.slices;
    UINT64 from = 0, to = 0;
    if (context_->GetData(from_.get(), &from, sizeof from, 0) == S_OK && context_->GetData(to_.get(), &to, sizeof to, 0) == S_OK && !clock.Disjoint &&
        clock.Frequency && to > from) {
        // What the slice took on the card, by its work: the next ones are cut by it. A slice the game's frame came into the
        // middle of says too much: one such does not make the next ones tiny.
        const double ms = static_cast<double>(to - from) * 1000.0 / static_cast<double>(clock.Frequency), seen = ms / open_;
        took_.gpu_ms += ms;
        took_.longest_ms = std::max(took_.longest_ms, ms);
        per_billion_ = std::clamp(seen, per_billion_ * 0.5, per_billion_ * 1.5);
    }
    open_ = 0;
    return (*go_on_)();
}

bool Direct3D::run(ID3D11ComputeShader* shader, Job job, std::initializer_list<ID3D11ShaderResourceView*> reads, ID3D11UnorderedAccessView* write, double cost,
                   Group group) {
    // `cost`: thousand millions of multiply-adds a pixel written (near enough: a texture read counted as a few).
    for (int row = 0; row < job.h;) {
        // As many rows as the slice has room for, a whole group at least.
        const double room = kSliceMs / per_billion_ - open_;
        int rows = static_cast<int>(room / (cost * job.w));
        rows = std::clamp(rows / group.h * group.h, group.h, job.h - row + group.h - 1) / group.h * group.h;
        job.from_row = row;
        if (open_ <= 0) {
            // A slice starts: its time from here.
            context_->Begin(clock_.get());
            context_->End(from_.get());
        }
        context_->UpdateSubresource(job_.get(), 0, nullptr, &job, 0, 0);
        ID3D11Buffer* b = job_.get();
        context_->CSSetConstantBuffers(0, 1, &b);
        context_->CSSetShader(shader, nullptr, 0);
        // Nothing is read that is still bound to be written.
        ID3D11UnorderedAccessView* none = nullptr;
        context_->CSSetUnorderedAccessViews(0, 1, &none, nullptr);
        context_->CSSetShaderResources(0, static_cast<UINT>(reads.size()), reads.begin());
        context_->CSSetUnorderedAccessViews(0, 1, &write, nullptr);
        context_->Dispatch(static_cast<UINT>((job.w + group.w - 1) / group.w), static_cast<UINT>(rows / group.h), static_cast<UINT>(group.deep));
        context_->CSSetUnorderedAccessViews(0, 1, &none, nullptr);
        ID3D11ShaderResourceView* nothing[3] = {};
        context_->CSSetShaderResources(0, 3, nothing);
        open_ += cost * job.w * rows;
        row += rows;
        if (open_ * per_billion_ >= kSliceMs * 0.9 && !settle()) return false;
    }
    return true;
}

bool Direct3D::enlarge(const std::uint8_t* rgba, int w, int h, int scale, const std::function<bool()>& go_on, std::vector<Level>& out, Took* took) {
    const double began = now_ms();
    took_ = Took{};
    go_on_ = &go_on;
    open_ = 0;
    if (w < 4 || h < 4 || w % 2 || h % 2 || (scale != 2 && scale != 4) || w * scale > 16384 || h * scale > 16384) return false;
    Picture source;
    if (!picture(w, h, 0, 1, DXGI_FORMAT_R8G8B8A8_UNORM, source, rgba, w * 4)) return false;
    // See-through anywhere: both grounds; none of it: one.
    bool clear = false;
    for (std::size_t i = 3, n = static_cast<std::size_t>(w) * static_cast<std::size_t>(h) * 4; i < n && !clear; i += 4) clear = rgba[i] != 255;
    // The enlarged picture and its smaller levels, down to half the picture's own size.
    const int ow = w * scale, oh = h * scale;
    int count = 1;
    while (count < (scale == 4 ? 4 : 3) && (ow >> count) >= 4 && (oh >> count) >= 4 && (ow >> count) % 4 == 0 && (oh >> count) % 4 == 0) ++count;
    Picture whole;
    if (!picture(ow, oh, 0, count, DXGI_FORMAT_R8G8B8A8_UNORM, whole)) return false;
    std::vector<Held<ID3D11ShaderResourceView>> reads(static_cast<std::size_t>(count));
    std::vector<Held<ID3D11UnorderedAccessView>> writes(static_cast<std::size_t>(count));
    for (int l = 0; l < count; ++l) {
        D3D11_SHADER_RESOURCE_VIEW_DESC r{};
        r.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
        r.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
        r.Texture2D.MostDetailedMip = static_cast<UINT>(l);
        r.Texture2D.MipLevels = 1;
        D3D11_UNORDERED_ACCESS_VIEW_DESC u{};
        u.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
        u.ViewDimension = D3D11_UAV_DIMENSION_TEXTURE2D;
        u.Texture2D.MipSlice = static_cast<UINT>(l);
        if (FAILED(device_->CreateShaderResourceView(whole.texture.get(), &r, reads[static_cast<std::size_t>(l)].out())) ||
            FAILED(device_->CreateUnorderedAccessView(whole.texture.get(), &u, writes[static_cast<std::size_t>(l)].out())))
            return false;
    }
    ID3D11SamplerState* sampler = smooth_.get();
    context_->CSSetSamplers(0, 1, &sampler);
    const float zero[4] = {0, 0, 0, 0};
    // A pixel's multiply-adds, in thousand millions: nine neighbours by the channels read and written.
    auto conv = [](int in, int o) { return 9.0 * in * o / 1e9; };
    for (int ty = 0; ty < h; ty += kTile) {
        for (int tx = 0; tx < w; tx += kTile) {
            const int tw = std::min(kTile, w - tx), th = std::min(kTile, h - ty);
            // The tile with its margin, cut at the picture's edges (the network knows nothing past them as black).
            const int x0 = std::max(0, tx - kMargin), y0 = std::max(0, ty - kMargin);
            const int x1 = std::min(w, tx + tw + kMargin), y1 = std::min(h, ty + th + kMargin);
            Job job{0, x1 - x0, y1 - y0, x0, y0, 0, scale, 0, 0, 0, 0, 0};
            // What the result keeps around the tile's own pixels: a smaller margin, cut at the edges too.
            const int rx0 = std::max(0, tx - kEdge), ry0 = std::max(0, ty - kEdge);
            const int rx1 = std::min(w, tx + tw + kEdge), ry1 = std::min(h, ty + th + kEdge);
            for (int ground = 0; ground < (clear ? 2 : 1); ++ground) {
                // Nothing left of the tile before it past this one's edges.
                context_->ClearUnorderedAccessViewFloat(features_[0].write.get(), zero);
                context_->ClearUnorderedAccessViewFloat(features_[1].write.get(), zero);
                job.ground = ground;
                if (!run(lay_.get(), job, {source.read.get()}, features_[0].write.get(), 10 / 1e9)) return false;
                int from = 0;
                for (int l = 0; l < kLayers; ++l) {
                    if (!run(l == 0 ? first_.get() : other_.get(), job, {features_[from].read.get(), weights_[static_cast<std::size_t>(l)].get()},
                             features_[1 - from].write.get(), conv(l == 0 ? 4 : kChannels, l == kLayers - 1 ? kOutChannels : kChannels), {32, 16, l == kLayers - 1 ? kOutChannels / 8 : kSlices / 2}))
                        return false;
                    from = 1 - from;
                }
                const Job up{0, (rx1 - rx0) * kUp, (ry1 - ry0) * kUp, x0, y0, ground, scale, 0, rx0 - x0, ry0 - y0, 0, 0};
                if (!run(shuffle_.get(), up, {features_[from].read.get(), source.read.get()}, big_.write.get(), 20 / 1e9)) return false;
            }
            // The level, smoothed, then the two grounds joined into the whole.
            const Job mean{0, rx1 - rx0, ry1 - ry0, rx0, ry0, 0, scale, 0, 0, 0, 0, 0};
            if (!run(level_.get(), mean, {big_.read.get(), source.read.get()}, levels_[0].write.get(), 200 / 1e9) ||
                !run(smoother_.get(), mean, {levels_[0].read.get()}, levels_[1].write.get(), 300 / 1e9))
                return false;
            const Job both{0, tw * scale, th * scale, tx, ty, clear ? 1 : 0, scale, 0, tx - rx0, ty - ry0, rx1 - rx0, ry1 - ry0};
            if (!run(join_.get(), both, {big_.read.get(), levels_[1].read.get(), source.read.get()}, writes[0].get(), 60 / 1e9)) return false;
        }
    }
    for (int l = 1; l < count; ++l) {
        const Job half_job{0, ow >> l, oh >> l, 0, 0, 0, 0, 0, 0, 0, 0, 0};
        if (!run(halve_.get(), half_job, {reads[static_cast<std::size_t>(l - 1)].get()}, writes[static_cast<std::size_t>(l)].get(), 20 / 1e9)) return false;
    }
    // The blocks of each level, copied to where the processor reads them, a band of rows at a time.
    out.clear();
    for (int l = 0; l < count; ++l) {
        const int bw = (ow >> l) / 4, bh = (oh >> l) / 4;
        Picture blocks;
        if (!picture(bw, bh, 0, 1, DXGI_FORMAT_R32G32B32A32_UINT, blocks)) return false;
        const Job all{0, bw, bh, 0, 0, 0, 0, 0, 0, 0, 0, 0};
        if (!run(blocks_.get(), all, {reads[static_cast<std::size_t>(l)].get()}, blocks.write.get(), 3000 / 1e9, {4, 4, 1})) return false;
        D3D11_TEXTURE2D_DESC d{};
        blocks.texture->GetDesc(&d);
        d.Usage = D3D11_USAGE_STAGING;
        d.BindFlags = 0;
        d.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        Held<ID3D11Texture2D> staging;
        if (FAILED(device_->CreateTexture2D(&d, nullptr, staging.out()))) return false;
        context_->CopyResource(staging.get(), blocks.texture.get());
        // Map waits for the copy itself.
        if (!settle()) return false;
        D3D11_MAPPED_SUBRESOURCE m{};
        if (FAILED(context_->Map(staging.get(), 0, D3D11_MAP_READ, 0, &m))) return false;
        Level level;
        level.w = ow >> l;
        level.h = oh >> l;
        level.blocks.resize(static_cast<std::size_t>(bw) * static_cast<std::size_t>(bh) * 16);
        for (int y = 0; y < bh; ++y)
            std::memcpy(level.blocks.data() + static_cast<std::size_t>(y) * static_cast<std::size_t>(bw) * 16,
                        static_cast<const std::uint8_t*>(m.pData) + static_cast<std::size_t>(y) * m.RowPitch, static_cast<std::size_t>(bw) * 16);
        context_->Unmap(staging.get(), 0);
        out.push_back(std::move(level));
    }
    took_.ms = now_ms() - began;
    if (took) *took = took_;
    return true;
}

}  // namespace

std::unique_ptr<Enlarger> Enlarger::make(const std::filesystem::path& folder, std::string& why) {
    auto d = std::make_unique<Direct3D>();
    d->folder = folder;
    if (!d->start(why)) return nullptr;
    return d;
}

}  // namespace player::sharper
