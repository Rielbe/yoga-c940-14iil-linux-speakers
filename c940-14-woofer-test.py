#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Bottom-speaker TEST for the Lenovo Yoga C940-14IIL (81Q9, ALC298, codec subsystem 17aa:3818).
# EXPERIMENTAL. Nothing is installed or saved; settings are put back at the end.
#
# Based on c940-woofer, Copyright (c) 2026 Kevin Obradovits (MIT),
#   https://github.com/kevo314/yoga-c940-15irh-woofers  (15-inch model)
# with the 14-inch values decoded from https://github.com/Enerccio/lenovo-c940-dumps
#
#   sudo python3 c940-14-woofer-test.py probe    look for the two amplifiers, no sound
#   sudo python3 c940-14-woofer-test.py test     bottom speakers on / off / on while music plays
import fcntl, os, re, signal, struct, subprocess, sys, time

DEV, IOC = '/dev/snd/hwC0D0', 0xC0084811
STATUS = '/proc/asound/card0/pcm0p/sub0/status'
LEFT, RIGHT = 0x41, 0x46          # the 15-inch model has 0x41 / 0x42
GAIN = 0x00                       # 11 dB, the lowest. Windows uses 0x14 (21 dB) here, WITH protection software
TRIM = 0.0                        # extra dB against the system volume (negative = quieter)
fd = None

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

def level(name):
    env = dict(os.environ, LC_ALL='C')
    out = subprocess.run(['amixer', '-c0', 'sget', name], capture_output=True, text=True, env=env).stdout
    db = re.search(r'\[(-?[\d.]+)dB\]', out)
    return (float(db.group(1)) if db else None), '[off]' not in out
def volume():
    m, mon = level('Master'); s, son = level('Speaker')
    if m is None: raise Problem('cannot read the Master volume (is alsa-utils installed?)')
    if not (mon and son): raise Problem('the sound is muted: unmute it and try again')
    db = min(0.0, m + (s or 0.0)) + TRIM
    return max(0, min(0xc8, round(-db / 0.5))), db
def playing():
    try: return 'RUNNING' in open(STATUS).read()
    except OSError: return False
def headphones(): return bool(verb(0x21, 0xf09) & 0x80000000)

class Power:                      # keep the codec awake while we talk to it
    path = old = None
    def on(self):
        base = '/sys/bus/hdaudio/devices/'
        for d in sorted(os.listdir(base)):
            if open(base + d + '/vendor_id').read().strip() == '0x10ec0298': self.path = base + d + '/power/'
        if not self.path: raise Problem('no ALC298 sound chip found')
        self.old = open(self.path + 'control').read().strip()
        with open(self.path + 'control', 'w') as f: f.write('on')
        for _ in range(60):
            if open(self.path + 'runtime_status').read().strip() == 'active': return
            time.sleep(0.05)
        raise Problem('the sound chip did not wake up')
    def off(self):
        if self.old:
            with open(self.path + 'control', 'w') as f: f.write(self.old)

def snapshot():
    return dict(c10=coef_r(0x10), cfg17=verb(0x17, 0xf1c), cfg19=verb(0x19, 0xf1c), ctl17=verb(0x17, 0xf07) & 0xff,
                ctl19=verb(0x19, 0xf07) & 0xff, src17=verb(0x17, 0xf01) & 0xff, amp17l=verb(0x17, 0xba0) & 0xff,
                amp17r=verb(0x17, 0xb80) & 0xff, eapd17=verb(0x17, 0xf0c) & 0xff,
                fmt6=verb(0x06, 0xa00) & 0xffff, conv6=verb(0x06, 0xf06) & 0xff, dig6=verb(0x06, 0xf0d) & 0xff)
def put_back(s):
    verb(0x06, 0x70d, s['dig6']); verb(0x06, 0x706, s['conv6']); verb(0x06, 0x200, s['fmt6'])
    verb(0x17, 0x701, s['src17']); verb(0x17, 0x707, s['ctl17']); verb(0x17, 0x70c, s['eapd17'])
    verb(0x17, 0x3a0, s['amp17l']); verb(0x17, 0x390, s['amp17r'])
    verb(0x19, 0x707, s['ctl19']); setcfg(0x17, s['cfg17']); setcfg(0x19, s['cfg19']); coef_w(0x10, s['c10']); keepalive(False)

def enable_line(): coef_w(0x10, coef_r(0x10) | 0x0300); time.sleep(0.02); keepalive(True)
def probe():
    enable_line(); found = {}
    for a in (0x41, 0x42, 0x46):
        r = [ar(a, x) for x in (0x02, 0x03, 0x3c, 0x7d)]
        found[a] = any(x != 0xff for x in r) and any(r)
        say('  address %02x: %s   %s' % (a, ' '.join('%02x' % x for x in r), 'ANSWERS' if found[a] else 'nothing there'))
    return found[LEFT] and found[RIGHT]

def arm(vol):
    for dac in (0x02, 0x03):
        conv = verb(dac, 0xf06) & 0xff
        if conv & 0xf0: break
    else: raise Problem('music is not reaching the built-in speakers (Bluetooth or HDMI output selected?)')
    fmt = verb(dac, 0xa00) & 0xffff
    setcfg(0x19, 0x811111f0); verb(0x17, 0x71f, 0x90)          # what makes the chip send the amplifiers a clock
    verb(0x17, 0x705, 0); verb(0x17, 0x707, 0x40); verb(0x17, 0x3b0, 0); verb(0x17, 0x70c, 2); verb(0x19, 0x707, 0x20)
    verb(0x06, 0x705, 0); verb(0x06, 0x200, fmt); verb(0x06, 0x706, conv & 0xf0); verb(0x06, 0x70d, 1); verb(0x17, 0x701, 2)
    enable_line(); amp_init(LEFT, vol); amp_init(RIGHT, vol); time.sleep(0.1)

def test():
    say('Start some music with bass on the laptop speakers, at about 30-40 % volume.')
    end = time.monotonic() + 90
    while not playing():
        if time.monotonic() > end: raise Problem('no music detected')
        time.sleep(0.3)
    time.sleep(1)
    if headphones(): raise Problem('unplug the headphones first')
    vol, db = volume()
    arm(vol); st = amp_state(); say('  ' + show(st))
    if not good(st): raise Problem('the amplifiers did not start properly; switched off again')
    for on, secs in ((True, 10), (False, 5), (True, 10)):
        if on: vol, db = volume()
        for a in (LEFT, RIGHT): aw(a, 0x05, vol if on else 0xff)
        say('  bottom speakers %s for %d s' % ('ON  (%.1f dB)' % db if on else 'OFF', secs)); time.sleep(secs)
    say('  ' + show(amp_state()))

def main():
    global fd
    mode = sys.argv[1] if len(sys.argv) == 2 else ''
    if mode not in ('probe', 'test'): say('Use: sudo python3 %s probe   (then: test)' % sys.argv[0]); return 2
    if os.geteuid() != 0: say('Run this with sudo.'); return 2
    if open('/sys/class/dmi/id/product_name').read().strip() != '81Q9': say('Not a Yoga C940-14IIL (81Q9). Nothing sent.'); return 3
    def stop(*_): raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGHUP, stop)
    power = Power(); saved = None; started = False; rc = 0
    try:
        power.on(); fd = os.open(DEV, os.O_RDWR)
        vid, ssid = verb(0, 0xf00, 0), verb(1, 0xf20, 0)
        say('Sound chip %08x, subsystem %08x' % (vid, ssid))
        if (vid, ssid) != (0x10ec0298, 0x17aa3818): raise Problem('unexpected chip or subsystem; nothing was changed')
        saved = snapshot(); say('Before: ' + ' '.join('%s=%x' % kv for kv in saved.items()))
        say('Looking for the amplifiers:')
        if not probe(): raise Problem('did not find both amplifiers at 41 and 46')
        say('Both amplifiers found.')
        if mode == 'test': started = True; test()
    except KeyboardInterrupt: say('Stopping.'); rc = 1
    except (Problem, OSError) as e: say('STOPPED: %s.' % e); rc = 1
    finally:
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP): signal.signal(s, signal.SIG_IGN)
        try:
            if saved:
                try:
                    if started:
                        for a in (LEFT, RIGHT): amp_stop(a)
                finally: put_back(saved)
                say('Settings put back.')
        except (Problem, OSError) as e: say('Could not put everything back (%s). Shut the laptop down fully and start it again.' % e); rc = 1
        finally: power.off()
    return rc
if __name__ == '__main__': sys.exit(main())
