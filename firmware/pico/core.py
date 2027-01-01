import time, machine
from machine import Pin, ADC
import cfg, store, disp, link
from util import clamp, round10, u16, fmt_ts, jn, jb

OUT_DRAIN = Pin(cfg.PIN_OUT_DRAIN, Pin.OUT, value=cfg.RELAY_OFF)
OUT_PUMP  = Pin(cfg.PIN_OUT_PUMP,  Pin.OUT, value=cfg.RELAY_OFF)
OUT_V     = [Pin(p, Pin.OUT, value=cfg.RELAY_OFF) for p in cfg.PIN_OUT_V]
OUT_ESP   = Pin(cfg.PIN_OUT_ESP,   Pin.OUT, value=cfg.RELAY_OFF)
OUT_AUX   = Pin(cfg.PIN_OUT_AUX,   Pin.OUT, value=cfg.RELAY_OFF)
LED       = Pin(cfg.PIN_LED, Pin.OUT, value=0)
HB        = Pin(cfg.PIN_HB_ESP, Pin.IN)
SENS_PWR  = [Pin(p, Pin.OUT, value=0) for p in cfg.PIN_SENS_PWR]
FLOW_PIN  = [Pin(p, Pin.IN, Pin.PULL_UP) for p in cfg.PIN_FLOW]
VBAT_ADC  = ADC(cfg.PIN_VBAT)
try:
    import neopixel
    RGB = neopixel.NeoPixel(Pin(cfg.PIN_RGB, Pin.OUT), 1)
    RGB[0] = (0, 0, 0); RGB.write()
except:
    RGB = None
_rgb_cur = None; _rgb_blink_t = 0; _rgb_blink_on = True

now_ms = 0; now_ts = 0
fault = [set(), set()]; sysf = set()
last_watering = [0, 0]; last_done = [0, 0]
dose = list(cfg.DOSE_DEFAULT); dmax = [cfg.DOSE_MAX_LIMIT]*2
hist = [[0]*5, [0]*5]; hist_n = [0, 0]; corr = [0, 0]
ablocked = [False, False]; first_in_series = [True, True]
K_IMP_L = [0.0, 0.0]; dry = [3300]*2; wet = [1200]*2
THR_PCT = [25]*2; flow_ml_s = [5.0]*2; TAIL_ML = [2.0]*2
armed = [False]*2; rearm_ok = [True]*2
prev_pct = [None]*2; last_pct = [None]*2
LIGHT_THR = 0; commissioned = 0
tray_thr = [None, None]
auto_enabled = 1; remote_enabled = 1; plan_enabled = True
tray_alarm = [True]*2; tray_raw = [True]*2; tray_t = [0, 0]; tray_buf = [[], []]
tray_block_until = [0, 0]; _trem_prev = [0, 0]
ads_val = [0]*4; ads_ch = 0; ads_state = 0; ads_t = 0; ads_fails = 0; ads_ok = False
ads_seen = 0; ads_rec_t = None
moist_sum = [0.0]*2; moist_cnt = [0]*2
moist_state = 0; moist_t0 = 0; moist_reason = 0; next_moist_poll = 0
sync_req = False; sync_fresh = False; pct_ts = 0
drain_state = 0; drain_cycle = 0; drain_timer = 0
drain_ran = False; drain_done_ms = 0; drain_initialized = False
sess_state = [0, 0]; sess_manual = [False]*2; sess_remote = [False]*2
sess_base = [0]*2; sess_total = [0]*2; sess_target = [0]*2
sess_topups = [0]*2; sess_first = [False]*2; sess_reach_base = [False]*2
sess_t0 = [0]*2; sess_wait = [0]*2
d_vol = [0.0]*2; d_prev = [0]*2; d_last = [0]*2; d_start = [0]*2
pump_on = False; valve_on = [False]*2
manual_pending = None; manual_t = 0
remote_last_done = [-cfg.REMOTE_MIN_INTERVAL_MS]*2
aux_state = False; aux_since = 0
lux = -1; lux_fails = 0; lux_state = 0; lux_t = 0; lux_rec_t = None
temp_c = None; temp_ts = -cfg.TEMP_REFRESH_MS
env_present = False; env_addr = cfg.ADDR_ENV; env_cal = None; env_fails = 0; env_rec_t = None
rtc_ok = False; last_sync = 0; _hour_f = 0.0; _last_ts = 0
link_flags = 0; link_ts = 0; link_seen = False
vbat = 0.0; vbat_t = 0; _vbat_low = False; _vbat_low_cnt = 0
hb_prev = 0; hb_last = 0; hb_armed = False; hb_boot = 0
esp_pulse_until = 0; esp_cool = 0
cal_state = 0; cal_x = 0; cal_pulses = 0; cal_p0 = 0; cal_last = 0; cal_dry = False
cal_t0 = 0; cal_act = 0; cal_sec = 0.0
cal_tail_p0 = 0; cal_tail_p = 0; cal_ml = cfg.FLOW_CAL_ML
cm_state = 0; cm_phase = 0; cm_x = 0; cm_t0 = 0; cm_idle = 0
cm_mv = 0.0; cm_edge = False; cm_dry = [0.0]*2; cm_wet = [0.0]*2
tm_state = 0; tm_f = 0; tm_act = 0; tm_v = [2026, 1, 1, 0, 0]
reboot_req = False; escalate = False
_loop_bad_since = None; _loop_ok_since = None
flow_cnt = [0, 0]
_prog = None

def _irq0(p): flow_cnt[0] += 1
def _irq1(p): flow_cnt[1] += 1
def bind_progress(p):
    global _prog
    _prog = p
def beat():
    if not escalate and _prog is not None: _prog[0] += 1
def dirty(): disp.mark_all()
def _upd_hour():
    global _hour_f
    lt = time.localtime()
    _hour_f = lt[3] + lt[4] / 60.0
def _rl(pin, on): pin.value(cfg.RELAY_ON if on else cfg.RELAY_OFF)

def _apply_power():
    global pump_on
    want_v = [(sess_state[x] == 1) or (cal_state == 1 and cal_x == x) for x in (0, 1)]
    want_p = any(sess_state[x] == 1 and
                 time.ticks_diff(now_ms, d_start[x]) >= cfg.VALVE_LEAD_MS for x in (0, 1))
    if cal_state == 1:
        want_p = time.ticks_diff(now_ms, cal_t0) >= cfg.VALVE_LEAD_MS
    if not want_p and pump_on:
        _rl(OUT_PUMP, False); pump_on = False
    for x in (0, 1):
        if want_v[x] != valve_on[x]:
            _rl(OUT_V[x], want_v[x]); valve_on[x] = want_v[x]
    if want_p and not pump_on:
        _rl(OUT_PUMP, True); pump_on = True

def init():
    global now_ts, last_watering, last_done, dose, dmax, hist, hist_n, corr, ablocked
    global first_in_series, K_IMP_L, dry, wet, THR_PCT, flow_ml_s, TAIL_ML, armed
    global LIGHT_THR, commissioned, tray_thr, auto_enabled, remote_enabled, rearm_ok
    global prev_pct, next_moist_poll, last_sync, _loop_ok_since, plan_enabled
    global drain_initialized, hb_prev, hb_last, hb_boot, esp_cool, _last_ts
    store.set_recover_hook(dirty)
    store.set_progress_hook(beat)
    disp.set_beat(beat)
    FLOW_PIN[0].irq(trigger=Pin.IRQ_FALLING, handler=_irq0)
    FLOW_PIN[1].irq(trigger=Pin.IRQ_FALLING, handler=_irq1)
    ds3231_force24(); sync_rtc(); beat()
    now_ts = int(time.time()); _last_ts = now_ts; _upd_hour()
    S = store.load(now_ts)
    last_watering = S['lw']; last_done = S['ld']
    dose = S['dose']; dmax = S['dmax']; hist = S['hist']
    hist_n = S['hist_n']; corr = S['corr']; ablocked = S['ablocked']
    first_in_series = S['first']
    K_IMP_L = S['K']; dry = S['dry']; wet = S['wet']
    THR_PCT = S['thr']; flow_ml_s = S['flow']; TAIL_ML = S['tail']
    armed = S['armed']; LIGHT_THR = S['light']; commissioned = S['comm']
    tray_thr = S['tray']
    auto_enabled = S['auto']; remote_enabled = S['remote']
    rearm_ok = [bool(S['rearm'] & 1), bool(S['rearm'] & 2)]
    prev_pct = S['pct']
    drain_initialized = bool(commissioned) and tray_cal_ready()
    if store.initialized: sysf.add('EE_INIT')
    for x in (0, 1):
        tray_block_until[x] = now_ts + S['trem'][x]
        if S['prog'] & (1 << x):
            store.set_prog(x, False); last_done[x] = now_ts; store.save_ld(x, now_ts)
    fb = S['fbyte']
    if fb & 1: fault[0].add('DRY_RUN')
    if fb & 2: fault[0].add('TIMEOUT')
    if fb & 4: fault[1].add('DRY_RUN')
    if fb & 8: fault[1].add('TIMEOUT')
    if fb & 16: fault[0].add('DOSE_LIMIT')
    if fb & 32: fault[1].add('DOSE_LIMIT')
    store.faults_seed(fb)
    env_probe(); beat()
    if not env_present:
        store.recover_ext(); env_probe(); beat()
    plan_enabled = store.ok()
    next_moist_poll = now_ts; last_sync = now_ts
    hb_prev = HB.value(); hb_last = time.ticks_ms(); hb_boot = hb_last
    esp_cool = hb_last + cfg.ESP_COOLDOWN_MS
    _loop_ok_since = time.ticks_ms()
    _apply_power()
    rgb_update(time.ticks_ms())

def _rgb_want():
    if (escalate or 'HALT' in sysf or 'LOOP' in sysf
        or fault[0] or fault[1] or not rtc_ok or not store.ok()
        or ads_fails >= cfg.ADS_FAIL_MAX or 'SENS_BUS' in sysf
        or (vbat_t != 0 and not vbat_ok())
        or tray_blocked(0) or tray_blocked(1)
        or (cm_state == 0 and drain_state == 0
            and (tray_ao_wet_confirmed(0) or tray_ao_wet_confirmed(1)))):
        return cfg.RGB_ERR, True
    if (not commissioned or not tray_cal_ready() or 'TRAY_CAL' in sysf
        or ablocked[0] or ablocked[1] or 'EE_INIT' in sysf):
        return cfg.RGB_WARN, True
    if not sess_idle():
        return cfg.RGB_WATER, False
    if drain_state == 2:
        return cfg.RGB_DRAIN, True
    if drain_state:
        return cfg.RGB_DRAIN, False
    if moist_state == 1 or cal_state or cm_state or tm_state or aux_state or not remote_enabled:
        return cfg.RGB_MODE, False
    return cfg.RGB_OK, False

def rgb_update(ms):
    global _rgb_cur, _rgb_blink_t, _rgb_blink_on
    if RGB is None: return
    col, blink = _rgb_want()
    if blink:
        if _rgb_cur is None or _rgb_cur not in (col, (0, 0, 0)):
            _rgb_blink_t = ms; _rgb_blink_on = True
        elif time.ticks_diff(ms, _rgb_blink_t) >= cfg.RGB_BLINK_MS:
            _rgb_blink_t = ms; _rgb_blink_on = not _rgb_blink_on
        out = col if _rgb_blink_on else (0, 0, 0)
    else:
        _rgb_blink_on = True; _rgb_blink_t = ms
        out = col
    if out == _rgb_cur: return
    _rgb_cur = out
    try:
        RGB[0] = out; RGB.write()
    except:
        pass

def _shift_clock(dt):
    global next_moist_poll, last_sync
    if dt <= 0: return
    for x in (0, 1):
        if last_watering[x] > 0:
            last_watering[x] = max(0, last_watering[x] - dt)
        if last_done[x] > 0:
            last_done[x] = max(0, last_done[x] - dt)
        if tray_block_until[x] > 0:
            tray_block_until[x] = max(0, tray_block_until[x] - dt)
    if next_moist_poll > 0:
        next_moist_poll = max(0, next_moist_poll - dt)
    if last_sync > 0:
        last_sync = max(0, last_sync - dt)

def rtc_read():
    for _ in range(2):
        try: return store.i2c.readfrom_mem(cfg.ADDR_RTC, 0x00, 7)
        except: store.recover()
    return None
def rtc_status():
    for _ in range(2):
        try: return store.i2c.readfrom_mem(cfg.ADDR_RTC, 0x0F, 1)[0]
        except: store.recover()
    return None
def ds3231_force24():
    try:
        h = store.i2c.readfrom_mem(cfg.ADDR_RTC, 0x02, 1)[0]
        if h & 0x40:
            hr = ((h >> 4) & 1)*10 + (h & 0x0F)
            h24 = (hr % 12) + (12 if h & 0x20 else 0)
            store.i2c.writeto_mem(cfg.ADDR_RTC, 0x02,
                                  bytes([((h24//10) << 4) | (h24 % 10)]))
    except: pass
def sync_rtc():
    global rtc_ok
    rtc_ok = False
    d = rtc_read()
    if not d: return
    if d[2] & 0x40:
        ds3231_force24(); d = rtc_read()
        if not d or (d[2] & 0x40): return
    st = rtc_status()
    if st is None or (st & 0x80): return
    b = lambda x: (x >> 4)*10 + (x & 0x0F)
    dt = (2000 + b(d[6] & 0x7F), b(d[5] & 0x1F), b(d[4] & 0x3F), 0,
          b(d[2] & 0x3F), b(d[1] & 0x7F), b(d[0] & 0x7F), 0)
    if not (2020 <= dt[0] <= 2099 and 1 <= dt[1] <= 12 and 1 <= dt[2] <= 31
            and 0 <= dt[4] <= 23 and 0 <= dt[5] <= 59 and 0 <= dt[6] <= 59):
        return
    try:
        machine.RTC().datetime(dt); rtc_ok = True; _upd_hour()
    except: pass
def set_rtc(y, mo, d, h, mi, s=0, dow=1):
    global _last_ts
    ds3231_force24()
    bcd = lambda v: ((v//10) << 4) | (v % 10)
    store.i2c.writeto_mem(cfg.ADDR_RTC, 0x00,
        bytes([bcd(s), bcd(mi), bcd(h) & 0x3F, dow, bcd(d), bcd(mo), bcd(y-2000)]))
    st = store.i2c.readfrom_mem(cfg.ADDR_RTC, 0x0F, 1)[0]
    store.i2c.writeto_mem(cfg.ADDR_RTC, 0x0F, bytes([st & ~0x80]))
    prev = int(time.time())
    sync_rtc()
    cur = int(time.time())
    if cur >= 1577836800 and prev >= 1577836800 and cur < prev:
        _shift_clock(prev - cur)
        _last_ts = cur

def _median(buf):
    s = sorted(buf); n = len(s)
    if n & 1: return s[n >> 1]
    return (s[(n >> 1) - 1] + s[n >> 1]) * 0.5

def ads_step(ms):
    global ads_state, ads_t, ads_ch, ads_fails, ads_ok, ads_seen, ads_rec_t
    if ads_state == 0:
        if time.ticks_diff(ms, ads_t) < cfg.ADS_PERIOD_MS: return
        mux = 4 + ads_ch
        w = 0x8383 | (mux << 12)
        try:
            store.i2c.writeto_mem(cfg.ADDR_ADS, 0x01, bytes([w >> 8, w & 0xFF]))
            ads_state = 1; ads_t = ms
        except:
            if ads_rec_t is None or time.ticks_diff(ms, ads_rec_t) >= cfg.SENS_RECOVER_MS:
                store.recover(); ads_rec_t = ms
            ads_fails += 1; ads_t = ms
            if ads_fails >= cfg.ADS_FAIL_MAX:
                ads_ok = False; ads_seen = 0; tray_buf[0] = []; tray_buf[1] = []
    elif time.ticks_diff(ms, ads_t) >= cfg.ADS_WAIT_MS:
        try:
            d = store.i2c.readfrom_mem(cfg.ADDR_ADS, 0x00, 2)
            raw = (d[0] << 8) | d[1]
            if raw > 32767: raw -= 65536
            mv = raw * 0.125
            if ads_ch >= 2:
                tb = tray_buf[ads_ch - 2]
                tb.append(mv)
                if len(tb) > cfg.TRAY_MED_N: del tb[0]
                ads_val[ads_ch] = _median(tb)
            else:
                ads_val[ads_ch] = mv
            ads_fails = 0; ads_seen |= (1 << ads_ch)
            if ads_seen == 0x0F: ads_ok = True
            if moist_state == 1 and ads_ch < 2:
                moist_sum[ads_ch] += mv; moist_cnt[ads_ch] += 1
            elif cm_state in (1, 4) and ads_ch == cm_x:
                moist_sum[ads_ch] += mv; moist_cnt[ads_ch] += 1
        except:
            if ads_rec_t is None or time.ticks_diff(ms, ads_rec_t) >= cfg.SENS_RECOVER_MS:
                store.recover(); ads_rec_t = ms
            ads_fails += 1
            if ads_fails >= cfg.ADS_FAIL_MAX:
                ads_ok = False; ads_seen = 0; tray_buf[0] = []; tray_buf[1] = []
        ads_ch = (ads_ch + 1) & 3
        ads_state = 0; ads_t = ms

def lux_step(ms):
    global lux, lux_fails, lux_state, lux_t, lux_rec_t
    if lux_state == 0:
        if time.ticks_diff(ms, lux_t) < cfg.LUX_PERIOD_MS: return
        try:
            store.i2c_ext.writeto(cfg.ADDR_LUX, bytes([cfg.BH_CMD]))
            lux_state = 1; lux_t = ms
        except:
            if lux_rec_t is None or time.ticks_diff(ms, lux_rec_t) >= cfg.SENS_RECOVER_MS:
                store.recover_ext(); lux_rec_t = ms
            lux_fails += 1; lux = -1; lux_t = ms
    elif time.ticks_diff(ms, lux_t) >= cfg.LUX_WAIT_MS:
        try:
            d = store.i2c_ext.readfrom(cfg.ADDR_LUX, 2)
            lux = ((d[0] << 8) | d[1]) / 1.2; lux_fails = 0
        except:
            if lux_rec_t is None or time.ticks_diff(ms, lux_rec_t) >= cfg.SENS_RECOVER_MS:
                store.recover_ext(); lux_rec_t = ms
            lux_fails += 1; lux = -1
        lux_state = 0; lux_t = ms
def read_lux_sync():
    global lux_fails
    for _ in range(2):
        try:
            store.i2c_ext.writeto(cfg.ADDR_LUX, bytes([cfg.BH_CMD]))
            time.sleep_ms(cfg.LUX_WAIT_MS); beat()
            d = store.i2c_ext.readfrom(cfg.ADDR_LUX, 2)
            lux_fails = 0
            return ((d[0] << 8) | d[1]) / 1.2
        except:
            store.recover_ext()
    lux_fails += 1
    return -1
def _s16(b):
    v = int.from_bytes(b, 'little')
    return v - 0x10000 if v >= 0x8000 else v
def env_probe():
    global env_present, env_addr, env_cal
    env_present = False; env_cal = None
    for addr in (cfg.ADDR_ENV, cfg.ENV_ADDR_ALT):
        try:
            if store.i2c_ext.readfrom_mem(addr, 0xD0, 1)[0] not in (0x58, 0x60): continue
            store.i2c_ext.writeto_mem(addr, 0xE0, bytes([0xB6])); time.sleep_ms(10)
            cal = store.i2c_ext.readfrom_mem(addr, 0x88, 24)
            if len(cal) != 24: continue
            t1 = int.from_bytes(cal[0:2], 'little')
            t2 = _s16(cal[2:4]); t3 = _s16(cal[4:6])
            if t1 == 0 or t1 == 0xFFFF: continue
            store.i2c_ext.writeto_mem(addr, 0xF5, bytes([0xA0]))
            store.i2c_ext.writeto_mem(addr, 0xF4, bytes([0x23]))
            env_addr = addr; env_cal = (t1, t2, t3); env_present = True
            return
        except: continue
def env_refresh():
    global temp_c, env_fails, env_present, temp_ts, env_rec_t
    temp_ts = now_ms
    if not env_present: return
    try:
        raw = store.i2c_ext.readfrom_mem(env_addr, 0xFA, 3)
        a = ((raw[0] << 16) | (raw[1] << 8) | raw[2]) >> 4
        if a == 0x80000: raise ValueError
        t1, t2, t3 = env_cal
        v1 = (a/16384.0 - t1/1024.0) * t2
        v2 = ((a/131072.0 - t1/8192.0) ** 2) * t3
        temp_c = round((v1 + v2)/5120.0, 1); env_fails = 0
    except:
        if env_rec_t is None or time.ticks_diff(now_ms, env_rec_t) >= cfg.SENS_RECOVER_MS:
            store.recover_ext(); env_rec_t = now_ms
        env_fails += 1
        if env_fails >= 3: env_present = False; temp_c = None

def moist_mean(x):
    if moist_cnt[x] == 0: return None, True
    mv = moist_sum[x] / moist_cnt[x]
    if mv < 50 or mv > 3250: return None, True
    return mv, False
def moist_pct(x, mv):
    if dry[x] == wet[x]: return None
    return clamp(100.0*(dry[x]-mv)/(dry[x]-wet[x]), 0.0, 100.0)
def tray_ao_wet(x):
    if not ads_ok or tray_thr[x] is None: return True
    return ads_val[2 + x] >= tray_thr[x]
def tray_ao_wet_confirmed(x):
    if not ads_ok or tray_thr[x] is None: return False
    return ads_val[2 + x] >= tray_thr[x]
def tray_wet(x):
    if not ads_ok or tray_thr[x] is None: return True
    return tray_alarm[x] or tray_ao_wet(x)
def tray_ok(x): return not tray_wet(x)
def tray_blocked(x): return now_ts < tray_block_until[x]
def tray_update(ms):
    for x in (0, 1):
        w = tray_ao_wet(x)
        if w:
            if not tray_alarm[x]:
                tray_alarm[x] = True; dirty()
            tray_raw[x] = True; tray_t[x] = ms
        else:
            if tray_raw[x]:
                tray_raw[x] = False; tray_t[x] = ms
            elif tray_alarm[x] and time.ticks_diff(ms, tray_t[x]) >= cfg.TRAY_DEB_MS:
                tray_alarm[x] = False; dirty()
        if tray_thr[x] is not None and ads_ok:
            v = ads_val[2 + x]
            if v < cfg.TRAY_AO_MIN_MV or v > cfg.TRAY_AO_MAX_MV:
                fault[x].add('TRAY_SENS')
            else:
                fault[x].discard('TRAY_SENS')
        else:
            fault[x].discard('TRAY_SENS')
def vbat_update(ms):
    global vbat, vbat_t, _vbat_low, _vbat_low_cnt
    if time.ticks_diff(ms, vbat_t) < 1000: return
    vbat_t = ms
    s = 0
    for _ in range(8): s += VBAT_ADC.read_u16()
    mv = (s/8.0)*3300.0/65535.0
    vbat = round(mv*cfg.VBAT_DIV/1000.0, 2)
    if vbat < cfg.VBAT_MIN:
        _vbat_low_cnt += 1
        if _vbat_low_cnt >= cfg.VBAT_LOW_N: _vbat_low = True
    elif vbat >= cfg.VBAT_MIN + cfg.VBAT_HYST:
        _vbat_low_cnt = 0; _vbat_low = False
    else:
        _vbat_low_cnt = 0
def vbat_ok():
    return vbat >= (cfg.VBAT_MIN + cfg.VBAT_HYST if _vbat_low else cfg.VBAT_MIN)

def aux_set(v):
    global aux_state, aux_since
    aux_state = bool(v)
    aux_since = now_ms if v else 0
    _rl(OUT_AUX, aux_state)
    dirty()
def set_thr(x, v):
    v = clamp(int(v), 0, cfg.THR_MAX)
    THR_PCT[x] = v
    ok = store.save_thr(x, v); dirty()
    return ok
def set_dose(x, d, m):
    global ablocked
    m = clamp(int(m), cfg.VOL_MIN, cfg.DOSE_MAX_LIMIT)
    d = clamp(int(d), cfg.VOL_MIN, m)
    dose[x] = d; dmax[x] = m
    hist[x] = [0]*5; hist_n[x] = 0; corr[x] = 0
    first_in_series[x] = True
    ablocked[x] = False
    fault[x].discard('DOSE_LIMIT')
    ok = store.save_dose(x, d)
    if not store.save_adapt(x, hist[x], 0, 0, m, False, True): ok = False
    store.faults_save(fault)
    dirty()
    return ok
def set_tray_thr(x, mv):
    global drain_initialized
    tray_thr[x] = int(mv)
    ok = store.save_tray(x, mv)
    if tray_cal_ready():
        sysf.discard('TRAY_CAL')
        drain_initialized = True
    dirty()
    return ok
def modes_idle(): return cal_state == 0 and cm_state == 0 and tm_state == 0
def sess_idle(): return sess_state[0] == 0 and sess_state[1] == 0
def tray_cal_ready():
    return tray_thr[0] is not None and tray_thr[1] is not None
def may_start():
    if not rtc_ok: return False
    h = _hour_f
    if h < cfg.WIN_LIGHT_EARLIEST: return False
    if cfg.WIN_LIGHT_EARLIEST <= h < cfg.WIN_MORN_END:
        if LIGHT_THR > 0 and lux >= LIGHT_THR: return True
        return cfg.WIN_MORN_START <= h < cfg.WIN_MORN_END
    if cfg.WIN_MORN_END <= h < cfg.WIN_EVE_START: return False
    if cfg.WIN_EVE_START <= h < cfg.WIN_EVE_END: return True
    return False

def _start_segment(x, ml):
    sess_state[x] = 1
    sess_target[x] = ml
    d_vol[x] = 0.0; d_prev[x] = flow_cnt[x]
    d_start[x] = now_ms; d_last[x] = now_ms
    _apply_power(); dirty()
def start_session(x, base, manual, remote=False):
    if escalate: return False
    if not sess_idle() or not modes_idle() or moist_state == 1: return False
    if K_IMP_L[x] <= 0: return False
    if manual:
        if base not in cfg.MANUAL_VOLUMES: return False
        if remote and time.ticks_diff(now_ms, remote_last_done[x]) < cfg.REMOTE_MIN_INTERVAL_MS:
            return False
        if ads_ok and tray_thr[x] is not None and tray_ao_wet(x):
            return False
    else:
        if not tray_ok(x): return False
        if tray_blocked(x) or ablocked[x]: return False
        if now_ts - last_done[x] < cfg.MIN_INT: return False
        if now_ts - last_watering[x] < cfg.POST_WET: return False
        if not tray_cal_ready(): return False
        if not vbat_ok(): return False
        store.set_prog(x, True)
    sess_manual[x] = manual; sess_remote[x] = remote
    sess_first[x] = (not manual) and first_in_series[x]
    sess_base[x] = base; sess_total[x] = base
    sess_topups[x] = 0; sess_reach_base[x] = False
    sess_t0[x] = now_ms
    _start_segment(x, base)
    return True
def start_manual(x, ml, remote=False): return start_session(x, ml, True, remote)
def _clear_flow_faults(x):
    ch = False
    for f in ('DRY_RUN', 'TIMEOUT'):
        if f in fault[x]: fault[x].discard(f); ch = True
    if ch: store.faults_save(fault)
def _sess_finish(x, reached, cause):
    global ablocked
    manual = sess_manual[x]; remote = sess_remote[x]
    sess_state[x] = 0
    _apply_power()
    if not manual: store.set_prog(x, False)
    if manual:
        if reached:
            if not remote: _clear_flow_faults(x)
        else:
            if cause == 'dry':
                fault[x].add('DRY_RUN')
                if not remote: store.faults_save(fault)
            elif cause == 'timeout':
                fault[x].add('TIMEOUT')
                if not remote: store.faults_save(fault)
            elif cause == 'tray':
                tray_block_until[x] = now_ts + cfg.TRAY_BLOCK_S
                if not remote: store.save_trem(x, cfg.TRAY_BLOCK_S)
        if remote:
            remote_last_done[x] = now_ms
            link.event(cfg.EVT_REMOTE_DONE, x,
                       bytes([1 if reached else 0]) + u16(int(sess_total[x])))
        dirty(); return
    if cause in ('dry', 'timeout'):
        fault[x].add('DRY_RUN' if cause == 'dry' else 'TIMEOUT')
        store.faults_save(fault)
        last_done[x] = int(time.time()); store.save_ld(x, last_done[x])
        dirty(); return
    if cause == 'tray' and not reached:
        tray_block_until[x] = now_ts + cfg.TRAY_BLOCK_S
        store.save_trem(x, cfg.TRAY_BLOCK_S)
    if cause != 'limit':
        h = hist[x]; n = hist_n[x]
        if n < cfg.DOSE_HIST_N:
            h[n] = sess_total[x]; n += 1
        else:
            h[4] = sess_total[x]; n = cfg.DOSE_HIST_N
        hist_n[x] = n
        if first_in_series[x]:
            first_in_series[x] = False
        elif sess_reach_base[x]:
            pass
        else:
            dose[x] = min(sess_total[x], dmax[x])
            corr[x] += 1
        if hist_n[x] >= cfg.DOSE_HIST_N:
            avg = round10(sum(h[:cfg.DOSE_HIST_N]) / float(cfg.DOSE_HIST_N))
            dose[x] = clamp(avg, cfg.VOL_MIN, dmax[x])
            hist[x] = [0]*5; hist_n[x] = 0; corr[x] = 0
            first_in_series[x] = True
        store.save_dose(x, dose[x])
        store.save_adapt(x, hist[x], hist_n[x], corr[x], dmax[x],
                         ablocked[x], first_in_series[x])
    last_done[x] = int(time.time()); store.save_ld(x, last_done[x])
    last_watering[x] = last_done[x]; store.save_lw(x, last_watering[x])
    store.set_armed(x, False); armed[x] = False
    store.set_rearm(x, False); rearm_ok[x] = False
    dirty()

def cancel_measure():
    global moist_state, sync_req, sync_fresh
    if moist_state == 1:
        SENS_PWR[0].value(0); SENS_PWR[1].value(0)
    moist_state = 0; sync_req = False; sync_fresh = False
def cancel_manual_pending():
    global manual_pending
    if manual_pending is not None:
        manual_pending = None
        return "MAN CANCEL"
    return None

def tm_days(y, m):
    if m in (1,3,5,7,8,10,12): return 31
    if m in (4,6,9,11): return 30
    return 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28
def tm_clamp():
    tm_v[0] = clamp(tm_v[0], 2020, 2099)
    tm_v[1] = clamp(tm_v[1], 1, 12)
    tm_v[2] = clamp(tm_v[2], 1, tm_days(tm_v[0], tm_v[1]))
    tm_v[3] = clamp(tm_v[3], 0, 23)
    tm_v[4] = clamp(tm_v[4], 0, 59)
def tm_enter():
    global tm_state, tm_f, tm_act
    cancel_measure(); cancel_manual_pending()
    lt = time.localtime()
    tm_v[:] = [lt[0], lt[1], lt[2], lt[3], lt[4]]
    if tm_v[0] < 2020: tm_v[:] = [2026, 1, 1, 0, 0]
    tm_f = 0; tm_state = 1; tm_act = now_ms; dirty()
def tm_step(d):
    global tm_act
    tm_v[tm_f] += d; tm_clamp(); tm_act = now_ms; dirty()
def tm_next():
    global tm_f, tm_act
    tm_f = (tm_f + 1) % len(cfg.TM_NAMES); tm_act = now_ms; dirty()
def tm_abort():
    global tm_state
    tm_state = 0; dirty()
def tm_commit():
    global tm_state
    try:
        set_rtc(tm_v[0], tm_v[1], tm_v[2], tm_v[3], tm_v[4], 0)
    except:
        store.recover(); tm_state = 0; dirty(); return "TIME FAIL"
    tm_state = 0; dirty()
    return "TIME SET" if rtc_ok else "TIME FAIL"

def cm_enter():
    global cm_state, cm_phase, cm_x, cm_t0, cm_idle
    cancel_measure(); cancel_manual_pending()
    cm_state = 1; cm_phase = 0; cm_x = 0
    cm_t0 = cm_idle = now_ms
    SENS_PWR[0].value(0); SENS_PWR[1].value(0)
    SENS_PWR[cm_x].value(1)
    moist_sum[cm_x] = 0.0; moist_cnt[cm_x] = 0
    dirty()
def cm_exit(s):
    global cm_state
    SENS_PWR[0].value(0); SENS_PWR[1].value(0)
    cm_state = 0; dirty()
    return s
def cm_confirm():
    global cm_state, cm_phase, cm_x, cm_t0, cm_idle, commissioned
    global last_pct, prev_pct, drain_initialized
    cm_idle = now_ms
    if cm_phase == 0:
        cm_dry[cm_x] = cm_mv
        SENS_PWR[0].value(0); SENS_PWR[1].value(0)
        cm_t0 = now_ms; cm_state = 3; dirty()
        return None
    cm_wet[cm_x] = cm_mv
    if cm_x == 0:
        moist_sum[0] = 0.0; moist_cnt[0] = 0
        cm_x = 1; cm_phase = 0; cm_state = 1; cm_t0 = now_ms
        SENS_PWR[0].value(0); SENS_PWR[1].value(0)
        SENS_PWR[cm_x].value(1)
        moist_sum[cm_x] = 0.0; moist_cnt[cm_x] = 0
        dirty()
        return None
    bad = None
    for x in (0, 1):
        if cm_dry[x] <= cm_wet[x]: bad = "CAL POL"
        elif cm_dry[x] - cm_wet[x] < cfg.CAL_MIN_SPAN_MV: bad = "CAL SPAN"
    if bad: return cm_exit(bad)
    t = int(time.time()); good = True
    for x in (0, 1):
        if not store.save_dry(x, cm_dry[x]): good = False
        if not store.save_wet(x, cm_wet[x]): good = False
        if not store.save_thr(x, cfg.THR_DEFAULT): good = False
        dry[x] = int(cm_dry[x]); wet[x] = int(cm_wet[x]); THR_PCT[x] = cfg.THR_DEFAULT
        store.set_armed(x, False); armed[x] = False
        store.set_rearm(x, True); rearm_ok[x] = True
        last_pct[x] = 100.0; prev_pct[x] = 100.0
        last_watering[x] = t; last_done[x] = t
        store.save_lw(x, t); store.save_ld(x, t)
    if not store.save_pct(last_pct): good = False
    if not store.save_comm(1): good = False
    commissioned = 1
    if tray_cal_ready(): drain_initialized = True
    if good: good = store.update_crc()
    if good: sysf.discard('EE_INIT')
    SENS_PWR[0].value(0); SENS_PWR[1].value(0)
    cm_state = 0; dirty()
    return "CAL DONE" if good else "CAL VOLATILE"

def cm_tray_done():
    global cm_state, cm_t0
    if cm_state != 3: return
    SENS_PWR[0].value(0); SENS_PWR[1].value(0)
    cm_t0 = now_ms; cm_state = 4; dirty()
def cm_retry():
    global cm_state, cm_phase, cm_t0, cm_idle
    if cm_state != 5: return
    cm_phase = 0; cm_t0 = cm_idle = now_ms
    SENS_PWR[0].value(0); SENS_PWR[1].value(0)
    SENS_PWR[cm_x].value(1)
    moist_sum[cm_x] = 0.0; moist_cnt[cm_x] = 0
    cm_state = 1; dirty()

def cal_start(x):
    global cal_state, cal_x, cal_pulses, cal_p0, cal_last, cal_dry, cal_t0, cal_act
    cancel_measure(); cancel_manual_pending()
    cal_x = x; cal_state = 1; cal_pulses = 0; cal_dry = False
    cal_p0 = flow_cnt[x]; cal_t0 = now_ms; cal_last = now_ms; cal_act = cal_t0
    _apply_power(); dirty()
def cal_abort():
    global cal_state
    cal_state = 0
    _apply_power(); dirty()
    return "CAL ABORT"
def cal_save():
    global cal_state
    if cal_pulses <= 0:
        cal_state = 0; dirty(); return "CAL NO FLOW"
    Kn = cal_pulses / (cal_ml / 1000.0)
    tl = min(cal_tail_p * 1000.0 / Kn, cfg.FLOW_CAL_ML * 0.5)
    if not (0 < Kn <= cfg.K_MAX) or not (0 <= tl <= 1000):
        cal_state = 0; dirty(); return "CAL RANGE"
    good = store.save_K(cal_x, Kn); K_IMP_L[cal_x] = Kn
    if cal_sec > 0.5:
        f = cal_ml / cal_sec
        if store.save_flow(cal_x, f): flow_ml_s[cal_x] = f
        else: flow_ml_s[cal_x] = f; good = False
    if store.save_tail(cal_x, tl): TAIL_ML[cal_x] = tl
    else: TAIL_ML[cal_x] = tl; good = False
    if good: good = store.update_crc()
    if good: sysf.discard('EE_INIT')
    cal_state = 0; dirty()
    return "FLOW saved" if good else "CAL VOLATILE"
def cal_set_ml(d):
    global cal_ml, cal_act
    cal_ml = clamp(cal_ml + d, 1, 2000); cal_act = now_ms; dirty()

def set_auto(v):
    global auto_enabled
    auto_enabled = 1 if v else 0
    store.save_auto(auto_enabled)
def set_remote(v):
    global remote_enabled
    remote_enabled = 1 if v else 0
    store.save_remote(remote_enabled)

def build_status():
    fl = 0
    if 'DISP' in sysf: fl |= cfg.F_DISP
    if 'LOOP' in sysf: fl |= cfg.F_LOOP
    if not rtc_ok:     fl |= cfg.F_RTC
    if not store.ok(): fl |= cfg.F_EE
    if lux_fails >= cfg.LUX_FAIL_MAX: fl |= cfg.F_LUX
    if 'EE_INIT' in sysf: fl |= cfg.F_EEINIT
    if 'LINK' in sysf: fl |= cfg.F_LINK
    if moist_state == 1: fl |= cfg.F_MEAS
    if manual_pending is not None: fl |= cfg.F_QUEUE
    if escalate: fl |= cfg.F_HALT
    if drain_state: fl |= cfg.F_DRAIN
    if 'ESP' in sysf: fl |= cfg.F_ESP
    if 'SENS_BUS' in sysf: fl |= cfg.F_SENSBUS
    if not tray_cal_ready(): fl |= cfg.F_TRAYCAL
    if not vbat_ok(): fl |= cfg.F_VBAT
    m0 = None if last_pct[0] is None else int(last_pct[0])
    m1 = None if last_pct[1] is None else int(last_pct[1])
    tw0 = tray_wet(0); tw1 = tray_wet(1)
    return ('{"datetime":"%s","moisture":[%s,%s],"light":%s,"light_thr":%d,'
            '"last_watering":["%s","%s"],"temperature":%s,"auto_enabled":%s,'
            '"remote_enabled":%s,"aux":[%s,false],"dose":[%d,%d],'
            '"dose_max":[%d,%d],"auto_blocked":[%s,%s],"tray":[%s,%s],'
            '"vbat":%s,"flags":%d}' % (
        fmt_ts(now_ts), jn(m0), jn(m1),
        jn(int(lux) if lux >= 0 else None), LIGHT_THR,
        fmt_ts(last_watering[0]), fmt_ts(last_watering[1]),
        jn(temp_c), jb(auto_enabled), jb(remote_enabled), jb(aux_state),
        dose[0], dose[1], dmax[0], dmax[1],
        jb(ablocked[0]), jb(ablocked[1]),
        jb(tw0), jb(tw1), jn(vbat), fl)).encode()

def remote_handler(code, ch, pl):
    global reboot_req, link_flags, link_ts, link_seen
    if code == cfg.CMD_STATUS: return cfg.RSP_OK, build_status()
    if code == cfg.CMD_LINK:
        if len(pl) >= 1:
            link_flags = pl[0]; link_ts = now_ms; link_seen = True
        return cfg.RSP_OK, None
    if code == cfg.CMD_REMOTE_ON:  set_remote(True);  return cfg.RSP_OK, None
    if code == cfg.CMD_REMOTE_OFF: set_remote(False); return cfg.RSP_OK, None
    if not remote_enabled: return cfg.RSP_DENIED, None
    if code == cfg.CMD_AUTO_ON:  set_auto(True);  return cfg.RSP_OK, None
    if code == cfg.CMD_AUTO_OFF: set_auto(False); return cfg.RSP_OK, None
    if code == cfg.CMD_REBOOT:
        if not sess_idle() or moist_state == 1 or not modes_idle() \
           or manual_pending is not None:
            return cfg.RSP_BUSY, None
        reboot_req = True
        return cfg.RSP_OK, None
    if code in (cfg.CMD_AUX_ON, cfg.CMD_AUX_OFF):
        if ch != 0: return cfg.RSP_BAD_ARGS, None
        aux_set(code == cfg.CMD_AUX_ON)
        return cfg.RSP_OK, None
    if code in (cfg.CMD_W100, cfg.CMD_W200, cfg.CMD_W300):
        if ch not in (0, 1): return cfg.RSP_BAD_ARGS, None
        ml = 100 if code == cfg.CMD_W100 else (200 if code == cfg.CMD_W200 else 300)
        if escalate: return cfg.RSP_DENIED, None
        if not sess_idle() or not modes_idle(): return cfg.RSP_BUSY, None
        if moist_state == 1: return cfg.RSP_BUSY, None
        if not tray_ok(ch): return cfg.RSP_DENIED, None
        if K_IMP_L[ch] <= 0: return cfg.RSP_FAULT, None
        if start_manual(ch, ml, True): return cfg.RSP_OK, None
        return cfg.RSP_BUSY, None
    return cfg.RSP_BAD_ARGS, None

def failsafe():
    global manual_pending, tm_state, drain_state, pump_on, esp_pulse_until, esp_cool
    _rl(OUT_PUMP, False); pump_on = False
    for x in (0, 1):
        _rl(OUT_V[x], False); valve_on[x] = False
        if sess_state[x]:
            if not sess_manual[x] and not sess_remote[x]:
                try:
                    last_done[x] = int(time.time())
                    store.save_ld(x, last_done[x])
                    store.set_prog(x, False)
                except: pass
        sess_state[x] = 0
    _rl(OUT_DRAIN, False); drain_state = 0
    _rl(OUT_ESP, False); esp_pulse_until = 0; esp_cool = now_ms + cfg.ESP_COOLDOWN_MS
    manual_pending = None
    tm_state = 0
    try: cancel_measure()
    except: pass
    try:
        if cal_state: cal_abort()
        if cm_state:  cm_exit("CAL ABORT")
    except: pass
    sysf.discard('MEAS'); sysf.discard('QUEUE'); sysf.discard('DRAIN')
    rgb_update(now_ms)
    dirty()
def loop_ok(ms):
    global _loop_bad_since
    _loop_bad_since = None
    if 'LOOP' in sysf and _loop_ok_since is not None \
       and time.ticks_diff(ms, _loop_ok_since) >= cfg.LOOP_CLEAR_MS:
        sysf.discard('LOOP')
def loop_bad(ms):
    global _loop_bad_since, _loop_ok_since, escalate
    if _loop_bad_since is None: _loop_bad_since = ms
    _loop_ok_since = ms
    sysf.add('LOOP')
    if time.ticks_diff(ms, _loop_bad_since) >= cfg.LOOP_ESCALATE_MS:
        escalate = True
        sysf.add('HALT')

def _ready(x):
    return (tray_ok(x) and not tray_blocked(x) and last_pct[x] is not None
            and K_IMP_L[x] > 0 and not ablocked[x] and tray_cal_ready() and vbat_ok()
            and (armed[x] or (plan_enabled and now_ts - last_watering[x] >= cfg.PLAN))
            and now_ts - last_done[x] >= cfg.MIN_INT
            and now_ts - last_watering[x] >= cfg.POST_WET)

def esp_watch(ms):
    global hb_prev, hb_last, hb_armed, esp_pulse_until, esp_cool
    lv = HB.value()
    if lv != hb_prev:
        hb_prev = lv; hb_last = ms
        if not hb_armed:
            hb_armed = True; esp_cool = ms + cfg.ESP_COOLDOWN_MS
    if not hb_armed and time.ticks_diff(ms, hb_boot) > cfg.ESP_ARM_FALLBACK_MS:
        hb_armed = True; esp_cool = ms + cfg.ESP_COOLDOWN_MS
    if esp_pulse_until:
        if time.ticks_diff(ms, esp_pulse_until) >= 0:
            _rl(OUT_ESP, False)
            esp_pulse_until = 0
            esp_cool = ms + cfg.ESP_COOLDOWN_MS
            hb_last = ms
        return
    if hb_armed and time.ticks_diff(ms, esp_cool) >= 0 \
       and time.ticks_diff(ms, hb_last) > cfg.ESP_HB_TIMEOUT_MS:
        _rl(OUT_ESP, True)
        esp_pulse_until = ms + cfg.ESP_RESET_PULSE_MS

def task_fast(ms, ts):
    global now_ms, now_ts, plan_enabled, moist_state, moist_t0, moist_reason
    global next_moist_poll, sync_req, sync_fresh, pct_ts, prev_pct, last_pct
    global manual_pending, cal_state, cal_sec, cal_tail_p0, cal_p0
    global cal_pulses, cal_t0, cal_ml, cal_act, cal_tail_p
    global cm_state, cm_phase, cm_t0, cm_idle, cm_mv, cm_edge, tm_state
    global drain_state, drain_cycle, drain_timer, drain_ran, drain_done_ms
    global drain_initialized, ads_ok, _last_ts, cal_last, cal_dry
    now_ms = ms; now_ts = ts
    if ts >= 1577836800:
        if _last_ts >= 1577836800 and ts < _last_ts:
            _shift_clock(_last_ts - ts)
        _last_ts = ts
    plan_enabled = store.ok()
    ads_step(ms); tray_update(ms); lux_step(ms); vbat_update(ms); esp_watch(ms)
    if rtc_ok: sysf.discard('RTC')
    else:      sysf.add('RTC')
    if store.ok(): sysf.discard('EE')
    else:          sysf.add('EE')
    if lux_fails >= cfg.LUX_FAIL_MAX: sysf.add('LUX')
    else:                             sysf.discard('LUX')
    ads_ok = (ads_seen == 0x0F) and (ads_fails < cfg.ADS_FAIL_MAX)
    if ads_ok: sysf.discard('SENS_BUS')
    else:      sysf.add('SENS_BUS')
    if tray_cal_ready(): sysf.discard('TRAY_CAL')
    else:                sysf.add('TRAY_CAL')
    if vbat_ok(): sysf.discard('VBAT_LOW')
    else:         sysf.add('VBAT_LOW')
    for x in (0, 1):
        if dry[x] == wet[x]: fault[x].add('MOIST_CAL')
        else:                fault[x].discard('MOIST_CAL')
        if K_IMP_L[x] <= 0:  fault[x].add('FLOW_CAL')
        else:                fault[x].discard('FLOW_CAL')
    if store.ok(): store.faults_save(fault)

    if moist_state == 0 and sess_idle() and modes_idle() and drain_state != 2:
        if sync_req or now_ts >= next_moist_poll:
            moist_reason = 1 if sync_req else 0; sync_req = False
            SENS_PWR[0].value(1); SENS_PWR[1].value(1)
            moist_sum[0] = moist_sum[1] = 0.0
            moist_cnt[0] = moist_cnt[1] = 0
            moist_t0 = ms; moist_state = 1
    elif moist_state == 1 and time.ticks_diff(ms, moist_t0) >= cfg.MOIST_PWR*1000:
        p = [None, None]
        for x in (0, 1):
            mv, sat = moist_mean(x)
            if sat or not ads_ok:
                fault[x].add('MOIST_RD'); p[x] = last_pct[x]
            else:
                v = moist_pct(x, mv)
                if v is None:
                    fault[x].add('MOIST_CAL'); p[x] = last_pct[x]
                else:
                    fault[x].discard('MOIST_RD'); p[x] = v
        SENS_PWR[0].value(0); SENS_PWR[1].value(0)
        prev_pct = [last_pct[0], last_pct[1]]; last_pct = p
        store.save_pct(last_pct)
        for x in (0, 1):
            v = last_pct[x]
            if v is None: continue
            if (not armed[x]) and prev_pct[x] is not None and rearm_ok[x] \
               and prev_pct[x] >= THR_PCT[x] and v < THR_PCT[x]:
                store.set_armed(x, True); armed[x] = True
                store.set_rearm(x, False); rearm_ok[x] = False
            if v >= THR_PCT[x] + cfg.HYST and not rearm_ok[x]:
                rearm_ok[x] = True; store.set_rearm(x, True)
        next_moist_poll = now_ts + cfg.MOIST_POLL
        pct_ts = now_ts
        if moist_reason == 1: sync_fresh = True
        moist_state = 0; dirty()

    for x in (0, 1):
        st = sess_state[x]
        if st == 0: continue
        if tray_wet(x):
            if sess_total[x] == sess_base[x]: sess_reach_base[x] = True
            _sess_finish(x, True, 'reach')
            continue
        if time.ticks_diff(ms, sess_t0[x]) > cfg.SESSION_MAX_MS:
            _sess_finish(x, False, 'timeout'); continue
        if st == 1:
            c = flow_cnt[x]; dd = c - d_prev[x]; d_prev[x] = c
            if dd > 0:
                d_vol[x] += dd * 1000.0 / max(1.0, K_IMP_L[x])
                d_last[x] = ms
            el = time.ticks_diff(ms, d_start[x]) / 1000.0
            hard = max(cfg.HARD_MIN_S,
                       cfg.HARD_FACTOR * sess_target[x] / max(0.1, flow_ml_s[x]))
            eff_tail = min(TAIL_ML[x], sess_target[x] * 0.5)
            if d_vol[x] >= sess_target[x] - eff_tail:
                if sess_manual[x]:
                    _sess_finish(x, True, 'done')
                elif sess_first[x] or sess_topups[x] >= cfg.DOSE_TOPUP_MAX:
                    _sess_finish(x, False, 'nobase')
                else:
                    sess_state[x] = 2
                    sess_wait[x] = ms + cfg.DOSE_TOPUP_WAIT_MS
                    _apply_power(); dirty()
            elif el >= hard:
                _sess_finish(x, False, 'timeout')
            elif time.ticks_diff(ms, d_last[x]) >= cfg.NO_FLOW_S*1000:
                _sess_finish(x, False, 'dry')
        elif st == 2:
            if time.ticks_diff(ms, sess_wait[x]) >= 0:
                if sess_topups[x] == 0:
                    step = cfg.DOSE_STEP_BIG if sess_base[x] < cfg.DOSE_STEP_BOUND \
                           else cfg.DOSE_STEP_SMALL
                    nt = sess_total[x] + step
                    if sess_base[x] < cfg.DOSE_STEP_BOUND and nt > cfg.DOSE_STEP_BOUND:
                        nt = cfg.DOSE_STEP_BOUND
                else:
                    nt = sess_total[x] + cfg.DOSE_TOPUP_ML
                if nt <= dmax[x]:
                    add = nt - sess_total[x]
                    sess_total[x] = nt
                    sess_topups[x] += 1
                    _start_segment(x, add)
                else:
                    _sess_finish(x, False, 'limit')
    _apply_power()

    any_wet = tray_ao_wet_confirmed(0) or tray_ao_wet_confirmed(1)
    if cm_state or escalate or not any_wet:
        if drain_state != 0:
            drain_state = 0; _rl(OUT_DRAIN, False)
        drain_ran = False
    elif drain_state == 0:
        if drain_initialized and moist_state == 0 and ((not drain_ran) or
           time.ticks_diff(ms, drain_done_ms) >= cfg.DRAIN_REPEAT_MS):
            drain_state = 1; drain_timer = ms + cfg.DRAIN_DELAY_MS
    elif drain_state == 1:
        if moist_state == 0 and time.ticks_diff(ms, drain_timer) >= 0:
            drain_state = 2; drain_timer = ms + cfg.DRAIN_RUN_MS
            _rl(OUT_DRAIN, True); drain_cycle = 1
    elif drain_state == 2:
        if time.ticks_diff(ms, drain_timer) >= 0:
            _rl(OUT_DRAIN, False)
            if moist_state == 0:
                if drain_cycle >= cfg.DRAIN_CYCLES:
                    drain_state = 0; drain_ran = True; drain_done_ms = ms
                else:
                    drain_state = 3
                    drain_timer = ms + (cfg.DRAIN_PAUSE1_MS if drain_cycle == 1
                                        else cfg.DRAIN_PAUSE2_MS)
            else:
                drain_state = 0; drain_ran = False
    elif drain_state == 3:
        if moist_state == 0 and time.ticks_diff(ms, drain_timer) >= 0:
            drain_state = 2; drain_timer = ms + cfg.DRAIN_RUN_MS
            _rl(OUT_DRAIN, True); drain_cycle += 1

    if cal_state == 1:
        if tray_wet(cal_x):
            cal_abort()
        else:
            c = flow_cnt[cal_x]; dd = c - cal_p0
            if dd > 0:
                cal_pulses += dd; cal_p0 = c; cal_last = ms
            if time.ticks_diff(ms, cal_last) >= cfg.NO_FLOW_S * 1000:
                if cal_pulses == 0:
                    cal_dry = True; cal_state = 0; _apply_power(); dirty()
                else:
                    cal_state = 2; _apply_power()
                    cal_sec = max(0.1, time.ticks_diff(ms, cal_t0) / 1000.0)
                    cal_tail_p0 = flow_cnt[cal_x]; cal_t0 = ms; dirty()
            else:
                el = time.ticks_diff(ms, cal_t0) / 1000.0
                Kx = K_IMP_L[cal_x]
                eff_tail = min(TAIL_ML[cal_x], cfg.FLOW_CAL_ML * 0.5)
                if Kx > 0:
                    done = cal_pulses*1000.0/Kx >= cfg.FLOW_CAL_ML - eff_tail
                else:
                    done = (time.ticks_diff(ms, cal_t0) >= cfg.VALVE_LEAD_MS + 1000
                            and el >= cfg.FLOW_CAL_ML / max(0.1, flow_ml_s[cal_x]))
                if done or el >= 180:
                    cal_state = 2; _apply_power()
                    cal_sec = el; cal_tail_p0 = flow_cnt[cal_x]
                    cal_t0 = ms; dirty()
    elif cal_state == 2 and time.ticks_diff(ms, cal_t0) >= 3000:
        cal_tail_p = flow_cnt[cal_x] - cal_tail_p0
        Kx = K_IMP_L[cal_x]
        cal_ml = max(1, int(round(cal_pulses*1000.0/Kx))) if Kx > 0 \
                 else max(1, int(round(flow_ml_s[cal_x]*cal_sec)))
        cal_act = ms; cal_state = 3; dirty()
    elif cal_state == 3 and time.ticks_diff(ms, cal_act) > cfg.IDLE_TO_MS:
        cal_state = 0; dirty()

    if cm_state == 2 and time.ticks_diff(ms, cm_idle) > cfg.IDLE_TO_MS:
        cm_exit("CAL TIMEOUT")
    elif cm_state == 1 and time.ticks_diff(ms, cm_t0) >= cfg.MOIST_PWR*1000:
        mv, sat = moist_mean(cm_x)
        SENS_PWR[0].value(0); SENS_PWR[1].value(0)
        cm_mv = mv if mv is not None else 0.0
        cm_edge = sat or cm_mv < 50 or cm_mv > 3250
        if sat: cm_state = 5; dirty()
        else:   cm_state = 2; cm_idle = ms; dirty()
    elif cm_state == 3:
        if tray_ao_wet_confirmed(cm_x):
            SENS_PWR[0].value(0); SENS_PWR[1].value(0)
            cm_t0 = ms; cm_state = 4; dirty()
        elif time.ticks_diff(ms, cm_t0) > cfg.CAL_TRAY_TO_S*1000:
            cm_exit("CAL NO TRAY")
    elif cm_state == 4 and time.ticks_diff(ms, cm_t0) >= cfg.CAL_SETTLE_S*1000:
        cm_phase = 1; cm_state = 1; cm_t0 = ms
        SENS_PWR[0].value(0); SENS_PWR[1].value(0)
        SENS_PWR[cm_x].value(1)
        moist_sum[cm_x] = 0.0; moist_cnt[cm_x] = 0
        dirty()
    if tm_state and time.ticks_diff(ms, tm_act) > cfg.IDLE_TO_MS:
        tm_state = 0; dirty()
    if manual_pending is not None:
        if time.ticks_diff(ms, manual_t) > cfg.MANUAL_WAIT_MS:
            manual_pending = None; dirty()
        elif moist_state == 0 and modes_idle() and sess_idle():
            if start_manual(manual_pending, 100): manual_pending = None

    if auto_enabled and commissioned and moist_state == 0 and modes_idle() \
       and sess_idle() and manual_pending is None and not escalate:
        r0 = _ready(0); r1 = _ready(1)
        if (r0 or r1) and may_start():
            if r0 and r1:
                if sync_fresh and (now_ts - pct_ts) <= cfg.SYNC_FRESH_S:
                    sync_fresh = False
                    start_session(0, dose[0], False)
                else:
                    sync_fresh = False; sync_req = True
            else:
                sync_fresh = False
                x = 0 if r0 else 1
                start_session(x, dose[x], False)
        else:
            sync_fresh = False; sync_req = False

    if moist_state == 1: sysf.add('MEAS')
    else:                sysf.discard('MEAS')
    if manual_pending is not None: sysf.add('QUEUE')
    else:                          sysf.discard('QUEUE')
    if drain_state: sysf.add('DRAIN')
    else:           sysf.discard('DRAIN')
    rgb_update(ms)

def task_1s(ms):
    _upd_hour()
    for x in (0, 1):
        rem = max(0, tray_block_until[x] - now_ts)
        if rem == 0:
            if _trem_prev[x] != 0:
                store.save_trem(x, 0); _trem_prev[x] = 0
        else:
            if _trem_prev[x] < rem or (_trem_prev[x] - rem) >= 10:
                store.save_trem(x, rem); _trem_prev[x] = rem
    if aux_state and time.ticks_diff(ms, aux_since) >= cfg.AUX_TIMEOUT_MS:
        aux_set(False)
    if link_seen and time.ticks_diff(ms, link_ts) > cfg.LINK_TIMEOUT_MS:
        sysf.add('ESP')
    else:
        sysf.discard('ESP')
    LED.value(1 if escalate else (0 if sess_idle() else 1))
def task_temp(ms):
    if temp_ts < 0 or time.ticks_diff(ms, temp_ts) >= cfg.TEMP_REFRESH_MS:
        env_refresh(); dirty()
def task_rtc(ts):
    global last_sync
    if ts - last_sync >= 3600:
        sync_rtc(); last_sync = ts
