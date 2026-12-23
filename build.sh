#!/usr/bin/env bash
# MotorStorm for PS5: builds eboot.bin from the user's own disc image. Runs on Ubuntu 24.04 (WSL works). Nothing from the game is in this repository.
#
#   ./build.sh packages                 what apt has to install (needs root)
#   ./build.sh deps                     fetches and builds the pinned tools: toolkit, PS5 SDK, Vulkan driver, glslang, FFmpeg
#   ./build.sh game <game.iso>          copies the files out of a decrypted image of the US disc, BCUS98137
#   ./build.sh lift <EBOOT.elf>         translates the game's program; EBOOT.elf comes from:  rpcs3 --decrypt EBOOT.BIN
#   ./build.sh compile                  compiles and links  -> $WORK/eboot.bin
#   ./build.sh package [RPCS3 folder]   puts the app together -> $WORK/dist
#
# WORK (default ./work) holds everything that is made: about 25 GB. $WORK/game, ppu*, spu* and dist hold the game's data or its translated program.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd); WORK=$(realpath -m "${WORK:-$here/work}"); JOBS=${JOBS:-$(nproc)}
export PATH=/usr/lib/llvm-18/bin:$PATH
KIT=$WORK/deps/ps3recomp VK=$WORK/deps/PS5_Vulkan SDK=$WORK/deps/PS5_Vulkan/.deps/native/ps5-payload-sdk GL=$WORK/deps/glslang-ps5 FF=$WORK/deps/ffmpeg-ps5
KIT_REV=e85647a33ce5f9391788f0e3f52ab395a7fe6a89 VK_REV=7f492b4c6f67a4e8c8c67a4272cfeef22abea9cc MESA_REV=1ba9874f478657ccf6da72ce55f0260164cc0bd0 SDK_REV=b83202be73e930050e00de0f1b4d9ec46c0391bf GL_TAG=15.1.0
FF_SHA=8684f4b00f94b85461884c3719382f1261f0d9eb3d59640a1f4ac0873616f968
say() { printf '[%s] %s\n' "$(date +%T)" "$*"; }
die() { echo "$*" >&2; exit 1; }
quiet() { local log=$WORK/logs/$1.log; shift; mkdir -p "$WORK/logs"; "$@" > "$log" 2>&1 || { tail -n 30 "$log" >&2; die "failed, the whole log is $log"; }; }
pin() { # <folder> <url> <commit>
    [ "$(git -C "$1" rev-parse HEAD 2>/dev/null || true)" = "$3" ] && return; rm -rf "$1"; git init -q "$1"; git -C "$1" remote add origin "$2"; git -C "$1" -c advice.detachedHead=false fetch -q --depth 1 origin "$3"; git -C "$1" -c advice.detachedHead=false checkout -q FETCH_HEAD; }

packages() { apt-get install -y --no-install-recommends clang-18 lld-18 llvm-18 llvm-18-dev git wget curl unzip xz-utils make cmake ninja-build python3 python3-venv python3-mako python3-yaml bison flex pkg-config glslang-tools zlib1g-dev rsync; }

deps() {
    mkdir -p "$WORK/deps"
    say "toolkit"; if ! [ -f "$KIT/.ms-patched" ]; then pin "$KIT" https://github.com/sp00nznet/ps3recomp.git $KIT_REV; git -C "$KIT" apply --whitespace=nowarn "$here/toolkit/ps3recomp.patch"; touch "$KIT/.ms-patched"; fi
    say "PS5 SDK and Vulkan driver"; pin "$VK" https://github.com/mihawk-99/PS5_Vulkan.git $VK_REV; pin "$WORK/deps/PS5_PayloadSDK" https://github.com/mihawk-99/PS5_PayloadSDK.git $SDK_REV
    find "$VK/tools" "$VK/tooling" -type f \( -name '*.sh' -o -name 'prospero*' -o -path '*/radv/*' \) -exec chmod +x {} +   # some come without the mark
    [ -x "$SDK/bin/prospero-lld" ] || quiet sdk "$VK/tools/setup-native-dependencies.sh"
    if ! [ -f "$VK/.deps/native/radv-release/lib/libvulkan_radeon.ps5.a" ]; then
        pin "$WORK/deps/PS5_Mesa" https://github.com/mihawk-99/PS5_Mesa.git $MESA_REV
        [ -x "$WORK/deps/venv/bin/meson" ] || { python3 -m venv --system-site-packages "$WORK/deps/venv"; quiet meson "$WORK/deps/venv/bin/pip" install 'meson>=1.6,<1.10'; }
        MESON=$WORK/deps/venv/bin/meson quiet radv bash -c "cd '$VK' && tools/build-radv.sh release"; fi
    [ -f "$VK/build/host/ps5-native-tool" ] || { quiet libc bash "$VK/tools/rebuild-libc.sh"; mkdir -p "$VK/build/host"; cp "$VK/build/runtime-shim/ps5-native-tool" "$VK/build/host/"; }
    say "glslang"; if ! [ -d "$GL" ]; then rm -rf "$WORK/deps/glslang"; git clone -q --depth 1 -b $GL_TAG -c advice.detachedHead=false https://github.com/KhronosGroup/glslang.git "$WORK/deps/glslang"
        PS5_PAYLOAD_SDK=$SDK quiet glslang-cfg cmake -S "$WORK/deps/glslang" -B "$WORK/deps/glslang/b" -G Ninja -DCMAKE_TOOLCHAIN_FILE="$SDK/toolchain/prospero.cmake" -DCMAKE_BUILD_TYPE=Release -DENABLE_GLSLANG_BINARIES=OFF -DGLSLANG_TESTS=OFF -DENABLE_OPT=OFF -DBUILD_SHARED_LIBS=OFF -DENABLE_HLSL=ON
        PS5_PAYLOAD_SDK=$SDK quiet glslang cmake --build "$WORK/deps/glslang/b" -j "$JOBS"; cmake --install "$WORK/deps/glslang/b" --prefix "$GL" > /dev/null; fi
    say "FFmpeg (MPEG-2 only, for the videos)"; [ -f "$FF/lib/libavcodec.a" ] || ffmpeg
    say "deps ready"; }

ffmpeg() {
    local t=$WORK/deps/ffmpeg-6.1.1.tar.xz; [ -f "$t" ] || wget -q -O "$t" https://ffmpeg.org/releases/ffmpeg-6.1.1.tar.xz; echo "$FF_SHA  $t" | sha256sum -c --quiet || die "the FFmpeg download is not the expected file"
    rm -rf "$WORK/deps/ffmpeg-6.1.1"; tar -xJf "$t" -C "$WORK/deps"
    # the SDK's compiler script without the llvm-config call it makes every time (configure runs it hundreds of times)
    cat > "$WORK/deps/ffcc.sh" <<W
#!/bin/bash
L="$SDK/target/lib/crt1.o -lc -lkernel_web -lSceLibcInternal -lSceNet"; T=""
for a in "\$@"; do case "\$a" in -c|-E|-S|-M|-MM) L="";; -nostdlib|-nodefaultlibs) L="";; -*) ;; *) T=1;; esac; done
[ -z "\$T" ] && L=""
exec $SDK/bin/clang --start-no-unused-arguments -target x86_64-sie-ps5 -fvisibility-nodllstorageclass=default -isysroot $SDK -isystem $SDK/target/include -L $SDK/target/lib -fno-stack-protector -fno-plt -femulated-tls -fdenormal-fp-math=ieee --end-no-unused-arguments "\$@" --start-no-unused-arguments --sysroot $SDK \$L --end-no-unused-arguments
W
    chmod +x "$WORK/deps/ffcc.sh"
    (cd "$WORK/deps/ffmpeg-6.1.1"; export PATH=$SDK/bin:$PATH
     quiet ffmpeg-cfg ./configure --prefix="$FF" --enable-cross-compile --target-os=freebsd --arch=x86_64 --cc="$WORK/deps/ffcc.sh" --ar="$SDK/bin/prospero-ar" --ranlib="$SDK/bin/prospero-ranlib" --nm="$SDK/bin/prospero-nm" --strip="$SDK/bin/prospero-strip" \
        --disable-everything --enable-decoder=mpeg2video,mpeg1video --enable-parser=mpegvideo --disable-programs --disable-doc --disable-avdevice --disable-avformat --disable-swresample --disable-swscale --disable-avfilter --disable-network --disable-x86asm --disable-debug --enable-static --disable-shared --pkg-config=false
     quiet ffmpeg make -j "$JOBS"; quiet ffmpeg-install make install); }

game() { [ -f "${1:-}" ] || die "usage: ./build.sh game <game.iso>"; python3 "$here/lift/disc.py" unpack "$1" "$WORK/game"; say "next: decrypt $WORK/game/PS3_GAME/USRDIR/EBOOT.BIN with RPCS3 (rpcs3 --decrypt EBOOT.BIN)"; }

lift() { [ -f "${1:-}" ] || die "usage: ./build.sh lift <EBOOT.elf>"; cmp -s "$1" "$WORK/EBOOT.elf" || cp "$1" "$WORK/EBOOT.elf"; python3 "$here/lift/lift.py" "$KIT" "$WORK/EBOOT.elf" "$WORK/game/PS3_GAME/USRDIR" "$WORK"; }

compile() {
    [ -f "$WORK/ppu/ms_regs_rt.cpp" ] || die "run ./build.sh lift first"; export PS5_PAYLOAD_SDK=$SDK; local H=$KIT/runtime/platform/ps5_compat.h B=$WORK/build F
    F="-include $H -march=znver2 -ffp-contract=off"
    if [ -f "$here/profile/race.proftext.xz" ]; then   # how often each function runs in a race
        xz -dc "$here/profile/race.proftext.xz" > "$WORK/race.proftext"; llvm-profdata merge -o "$WORK/race.profdata.new" "$WORK/race.proftext"; rm "$WORK/race.proftext"
        cmp -s "$WORK/race.profdata.new" "$WORK/race.profdata" || mv "$WORK/race.profdata.new" "$WORK/race.profdata"
        F="$F -fprofile-instr-use=$WORK/race.profdata -Wno-profile-instr-unprofiled -Wno-profile-instr-out-of-date"; fi
    [ -f "$B/build.ninja" ] || quiet cmake "$SDK/bin/prospero-cmake" -S "$here/project" -B "$B" -G Ninja -DCMAKE_BUILD_TYPE=Release -DPS3RECOMP_DIR="$KIT" -DRECOMP_DIR="$WORK/ppu" -DSPU_DIR="$WORK/spu" \
        -DPS3RECOMP_NO_SDL2=ON -DPS3RECOMP_RSX_VULKAN=ON -DPS3RECOMP_BUILD_TESTS=OFF -DPS3RECOMP_ATRAC_LGPL=ON -DPS3RECOMP_FFMPEG_RUNTIME=ON -DPS3RECOMP_FFMPEG_INCLUDE_DIR="$FF/include" -DPS3RECOMP_VULKAN_INCLUDE_DIR="$VK/.deps/native/radv-release/include" \
        -Dglslang_DIR="$GL/lib/cmake/glslang" -DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=BOTH "-DCMAKE_C_FLAGS=$F" "-DCMAKE_CXX_FLAGS=$F" "-DCMAKE_C_FLAGS_RELEASE=-O2 -DNDEBUG" "-DCMAKE_CXX_FLAGS_RELEASE=-O2 -DNDEBUG"
    say "compiling (the toolkit's own last link step can't work for a PS5 and is ignored)"; ninja -C "$B" -j "$JOBS" -k 0 > "$WORK/logs/compile.log" 2>&1 || true
    if grep -E '(^|[^a-z])error:' "$WORK/logs/compile.log" | grep -vE 'undefined|ld\.lld|prospero-lld|linker command' | head -n 20 | grep .; then die "compile errors, see $WORK/logs/compile.log"; fi
    link; }

link() {
    local L=$WORK/link T=$VK/build/host/ps5-native-tool N=$VK/tooling/native B=$WORK/build f n so; rm -rf "$L"; mkdir -p "$L/o" "$L/stubs"
    cc() { PS5_PAYLOAD_SDK=$SDK sh "$VK/tooling/prospero-clang18" "$@"; }
    cc -std=c++20 -O2 -Wall -fno-exceptions -fno-rtti -c "$here/port/ms_ps5_host.cpp" -o "$L/host.o"; cc -x c -std=gnu17 -O2 -Wall -c "$here/port/ms_tls.c" -o "$L/tls.o"
    for f in app_crt app_cpp_runtime; do cc -std=c++20 -O2 -fno-exceptions -fno-rtti -ffunction-sections -fdata-sections -c "$N/$f.cpp" -o "$L/$f.o"; done
    stub() { cc -std=c11 -O2 -fPIC -c "$VK/vendor/ps5/sdk/stubs/$2" -o "$L/$1_stub.o"; "$SDK/bin/prospero-lld" --shared -soname "$1.prx" -o "$L/stubs/$1.so" "$L/$1_stub.o"; }
    stub libSceAgc agc_canary_link_stub.c; stub libSceAgcDriver agc_driver_canary_link_stub.c
    # every thread start of the game goes through the host layer (its stacks don't fit an app's ordinary memory)
    while read -r f; do n=$(echo "$f" | md5sum | cut -c1-10)_$(basename "$f")
        case $f in */project/main.cpp.o|*MyGameRecomp.dir/main.cpp.o) llvm-objcopy --redefine-sym main=ms_game_main --redefine-sym pthread_create=ms_pthread_create "$f" "$L/o/$n";;
        *) if llvm-nm -u "$f" | grep -w pthread_create > /dev/null; then llvm-objcopy --redefine-sym pthread_create=ms_pthread_create "$f" "$L/o/$n"; else ln -s "$f" "$L/o/$n"; fi;; esac
    done < <(find "$B/CMakeFiles/MyGameRecomp.dir" -name '*.o' | sort)
    llvm-objcopy --redefine-sym pthread_create=ms_pthread_create "$B/ps3recomp_sdk/libps3recomp_runtime.a" "$L/librt.a"; llvm-objcopy --redefine-sym __wrap_pthread_create=ps5plat_pthread_create "$SDK/target/lib/libps5platform.a" "$L/plat.a"
    printf '"%s"\n' "$L"/o/* > "$L/objs.rsp"; printf '{ local: isatty; pathconf; };\n' > "$L/extra.map"
    source "$VK/tools/radv-link.sh"; radv_link_recipe "$VK" "$SDK" "$VK/.deps/native/radv-release/lib/libvulkan_radeon.ps5.a"
    for n in "${!radv_link_inputs[@]}"; do [ "${radv_link_inputs[$n]}" != "$SDK/target/lib/libps5platform.a" ] || radv_link_inputs[$n]=$L/plat.a; done
    say "linking $(wc -l < "$L/objs.rsp") objects"
    quiet link "$SDK/bin/prospero-lld" "${radv_linker_script[@]}" --eh-frame-hdr --no-dynamic-linker -z nodynamic-undefined-weak "${radv_link_flags[@]}" --defsym=isatty=ms_isatty --defsym=pathconf=ms_pathconf --version-script "$L/extra.map" --version-script "$N/app-symbols.map" --exclude-libs=ALL --error-limit=0 -e _start -o "$L/pie.elf" \
        "$L/app_crt.o" "$L/app_cpp_runtime.o" "$L/host.o" "$L/tls.o" @"$L/objs.rsp" --start-group "$L/librt.a" "$FF/lib/libavcodec.a" "$FF/lib/libavutil.a" "$GL/lib/libglslang.a" "$GL/lib/libglslang-default-resource-limits.a" "$GL/lib/libSPIRV.a" --end-group "$L/stubs/libSceAgc.so" "$L/stubs/libSceAgcDriver.so" "${radv_link_inputs[@]}" --as-needed "$SDK"/target/lib/*.so
    quiet convert "$T" link --in "$L/pie.elf" --out "$L/eboot.elf" --stub-dir "$SDK/target/lib" --stub "$L/stubs/libSceAgc.so" --stub "$L/stubs/libSceAgcDriver.so" --module-sdk 0x02000009 --companion-sdk 0x08050001 --file-name eboot.elf
    quiet sign "$T" self --sign --in "$L/eboot.elf" --out "$WORK/eboot.bin" --magic 0x1D3D154F
    say "$(ls -la "$WORK/eboot.bin" | awk '{print $5}') bytes: $WORK/eboot.bin"; }

package() { python3 "$here/setup.py" package "$WORK" "$VK/runtime/libc.prx" "${1:-}"; }

case ${1:-} in packages|deps|game|lift|compile|link|package) "$@";; *) sed -n '2,13p' "${BASH_SOURCE[0]}"; exit 2;; esac
