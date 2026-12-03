// The game's pictures made larger by the player (sharper_win32.cpp), for a window with more lines than they were drawn for.
#pragma once

#include <string>

namespace player {

// The game's pictures were drawn for 720 lines: a window with hardly more shows them as they are.
constexpr int kSharperLines = 800;

// Takes the game's pictures from now on (src/sharper.h) and, while it is on, gives larger ones back: made on the graphics
// card by picture_enlarger.h on a thread of their own, and kept in `folder` so that each is made once. Called once, before
// the game's first picture. `result`: the file it writes what came of it to, for the PC client ("": none).
void sharper_start(const std::string& folder, const std::string& result, bool on);

// On or off from now on (any thread, any time): off, the game's own pictures show within a few frames; on, the larger ones
// come back, those the game loaded meanwhile too.
void sharper_on(bool on);

// What came of them, for the player's words: none but the one that says why the game's own show although they are on.
enum class SharperSays { kNothing, kMemory, kSoftware, kCannot, kFilmSlow };
SharperSays sharper_says();

}  // namespace player
