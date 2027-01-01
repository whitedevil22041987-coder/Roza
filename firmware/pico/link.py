import time
from machine import Pin, UART
import cfg
from util import crc16, u16
uart = None
ok = False
_buf = bytearray()
_rx_t = None
_handler = None
def init():
    global uart, ok
    uart = UART(1, cfg.UART_BAUD, tx=Pin(cfg.PIN_UART_TX), rx=Pin(cfg.PIN_UART_RX))
    ok = True
    return True
def set_handler(fn):
    global _handler
    _handler = fn
def send(code, ch, seq, payload=b''):
    if not ok or len(payload) > cfg.MAX_PAYLOAD: return False
    ln = len(payload) + 8
    f = bytearray((cfg.SOP,)) + u16(ln) + bytearray((code, ch, seq)) + payload
    f += u16(crc16(f))
    uart.write(f)
    return True
def event(code, ch, payload=b''):
    return send(code, ch, 0, payload)
def flush():
    if not ok: return
    try: uart.flush()
    except: pass
def _read():
    global _rx_t
    n = uart.any()
    if not n: return
    chunk = uart.read(min(n, 256))
    if not chunk: return
    _buf.extend(chunk)
    _rx_t = time.ticks_ms()
    over = len(_buf) - cfg.UART_BUF_MAX
    if over > 0: del _buf[:over]
def frames():
    global _rx_t
    out = []
    if not ok: return out
    _read()
    if _rx_t is not None and time.ticks_diff(time.ticks_ms(), _rx_t) > 500:
        _buf[:] = b''; _rx_t = None
    while len(out) < cfg.UART_FRAMES_PER_TICK:
        i = 0; n = len(_buf)
        while i < n and _buf[i] != cfg.SOP: i += 1
        if i:
            del _buf[:i]; n = len(_buf)
        if n < 3: break
        ln = _buf[1] | (_buf[2] << 8)
        if ln < 8 or ln > 8 + cfg.MAX_PAYLOAD:
            del _buf[0]; continue
        if n < ln: break
        fr = bytes(_buf[:ln])
        if crc16(fr[:-2]) == int.from_bytes(fr[-2:], 'little'):
            del _buf[:ln]
            out.append((fr[3], fr[4], fr[5], fr[6:-2]))
        else:
            del _buf[0]
    if not _buf: _rx_t = None
    return out
def poll():
    if _handler is None: return
    for code, ch, seq, pl in frames():
        try:
            rsp, data = _handler(code, ch, pl)
        except Exception:
            rsp, data = cfg.RSP_FAULT, None
        send(rsp, 0, seq, data if data else b'')
