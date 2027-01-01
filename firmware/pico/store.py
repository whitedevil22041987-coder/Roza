import time
from machine import Pin, I2C
import cfg
from util import crc16, u16, u32, i16, i32, clamp
ee_ok = True
initialized = False
_on_recover = None
_progress = None
_fsaved = -1
def set_recover_hook(fn):
    global _on_recover
    _on_recover = fn
def set_progress_hook(fn):
    global _progress
    _progress = fn
def _tick():
    if _progress:
        try: _progress()
        except: pass
def _mk_i2c():
    try:
        return I2C(0, scl=Pin(cfg.PIN_SCL), sda=Pin(cfg.PIN_SDA),
                   freq=cfg.I2C_FREQ, timeout=50000)
    except TypeError:
        return I2C(0, scl=Pin(cfg.PIN_SCL), sda=Pin(cfg.PIN_SDA), freq=cfg.I2C_FREQ)
def _mk_i2c_ext():
    try:
        return I2C(1, scl=Pin(cfg.PIN_SCL_EXT), sda=Pin(cfg.PIN_SDA_EXT),
                   freq=cfg.I2C_FREQ_EXT, timeout=50000)
    except TypeError:
        return I2C(1, scl=Pin(cfg.PIN_SCL_EXT), sda=Pin(cfg.PIN_SDA_EXT),
                   freq=cfg.I2C_FREQ_EXT)
i2c = _mk_i2c()
i2c_ext = _mk_i2c_ext()
def recover():
    global i2c
    try:
        scl = Pin(cfg.PIN_SCL, Pin.OUT, value=1)
        Pin(cfg.PIN_SDA, Pin.IN, Pin.PULL_UP)
        for _ in range(9):
            scl.value(0); time.sleep_us(5); scl.value(1); time.sleep_us(5)
        sd = Pin(cfg.PIN_SDA, Pin.OUT, value=0); time.sleep_us(5)
        scl.value(1); time.sleep_us(5); sd.value(1); time.sleep_us(5)
    except:
        pass
    i2c = _mk_i2c()
    if _on_recover:
        try: _on_recover()
        except: pass
def recover_ext():
    global i2c_ext
    try:
        scl = Pin(cfg.PIN_SCL_EXT, Pin.OUT, value=1)
        Pin(cfg.PIN_SDA_EXT, Pin.IN, Pin.PULL_UP)
        for _ in range(9):
            scl.value(0); time.sleep_us(5); scl.value(1); time.sleep_us(5)
        sd = Pin(cfg.PIN_SDA_EXT, Pin.OUT, value=0); time.sleep_us(5)
        scl.value(1); time.sleep_us(5); sd.value(1); time.sleep_us(5)
    except:
        pass
    i2c_ext = _mk_i2c_ext()
def ok(): return ee_ok
def ee_r(a, n):
    global ee_ok
    for _ in range(2):
        try:
            r = i2c.readfrom_mem(cfg.ADDR_EE, a, n, addrsize=16)
            ee_ok = True; _tick()
            return r
        except:
            recover(); _tick()
    ee_ok = False
    return b''
def ee_w(a, b):
    global ee_ok
    for _ in range(2):
        try:
            i2c.writeto_mem(cfg.ADDR_EE, a, b, addrsize=16)
            time.sleep_ms(5)
            ee_ok = True; _tick()
            return
        except:
            recover(); _tick()
    ee_ok = False
def _w_if(a, b):
    if ee_r(a, len(b)) != b: ee_w(a, b)
    return ee_ok
def crc_valid():
    blk = ee_r(0x12, 0x1C) + ee_r(cfg.A_LIGHT, 2)
    if len(blk) < 30: return False
    return crc16(blk) == i16(ee_r(cfg.A_CRC, 2))
def update_crc():
    blk = ee_r(0x12, 0x1C) + ee_r(cfg.A_LIGHT, 2)
    if len(blk) < 30: return False
    c = crc16(blk)
    ee_w(cfg.A_CRC, u16(c))
    if not ee_ok: return False
    rb = ee_r(cfg.A_CRC, 2)
    return len(rb) == 2 and i16(rb) == c
def update_crc2():
    blk = ee_r(cfg.A_ADAPT, 0x26)
    if len(blk) < 0x26: return False
    c = crc16(blk)
    ee_w(cfg.A_CRC2, u16(c))
    if not ee_ok: return False
    rb = ee_r(cfg.A_CRC2, 2)
    return len(rb) == 2 and i16(rb) == c
def _cal_w(a, v):
    if v < 0 or v > 65535: return False
    b = u16(v)
    if ee_r(a, 2) == b and crc_valid(): return ee_ok
    ee_w(a, b)
    if not ee_ok: return False
    return update_crc()
def _adapt_base(x): return cfg.A_ADAPT + x*0x10
def _factory(t):
    global initialized
    for a in (0x00, 0x04, 0x08, 0x0C): ee_w(a, u32(t))
    ee_w(0x10, b'\x00'); ee_w(0x11, b'\x00')
    ee_w(0x12, u16(cfg.DOSE_DEFAULT[0])); ee_w(0x14, u16(cfg.DOSE_DEFAULT[1]))
    ee_w(0x16, u16(cfg.K_DEFAULT)); ee_w(0x18, u16(cfg.K_DEFAULT))
    ee_w(0x1A, u16(3300)); ee_w(0x1C, u16(3300))
    ee_w(0x1E, u16(1200)); ee_w(0x20, u16(1200))
    ee_w(0x22, u16(cfg.THR_DEFAULT)); ee_w(0x24, u16(cfg.THR_DEFAULT))
    ee_w(0x26, u16(50)); ee_w(0x28, u16(50))
    ee_w(0x2A, u16(20)); ee_w(0x2C, u16(20))
    ee_w(cfg.A_LIGHT, u16(cfg.LIGHT_DEFAULT))
    ee_w(cfg.A_FAULT, b'\x00'); ee_w(cfg.A_REARM, b'\x03')
    ee_w(cfg.A_PCT, b'\xff\xff'); ee_w(cfg.A_TREM, b'\x00\x00')
    ee_w(cfg.A_COMM, b'\x00'); ee_w(cfg.A_AUTO, b'\x01'); ee_w(cfg.A_REMOTE, b'\x01')
    for x in (0, 1):
        blk = b'\x00'*10 + bytes([0, 0]) + u16(cfg.DOSE_MAX_LIMIT) + bytes([2, 0])
        ee_w(_adapt_base(x), blk)
        ee_w(cfg.A_TRAY + x*2, u16(0xFFFF))
    ee_w(cfg.A_TCAL, b'\x00')
    update_crc(); update_crc2()
    ee_w(cfg.A_MAGIC, u16(cfg.MAGIC))
    initialized = True
def _factory_r1(t):
    for a in (0x00, 0x04, 0x08, 0x0C): ee_w(a, u32(t))
    ee_w(0x10, b'\x00'); ee_w(0x11, b'\x00')
    ee_w(0x12, u16(cfg.DOSE_DEFAULT[0])); ee_w(0x14, u16(cfg.DOSE_DEFAULT[1]))
    ee_w(0x16, u16(cfg.K_DEFAULT)); ee_w(0x18, u16(cfg.K_DEFAULT))
    ee_w(0x1A, u16(3300)); ee_w(0x1C, u16(3300))
    ee_w(0x1E, u16(1200)); ee_w(0x20, u16(1200))
    ee_w(0x22, u16(cfg.THR_DEFAULT)); ee_w(0x24, u16(cfg.THR_DEFAULT))
    ee_w(0x26, u16(50)); ee_w(0x28, u16(50))
    ee_w(0x2A, u16(20)); ee_w(0x2C, u16(20))
    ee_w(cfg.A_LIGHT, u16(cfg.LIGHT_DEFAULT))
    ee_w(cfg.A_FAULT, b'\x00'); ee_w(cfg.A_REARM, b'\x03')
    ee_w(cfg.A_PCT, b'\xff\xff'); ee_w(cfg.A_TREM, b'\x00\x00')
    ee_w(cfg.A_COMM, b'\x00'); ee_w(cfg.A_AUTO, b'\x01'); ee_w(cfg.A_REMOTE, b'\x01')
    update_crc()
    ee_w(cfg.A_MAGIC, u16(cfg.MAGIC))
def _factory_r2():
    for x in (0, 1):
        blk = b'\x00'*10 + bytes([0, 0]) + u16(cfg.DOSE_MAX_LIMIT) + bytes([2, 0])
        ee_w(_adapt_base(x), blk)
        ee_w(cfg.A_TRAY + x*2, u16(0xFFFF))
    ee_w(cfg.A_TCAL, b'\x00')
    update_crc2()
def _defaults(t):
    return dict(lw=[t, t], ld=[t, t], prog=0,
                dose=list(cfg.DOSE_DEFAULT),
                K=[float(cfg.K_DEFAULT)]*2, dry=[3300]*2, wet=[1200]*2,
                thr=[cfg.THR_DEFAULT]*2, flow=[5.0]*2, tail=[2.0]*2,
                armed=[False]*2, light=cfg.LIGHT_DEFAULT, fbyte=0, rearm=3,
                pct=[None, None], trem=[0, 0], comm=0, auto=1, remote=1,
                hist=[[0]*5, [0]*5], hist_n=[0, 0], corr=[0, 0],
                dmax=[cfg.DOSE_MAX_LIMIT]*2, ablocked=[False]*2,
                first=[True, True], tray=[None, None])
def load(t):
    ee = ee_r(0x00, 0x68)
    if len(ee) < 0x68 or i16(ee[cfg.A_MAGIC:cfg.A_MAGIC+2]) != cfg.MAGIC:
        _factory(t)
        return _defaults(t)
    crc1_ok = crc16(ee[0x12:0x2E] + ee[0x30:0x32]) == i16(ee[cfg.A_CRC:cfg.A_CRC+2])
    crc2_ok = crc16(ee[cfg.A_ADAPT:cfg.A_CRC2]) == i16(ee[cfg.A_CRC2:cfg.A_CRC2+2])
    if not crc1_ok and not crc2_ok:
        _factory(t)
        return _defaults(t)
    d = _defaults(t)
    if not crc1_ok:
        _factory_r1(t)
        initialized = True
        return d
    if not crc2_ok:
        _factory_r2()
        initialized = True
        return d
    hist = []; hn = []; cn = []; dm = []; ab = []; fi = []; tr = []
    tcal = ee[cfg.A_TCAL]
    for x in (0, 1):
        b = _adapt_base(x)
        hist.append([i16(ee[b+i*2:b+i*2+2]) for i in range(5)])
        hn.append(ee[b+10]); cn.append(ee[b+11])
        dm.append(i16(ee[b+12:b+14]))
        ab.append(bool(ee[b+14] & 1))
        fi.append(bool(ee[b+14] & 2))
        v = i16(ee[cfg.A_TRAY+x*2:cfg.A_TRAY+x*2+2])
        tr.append(None if (v == 0xFFFF or not (tcal & (1 << x))) else v)
    return dict(
        lw=[i32(ee[0:4]), i32(ee[4:8])], ld=[i32(ee[8:12]), i32(ee[12:16])],
        prog=ee[0x10], dose=[i16(ee[0x12:0x14]), i16(ee[0x14:0x16])],
        K=[float(i16(ee[0x16:0x18])), float(i16(ee[0x18:0x1A]))],
        dry=[i16(ee[0x1A:0x1C]), i16(ee[0x1C:0x1E])],
        wet=[i16(ee[0x1E:0x20]), i16(ee[0x20:0x22])],
        thr=[i16(ee[0x22:0x24]), i16(ee[0x24:0x26])],
        flow=[i16(ee[0x26:0x28])/10.0, i16(ee[0x28:0x2A])/10.0],
        tail=[i16(ee[0x2A:0x2C])/10.0, i16(ee[0x2C:0x2E])/10.0],
        armed=[bool(ee[0x11] & 1), bool(ee[0x11] & 2)],
        light=i16(ee[cfg.A_LIGHT:cfg.A_LIGHT+2]),
        fbyte=ee[cfg.A_FAULT], rearm=ee[cfg.A_REARM],
        pct=[None if ee[cfg.A_PCT+i] == 0xFF else float(ee[cfg.A_PCT+i]) for i in (0, 1)],
        trem=[ee[cfg.A_TREM], ee[cfg.A_TREM+1]], comm=ee[cfg.A_COMM],
        auto=ee[cfg.A_AUTO] & 1, remote=ee[cfg.A_REMOTE] & 1,
        hist=hist, hist_n=hn, corr=cn, dmax=dm, ablocked=ab, first=fi, tray=tr)
def save_lw(x, v): ee_w(0x00 + x*4, u32(v)); return ee_ok
def save_ld(x, v): ee_w(0x08 + x*4, u32(v)); return ee_ok
def _rmw(a, bit, v):
    b = ee_r(a, 1)
    if not b: return False
    n = (b[0] | (1 << bit)) if v else (b[0] & ~(1 << bit))
    if n != b[0]: ee_w(a, bytes([n]))
    return ee_ok
def set_prog(x, v):  return _rmw(0x10, x, v)
def set_armed(x, v): return _rmw(0x11, x, v)
def set_rearm(x, v): return _rmw(cfg.A_REARM, x, v)
def save_pct(p):
    return _w_if(cfg.A_PCT, bytes([0xFF if p[i] is None else clamp(int(p[i]), 0, 100)
                                   for i in (0, 1)]))
def save_trem(x, v): return _w_if(cfg.A_TREM + x, bytes([clamp(int(v), 0, 255)]))
def save_comm(v):   return _w_if(cfg.A_COMM,   bytes([1 if v else 0]))
def save_auto(v):   return _w_if(cfg.A_AUTO,   bytes([1 if v else 0]))
def save_remote(v): return _w_if(cfg.A_REMOTE, bytes([1 if v else 0]))
def faults_save(fs):
    global _fsaved
    b = 0
    if 'DRY_RUN' in fs[0]: b |= 1
    if 'TIMEOUT' in fs[0]: b |= 2
    if 'DRY_RUN' in fs[1]: b |= 4
    if 'TIMEOUT' in fs[1]: b |= 8
    if 'DOSE_LIMIT' in fs[0]: b |= 16
    if 'DOSE_LIMIT' in fs[1]: b |= 32
    if b != _fsaved:
        ee_w(cfg.A_FAULT, bytes([b]))
        if ee_ok: _fsaved = b
    return ee_ok
def faults_seed(fbyte):
    global _fsaved
    _fsaved = fbyte
def save_K(x, v):
    if v <= 0 or v > cfg.K_MAX: return False
    return _cal_w(0x16 + x*2, round(v))
def save_flow(x, v): return _cal_w(0x26 + x*2, round(v*10))
def save_tail(x, v): return _cal_w(0x2A + x*2, round(v*10))
def save_dose(x, v): return _cal_w(0x12 + x*2, clamp(round(v), cfg.VOL_MIN, cfg.DOSE_MAX_LIMIT))
def save_dry(x, v):  return _cal_w(0x1A + x*2, round(v))
def save_wet(x, v):  return _cal_w(0x1E + x*2, round(v))
def save_thr(x, v):  return _cal_w(0x22 + x*2, clamp(round(v), 0, cfg.THR_MAX))
def save_light(v):   return _cal_w(cfg.A_LIGHT, clamp(round(v), 0, 65535))
def save_adapt(x, hist, hn, cn, dmax, ablocked, first):
    cur = ee_r(_adapt_base(x), 16)
    b = bytearray(16)
    for i in range(5):
        v = clamp(int(hist[i]), 0, 65535)
        b[i*2] = v & 0xFF; b[i*2+1] = v >> 8
    b[10] = clamp(hn, 0, 5); b[11] = clamp(cn, 0, 255)
    d = clamp(int(dmax), cfg.VOL_MIN, cfg.DOSE_MAX_LIMIT)
    b[12] = d & 0xFF; b[13] = d >> 8
    b[14] = (1 if ablocked else 0) | (2 if first else 0)
    if len(cur) == 16 and cur == bytes(b):
        return ee_ok
    ee_w(_adapt_base(x), bytes(b))
    if not ee_ok: return False
    return update_crc2()
def save_tray(x, mv):
    ee_w(cfg.A_TRAY + x*2, u16(clamp(int(mv), 0, 65534)))
    if not ee_ok: return False
    b = ee_r(cfg.A_TCAL, 1)
    if not b: return False
    ee_w(cfg.A_TCAL, bytes([b[0] | (1 << x)]))
    if not ee_ok: return False
    return update_crc2()
