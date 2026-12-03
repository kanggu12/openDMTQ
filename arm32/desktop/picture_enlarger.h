// One of the game's pictures (a texture's bytes) made twice or four times as wide and high by a small neural network, on
// the graphics card's own time: picture_enlarger.cpp. Nothing here knows the game or OpenGL; the bridge's side is
// src/sharper.h.
#pragma once

#include <cstdint>
#include <filesystem>
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace player::sharper {

// A level of the enlarged picture in BC7 (16 bytes a 4x4 block, rows of blocks from the picture's first row).
struct Level {
    int w = 0, h = 0;
    std::vector<std::uint8_t> blocks;
};

// What an enlarging took.
struct Took {
    double ms = 0;       // from start to end on this thread
    double wait_ms = 0;  // of it, waiting for the graphics card
    double gpu_ms = 0;   // the graphics card's own time, and the longest it was kept at once
    double longest_ms = 0;
    int slices = 0;      // the pieces the work was handed to it in
};

// Whether a picture of this size can be made `scale` times as large: whole blocks of four by four, in a texture Direct3D 11
// takes.
constexpr bool takes(int w, int h, int scale) {
    return w >= 4 && h >= 4 && w % 2 == 0 && h % 2 == 0 && (scale == 2 || scale == 4) && w <= 16384 / scale && h <= 16384 / scale;
}

class Enlarger {
public:
    // The network ready on a device of its own on the graphics card the game draws with (Windows' first adapter), behind
    // everything else that card does: null with why when the card has no Direct3D 11 compute shaders, or only Windows'
    // software renderer is there (the work would take the processor the game needs). The shaders are compiled here, which
    // takes seconds, and kept in `folder` for the next time ("": not kept). Used by one thread at a time.
    static std::unique_ptr<Enlarger> make(const std::filesystem::path& folder, std::string& why);
    virtual ~Enlarger() = default;
    // The picture (RGBA, `w` by `h`, a size it takes) at `scale` times its size (2 or 4) with smaller levels down to half its own
    // size, as BC7. `go_on` is asked between the pieces of the work, and may wait there: false gives up. False when the
    // graphics card went (its driver replaced, its device removed) or go_on said so.
    virtual bool enlarge(const std::uint8_t* rgba, int w, int h, int scale, const std::function<bool()>& go_on, std::vector<Level>& out,
                         Took* took = nullptr) = 0;
    // The graphics card's name, for the log.
    virtual std::string card() const = 0;
};

}  // namespace player::sharper
