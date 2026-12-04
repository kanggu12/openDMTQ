// The in-game picture panel's layout (overlay_win32.cpp draws it and reads the pointer and the keys against it), as
// sound_panel.h has the sound panel's: plain arithmetic, so that a check (settingstest.cpp) can lay it out over every shape
// and scale of the game's area and measure it.
//
// The bar's Picture button, left of the Sound button, opens it where the sound panel opens and in the same shape: the title
// with the game's line, a row for the HD textures with its two chips (Off, On) at the right, the colour's title with its
// Reset beside it, and the four sliders, each -100 to 100 with its middle, the game's own, marked.
#pragma once

#include "picture_colour.h"
#include "sound_panel.h"

namespace player::overlay {

// The panel's height at 720 lines: shorter than the sound panel's, whose scale it takes, so that the words of both are one
// size in any window.
constexpr float kPictureTall = kPanelTop + kTitleRow + kTitleLine + kAfterLine + kSliderRow + kGroupGap + kTitleRow + kTitleLine + kAfterLine + 4 * kSliderRow + kPanelFoot;

// The HD textures' two chips: as wide as each other, whichever word is longer, as high as the equaliser's presets.
constexpr float kSwitchChip = 52;
// Reset colour, the launcher's own words: a chip beside the colour's title, a little higher than its row (4 over it and under it, its line 4 further down).
constexpr float kResetWide = 100, kResetTall = kTitleRow + 8;

// The Picture button on the bar at 720 lines, as wide as the Sound button and as far from it as the buttons are apart.
constexpr float kPictureChipWide = kSoundChipWide;

// The panel's controls, down the panel as the keys go.
enum PictureControl { kHdOff, kHdOn, kColourReset, kBrightness, kContrast, kSaturation, kGamma, kPictureControls };
inline bool is_colour(int c) { return c >= kBrightness && c <= kGamma; }

struct PictureLayout {
    float scale = 1;
    Box panel, title, colour_title;
    float title_line = 0, colour_line = 0;
    Box hd_row, hd_label, hd_chip[2], reset;
    // Each colour's row, label, track and value, kBrightness first.
    Box row[4], label[4], track[4], value[4];
};

inline PictureLayout picture_layout(int area_w, int area_h, float overlay_scale, int bar_h) {
    PictureLayout l;
    const float k = sound_scale(area_w, area_h, overlay_scale, bar_h);
    l.scale = k;
    const float w = std::round(kPanelWide * k), h = std::ceil(kPictureTall * k), inset = std::round(kPanelInset * k);
    l.panel = Box{static_cast<float>(area_w) - inset - w, static_cast<float>(bar_h) + inset, w, h};
    const float left = l.panel.x + kPanelSide * k, inner = w - 2 * kPanelSide * k, right = left + inner;
    float y = l.panel.y + kPanelTop * k;
    l.title = Box{left, y, inner, kTitleRow * k};
    y += kTitleRow * k;
    l.title_line = y + kTitleLine * k;
    y += (kTitleLine + kAfterLine) * k;
    // The HD textures: the words at the left up to the chips, the chips in the middle of the row's height.
    const float chip = kSwitchChip * k, chips = 2 * chip + kChipsGap * k;
    l.hd_row = Box{left, y, inner, kSliderRow * k};
    l.hd_label = Box{left, y, inner - chips - kLabelGap * k, kSliderRow * k};
    for (int i = 0; i < 2; ++i) l.hd_chip[i] = Box{right - chips + static_cast<float>(i) * (chip + kChipsGap * k), y + (kSliderRow - kChipRow) / 2 * k, chip, kChipRow * k};
    y += (kSliderRow + kGroupGap) * k;
    l.reset = Box{right - kResetWide * k, y + (kTitleRow - kResetTall) / 2 * k, kResetWide * k, kResetTall * k};
    l.colour_title = Box{left, y, inner - (kResetWide + kLabelGap) * k, kTitleRow * k};
    y += kTitleRow * k;
    l.colour_line = y + kTitleLine * k;
    y += (kTitleLine + kAfterLine) * k;
    for (int i = 0; i < 4; ++i) {
        l.row[i] = Box{left, y, inner, kSliderRow * k};
        l.label[i] = Box{left, y, kLabelWide * k, kSliderRow * k};
        l.value[i] = Box{right - value_wide(k), y, value_wide(k), kSliderRow * k};
        const float tx = left + (kLabelWide + kLabelGap) * k;
        l.track[i] = Box{tx, y + (kSliderRow - kTrackTall) / 2 * k, l.value[i].x - kValueGap * k - tx, kTrackTall * k};
        y += kSliderRow * k;
    }
    return l;
}

// The control under a point of the game's area, or kNoControl, as the sound panel's.
inline int picture_control_at(const PictureLayout& l, float x, float y) {
    const float half = kThumb / 2 * l.scale;
    for (int i = 0; i < 4; ++i) {
        const Box& t = l.track[i];
        if (y >= l.row[i].y && y < l.row[i].bottom() && x >= t.x - half && x < t.right() + half) return kBrightness + i;
    }
    for (int i = 0; i < 2; ++i) {
        if (l.hd_chip[i].contains(x, y)) return kHdOff + i;
    }
    if (l.reset.contains(x, y)) return kColourReset;
    return kNoControl;
}

// The value a colour's slider takes at x across its track; within three of its middle it is the middle, the game's own, which
// a hand would otherwise seldom meet (the launcher's sliders hold there as well; the keys go through every value).
constexpr int kMiddleHold = 3;
inline int colour_at(const PictureLayout& l, int c, float x) {
    const int v = track_value(l.track[c - kBrightness], picture::kColourLeast, picture::kColourMost, x);
    return v >= -kMiddleHold && v <= kMiddleHold ? 0 : v;
}

// Which of the four a control is, and its place.
inline int& colour_part(picture::Colour& c, int control) {
    return control == kBrightness ? c.brightness : control == kContrast ? c.contrast : control == kSaturation ? c.saturation : c.gamma;
}
inline int colour_part(const picture::Colour& c, int control) { return colour_part(const_cast<picture::Colour&>(c), control); }

// ---- the keys, for both panels

// What a key does to a slider's value: a step, ten, or an end; the value as it was for any other.
enum class Nudge { kLess, kMore, kTenLess, kTenMore, kLeast, kMost };
inline int nudged(int value, int lo, int hi, Nudge n) {
    switch (n) {
    case Nudge::kLess: return std::max(lo, value - 1);
    case Nudge::kMore: return std::min(hi, value + 1);
    case Nudge::kTenLess: return std::max(lo, value - 10);
    case Nudge::kTenMore: return std::min(hi, value + 10);
    case Nudge::kLeast: return lo;
    default: return hi;
    }
}

}  // namespace player::overlay
