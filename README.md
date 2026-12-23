# MotorStorm for PS5 (unofficial recompilation)

The first MotorStorm (PS3, 2006/2007) as a native program for a jailbroken PS5: 4K and up to 60 frames a second, including races, which ran at 30 on the PS3. It is not an emulator. The game's PowerPC and SPU code is translated to C and C++ ahead of time and compiled for the PS5, on top of the [ps3recomp](https://github.com/sp00nznet/ps3recomp) toolkit.

**No game files are included.** You need your own copy of the US disc, BCUS98137. This is a fan project and has nothing to do with Sony Interactive Entertainment or Evolution Studios.

## What works

- Menus, intro and background videos, music, sound, saving, controller
- Races at 4K and 60 frames a second, also with 15 racers. If a race ever gets too heavy for 60, it drops to a steady 30 until it fits again. L3 + R3 together switches a race between 60 and the original 30
- Tyre ruts, the crash slow motion and physics that match the PS3 version

Tested so far on one PS5 with firmware 12.40, with a few of the tracks and vehicles. Online play doesn't work. The first time you see a new track or vehicle, the picture can stop for a moment while its shaders are made. The first two seconds of a race can still drop some frames.

## What you need

- A jailbroken PS5 that runs homebrew apps from `/data/homebrew/`, with about 6 GB free
- The US launch disc, **BCUS98137 v01.00**, as a decrypted `.iso` (one that RPCS3 can start). Other editions don't work
- On a PC: Python 3.8 or newer, and [RPCS3](https://rpcs3.net) with the PS3 firmware installed. RPCS3 decrypts the game's program and has the sound codec file the game loads from the firmware

## Install

1. Download the zip from the latest release and unpack it.
2. In the unpacked folder, run this with your own paths:

   ```
   python setup.py PPSA98137 "D:\MotorStorm.iso" "D:\rpcs3"
   ```

   It checks that it's the right disc, copies 5.3 GB into the `PPSA98137` folder and makes the home screen icon from the pictures on your disc.
3. Copy the `PPSA98137` folder to `/data/homebrew/` on the PS5 and start MotorStorm from the home screen. If the tile doesn't show up with ShadowMount+, it looked before the copy was finished: open its page (`http://<PS5 address>:10101`), tick the option to reset attempts and scan again.

The release itself comes with a plain icon, because the game's artwork can't be shared. The PS5 keeps the icon it saw when the game was added, so if the plain one shows, delete the tile and add the game again.

If you installed the app from a store on the PS5, you still need the game's files: do the same steps on a PC and copy the finished `PPSA98137` folder over the installed one.

To update, copy the new files over the old ones, but keep your own `sce_sys/icon0.png`. Your saves are in `PPSA98137/saves`.

Settings are in `PPSA98137/ms-env.txt`: `MS_SCALE=2` renders at 1440p instead of 4K, `MS_FPS60_START=0` starts races at 30.

After `setup.py` the folder holds the game's files, so don't pass it on.

## Build it yourself

You need Ubuntu 24.04 (WSL is fine), about 25 GB, and your own disc image. The game's translated code is made on your machine and is not in this repository.

```bash
sudo ./build.sh packages
./build.sh deps                    # pinned versions of everything below, 15 to 20 minutes
./build.sh game MotorStorm.iso
rpcs3 --decrypt work/game/PS3_GAME/USRDIR/EBOOT.BIN
./build.sh lift work/game/PS3_GAME/USRDIR/EBOOT.elf
./build.sh compile
./build.sh package                 # work/dist/PPSA98137, then setup.py as above
```

| Folder | What's in it |
|---|---|
| `toolkit/` | the changes to ps3recomp: PS5 sound and controller, 4K rendering, the drawing threads, SPU speed |
| `lift/` | reads the disc and translates the program: function starts (addresses only), the 60 fps step, hand-written versions of a few busy loops, and the home screen icon |
| `port/` | the PS5 side: start-up, threads, memory |
| `project/` | ps3recomp's project template with small changes |
| `profile/` | how often each function runs in a race, for the compiler |

## Credits

- [ps3recomp](https://github.com/sp00nznet/ps3recomp) by sp00nznet and contributors: the recompiler and the PS3 system libraries this is built on
- [motorstorm-mv-recomp](https://github.com/robbe1912/motorstorm-mv-recomp) by robbe1912: the PC port and its research notes, which this port learned a lot from
- [PS5_Vulkan](https://github.com/mihawk-99/PS5_Vulkan), PS5_Mesa and PS5_PayloadSDK by mihawk-99: the Vulkan driver and platform layer
- [PS5 Payload SDK](https://github.com/ps5-payload-dev/sdk) by John Törnblom and contributors, and BlackBearReloaded's PS5 native app start-up code
- [motorstorm-archive-tools](https://github.com/LumoZitrix/motorstorm-archive-tools) by LumoZitrix: the decoder for the game's archive
- Mesa, glslang, FFmpeg and zlib

The port was made with Claude Code.

## Licence

GPL-3.0-or-later (see `LICENSE`), because the PS5 program is linked with GPL code. Parts from other projects keep their own licences, see `THIRD_PARTY.md`. None of this covers the game: MotorStorm, its code and its data belong to their owners.
