# Yoga C940-14IIL bottom speakers on Linux

Makes the two bottom speakers (the bass) of the **Lenovo Yoga C940-14IIL (81Q9)** play on Linux, without
flashing the BIOS or patching the kernel.

The BIOS does not tell Linux that these speakers exist, so their two amplifiers never start and only the other
speakers play. The service in this repo starts the amplifiers during playback, and follows the volume keys, mute
and headphones.

> [!WARNING]
> **Experimental, at your own risk.** Windows runs speaker-protection software and Linux does not. The amplifier
> gain is therefore kept below the Windows value: 11 dB by default, against 21 dB. Too much volume can still damage
> speakers. If you hear distortion or crackling, turn the volume down.

## Status

| | |
|---|---|
| Test script (`probe` and `test`) | Works on a real 81Q9 with BIOS AUCN61WW and kernel 7.2.9 (CachyOS) |
| Permanent service | Works on the same laptop: installs, starts with playback and stops with it, follows the volume keys, mute and headphones, comes back after suspend, starts by itself after a reboot, tried with boosts from 0 to 4.5 dB |

## Is this for my laptop?

Only for the 14-inch C940. Check with:

```sh
cat /sys/class/dmi/id/product_name                                            # must say 81Q9
grep -hE '^(Codec|Subsystem Id): ' /proc/asound/card*/codec#*
```

The second command must list `Codec: Realtek ALC298` with `Subsystem Id: 0x17aa3818`. The scripts check this
themselves and stop on any other machine. For the 15-inch model, use
[yoga-c940-15irh-woofers](https://github.com/kevo314/yoga-c940-15irh-woofers) instead.

## Requirements

- Python 3 (no extra modules)
- `amixer`, from the package `alsa-utils`
- Root access (`sudo`)
- systemd for the installer ([without systemd](#without-systemd))

| Distribution | Command |
|---|---|
| Arch, CachyOS, Manjaro | `sudo pacman -S --needed python alsa-utils git` |
| Fedora | `sudo dnf install python3 alsa-utils git` |
| Debian, Ubuntu, Mint | `sudo apt install python3 alsa-utils git` |
| openSUSE | `sudo zypper install python3 alsa-utils git` |

If you use the kernel option `hda_model=alc287-yoga9-bass-spk-pin`, remove it and reboot first: it sends commands
meant for a different chip.

## Use

### 1. Download

```sh
git clone https://github.com/Rielbe/yoga-c940-14iil-linux-speakers.git
cd yoga-c940-14iil-linux-speakers
```

### 2. Test first

The test installs nothing and puts the settings back at the end. If you already installed the service, stop it first
with `sudo systemctl stop c940-14-woofer`.

```sh
sudo python3 c940-14-woofer-test.py probe
```

This makes no sound. It should say `ANSWERS` for addresses 41 and 46, `nothing there` for 42, and then
`Both amplifiers found.`

Next, unplug any headphones, play music with bass through the laptop speakers at 30-40 % volume, and run:

```sh
sudo python3 c940-14-woofer-test.py test
```

The bottom speakers play for 10 seconds, go silent for 5, then play for 10 more. You should hear the bass come and go.

### 3. Install

```sh
sudo python3 c940-14-woofer.py install
```

The service starts now and at every boot. Play something and watch the log:

```sh
journalctl -u c940-14-woofer -f
```

It should say `bottom speakers ON`, with `power=00` and `clock=23` for both amplifiers.

### Louder bass (optional)

Run the installer again with a boost between 0 and 4.5 dB. Go up in small steps:

```sh
sudo python3 c940-14-woofer.py install --boost 2
```

4.5 dB is the limit because there is no speaker protection on Linux. Do not edit the script to go higher.

### Update

```sh
git pull
sudo python3 c940-14-woofer.py install      # repeat --boost here if you use it
```

### Uninstall

```sh
sudo python3 c940-14-woofer.py uninstall
```

This stops the service and removes the only two files it installs:
`/usr/local/lib/c940-14-woofer.py` and `/etc/systemd/system/c940-14-woofer.service`.

### Without systemd

Have your init system start this as root at boot, using the full path to the script:

```sh
python3 /path/to/c940-14-woofer.py run      # also accepts --boost
```

## Troubleshooting

| Problem or message | What to do |
|---|---|
| `amixer` is missing, or `cannot read the Master volume` | Install `alsa-utils` |
| `ALC298 sound chip is not accessible` | Check that `ls /dev/snd/hwC*` lists a device. If not, the sound driver did not load or your kernel lacks `CONFIG_SND_HDA_HWDEP` |
| `no music detected`, or `music is not reaching the built-in speakers` | Select the laptop speakers as output, not Bluetooth or HDMI. The test script also needs the laptop's sound card to be card 0 (`cat /proc/asound/cards`) |
| `the sound is muted` | Unmute, then try again. In `alsamixer`, check both Master and Speaker |
| `bottom speakers NOT RUNNING` | The service retries by itself. If it stays that way, open an issue with the log |
| `the amplifiers keep dropping out` | Stop playback and start it again |
| Headphones are plugged in, but the sound stays on the speakers | See [Headphones do not take over](#headphones-do-not-take-over) |
| `giving up`, `Could not put everything back`, or no sound at all | Shut the laptop down fully (not a restart) and start it again |

### Headphones do not take over

If plugging in headphones only switches the microphone, WirePlumber (the desktop's audio manager) may have a saved
choice that keeps the sound on the speakers. This is separate from the service. Look for a saved profile:

```sh
pw-metadata -n default-profile
```

If it lists one for `alsa_card.pci-0000_00_1f.3-platform-skl_hda_dsp_generic` that ends in `Speaker)`, clear it:

```sh
pw-metadata -n default-profile -d 0 alsa_card.pci-0000_00_1f.3-platform-skl_hda_dsp_generic
```

Run both as your normal user, without `sudo`. Choosing a profile by hand in the sound settings can save one again.

### Report a problem

Open an issue with your distribution, `uname -r`, the BIOS version
(`cat /sys/class/dmi/id/bios_version`), the output of `probe`, and `journalctl -u c940-14-woofer -b`.

## How it works

1. The BIOS marks the speaker pin (0x17) as not connected. The service corrects that in the running sound chip, so
   the amplifiers receive a clock. Nothing is written permanently to the hardware.
2. It switches on the amplifier enable line and sets up the two TI TAS2770 amplifiers (I2C addresses 0x41 and 0x46)
   through the ALC298 chip.
3. It sends them the same audio stream as the other speakers.
4. While music plays, it follows volume, mute and headphones, checks the amplifiers, and starts them again after
   suspend. When playback stops, it turns them off and restores the settings.

If you want to change the code, read the register notes and safety rules in [CLAUDE.md](CLAUDE.md) first. Writing
wrong values can lock up the sound chip until the laptop is shut down.

## Credits and license

- [yoga-c940-15irh-woofers](https://github.com/kevo314/yoga-c940-15irh-woofers) by Kevin Obradovits (MIT): the
  15-inch project that these scripts are based on
- [lenovo-c940-dumps](https://github.com/Enerccio/lenovo-c940-dumps) by Enerccio: the Windows driver recordings that
  the 14-inch values come from
- [Kernel bug 205755](https://bugzilla.kernel.org/show_bug.cgi?id=205755): the original report and discussion

MIT license, see [LICENSE](LICENSE). Portions Copyright (c) 2026 Kevin Obradovits; keep that notice in all copies.
