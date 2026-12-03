// A song's film made finer (film.cpp): the game plays it from three small planes, brightness at 512x256 and the colours at
// half that, stretched over the whole of the game behind the notes.
#pragma once

#include <GLES3/gl3.h>

#include <filesystem>

namespace player {

// Before the game's first frame: the folder its programs are kept in, and how many lines the game draws now.
void film_start(const std::filesystem::path& folder, int (*lines)());

// Whether it is to be made finer, from now on (any thread): no longer, and the film's own frames show and everything made for
// it leaves the graphics card; again, and it is made ready anew.
void film_wanted(bool wanted);
// What became of it, for the player's words: being made ready, ready, the card has no time for it (never, or not in this
// film), or it cannot be done on it.
enum class FilmState { kNotWanted, kMaking, kReady, kSlow, kBusy, kCannot };
FilmState film_state();
// For a check: the most of the graphics card's time a film's frame may take, in place of film.cpp's own.
void film_most(double ms);

// What the bridge asks (src/sharper.h, FilmMaker), all on the game's thread with its context current.
// The three planes as the game just wrote them.
void film_planes(GLuint y, GLuint u, GLuint v, int w, int h);
// At each swap: a share of the work there is.
void film_swap();
// The finer three once a film's first frame is done, to be bound in the planes' place; false while there are none.
bool film_ready(GLuint out[3]);
// The film ended (its planes are gone).
void film_ended();
// Whether a film plays now, of any size and made finer or not (any thread).
bool film_plays();
// The game's context went with everything made here: made again in the next.
void film_lost();

}  // namespace player
