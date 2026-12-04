// A broadcast's picture made from the game's frame on the graphics card (live_picture.cpp): the frame brought to the stream's
// size and turned into NV12's two planes, each in a texture that reads back as the plane's rows.
#pragma once

#include "own_gl.h"

#include <GLES3/gl3.h>

#include <cstdint>

namespace arm32::desktop_live {

// Which broadcast a picture is of, by its number, from what the control thread sees (live_desktop.cpp). One that only begins
// anew, after a line that was lost, with a window of another size or after a pause, is the same one; as with the server's
// recordings, five minutes without a picture end it.
class Broadcasts {
public:
    // The server's answer: whether this player is on air. Without an answer things are as they were.
    void answered(bool on) {
        if (on && !on_) {
            ++number_;
            last_ = 0;
        }
        on_ = on;
    }
    // Pictures go out at `now`, in nanoseconds.
    void sending(std::int64_t now) {
        if (last_ && now - last_ >= kOver) ++number_;
        last_ = now;
    }
    int number() const { return number_; }

private:
    static constexpr std::int64_t kOver = 300'000'000'000;
    int number_ = 0;
    bool on_ = false;
    std::int64_t last_ = 0;
};

// The programs, in the context they were made in: kept for its life, since compiling shows as a stutter.
struct PictureMaker {
    GLuint smaller = 0, planes = 0, vertex_array = 0;
    // `smaller`'s: the direction it works in, the pixels it reads for one it makes, and how values are written down.
    GLint axis = -1, ratio = -1, from = -1, to = -1;
    // `planes`': which of the two, and how much is sharpened.
    GLint chroma = -1, sharper = -1;
    // The graphics card's time for the pictures: each of the last thirty's, and how often in a row thirty took too much of it.
    static constexpr int kJudged = 30;
    player::own_gl::Timer timer;
    double took[kJudged] = {}, known_ms = 0;
    std::uint64_t known = 0;
    int slow = 0;
    // Makes them in the current context, where the program in use is another after. False where the driver will not.
    bool make();
    // What the card took so far counts no more.
    void judge_anew();
};

// One capture's textures, from the frame to the planes.
class PicturePlanes {
public:
    // For frames and pictures of these sizes, so many a second, in the current context: the texture and framebuffer bindings
    // are others after. `broadcast`: the one they are of (Broadcasts).
    bool make(int source_width, int source_height, int width, int height, int fps, int broadcast);
    // `frame`, a framebuffer of the frame's size (0: the window's), as the planes. The caller keeps the game's state, with
    // the switches a full-screen draw wants off.
    void draw(PictureMaker& maker, GLuint frame);
    // Whether the card took too long for the pictures and they are made the quick way now, until another broadcast's; and told
    // so (for a look at it).
    static bool quick();
    static void set_quick(bool on);
    // Everything gone, in the context it was made in.
    void end();
    GLuint luma_framebuffer() const { return luma_.framebuffer; }
    GLuint chroma_framebuffer() const { return chroma_.framebuffer; }

private:
    struct Target {
        GLuint texture = 0, framebuffer = 0;
        int width = 0, height = 0;
        bool make(int w, int h, GLenum format, GLenum filter);
    };
    void copy(GLuint from, int w, int h, const Target& to, GLenum filter);
    int source_width_ = 0, source_height_ = 0, fps_ = 0, broadcast_ = 0;
    // The frame; the picture's width at the frame's height; the picture; twice its size, for the quick way alone.
    Target frame_, across_, picture_, twice_, luma_, chroma_;
};

}  // namespace arm32::desktop_live
