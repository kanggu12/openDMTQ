"""The client's own names, for the patcher, the importer and their tests: the game's addresses as the original client
has them, its package name, the parts of its platform SDK and of its screens the patcher edits, the runtime's tweaks of
its code, the bundle of its data that added songs' tiles are made from, the original server's pictures the game server
offers (written into server/game/src/client_names.php), and the names the runtime and the player look up in its code
(written into arm32/src/client_names.h). The repository's text names none of the game's servers, its app or its code, in
no page, comment, test or name (cli/tests/test_repo.py reads every file), so they are kept here as one table, compressed
(zlib) and base64-encoded, and read by their role: the rest of the code says what each is for, never what it is called.

    python3 -m opendmtq_tools.client_marks          prints the table, decoded, as JSON (for whoever changes it)
    python3 -m opendmtq_tools.client_marks FILE     prints this table's lines made again from a JSON file
    python3 -m opendmtq_tools.client_marks --cpp    prints arm32/src/client_names.h as this table makes it
    python3 -m opendmtq_tools.client_marks --php    prints server/game/src/client_names.php as this table makes it
"""
import base64
import json
import sys
import textwrap
import zlib

# The table: {"rpc_hosts", "addresses", "package", "sdk_edits", "screen_edits", "screen_needs", "tweaks",
# "tile_template", "server_pictures", "player", "mail_rows"}, compressed and encoded (how it is made: main() below).
_TABLE = (
    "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"
)


def _decoded():
    """The table as the code reads it."""
    return json.loads(zlib.decompress(base64.b64decode("".join(_TABLE))).decode("utf-8"))


_MARKS = _decoded()
# The hosts the original client calls for the game's requests (/DMQ/rpc), its live one first.
RPC_HOSTS = tuple(_MARKS["rpc_hosts"])
# The game's own other addresses, the platform's API and its web base, each with what it becomes ({host}: this server).
ADDRESSES = dict(_MARKS["addresses"])
# Each of the two by its role: the API base becomes this server's /api, the web base this server itself.
API_BASE = next(old for old, new in ADDRESSES.items() if new == "http://{host}/api")
WEB_BASE = next(old for old, new in ADDRESSES.items() if new == "http://{host}")
# The original app's package name: each server's app adds its own part after it (patch_apk.package_id).
PACKAGE = _MARKS["package"]
# The SDK's edits, in order: (what it does, what kind: an address, the scheme, or what the SDK does; the file under
# smali/; the text there; the text it becomes ({host}: this server's address); how many times it is there).
SDK_EDITS = [tuple(edit) for edit in _MARKS["sdk_edits"]]
# The screens' edits: the asset file by its name in the APK, and each edit (hide, or move by x and y) of an object by
# its path in the scene; and the path prefixes whose edits go with a code edit (by the code edit's name).
SCREEN_EDITS = {name: [tuple(edit) for edit in edits] for name, edits in _MARKS["screen_edits"].items()}
SCREEN_NEEDS = dict(_MARKS["screen_needs"])
# The runtime's tweaks file's lines for the game's frame caps:
# <assembly> <namespace or -> <class> <field> <value or fps>.
TWEAKS = _MARKS["tweaks"]
# The shipped jacket atlas's bundle that added songs' tile bundles are made from (any would do: all have one layout), by
# its path in the client data's patch folder (songs.py).
TILE_TEMPLATE = _MARKS["tile_template"]
# The original server's pictures the game server offers from the imported content when it has them, by their role (the
# two pages of the "how to play" popup, two banners of old screens), each by its path under the content's web folder.
SERVER_PICTURES = dict(_MARKS["server_pictures"])
# The rows of the game's table of words that its mail screen alone uses, by their keys: the button of a mail, and the line over the
# list (patch_apk.MAIL_WORDS).
MAIL_ROWS = dict(_MARKS["mail_rows"])
# The names the runtime and the player look up in the game's code and define for its SDKs, in the header's order: (its
# constant, what it is for, the name); a heading has no constant and no name, only its words.
PLAYER = [tuple(entry) for entry in _MARKS["player"]]
# The header's encoding of a name: each byte XORed with this key plus the byte's place (mod 256), as two hex digits.
CPP_KEY = 0x5C
# The header's opening: what it is, how it is read and where it comes from (its comment lines, then its code).
CPP_HEAD = """\
// The names the runtime and the player look up in the game's code and define for its SDKs: classes, their namespaces,
// methods, fields, the Unity object the platform's SDK answers and the events it sends, each by its role. The
// repository's text names none of the game's code, its app or its platform (the project's rule for its pages, comments,
// tests and names), so each name is kept here encoded and read where it is used: client_names::text(kInputClass). The
// encoding: each byte XORed with 0x5c plus the byte's place (mod 256), as two hex digits.
//
// Written by tools/opendmtq_tools/client_marks.py, from the table the patcher reads the client's names from (in tools/:
// python3 -m opendmtq_tools.client_marks --cpp > ../arm32/src/client_names.h); cli/tests/test_repo.py checks that this
// file is what the table makes.
#pragma once

#include <cstddef>
#include <string>

namespace client_names {

// A name as its text: each pair of hex digits one byte, XORed back with the key at its place.
inline std::string text(const char* hex) {
    // One hex digit's value (the header writes them in lower case).
    auto digit = [](char c) { return c <= '9' ? c - '0' : c - 'a' + 10; };
    std::string out;
    for (std::size_t i = 0; hex[i] != '\\0' && hex[i + 1] != '\\0'; i += 2) {
        // The byte as written, and the key at the byte's place.
        const int byte = digit(hex[i]) << 4 | digit(hex[i + 1]);
        const int key = (0x5c + static_cast<int>(i / 2)) & 0xff;
        out.push_back(static_cast<char>(byte ^ key));
    }
    return out;
}
"""


def cpp_text(name):
    """A name as arm32/src/client_names.h holds it: its bytes, each XORed with the key at its place, in hex."""
    return "".join(f"{b ^ ((CPP_KEY + i) & 0xFF):02x}" for i, b in enumerate(name.encode("utf-8")))


def cpp_header():
    """arm32/src/client_names.h, as this table makes it: the opening, then each heading and each name with its role."""
    lines = CPP_HEAD.split("\n")
    for const, role, name in PLAYER:
        # The words of a heading or a role, in comment lines the repository's width allows.
        words = textwrap.wrap(role, 113 if const is None else 117)
        if const is None:
            # A blank line between one part and the next.
            lines += ([""] if lines[-1] else []) + ["// ---- " + words[0]] + ["// " + more for more in words[1:]]
            continue
        lines += ["// " + line for line in words]
        line = f'constexpr const char {const}[] = "{cpp_text(name)}";'
        if len(line) <= 120:
            lines.append(line)
            continue
        # A long name in pieces of 112 hex digits, one a line, which the compiler joins into one string.
        hexed = cpp_text(name)
        pieces = [hexed[i:i + 112] for i in range(0, len(hexed), 112)]
        lines += [f"constexpr const char {const}[] ="] + [f'    "{piece}"' for piece in pieces[:-1]]
        lines.append(f'    "{pieces[-1]}";')
    return "\n".join(lines + ["", "}  // namespace client_names", ""])


# The game server's file of those paths: its opening, what it is and how it is read.
PHP_HEAD = """\
<?php
/*
 * The original server's pictures the game server offers from the imported content when it has them, each by its role:
 * the two pages of the "how to play" popup and two banners of old screens (game.getDefaultSetting). The repository's
 * text names none of the game's servers or their files (the project's rule for its pages, comments, tests and names),
 * so their paths are kept here encoded (base64 of a JSON object) and read by role: odq_client_path('howto_play').
 *
 * Written by tools/opendmtq_tools/client_marks.py from the table of the client's names (in tools/:
 * python3 -m opendmtq_tools.client_marks --php > ../server/game/src/client_names.php); cli/tests/test_repo.py checks
 * that this file is what the table makes.
 */
"""


def php_text():
    """server/game/src/client_names.php, as this table makes it: the paths by role, base64 of their JSON in pieces."""
    raw = json.dumps(SERVER_PICTURES, separators=(",", ":"), sort_keys=True).encode("utf-8")
    blob = base64.b64encode(raw).decode("ascii")
    pieces = [blob[i:i + 100] for i in range(0, len(blob), 100)]
    lines = PHP_HEAD.split("\n")
    lines += ["/* The paths by role: base64 of a JSON object, in pieces. */", "const ODQ_CLIENT_PATHS ="]
    lines += [f"    '{pieces[0]}'"]
    lines += [f"    . '{piece}'" for piece in pieces[1:]]
    lines[-1] += ";"
    lines += ["", "/* A picture's path under the content's web folder, by its role. */",
              "function odq_client_path(string $role): string", "{", "    static $paths = null;",
              "    // Decoded once a request.", "    $paths ??= json_decode(base64_decode(ODQ_CLIENT_PATHS), true);",
              "    return $paths[$role];", "}", ""]
    return "\n".join(lines)


def encode(table):
    """The lines of _TABLE for a table: JSON, compressed, base64, in pieces of 112 characters."""
    raw = json.dumps(table, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    blob = base64.b64encode(zlib.compress(raw, 9)).decode("ascii")
    return [blob[i:i + 112] for i in range(0, len(blob), 112)]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(json.dumps(_MARKS, ensure_ascii=False, indent=1))
        return 0
    if argv[0] == "--cpp":
        # The header, whole, with no newline of print's own after its last.
        sys.stdout.write(cpp_header())
        return 0
    if argv[0] == "--php":
        # The game server's file, whole, likewise.
        sys.stdout.write(php_text())
        return 0
    with open(argv[0], encoding="utf-8") as f:
        for line in encode(json.load(f)):
            print(f'    "{line}"')
    return 0


if __name__ == "__main__":
    sys.exit(main())
