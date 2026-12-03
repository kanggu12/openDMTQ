// The player's passes over the game's finished frame (post_pass.cpp): anti-aliasing and an upscaler, from the frame the
// runtime's bridge has the game draw offscreen (arm32/src/offscreen.h) to the window.
#pragma once

#include "picture_colour.h"

#include <EGL/egl.h>

namespace player {

// What the player asks of the game's frames, from the PC's settings (player.h): its upscaler (0 the plain stretch,
// 1 AMD FSR 1, 2 NVIDIA NIS), its anti-aliasing (the Settings::AntiAliasing order: 0 off, 1 CMAA 2, 2 SMAA) and its
// render scale in percent. Sets the bridge's offscreen switches (offscreen.h) and hands it the passes; nothing changes
// from a start without it when neither is asked for. Called once, before the game makes its window's surface.
void post_configure(int upscaler, int anti_aliasing, int render_scale);

// The picture's brightness, contrast, saturation and gamma from now on (picture_colour.h): from the PC's settings at the
// start, and from the settings file as it changes while the game runs. Any thread.
void post_colour(const picture::Colour& colour);
// The pass that gives the window's finished picture those colours, on the game's render thread just before the swap, its
// context current (frames.cpp: after the broadcast took the frame with the game's own colours, before the overlay's glass
// reads what stands behind it). Nothing but one load while all four stand at their middle.
void colour_frame(EGLDisplay display, EGLSurface surface);

}  // namespace player
