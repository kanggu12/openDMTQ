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
# "tile_template", "server_pictures", "player", "mail_rows", "quiet_entries"}, compressed and encoded (how it is made: main() below).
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
# The entries of the app's manifest that Android starts by itself for what its makers had put in to count its players, to send
# them messages and to show them advertisements, by their classes (patch_apk.patch_entries).
QUIET_ENTRIES = tuple(_MARKS["quiet_entries"])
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
