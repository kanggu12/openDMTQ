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
