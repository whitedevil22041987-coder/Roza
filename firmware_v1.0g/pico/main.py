import time, machine
from machine import Pin, Timer
_WDI = Pin(6, Pin.OUT, value=0)
_prog = [0]; _seen = [0]; _lvl = [0]
def _wdi_cb(t):
    if _prog[0] != _seen[0]:
        _seen[0] = _prog[0]
        _lvl[0] ^= 1
        _WDI.value(_lvl[0])
_wt = Timer(0, period=200, mode=Timer.PERIODIC, callback=_wdi_cb)
import cfg; _prog[0] += 1
import store; _prog[0] += 1
import disp; _prog[0] += 1
import link; _prog[0] += 1
import core; _prog[0] += 1
import ui; _prog[0] += 1
core.bind_progress(_prog)
TICK_MS = 20
def _init():
    try:
        core.init()
    except Exception:
        try: core.failsafe()
        except Exception: pass
        core.sysf.add('LOOP'); core.sysf.add('HALT')
        core.escalate = True
    try:
        disp.init()
    except Exception:
        disp.ok = False
        core.sysf.add('DISP')
    try:
        link.init(); link.set_handler(core.remote_handler)
    except Exception:
        core.sysf.add('LINK')
    try:
        ui.init()
    except Exception:
        core.sysf.add('DISP')
_init()
_tasks = [
    [lambda ms, ts: core.task_fast(ms, ts), 20, 0, True],
    [lambda ms, ts: link.poll(),            20, 0, False],
    [lambda ms, ts: ui.tick(ms),            20, 0, False],
    [lambda ms, ts: core.task_1s(ms),     1000, 0, False],
    [lambda ms, ts: core.task_temp(ms),   1000, 0, False],
    [lambda ms, ts: core.task_rtc(ts),   60000, 0, False],
]
while True:
    _ms = time.ticks_ms()
    _ts = int(time.time())
    _bad = False
    try:
        for t in _tasks:
            if time.ticks_diff(_ms, t[2]) < t[1]:
                continue
            t[2] = _ms
            try:
                t[0](_ms, _ts)
            except Exception:
                _bad = True
                core.loop_bad(_ms)
                if t[3]:
                    try: core.failsafe()
                    except Exception: pass
        if core.reboot_req:
            link.flush()
            time.sleep_ms(50)
            machine.reset()
        if not _bad:
            core.loop_ok(_ms)
    except Exception:
        _bad = True
        core.loop_bad(_ms)
        try: core.failsafe()
        except Exception: pass
    finally:
        core.beat()
    time.sleep_ms(TICK_MS)
