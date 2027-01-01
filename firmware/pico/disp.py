import time, framebuf
from machine import Pin, SPI
import cfg
W, H = cfg.TFT_W, cfg.TFT_H
BANDS = H // cfg.TFT_BAND_H
ROWBYTES = W * 2
ok = False
_spi = None
_cs = _dc = _rst = None
_buf = _mv = _fb = None
_dirty = [True] * BANDS
_big = {}
_pal = _palbuf = None
_beat = None
def set_beat(fn):
    global _beat
    _beat = fn
def _b():
    if _beat:
        try: _beat()
        except: pass
def _sw(c): return ((c & 0xFF) << 8) | (c >> 8)
BLACK, WHITE = _sw(cfg.COL_BLACK), _sw(cfg.COL_WHITE)
RED, GREEN, BLUE = _sw(cfg.COL_RED), _sw(cfg.COL_GREEN), _sw(cfg.COL_BLUE)
YELLOW, CYAN = _sw(cfg.COL_YELLOW), _sw(cfg.COL_CYAN)
GREY, DARK = _sw(cfg.COL_GREY), _sw(cfg.COL_DARK)
_INIT = (
    (0x01, b'', 150), (0x11, b'', 200),
    (0xB1, b'\x01\x2c\x2d', 0), (0xB2, b'\x01\x2c\x2d', 0),
    (0xB3, b'\x01\x2c\x2d\x01\x2c\x2d', 0), (0xB4, b'\x07', 0),
    (0xC0, b'\xa2\x02\x84', 0), (0xC1, b'\xc5', 0),
    (0xC2, b'\x0a\x00', 0), (0xC3, b'\x8a\x2a', 0),
    (0xC4, b'\x8a\xee', 0), (0xC5, b'\x0e', 0),
    (0x20, b'', 0), (0x3A, b'\x05', 0),
)
_BIGCHARS = "0123456789%-.:"
def _cmd(c, data=b''):
    _cs.value(0)
    _dc.value(0); _spi.write(bytes([c]))
    if data:
        _dc.value(1); _spi.write(data)
    _cs.value(1)
def _build_big():
    src = bytearray(8)
    sfb = framebuf.FrameBuffer(src, 8, 8, framebuf.MONO_HLSB)
    for ch in _BIGCHARS:
        sfb.fill(0); sfb.text(ch, 0, 0, 1)
        g = bytearray(32)
        gfb = framebuf.FrameBuffer(g, 16, 16, framebuf.MONO_HLSB)
        for y in range(8):
            for x in range(8):
                if sfb.pixel(x, y):
                    x2 = x*2; y2 = y*2
                    gfb.pixel(x2, y2, 1);   gfb.pixel(x2+1, y2, 1)
                    gfb.pixel(x2, y2+1, 1); gfb.pixel(x2+1, y2+1, 1)
        _big[ch] = gfb
def init():
    global ok, _spi, _cs, _dc, _rst, _buf, _mv, _fb, _pal, _palbuf
    _cs  = Pin(cfg.PIN_TFT_CS,  Pin.OUT, value=1)
    _dc  = Pin(cfg.PIN_TFT_DC,  Pin.OUT, value=1)
    _rst = Pin(cfg.PIN_TFT_RST, Pin.OUT, value=1)
    _spi = SPI(1, baudrate=cfg.TFT_BAUD, polarity=0, phase=0,
               sck=Pin(cfg.PIN_TFT_SCK), mosi=Pin(cfg.PIN_TFT_MOSI))
    _buf = bytearray(W * H * 2)
    _mv  = memoryview(_buf)
    _fb  = framebuf.FrameBuffer(_buf, W, H, framebuf.RGB565)
    _palbuf = bytearray(4)
    _pal = framebuf.FrameBuffer(_palbuf, 2, 1, framebuf.RGB565)
    _rst.value(0); time.sleep_ms(20); _b()
    _rst.value(1); time.sleep_ms(120); _b()
    for c, d, dl in _INIT:
        _cmd(c, d)
        if dl:
            time.sleep_ms(dl); _b()
    _cmd(0x36, bytes([cfg.TFT_MADCTL]))
    _cmd(0x29); time.sleep_ms(50); _b()
    _build_big()
    ok = True
    clear()
    return True
def _damage(y0, y1):
    if y0 < 0: y0 = 0
    if y1 >= H: y1 = H - 1
    if y1 < y0: return
    for b in range(y0 // cfg.TFT_BAND_H, y1 // cfg.TFT_BAND_H + 1):
        _dirty[b] = True
def mark_all():
    for b in range(BANDS): _dirty[b] = True
def clear():
    if not ok: return
    _fb.fill(BLACK); mark_all()
def flush():
    if not ok: return
    for b in range(BANDS):
        if not _dirty[b]: continue
        y0 = b * cfg.TFT_BAND_H; y1 = y0 + cfg.TFT_BAND_H - 1
        c0, r0 = cfg.TFT_COLSTART, cfg.TFT_ROWSTART
        _cmd(0x2A, bytes([0, c0, 0, W - 1 + c0]))
        _cmd(0x2B, bytes([(y0+r0) >> 8, (y0+r0) & 0xFF, (y1+r0) >> 8, (y1+r0) & 0xFF]))
        _cs.value(0)
        _dc.value(0); _spi.write(b'\x2c')
        _dc.value(1); _spi.write(_mv[y0*ROWBYTES:(y1+1)*ROWBYTES])
        _cs.value(1)
        _dirty[b] = False
def text(x, y, s, col=WHITE):
    if not ok or not s: return
    _fb.text(s, x, y, col); _damage(y, y + 7)
def text_c(y, s, col=WHITE):
    text(max(0, (W - len(s)*8)//2), y, s, col)
def big(x, y, s, col=WHITE, bg=BLACK):
    if not ok: return
    _pal.pixel(0, 0, bg); _pal.pixel(1, 0, col)
    cx = x
    for ch in s:
        g = _big.get(ch)
        if g is not None: _fb.blit(g, cx, y, -1, _pal)
        cx += 16
        if cx > W: break
    _damage(y, y + 15)
def fill_rect(x, y, w, h, col):
    if not ok: return
    _fb.fill_rect(x, y, w, h, col); _damage(y, y + h - 1)
def rect(x, y, w, h, col):
    if not ok: return
    _fb.rect(x, y, w, h, col); _damage(y, y + h - 1)
def hline(y, col=GREY, x=0, w=W):
    if not ok: return
    _fb.hline(x, y, w, col); _damage(y, y)
def bar(x, y, w, h, frac, col, bg=DARK):
    if not ok: return
    if frac < 0.0: frac = 0.0
    if frac > 1.0: frac = 1.0
    fill_rect(x, y, w, h, bg)
    fw = int(w * frac)
    if fw > 0: fill_rect(x, y, fw, h, col)
    rect(x, y, w, h, GREY)
def moisture_bar(x, y, w, h, pct, thr):
    if not ok: return
    fill_rect(x, y, w, h, DARK)
    if pct is not None:
        fw = int(w * (pct / 100.0))
        col = BLUE if pct < thr + cfg.LED_BAND else GREEN
        if fw > 0: fill_rect(x, y, fw, h, col)
    tx = x + int(w * (thr / 100.0))
    hx = x + int(w * ((thr + cfg.HYST) / 100.0))
    if x <= tx < x + w: fill_rect(tx, y, 1, h, YELLOW)
    if x <= hx < x + w: fill_rect(hx, y, 1, h, GREY)
    rect(x, y, w, h, GREY)
