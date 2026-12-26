#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# c940-14-woofer: makes the bottom speakers of the Lenovo Yoga C940-14IIL (81Q9) play on Linux.
#
# Based on c940-woofer, Copyright (c) 2026 Kevin Obradovits (MIT license),
#   https://github.com/kevo314/yoga-c940-15irh-woofers  (15-inch model; this notice must stay in all copies)
# with the 14-inch values decoded from https://github.com/Enerccio/lenovo-c940-dumps
#
#   sudo python3 c940-14-woofer.py install [--boost dB]    install and start (boost 0 to 4.5, default 0)
#   sudo python3 c940-14-woofer.py uninstall               stop and remove everything
#   journalctl -u c940-14-woofer -f                        see what it is doing
#
# Windows runs speaker-protection software for these speakers and Linux does not, so the amplifier gain
# is kept below the Windows value (11 dB + boost, against 21 dB on Windows).
# Works on any Linux distribution with Python 3, alsa-utils and systemd. Without systemd, have your init
# system start this as root:  python3 c940-14-woofer.py run
import fcntl, glob, os, re, shutil, signal, struct, subprocess, sys, time

NAME = 'c940-14-woofer'
PROG, UNIT = '/usr/local/lib/%s.py' % NAME, '/etc/systemd/system/%s.service' % NAME
IOC = 0xC0084811
LEFT, RIGHT = 0x41, 0x46
GAIN = 0x00                       # amplifier gain register: 11 dB + 0.5 dB per step
CARD = DEV = fd = None
touched = False                   # True while the chip holds settings of ours that must be put back

class Problem(Exception): pass
def say(*a): print(*a, flush=True)
def raw(nid, vb, param=0):
    return struct.unpack('II', fcntl.ioctl(fd, IOC, struct.pack('II', (nid << 24) | (vb << 8) | param, 0)))[1]
def verb(nid, vb, param=0):
    t = time.monotonic(); r = raw(nid, vb, param)
    if time.monotonic() - t > 0.35: raise Problem('the sound chip is answering too slowly')
    return r
def coef_r(i): verb(0x20, 0x500, i); return verb(0x20, 0xc00)
def coef_w(i, v): verb(0x20, 0x500, i); verb(0x20, 0x400, v)
def setcfg(nid, cfg):
    for k in range(4): verb(nid, 0x71c + k, (cfg >> (8 * k)) & 0xff)

# amplifier bus: I2C through the ALC298's vendor registers
def idle():
    for _ in range(100):
        if not coef_r(0x26) & 0x4000: return
    raise Problem('the amplifier bus stays busy')
def aw(addr, reg, val):
    idle(); coef_w(0x22, addr); coef_w(0x23, reg); coef_w(0x24, 0); coef_w(0x25, val); coef_w(0x26, 0xb010)
    time.sleep(0.002); idle()
def ar(addr, reg):
    idle(); coef_w(0x22, addr); coef_w(0x23, reg); coef_w(0x26, 0xb018); time.sleep(0.002); idle()
    return coef_r(0x28) & 0xff
def keepalive(on): verb(0x06, 0x73e, 0x80 if on else 0)

TUNE = [(0x00,0x00),(0x7f,0x00),(0x00,0x32),(0x48,0x07),(0x49,0xdf),(0x4a,0x9e),(0x4b,0x1d),(0x4c,0x07),(0x4d,0xdf),
        (0x4e,0x9e),(0x4f,0x1d),(0x50,0x70),(0x51,0x40),(0x52,0xc3),(0x53,0xc6),(0x00,0x00),(0x7f,0x00),(0x00,0x01),
        (0x02,0x01),(0x00,0x00),(0x7f,0x00)]
def amp_init(addr, vol):
    slot, v, i = (0x1a, 0x42, 0x40) if addr == LEFT else (0x2a, 0x46, 0x44)
    for r, x in ((0x00,0),(0x7f,0),(0x01,1)): aw(addr, r, x)
    time.sleep(0.002)
    for r, x in [(0x3c,0x11),(0x0c,slot),(0x0f,v),(0x10,i),(0x03,GAIN),(0x1c,0x4c),(0x1d,0x4e),(0x1b,0x01),(0x19,0x25),
                 (0x18,0x37),(0x1a,0x40),(0x16,0x76),(0x17,0x10),(0x15,0x15),(0x07,0x86),(0x02,0x01)] + TUNE: aw(addr, r, x)
    aw(addr, 0x05, vol); time.sleep(0.05); aw(addr, 0x02, 0x00)
def amp_stop(addr): aw(addr, 0x07, 0x86); aw(addr, 0x02, 0x01); time.sleep(0.001); aw(addr, 0x02, 0x02)
def amp_state():
    return {a: dict(power=ar(a, 0x02), faults=ar(a, 0x24), clock=ar(a, 0x77)) for a in (LEFT, RIGHT)}
def show(st): return ' | '.join('amp %02x power=%02x faults=%02x clock=%02x' % (a, s['power'], s['faults'], s['clock']) for a, s in st.items())
def good(st): return all(s['power'] == 0 and s['clock'] not in (0x7f, 0xff) for s in st.values())

class Power:                      # keep the codec awake while we talk to it
    path = None
    def on(self):
        base = '/sys/bus/hdaudio/devices/'
        for d in sorted(os.listdir(base)):
            if open(base + d + '/vendor_id').read().strip() == '0x10ec0298': self.path = base + d + '/power/'
        if not self.path: raise Problem('no ALC298 sound chip found')
        with open(self.path + 'control', 'w') as f: f.write('on')
        for _ in range(60):
            if open(self.path + 'runtime_status').read().strip() == 'active': return
            time.sleep(0.05)
        raise Problem('the sound chip did not wake up')
    def off(self):
        if self.path:
            with open(self.path + 'control', 'w') as f: f.write('auto')


# ---- volume, mute, headphones, playback
def level(name):
    env = dict(os.environ, LC_ALL='C')
    out = subprocess.run(['amixer', '-c', CARD, 'sget', name], capture_output=True, text=True, env=env, timeout=5).stdout
    db = re.search(r'\[(-?[\d.]+)dB\]', out)
    return (float(db.group(1)) if db else None), '[off]' not in out
def wanted():                     # amplifier volume register: 0 = full, 0.5 dB down per step, 0xff = mute
    m, mon = level('Master'); s, son = level('Speaker')
    if m is None or not (mon and son): return 0xff
    return max(0, min(0xc8, round(-min(0.0, m + (s or 0.0)) / 0.5)))
def label(vol): return 'muted' if vol == 0xff else '%.1f dB' % (-vol / 2)
def headphones(): return bool(verb(0x21, 0xf09) & 0x80000000)
def playing():
    try:
        with open('/proc/asound/card%s/pcm0p/sub0/status' % CARD) as f: return 'RUNNING' in f.read()
    except OSError: return False
def slept(): return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()    # grows only during suspend

# ---- bottom speakers on and off
def stream():
    for dac in (0x02, 0x03):
        tag = verb(dac, 0xf06) & 0xf0
        if tag: return dac, tag
    return None, 0
def arm(vol):
    global touched
    dac, tag = stream()
    if not tag: return 0
    touched = True
    fmt = verb(dac, 0xa00) & 0xffff
    setcfg(0x19, 0x811111f0); setcfg(0x17, 0x901111f0)         # what makes the chip send the amplifiers a clock
    verb(0x17, 0x705, 0); verb(0x17, 0x707, 0x40); verb(0x17, 0x3b0, 0); verb(0x17, 0x70c, 2); verb(0x19, 0x707, 0x20)
    verb(0x06, 0x705, 0); verb(0x06, 0x200, fmt); verb(0x06, 0x706, tag); verb(0x06, 0x70d, 1); verb(0x17, 0x701, 2)
    coef_w(0x10, coef_r(0x10) | 0x0300); time.sleep(0.02); keepalive(True)
    amp_init(LEFT, vol); amp_init(RIGHT, vol); time.sleep(0.05)
    return tag
def disarm():                     # amplifiers off, then every setting back to what the BIOS and Linux leave
    global touched
    try:
        for a in (LEFT, RIGHT): amp_stop(a)
        time.sleep(0.1)
    finally:
        verb(0x17, 0x707, 0); verb(0x17, 0x3b0, 0x80); verb(0x17, 0x701, 0); verb(0x19, 0x707, 0)
        verb(0x06, 0x70d, 0); verb(0x06, 0x706, 0); keepalive(False)
        setcfg(0x17, 0x411111f0); setcfg(0x19, 0x411111f0); coef_w(0x10, coef_r(0x10) & ~0x0300)
        touched = False

def find_card(tries=120):
    for _ in range(tries):         # at boot the sound card can take a while
        for p in glob.glob('/proc/asound/card*/codec#*'):
            with open(p) as f: text = f.read(2000)
            m = re.match(r'/proc/asound/card(\d+)/codec#(\d+)', p)
            if 'Codec: Realtek ALC298' in text: return m.group(1), '/dev/snd/hwC%sD%s' % m.groups()
        time.sleep(0.5)
    return None, None

def session(power):               # one stretch of playback
    global fd
    armed = fails = 0; vol = hp = None; quiet = slow = health = 0.0; asleep = slept()
    power.on(); fd = os.open(DEV, os.O_RDWR)
    try:
        if (verb(0, 0xf00, 0), verb(1, 0xf20, 0)) != (0x10ec0298, 0x17aa3818): raise SystemExit('unexpected sound chip; nothing sent')
        while playing():
            now = time.monotonic()
            if slept() - asleep > 1:                           # back from suspend: let the driver settle, start again
                asleep = slept(); armed = 0; quiet = now + 2; say('woke from suspend')
            if now >= quiet and now >= slow:
                slow = now + 0.5; h = headphones()
                if h != hp:
                    if hp is not None: quiet = now + 2         # the driver uses the same registers after a jack change
                    if h and armed: disarm(); armed = 0
                    if hp is not None or h: say('headphones ' + ('in: bottom speakers off' if h else 'out'))
                    hp = h
                new = wanted()
                if armed and new != vol:
                    for a in (LEFT, RIGHT): aw(a, 0x05, new)
                vol = new
            if now >= quiet and hp is False and fails < 4:
                if armed and now >= health:
                    health = now + 2
                    if stream()[1] == armed and good(amp_state()): fails = 0
                    else: armed = 0; fails += 1; say('restarting the amplifiers')
                if not armed:
                    armed = arm(vol)
                    if armed:
                        st = amp_state(); health = time.monotonic() + 2
                        say('bottom speakers %s, volume %s  [%s]' % ('ON' if good(st) else 'NOT RUNNING', label(vol), show(st)))
                    elif fails == 0: quiet = now + 0.5
                if fails == 4: disarm(); armed = 0; say('the amplifiers keep dropping out; off until playback restarts')
            time.sleep(0.1)
        say('playback stopped')
    finally:
        try:
            if touched: disarm()
        finally: os.close(fd); fd = None; power.off()

def run():
    global CARD, DEV
    def stop(*_):                 # once only: a second signal must not interrupt putting things back
        for x in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP): signal.signal(x, signal.SIG_IGN)
        raise KeyboardInterrupt
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGHUP, stop)
    CARD, DEV = find_card()
    if CARD is None: say('ALC298 sound chip not found.'); return 3
    say('ready, amplifier gain %.1f dB; waiting for playback' % (11 + GAIN / 2))
    errors = 0; last = 0.0
    try:
        while True:
            if playing():
                try: session(Power())
                except (Problem, OSError, subprocess.TimeoutExpired) as e:
                    now = time.monotonic(); errors = errors + 1 if now - last < 120 else 1; last = now
                    say('problem: %s' % e)
                    if errors >= 3: say('giving up. Shut the laptop down fully and start it again.'); return 75
                    time.sleep(3)
            time.sleep(0.25)
    except KeyboardInterrupt: say('stopped'); return 0

UNIT_TEXT = """[Unit]
Description=Bottom speakers of the Lenovo Yoga C940-14IIL
After=sound.target

[Service]
ExecStart=%s -I %s run --boost %s
Restart=on-failure
RestartSec=5
RestartPreventExitStatus=2 3 75
ProtectHome=yes
PrivateTmp=yes
PrivateNetwork=yes
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
"""
def systemctl(*a): return subprocess.run(['systemctl', *a]).returncode
def install(boost):
    if not shutil.which('amixer'):
        say('The program "amixer" is missing. Install the package alsa-utils with your package manager'
            ' (pacman, dnf, apt, zypper, ...) and try again.'); return 2
    if not os.path.isdir('/run/systemd/system'):
        say('This system does not use systemd. Have your init system start this as root:\n  python3 %s run' % os.path.abspath(__file__)); return 2
    dev = find_card(1)[1]
    if not dev or not os.path.exists(dev): say('The ALC298 sound chip is not accessible (%s). Nothing installed.' % dev); return 3
    python = '/usr/bin/python3' if os.path.exists('/usr/bin/python3') else os.path.realpath(sys.executable)
    if os.path.exists(UNIT): systemctl('stop', NAME)
    os.makedirs(os.path.dirname(PROG), exist_ok=True)
    with open(__file__) as f: text = f.read()
    for path, body in ((PROG, text), (UNIT, UNIT_TEXT % (python, PROG, boost))):
        with open(path, 'w') as f: f.write(body)
        os.chmod(path, 0o644)
    if shutil.which('restorecon'): subprocess.run(['restorecon', PROG, UNIT])      # SELinux: Fedora, openSUSE
    if systemctl('daemon-reload') or systemctl('enable', '--now', NAME): say('systemd reported a problem (see above).'); return 1
    say('Installed and running. Play something.'); return 0
def uninstall():
    if os.path.exists(UNIT): systemctl('disable', '--now', NAME)
    for p in (UNIT, PROG):
        if os.path.exists(p): os.remove(p)
    systemctl('daemon-reload'); say('Removed.'); return 0

def main():
    global GAIN
    a = sys.argv[1:]; mode = a[0] if a else ''; boost = 0.0
    try:
        if len(a) == 3 and a[1] == '--boost': boost = float(a[2])
        elif len(a) != 1: mode = ''
    except ValueError: mode = ''
    if mode not in ('install', 'uninstall', 'run') or not 0 <= boost <= 4.5:
        say('Use: sudo python3 %s.py install [--boost 0 to 4.5]   or   uninstall' % NAME); return 2
    if os.geteuid() != 0: say('Run this with sudo.'); return 2
    if mode == 'uninstall': return uninstall()
    with open('/sys/class/dmi/id/product_name') as f:
        if f.read().strip() != '81Q9': say('Not a Yoga C940-14IIL (81Q9). Nothing done.'); return 3
    GAIN = round(boost * 2)
    return install(boost) if mode == 'install' else run()
if __name__ == '__main__': sys.exit(main())
