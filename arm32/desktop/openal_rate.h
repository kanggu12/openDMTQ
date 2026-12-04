// The rate the game's OpenAL mixes at on the PC: a phone's.
//
// The game's OpenAL (OpenAL Soft 1.13) has two ways out, tried in that order when the game opens its default device:
// OpenSL ES, whose reset sets 44,100 Hz whatever the game asked (so every phone mixes the game's sound at 44,100 Hz),
// and android.media.AudioTrack ("Android Legacy"), whose open sets 22,050 Hz and whose mix runs at the rate the game's
// context asks for, else at that. The game asks for none. The player has no OpenSL ES, so the game's OpenAL opens its
// AudioTrack device, and at 22,050 Hz everything above 11 kHz of the game's 44.1 kHz samples was gone: the top octave
// of every song. The player gives the game's context on that device the rate a phone mixes at, so the PC mixes as a
// phone does and its own resampler takes the sound to the device's rate from there.
//
// What its AudioTrack device mixes to: 16-bit integers, which the device's open sets too, and which cut a sum louder than
// full scale off at full scale (a song made as loud as it goes, with its key sounds on it). The library mixes in floats
// and can write them as they are, and the player's mixer takes them: the device is put to floats before its thread
// starts, and what is over full scale is held down where the whole is known (sound_mix.h, Limiter). Its resampler for
// sounds at another rate than its own (the menus' music, at 48,000 Hz) is put from linear to its cubic one, the best it
// has: the linear one takes some of the top away and puts a fold of it back as noise.
#pragma once

#include <atomic>
#include <cstdint>
#include <string>
#include <vector>

namespace player::audio {

// ALC's name for a device's mixing rate (alc.h), and the rate the game's OpenAL mixes at on a phone.
constexpr std::uint32_t kAlcFrequency = 0x1007;
constexpr std::uint32_t kPhoneOpenAlRate = 44100;
// The name OpenAL Soft gives its AudioTrack device.
inline const char* const kAudioTrackDevice = "Android Legacy";

// The library's device as its AudioTrack output's open leaves it (OpenAL Soft 1.13's ALCdevice on 32-bit ARM): the words
// of its rate, its blocks in hand, its channels and its samples' kind, and what they are then.
struct OpenAlDeviceWord {
    std::uint32_t at, value;
};
constexpr OpenAlDeviceWord kOpenedDevice[] = {{0x10, 22050}, {0x18, 1}, {0x1c, 0x1501}, {0x20, 0x1402}};
// Where the samples' kind is, and the value that means 32-bit floats (alc.h's ALC_FLOAT_SOFT).
constexpr std::uint32_t kSampleKindAt = 0x20, kFloatSamples = 0x1406;
// The library's resamplers as its own setting numbers them.
constexpr std::uint32_t kLinearResampler = 1, kCubicResampler = 2;

// The next AudioTrack of OpenAL's is to carry floats: set before the device's thread starts, taken by that thread when it
// asks for the smallest buffer (audio.cpp), which it does once, first.
inline std::atomic<bool> g_openal_floats{false};

// The block OpenAL mixes at a time on its AudioTrack device, and so how long a sound the game starts waits for the next
// one: what AudioTrack says its smallest buffer is. A phone's is 20 ms and more, and a sound then waits 20 to 40 ms in
// the library alone, each sound its own: two notes of one moment came up to 20 ms apart.
constexpr int kOpenAlBlocksPerSecond = 200;

// The attributes for the game's context on `device`, as pairs without the list's closing 0: on OpenAL's AudioTrack
// device the game's own with the phone's rate in place of a rate it asked for (or after them when it asked for none);
// on any other device (OpenSL ES sets its own rate) the game's own as they are.
inline std::vector<std::uint32_t> context_attributes(const std::string& device, const std::vector<std::uint32_t>& asked) {
    if (device != kAudioTrackDevice) return asked;
    std::vector<std::uint32_t> out;
    bool rate = false;
    for (std::size_t i = 0; i + 1 < asked.size(); i += 2) {
        out.push_back(asked[i]);
        // A rate the game asked for gives way to the phone's.
        if (asked[i] == kAlcFrequency) {
            out.push_back(kPhoneOpenAlRate);
            rate = true;
        } else {
            out.push_back(asked[i + 1]);
        }
    }
    if (!rate) {
        out.push_back(kAlcFrequency);
        out.push_back(kPhoneOpenAlRate);
    }
    return out;
}

}  // namespace player::audio
