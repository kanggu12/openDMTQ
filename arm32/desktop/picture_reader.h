// One of the game's own pictures read back from the graphics card, a strip at a swap (picture_reader.cpp): for the larger
// pictures switched on while the game runs, when the game uploaded its own long before and keeps no copy (sharper_win32.cpp).
// All on the game's thread, its context current.
#pragma once

#include <GLES3/gl3.h>

#include <cstdint>
#include <vector>

namespace player::reader {

// A picture of `w` by `h`: what stands between its first strip and its last.
void begin(int w, int h);
// The next step, from the game's picture `name`: a strip asked for, or the one before taken, once the graphics card has it.
// True when the whole is in `rgba`, its first row first; `failed` when this card cannot.
bool step(GLuint name, std::vector<std::uint8_t>& rgba, bool& failed);
// Given up, or done: what it made goes. The context went: it is gone already.
void end();
void lost();

}  // namespace player::reader
