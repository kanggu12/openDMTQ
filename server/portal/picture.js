// The picture of a broadcast or a recording made better where it is watched, on the viewer's own graphics card: what the
// encoder left in it taken away (the ringing beside sharp edges, the corners of blocks, the steps in a dark sky), the
// colours drawn to the edges they belong to (a stream carries one colour for every four pixels), and the whole brought to
// the screen's own pixels with its edges sharp, where the browser only stretches it. A repair and no filter: colours and
// brightness stay as they were sent, and where nothing was lost nothing is changed.
//
// live.js loads this file with the first video, unless the viewer has turned it off (and as a worker before that: see the
// end). livePicture(video, canvas) draws each picture of the video on the canvas that lies over it. The video plays on
// underneath as ever, so that whenever this steps aside (no graphics card for it, too slow a one, too many pictures lost,
// picture in picture, a lost context) hiding the canvas is all it takes, and the viewer has what a browser shows by itself.
//
// What is in it that others made, both under the MIT License:
//   - the edge-adaptive enlarging and the sharpening come from AMD FidelityFX Super Resolution 1 (EASU and RCAS),
//     Copyright (c) 2021 Advanced Micro Devices, Inc. All rights reserved.
//   - the networks are Anime4K's Restore M and Upscale x2 M and S (v4), Copyright (c) 2019-2021 bloc97. All rights reserved.
// Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation
// files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy,
// modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
// Software is furnished to do so, subject to the following conditions: The above copyright notice and this permission notice
// shall be included in all copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY
// OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR
// PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR
// THE USE OR OTHER DEALINGS IN THE SOFTWARE.
self.livePicture = (() => {

// What is asked of the graphics card's context: no alpha and nothing kept between frames, as little as a canvas can cost; and
// none at all from the processor (the browser says so by this flag): that would take from the video what it needs.
const ASKED = { alpha: false, antialias: false, depth: false, stencil: false, preserveDrawingBuffer: false, failIfMajorPerformanceCaveat: true };

// ---- The passes, each a small program that draws one picture from others. k: four numbers of its own.

// One triangle over the whole target; the place comes from gl_FragCoord.
const VERTEX = `#version 300 es
void main() { vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2)); gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0); }`;
const HEAD = `#version 300 es
precision highp float; precision highp int; precision highp sampler2D;
layout(location = 0) out vec4 o;
uniform vec4 k;
`;
// Brightness and colour apart, by BT.709, as the stream has them. P() reads a pixel, the last one again past the border.
const PARTS = `
uniform sampler2D s0;
float lum(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }
vec2 chr(vec3 c, float y) { return vec2((c.b - y) / 1.8556, (c.r - y) / 1.5748); }
vec3 rgb(float y, vec2 c) { return vec3(y + 1.5748 * c.y, y - 0.187324 * c.x - 0.468124 * c.y, y + 1.8556 * c.x); }
float noise(vec2 p) { return fract(52.9829189 * fract(dot(p, vec2(0.06711056, 0.00583715)))); }
ivec2 last;
vec3 P(int x, int y) { return texelFetch(s0, clamp(ivec2(x, y), ivec2(0), last), 0).rgb; }
`;

const programs = {
  // Steps. Where two blocks of the encoder meet (every 16 and 8 pixels) and both are flat, each side goes half of the way to
  // the other, less with every pixel; and where everything around a place is as good as the same, the place takes its mean,
  // which is finer than the eight bits of the stream. Grain and drawing are larger than either and stay.
  // k: how large a step may be (in 255ths), how far it looks, how large a step between blocks may be.
  steps: `${HEAD}${PARTS}
void main() {
  last = textureSize(s0, 0) - 1;
  ivec2 p = ivec2(gl_FragCoord.xy);
  vec3 c = P(p.x, p.y), mend = vec3(0.0);
  for (int n = 0; n < 2; n++) {
    int size = 16 >> n, part = size / 2;
    ivec2 b = ((p + part) / size) * size;
    vec2 d = vec2(p) + 0.5 - vec2(b), fall = max(vec2(0.0), 1.0 - abs(d) / float(part));
    float t = k.z / 255.0 * (n == 0 ? 1.0 : 0.7), flat_ = t * 0.45;
    vec3 l = P(b.x - 1, p.y), r = P(b.x, p.y), u = P(p.x, b.y - 1), v = P(p.x, b.y);
    float x = max(lum(abs(l - P(b.x - part + 1, p.y))), lum(abs(r - P(b.x + part - 2, p.y))));
    float y = max(lum(abs(u - P(p.x, b.y - part + 1))), lum(abs(v - P(p.x, b.y + part - 2))));
    if (b.x > 0) mend -= sign(d.x) * 0.375 * (r - l) * fall.x * (1.0 - smoothstep(0.6 * t, t, lum(abs(r - l)))) * (1.0 - smoothstep(0.5 * flat_, flat_, x));
    if (b.y > 0) mend -= sign(d.y) * 0.375 * (v - u) * fall.y * (1.0 - smoothstep(0.6 * t, t, lum(abs(v - u)))) * (1.0 - smoothstep(0.5 * flat_, flat_, y));
  }
  c = clamp(c + mend, 0.0, 1.0);
  float a = noise(gl_FragCoord.xy) * 6.2831853;
  for (int n = 0; n < 2; n++) {
    float r = k.y * (n == 0 ? 1.0 : 0.45) * (0.55 + 0.45 * noise(gl_FragCoord.yx + 17.0 + float(n)));
    ivec2 e = ivec2(round(vec2(cos(a), sin(a)) * r)), f = ivec2(-e.y, e.x);
    vec3 q0 = P(p.x + e.x, p.y + e.y), q1 = P(p.x - e.x, p.y - e.y), q2 = P(p.x + f.x, p.y + f.y), q3 = P(p.x - f.x, p.y - f.y);
    vec3 m = (q0 + q1 + q2 + q3) * 0.25, far = max(max(abs(q0 - c), abs(q1 - c)), max(abs(q2 - c), abs(q3 - c)));
    // In the dark a step is larger in the stream, and is seen sooner.
    float t = k.x / 255.0 * mix(1.25, 0.8, smoothstep(0.1, 0.6, lum(c)));
    vec3 w = (1.0 - smoothstep(0.6 * t, t, abs(m - c))) * (1.0 - smoothstep(1.2 * t, 2.0 * t, far));
    c = mix(c, m, min(w.r, min(w.g, w.b)));
    a += 1.3;
  }
  o = vec4(c, 1.0);
}`,

  // Edges. Beside a strong one the brightness is made calm (there is ringing only there, and as much as the edge is high);
  // along one it is made even, where blocks have left it in steps; and the colours, sent once for every four pixels, are put
  // together anew so that they end where the brightness does. Away from edges a pixel stays as it is.
  // k: how calm, how much of the new colours, how even.
  edges: `${HEAD}${PARTS}
void main() {
  last = textureSize(s0, 0) - 1;
  ivec2 p = ivec2(gl_FragCoord.xy);
  vec2 px = 1.0 / vec2(last + 1);
  vec3 c = P(p.x, p.y);
  float y = lum(c), lo = y, hi = y, v[25];
  for (int j = 0; j < 5; j++) for (int i = 0; i < 5; i++) {
    float q = lum(P(p.x + i - 2, p.y + j - 2));
    v[j * 5 + i] = q; lo = min(lo, q); hi = max(hi, q);
  }
  float range = hi - lo, s = k.x * 0.075 * smoothstep(0.22, 0.75, range) + 0.0015, sum = 0.0, w = 0.0;
  for (int j = 0; j < 5; j++) for (int i = 0; i < 5; i++) {
    float d = v[j * 5 + i] - y, g = exp(-float((i - 2) * (i - 2) + (j - 2) * (j - 2)) / 5.0 - d * d / (2.0 * s * s));
    sum += d * g; w += g;
  }
  float yy = y + sum / w;
  if (k.z > 0.0 && range > 0.06) {
    // Which way the edge runs, from the nine places around, and how surely it is one edge.
    vec3 J = vec3(0.0);
    for (int j = 1; j <= 3; j++) for (int i = 1; i <= 3; i++) {
      vec2 g = vec2(v[j * 5 + i + 1] - v[j * 5 + i - 1], v[j * 5 + i + 5] - v[j * 5 + i - 5]);
      J += vec3(g.x * g.x, g.y * g.y, g.x * g.y);
    }
    float df = sqrt((J.x - J.y) * (J.x - J.y) + 4.0 * J.z * J.z), one = df / (J.x + J.y + 1e-5), m = yy, n = 1.0;
    vec2 d = normalize(vec2(-2.0 * J.z, J.x - J.y + df) + vec2(1e-6, 0.0)) * px, f = gl_FragCoord.xy * px;
    for (int i = 1; i <= 3; i++) {
      float a = lum(textureLod(s0, f + d * float(i), 0.0).rgb), b = lum(textureLod(s0, f - d * float(i), 0.0).rgb);
      float q = 0.18 * range + 0.01, g = exp(-float(i * i) / 5.0);
      float ga = g * exp(-(a - y) * (a - y) / (2.0 * q * q)), gb = g * exp(-(b - y) * (b - y) / (2.0 * q * q));
      m += a * ga + b * gb; n += ga + gb;
    }
    yy = mix(yy, m / n, k.z * smoothstep(0.55, 0.9, one) * smoothstep(0.06, 0.2, range));
  }
  // The colours as they were sent, one in the middle of four pixels: the nine around, by how near each is and how like in
  // brightness; or, where colour and brightness go together (a word, a note's rim), by the line they make, followed to this
  // pixel's brightness.
  vec2 cc = chr(c, y), at = (vec2(p) - 0.5) * 0.5, base = floor(at + 0.5);
  float n = 0.0, my = 0.0, myy = 0.0, jw = 0.0;
  vec2 mc = vec2(0.0), myc = vec2(0.0), mcc = vec2(0.0), jc = vec2(0.0), cl = vec2(9.0), ch = vec2(-9.0);
  for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) {
    vec2 site = base + vec2(i, j), dd = site - at;
    vec3 q = textureLod(s0, (site * 2.0 + 1.0) * px, 0.0).rgb;
    float ys = lum(q), g = exp(-dot(dd, dd) / 1.1), e = ys - yy, b = g * (exp(-e * e / 0.005) + 0.002);
    vec2 cs = chr(q, ys);
    n += g; my += g * ys; myy += g * ys * ys; mc += g * cs; myc += g * ys * cs; mcc += g * cs * cs;
    jc += b * cs; jw += b; cl = min(cl, cs); ch = max(ch, cs);
  }
  my /= n; mc /= n;
  float vy = myy / n - my * my;
  vec2 vc = mcc / n - mc * mc, cv = myc / n - my * mc, r2 = cv * cv / ((vy + 0.00002) * (vc + 0.00002));
  vec2 line = clamp(mc + cv / (vy + 0.0004) * (yy - my), cl - 0.6 * (ch - cl), ch + 0.6 * (ch - cl));
  cc = mix(cc, mix(jc / jw, line, clamp(r2 * r2, 0.0, 1.0) * 0.9), k.y * smoothstep(0.0002, 0.003, vy));
  o = vec4(rgb(yy, cc), 1.0);
}`,

  // What holds the networks: around each pixel, how the colour goes with the brightness (x, y), and the darkest and the
  // brightest there is (z, w).
  bounds: `${HEAD}${PARTS}
void main() {
  last = textureSize(s0, 0) - 1;
  ivec2 p = ivec2(gl_FragCoord.xy);
  float n = 0.0, my = 0.0, myy = 0.0, lo = 9.0, hi = -9.0;
  vec2 mc = vec2(0.0), myc = vec2(0.0), mcc = vec2(0.0);
  for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) {
    vec3 q = P(p.x + i * 2, p.y + j * 2);
    float y = lum(q), g = (i == 0 ? 2.0 : 1.0) * (j == 0 ? 2.0 : 1.0), z = lum(P(p.x + i, p.y + j));
    vec2 c = chr(q, y);
    n += g; my += g * y; myy += g * y * y; mc += g * c; myc += g * y * c; mcc += g * c * c;
    lo = min(lo, z); hi = max(hi, z);
  }
  my /= n; mc /= n;
  float vy = myy / n - my * my;
  vec2 cv = myc / n - my * mc, vc = mcc / n - mc * mc, r2 = cv * cv / ((vy + 0.00002) * (vc + 0.00002));
  o = vec4(clamp(cv / (vy + 0.0006), -4.0, 4.0) * smoothstep(0.3, 0.8, r2), lo, hi);
}`,

  // Twice as large: a network's four numbers of a pixel are what its four get on top of the plain enlargement (s1). Only
  // their brightness is taken, and not past the darkest and the brightest around (that would be a halo); the colour is the
  // mended picture's own (s2), and follows the brightness as it does around there (s3).
  // k: how far past, as a part of that range.
  larger: `${HEAD}${PARTS}
uniform sampler2D s1, s2, s3;
void main() {
  ivec2 p = ivec2(gl_FragCoord.xy), q = p / 2;
  vec2 at = gl_FragCoord.xy / vec2(2 * textureSize(s0, 0));
  float y = lum(textureLod(s1, at, 0.0).rgb) + texelFetch(s0, q, 0)[(p.y & 1) * 2 + (p.x & 1)];
  vec3 c = textureLod(s2, at, 0.0).rgb;
  vec4 b = texelFetch(s3, q, 0);
  float yc = lum(c), r = k.x * (b.w - b.z);
  y = clamp(y, b.z - r, b.w + r);
  o = vec4(rgb(y, chr(c, yc) + textureLod(s3, at, 0.0).xy * (y - yc)), 1.0);
}`,

  // To a larger size by the edges: AMD FSR 1's EASU, twelve pixels weighed along and across the edge they lie on.
  // k: pixels of the picture for one of ours.
  enlarge: `${HEAD}${PARTS}
void tap(inout vec3 aC, inout float aW, vec2 off, vec2 dir, vec2 len, float lob, float clp, vec3 c) {
  vec2 v = vec2(dot(off, dir), dot(off, vec2(-dir.y, dir.x))) * len;
  float d2 = min(dot(v, v), clp), wB = 0.4 * d2 - 1.0, wA = lob * d2 - 1.0;
  wB *= wB; wA *= wA; wB = 1.5625 * wB - 0.5625;
  aC += c * wB * wA; aW += wB * wA;
}
void side(inout vec2 dir, inout float len, float w, float lA, float lB, float lC, float lD, float lE) {
  float dx = lD - lB, lx = clamp(abs(dx) / max(max(abs(lD - lC), abs(lC - lB)), 1e-5), 0.0, 1.0);
  float dy = lE - lA, ly = clamp(abs(dy) / max(max(abs(lE - lC), abs(lC - lA)), 1e-5), 0.0, 1.0);
  dir += vec2(dx, dy) * w; len += (lx * lx + ly * ly) * w;
}
float l2(vec3 c) { return c.b * 0.5 + (c.r * 0.5 + c.g); }
void main() {
  last = textureSize(s0, 0) - 1;
  vec2 pp = gl_FragCoord.xy * k.xy - 0.5, fp = floor(pp);
  pp -= fp;
  int x = int(fp.x), y = int(fp.y);
  vec3 b = P(x, y - 1), c = P(x + 1, y - 1), e = P(x - 1, y), f = P(x, y), g = P(x + 1, y), h = P(x + 2, y);
  vec3 i = P(x - 1, y + 1), j = P(x, y + 1), m = P(x + 1, y + 1), l = P(x + 2, y + 1), n = P(x, y + 2), q = P(x + 1, y + 2);
  float bL = l2(b), cL = l2(c), eL = l2(e), fL = l2(f), gL = l2(g), hL = l2(h), iL = l2(i), jL = l2(j), mL = l2(m), lL = l2(l), nL = l2(n), qL = l2(q);
  vec2 dir = vec2(0.0);
  float len = 0.0;
  side(dir, len, (1.0 - pp.x) * (1.0 - pp.y), bL, eL, fL, gL, jL);
  side(dir, len, pp.x * (1.0 - pp.y), cL, fL, gL, hL, mL);
  side(dir, len, (1.0 - pp.x) * pp.y, fL, iL, jL, mL, nL);
  side(dir, len, pp.x * pp.y, gL, jL, mL, lL, qL);
  float r = dot(dir, dir);
  dir = r < 1.0 / 32768.0 ? vec2(1.0, 0.0) : dir * inversesqrt(r);
  len *= 0.5; len *= len;
  vec2 len2 = vec2(1.0 + (1.0 / max(abs(dir.x), abs(dir.y)) - 1.0) * len, 1.0 - 0.5 * len);
  float lob = 0.5 - 0.29 * len, clp = 1.0 / lob, aW = 0.0;
  vec3 aC = vec3(0.0);
  tap(aC, aW, vec2(0.0, -1.0) - pp, dir, len2, lob, clp, b); tap(aC, aW, vec2(1.0, -1.0) - pp, dir, len2, lob, clp, c);
  tap(aC, aW, vec2(-1.0, 1.0) - pp, dir, len2, lob, clp, i); tap(aC, aW, vec2(0.0, 1.0) - pp, dir, len2, lob, clp, j);
  tap(aC, aW, -pp, dir, len2, lob, clp, f); tap(aC, aW, vec2(-1.0, 0.0) - pp, dir, len2, lob, clp, e);
  tap(aC, aW, vec2(1.0, 1.0) - pp, dir, len2, lob, clp, m); tap(aC, aW, vec2(2.0, 1.0) - pp, dir, len2, lob, clp, l);
  tap(aC, aW, vec2(2.0, 0.0) - pp, dir, len2, lob, clp, h); tap(aC, aW, vec2(1.0, 0.0) - pp, dir, len2, lob, clp, g);
  tap(aC, aW, vec2(1.0, 2.0) - pp, dir, len2, lob, clp, q); tap(aC, aW, vec2(0.0, 2.0) - pp, dir, len2, lob, clp, n);
  o = vec4(clamp(aC / aW, min(min(f, g), min(j, m)), max(max(f, g), max(j, m))), 1.0);
}`,

  // To a smaller size: Catmull and Rom's curve over as many pixels as one of ours covers, within what lies there.
  // k: pixels of the picture for one of ours.
  reduce: `${HEAD}${PARTS}
float curve(float x) { x = abs(x); return x < 1.0 ? 1.0 + x * x * (1.5 * x - 2.5) : x < 2.0 ? 2.0 + x * (-4.0 + x * (2.5 - 0.5 * x)) : 0.0; }
void main() {
  last = textureSize(s0, 0) - 1;
  vec2 st = max(k.xy, 1.0), c = gl_FragCoord.xy * k.xy - 0.5;
  ivec2 a = ivec2(ceil(c - 2.0 * st)), b = ivec2(floor(c + 2.0 * st));
  vec3 sum = vec3(0.0), lo = vec3(9.0), hi = vec3(-9.0);
  float w = 0.0;
  for (int y = a.y; y <= b.y; y++) {
    float wy = curve((float(y) - c.y) / st.y);
    for (int x = a.x; x <= b.x; x++) {
      float g = wy * curve((float(x) - c.x) / st.x);
      vec3 q = P(x, y);
      sum += g * q; w += g;
      if (abs(float(x) - c.x) <= st.x && abs(float(y) - c.y) <= st.y) { lo = min(lo, q); hi = max(hi, q); }
    }
  }
  o = vec4(clamp(sum / w, lo, hi), 1.0);
}`,

  // The last, onto the canvas, whose lines run from the bottom up: sharper by as much as the enlarging has softened (the
  // strength is FSR 1's RCAS'), but never past the darkest and the brightest right around, so that no edge gets a halo; then
  // to the screen's eight bits. A colour the screen has stays that very one (white is white); one between two is spread over
  // both, so that a gradient has no steps again.
  // k: how sharp, how far past, where the picture's left and top edges are.
  finish: `${HEAD}${PARTS}
void main() {
  last = textureSize(s0, 0) - 1;
  int x = int(gl_FragCoord.x - k.z), y = int(k.w - gl_FragCoord.y);
  vec3 e = P(x, y);
  if (k.x > 0.0) {
    vec3 b = P(x, y - 1), d = P(x - 1, y), f = P(x + 1, y), h = P(x, y + 1);
    vec3 lo = min(min(b, d), min(f, h)), hi = max(max(b, d), max(f, h));
    vec3 l = max(-min(lo, e) / (4.0 * hi + 1e-4), (1.0 - max(hi, e)) / (4.0 * lo - 4.0001));
    float lobe = max(-0.1875, min(max(l.r, max(l.g, l.b)), 0.0)) * k.x;
    vec3 a = P(x - 1, y - 1), c = P(x + 1, y - 1), g = P(x - 1, y + 1), i = P(x + 1, y + 1);
    lo = min(min(lo, e), min(min(a, c), min(g, i))); hi = max(max(hi, e), max(max(a, c), max(g, i)));
    e = clamp((lobe * (b + d + f + h) + e) / (4.0 * lobe + 1.0), lo - k.y * (hi - lo), hi + k.y * (hi - lo));
  }
  vec3 v = clamp(e, 0.0, 1.0) * 255.0, n = floor(v);
  o = vec4((n + step(vec3(noise(gl_FragCoord.xy) + 1e-4), clamp((v - n - 0.12) / 0.76, 0.0, 1.0))) / 255.0, 1.0);
}`,
};

// ---- The networks: three-by-three sums with numbers that their author had a computer learn from drawn pictures. mend takes an
// encoder's smear off lines; twice and, with a quarter of the work, quick say what a picture of twice the size has more.
// Their numbers in the order of the author's files (sixteen for each place read, its plus part and then its minus part, then
// four to add), as 16-bit floats in base64.
const networks = {
  mend: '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',
  twice: 'oaHvLKKpvit0L3uvrCwLrQ4iCivGrcApAAAAAAAAAADOMbmwlialsQYxry7msTY4FSo6rjwuvbQAAAAAAAAAAHGjEi7pKQspJi7Bq2cpO7WHKqgrlymqMQAAAAAAAAAAdyk4rcUuuqiaqgYr4i0iGYChSBFtLnUlAAAAAAAAAAAkuGi2jTW/OE+7armgOF82O7FZtNQv6TYAAAAAAAAAAAgwAqxYt6S2VDUtshG5Prndqe8pMLTXtAAAAAAAAAAANhoyImUhOKUeLkEuVy3cJvok5qsliSGoAAAAAAAAAABSJCw4YK8MJ8qt6DgKsRkyKiWbNUGtkqoAAAAAAAAAAKAddaHrLDKtCalPMX8uQ6x5KAytwCypFgAAAAAAAAAAaCOJmi8f95t2rZSwlqSxmk2uMSbZLoQwUav5rrksqC4RLR8o37E5rmqo4K4NqoitbLWtqLy3WyhasC6tdy18orKgr6+Ssh2o+zE+LDompS0irRMuKjR/rpkx+DS7MCiu06xusHCrVy5bqd4wHx0qNS2xq681qTGupS+6MYiyFTLcNXIsNLidrxu16rtLPEm2WjWLsSm5kLSlsAA0TK4AKw01QKXXptgzmrN2rVWxMLMJL04wWKobpmCiIjZfK+UwbCpKstgfOKioMK2klS4hsoCkDqsSLCAmxpearjUobbLFNeEut7KsJKud7zXasYExuCf1pQEeEajHKF+0nTU7tUqnPjUescgv9i5EMrsrBi4Rqs0m4yX/Lnyh36XxqaIzGKgDKtAtC68qMDAv4id3qosvMC3WrAGxzyPVI/Us+Sq+KckvLqpaqCMw1jCDLDMvoTbVMlq4+iwyMHgyJjQXsxYmqqM4sucxKLNYsmesJKyBMf4c6a0QMhsszq09LlcwhqtFovaqrrHyMe6tQa2Rslovei2VE46q7rHlsDGw1ChdpSQy9bBFqhq22TZTMm00k624LCasyTiPM1Or8bXDs3IwHTRSuC4tWC7MpXanBqEYrgextSrmMj4yfa3FFoUw8KewL8goua40r8AvGyLcNescmiTgHBStZ7Dapc8w/yBusQshBy2TKAglW7RYKIevo6AfKsOhXzDGHdk03a+FM8WgG7ctMROsACaXoYOrAbOBoUWsuCsPrUgsQiyZMIWuzCVxrPisGS8ZKFWlSi3QmXWs16xzrMwbH61gMGgtCqkgMuKvQDROsfmxB6YEs96mVTHwsfU1jy+DsLEwHLMlMJ+2hKkgMMGxirNYreu23yTDsbKpGSLnpc4xDKojnb6wvbLmJX6wEqhQsKmkeCudM7Ys56uTKDidj6KEsW8xJCsgs5wuuDjMt/qwMSgtrn4siTBeLq6tqzhyply37DVSryK41rg4NkG1byqCstwxL7IArjqVbKc+tHUy2ygQqIws5K7stJQyDrIyLQem4qyFL3usm6R6LMiwirBTMQ6vsS20sz41wqyBsx0pk6zDpdqpp6ubs9SnCTTTLoE1pTDzqD22pa8pMC+w3h17IhSsKi5RqgEreypwrk0wUjJormGng7AQreUt8SEwqUagdCwypwQzHa89M2msNK/DrKmtYDBrrDQtHyRtKjQufCvSN0MphbU3LnGwraR1NICsujT0NYotVy7ErqexwbBEr1s5PS8LNOGpOqzULWQs0aynsegydSzaLS8tX6ywlIOvCDSGriKweCtBMgKxmjTuGgOtxCoCqDoo5LFPLJkzBrBNM2Sv37dAs4QxGrg8rhI6bLX0uIYwbjRqqvc01rXNtyw1VDd2N9MwIbTvMH6xkDDGrFuuDZdpMLms9bC+roqUVTblGOcmF6weG6YwdZQtqIEd2qRUKNafXyjkKS4v6if0LIAxKSmIMc+vJK51prsxQrRGqN+nryD4onKw2CxqrxkzMTIIMYqusKs9NDepOaRNFvMu3CamKZqt5KkzKoQwHS21LugsMi1Nq30wxrH8Mmqu06XIsASxazeqrJ8nw608LzcriSLPpSwk0ys7JmeuY7B0ragzPKZOsWwtIaozLhOweCxZL4Mjzqz8KfAqFSKfqGSsYbAEsU0rUKgqMEYoTK7tpvyxrDJfsMQQK63BNeWszpp1MNythTAfMdAxEq73Gb4qJihQLbksIKzdtV83GzIRNQGfpLi0LX2wgLVZMaoxLbM3tl6zIjQJM1ouTaMeplwyOSkeLScxeK8wMyerMzImpAS0ATFxL7C0TSbNNbuwGKVIn3MhG67MMt0gNC16sPcm7CgqozOxNyi+Is2xUrDPq8AssbJGqpgtEahVsmQzXDjUMr2hmLO6tDOUlqxMqBczlq1EL18w1isvsHor7ChmNJCify3iqL+xUDI2qdmx+yl9KKwvELDMMcWqQy+bqdEc6h5xrAWh16yfKosx1a4bKN23ujIHN5ErWC1JsfEw4q7SJUW01TWTJGkopSPxKokw15izraEvbKi+K1usoDCDKGMuKbKsMLmvq6mTs04hp7RirA6tZSxyq8evZS0nMrUn5bYytrKl7rCAN1m1W7mytto0wjO1rvixAiwNt8EzaTaEOjwvELsDpgutPqZcqXOxbzPBobgvpTLYtSUuEbB5LMYyQCnEtXsf9i7uG1Cwnqj+quYlByqStI8skCGOMkWg/LZBqV41r6tLMq0WHbQrrh+f9y4WLwMs4K6OMSU5YLY1tDwqdjbhNhAytTMgrBavGDBNsEinBzCmJAazOCVMs+2uf7HPL6AyiKrGq0OmfCunsKcsPDB3swkofCsYrM8tVpzpL5qpzxTtKjetICk1qLyo4LCGtcS13SwQpjm2ijUDNfOyvbbdMt8wDTRBN1y13iRKte2tyjCdMCeyMqg3NMgqPqyHrfQoSjDwgkYqErCcMTibJKo+t86sbhXTrMAzk62jsHixY64EH7WtWTRzsRk11jcQtze5TZw9Mig48aYpKKazo7DPNWqztbLrOPAvyLPmMvswbi/QsMS4gzC1pvU16rfesDa2BLS+tBeuECUAMIwsAbRFs4mt3C+lIcqvUbBHJP2wUKvKLxIlcyw5qJs0aDWhsDytB7hUrGKsi6V9tdMwPaxorRs15CPHMDuv2jMWNGIu9qyPsx6toSiUJzO3NaOWshgsCzAGJ6Ew6CHwqOqlDqk6oqGcV6d/KcUu9iqgrA8vuC3YLX4kPy4HK2KuZCsOMEI1LrHFLKkzj61nqHurYixXsCky1LgHMAY3ni7TK54tSK1RsUo0DiV7sVqw4TSfLUcvwSJTtK8157A0qB4vP6+Jsf4pHTCHMTuqpCqmoBMzqSL8oO0wtjKKMJW33DT0MS4yvrTdr7C5QjRttSUyDyOZsRQt6bWUHUi1xTAupwABbyUhMbgwTrPLr/coJjVhqVg0vDE/KZA0xyxMKzevxiepMDQrB6RLrEQkSi7cpuYlCi6GpsKqUDJvJVwy16PzLoqo4hprKwejgy5WNaEwwTTks56vFLIzLz+bLKv5sH8hUCs3pWQtOqfFLkkrEi3ErSwxiZzCrTAmW6lEFpapCa4FrL8rNafbsiww0DYgroW1zTSwrFankxpqqkWqKirTGeupzKzKJMsyW7BmOnesHja8Myc0t5OPsWguLSZTJ9QwEKwcrcMtyx8gm/giV7AzLgQsTzCZsAe0nJbAn0Sw0qseHv+oS7Litho18jdVLx4yYDSILJqvIrTsNbgwhCzKsOIrDTg1sUk3f6ycOX6wnTm1N2y1obBnMIG8ozcjNn+pfLiiMRYxUjCuNDSoHy8bs6KqwiK6tlK2qTkvNhuy27Dgrgep5THBqQ8t4bJYLjyuTrSFmdasKbO1MSWqWKxTrK+uUaretDmrNqzSsnEuWbPiqRMwA7QQrnW2yismueOyWbkQLIQvjKlpNUasbbOFrseuhisOKpOvcy6xqNU0vYyYrvCuYinBNL6suacyohisoK2jKikwVy/PMAAgbyOGJoYhrbQnKeyw1iwpq9Cpvi8HMbYx+ymoMIItX6rWKzWxb7BrLDU0WbC1tWyw9qRDsvOtvS09LmsyZCY2Lb8cGTDUoEMufiH4KRmv5rJXCdIvzTAZI+0zcDD1I6SwBbHuq2aw3SRvOH8vSKdet4qu0bipN3mzwyhNM0Wt1LW2oc03xDSlrPKlbzPatAwpaqycM78slbFYNYgf56+WsRYvpq9Os2Cm46fKL0Gw3innsD+sjTNbKoIw6Cigp2ArQ6o8po0sIrHPNIexYDAHMtEwRDUfsDg0jqqGNQc0OjJmLSStYTaLrD20C6v8rY2vOykdraQrAS5WNwQ0RjIPJXqnSKlvsKIpJKkyIwIrSqNwmvewATCRtMk1CjF6sWowNayXsbAwYCjopIczhLIpJSgwKy9PrgA4byj5M3ItsLK6s+qwZirCqDaqbzKVr44t66B1KFCdgCiSJWWqR6k1GAckzqzDJCGm4Sz7KD2ZkyhcLCc4ZrZAsfWvJrSHNBsxh7M+NNW0V6+AKie4DjdUtB4zxTAmNnU3IzglszuvyLVILMY0FTC4s7k0OLcetj80WqurqriimLAnqegsTKIAsgOp5Ci+nhe0HrT4rwmew5cOJTCwVC8Jo/WmnrCNLBEmkC0JKMgiQCnTKVo0Z7LrrHUvDjjvtIEr7p5dq2YqEJ/3smgxx7LWq5Eosi2HqvYl6Cx1KCWoe5jvp3asLCnLr6suUC5DJbWlli6OpdQs8S9+rQGtQS9wqBGvFSonrhEp2bAUq2QoxKVuqki0ATM8ssiwVLbGMQ6gWDKdM64gly/UMVsw5a0qrTul8qyTquCsuJrYqQOpDLavrdwqiazLId4uxyIJIU8t2C+QEAWhfbQaMYquJKxStMsyj7AXNCauNzSvMoizbzUGsO02W7U0MTM0g7UmM28w4bZPuBCvIjhCugiuszodN5Qw+C6jPOe566+HM78e8bBIM8MqhS4QrXGxRrBZI7CxkbaOLnWttTBFKskqXazLMBytdTYWtWWy5CAstfI0Eam1pjexfS0VuXu4iLHTMUKyPSuANf6sFTJ3sHknRbJurJKxFi0npBg0WC2QtOgugByJLD0qb6YQnTyoN6h2KWky8C0Bn6qiLSXAFTYVbCTvnjktVSbmJ+imbqVspqSn9KGGotIl55myn20k9KXrIFanLaMgp76iBxrtJnmk2SXPqPmaoaPXogghCKSpn4+Y2qwXqTqs/qkJL6Apriz+KWqshqC1qcGiVZjEqe4mQafyMKcr+C1epwEm7bBMsDivqCwxmHIo85R8q6unyCojLsmsPqRKKXAk8SCfLKSYjy0aBscdSpzsJaKqnaa3qMGfgCD0KJSo2hocrG2oRaxlrFms167+KWuiGR/4n/wuazAMqHYqyK0oLFcvuzExoLAqnCruKzEsyy+JqqikH6iEqPgi8JhkrLesCKVJrCChWKz4q5etq6n/rboqWzA6K5wtZilwqpAriqgaJ2kcghSsrD6ppCkGoWEsO6zEKPeslKkOp0wjEqVwq0ikO6V+HRShASPOIVQenqgqpcqhBSvIklgnL6KjLzaqcCwbHQ0jgyi6rH8ND57EqZYtQx2ssSQro7LLMwm1czHbpTikkatuojmsEyg2MdKvF7UPIOk2FaQ8MbswnLMHscmtwxxZKJWq+yn+HsSvDjARMfOxN7KMMaWk9qOvKeQpYS3SKjyg0amZLDmwRzRHtIqsdylqMB+uTyQ0IXcljCI=',
  quick: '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',
};
function numbers(name) {
  const bytes = Uint8Array.from(atob(networks[name]), c => c.charCodeAt(0)), view = new DataView(bytes.buffer);
  let at = 0;
  return count => Array.from({ length: count }, () => {
    const h = view.getUint16(at, true), e = (h >> 10) & 31, f = (h & 1023) / 1024;
    at += 2;
    return ((h >> 15) ? -1 : 1) * (e ? (1 + f) * 2 ** (e - 15) : f * 2 ** -14);
  });
}
// A number as the shading language takes it.
const num = x => { const s = x.toPrecision(5); return /[.e]/.test(s) ? s : `${s}.0`; };
const vec = (type, list) => `${type}(${list.map(num).join(',')})`;
// A network as its passes' programs: the picture's three colours in, then layer after layer, the last from all before it
// (mend and twice) or from the one before it (quick).
function layers(name) {
  const take = numbers(name), list = [];
  const around = first => {
    const plus = Array.from({ length: 9 }, () => take(16)), minus = first ? null : Array.from({ length: 9 }, () => take(16)), add = take(4);
    let code = '';
    for (let n = 0; n < 9; n++) {
      code += `v = texelFetch(s0, clamp(p + ivec2(${Math.floor(n / 3) - 1}, ${n % 3 - 1}), ivec2(0), last), 0);\n`;
      code += first ? `r += ${vec('mat4', plus[n])} * v;\n` : `r += ${vec('mat4', plus[n])} * max(v, 0.0) + ${vec('mat4', minus[n])} * max(-v, 0.0);\n`;
    }
    return `${HEAD}uniform sampler2D s0;
void main() { ivec2 p = ivec2(gl_FragCoord.xy), last = textureSize(s0, 0) - 1; vec4 v, r = ${vec('vec4', add)};\n${code}o = r; }`;
  };
  const deep = name === 'quick' ? 4 : 7;
  for (let n = 0; n < deep; n++) list.push(around(n === 0));
  if (deep === 7) {
    let code = '';
    for (let n = 0; n < 7; n++) code += `v = texelFetch(s${n}, p, 0); r += ${vec('mat4', take(16))} * max(v, 0.0) + ${vec('mat4', take(16))} * max(-v, 0.0);\n`;
    // mend's own last step is the picture it changes: k.x of the change on top of it (s7).
    list.push(`${HEAD}${[0, 1, 2, 3, 4, 5, 6, 7].map(n => `uniform sampler2D s${n};`).join(' ')}
void main() { ivec2 p = ivec2(gl_FragCoord.xy); vec4 v, r = vec4(0.0);\n${code}r += ${vec('vec4', take(4))};
${name === 'mend' ? 'o = vec4(texelFetch(s7, p, 0).rgb + k.x * r.rgb, 1.0);' : 'o = r;'} }`);
  }
  return list;
}

// ---- How much is done. The most first; a graphics card too slow for one goes on to the next, and after the last there is
// the video as the browser shows it.
const FULL = 3, QUICK = 2, LIGHT = 1, NONE = 0;

// The passes that bring a picture of w by h to W by H: [program, pictures read, picture written (none: the canvas), its size, k].
function plan(level, sharp, w, h, W, H, left, top) {
  // The more a picture is enlarged, the more is seen of what it has lost, and the more is mended. Shown at its own size, a good
  // stream is hardly touched.
  const grow = Math.min(1, Math.max(0, (W / w - 1) / 0.3)), list = [], nets = level > LIGHT && W > 1.2 * w;
  let from = 'video', cw = w, ch = h;
  // Much smaller than it is (a page's player beside its list), what the encoder left goes by itself: only made smaller, as a
  // picture is and not as a browser does it, which leaves out pixels and makes thin lines flicker.
  if (W > 0.75 * w) {
    list.push(['steps', ['video'], 'even', w, h, [1.4 + 1.6 * grow, 14, 8 + 8 * grow]]);
    list.push(['edges', ['even'], 'clean', w, h, nets ? [0.7, 1, 0.7] : [0.2 + 0.7 * grow, 1, 0.15 + 0.75 * grow]]);
    from = 'clean';
  }
  if (nets) {
    list.push(['bounds', ['clean'], 'bounds', w, h, []]);
    const run = (name, deep, end) => {
      for (let n = 0; n < deep; n++) list.push([`${name}${n}`, [n ? `n${n - 1}` : from], `n${n}`, w, h, []]);
      if (deep === 7) list.push([`${name}7`, ['n0', 'n1', 'n2', 'n3', 'n4', 'n5', 'n6', ...(name === 'mend' ? [from] : [])], end, w, h, [sharp ? 0.8 : 0.5]]);
    };
    if (level === FULL) { run('mend', 7, 'mended'); from = 'mended'; }
    run(level === FULL ? 'twice' : 'quick', level === FULL ? 7 : 4, 'sums');
    list.push(['larger', [level === FULL ? 'sums' : 'n3', from, 'clean', 'bounds'], 'large', 2 * w, 2 * h, [0.02]]);
    from = 'large'; cw = 2 * w; ch = 2 * h;
  }
  if (W !== cw || H !== ch) {
    list.push([W >= cw ? 'enlarge' : 'reduce', [from], 'fit', W, H, [cw / W, ch / H]]);
    from = 'fit';
  }
  const sharpness = nets ? (sharp ? 0.6 : 0.2) : (sharp ? 0.5 + 0.4 * grow : 0.7 * grow);
  list.push(['finish', [from], '', W, H, [sharpness, 0.01, left, top + H]]);
  return list;
}

// ---- The one thing this file gives: the video's pictures on the canvas, from now on. Null where it cannot be: no WebGL 2, or one
// that is drawn by the processor, or a browser that does not say when a video has its next picture.
function livePicture(video, canvas) {
  if (!('requestVideoFrameCallback' in video)) return null;
  const gl = canvas.getContext('webgl2', ASKED);
  if (!gl) return null;

  let parallel, timer, half, largest;  // what the browser has beyond WebGL 2 itself, and the widest picture it takes
  let made, pictures, ours;          // the programs by name, the pictures by name, and whether the context is ready
  let mode = 'off', level = FULL;    // what the viewer chose, and how much of it this device does
  let waiting = 0, polling = 0;      // the next picture asked for, and the programs being waited for
  let box = [0, 0], scale = 0;       // the video's box in the screen's own pixels, and how many of them one of the page's has
  let dead = false, lost = 0;        // no graphics card for it here; how often the browser took it away
  let trying = null;                 // a level's first pictures, while the canvas is still out of sight
  const proven = new Set();          // the levels this device has done in time
  let second = null, presented = 0;  // this second: pictures drawn, our time of the graphics card's and of the page's
  let tally = null, worse = 0;       // the stream's pictures and those the viewer got, over some seconds; how often too few
  let aside = 0, asides = 0;         // the video alone for some seconds, to see what it loses by itself, and how often
  let calm = true;                   // nothing has happened to it meanwhile
  let plain = 0, plainAt = -Infinity;  // what it lost then, of one, and when that was
  const bound = [];                  // what is on the context's places for pictures, so that nothing is said to it twice
  const clocks = [];                 // the graphics card's clock, read a few pictures later
  const fences = [];                 // the pictures it has not finished yet
  let drawnLevel = NONE;             // whose pictures are kept
  const whole = new Set();           // the levels whose programs are all asked for
  let at = 0, every = 1000 / 60;     // the last picture's place in the video, and the time one has
  const state = { level: 'off', size: [0, 0], cost: 0, drawn: 0, missed: 0 };

  // ---- the context's things, made at the start and again if the browser takes them away
  function start() {
    parallel = gl.getExtension('KHR_parallel_shader_compile');
    timer = gl.getExtension('EXT_disjoint_timer_query_webgl2');
    half = gl.getExtension('EXT_color_buffer_float') || gl.getExtension('EXT_color_buffer_half_float');
    largest = gl.getParameter(gl.MAX_TEXTURE_SIZE);
    made = new Map(); pictures = new Map(); clocks.length = fences.length = 0; trying = null; proven.clear(); whole.clear(); drawnLevel = NONE; bound.length = 0;
    gl.bindVertexArray(gl.createVertexArray());
    ours = true;
    // What a pass hands on is finer than eight bits and may be below zero.
    if (!half) dead = true;
  }
  // The programs a plan needs, asked for all at once and not waited for: the browser makes them on threads of its own.
  const sources = {};
  function source(name) {
    if (programs[name]) return programs[name];
    const [, net, n] = /^([a-z]+)(\d)$/.exec(name);
    sources[net] = sources[net] || layers(net);
    return sources[net][n];
  }
  function ask(names) {
    for (const name of names) {
      if (made.has(name)) continue;
      const program = gl.createProgram();
      for (const [type, text] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, source(name)]]) {
        const s = gl.createShader(type);
        gl.shaderSource(s, text);
        gl.compileShader(s);
        gl.attachShader(program, s);
        gl.deleteShader(s);
      }
      gl.linkProgram(program);
      made.set(name, { program, ready: false, k: null, last: [] });
    }
  }
  // Whether they are all there. To be looked over and used the first time takes each a moment of the page's: a few milliseconds
  // of it at a call, and where the browser does not say without waiting whether one is there, one at a call.
  function ready(names) {
    const since = performance.now();
    for (const name of names) {
      const p = made.get(name);
      if (p.ready) continue;
      if (parallel && !gl.getProgramParameter(p.program, parallel.COMPLETION_STATUS_KHR)) return false;
      if (!gl.getProgramParameter(p.program, gl.LINK_STATUS)) { p.bad = !gl.isContextLost(); return false; }
      gl.useProgram(p.program);
      for (let n = 0; n < 8; n++) { const at = gl.getUniformLocation(p.program, `s${n}`); if (at) gl.uniform1i(at, n); }
      p.k = gl.getUniformLocation(p.program, 'k');
      p.ready = true;
      if (!parallel || performance.now() - since > 3) return false;
    }
    return true;
  }
  function picture(name, w, h, format) {
    let t = pictures.get(name);
    if (t && t.w === w && t.h === h) return t;
    if (t) drop(t);
    t = { texture: gl.createTexture(), w, h, frame: null };
    pictures.set(name, t);
    bind(0, t);
    if (format) gl.texStorage2D(gl.TEXTURE_2D, 1, format, w, h);
    for (const [what, how] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, what, how);
    // One that is drawn has a target of its own, made once: to change what a target draws has the browser look it all over again.
    if (format) {
      t.frame = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, t.frame);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t.texture, 0);
    }
    return t;
  }
  function drop(t) {
    bound.forEach((x, n) => { if (x === t) bound[n] = null; });
    if (t.frame) gl.deleteFramebuffer(t.frame);
    gl.deleteTexture(t.texture);
  }
  // A picture onto a place, where it is not there already.
  function bind(place, t) {
    if (bound[place] === t) return;
    bound[place] = t;
    gl.activeTexture(gl.TEXTURE0 + place);
    gl.bindTexture(gl.TEXTURE_2D, t.texture);
  }

  // ---- when it draws
  // A hidden page, a video in a window of its own or in an iPhone's own full screen, or one as small as a stamp: the browser's
  // own picture is the right one, and nothing is done.
  function wanted() {
    return mode !== 'off' && level > NONE && !aside && !dead && ours && !document.hidden && !video.hidden && document.pictureInPictureElement !== video
      && !video.webkitDisplayingFullscreen && box[0] > 0 && video.videoWidth > 0 && box[0] * 5 > video.videoWidth;
  }
  function hide() {
    canvas.hidden = true;
    state.level = 'off';
    second = null; presented = 0; tally = null; worse = 0;
  }
  // Ask for the video's next picture, once.
  function next() {
    if (!waiting && wanted()) waiting = video.requestVideoFrameCallback(shown);
  }
  function shown(now, about) {
    waiting = 0;
    // (A screen of another scale, where the browser has not said so.)
    if (devicePixelRatio !== scale) sized([]);
    next();
    if (!wanted()) { hide(); return; }
    // The browser counts the pictures it put on the screen: more than one since the last time, and we were late for some.
    const gap = presented ? Math.max(0, about.presentedFrames - presented - 1) : 0;
    // The time from one picture to the next, at the speed it plays (a picture the stream left out makes it no longer).
    if (presented && !gap && about.mediaTime > at) every = Math.min(50, Math.max(7, 0.8 * every + 0.2 * (about.mediaTime - at) * 1000 / (video.playbackRate || 1)));
    presented = about.presentedFrames; at = about.mediaTime;
    draw(gap, true);
  }
  // The picture on the screen again, from the video as it stands: at another size, in another mode, after a pause. Without a
  // picture yet, or with one on the way, that one will do it.
  function again() {
    if (!wanted()) { hide(); return; }
    next();
    if (video.readyState >= 2 && !video.seeking) draw(0, false);
  }

  function draw(gap, fresh) {
    const w = video.videoWidth, h = video.videoHeight;
    // The picture's place in the box, in the screen's own pixels: all of it, but for a full screen of another shape, with
    // black beside or above, as the browser does. At most as many pixels as a 4K screen has; a larger one enlarges the canvas.
    const most = Math.min(1, Math.sqrt(8847360 / (box[0] * box[1])), largest / Math.max(box[0], box[1]));
    const bw = Math.round(box[0] * most), bh = Math.round(box[1] * most), same = Math.abs(bw * h / (bh * w) - 1) < 0.006;
    const W = same ? bw : Math.min(bw, Math.round(bh * w / h)), H = same ? bh : Math.min(bh, Math.round(bw * h / w));
    const left = (bw - W) >> 1, top = (bh - H) >> 1;
    let steps, use = level;
    for (; ; use++) {
      steps = plan(use, mode === 'sharp', w, h, W, H, left, top);
      const names = steps.map(s => s[0]);
      ask(names);
      if (ready(names)) break;
      // One that this browser cannot make: the next level may do without it.
      if (names.some(n => made.get(n).bad)) { if (use === LIGHT) { dead = true; hide(); } else if (use === level) lighter(); return; }
      // Until its programs are there: the level before it goes on where one is on the screen, else the video is seen as it
      // is. This looks again soon, also when it is paused.
      if (canvas.hidden || use >= drawnLevel) { hide(); soon(12); return; }
    }
    // What this level needs at any other size is made ready now, behind it: going to the full screen waits for nothing.
    if (!whole.has(use)) {
      whole.add(use);
      for (const z of [0.5, 1, 2, 3]) ask(plan(use, false, w, h, Math.round(w * z), Math.round(h * z), 0, 0).map(s => s[0]));
    }
    // Never a heap of unfinished work: rather one picture fewer.
    if (behind()) { judge(0, 1, true); if (video.paused) soon(30); return; }
    // The pictures of another level, or of a stream of another size, go at once, so that two sets are never there together.
    const kept = pictures.get('video');
    if (use !== drawnLevel || (kept && (kept.w !== w || kept.h !== h))) forget();
    drawnLevel = use;
    if (level === use && !proven.has(level) && !trying) trying = { since: performance.now(), n: 0, card: Infinity, page: Infinity };
    if (canvas.width !== bw || canvas.height !== bh) { canvas.width = bw; canvas.height = bh; }
    const began = performance.now();
    let clock = null;
    if (timer && clocks.length < 8) { clock = gl.createQuery(); gl.beginQuery(timer.TIME_ELAPSED_EXT, clock); }
    // The video's picture, its colours made by the browser as it makes them for the screen.
    const t = picture('video', w, h, 0);
    bound[0] = null; bind(0, t);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, video);
    for (const [name, reads, writes, sw, sh, k] of steps) {
      const p = made.get(name);
      gl.useProgram(p.program);
      if (p.last.length !== k.length || k.some((x, n) => x !== p.last[n])) { gl.uniform4f(p.k, k[0] || 0, k[1] || 0, k[2] || 0, k[3] || 0); p.last = k; }
      if (writes) {
        const to = picture(writes, sw, sh, gl.RGBA16F);
        gl.bindFramebuffer(gl.FRAMEBUFFER, to.frame);
        // What was there before is not read: cleared, a phone's graphics card need not fetch it. (To give it up unread, by
        // invalidateFramebuffer, left the first picture of a new size black in some browsers.)
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.viewport(0, 0, sw, sh);
      } else {
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        if (W < bw || H < bh) { gl.viewport(0, 0, bw, bh); gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT); }
        gl.viewport(left, top, sw, sh);
      }
      // (What a program reads is put on its places every time, so that the picture it draws is on none of them.)
      reads.forEach((from, n) => bind(n, pictures.get(from)));
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }
    if (clock) { gl.endQuery(timer.TIME_ELAPSED_EXT); clocks.push([clock, trying ? trying.n : 9]); }
    fences.push(gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0));
    gl.flush();
    state.size = [W, H];
    // (A level on its first tries after one that is on the screen already is lighter than that one: it shows at once.)
    if (!trying || !canvas.hidden) {
      canvas.hidden = false;
      state.level = ['off', 'light', 'quick', 'full'][use];
      state.drawn++;
    }
    judge(performance.now() - began, gap, false);
    if (fresh && !trying && !canvas.hidden) weigh(performance.now());
  }
  // All of the graphics card's memory back.
  function forget() {
    for (const t of pictures.values()) drop(t);
    pictures.clear();
    drawnLevel = NONE;
  }
  // With nothing to draw any more, the canvas's own as well: on a 4K screen that is the size of the largest picture.
  function leave() {
    hide();
    forget();
    canvas.width = canvas.height = 1;
  }

  // ---- what it may take
  // The most of the time one picture has: under the half of it on the graphics card, so that the video and the page have
  // theirs, and a quarter of the page's, which nothing else on it moves in meanwhile.
  const allowed = () => Math.min(0.45 * every, 10) * livePicture.patience;
  const allowedPage = () => Math.min(0.25 * every, 5) * livePicture.patience;
  // How many pictures the graphics card still has to finish: at a screen's pace a few are on their way at any time.
  function behind() {
    while (fences.length && gl.getSyncParameter(fences[0], gl.SYNC_STATUS) === gl.SIGNALED) gl.deleteSync(fences.shift());
    return fences.length > 6;
  }
  // Look again in a while, once.
  function soon(ms) { if (!polling) polling = setTimeout(() => { polling = 0; again(); }, ms); }
  function lighter(to = level - 1) {
    proven.delete(level);
    level = to;
    trying = null; second = null; tally = null; worse = 0;
    if (level === NONE) leave(); else again();
  }
  // After each picture: what it took, by the graphics card's own clock where the browser lets it be read, else by whether it
  // keeps up; what it took of the page; and the pictures the browser showed without ours on them.
  function judge(ms, gap, late) {
    const now = performance.now(), got = [];
    while (clocks.length && gl.getQueryParameter(clocks[0][0], gl.QUERY_RESULT_AVAILABLE)) {
      const [q, n] = clocks.shift();
      // (The first two of a level are slow: the graphics card finishes the programs as they are first used.)
      if (!gl.getParameter(timer.GPU_DISJOINT_EXT) && n >= 2) got.push(gl.getQueryParameter(q, gl.QUERY_RESULT) / 1e6);
      gl.deleteQuery(q);
    }
    state.missed += gap;
    if (trying) {
      const t = trying;
      t.n++;
      t.card = Math.min(t.card, ...got);
      if (t.n > 2 && !late) t.page = Math.min(t.page, ms);
      // As soon as one was done in time the canvas shows, with the next picture; when none is for a second, a lighter level.
      if (t.n > 3 && !late && t.page <= allowedPage() && (timer ? t.card <= allowed() : fences.length < 4 * livePicture.patience)) {
        state.cost = Math.max(t.page, timer ? t.card : 0);
        proven.add(level);
        trying = null; second = null;
        if (canvas.hidden) soon(0);
      } else if (now - t.since > 1000 * livePicture.patience && (t.n > 8 || now - t.since > 3000 * livePicture.patience)) {
        // A clock that never told anything is none.
        if (timer && t.card === Infinity && t.page <= allowedPage()) { timer = null; clocks.length = 0; trying = null; soon(0); } else lighter();
      } else if (video.paused) soon(16);
      return;
    }
    if (!second || now - second.since > 4000) second = { since: now, n: 0, late: 0, page: 0, card: 0, cards: 0 };
    const s = second;
    s.n++; s.page += ms; s.late += late ? 1 : 0;
    for (const x of got) { s.card += x; s.cards++; }
    if (now - s.since < 1000 || s.n < 8) return;
    second = null;
    const card = s.cards ? s.card / s.cards : 0;
    state.cost = Math.max(card, s.page / s.n);
    // Too long, or behind: a second of it is enough.
    if (card > allowed() || s.page / s.n > allowedPage() || s.late > 0.1 * s.n * livePicture.patience) lighter();
  }
  // What a viewer gets of the stream's pictures, by the browser's own count of them over some seconds: ours may be quick enough
  // each, and a busy processor still lose some on the way to the screen. Too few twice in a row, or far too few once, and for as
  // long again the video is seen alone: a screen slower than the stream, or a computer busy with something else, loses as many
  // without us. Where it does better alone, it has the screen to itself from then on. (A lighter level is no help there: what
  // such a processor has no time for is the picture's way from the video to the graphics card, and that is the same for all.)
  function count() {
    const q = video.getVideoPlaybackQuality && video.getVideoPlaybackQuality();
    return q && q.totalVideoFrames ? [q.totalVideoFrames, q.droppedVideoFrames] : null;
  }
  function weigh(now) {
    if (!tally) { const q = count(); tally = q && { since: now, total: q[0], n: 0 }; return; }
    tally.n++;
    if (now - tally.since < livePicture.during) return;
    const q = count(), total = q ? q[0] - tally.total : 0, lost = 1 - tally.n / total, known = now - plainAt < 60000 * asides;
    tally = null;
    if (total < 40 || video.playbackRate > 1) return;
    const more = lost - (known ? plain : 0);
    worse = more < livePicture.losing ? 0 : worse + (more < 4 * livePicture.losing ? 1 : 2);
    if (worse < 2) return;
    worse = 0;
    if (known) { lighter(NONE); return; }
    asides++; calm = true;
    aside = setTimeout(() => {
      const z = count(), all = z ? z[0] - q[0] : 0;
      aside = 0;
      if (calm && all >= 40) {
        plain = (z[1] - q[1]) / all; plainAt = performance.now();
        if (lost > plain + 0.75 * livePicture.losing) { lighter(NONE); return; }
      }
      again();
    }, livePicture.during);
    hide();
  }

  // ---- what happens around it
  for (const type of ['loadeddata', 'playing', 'pause', 'seeked', 'resize', 'leavepictureinpicture', 'webkitendfullscreen']) video.addEventListener(type, () => { presented = 0; second = null; tally = null; calm = false; again(); });
  for (const type of ['enterpictureinpicture', 'webkitbeginfullscreen', 'emptied']) video.addEventListener(type, hide);
  video.addEventListener('emptied', forget);
  document.addEventListener('visibilitychange', () => { presented = 0; second = null; tally = null; calm = false; again(); });
  // The box in the screen's own pixels, as the browser tells them; where it does not (Safari), or has not heard yet that the
  // window is on a screen of another scale, from the page's, to the nearest pixel edges.
  const sized = list => {
    const d = list.length && list[list.length - 1].devicePixelContentBoxSize, r = video.getBoundingClientRect();
    scale = devicePixelRatio;
    box = [Math.round(r.right * scale) - Math.round(r.left * scale), Math.round(r.bottom * scale) - Math.round(r.top * scale)];
    if (d && Math.abs(d[0].inlineSize - box[0]) < 3 && Math.abs(d[0].blockSize - box[1]) < 3) box = [d[0].inlineSize, d[0].blockSize];
    again();
  };
  const watch = new ResizeObserver(sized);
  try { watch.observe(video, { box: 'device-pixel-content-box' }); } catch (_) { watch.observe(video); }
  const scaled = () => matchMedia(`(resolution: ${devicePixelRatio}dppx)`).addEventListener('change', () => { if (devicePixelRatio !== scale) sized([]); scaled(); }, { once: true });
  scaled();
  // The browser takes the graphics card away now and then (a driver's update, a laptop that changes cards): the video as it is
  // until it is given back. Again and again, and it is left alone.
  canvas.addEventListener('webglcontextlost', e => { e.preventDefault(); ours = false; lost++; hide(); });
  canvas.addEventListener('webglcontextrestored', () => { if (lost > 2) return; start(); again(); });

  start();
  return {
    state,
    get works() { return !dead; },
    // 'off', 'standard' or 'sharp'. Chosen anew, it may try all it can again.
    set(to) {
      if (to !== mode && to !== 'off' && mode !== 'off' && level > NONE) { mode = to; again(); return; }
      mode = to;
      level = livePicture.first();
      trying = null; tally = null; worse = 0; asides = 0; plainAt = -Infinity;
      clearTimeout(aside); aside = 0;
      // Off, the graphics card's memory is the page's no more.
      if (mode === 'off') leave(); else again();
    },
  };
}
// How many times more than its share of the time a picture may take: a check on a computer without a graphics card sets it
// otherwise.
livePicture.patience = 1;
// How many of the stream's pictures, of one, a viewer may lose to us, and over how long that is counted.
livePicture.losing = 0.04;
livePicture.during = 4000;
// Where it begins: a phone's or a tablet's graphics card has a battery to think of, and a screen that hides most of what the
// networks add.
livePicture.first = () => (matchMedia('(pointer: coarse)').matches && !matchMedia('(any-pointer: fine)').matches ? LIGHT : FULL);
// The same file as a worker (live.js starts it so, once, before it loads it into the page): a browser's first context of a visit
// takes a tenth of a second, in which a page that asked for it stands still. Here nothing stands still, and the page's own comes
// at once after it.
if (typeof document === 'undefined') {
  const gl = typeof OffscreenCanvas === 'undefined' ? null : new OffscreenCanvas(1, 1).getContext('webgl2', ASKED);
  if (gl) { gl.getExtension('KHR_parallel_shader_compile'); gl.getExtension('EXT_color_buffer_float'); gl.finish(); }
  postMessage(!!gl);
}
return livePicture;
})();
