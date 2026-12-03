// The game's pictures made larger by the player (sharper_win32.cpp), for a window with more lines than they were drawn for.
#pragma once

#include <string>

namespace player {

// The game's pictures were drawn for 720 lines: a window with hardly more shows them as they are.
constexpr int kSharperLines = 800;

// Takes the game's pictures from now on (src/sharper.h) and gives larger ones back: made on the graphics card by
// picture_enlarger.h on a thread of their own, and kept in `folder` so that each is made once. Called once, before the
// game's first picture, when the PC's settings ask for them.
void sharper_start(const std::string& folder);

}  // namespace player
