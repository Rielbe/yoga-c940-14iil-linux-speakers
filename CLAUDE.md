# Yoga C940-14IIL bottom speakers on Linux

Guide for Claude when working in this repo. User documentation is in `README.md`; keep it in step with the code.

Goal: make the two bottom speakers of the Lenovo Yoga C940-14IIL work on any Linux distribution, without flashing the
BIOS or patching the kernel.

## Supported hardware
- Product name 81Q9, codec Realtek ALC298, codec subsystem 17aa:3818. Both scripts must refuse anything else.
- The 15-inch C940 (15IRH) is a different machine with different values. Do not add it here; it has its own project.

## Safety rules
Wrong values can lock up the sound chip or damage the speakers.
- Linux has no speaker protection. The base gain is register 0x03 = 0x00 (11 dB); never allow a boost above 4.5 dB.
- Never write arbitrary values to COEF 0x01..0x1f: on the 15-inch this locked the codec until reboot. The only one the
  scripts change is 0x10, and only bits 9 and 8, by read-modify-write.
- Do not replay the Windows boot-time COEF values: on the 15-inch this silenced everything.
- Do not suggest `hda_model=alc287-yoga9-bass-spk-pin`: it sends commands for a different chip.
- Do not suggest changing the BIOS version as a fix: flashing is risky.
- Every exit path must turn the amplifiers off and put the codec settings back.
- Do not run anything that writes to the chip (`probe`, `test`, `install`, `run`) unless the user asks. If the chip
  hangs, the laptop needs a full shutdown, not a restart.

## Files
- `c940-14-woofer-test.py`: one-off `probe` (no sound) and `test` (on / off / on during music). Installs nothing.
  Assumes card 0.
- `c940-14-woofer.py`: the service. `install [--boost 0..4.5]`, `uninstall`, `run [--boost 0..4.5]`. Finds the card
  itself. Installs `/usr/local/lib/c940-14-woofer.py` and `/etc/systemd/system/c940-14-woofer.service`.
- Each script is standalone, so the amplifier code and `TUNE` table are in both: change them together.
- Only the Python 3 standard library, plus `amixer` (alsa-utils). systemd is needed only by the installer.
- There are no automated tests. Changes have to be checked on a real laptop.

## How it works
1. The BIOS leaves pin 0x17 as "not connected" (0x411111f0), so the codec sends the amplifiers no clock. The scripts
   set the config defaults 0x17 = 0x901111f0 and 0x19 = 0x811111f0 in the running codec.
2. COEF 0x10 bits 9 and 8 are the amplifier enable line.
3. Two TI TAS2770 amplifiers, left 0x41 and right 0x46, sit on the codec's own I2C bus, reached through NID 0x20
   coefficients: 0x22 address, 0x23 register, 0x24/0x25 data, 0x26 control (0xb010 write, 0xb018 read, bit 14 busy),
   0x28 read data.
4. Pin 0x17 is fed from converter 0x06 (connection index 2), on the same stream tag and format as the playing DAC.
5. Amplifier registers: 0x02 power (00 active, 02 shutdown, 0e after reset), 0x05 volume (0.5 dB down per step,
   0xff mute), 0x24 latched faults, 0x77 clock (0x23 good, 0x7f none).

The service checks for playback, and only then touches the codec. During playback it follows the Master and Speaker
volume and mute, the headphone jack (pin sense of 0x21) and suspend. It waits 2 s after a jack change or resume, because
the kernel driver uses the same registers then. Exit codes 2, 3 and 75 tell systemd not to restart it.

## 14-inch against 15-inch values
| | 14IIL | 15IRH |
|---|---|---|
| Codec subsystem | 17aa:3818 | 17aa:381b |
| Amplifiers | 0x41 / 0x46 | 0x41 / 0x42 |
| Windows gain, register 0x03 | 0x14 (21 dB) | 0x09 (15.5 dB) |
| Tuning tables | first one only | both |

The right amplifier's sequence was decoded from a Windows recording. The start of the left one's is missing there; its
slot values (0c=1a, 0f=42, 10=40) come from the 15-inch project.

## Diagnosing
- Log: `journalctl -u c940-14-woofer -b`. Healthy: `bottom speakers ON` with power=00 and clock=23 on both amplifiers.
- `faults=10` can appear on one start and be gone on the next, with no audible effect. Its meaning is not confirmed.
- `probe` should find amplifiers at 41 and 46 and nothing at 42.
- Stop the service before using the test script.
- Headphones detected but sound stays on the speakers: usually a profile saved by WirePlumber, not this service. See
  "Headphones do not take over" in the README.

Checks after changing the service: start and stop of playback, volume keys and mute, headphones in and out, suspend and
resume during a song, reboot.

## Sources
- https://github.com/kevo314/yoga-c940-15irh-woofers (MIT, Kevin Obradovits; keep the notice in copies). Also has an
  untested draft kernel patch for `sound/hda/codecs/realtek/alc269.c`.
- https://github.com/Enerccio/lenovo-c940-dumps (Windows driver recordings)
- https://bugzilla.kernel.org/show_bug.cgi?id=205755
