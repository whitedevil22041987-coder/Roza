import time
from machine import Pin
import cfg, disp, core, store
from util import clamp
ENC_A = Pin(cfg.PIN_ENC_A, Pin.IN, Pin.PULL_UP)
ENC_B = Pin(cfg.PIN_ENC_B, Pin.IN, Pin.PULL_UP)
BTN   = Pin(cfg.PIN_BTN,   Pin.IN, Pin.PULL_UP)
scr = 'home'; sel = 0; dlg = None
notice = ""; notice_t = -cfg.NOTICE_MS
msg = "";    msg_t = -cfg.NOTICE_MS
_fields = {}
_enc_st = 0; _enc_acc = 0; _enc_t = 0
_btn_prev = 1; _btn_t0 = 0
_last_render = 0; _need = True
_ch_origin = 1; _edit_ch = 1; _edit_val = 0; _edit_base = 0
_dose_f = 0; _dose_v = [0, 0]; _dose_base = [0, 0]
_dlg_frame = False; _hdr_done = False
MENU = ("Channel 1", "Channel 2", "Watering", "AUX 1",
        "Faults", "Network", "Setup", "Reboot Pico", "Back")
SETUP = ("Set time", "Lux threshold", "Flow cal 1", "Flow cal 2",
         "Tray cal 1", "Tray cal 2", "Dose setup 1", "Dose setup 2",
         "Commissioning", "Auto watering", "Back")
CHMENU = ("Water 100 ml", "Water 200 ml", "Water 300 ml",
          "Threshold", "Dose setup", "Back")
_STATE_FLAGS = ('MEAS', 'QUEUE', 'DRAIN')
def say(s):
    global msg, msg_t, _need
    msg = s; msg_t = time.ticks_ms(); _need = True
def notify(s):
    global notice, notice_t, _need
    notice = s; notice_t = time.ticks_ms(); _need = True
def _home_static():
    disp.text(0, 0, "ROZA", disp.WHITE)
    disp.text(0, 142, "ok=menu rot=ch", disp.GREY)
    disp.text(0, 152, "v" + cfg.FW, disp.GREY)
def _enter(s, keep_sel=False):
    global scr, sel, _fields, _need, dlg, _dlg_frame, _hdr_done
    scr = s
    if not keep_sel: sel = 0
    _fields = {}
    dlg = None; _dlg_frame = False; _hdr_done = False
    disp.clear()
    if s == 'home': _home_static()
    _need = True
def _open_channel(n):
    global _ch_origin
    _ch_origin = n
    _enter('ch%d' % n)
def _open_thr(ch):
    global _edit_ch, _edit_val, _edit_base
    _edit_ch = ch
    _edit_val = core.THR_PCT[ch-1]; _edit_base = _edit_val
    _enter('thr')
def _open_dose(ch):
    global _edit_ch, _dose_f, _dose_v, _dose_base
    _edit_ch = ch; _dose_f = 0
    _dose_v = [core.dose[ch-1], core.dmax[ch-1]]
    _dose_base = [_dose_v[0], _dose_v[1]]
    _enter('dose')
def init():
    global _enc_st, _need
    _enc_st = (ENC_A.value() << 1) | ENC_B.value()
    _need = True
    _enter('home')
def _back():
    if scr == 'chmenu': _enter('ch%d' % _ch_origin)
    elif scr in ('thr', 'dose', 'tcal'): _enter('ch%d' % _edit_ch)
    elif scr == 'setup': _enter('menu')
    else: _enter('home')
def put(key, x, y, s, col=disp.WHITE, big=False):
    if not disp.ok: return
    if _fields.get(key) == (s, col): return
    h = 16 if big else 8
    w = len(s) * (16 if big else 8)
    disp.fill_rect(x, y, max(w, _fields.get(key + '_w', w)), h, disp.BLACK)
    try:
        if big: disp.big(x, y, s, col)
        else:   disp.text(x, y, s, col)
    except Exception:
        core.sysf.add('DISP'); return
    _fields[key] = (s, col)
    _fields[key + '_w'] = max(w, _fields.get(key + '_w', 0))
def _bar(key, x, y, w, h, frac, col):
    if not disp.ok: return
    if frac < 0.0: frac = 0.0
    elif frac > 1.0: frac = 1.0
    fw = int(w * frac)
    st = ('b', fw, col)
    if _fields.get(key) == st: return
    disp.bar(x, y, w, h, frac, col)
    _fields[key] = st
def _mbar(key, x, y, w, h, pct, thr):
    if not disp.ok: return
    ip = None if pct is None else int(pct)
    st = ('m', ip, thr)
    if _fields.get(key) == st: return
    disp.moisture_bar(x, y, w, h, pct, thr)
    _fields[key] = st
def _clear_bar(key, x, y, w, h):
    if not disp.ok: return
    if _fields.get(key) == 'clr': return
    disp.fill_rect(x, y, w, h, disp.BLACK)
    _fields[key] = 'clr'
def _header(t):
    global _hdr_done
    put('hdr', 0, 0, t, disp.CYAN)
    if not _hdr_done:
        disp.hline(9, disp.GREY); _hdr_done = True
def _flags_line():
    names = [ab for k, ab in cfg.FLAG_ORDER if k in core.sysf]
    out = ""; n = 0
    for ab in names:
        add = ab if not out else " " + ab
        if len(out) + len(add) <= 13:
            out += add; n += 1
        else: break
    rem = len(names) - n
    if rem > 0: out += " +%d" % rem
    return out
def _drain_txt():
    s = core.drain_state
    if s == 0: return "drain idle"
    left = max(0, time.ticks_diff(core.drain_timer, core.now_ms)//1000)
    if s == 1: return "DRN wait %ds" % left
    if s == 2: return "DRN %d/3 %ds" % (core.drain_cycle, left)
    return "DRN pause %ds" % left
def _age(sec):
    if sec < 0: return "--"
    if sec < 3600: return "%dm" % (sec // 60)
    if sec < 86400: return "%dh" % (sec // 3600)
    return "%dd" % (sec // 86400)
def _tag(x):
    if core.sess_remote[x]: return "REM"
    if core.sess_manual[x]: return "MAN"
    return "AUTO"
def _fault_items():
    items = []
    for x in (0, 1):
        for f in sorted(core.fault[x]): items.append(("%d=%s" % (x+1, f), disp.RED))
    for f in sorted(core.sysf):
        if f in _STATE_FLAGS: continue
        items.append(("SYS=%s" % f, disp.YELLOW))
    return items
def _list(items, y0=12):
    for i, s in enumerate(items):
        y = y0 + i*10
        if i == sel:
            disp.fill_rect(0, y-1, disp.W, 10, disp.DARK)
            disp.text(0, y, ">" + s, disp.WHITE)
        else:
            disp.text(8, y, s, disp.GREY)
def ask(action, a1=0, a2=0, title="Confirm?"):
    global dlg, _need, _dlg_frame, _fields
    dlg = [action, a1, a2, time.ticks_ms() + cfg.CONFIRM_MS, 0, title]
    _dlg_frame = False; _fields = {}
    _need = True
def _dlg_cancel():
    notify("CANCELLED"); _enter(scr, keep_sel=True)
def _mode_entry():
    n = core.cancel_manual_pending()
    if n: notify(n)
def _dlg_exec():
    global dlg, _need
    a, a1, a2 = dlg[0], dlg[1], dlg[2]
    prev = scr
    dlg = None
    if a == 'water':
        if core.escalate: notify("HALT")
        elif core.K_IMP_L[a1] <= 0: notify("NO FLOW CAL")
        elif core.moist_state == 1 and core.modes_idle() and core.sess_idle():
            core.manual_pending = a1; core.manual_t = core.now_ms
            core.sync_req = False; core.sync_fresh = False
            notify("MAN after meas")
        elif not core.start_manual(a1, a2):
            notify("BUSY" if not core.sess_idle() else "DENIED")
        else:
            say("START %dml" % a2)
    elif a == 'aux':
        core.aux_set(a2); say("AUX1 %s" % ("ON" if a2 else "OFF"))
    elif a == 'auto':
        core.set_auto(a1); say("AUTO %s" % ("ON" if a1 else "OFF"))
    elif a == 'reboot':
        if not core.sess_idle() or core.moist_state == 1 \
           or not core.modes_idle() or core.manual_pending is not None:
            notify("BUSY")
        else:
            core.reboot_req = True
    elif a == 'lux':
        core.cancel_measure(); _mode_entry()
        v = core.read_lux_sync()
        if v < 0: say("LUX FAIL")
        else:
            core.LIGHT_THR = int(v)
            say("LUX %d" % core.LIGHT_THR if store.save_light(core.LIGHT_THR)
                else "CAL VOLATILE")
    elif a == 'cal':
        if not core.sess_idle() or not core.modes_idle(): notify("BUSY")
        elif not core.tray_ok(a1): notify("TRAY WET")
        else:
            _mode_entry(); core.cal_start(a1); _enter('cal')
    elif a == 'cm':
        if not core.sess_idle() or not core.modes_idle(): notify("BUSY")
        elif not core.rtc_ok: say("SET TIME")
        else:
            _mode_entry(); core.cm_enter(); _enter('cm')
    elif a == 'time':
        if not core.sess_idle() or not core.modes_idle(): notify("BUSY")
        else:
            _mode_entry(); core.tm_enter(); _enter('time')
    elif a == 'timesave':
        say(core.tm_commit()); _enter('setup')
    elif a == 'calsave':
        say(core.cal_save()); _enter('setup')
    elif a == 'saveThr':
        cur = core.THR_PCT[a1-1]
        ok = core.set_thr(a1-1, a2)
        pre = "OVR " if cur != _edit_base else ""
        say(pre + ("THR %d%%" % a2 if ok else "CAL VOLATILE"))
        _enter('ch%d' % a1)
    elif a == 'saveDose':
        cur = [core.dose[_edit_ch-1], core.dmax[_edit_ch-1]]
        pre = "OVR " if cur != _dose_base else ""
        ok = core.set_dose(_edit_ch-1, _dose_v[0], _dose_v[1])
        say(pre + ("DOSE %d/%d" % (_dose_v[0], _dose_v[1]) if ok else "CAL VOLATILE"))
        _enter('ch%d' % _edit_ch)
    elif a == 'saveTray':
        mv = int(core.ads_val[2 + (_edit_ch-1)])
        ok = core.set_tray_thr(_edit_ch-1, mv)
        say("TRAY %d mV" % mv if ok else "CAL VOLATILE")
        _enter('setup')
    if scr == prev: _enter(prev, keep_sel=True)
    _need = True
def _encoder(ms):
    global _enc_st, _enc_acc, _enc_t
    a, b = ENC_A.value(), ENC_B.value()
    _enc_st = ((_enc_st << 2) | (a << 1) | b) & 0x0F
    d = cfg.ENC_TAB[_enc_st]
    if d:
        _enc_t = ms
        if _enc_acc and ((d > 0) != (_enc_acc > 0)): _enc_acc = 0
        _enc_acc += d
    step = 0
    if _enc_acc >= cfg.EDGES:    step = 1;  _enc_acc = 0
    elif _enc_acc <= -cfg.EDGES: step = -1; _enc_acc = 0
    if time.ticks_diff(ms, _enc_t) > cfg.ENC_IDLE_MS and _enc_acc: _enc_acc = 0
    return step
def _on_step(d):
    global sel, _edit_val, _need
    if dlg:
        dlg[4] = 1 - dlg[4]
    elif scr == 'time':
        core.tm_step(d)
    elif scr == 'cal' and core.cal_state == 3:
        core.cal_set_ml(d)
    elif scr == 'thr':
        _edit_val = clamp(_edit_val + d, 0, cfg.THR_MAX)
    elif scr == 'dose':
        if _dose_f == 0:
            _dose_v[0] = clamp(_dose_v[0] + d*cfg.VOL_STEP, cfg.VOL_MIN, _dose_v[1])
        else:
            _dose_v[1] = clamp(_dose_v[1] + d*cfg.VOL_STEP, cfg.VOL_MIN, cfg.DOSE_MAX_LIMIT)
            if _dose_v[0] > _dose_v[1]: _dose_v[0] = _dose_v[1]
    elif scr in ('menu', 'setup', 'chmenu'):
        n = len(MENU) if scr == 'menu' else (len(SETUP) if scr == 'setup' else len(CHMENU))
        sel = (sel + d) % n
    elif scr == 'faults':
        pages = max(1, (len(_fault_items()) + 11) // 12)
        sel = min(max(0, sel + d), pages - 1)
    elif scr == 'home':
        _open_channel(1 if d > 0 else 2)
    _need = True
def _menu_pick():
    i = sel
    if i == 0: _open_channel(1)
    elif i == 1: _open_channel(2)
    elif i == 2: _enter('water')
    elif i == 3: ask('aux', 0, 0 if core.aux_state else 1, "AUX 1")
    elif i == 4: _enter('faults')
    elif i == 5: _enter('net')
    elif i == 6: _enter('setup')
    elif i == 7: ask('reboot', title="Reboot Pico?")
    else: _enter('home')
def _setup_pick():
    global _edit_ch
    i = sel
    if i == 0: ask('time', title="Edit time?")
    elif i == 1: ask('lux', title="Set lux thr?")
    elif i == 2: ask('cal', 0, title="Flow cal 1?")
    elif i == 3: ask('cal', 1, title="Flow cal 2?")
    elif i in (4, 5):
        _edit_ch = i - 3
        _mode_entry(); _enter('tcal')
    elif i in (6, 7):
        _open_dose(i - 5)
    elif i == 8: ask('cm', title="Commission?")
    elif i == 9: ask('auto', 0 if core.auto_enabled else 1, "Auto watering")
    else: _enter('menu')
def _select():
    global _ch_origin, _dose_f, _need
    if dlg:
        if dlg[4] == 1: _dlg_exec()
        else: _dlg_cancel()
        return
    if scr == 'time':
        if core.tm_f == len(cfg.TM_NAMES) - 1: ask('timesave', title="Save time?")
        else: core.tm_next()
        _need = True; return
    if scr == 'cal':
        if core.cal_state == 3: ask('calsave', title="Save calib?")
        return
    if scr == 'cm':
        if core.cm_state == 2:
            r = core.cm_confirm()
            if r: say(r)
            if core.cm_state == 0: _enter('setup')
        elif core.cm_state == 3:
            core.cm_tray_done()
        elif core.cm_state == 5:
            core.cm_retry()
        return
    if scr == 'tcal':
        ask('saveTray', title="Save tray thr?"); return
    if scr == 'dose':
        if _dose_f == 0:
            _dose_f = 1; _need = True
        else:
            ask('saveDose', title="Save dose/max?")
        return
    if scr == 'thr': ask('saveThr', _edit_ch, _edit_val, "Save threshold?"); return
    if scr == 'home': _enter('menu'); return
    if scr in ('ch1', 'ch2'):
        _ch_origin = 1 if scr == 'ch1' else 2
        _enter('chmenu'); return
    if scr == 'chmenu':
        ch = _ch_origin
        if sel < 3:    ask('water', ch-1, cfg.MANUAL_VOLUMES[sel], "Water ch%d?" % ch)
        elif sel == 3: _open_thr(ch)
        elif sel == 4: _open_dose(ch)
        else: _enter('ch%d' % ch)
        return
    if scr == 'menu': _menu_pick(); return
    if scr == 'setup': _setup_pick(); return
    _need = True
def _hold():
    global _dose_f
    if dlg: _dlg_cancel(); return
    if scr == 'time': core.tm_abort(); _enter('setup'); return
    if scr == 'cal':  say(core.cal_abort()); _enter('setup'); return
    if scr == 'cm':   say(core.cm_exit("CAL EXIT")); _enter('setup'); return
    if scr == 'dose' and _dose_f == 1:
        _dose_f = 0; _need = True; return
    _back()
def _button(ms):
    global _btn_prev, _btn_t0
    b = BTN.value()
    if b == 0 and _btn_prev == 1: _btn_t0 = ms
    if b == 1 and _btn_prev == 0:
        if time.ticks_diff(ms, _btn_t0) >= cfg.BACK_HOLD_MS: _hold()
        else: _select()
    _btn_prev = b
def _r_home(ms):
    lt = time.localtime(core.now_ts)
    put('clk', 80, 0, "%02d:%02d" % (lt[3], lt[4]), disp.CYAN)
    for x in (0, 1):
        p = core.last_pct[x]
        put('big%d' % x, x*64, 12, "--" if p is None else "%d%%" % int(p),
            disp.BLUE if (p is not None and p < core.THR_PCT[x] + cfg.LED_BAND)
            else disp.GREEN, big=True)
        put('thr%d' % x, x*64, 30, "c%d t%d" % (x+1, core.THR_PCT[x]), disp.GREY)
        _mbar('mb%d' % x, x*64, 40, 60, 6, p, core.THR_PCT[x])
    put('tl', 0, 50, "T:%s L:%s" % (
        "--" if core.temp_c is None else "%.1f" % core.temp_c,
        "--" if core.lux < 0 else "%d" % int(core.lux)), disp.WHITE)
    f = _flags_line()
    put('fl', 0, 60, f if f else "OK", disp.RED if f else disp.GREEN)
    if ((ms // cfg.HOME_ROT_MS) & 1) == 0:
        st_s = "Aut:%s Rem:%s" % (
            "on" if core.auto_enabled else "off",
            "on" if core.remote_enabled else "off")
    else:
        vb = "  ---" if core.vbat <= 0.0 else "%.1fV" % core.vbat
        st_s = "AUX:%d Bat:%s" % (core.aux_state, vb)
    put('st', 0, 70, st_s, disp.GREY)
    if not core.sess_idle():
        x = 0 if core.sess_state[0] else 1
        if core.sess_state[0] and core.sess_state[1]:
            x = (ms // 2000) % 2
        put('dz', 0, 82, "%s %d/%d ml" % (_tag(x), int(core.d_vol[x]),
                                         core.sess_total[x]), disp.YELLOW)
        _bar('dz_b', 0, 92, 128, 6, core.d_vol[x]/max(1.0, core.sess_target[x]), disp.CYAN)
    else:
        put('dz', 0, 82, "idle", disp.GREY)
        _clear_bar('dz_b', 0, 92, 128, 6)
    tw = [core.tray_wet(0), core.tray_wet(1)]
    w = "".join(str(i+1) for i in (0, 1) if tw[i])
    a = "".join(str(i+1) for i in (0, 1) if core.armed[i])
    put('tr', 0, 102, "tray:%s armed:%s" % (w if w else "dry", a if a else "-"),
        disp.YELLOW if w else disp.GREY)
    if core.tray_blocked(0) or core.tray_blocked(1):
        put('tw', 0, 112, "wait %ds" % max(core.tray_block_until[0]-core.now_ts,
                                          core.tray_block_until[1]-core.now_ts), disp.YELLOW)
    else:
        put('tw', 0, 112, "", disp.GREY)
    if time.ticks_diff(ms, notice_t) < cfg.NOTICE_MS: n = notice
    elif time.ticks_diff(ms, msg_t) < cfg.NOTICE_MS:  n = msg
    elif core.manual_pending is not None: n = "MAN after meas"
    elif core.moist_state == 1: n = "MEAS..."
    elif not core.rtc_ok: n = "SET TIME"
    elif not core.commissioned: n = "NEED CAL"
    elif not core.tray_cal_ready(): n = "TRAY CAL"
    elif core.drain_state == 2: n = "DRAIN %d/3" % core.drain_cycle
    elif core.drain_state: n = "DRAIN wait"
    elif core.LIGHT_THR == 0: n = "LUX UNCAL"
    else: n = ""
    put('nt', 0, 124, n, disp.CYAN)
def _r_ch(x):
    _header("CHANNEL %d" % (x+1))
    p = core.last_pct[x]
    put('p', 0, 14, "--" if p is None else "%d%%" % int(p), disp.WHITE, big=True)
    lw_s = "--" if core.last_watering[x] <= 0 else _age(core.now_ts - core.last_watering[x])
    rows = (
        ("thr",  "threshold %d%%" % core.THR_PCT[x]),
        ("dose", "dose %d/%d ml" % (core.dose[x], core.dmax[x])),
        ("blk",  "%s %d/5%s" % ("blk " if core.ablocked[x] else "ok  ",
                                core.hist_n[x],
                                " 1st" if core.first_in_series[x] else "")),
        ("arm",  "armed:%d rearm:%d" % (core.armed[x], core.rearm_ok[x])),
        ("lw",   "water %s ago" % lw_s),
        ("k",    "K %.0f imp/l" % core.K_IMP_L[x]),
        ("fl",   "flow %.1f ml/s" % core.flow_ml_s[x]),
        ("ta",   "tail %.1f ml" % core.TAIL_ML[x]),
        ("tray", "tray %s" % ("WET" if core.tray_wet(x) else "dry")),
        ("tb",   "block %ds" % max(0, core.tray_block_until[x]-core.now_ts)),
    )
    for i, (k, s) in enumerate(rows): put(k, 0, 34+i*10, s, disp.GREY)
    fl = " ".join(sorted(core.fault[x]))
    put('cf', 0, 138, fl if fl else "no faults", disp.RED if fl else disp.GREEN)
    put('h', 0, 150, "ok=act h=back", disp.GREY)
def _r_water():
    _header("WATERING")
    for x in (0, 1):
        y = 16 + x*60
        st = core.sess_state[x]
        if st:
            put('t%d' % x, 0, y, "ch%d %s %s" % (x+1, _tag(x),
                "dose" if st == 1 else "wait"), disp.YELLOW)
            put('v%d' % x, 0, y+10, "%d/%d ml" % (int(core.d_vol[x]),
                                                 core.sess_total[x]), disp.WHITE)
            _bar('wb%d' % x, 0, y+22, 128, 8,
                 core.d_vol[x]/max(1.0, core.sess_target[x]), disp.CYAN)
            el = time.ticks_diff(core.now_ms, core.sess_t0[x])/1000.0
            ts = "%dm%02ds" % (int(el)//60, int(el)%60) if el >= 100 else "%.0fs" % el
            put('e%d' % x, 0, y+34, "t %s b%d" % (ts, core.sess_base[x]), disp.GREY)
        else:
            put('t%d' % x, 0, y, "ch%d idle" % (x+1), disp.GREY)
            put('v%d' % x, 0, y+10, "", disp.GREY)
            _clear_bar('wb%d' % x, 0, y+22, 128, 8)
            put('e%d' % x, 0, y+34, "", disp.GREY)
    put('dr', 0, 132, _drain_txt(), disp.YELLOW if core.drain_state else disp.GREY)
    put('h', 0, 150, "hold=back", disp.GREY)
def _r_faults():
    global sel
    _header("FAULTS")
    items = _fault_items()
    pages = max(1, (len(items) + 11) // 12)
    if sel >= pages: sel = pages - 1
    if not items:
        put('none', 0, 20, "no faults", disp.GREEN)
        put('pg', 0, 144, "", disp.GREY)
    else:
        put('none', 0, 20, "", disp.GREEN)
        for i in range(12):
            k = sel*12 + i
            if k < len(items): s, c = items[k]
            else:              s, c = "", disp.GREY
            put('f%d' % i, 0, 20+i*10, s, c)
        put('pg', 0, 144, "page %d/%d" % (sel+1, pages), disp.GREY)
    put('h', 0, 152, "rot=page h=back", disp.GREY)
def _r_net():
    _header("NETWORK")
    f = core.link_flags
    rows = (
        ("lnk",  "link %s" % ("OK" if core.link_seen and 'ESP' not in core.sysf else "LOST")),
        ("wifi", "wifi %d" % bool(f & cfg.L_WIFI)),
        ("ap",   "ap %d" % bool(f & cfg.L_AP)),
        ("rem",  "remote %s" % ("on" if core.remote_enabled else "off")),
        ("auto", "auto %s" % ("on" if core.auto_enabled else "off")),
        ("rest", "rest %d" % bool(f & cfg.L_REST)),
        ("uf",   "uart fault %d" % bool(f & cfg.L_UARTF)),
        ("cf",   "cert fault %d" % bool(f & cfg.L_CERTF)),
        ("ts",   "time sync %d" % bool(f & cfg.L_TIME)),
        ("lux",  "lux thr %d" % core.LIGHT_THR),
        ("bat",  "battery %.2f V" % core.vbat),
    )
    for i, (k, s) in enumerate(rows): put(k, 0, 14+i*10, s, disp.GREY)
    put('h', 0, 150, "hold=back", disp.GREY)
def _r_time():
    _header("SET TIME")
    v = core.tm_v
    put('d', 0, 20, "%04d-%02d-%02d" % (v[0], v[1], v[2]), disp.WHITE)
    put('t', 0, 34, "%02d:%02d:00" % (v[3], v[4]), disp.WHITE)
    for i, n in enumerate(cfg.TM_NAMES):
        put('n%d' % i, 0, 54+i*10, (">" if i == core.tm_f else " ") + n,
            disp.WHITE if i == core.tm_f else disp.GREY)
    put('h', 0, 118, "rot=val ok=next", disp.GREY)
    put('h2', 0, 128, "MIN:ok=save", disp.GREY)
    put('h3', 0, 138, "hold=back", disp.GREY)
def _r_cal():
    _header("FLOW CAL %d" % (core.cal_x+1))
    s = core.cal_state
    if s == 1:
        put('s', 0, 20, "dosing...", disp.YELLOW)
        put('p', 0, 34, "pulses %d" % core.cal_pulses, disp.WHITE)
    elif s == 2:
        put('s', 0, 20, "tail 3s...", disp.YELLOW)
        put('p', 0, 34, "", disp.WHITE)
    else:
        put('s', 0, 20, "set volume", disp.CYAN)
        put('p', 0, 34, "%d" % core.cal_ml, disp.WHITE, big=True)
        put('u', 0, 52, "ml", disp.GREY)
    put('h', 0, 120, "rot=volume", disp.GREY)
    put('h2', 0, 130, "ok=save h=abort", disp.GREY)
def _r_cm():
    _header("COMMISSION c%d" % (core.cm_x+1))
    s = core.cm_state
    if s == 1:
        put('s', 0, 20, "warm %s" % ("dry" if core.cm_phase == 0 else "wet"), disp.YELLOW)
        put('v', 0, 34, "%ds left" % max(0, cfg.MOIST_PWR -
            time.ticks_diff(core.now_ms, core.cm_t0)//1000), disp.GREY)
        put('a', 0, 50, "", disp.GREY)
    elif s == 2:
        put('s', 0, 20, "capture", disp.CYAN)
        put('v', 0, 34, "%d mV%s" % (int(core.cm_mv), " EDGE" if core.cm_edge else ""), disp.WHITE)
        put('a', 0, 50, "ok=accept", disp.GREEN)
    elif s == 3:
        put('s', 0, 20, "fill tray", disp.YELLOW)
        put('v', 0, 34, "pour & press ok" if core.tray_thr[core.cm_x] is None
            else "wait AO or ok", disp.GREY)
        put('a', 0, 50, "", disp.GREY)
    elif s == 4:
        put('s', 0, 20, "settle", disp.YELLOW)
        put('v', 0, 34, "%ds" % max(0, cfg.CAL_SETTLE_S -
            time.ticks_diff(core.now_ms, core.cm_t0)//1000), disp.WHITE)
        put('a', 0, 50, "", disp.GREY)
    elif s == 5:
        put('s', 0, 20, "SAT ERR", disp.RED)
        put('v', 0, 34, "ch%d probe err" % (core.cm_x + 1), disp.RED)
        put('a', 0, 50, "ok=retry", disp.YELLOW)
    else:
        put('s', 0, 20, "done", disp.GREEN)
        put('a', 0, 50, "", disp.GREY)
    put('h', 0, 140, "hold=exit", disp.GREY)
def _r_thr():
    ch = _edit_ch
    _header("THRESHOLD c%d" % ch)
    put('v', 0, 34, "%d%%" % _edit_val, disp.WHITE, big=True)
    put('u', 0, 54, "range 0-%d%%" % cfg.THR_MAX, disp.GREY)
    put('c', 0, 66, "current %d%%" % core.THR_PCT[ch-1], disp.GREY)
    put('h', 0, 120, "rot=val ok=save", disp.GREY)
    put('h2', 0, 130, "hold=cancel", disp.GREY)
def _r_dose():
    ch = _edit_ch
    _header("DOSE SETUP c%d" % ch)
    put('f0', 0, 24, (">" if _dose_f == 0 else " ") + "DOSE %d ml" % _dose_v[0],
        disp.WHITE if _dose_f == 0 else disp.GREY)
    put('f1', 0, 40, (">" if _dose_f == 1 else " ") + "MAX  %d ml" % _dose_v[1],
        disp.WHITE if _dose_f == 1 else disp.GREY)
    put('lim', 0, 60, "limit %d ml" % cfg.DOSE_MAX_LIMIT, disp.GREY)
    put('cur', 0, 74, "now %d / %d" % (core.dose[ch-1], core.dmax[ch-1]), disp.GREY)
    put('h', 0, 118, "rot=val ok=next", disp.GREY)
    put('h2', 0, 128, "MAX:ok=save", disp.GREY)
    put('h3', 0, 138, "hold=back", disp.GREY)
def _r_tcal():
    ch = _edit_ch
    _header("TRAY CAL c%d" % ch)
    mv = core.ads_val[2 + (ch-1)]
    put('v', 0, 30, "%d" % int(mv), disp.WHITE, big=True)
    put('u', 0, 50, "mV now", disp.GREY)
    cur = core.tray_thr[ch-1]
    put('c', 0, 66, "saved %s" % ("--" if cur is None else "%d mV" % cur), disp.GREY)
    put('n', 0, 84, "immerse probes", disp.YELLOW)
    put('h', 0, 120, "ok=save h=back", disp.GREY)
def _r_dlg(ms):
    global _dlg_frame
    if not _dlg_frame:
        disp.clear()
        disp.rect(4, 30, 120, 84, disp.YELLOW)
        disp.text_c(40, dlg[5], disp.WHITE)
        disp.text_c(120, "rot=choose ok", disp.GREY)
        disp.text_c(132, "hold=cancel", disp.GREY)
        _dlg_frame = True
    left = max(0, (dlg[3] - ms)//1000)
    put('dl', 52, 56, "%d s" % left, disp.YELLOW)
    put('c0', 20, 80, "NO",  disp.WHITE if dlg[4] == 0 else disp.GREY)
    put('c1', 76, 80, "YES", disp.WHITE if dlg[4] == 1 else disp.GREY)
    _bar('dl_b', 10, 100, 108, 4, left/(cfg.CONFIRM_MS/1000.0), disp.YELLOW)
def tick(ms):
    global _need, _last_render
    d = _encoder(ms)
    if d: _on_step(d)
    _button(ms)
    if dlg and time.ticks_diff(ms, dlg[3]) >= 0: _dlg_cancel()
    if scr == 'cal' and core.cal_state == 0:
        if core.cal_dry: say("CAL DRY RUN")
        elif dlg: notify("CANCELLED")
        _enter('setup')
    if scr == 'cm' and core.cm_state == 0:
        if dlg: notify("CANCELLED")
        _enter('setup')
    if scr == 'time' and core.tm_state == 0:
        if dlg: notify("CANCELLED")
        _enter('setup')
    if not _need and time.ticks_diff(ms, _last_render) < cfg.UI_TICK_MS:
        disp.flush(); return
    _last_render = ms; _need = False
    if dlg: _r_dlg(ms)
    elif scr == 'home': _r_home(ms)
    elif scr == 'menu': _header("MENU"); _list(MENU)
    elif scr == 'setup': _header("SETUP"); _list(SETUP)
    elif scr == 'chmenu': _header("CH%d ACTIONS" % _ch_origin); _list(CHMENU)
    elif scr == 'ch1': _r_ch(0)
    elif scr == 'ch2': _r_ch(1)
    elif scr == 'water': _r_water()
    elif scr == 'faults': _r_faults()
    elif scr == 'net': _r_net()
    elif scr == 'time': _r_time()
    elif scr == 'cal': _r_cal()
    elif scr == 'cm': _r_cm()
    elif scr == 'thr': _r_thr()
    elif scr == 'dose': _r_dose()
    elif scr == 'tcal': _r_tcal()
    disp.flush()
