// The faces the overlay over the game draws its words in (overlay_glass.cpp), as the player loads them from fonts\ beside
// the program (the build puts them there, as the player's bundle does): Pretendard in each weight the overlay uses, for
// English and for Korean alike, and DMTQ Wide for the bar's name; and the words of both languages drawn in them, every
// Hangul syllable of the question before quitting a glyph of Pretendard's own, not the box a face without Hangul draws.
// Under Wine as on Windows: Wine's GDI+ found no family by its name in the player's own collection, and the overlay fell
// back to a face of Wine's with no Hangul (its Korean showed as boxes). And that the faces are one thread's: another
// thread gets nothing of them, counted and told in the log. Prints ALL CHECKS PASSED when every check held.
#include "overlay_glass.h"
// The picture panel's layout, and the equaliser's chips' words and their widths, which the sound panel is laid out by.
#include "picture_panel.h"
#include "sound_panel.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

namespace {

int g_checks = 0, g_failed = 0;

// One check, said only when it fails.
void check(bool ok, const char* what) {
    ++g_checks;
    if (!ok) {
        ++g_failed;
        std::printf("FAIL %s\n", what);
    }
}

using player::overlay::Weight;

// The pixels of one character drawn in a font, black on white, on a picture large enough for any glyph of its size.
std::vector<std::uint32_t> drawn(wchar_t c, const Gdiplus::Font& font) {
    Gdiplus::Bitmap picture(64, 64, PixelFormat32bppARGB);
    {
        Gdiplus::Graphics g(&picture);
        g.Clear(Gdiplus::Color(255, 255, 255, 255));
        g.SetTextRenderingHint(Gdiplus::TextRenderingHintAntiAliasGridFit);
        Gdiplus::SolidBrush ink(Gdiplus::Color(255, 0, 0, 0));
        const wchar_t text[2] = {c, 0};
        g.DrawString(text, 1, &font, Gdiplus::PointF(8, 8), &ink);
    }
    std::vector<std::uint32_t> out(64 * 64);
    Gdiplus::BitmapData data{};
    Gdiplus::Rect all(0, 0, 64, 64);
    if (picture.LockBits(&all, Gdiplus::ImageLockModeRead, PixelFormat32bppARGB, &data) == Gdiplus::Ok) {
        // Row by row: the picture's rows may be farther apart than its width.
        for (int y = 0; y < 64; ++y) std::memcpy(&out[static_cast<std::size_t>(y) * 64], static_cast<const char*>(data.Scan0) + y * data.Stride, 64 * 4);
        picture.UnlockBits(&data);
    }
    return out;
}

// How many of a picture's pixels are not white: its ink.
int ink(const std::vector<std::uint32_t>& pixels) {
    int n = 0;
    for (std::uint32_t p : pixels) n += (p & 0xFFFFFF) != 0xFFFFFF;
    return n;
}

// A face as its font file has it, for what the overlay draws to be held to: the file in a collection of its own and the
// one family it lists. Both live as long as the program, as the overlay's own do.
const Gdiplus::FontFamily* file_face(const wchar_t* file) {
    static std::vector<std::unique_ptr<Gdiplus::PrivateFontCollection>> collections;
    static std::vector<std::unique_ptr<Gdiplus::FontFamily>> families;
    // The program's own folder, as the overlay's: fonts\ beside it.
    wchar_t self[MAX_PATH] = {};
    GetModuleFileNameW(nullptr, self, MAX_PATH);
    std::wstring path(self);
    path = path.substr(0, path.find_last_of(L"\\/") + 1) + L"fonts\\" + file;
    collections.push_back(std::make_unique<Gdiplus::PrivateFontCollection>());
    collections.back()->AddFontFile(path.c_str());
    families.push_back(std::make_unique<Gdiplus::FontFamily>());
    INT found = 0;
    if (collections.back()->GetFamilies(1, families.back().get(), &found) != Gdiplus::Ok || found < 1) return nullptr;
    return families.back().get();
}

// Whether a line drawn in two fonts gives the same pixels, a character at a time.
bool same(const std::wstring& line, const Gdiplus::Font& a, const Gdiplus::Font& b) {
    for (const wchar_t c : line) {
        if (drawn(c, a) != drawn(c, b)) return false;
    }
    return true;
}

// What the overlay tells its log (overlay_glass.h's words_log): the lines, for the check that a refusal is told once.
std::vector<std::string> g_told;
void keep_told(const char* line) { g_told.emplace_back(line ? line : ""); }

// What a thread that never claimed the words gets from the overlay's faces, asked for on a thread of its own (the UI
// thread's place in the player): whether each font is one of nothing, and whether each ascent is the size itself.
struct Other {
    bool claimed_after = false;
    bool fonts_of_nothing = false;
    bool ascents_plain = false;
};
DWORD WINAPI other_thread(void* out) {
    Other& o = *static_cast<Other*>(out);
    // A second claim, from this thread, changes nothing: the first holds.
    player::overlay::claim_words();
    const auto regular = player::overlay::font(Weight::kRegular, 24, false);
    const auto wide = player::overlay::wide_font(24);
    o.fonts_of_nothing = regular && wide && !regular->IsAvailable() && !wide->IsAvailable();
    o.ascents_plain = player::overlay::face_ascent(Weight::kSemiBold, 20, false) == 20.0f && player::overlay::wide_ascent(20) == 20.0f;
    return 0;
}

}  // namespace

int main() {
    // GDI+ up for the program's life, as in the player: the faces loaded here are let go of only as the program ends, and
    // GDI+'s objects must all be gone before it is shut down.
    Gdiplus::GdiplusStartupInput input;
    ULONG_PTR token = 0;
    Gdiplus::GdiplusStartup(&token, &input, nullptr);
    // The words are this program's thread's, as the painter's in the player (overlay_glass.h's claim_words), and a
    // refusal is told to this program's own log.
    player::overlay::claim_words();
    player::overlay::words_log(keep_told);
    {
        // The faces, as the overlay loads them when it starts.
        check(player::overlay::load_fonts(), "Pretendard is loaded from fonts beside the program");
        // Each weight the overlay draws in, for either language: Pretendard's own family, never Windows' or Wine's face.
        check(player::overlay::words_face(Weight::kRegular, false) == "Pretendard" && player::overlay::words_face(Weight::kRegular, true) == "Pretendard",
              "the regular words, English and Korean, are drawn in Pretendard");
        check(player::overlay::words_face(Weight::kSemiBold, false) == "Pretendard SemiBold" &&
                  player::overlay::words_face(Weight::kSemiBold, true) == "Pretendard SemiBold",
              "the semibold words, English and Korean, are drawn in Pretendard SemiBold");
        check(player::overlay::words_face(Weight::kBold, false) == "Pretendard" && player::overlay::words_face(Weight::kBold, true) == "Pretendard",
              "the bold words, English and Korean, are drawn in Pretendard's bold");
        // The words of the question before quitting, in both languages.
        const std::wstring words[] = {L"게임을 끝낼까요?", L"곡 도중에 끝내면 기록이 남지 않아요.", L"계속하기", L"게임 끝내기", L"Quit the game?",
                                      L"Quitting mid-song loses the song's record.", L"Keep playing"};
        // The fonts the overlay makes, in each weight and for either language, draw them as Pretendard's own files do: the
        // regular and the semibold as their faces are, the bold file's face in bold, as the overlay asks for it. (Read
        // back by its pixels: a family read back from a font (Font::GetFamily) frees the font's own on Windows.)
        {
            const Gdiplus::FontFamily* regular = file_face(L"Pretendard-Regular.ttf");
            const Gdiplus::FontFamily* semibold = file_face(L"Pretendard-SemiBold.ttf");
            const Gdiplus::FontFamily* bold = file_face(L"Pretendard-Bold.ttf");
            bool drawn_as_file = regular && semibold && bold;
            for (const Weight weight : {Weight::kRegular, Weight::kSemiBold, Weight::kBold}) {
                if (!drawn_as_file) break;
                const Gdiplus::FontFamily* family = weight == Weight::kBold ? bold : weight == Weight::kSemiBold ? semibold : regular;
                const Gdiplus::Font file(family, 24, weight == Weight::kBold ? Gdiplus::FontStyleBold : Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);
                for (const std::wstring& line : words) {
                    drawn_as_file = drawn_as_file && same(line, *player::overlay::font(weight, 24, false), file) &&
                                    same(line, *player::overlay::font(weight, 24, true), file);
                }
            }
            check(drawn_as_file, "every font the overlay makes, in each weight and for either language, draws the question as Pretendard's files do");
        }
        // The bar's name where its pictures are not there, as DMTQ Wide's file draws it.
        {
            const Gdiplus::FontFamily* wide = file_face(L"DMTQWide-ExtraBold.ttf");
            check(wide && same(L"OPEN DMTQ", *player::overlay::wide_font(15), Gdiplus::Font(wide, 15, Gdiplus::FontStyleRegular, Gdiplus::UnitPixel)),
                  "the bar's name in words is drawn as DMTQ Wide's file draws it");
        }
        // The faces' ascents, as the FPS counter sets its rows on one baseline: read from the overlay's own families, never
        // from a font (WIN-359: on Windows, Font::GetFamily on a font of a private collection freed its family, and the
        // counter's next words read freed memory). Pretendard's cell ascent, 1949 of its 2048 units (its file's), and DMTQ
        // Wide's, 1165 of its 1000 (1135 in its other table); give or take a unit. And the faces draw their
        // words as their files do after their ascents were read many times, as the counter reads them twice a second.
        {
            using player::overlay::face_ascent;
            using player::overlay::wide_ascent;
            const float semibold = face_ascent(Weight::kSemiBold, 2048, false), regular = face_ascent(Weight::kRegular, 2048, true);
            const float figure = wide_ascent(1000);
            const bool wide_ok = figure >= 1134.0f && figure <= 1166.0f;
            if (std::fabs(semibold - 1949) > 1.5f || std::fabs(regular - 1949) > 1.5f || !wide_ok) {
                std::printf("  ascents: Pretendard SemiBold %.1f, Regular %.1f of 2048; DMTQ Wide %.1f of 1000\n", static_cast<double>(semibold),
                            static_cast<double>(regular), static_cast<double>(figure));
            }
            check(std::fabs(semibold - 1949) <= 1.5f && std::fabs(regular - 1949) <= 1.5f && wide_ok,
                  "the faces' ascents read from the overlay's own families: Pretendard's 1949 of 2048, DMTQ Wide's 1135 to 1165 of 1000");
            for (int i = 0; i < 200; ++i) {
                face_ascent(Weight::kSemiBold, 11.0f + static_cast<float>(i % 9), false);
                wide_ascent(18.0f + static_cast<float>(i % 9));
            }
            const Gdiplus::FontFamily* semibold_file = file_face(L"Pretendard-SemiBold.ttf");
            const Gdiplus::FontFamily* wide_file = file_face(L"DMTQWide-ExtraBold.ttf");
            check(semibold_file && wide_file &&
                      same(L"16.7 ms FPS", *player::overlay::font(Weight::kSemiBold, 24, false), Gdiplus::Font(semibold_file, 24, Gdiplus::FontStyleRegular, Gdiplus::UnitPixel)) &&
                      same(L"240", *player::overlay::wide_font(24), Gdiplus::Font(wide_file, 24, Gdiplus::FontStyleRegular, Gdiplus::UnitPixel)),
                  "the counter's faces draw as their files do after their ascents were read 200 times");
        }
        // The words themselves, each character drawn in each weight, against a character no face of the player's has (a
        // private use one): a face without Hangul draws every syllable as that same box (or blank), Pretendard each as its
        // own glyph, with ink.
        bool hangul = true, latin = true;
        for (const Weight weight : {Weight::kRegular, Weight::kSemiBold, Weight::kBold}) {
            for (const std::wstring& line : words) {
                const bool korean = line[0] >= 0xAC00;
                const auto font = player::overlay::font(weight, 24, korean);
                const std::vector<std::uint32_t> none = drawn(0xE000, *font);
                for (const wchar_t c : line) {
                    // Spaces and marks have no ink to tell apart.
                    if (c == L' ' || c == L'?' || c == L'.' || c == L'\'' || c == L'-') continue;
                    const std::vector<std::uint32_t> glyph = drawn(c, *font);
                    const bool own = ink(glyph) > 0 && glyph != none;
                    if (c >= 0xAC00 && c <= 0xD7A3) hangul = hangul && own;
                    else latin = latin && own;
                }
            }
        }
        check(hangul, "every Hangul syllable of the question is drawn as a glyph of its own, in each weight");
        check(latin, "every letter of its English is drawn as a glyph of its own, in each weight");
        // The sound panel lays its equaliser's chips out by their words' widths (sound_panel.h kChipWords, Windows' GDI+
        // widths of the words in the face the overlay draws them in, Pretendard Bold 13 at 720 lines), with no face at hand.
        // Laid out so, the words as this GDI+ sets them (Wine's draws each glyph a little wider than Windows') stand in their
        // chips with 8 at least on both sides and about the same room in every chip, in English and Korean, at 720 lines and
        // at 1080; a longer word or another face fails here (WIN-302).
        {
            const wchar_t* const chip_words[2][player::overlay::kPresets] = {{L"Flat", L"Bass", L"Vocal", L"Treble", L"Custom"},
                                                                           {L"기본", L"베이스", L"보컬", L"트레블", L"커스텀"}};
            Gdiplus::Bitmap probe(1, 1, PixelFormat32bppPARGB);
            Gdiplus::Graphics g(&probe);
            player::overlay::smooth(g);
            // The overlay's own way of measuring words (overlay_win32.cpp's tight format): typographic, on one line.
            std::unique_ptr<Gdiplus::StringFormat> tight(Gdiplus::StringFormat::GenericTypographic()->Clone());
            tight->SetFormatFlags(tight->GetFormatFlags() | Gdiplus::StringFormatFlagsNoWrap | Gdiplus::StringFormatFlagsMeasureTrailingSpaces);
            bool roomy = true;
            for (const int lines : {720, 1080}) {
                for (int lang = 0; lang < 2; ++lang) {
                    // The panel in a 16:9 game of that height, at the overlay's scale (its height over 720), the bar 74 high.
                    const float k0 = static_cast<float>(lines) / 720.0f;
                    const player::overlay::SoundLayout l =
                        player::overlay::sound_layout(lines * 16 / 9, lines, k0, static_cast<int>(std::lround(74 * k0)), lang == 1);
                    const auto chip_font = player::overlay::font(Weight::kBold, 13 * l.scale, lang == 1);
                    float least = 1e9f, most = 0;
                    for (int i = 0; i < player::overlay::kPresets; ++i) {
                        Gdiplus::RectF box;
                        g.MeasureString(chip_words[lang][i], -1, chip_font.get(), Gdiplus::PointF(0, 0), tight.get(), &box);
                        // The room on each side of the word, centred in its chip as the overlay draws it.
                        const float room = (l.chip[i].w - box.Width) / 2;
                        least = std::min(least, room);
                        most = std::max(most, room);
                    }
                    if (least < 8 * l.scale - 0.5f || most - least > 3 * l.scale) {
                        roomy = false;
                        std::printf("  the chips at %d lines (%s): %.1f to %.1f of room beside their words\n", lines, lang ? "ko" : "en", static_cast<double>(least),
                                    static_cast<double>(most));
                    }
                }
            }
            check(roomy, "the equaliser's chips: every word with 8 at least on both sides and about the same room as the others, in English and Korean");
        }
        // The picture panel's words (overlay_win32.cpp's, as picture_panel.h lays them out): each inside its chip or its room
        // with 8 at least on both sides of a chip's, in English and Korean, at 720 lines and at 1080. The panel's grey words
        // and labels are in the face and size the sound panel's are.
        {
            Gdiplus::Bitmap probe(1, 1, PixelFormat32bppPARGB);
            Gdiplus::Graphics g(&probe);
            player::overlay::smooth(g);
            std::unique_ptr<Gdiplus::StringFormat> tight(Gdiplus::StringFormat::GenericTypographic()->Clone());
            tight->SetFormatFlags(tight->GetFormatFlags() | Gdiplus::StringFormatFlagsNoWrap | Gdiplus::StringFormatFlagsMeasureTrailingSpaces);
            bool inside = true;
            for (const int lines : {720, 1080}) {
                for (int lang = 0; lang < 2; ++lang) {
                    const float k0 = static_cast<float>(lines) / 720.0f;
                    const player::overlay::PictureLayout l =
                        player::overlay::picture_layout(lines * 16 / 9, lines, k0, static_cast<int>(std::lround(74 * k0)));
                    const auto wide = [&](const wchar_t* words, Weight weight, float size) {
                        Gdiplus::RectF box;
                        const auto font = player::overlay::font(weight, size * l.scale, lang == 1);
                        g.MeasureString(words, -1, font.get(), Gdiplus::PointF(0, 0), tight.get(), &box);
                        return box.Width;
                    };
                    const auto fits = [&](const wchar_t* words, float width, float room, float beside) {
                        if (width <= room - 2 * beside * l.scale + 0.5f) return;
                        inside = false;
                        std::printf("  the picture panel at %d lines (%s): words %.1f wide in %.1f: %ls\n", lines, lang ? "ko" : "en", static_cast<double>(width),
                                    static_cast<double>(room), words);
                    };
                    for (int i = 0; i < 2; ++i) {
                        const wchar_t* const word = lang ? (i ? L"켜기" : L"끄기") : (i ? L"On" : L"Off");
                        fits(word, wide(word, Weight::kBold, 13), l.hd_chip[i].w, 8);
                    }
                    const wchar_t* const reset = lang ? L"원래 색으로" : L"Reset colour";
                    fits(reset, wide(reset, Weight::kBold, 13), l.reset.w, 8);
                    const wchar_t* const hd = lang ? L"고해상도 텍스처" : L"HD textures";
                    fits(hd, wide(hd, Weight::kRegular, 14), l.hd_label.w, 0);
                    const wchar_t* const colours[2][4] = {{L"Brightness", L"Contrast", L"Saturation", L"Gamma"}, {L"밝기", L"대비", L"채도", L"감마"}};
                    for (int i = 0; i < 4; ++i) fits(colours[lang][i], wide(colours[lang][i], Weight::kRegular, 14), l.label[i].w, 0);
                    fits(L"-100", wide(L"-100", Weight::kSemiBold, player::overlay::kValueSize), l.value[0].w, 0);
                }
            }
            check(inside, "the picture panel's words: each in its chip with 8 at least on both sides, or in its row's room, in English and Korean");
        }
        // The words are one thread's (WIN-474): another thread that asks the overlay's faces for a font or an ascent, as a
        // function the player's UI thread runs would, gets a font of nothing and the size itself, never the faces the
        // painter draws with (GDI+'s objects are not to be used from two threads at once, which only a real Windows shows);
        // each refusal is counted and the first told once in the log, under Wine too. Its own claim after the first
        // changes nothing. The thread that claimed them still has its fonts, and nothing it asked for was refused.
        {
            const unsigned before = player::overlay::words_refused();
            Other other;
            HANDLE thread = CreateThread(nullptr, 0, other_thread, &other, 0, nullptr);
            if (thread) {
                WaitForSingleObject(thread, INFINITE);
                CloseHandle(thread);
            }
            const unsigned refused = player::overlay::words_refused() - before;
            if (!other.fonts_of_nothing || !other.ascents_plain || refused != 4 || g_told.size() != 1) {
                std::printf("  another thread: fonts of nothing %d, ascents the size %d, refusals %u, lines told %u\n", other.fonts_of_nothing ? 1 : 0,
                            other.ascents_plain ? 1 : 0, refused, static_cast<unsigned>(g_told.size()));
            }
            check(thread && other.fonts_of_nothing && other.ascents_plain && refused == 4,
                  "another thread gets fonts of nothing and no face's ascent from the overlay, even after a claim of its own, each refusal counted");
            check(g_told.size() == 1 && g_told[0].find("refused") != std::string::npos, "the first refusal is told once in the log");
            const auto mine = player::overlay::font(Weight::kBold, 24, true);
            check(mine && mine->IsAvailable() && player::overlay::words_refused() - before == 4 && player::overlay::wide_ascent(1000) > 1000,
                  "the thread that claimed the words still makes the overlay's fonts and reads its faces, refused nothing");
        }
    }
    if (g_failed) {
        std::printf("%d of %d checks FAILED\n", g_failed, g_checks);
        return 1;
    }
    std::printf("%d checks\nALL CHECKS PASSED\n", g_checks);
    return 0;
}
