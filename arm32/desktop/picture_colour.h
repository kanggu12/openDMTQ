// Brightness, contrast, saturation and gamma over the game's finished picture (post_pass.cpp draws them; the launcher's
// Screen page has their sliders, client/opendmtq_client/picture.py with the same arithmetic for its still): plain
// arithmetic apart from any graphics, so that a check (settingstest.cpp) can walk every colour through it.
//
// Each stands at 0, the game's own colours, and goes from -100 to 100. What they keep, whatever they are set to:
//   - black stays black and white stays white: every curve starts at 0 and ends at 1 and only bends between them, so that
//     a dark screen does not turn grey and a bright note does not lose its shading against the white (an offset does the
//     first, a plain gain the second);
//   - a colour keeps its hue: the curves work on the strongest of the three channels, and the other two follow it in the
//     same share;
//   - saturation stops at the first channel that reaches an end, so that a strong colour is not flattened.
//
// The order: brightness and saturation on the light itself (the encoded values turned to light by 2.2, as a display does),
// then contrast and gamma on the encoded values, where equal steps look equal.
#pragma once

#include <algorithm>
#include <cmath>

namespace player::picture {

// The four, each -100 to 100; all at 0 is the game's own picture and no pass runs.
struct Colour {
    int brightness = 0, contrast = 0, saturation = 0, gamma = 0;
    bool own() const { return !brightness && !contrast && !saturation && !gamma; }
    bool operator==(const Colour& o) const {
        return brightness == o.brightness && contrast == o.contrast && saturation == o.saturation && gamma == o.gamma;
    }
};
constexpr int kColourLeast = -100, kColourMost = 100;

// What the shader and the arithmetic below take: the light's gain near black (its share falls to 1 at white), the
// saturation's factor, the contrast's power around the middle, and the gamma's power.
struct ColourAmounts {
    float gain, saturation, contrast, power;
};
inline ColourAmounts amounts(const Colour& c) {
    // At the ends: a stop and a half more light or less, no colour or twice it, and a power of 1.8 or its inverse for the
    // other two: far enough for a dim or a pale display, and nothing past it that a game would be played at.
    constexpr float kStops = 1.5f, kPowerLog = 0.847997f;  // 2 to the second is 1.8
    return {std::exp2(kStops * static_cast<float>(c.brightness) / 100.0f), 1.0f + static_cast<float>(c.saturation) / 100.0f,
            std::exp2(kPowerLog * static_cast<float>(c.contrast) / 100.0f), std::exp2(-kPowerLog * static_cast<float>(c.gamma) / 100.0f)};
}

struct Rgb {
    float r, g, b;
};

// A colour through the four, 0 to 1 a channel: what the shader in post_pass.cpp does, line for line.
inline Rgb coloured(Rgb c, const ColourAmounts& a) {
    // The light of the encoded values.
    float l[3] = {std::pow(c.r, 2.2f), std::pow(c.g, 2.2f), std::pow(c.b, 2.2f)};
    // Brightness: the strongest channel m becomes gain * m / (1 + (gain - 1) * m), which is 0 at 0 and 1 at 1.
    const float m = std::max({l[0], l[1], l[2]});
    const float share = a.gain / (1.0f + (a.gain - 1.0f) * m);
    for (float& v : l) v *= share;
    // Saturation: away from the grey of the same light, as far as the factor says or the first channel's end.
    const float y = 0.2126f * l[0] + 0.7152f * l[1] + 0.0722f * l[2];
    const float hi = std::max({l[0], l[1], l[2]}), lo = std::min({l[0], l[1], l[2]});
    const float s = std::min(a.saturation, std::min((1.0f - y) / std::max(hi - y, 1e-5f), y / std::max(y - lo, 1e-5f)));
    for (float& v : l) v = std::max(0.0f, y + (v - y) * s);
    // Back to encoded values; contrast and gamma on the strongest channel, the others in its share.
    float e[3] = {std::pow(l[0], 1 / 2.2f), std::pow(l[1], 1 / 2.2f), std::pow(l[2], 1 / 2.2f)};
    const float top = std::clamp(std::max({e[0], e[1], e[2]}), 1e-4f, 1.0f);
    // Contrast: a power on either side of the middle, meeting there.
    float t = top < 0.5f ? 0.5f * std::pow(2.0f * top, a.contrast) : 1.0f - 0.5f * std::pow(2.0f - 2.0f * top, a.contrast);
    // Gamma: the curve of a display, lighter or darker in the middle.
    t = std::pow(t, a.power);
    for (float& v : e) v = std::clamp(v * t / top, 0.0f, 1.0f);
    return {e[0], e[1], e[2]};
}

}  // namespace player::picture
