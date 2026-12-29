# SCUMM MT-32 soundtracks → Apple IIGS (NinjaTrackerPlus; MIDI Synth as an experimental aside)
# Run `just` to list recipes. `just setup` fetches everything not under source control,
# except what you must supply yourself (see README: game data, MT-32 ROMs).
#
# About this file (for readers new to just):
#   - This is a justfile: a list of recipes (named tasks) run with `just <recipe>`. It is
#     read by the `just` command (https://just.systems), not by make or the shell.
#   - Lines starting with `#` are comments. A comment on the line directly above a recipe
#     becomes that recipe's description, shown by `just --list`.
#   - `name := value` defines a variable. Use it elsewhere as `{{name}}`, which is replaced
#     before the command runs. `name := "..."` is a string; `+` joins strings.
#   - Recipes are written as `name params: dependencies`, with the commands indented below.
#     Each command line runs in its own shell unless the recipe uses a `#!` shebang (below).

# Windows: the shell `just` uses for recipes there (set, not a recipe or variable).
set windows-shell := ["powershell.exe", "-NoLogo", "-Command"]

# The game to build: its settings are config/games/<game>/ (game.toml, ntp.toml, ...), its
# output build/<game>/. Choose one with `just game=<id> <recipe>` or MIGS_GAME=<id>; exported,
# so nested `just` runs and the Python tools (--game's default) see the same game.
#
# Variables used here:
#   env("NAME", "default")  reads an environment variable, or uses the default if unset.
#   export NAME := value    also passes the variable to every command as an environment variable.
#   "a" / "b"               `/` joins path pieces (justfile paths are written with it).
#   `just game=<id> <recipe>` sets the variable `game` for that run only: a command-line
#   override of a variable defined here.
game     := env("MIGS_GAME", "monkey")
export MIGS_GAME := game
gconf    := "config/games" / game
out      := "build" / game
# A leading `_` makes a variable or recipe private: it doesn't show in `just --list`.
# Here `_gv` is a helper command: `shell(_gv, a, b)` runs it and uses its output. `"$1"`
# and `"$2"` are the shell's own positional arguments (the `shell()` call passes them in);
# the single quotes stop just from expanding them itself.
_gv      := 'python3 -I tools/game.py "$1" "$2"'
# Builds run at a lower CPU priority (nice 10; MIGS_NICE=0 for full speed), so audio and the
# emulator keep up while they run. The emulator recipes stay at normal priority. `lowprio`
# renices a bash recipe's own shell, and everything it starts inherits that. util-linux renice
# sets an absolute value with -n, BSD/macOS adds it, so a shell already at the level or lower is left alone.
# `+` joins strings; `"..."` is a double-quoted string, `'...'` a raw one with no escapes.
# `{{...}}` inside a recipe (not shown here) is where these variables are substituted.
build_nice := env("MIGS_NICE", "10")
nice       := "nice -n " + build_nice    # prefix for a single command: `{{nice}} CMD`
lowprio    := '[ "$(ps -o ni= -p $$)" -ge ' + build_nice + ' ] || renice -n ' + build_nice + ' -p $$ >/dev/null'   # a shell command, pasted in with `{{lowprio}}` as a line in a bash recipe
# `shell(...)` runs a command at parse time and stores its output as the variable's value.
# Here it asks tools/game.py for the game's settings (from config/games/<game>/game.toml).
# `_gvd` is `_gv` with a third argument.
_gvd     := 'python3 -I tools/game.py "$1" "$2" "$3"'   # with a default
data     := "original files" / shell(_gv, game, "data")      # the game's files (read only)
prefix   := shell(_gv, game, "prefix")   # song files MI150.mod, disk volumes MI.NTP
label    := shell(_gv, game, "label")    # titles: "MI1 NinjaTrackerPlus"
roms     := "original files/mt-32 roms"
vendor   := "vendor"
# Platform: os() linux or macos, arch() x86_64 or aarch64. The prebuilt tools: GSSquared for
# Linux x86_64 (AppImage) and macOS (universal app); CiderPress II for Linux x86_64 and macOS
# (x86_64 only: Rosetta 2 on Apple silicon); gs2-mcp for Linux and macOS.
# `os()` and `arch()` are built-in functions: the operating system and CPU, e.g. "linux", "x86_64".
platform := os() + "-" + arch()
# `if COND { A } else { B }` is a conditional expression: it picks a value, it doesn't run commands.
gs2_fetched := if os() == "macos" { vendor / "gssquared/GSSquared.app/Contents/MacOS/GSSquared" } else { vendor / "gssquared/GSSquared-x86_64.AppImage" }
# MIGS_GS2: another GSSquared binary for every emulator recipe and tool (e.g. a build of upstream's
# main), in place of the pinned release that fetch-gssquared downloads. Normally unset.
gs2      := env("MIGS_GS2", gs2_fetched)
# `=~ '<regex>'` tests a string against a regular expression. `justfile_directory()` is the folder
# holding this justfile, so the path works whatever folder `just` is run from.
gs2_abs  := if gs2 =~ '^/' { gs2 } else { justfile_directory() / gs2 }
cp2      := vendor / "cp2/cp2"
# SenseiPlay's files, taken from its archive (needs $cp2 and $st in the recipe) and added to a disk image.
# `$cp2` and `$st` are ordinary shell variables, set inside the recipe that uses this text, not
# just variables: the text is pasted into the recipe's commands.
sensei_files   := "PRODOS sensei.system ntpplayer dgr.radio.dgr"
sensei_extract := '"$cp2" extract --preserve=naps --overwrite --exdir="$st" "' + vendor + '/ntp/senseiplay800.2mg" ' + sensei_files + ' >/dev/null'
sensei_globs   := "PRODOS* sensei.system* ntpplayer* dgr.radio.dgr*"
ntp_convert    := 'php "' + vendor + '/ntp/src/ntpconverter.php"'      # the Ninjaforce MOD -> .NTP converter
has_openmpt    := 'ffmpeg -hide_banner -demuxers 2>/dev/null | grep libopenmpt >/dev/null'   # ffmpeg can render MODs with libopenmpt
cp2_zip  := if platform == "linux-x86_64" { "linux-x64_sc" } else if os() == "macos" { "osx-x64_sc" } else { "" }
smf2wav  := vendor / "munt/bin/mt32emu-smf2wav"
merlin32 := vendor / "bin/merlin32"
sf2      := vendor / "soundfonts/GeneralUser-GS.sf2"

# Pinned versions / checksums (sha256). Each `*_ver` is the release tag, `*_sha` the file's sha256
# hash that `fresh get` checks after downloading; the `if ... else if` chains pick the right file
# for the platform (`""` means there is no build for it).
mcp_ver       := "v0.1.9"   # jawaidbazyar2/gssquared-mcp (hashes from its release SHA256SUMS)
mcp_asset     := if platform == "linux-x86_64" { "linux-amd64" } else if platform == "linux-aarch64" { "linux-arm64" } else if platform == "macos-x86_64" { "darwin-amd64" } else if platform == "macos-aarch64" { "darwin-arm64" } else { "" }
mcp_sha       := if mcp_asset == "linux-amd64" { "59e9bb0b85b6ba3c1a151552fe0c07a3694537791dd358a5f73338d6d2e9f04c" } else if mcp_asset == "linux-arm64" { "6afb8b1442642db778c969cbccf94be73d2201beeaf6769455559d138609bb46" } else if mcp_asset == "darwin-amd64" { "1604a229bdd24645655bcf620195826b0092bdb799b1412ef416d3ff9baf3f2f" } else { "f2df7bec14876b9bf08e57a9b30df4ed67d94458ba0c443259476cb59f9d8e0c" }
gs2_ver       := "v1.2.0"   # jawaidbazyar2/gssquared
gs2_sha       := "bb7f6c039d897f331375129c4facba17712c6df764643c90619f7f4fddf8b695"   # AppImage
gs2_appimage  := "gssquared-1.2.2194-Linux.AppImage"
gs2_dmg       := "gssquared-1.2.2194-Darwin.dmg"
gs2_dmg_sha   := "e7ae593c1ffecec8737966b7cee424f36768d28ecacd481fc72daf002112d502"
cp2_ver       := "1.2.0"    # fadden/CiderPress2 (no published checksums: pinned here)
cp2_sha       := if cp2_zip == "linux-x64_sc" { "8c8748a0b484b4a778354146ffe4b6b44527f066b440a2e7bccebf4050948981" } else { "a1b9d98adb7ca020d103a271eea67025e2eb03f7aa132907d5b8d4471ddc93c6" }
munt_tag      := "munt_2_8_3"
munt_sha      := "a9baa120bbcdd9e5af7ed0878a32c59b378b730612459851b9acafcd76519b72"
merlin32_ver  := "1.2"      # Brutal Deluxe Merlin32 (65816 cross-assembler; no published checksums: pinned here)
merlin32_sha  := "4022503d0fa779529190acc2b598c766f522da5012c12890179cb437b504f43d"
sf2_rev       := "684543d5e5efaef08d02be50dcda8d552478fa60"   # mrbumpy409/GeneralUser-GS
sf2_sha       := "9575028c7a1f589f5770fccc8cff2734566af40cd26ed836944e9a5152688cfe"
synthfile_url := "https://mirrors.apple2.org.za/ground.icaen.uiowa.edu/apple16/gno/sounds/synthfile15.shk"
synthfile_sha := "e4e729aa9e800e5d124f1cf189f97ceea3a93cabc306ff594de6bd9db4bc679d"
ers_url       := "https://www.brutaldeluxe.fr/documentation/synthlab/apda_midisynth_synthlab_ocr.pdf"
ers_sha       := "47f7d2eb6e37ccffdb51901177ba2b3239fbe9112fd8276a6d552cf06c07e428"
manual_url    := "https://www.brutaldeluxe.fr/documentation/synthlab/synthlab_usersmanual.pdf"
manual_sha    := "54a5ec84e5fd152043a9a5b666bec0dab366656effeae5bd4a759894aa488a93"
ntpsrc_sha    := "461260e35dc0b10176c05865d01c4e31694f704c0c3a9e5760fc093623dc52fb"
ntpdemo_sha   := "350843388bde213b10101212fcd6e3f5affa3b4f25b74ea970b0b6ab85d14d97"
# NTP builds made side by side (build/<game>/ntp/<variant>/), each a [modes.<name>] in the game's ntp.toml
# with a sample-set `base`: inst-per-song (per-song: each song carries only its own sounds,
# longer loops) and inst-shared (shared: one set for every song, like the MIDI Synth bank), plus
# any trial variants.
ntp_modes     := shell(_gvd, game, "ntp_variants", "inst-per-song inst-shared")   # game.toml; default: migs.games.NTP_VARIANTS
# The helpers below are long shell snippets kept in variables. Each expands to a shell function
# definition followed by a call, `f() {...}; f`. A recipe pastes one in with `{{name}} ARGS`
# (e.g. `{{ntp_folders}} "$st/songs"`). Use it as a whole command (a line, or inside if/then),
# never after `||` or `&&`, which would skip only the definition.
# Copy build/<game>/ntp/<mode>/*.ntp (typed $D5/$0008) into <dir>/<MODE>/, one folder per variant.
# ProDOS names allow no "-" (and 15 characters): inst-per-song -> INST.PER.SONG.
ntp_folders   := 'ntpf() { local m d f; for m in ' + ntp_modes + '; do d="$1/$(echo $m | tr a-z- A-Z.)"; for f in ' + out + '/ntp/$m/*.ntp; do [ -f "$f" ] || continue; mkdir -p "$d"; cp "$f" "$d/$(basename "$f" .ntp | tr a-z A-Z).NTP#d50008"; done; done; }; ntpf'
# Add host tree $3 (relative to cwd) to ProDOS image $2 with cp2 $1, in sorted order: folders
# first (cp2 mkdir), then each folder's files. SenseiPlay lists directory order, and `cp2 add` of
# a tree would follow the host's readdir order. SenseiPlay v2.0 also never shows the first entry
# of a directory block after the first (src/p8lib.s treats every block's first slot as the
# header): entries 13, 26, 39, ... of a folder. A placeholder text file fills those slots.
# `cp2 add` sorts the files of one call, so each run between placeholders is its own call.
p8_tree       := 'p8t() { local cp2=$1 img=$2 d f k g fs; for d in $(find "$3" -type d | sort); do "$cp2" mkdir "$img" "$d" >/dev/null; done; for d in $(find "$3" -type d | sort); do k=$(find "$d" -mindepth 1 -maxdepth 1 -type d | wc -l); fs=(); for f in $(find "$d" -maxdepth 1 -type f | sort); do if [ $k -ge 12 ] && [ $(( (k - 12) % 13 )) -eq 0 ]; then g="$d/GAP.$((k + 1))#040000"; echo "Placeholder: SenseiPlay v2.0 skips the first entry of each later directory block." > "$g"; [ ${#fs[@]} -eq 0 ] || "$cp2" add "$img" "${fs[@]}" >/dev/null; "$cp2" add "$img" "$g" >/dev/null; fs=(); k=$((k + 1)); fi; fs+=("$f"); k=$((k + 1)); done; [ ${#fs[@]} -eq 0 ] || "$cp2" add "$img" "${fs[@]}" >/dev/null; done; }; p8t'
# The inputs list is read by `fresh run` (tools/fresh.py): plain words are files or folders whose
# contents are hashed; `py:FILE` hashes a Python module and the migs modules it imports; `opt:` marks a
# file that may be absent; `text:` hashes a literal string (a setting that should force a rebuild).
# What an NTP build reads (`ntpmod` adds the variant name): ntpmod and the migs modules it
# imports, the game's settings it reads (game.toml: names, MT-32 set-up; ntp.toml; mt32sounds.toml), the MT-32 MIDI
# and its custom timbres (timbres.toml, v5 games),
# the PHP period tables, the Munt binary and the lockfile. (Not the disk README or midisynth.toml.)
ntp_inputs    := "py:src/migs/ntpmod.py config/doc-volume.toml " + gconf + "/game.toml " + gconf + "/ntp.toml opt:" + gconf + "/mt32sounds.toml opt:" + gconf + "/song_names.toml " + out + "/extracted/midi/mt32 opt:" + out + "/extracted/rooms.toml opt:" + out + "/extracted/timbres.toml " + vendor + "/ntp/src " + smf2wav + " pyproject.toml uv.lock"
# Build ProDOS image $1 (volume $2) from staging dir $3 at the smallest power-of-two size that
# holds it (1, 2, ... 32 MB, the ProDOS limit): `eval $4` (run in $3) fills it; an attempt counts
# when every staged entry is on the image (bash ignores errexit inside conditions, so the count
# decides; a NAPS resource fork, NAME#tttaaaar, is part of its file's entry). p8_tree's GAP placeholders are made anew each time. Odd sizes would work too
# (CFFA3000, Floppy Emu SmartPort mode and emulators size block devices from the file), but a
# power of two leaves room to copy a file on by hand.
fit_image     := 'fiti() { local img=$1 vol=$2 st=$3 fill=$4 size want got bytes; bytes=$(find "$st" -type f ! -name "GAP.*" -exec cat {} + | wc -c); for size in 1 2 4 8 16 32; do [ $((size * 1048576)) -ge "$bytes" ] || continue; rm -f "$img"; find "$st" -name "GAP.*" -delete; "$cp2" create-disk-image "$img" ${size}m prodos >/dev/null; "$cp2" rename "$img" : "$vol" >/dev/null; (cd "$st" && eval "$fill") >/dev/null 2>&1 || true; want=$(find "$st" -mindepth 1 ! -regex ".*#[0-9a-fA-F]\{6\}r" | wc -l); got=$("$cp2" list "$img" 2>/dev/null | grep -c . || true); if [ "$got" -ge "$want" ]; then echo "$(basename "$img"): $size MB"; return 0; fi; done; echo "$(basename "$img"): $bytes bytes${want:+ ($want entries)} do not fit in 32 MB"; return 1; }; fiti'
# Distribution archives of image $1 in build/<game>/dist/: <volume>.zip holds the image itself (for
# emulators, CFFA3000, Floppy Emu), <volume>.SHK the volume's files with their ProDOS types (to
# unpack with ShrinkIt on a IIgs). cp2 makes .SDK (ShrinkIt disk) archives only of floppy sizes.
dist_pack     := 'distp() { local img=$1 vol d="$PWD/' + out + '/dist"; vol=$(basename "$img" .PO); mkdir -p "$d"; rm -f "$d/$vol.zip" "$d/$vol.SHK"; "$cp2" create-file-archive "$d/$vol.zip" >/dev/null; (cd "$(dirname "$img")" && "$cp2" add "$d/$vol.zip" "$(basename "$img")" >/dev/null); "$cp2" create-file-archive "$d/$vol.SHK" >/dev/null; "$cp2" copy --recurse "$img" "*" "$d/$vol.SHK" >/dev/null; echo "' + out + '/dist/$vol.zip: $(( $(wc -c < "$d/$vol.zip") / 1024 )) KB, ' + out + '/dist/$vol.SHK: $(( $(wc -c < "$d/$vol.SHK") / 1024 )) KB"; }; distp'
sensei_ver    := "v2.0"     # digarok/senseiplay (no published checksums: pinned here)
sensei_sha    := "0965c0f8d45314910f8d20f06ef395006415314fbc2cabedf4d0a221d184c07f"
# Apple IIGS System 6.0.4 (community release, 2016-12-31), 800K ProDOS-order images from the
# Asimov archive, the location given in the release announcement (docs/sources.md). Not
# redistributable here, so fetched: image name on the archive = sha256.
s6_url        := "https://www.apple.asimov.net/images/gs/os/gsos/Apple_IIGS_System_6.0.4/PO%20Disk%20Images"
s6            := vendor / "system6"
s6_files      := "System.Disk:496f8d80d524ded42398e7b24f62694a1562d4bbe5d933eacbf391f3a26b599a SystemTools1:25c1f33fea4e6bb983a1d2a2b3234dbb7c14913e2f922a2587d28c7ff42c9944 SystemTools3:b41cc66963f8490f61854c85c4ba14c4b31b63b96a5f2ef666a19c4ecff48859 synthLAB:ddebd51f90a709a109c8d310159a112726bb6626504c1f5e78b59499e64d7087"
# Freshness checks (tools/fresh.py; its docstring has the details). `just` has no notion of
# "already done", so a recipe that must not repeat itself calls this helper as a dependency
# or a command. `{{fresh}} get ...` below means: run `python3 tools/fresh.py get ...`.
#   fresh get URL FILE SHA256                    download a pinned file unless it's already there
#   fresh run STAMP [--out PATH]... INPUT... -- CMD   run CMD unless its inputs are unchanged
fresh         := "python3 tools/fresh.py"
gh            := "https://github.com"
# Internet Archive copies (byte-identical to the pins), tried when an unversioned source fails
# or changes. Add one with: curl "https://archive.org/wayback/available?url=URL"
wb            := "https://web.archive.org/web"

# Recipe conventions used below (read this before the recipes):
#   - `name param defaults:` the recipe's parameters. `name=value` is optional with a default;
#     `*args` takes any number. Run as `just name value` or `just name param=value`.
#   - `name: dep1 dep2` runs those recipes first. `(name args)` inside the dependency list
#     passes arguments, e.g. `emu: fetch-gssquared (_boot ...)`.
#   - `[attribute]` on the line above a recipe changes how it behaves, e.g. `[no-exit-message]`
#     hides the error text `just` prints when the recipe fails.
#   - `_name` is private: a helper that other recipes use but that `just --list` hides.
#   - A command line starting with `@` isn't echoed to the terminal before it runs.
#   - Two kinds of body: plain (each line is a command, run by `just` in its own shell) and
#     `#!/usr/bin/env bash` (the whole body is one bash script, so `set -euo pipefail`, shell
#     variables and loops work across lines). Shell `$var` and `$(...)` are passed through
#     unchanged; only `{{...}}` is `just`'s own substitution.
#   - Lines with `{{name}}` are filled in from variables before running, so `{{out}}` is the
#     build folder, `{{prefix}}` the game's file prefix, `{{nice}}` the low-priority prefix.
#
# List recipes
default:
    @just --list

# (`setup: a b c` means: run `doctor`, then `submodules`, ... in that order, then this recipe.
#  It has no body of its own.)
# Fetch and build everything not under source control
setup: doctor submodules sync fetch stock-banks

# (The body is bash, from the `#!` line: `if`, `case`, `[ ... ]` and `$(...)` are bash syntax.
#  `{{x}}` inside it is `just`'s substitution, done before bash sees the text.)
# Check host tools (installed via your package manager)
doctor:
    #!/usr/bin/env bash
    missing=()
    need="git uv python3 curl unzip tar cmake c++ pkg-config php"
    for c in $need; do command -v "$c" >/dev/null || missing+=("$c"); done
    pkg-config --exists glib-2.0 2>/dev/null || missing+=("glib2 (development files, for Munt)")
    if [ "{{platform}}" = macos-aarch64 ] && ! arch -x86_64 /usr/bin/true 2>/dev/null; then
      missing+=("Rosetta 2, for CiderPress II (softwareupdate --install-rosetta --agree-to-license)")
    fi
    if [ ${#missing[@]} -gt 0 ]; then
      printf 'missing: %s\n' "${missing[@]}"
      case "{{os()}}" in
        macos)   echo "macOS (Homebrew): brew install uv cmake pkg-config glib php ffmpeg fluid-synth";;
        *) if command -v dnf >/dev/null; then echo "Fedora: sudo dnf install git uv curl unzip cmake gcc-c++ pkgconf glib2-devel php-cli ffmpeg fluidsynth"
           elif command -v apt-get >/dev/null; then echo "Debian/Ubuntu: sudo apt install git curl unzip cmake g++ pkg-config libglib2.0-dev php-cli ffmpeg fluidsynth (uv: https://docs.astral.sh/uv/)"
           fi;;
      esac
      exit 1
    fi
    echo "host tools OK"
    # optional: song previews and the General MIDI renders
    {{has_openmpt}} || echo "note: no ffmpeg with libopenmpt: desktop MOD previews (build/<game>/ntp/<mode>/wav-desktop/) are skipped; the DOC renders (wav/) don't need it"
    command -v fluidsynth >/dev/null || echo "note: no fluidsynth: \`just render\` and \`just gm-wav\` won't run"
    [ -d "{{data}}" ] || echo "note: game data for {{game}} not found at '{{data}}' (see README)"
    [ -d "{{roms}}" ] || echo "note: no MT-32 ROMs at '{{roms}}' (needed only for MT-32 rendering)"

# ScummVM reference source (shallow submodule)
submodules:
    git submodule update --init --depth 1

# Python environment from uv.lock
sync:
    uv sync

# All downloaded/built dependencies
fetch: fetch-gssquared fetch-mcp fetch-cp2 fetch-soundfont fetch-munt fetch-merlin32 fetch-synthfile fetch-docs fetch-ntp fetch-system6

# GSSquared emulator (Linux x86_64 AppImage, macOS app; none for other platforms)
fetch-gssquared:
    #!/usr/bin/env bash
    set -euo pipefail
    rel={{gh}}/jawaidbazyar2/gssquared/releases/download/{{gs2_ver}}
    case "{{platform}}" in
      linux-x86_64)
        {{fresh}} get $rel/{{gs2_appimage}} "{{gs2_fetched}}" {{gs2_sha}}; chmod 755 "{{gs2_fetched}}";;
      macos-*)
        d="{{vendor}}/gssquared"
        # .version: which release the app came from, so a new pin replaces an old app
        [ -x "{{gs2_fetched}}" ] && [ "$(cat "$d/.version" 2>/dev/null)" = "{{gs2_ver}}" ] && exit 0
        {{fresh}} get $rel/{{gs2_dmg}} "$d/{{gs2_dmg}}" {{gs2_dmg_sha}}
        m=$(mktemp -d); hdiutil attach -quiet -nobrowse -readonly -mountpoint "$m" "$d/{{gs2_dmg}}"
        rm -rf "$d/GSSquared.app"; cp -R "$m/GSSquared.app" "$d/"; hdiutil detach -quiet "$m"; rm "$d/{{gs2_dmg}}"
        echo "{{gs2_ver}}" > "$d/.version";;
      *) echo "GSSquared: no build for {{platform}} (the emulator recipes won't run; everything else does)";;
    esac

# gs2-mcp, the GSSquared MCP server used by .mcp.json
fetch-mcp:
    #!/usr/bin/env bash
    set -euo pipefail
    [ -n "{{mcp_asset}}" ] || { echo "gs2-mcp: no build for {{platform}}"; exit 0; }
    {{fresh}} get {{gh}}/jawaidbazyar2/gssquared-mcp/releases/download/{{mcp_ver}}/gs2-mcp-{{mcp_asset}}-{{mcp_ver}} "{{vendor}}/bin/gs2-mcp" {{mcp_sha}}
    chmod 755 "{{vendor}}/bin/gs2-mcp"

# (`[no-exit-message]` is an attribute: it stops `just` printing its own error when the command
#  exits non-zero. `@` on the command hides the echo, so only the program's output reaches stdout.)
# .mcp.json launches this, so it needs no absolute paths. No dependencies: stdout is the MCP
# channel and must carry nothing else.
# Run gs2-mcp over stdio (.mcp.json starts it)
[no-exit-message]
mcp:
    @GS2_BIN="{{gs2_abs}}" exec "{{justfile_directory()}}/{{vendor}}/bin/gs2-mcp"

# CiderPress II CLI (ProDOS disk images, ShrinkIt archives)
fetch-cp2:
    #!/usr/bin/env bash
    set -euo pipefail
    [ -x "{{cp2}}" ] && exit 0
    [ -n "{{cp2_zip}}" ] || { echo "CiderPress II: no build for {{platform}} (the disk recipes won't run)"; exit 0; }
    zip=cp2_{{cp2_ver}}_{{cp2_zip}}.zip
    mkdir -p "{{vendor}}/cp2"
    {{fresh}} get {{gh}}/fadden/CiderPress2/releases/download/v{{cp2_ver}}/$zip "{{vendor}}/$zip" {{cp2_sha}}
    unzip -q -o "{{vendor}}/$zip" -d "{{vendor}}/cp2" && rm "{{vendor}}/$zip"
    chmod 755 "{{cp2}}"

# GeneralUser GS soundfont (General MIDI listening tests)
fetch-soundfont:
    @{{fresh}} get "https://raw.githubusercontent.com/mrbumpy409/GeneralUser-GS/{{sf2_rev}}/GeneralUser-GS.sf2" "{{sf2}}" {{sf2_sha}}

# Munt (MT-32 emulator): build libmt32emu + mt32emu-smf2wav from source (again when munt_tag changes)
fetch-munt:
    @{{fresh}} run "{{vendor}}/munt/.inputs" --out "{{smf2wav}}" "text:{{munt_tag}} {{munt_sha}}" -- just _build-munt

_build-munt:
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    d="{{vendor}}/munt"
    {{fresh}} get {{gh}}/munt/munt/archive/refs/tags/{{munt_tag}}.tar.gz "$d/src.tar.gz" {{munt_sha}}
    rm -rf "$d/src" "$d/build" && mkdir "$d/src" && tar -xzf "$d/src.tar.gz" -C "$d/src" --strip-components=1
    cmake -S "$d/src" -B "$d/build" -DCMAKE_BUILD_TYPE=Release \
      -Dmunt_WITH_MT32EMU_QT=OFF -Dmunt_WITH_MT32EMU_SMF2WAV=ON \
      -DCMAKE_INSTALL_PREFIX="$PWD/$d"
    cmake --build "$d/build" -j {{num_cpus()}}   # a bare -j is GNU make only
    cmake --install "$d/build"

# Brutal Deluxe's assembler writes OMF S16 files, for the MIDI Synth player. Built from its
# source with cc on every platform (again when merlin32_ver changes).
# Merlin32 (65816 cross-assembler), built from source
fetch-merlin32:
    @{{fresh}} run "{{vendor}}/merlin32/.inputs" --out "{{merlin32}}" "text:{{merlin32_ver}} {{merlin32_sha}}" -- just _build-merlin32

_build-merlin32:
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    d="{{vendor}}/merlin32"; zip="$d/Merlin32_v{{merlin32_ver}}.zip"
    mkdir -p "$d" "{{vendor}}/bin"
    {{fresh}} get "https://www.brutaldeluxe.fr/products/crossdevtools/merlin/Merlin32_v{{merlin32_ver}}.zip" "$zip" {{merlin32_sha}}
    rm -rf "$d/src" && mkdir "$d/src" && unzip -q -o "$zip" -d "$d/src"
    src=$(find "$d/src" -type d -name Source | head -1)
    # warnings off: the 2016 source predates current compilers' defaults
    ${CC:-cc} -O2 -w -o "{{merlin32}}" "$src"/*.c
    "{{merlin32}}" 2>&1 | head -1 || true

# synthfile 1.5 (Dave Tribby): MIDI Synth file-format reference source
fetch-synthfile: fetch-cp2
    #!/usr/bin/env bash
    set -euo pipefail
    d="{{vendor}}/synthfile"; [ -d "$d/src" ] && exit 0
    mkdir -p "$d"
    {{fresh}} get "{{synthfile_url}}" "$d/synthfile15.shk" {{synthfile_sha}} "{{wb}}/20240709014101id_/{{synthfile_url}}"
    mkdir -p "$d/src"
    "$PWD/{{cp2}}" extract --exdir="$d/src" "$d/synthfile15.shk"

# NinjaTrackerPlus: player sources + MOD->NTP converter, demo disk, SenseiPlay player disk
fetch-ntp:
    #!/usr/bin/env bash
    set -euo pipefail
    d="{{vendor}}/ntp"
    nf=http://www.ninjaforce.com/downloads
    {{fresh}} get $nf/ntpsources.zip "$d/ntpsources.zip" {{ntpsrc_sha}} "{{wb}}/20251219162829id_/$nf/ntpsources.zip"
    {{fresh}} get $nf/ntp.2mg "$d/ntp.2mg" {{ntpdemo_sha}} "{{wb}}/20251101061135id_/$nf/ntp.2mg"
    {{fresh}} get {{gh}}/digarok/senseiplay/releases/download/{{sensei_ver}}/senseiplay800.2mg "$d/senseiplay800.2mg" {{sensei_sha}}
    [ -d "$d/src" ] || unzip -q -o "$d/ntpsources.zip" -d "$d/src"

# Apple IIGS System 6.0.4 disks used by the synthLAB disk and stock-banks -> vendor/system6/
fetch-system6:
    #!/usr/bin/env bash
    set -euo pipefail
    for e in {{s6_files}}; do
      n=${e%%:*}; {{fresh}} get "{{s6_url}}/$n.po" "{{s6}}/$n.po" "${e#*:}"
    done

# Reading only, nothing builds from them: a failed download warns instead of failing setup.
# DOC references are listed in docs/es5503-sources.txt (index: docs/es5503.md).
# Fetch reference docs: MIDI Synth ERS, synthLAB manual, DOC (ES5503) references -> vendor/docs/
fetch-docs:
    #!/usr/bin/env bash
    set -uo pipefail
    {{fresh}} get "{{ers_url}}" "{{vendor}}/docs/apda_midisynth_synthlab_ocr.pdf" {{ers_sha}} || echo "warning: skipped the MIDI Synth ERS PDF (download failed); the build doesn't need it"
    {{fresh}} get "{{manual_url}}" "{{vendor}}/docs/synthlab_usersmanual.pdf" {{manual_sha}} "{{wb}}/20260514232548id_/{{manual_url}}" || echo "warning: skipped the synthLAB manual PDF (download failed); the build doesn't need it"
    d="{{vendor}}/docs/es5503"
    grep -v '^#' docs/es5503-sources.txt | while read -r p sha url fallbacks; do
      [ -n "$p" ] || continue
      {{fresh}} get "$url" "$d/$p" "$sha" $fallbacks </dev/null || echo "warning: skipped DOC reference $p (download failed); the build doesn't need it"
    done
    # KEGS: just its DOC and mixer sources and licence out of the release zip
    z="$d/kegs/kegs.1.38.zip"
    [ ! -f "$z" ] || [ -f "$d/kegs/src/doc.c" ] || unzip -q -o -j "$z" kegs.1.38/src/doc.c kegs.1.38/src/sound.c kegs.1.38/doc/COPYING.txt -d "$d/kegs/src"

# GSSquared machine configs are generated into build/<game>/disks/<name>.gs2 by `gs2-config` (migs.gs2config),
# keeping the id/battery RAM GSSquared saves on quit. Battery RAM is patched so the IIgs
# boots straight from the right slot with the built-in 5.25" drives off (slot 6 = Your Card).
# speed: 1.024mhz | 2.8mhz | 7.159mhz | 14.3mhz | ludicrous. Default 7.159mhz (since 2026-11-11):
# an accelerated IIgs (2.8 MHz is stock), rather than ludicrous's unlimited speed.
emu_speed := "7.159mhz"
seed_bram := "config/emu/default-bram.hex"

# Write the GSSquared machine config for a BazFast HD image (the emulator recipes below)
_config cfg name disk speed:
    uv run gs2-config {{cfg}} --name "{{name}}" --speed {{speed}} \
      --card 7=bazfast3 --disk 7:1={{disk}} --startup-slot 7 --your-card 6 --your-card 7 --seed {{seed_bram}}

# (`_boot cfg name disk speed: (_config ...)` runs `_config` with these arguments first, then this
#  body. Arguments in `(...)` can be expressions, joined with `+`, like `out+"/disks/..."` below.)
# ... and boot it (normal priority, like every emulator recipe)
_boot cfg name disk speed: (_config cfg name disk speed)
    @[ -x "{{gs2}}" ] || { echo "no GSSquared for {{platform}}"; exit 1; }
    "{{gs2}}" "$PWD/{{cfg}}"

# (`speed=emu_speed` is a parameter with a default; `just emu 2.8mhz` overrides it. Inside the
#  recipe it's written `{{speed}}`.)
# From the NTP disk (`just disk`) on a BazFast card, in GSSquared:
# Boot the IIgs straight into SenseiPlay with our NinjaTrackerPlus songs
emu speed=emu_speed: fetch-gssquared disk (_boot out+"/disks/"+lowercase(prefix)+"-ntp.gs2" label+" NinjaTrackerPlus (SenseiPlay)" prefix+".NTP.PO" speed)

# (`testdisk songs modes=ntp_modes: extract fetch-ntp ...`: `songs` is required, `modes` defaults
#  to the variable ntp_modes. `extract fetch-ntp ...` are dependencies, run first. In the body,
#  `{{songs}}` and `{{modes}}` are replaced by the values, so `for m in {{modes}}` becomes a bash loop.)
# Builds from the current code into build/<game>/test/<variant>/ and build/<game>/disks/<prefix>.TEST.PO.
# The MODs are the full build's (ntpmod --only reads every song); no README, archives, previews
# or freshness stamps. Boot it with `just emu-test`.
# Quick test disk with only the songs named (sound ids: just testdisk "154 152" [variants])
testdisk songs modes=ntp_modes: extract fetch-ntp fetch-munt fetch-cp2
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    command -v php >/dev/null || { echo "php not found (see just doctor)"; exit 1; }
    t={{out}}/test; cp2="$PWD/{{cp2}}"; rm -rf "$t"
    for m in {{modes}}; do
      uv run ntpmod --game {{game}} {{out}}/extracted/midi/mt32/*.mid -o "$t/$m" --samples "$m" --only {{songs}} > "$t.$m.log" 2>&1 \
        || { cat "$t.$m.log"; exit 1; }
      mv "$t.$m.log" "$t/$m/build.log"; grep "^FAILED" "$t/$m/build.log" || true
      for f in "$t/$m"/*.mod; do
        [ -f "$f" ] || continue
        {{ntp_convert}} "$f" STREAM_FORBIDDEN > "${f%.mod}.log" || { echo "$f:"; cat "${f%.mod}.log"; exit 1; }
      done
      echo "$m: $(ls "$t/$m"/*.ntp 2>/dev/null | wc -l | tr -d ' ') songs (log: $t/$m/build.log)"
    done
    st="$PWD/$t/stage"; img="$PWD/{{out}}/disks/{{prefix}}.TEST.PO"; mkdir -p "$st" "{{out}}/disks"
    {{sensei_extract}}
    for m in {{modes}}; do
      d="$st/songs/$(echo $m | tr a-z- A-Z.)"; mkdir -p "$d"
      for f in "$t/$m"/*.ntp; do [ -f "$f" ] && cp "$f" "$d/$(basename "$f" .ntp | tr a-z A-Z).NTP#d50008"; done
    done
    {{fit_image}} "$img" {{prefix}}.TEST "$st" '{{p8_tree}} "$cp2" "$img" songs; "$cp2" add "$img" {{sensei_globs}}'
    rm -rf "$st"
    echo "test disk: {{out}}/disks/{{prefix}}.TEST.PO (just emu-test)"

# docs/es5503.md: a test song that steps a tone through every NTP volume, with a
# pilot tone as reference, on a SenseiPlay disk build/docsweep/DOCSWEEP.PO. Play it on a IIgs, record
# the line out, then: uv run doc-sweep-analyse REC.wav build/docsweep/DOCSWEEP.json --csv curve.csv
# A recording kept for the build goes in measurements/docsweep/ (see its README), with the step list.
# Not game-specific: no game data goes into it.
# DOC volume sweep disk, to measure a real IIgs (build/docsweep/DOCSWEEP.PO)
docsweep: fetch-ntp fetch-cp2
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    command -v php >/dev/null || { echo "php not found (see just doctor)"; exit 1; }
    d=build/docsweep; cp2="$PWD/{{cp2}}"; mkdir -p "$d"
    uv run doc-sweep "$d/DOCSWEEP.mod"
    {{ntp_convert}} "$d/DOCSWEEP.mod" STREAM_FORBIDDEN > "$d/DOCSWEEP.log" || { cat "$d/DOCSWEEP.log"; exit 1; }
    if {{has_openmpt}}; then
      ffmpeg -hide_banner -loglevel error -y -f libopenmpt -i "$d/DOCSWEEP.mod" -ac 2 -ar 44100 "$d/desktop.wav"
    fi
    st="$PWD/$d/stage"; img="$PWD/$d/DOCSWEEP.PO"; rm -rf "$st"; mkdir -p "$st/songs"
    {{sensei_extract}}
    cp "$d/DOCSWEEP.ntp" "$st/songs/DOCSWEEP.NTP#d50008"
    # a fixed 4 MB: Floppy Emu doesn't take the 1 MB image fit_image would make (user, 2026-11-15)
    rm -f "$img"; "$cp2" create-disk-image "$img" 4m prodos >/dev/null; "$cp2" rename "$img" : DOCSWEEP >/dev/null
    (cd "$st" && {{p8_tree}} "$cp2" "$img" songs && "$cp2" add "$img" {{sensei_globs}} >/dev/null)
    rm -rf "$st"
    echo "sweep disk: $d/DOCSWEEP.PO (just emu-docsweep)"

# Rewrites config/doc-volume.toml (the NTP option doc_volume = "measured" reads it), plus the measurements
# (build/docsweep/curve.csv) and a shareable HTML report (build/docsweep/doc-volume-curve.html).
# Run it by hand after a new measurement; the build doesn't.
# Rewrite config/doc-volume.toml (the real DOC's volume curve) from the recording in measurements/docsweep/
doc-curve:
    #!/usr/bin/env bash
    set -euo pipefail
    m=measurements/docsweep/2026-11-15-iigs-audio-animator; d=build/docsweep; mkdir -p $d
    uv run doc-sweep-analyse $m.flac $m.steps.json --csv $d/curve.csv --curve config/doc-volume.toml > $d/curve.txt
    uv run doc-sweep-report $d/curve.csv $d/doc-volume-curve.html > /dev/null
    git diff --stat -- config/doc-volume.toml || true
    echo "config/doc-volume.toml, $d/curve.csv, $d/doc-volume-curve.html"

# Boot the DOC volume sweep disk in GSSquared
emu-docsweep speed=emu_speed: fetch-gssquared docsweep (_boot "build/docsweep/docsweep.gs2" "DOC volume sweep (SenseiPlay)" "DOCSWEEP.PO" speed)

# One MP4 a song (picture + GSSquared's own sound), headless, nothing on screen or speakers (Linux + Wayland: cage,
# wf-recorder, ffmpeg; src/migs/emurecord.py) -> build/<game>/capture/<variant>/. Songs: numbers,
# default all. e.g. `just emu-record "150 154"`, `just emu-record "" inst-shared`. The recording
# runs at normal priority (the emulator must keep real time); the encodes after it at nice 10.
# Record songs as SenseiPlay plays them in GSSquared, one lossless .mkv each (build/<game>/capture/<variant>/)
emu-record songs="" variant="inst-per-song" speed=emu_speed: fetch-gssquared fetch-mcp disk
    uv run emu-record --game {{game}} --variant {{variant}} --speed {{speed}} --gs2 "{{gs2}}" {{songs}}

# Boot the test disk (`just testdisk`) like `just emu`
emu-test speed=emu_speed: fetch-gssquared _need-testdisk (_boot out+"/disks/"+lowercase(prefix)+"-test.gs2" label+" NTP test disk (SenseiPlay)" prefix+".TEST.PO" speed)

_need-testdisk:
    @[ -f "{{out}}/disks/{{prefix}}.TEST.PO" ] || { echo "no test disk: just testdisk \"<song ids>\""; exit 1; }

# (Shell idioms in the body: `$(...)` runs a command and substitutes its output; `for x in ...`
#  loops over the words; `IFS=: read -r a b c <<< "$x"` splits "a:b:c" into three variables;
#  `${opts//,/ }` replaces every comma with a space.)
# For each `per_song` profile in the game's midisynth.toml (src/migs/msbank.py).
# Per-song MIDI Synth banks and sequences -> build/<game>/seq/<profile>/
msbanks: extract fetch-munt
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    for pd in $(uv run python -I -c "import tomllib;c=tomllib.load(open('{{gconf}}/midisynth.toml','rb'));print(' '.join(f'{k}:{v[\"per_song\"]}:{\",\".join(\"--\" + o.replace(\"_\", \"-\") for o in (\"thin\", \"stereo\", \"keep_beating\", \"doc_volume\", \"real_levels\", \"rom_envelope\", \"stereo_render\", \"detuned\", \"dry\", \"rom_loops\", \"rom_attacks\", \"rom_oneshots\", \"rom_whole_loops\", \"rom_tails\", \"rom_quiet_layers\", \"rom_key_zones\", \"rom_loop_layers\", \"rom_median_velocity\", \"rom_release_tails\", \"share_layers\", \"share_chords\", \"drop_doubled\", \"pairs_together\") if v.get(o))}' for k,v in c['profiles'].items() if 'per_song' in v))"); do
      IFS=: read -r name design opts <<< "$pd"; opts=${opts//,/ }
      d={{out}}/seq/$name; rm -rf "$d"
      python3 -I src/migs/slotpool.py run -- uv run msbank --game {{game}} --design "$design" $opts {{out}}/extracted/midi/mt32/*.mid -o "$d" > "$d.log" 2>&1 || { cat "$d.log"; exit 1; }
      mv "$d.log" "$d/build.log"; uv run docmap --midisynth --game {{game}} "$d" | tail -1
      echo "$name ($design${opts:+ $opts}): $(ls "$d"/*.SEQ | wc -l | tr -d ' ') songs (log: $d/build.log)"
    done

# MSPLAY, the MIDI Synth player (src/iigs/msplay, Merlin32) -> build/msplay/MSPLAY (shared by every game)
msplay: fetch-merlin32
    @{{fresh}} run build/msplay/.inputs --out build/msplay/MSPLAY src/iigs/msplay {{merlin32}} -- just _build-msplay

_build-msplay:
    #!/usr/bin/env bash
    set -euo pipefail
    d=build/msplay; rm -rf "$d" && mkdir -p "$d" && cp src/iigs/msplay/*.s "$d/"
    m32="$PWD/{{merlin32}}"
    (cd "$d" && "$m32" -V . msplay.lnk.s > build.log 2>&1) || { grep -i error "$d/build.log" "$d"/error_output.txt 2>/dev/null | head; exit 1; }
    rm -f "$d"/*.s
    echo "$d/MSPLAY: $(wc -c < "$d/MSPLAY" | tr -d ' ') bytes"

# (In the bodies below, `x() { ...; }` and `typed() { ...; }` are bash functions, local to the
#  recipe, that name a repeated step; `cp2` is CiderPress II's path, and `"$cp2"` is quoted for spaces.)
# The least of System 6.0.4 that runs MIDI Synth, booting straight into
# MSPLAY (*:System:Start), with a folder per export profile (sequences, banks, waves) and the
# player's index (src/migs/msdisk.py). `just emu-ms` boots it.
# Build the MIDI Synth disk (MSPLAY), build/<game>/disks/<prefix>.MS.PO
msdisk: fetch-system6 fetch-cp2 msplay seq msbanks
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    cp2="$PWD/{{cp2}}"; img="$PWD/{{out}}/disks/{{prefix}}.MS.PO"; st="$PWD/{{out}}/disks/msstage"
    rm -rf "$st" "$img" && mkdir -p "$st"
    x() { "$cp2" extract --preserve=naps --overwrite --exdir="$1" "${@:2}" >/dev/null; }
    just _ms-system "$st"
    typed() {   # copy file $1 into dir $2 with its ProDOS type (NAPS suffix)
      case "$1" in *.SEQ) t=d50001;; *.BNK) t=d60001;; *.WAV) t=d80004;; *) return;; esac
      cp "$1" "$2/$(basename "$1")#$t"
    }
    for prof in $(uv run msdisk --game {{game}} --profiles); do
      IFS=: read -r name folder bnk wav <<< "$prof"; folder=$(echo "$folder" | tr a-z A-Z)
      d="$st/$folder"; mkdir -p "$d"
      for f in {{out}}/seq/$name/{{prefix}}[0-9]*.SEQ {{out}}/seq/$name/*.BNK {{out}}/seq/$name/*.WAV; do [ -f "$f" ] && typed "$f" "$d"; done
      for f in "{{vendor}}/synthlab/$bnk" "{{vendor}}/synthlab/$wav"; do [ -f "$f" ] && typed "$f" "$d"; done
    done
    uv run msdisk --game {{game}} "$st"
    {{fit_image}} "$img" {{prefix}}.MS "$st" '"$cp2" add "$img" *'
    rm -rf "$st"
    "$cp2" catalog "$img" | grep -E '^Disk|blocks free'

# The least of System 6.0.4 that runs MIDI Synth, booting into MSPLAY, staged into STAGE
_ms-system stage:
    #!/usr/bin/env bash
    set -euo pipefail
    cp2="$PWD/{{cp2}}"; st="{{stage}}"
    x() { "$cp2" extract --preserve=naps --overwrite --exdir="$1" "${@:2}" >/dev/null; }
    x "$st" "{{s6}}/System.Disk.po" ProDOS System/Start.GS.OS System/GS.OS System/GS.OS.Dev System/Error.Msg \
      System/FSTs/Pro.FST System/FSTs/Char.FST System/Drivers/AppleDisk3.5 System/Drivers/Console.Driver System/System.Setup/Tool.Setup System/System.Setup/Resource.Mgr \
      System/System.Setup/TS2 System/System.Setup/TS3
    x "$st" "{{s6}}/synthLAB.po" System/Tools/Tool035
    cp build/msplay/MSPLAY "$st/System/Start#b30000"

# src/migs/midisynth_voltest.py: a MIDI Synth disk that plays VOLTEST.SEQ,
# then GSSquared plays it and the DOC volume register is read per step.
# MIDI Synth volume experiment, on the emulated DOC
midisynth-voltest: fetch-system6 fetch-cp2 fetch-gssquared fetch-mcp msplay
    #!/usr/bin/env bash
    set -euo pipefail
    cp2="$PWD/{{cp2}}"; img="$PWD/{{out}}/disks/{{prefix}}.MSVOL.PO"; st="$PWD/{{out}}/disks/msvolstage"
    rm -rf "$st" "$img" && mkdir -p "$st/VOLTEST" "{{out}}/seq/voltest"
    just _ms-system "$st"
    uv run midisynth-voltest build -o {{out}}/seq/voltest
    for f in {{out}}/seq/voltest/*; do case "$f" in *.SEQ) t=d50001;; *.BNK) t=d60001;; *.WAV) t=d80004;; *) continue;; esac; cp "$f" "$st/VOLTEST/$(basename "$f")#$t"; done
    uv run msdisk --game {{game}} "$st"
    {{fit_image}} "$img" {{prefix}}.MSVOL "$st" '"$cp2" add "$img" *'
    rm -rf "$st"
    uv run gs2-config {{out}}/disks/{{lowercase(prefix)}}-msvol.gs2 --name "{{label}} MIDI Synth volume test" --speed {{emu_speed}} \
      --card 7=bazfast3 --disk 7:1={{prefix}}.MSVOL.PO --startup-slot 7 --your-card 6 --your-card 7 --seed {{seed_bram}}
    uv run midisynth-voltest run --config {{out}}/disks/{{lowercase(prefix)}}-msvol.gs2 --log {{out}}/seq/voltest/doc.jsonl

# src/migs/midisynth_osctest.py: when MIDI Synth runs a generator's two
# oscillators for each wavelist OscConfig.
# MIDI Synth OscConfig experiment, on the emulated DOC
midisynth-osctest: fetch-system6 fetch-cp2 fetch-gssquared fetch-mcp msplay
    #!/usr/bin/env bash
    set -euo pipefail
    cp2="$PWD/{{cp2}}"; img="$PWD/{{out}}/disks/{{prefix}}.MSOSC.PO"; st="$PWD/{{out}}/disks/msoscstage"
    rm -rf "$st" "$img" && mkdir -p "$st/OSCTEST" "{{out}}/seq/osctest"
    just _ms-system "$st"
    uv run midisynth-osctest build -o {{out}}/seq/osctest
    for f in {{out}}/seq/osctest/*; do case "$f" in *.SEQ) t=d50001;; *.BNK) t=d60001;; *.WAV) t=d80004;; *) continue;; esac; cp "$f" "$st/OSCTEST/$(basename "$f")#$t"; done
    uv run msdisk --game {{game}} "$st"
    {{fit_image}} "$img" {{prefix}}.MSOSC "$st" '"$cp2" add "$img" *'
    rm -rf "$st"
    uv run gs2-config {{out}}/disks/{{lowercase(prefix)}}-msosc.gs2 --name "{{label}} MIDI Synth OscConfig test" --speed {{emu_speed}} \
      --card 7=bazfast3 --disk 7:1={{prefix}}.MSOSC.PO --startup-slot 7 --your-card 6 --your-card 7 --seed {{seed_bram}}
    uv run midisynth-osctest run --config {{out}}/disks/{{lowercase(prefix)}}-msosc.gs2 --log {{out}}/seq/osctest/doc.jsonl

# src/migs/midisynth_keytest.py: keys below 36, TopKeys and low bass notes
# played from a song's bank.
# MIDI Synth key experiment (low keys, key ranges), on the emulated DOC
midisynth-keytest profile="hybrid-real" song="160": fetch-system6 fetch-cp2 fetch-gssquared fetch-mcp msplay
    #!/usr/bin/env bash
    set -euo pipefail
    cp2="$PWD/{{cp2}}"; img="$PWD/{{out}}/disks/{{prefix}}.MSKEY.PO"; st="$PWD/{{out}}/disks/mskeystage"
    rm -rf "$st" "$img" {{out}}/seq/keytest && mkdir -p "$st/KEYTEST"
    just _ms-system "$st"
    uv run midisynth-keytest --game {{game}} build --profile {{profile}} --song {{song}}
    for f in {{out}}/seq/keytest/*; do case "$f" in *.SEQ) t=d50001;; *.BNK) t=d60001;; *.WAV) t=d80004;; *) continue;; esac; cp "$f" "$st/KEYTEST/$(basename "$f")#$t"; done
    uv run msdisk --game {{game}} "$st"
    {{fit_image}} "$img" {{prefix}}.MSKEY "$st" '"$cp2" add "$img" *'
    rm -rf "$st"
    uv run gs2-config {{out}}/disks/{{lowercase(prefix)}}-mskey.gs2 --name "{{label}} MIDI Synth key test" --speed {{emu_speed}} \
      --card 7=bazfast3 --disk 7:1={{prefix}}.MSKEY.PO --startup-slot 7 --your-card 6 --your-card 7 --seed {{seed_bram}}
    uv run midisynth-keytest --game {{game}} run --profile {{profile}} --song {{song}} --config {{out}}/disks/{{lowercase(prefix)}}-mskey.gs2

# src/migs/midisynth_stealcheck.py: play songs of per-song MIDI Synth profiles
# (built by `just msbanks`) in GSSquared, sample the DOC, and report MIDI Synth's voice steals
# and release tails (sound ids: just midisynth-stealcheck "160 162" "pairs song")
# (the disk is built at low priority, the emulator runs at normal priority, as every emu recipe)
# Play songs in GSSquared and report MIDI Synth's voice steals (after `just msbanks`)
midisynth-stealcheck songs profiles="hybrid-real": fetch-gssquared fetch-mcp (_mssteal-disk songs profiles)
    uv run midisynth-stealcheck --game {{game}} run --config {{out}}/disks/{{lowercase(prefix)}}-mssteal.gs2 --songs {{songs}} --profiles {{profiles}}

_mssteal-disk songs profiles: fetch-system6 fetch-cp2 msplay
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    cp2="$PWD/{{cp2}}"; img="$PWD/{{out}}/disks/{{prefix}}.MSSTEAL.PO"; st="$PWD/{{out}}/disks/msstealstage"
    rm -rf "$st" "$img" && mkdir -p "$st"
    just _ms-system "$st"
    for prof in $(uv run msdisk --game {{game}} --profiles); do
      IFS=: read -r name folder bnk wav <<< "$prof"
      case " {{profiles}} " in *" $name "*) ;; *) continue;; esac
      d="$st/$(echo "$folder" | tr a-z A-Z)"; mkdir -p "$d"
      for s in {{songs}}; do
        for x in SEQ:d50001 BNK:d60001 WAV:d80004; do
          f={{out}}/seq/$name/{{prefix}}$s.${x%%:*}
          [ -f "$f" ] || { echo "$f missing: run just msbanks"; exit 1; }
          cp "$f" "$d/$(basename "$f")#${x#*:}"
        done
      done
    done
    uv run msdisk --game {{game}} "$st"
    {{fit_image}} "$img" {{prefix}}.MSSTEAL "$st" '"$cp2" add "$img" *'
    rm -rf "$st"
    uv run gs2-config {{out}}/disks/{{lowercase(prefix)}}-mssteal.gs2 --name "{{label}} MIDI Synth steal check" --speed {{emu_speed}} \
      --card 7=bazfast3 --disk 7:1={{prefix}}.MSSTEAL.PO --startup-slot 7 --your-card 6 --your-card 7 --seed {{seed_bram}}

# Boot the MIDI Synth disk in GSSquared (`just msdisk`)
emu-ms speed=emu_speed: fetch-gssquared msdisk
    uv run gs2-config {{out}}/disks/{{lowercase(prefix)}}-ms.gs2 --name "{{label}} MIDI Synth (MSPLAY)" --speed {{speed}} \
      --card 7=bazfast3 --disk 7:1={{prefix}}.MS.PO --startup-slot 7 --your-card 6 --your-card 7 --seed {{seed_bram}}
    @[ -x "{{gs2}}" ] || { echo "no GSSquared for {{platform}}"; exit 1; }
    "{{gs2}}" "$PWD/{{out}}/disks/{{lowercase(prefix)}}-ms.gs2"

# Experimental aside: boot System 6 + synthLAB with the MIDI Synth sequences (`just synthlab-disk`)
emu-synthlab speed=emu_speed: fetch-gssquared synthlab-disk (_boot out+"/disks/"+lowercase(prefix)+"-synthlab.gs2" label+" synthLAB (experimental, BazFast HD)" prefix+".SYNTHLAB.PO" speed)

# ProDOS 8 image for BazFast, sized to the smallest power of two that holds it (4 MB in 2026-11):
# SenseiPlay (its PRODOS + player) and our .NTP songs in /songs,
# one folder per build variant.
# Build the NinjaTrackerPlus disk, build/<game>/disks/<prefix>.NTP.PO
disk: ntp
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    songs=(); for m in {{ntp_modes}}; do songs+=({{out}}/ntp/$m/*.ntp); done
    v={{prefix}}.NTP
    {{fresh}} run {{out}}/disks/$v.inputs --out {{out}}/disks/$v.PO --out {{out}}/dist/$v.zip --out {{out}}/dist/$v.SHK \
      "${songs[@]}" "{{vendor}}/ntp/senseiplay800.2mg" {{gconf}}/disk/README.TXT py:src/migs/diskreadme.py "text:{{ntp_modes}}" -- just _disk

_disk:
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    cp2="$PWD/{{cp2}}"; img="$PWD/{{out}}/disks/{{prefix}}.NTP.PO"; st="$PWD/{{out}}/disks/ntpstage"
    rm -rf "$st" "$img" && mkdir -p "$st"
    {{sensei_extract}}
    {{ntp_folders}} "$st/songs"
    # what the variant folders are: the game's template, filled in from the staged songs
    # (count, file names, placeholders); ProDOS TXT, CR line ends
    r=$(uv run disk-readme --game {{game}} "$st/songs" "$st/README.lf"); echo "$r"
    ! LC_ALL=C grep -n '[^ -~]' "$st/README.lf" || { echo "{{gconf}}/disk/README.TXT: only printable 7-bit ASCII (no tabs, no accents or curly quotes)"; exit 1; }
    tr '\n' '\r' < "$st/README.lf" > "$st/README.TXT#040000"; rm "$st/README.lf"
    # songs first on the disk, so it's the first entry in SenseiPlay
    {{fit_image}} "$img" {{prefix}}.NTP "$st" '{{p8_tree}} "$cp2" "$img" songs; "$cp2" add "$img" README.TXT* {{sensei_globs}}'
    # the README names the placeholders p8_tree made (diskreadme.gap_names follows its rule)
    want=$(echo "$r" | sed -n 's/^placeholders: //p'); got=$("$cp2" list "$img" | sed -n 's/.*:\(GAP\.[0-9]*\)$/\1/p' | sort -u -t. -k2n | tr '\n' ' ' | sed 's/ $//')
    [ "${got:-none}" = "$want" ] || { echo "README names placeholders '$want', the image has '${got:-none}'"; exit 1; }
    rm -rf "$st"
    {{dist_pack}} "$img"
    "$cp2" catalog "$img" | head -12

# Render an MT-32 MIDI file to WAV with Munt (needs ROMs)
mt32-wav mid wav: fetch-munt
    {{nice}} "{{smf2wav}}" -m "{{roms}}" -f -r 1 --output-sample-format=1 -o "{{wav}}.float" "{{mid}}"
    {{nice}} uv run python -m migs.wavlimit "{{wav}}.float" "{{wav}}"; rm "{{wav}}.float"

# Render a General MIDI file to WAV with FluidSynth
gm-wav mid wav: fetch-soundfont
    {{nice}} fluidsynth -ni -F "{{wav}}" "{{sf2}}" "{{mid}}"

# Extract the MT-32 soundtrack: build/<game>/extracted/midi/{mt32,gm}/*.mid + .../extracted/patches/*.toml
extract:
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    [ -d "{{data}}" ] || { echo "no game data for {{game}} in '{{data}}' (see original files/README.md)"; exit 1; }
    {{fresh}} run {{out}}/extracted/.inputs --out {{out}}/extracted/midi/mt32 \
      "{{data}}" {{gconf}}/game.toml opt:{{gconf}}/song_names.toml py:src/migs/extract_music.py pyproject.toml uv.lock \
      -- uv run extract-music --game {{game}} "{{data}}" {{out}}/extracted

# Render every extracted song to WAV via both paths (build/<game>/extracted/wav/{mt32,gm}/)
render: extract fetch-munt fetch-soundfont
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    m={{out}}/extracted
    mkdir -p $m/wav/mt32 $m/wav/gm
    rm -f $m/wav/mt32/*.wav $m/wav/gm/*.wav      # names in song_names.toml rename the files
    # one song at a time is ~60 s of mostly waiting for single-threaded tools, so songs go through
    # xargs on all cores; each holds a build slot (slotpool.py), like the other heavy steps. The
    # per-song steps are a bash function exported to the nested bash (exporting functions works in
    # bash 3.2), with its inputs as exported variables; a failed song makes xargs (and this recipe) fail
    export m="$m" smf2wav="{{smf2wav}}" roms="{{roms}}" sf2="{{sf2}}"
    render_one() {
      local f=$1 n; n=$(basename "$f" .mid)
      # the steps are chained with && (not left to set -e, which bash ignores in a function that is
      # the left side of ||): any failure fails the song
      # float output (no clipping inside Munt), then only the too-loud songs are turned down
      "$smf2wav" --quiet -m "$roms" -f -r 1 --output-sample-format=1 -o "$m/wav/mt32/$n.float.wav" "$f" &&
        uv run python -m migs.wavlimit "$m/wav/mt32/$n.float.wav" "$m/wav/mt32/$n.wav" &&
        rm "$m/wav/mt32/$n.float.wav" &&
        fluidsynth -ni -q -F "$m/wav/gm/$n.wav" "$sf2" "$m/midi/gm/$n.mid" >/dev/null
    }
    export -f render_one
    # (a failing song is named here: the output of the parallel steps is interleaved)
    find "$m/midi/mt32" -name '*.mid' -print0 | xargs -0 -P {{num_cpus()}} -I{} \
      python3 -I src/migs/slotpool.py run -- bash -c 'render_one "$1" || { echo "render failed: $1" >&2; exit 1; }' _ {}
    ls $m/wav/*/ | head -50

# Stock synthLAB banks/waves/sample sequences, extracted from System 6.0.4's synthLAB disk
stock-banks: fetch-cp2 fetch-system6
    #!/usr/bin/env bash
    set -euo pipefail
    d="{{vendor}}/synthlab"; [ -f "$d/COMBO.BNK" ] && exit 0
    rm -rf "$d.tmp" && mkdir -p "$d.tmp" "$d"
    "$PWD/{{cp2}}" extract --exdir="$d.tmp" "{{s6}}/synthLAB.po" SEQ.AND.INSTR >/dev/null
    for f in "$d.tmp"/Seq.and.Instr/*; do cp "$f" "$d/$(basename "$f" | tr a-z A-Z)"; done
    rm -rf "$d.tmp"; ls "$d"

# Only the songs' own sequences are replaced: seq/stock/ also holds the drum auditions
# (AUDITnn.SEQ, `midisynth-drum-audition`) and seq/shared-bank/ the bank.
# Convert the MIDI files to MIDI Synth sequences, per export profile (build/<game>/seq/<profile>/)
seq: stock-banks mt32bank
    rm -f {{out}}/seq/stock/{{prefix}}[0-9]*.SEQ && {{nice}} uv run mid2seq --game {{game}} {{out}}/extracted/midi/gm/*.mid -p stock -o {{out}}/seq/stock -b "{{vendor}}/synthlab"
    rm -f {{out}}/seq/shared-bank/{{prefix}}[0-9]*.SEQ && {{nice}} uv run mid2seq --game {{game}} {{out}}/extracted/midi/mt32/*.mid -p shared-bank -o {{out}}/seq/shared-bank -b {{out}}/seq/shared-bank

# Sample the MT-32 (Munt) into the game's bank (MI1) per its mt32sounds.toml -> build/<game>/seq/shared-bank/MI1.{BNK,WAV,map.toml}
mt32bank: extract fetch-munt
    {{nice}} uv run mt32bank --game {{game}} {{out}}/extracted/midi/mt32/*.mid -o {{out}}/seq/shared-bank
    {{nice}} uv run docmap --midisynth --game {{game}} {{out}}/seq/shared-bank

# Estimated MIDI Synth voice pressure per sequence (voices free only when envelopes reach 0)
midisynth-voices: seq
    @echo "== stock"; uv run midisynth-voices {{out}}/seq/stock/{{prefix}}*.SEQ -b "{{vendor}}/synthlab"
    @echo "== shared-bank";  uv run midisynth-voices {{out}}/seq/shared-bank/{{prefix}}*.SEQ -b {{out}}/seq/shared-bank

# One folder per variant (default all of the game's), with previews in wav/ (as the DOC plays them) and
# wav-desktop/ (libopenmpt, if ffmpeg has it). Config: the game's ntp.toml.
# MT-32 MIDI -> ProTracker MODs within NinjaTrackerPlus limits, plus previews (build/<game>/ntp/<variant>/)
ntpmod modes=ntp_modes: extract fetch-ntp fetch-munt
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    # variants build concurrently, each only if what it reads changed (logs in build/<game>/ntp/<mode>.log)
    # (the build recipe's own text counts too: changing how it runs rebuilds)
    n={{out}}/ntp; mkdir -p $n; pids=(); recipe=$(just --show _ntpmod-one)
    for m in {{modes}}; do
      {{fresh}} run "$n/$m/.inputs" {{ntp_inputs}} "text:$m" "text:$recipe" -- just _ntpmod-one "$m" > "$n/$m.log.new" 2>&1 & pids+=($!)
    done
    fail=0; for p in "${pids[@]}"; do wait "$p" || fail=1; done
    # a variant that was up to date keeps the log of the build that made it
    for m in {{modes}}; do
      if [ "$(cat "$n/$m.log.new")" = "$n/$m: up to date" ] && [ -f "$n/$m.log" ]; then
        echo "== samples: $m: up to date (its build log: $n/$m.log)"; rm "$n/$m.log.new"
      else
        mv "$n/$m.log.new" "$n/$m.log"; echo "== samples: $m"; cat "$n/$m.log"
      fi
    done
    exit $fail

# One variant's MODs and their previews (all cores)
_ntpmod-one mode:
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    d="{{out}}/ntp/{{mode}}"; rm -rf "$d" && mkdir -p "$d/wav"
    uv run ntpmod --game {{game}} {{out}}/extracted/midi/mt32/*.mid -o "$d" --samples "{{mode}}"
    # previews as the IIgs's DOC plays them (migs.docrender: no interpolation, the measured volume curve)
    # (each step runs holding one build slot, so the previews of one variant don't pile on top of
    # the songs another is still building: src/migs/slotpool.py, stdlib only; xargs just keeps the queue)
    ls $d/*.mod | xargs -P {{num_cpus()}} -n 4 python3 -I src/migs/slotpool.py run -- uv run docrender -o "$d/wav"
    echo "previews: $d/wav/ (as the DOC plays them)"
    # and as a desktop player smooths them (libopenmpt: interpolated, linear volume), if ffmpeg has it
    # (not grep -q: it exits at the first match, ffmpeg dies of SIGPIPE, and pipefail fails the test)
    if {{has_openmpt}}; then
      mkdir -p "$d/wav-desktop"
      ls $d/*.mod | xargs -P {{num_cpus()}} -I{} python3 -I src/migs/slotpool.py run -- sh -c \
        'ffmpeg -hide_banner -loglevel error -y -f libopenmpt -i "$1" -ac 2 -ar 44100 "$2/wav-desktop/$(basename "$1" .mod).wav"' _ {} "$d"
      echo "desktop previews: $d/wav-desktop/"
    fi

# Rebuild the MODs even if their inputs are unchanged (so does `just clean`)
ntpmod-force modes=ntp_modes:
    for m in {{modes}}; do rm -f "{{out}}/ntp/$m/.inputs"; done
    just ntpmod "{{modes}}"

# Attack detection + loop-construction candidates measured on the MT-32 sample set: report.md, wav/,
# plots/. Not part of the build. docs/sample-construction.md
# Loop lab (research): compare attack and loop construction -> build/<game>/looplab/
looplab mode="shared": fetch-ntp fetch-munt
    {{nice}} uv run --group lab looplab --game {{game}} {{out}}/extracted/midi/mt32/*.mid --samples "{{mode}}"

# Needs php-cli. Streaming forbidden: everything in DOC RAM.
# Also maps each variant's DOC RAM, song by song: build/<game>/ntp/<variant>/docram.html (src/migs/docmap.py).
# Converts only MODs newer than their .ntp (ntpmod rewrites a mode's folder when it rebuilds it).
# MOD -> .NTP with Ninjaforce's converter, plus each variant's DOC RAM map (docram.html)
ntp modes=ntp_modes: (ntpmod modes)
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    command -v php >/dev/null || { echo "php not found (see just doctor)"; exit 1; }
    for m in {{modes}}; do
      # all cores; a failed conversion prints its log and stops the batch (xargs exit 255)
      ls {{out}}/ntp/$m/*.mod | xargs -P {{num_cpus()}} -I{} sh -c \
        '[ "${2%.mod}.ntp" -nt "$2" ] && exit 0; php "$1" "$2" STREAM_FORBIDDEN > "${2%.mod}.log" || { echo "$2:"; cat "${2%.mod}.log"; exit 255; }' \
        _ "{{vendor}}/ntp/src/ntpconverter.php" {}
      echo "$m: $(ls {{out}}/ntp/$m/*.ntp | wc -l) .NTP files in {{out}}/ntp/$m/"
      case "$m" in *shared*)      # resident bank: identical instruments + samples in every song
        uv run ntpcheck --shared {{out}}/ntp/$m/*.ntp | tail -1;; esac
      # each song's DOC RAM as a treemap, from the converter logs (docs/ninjatrackerplus.md, "Converter rules")
      uv run docmap --game {{game}} {{out}}/ntp/$m
    done

# Tuning experiment bank/sequence (build/<game>/seq/tune/TUNE.*, for the synthLAB disk), see src/migs/midisynth_tunetest.py
midisynth-tunetest:
    uv run midisynth-tunetest -o {{out}}/seq/tune

# Boot the NTP disk and sample the DOC oscillators to build/<game>/disks/docscope.jsonl while you play something
docscope seconds="240": fetch-gssquared fetch-mcp disk (_config out+"/disks/"+lowercase(prefix)+"-ntp.gs2" label+" NinjaTrackerPlus (SenseiPlay)" prefix+".NTP.PO" emu_speed)
    uv run gs2-docscope --config {{out}}/disks/{{lowercase(prefix)}}-ntp.gs2 --seconds {{seconds}} --log {{out}}/disks/docscope.jsonl

# Drum-kit audition sequences (build/<game>/seq/stock/AUDITnn.SEQ + .txt key tables) for the default bank's kits
midisynth-drum-audition: stock-banks
    uv run midisynth-audition "{{vendor}}/synthlab/COMBO.BNK" 0 --wave "{{vendor}}/synthlab/COMBO.WAV" -o {{out}}/seq/stock --lo 28 --hi 100
    uv run midisynth-audition "{{vendor}}/synthlab/COMBO.BNK" 9 --wave "{{vendor}}/synthlab/COMBO.WAV" -o {{out}}/seq/stock --lo 28 --hi 100

# Experimental aside (MIDI Synth): a ProDOS hard disk image for BazFast, sized like `disk`
# (build/<game>/disks/<prefix>.SYNTHLAB.PO, volume /<prefix>.SYNTHLAB): System 6.0.4 merged from the
# boot disk + SystemTools1 (Finder, CDevs, DAs, FSTs, tools, fonts; not its SCSI/printer
# drivers) + SystemTools3 (sounds, fonts), Tool035, and /synthLAB with a folder per export
# profile (Stock, ...), the tuning test (Tune), and /SenseiPlay with our NTP songs (/SenseiPlay/<prefix>).
# Experimental aside: build the synthLAB disk, build/<game>/disks/<prefix>.SYNTHLAB.PO
synthlab-disk: fetch-system6 seq midisynth-drum-audition midisynth-tunetest
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    shopt -s extglob                       # !(SenseiPlay) below
    cp2="$PWD/{{cp2}}"; img="$PWD/{{out}}/disks/{{prefix}}.SYNTHLAB.PO"; st="$PWD/{{out}}/disks/synthlabstage"
    rm -rf "$st" "$img" && mkdir -p "$st/synthLAB"
    x() { "$cp2" extract --preserve=naps --overwrite --exdir="$1" "${@:2}" >/dev/null; }
    x "$st" "{{s6}}/System.Disk.po"
    x "$st" "{{s6}}/SystemTools1.po" System/Finder System/CDevs System/Desk.Accs System/FSTs System/Tools System/Fonts Icons
    x "$st" "{{s6}}/SystemTools3.po" System
    x "$st" "{{s6}}/synthLAB.po" System/Tools/Tool035
    x "$st/synthLAB" "{{s6}}/synthLAB.po" synthLAB Icons Reference
    # A folder per export profile (sequences + the banks they reference) and the tuning test
    typed() {   # copy file $1 into dir $2 with its ProDOS type (NAPS suffix)
      case "$1" in *.SEQ) t=d50001;; *.BNK) t=d60001;; *.WAV) t=d80004;; *) return;; esac
      cp "$1" "$2/$(basename "$1")#$t"
    }
    for prof in $(uv run msdisk --game {{game}} --profiles); do
      IFS=: read -r name folder bnk wav <<< "$prof"
      d="$st/synthLAB/$folder"; mkdir -p "$d"
      for f in {{out}}/seq/$name/*.SEQ; do typed "$f" "$d"; done
      for f in "{{vendor}}/synthlab/$bnk" "{{vendor}}/synthlab/$wav" {{out}}/seq/$name/*.BNK {{out}}/seq/$name/*.WAV; do
        [ -f "$f" ] && typed "$f" "$d"
      done
    done
    mkdir -p "$st/synthLAB/Tune"; for f in {{out}}/seq/tune/*; do typed "$f" "$st/synthLAB/Tune"; done
    # NinjaTrackerPlus: SenseiPlay (ProDOS 8 player) + our songs, if `just ntp` has run
    if ls {{out}}/ntp/*/*.ntp >/dev/null 2>&1; then
      mkdir -p "$st/SenseiPlay"
      x "$st/SenseiPlay" "{{vendor}}/ntp/senseiplay800.2mg" sensei.system ntpplayer dgr.radio.dgr
      {{ntp_folders}} "$st/SenseiPlay/{{prefix}}"
    fi
    # /SenseiPlay goes in folder by folder in sorted order (p8_tree)
    {{fit_image}} "$img" {{prefix}}.SYNTHLAB "$st" '"$cp2" add "$img" !(SenseiPlay); if [ -d SenseiPlay ]; then {{p8_tree}} "$cp2" "$img" SenseiPlay; fi'
    rm -rf "$st"
    {{dist_pack}} "$img"
    "$cp2" catalog "$img" | grep -E '^Disk|blocks free'
    "$cp2" list "$img" | grep -c . | sed 's/^/files: /'

# Without the game data: CiderPress II makes
# a ProDOS image and lists a file on it, Munt's smf2wav starts, GSSquared and gs2-mcp are
# there where they have a build. (`just test` covers PHP and the NTP converter.)
# Check that the fetched tools run on this machine
smoke: fetch-cp2 fetch-munt fetch-merlin32 fetch-gssquared fetch-mcp
    #!/usr/bin/env bash
    set -euo pipefail
    t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
    cp2="$PWD/{{cp2}}"
    "$cp2" create-disk-image "$t/t.po" 140k prodos >/dev/null
    echo hello > "$t/HELLO"; (cd "$t" && "$cp2" add t.po HELLO >/dev/null)
    "$cp2" list "$t/t.po" | grep -q HELLO && echo "CiderPress II: OK ($("$cp2" version | head -1))"
    "{{smf2wav}}" --help 2>&1 | grep -q "Munt" && echo "Munt smf2wav: OK"
    m32="$PWD/{{merlin32}}"; printf ' rel\n xc\n xc\nmain rtl\n' > "$t/t.s"; printf ' dsk T\n typ $B3\n asm t.s\n sna main\n' > "$t/l.s"
    (cd "$t" && "$m32" . l.s >/dev/null) && [ -s "$t/T" ] && echo "Merlin32: OK"
    if [ -x "{{gs2}}" ]; then echo "GSSquared: present"; else echo "GSSquared: none for {{platform}}"; fi
    if [ -x "{{vendor}}/bin/gs2-mcp" ]; then echo "gs2-mcp: present"; else echo "gs2-mcp: none for {{platform}}"; fi

# Catches what works here only because vendor/ and build/ already exist: in a clean clone of
# HEAD (committed work only) with your original files linked in, run `just setup`, the tests,
# then `target` twice; the second run must rewrite nothing.
# Build from scratch in build/selftest/ to check a fresh checkout works
selftest target="disk":
    #!/usr/bin/env bash
    set -euo pipefail
    {{lowprio}}
    [ -z "$(git status --porcelain)" ] || echo "note: uncommitted changes are not part of the self-test"
    d="$PWD/build/selftest"; rm -rf "$d"
    git clone -q . "$d"
    for f in "original files"/*; do [ "$f" = "original files/README.md" ] || ln -s "$PWD/$f" "$d/$f"; done
    cd "$d"
    just setup                  # one command per line: `set -e` ignores failures inside a && chain
    just test -q
    just {{target}}
    touch .mark
    just {{target}}
    changed=$(find build vendor -type f -newer .mark ! -name '*.log')
    [ -z "$changed" ] || { echo "selftest: the second run rewrote:"; echo "$changed"; exit 1; }
    echo "selftest: OK ($d)"

# Run the unit tests
test *args:
    uv run pytest {{args}}

# Remove generated output (build/), keeping the slow Munt render cache (build/cache/)
clean:
    #!/usr/bin/env bash
    set -euo pipefail
    [ -d build ] || exit 0
    find build -mindepth 1 -maxdepth 1 ! -name cache -exec rm -rf {} +
    echo "build/ cleaned (kept build/cache/)"

# Remove all of build/, including the Munt render cache (re-rendering needs the MT-32 ROMs)
clean-all:
    rm -rf build
