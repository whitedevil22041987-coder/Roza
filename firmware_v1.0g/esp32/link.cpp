#include "config.h"
enum { S_FREE = 0, S_QUEUED, S_INFLIGHT, S_DONE, S_ABANDONED };
struct Slot {
  volatile uint8_t state;
  uint8_t cmd, ch, seq;
  uint8_t pl[8]; uint8_t pllen;
  uint8_t resp[MAX_PAYLOAD]; uint16_t resplen; uint8_t rsp;
  SemaphoreHandle_t sem;
};
static const int NSLOT = 4;
static Slot slots[NSLOT];
static QueueHandle_t qHigh, qLow;
static portMUX_TYPE poolMux = portMUX_INITIALIZER_UNLOCKED;
static uint8_t  rxBuf[768]; static uint16_t rxLen = 0;
static uint32_t rxBytesSeen = 0;
static uint8_t  seqCtr = 0, failStreak = 0;
static Slot*    inflight = nullptr;
static bool     gotResp = false;
static uint32_t lastLinkPush = 0, lastResync = 0;
static uint8_t  resyncStep = 0;
static uint16_t crc16(const uint8_t* d, size_t n) {
  uint16_t c = 0xFFFF;
  for (size_t i = 0; i < n; i++) {
    c ^= d[i];
    for (int j = 0; j < 8; j++) c = (c & 1) ? ((c >> 1) ^ 0xA001) : (c >> 1);
  }
  return c;
}
static uint8_t nextSeq() { do { seqCtr++; } while (seqCtr == 0); return seqCtr; }
static void logRing(uint8_t ch, uint8_t ok, uint16_t ml) {
  uint16_t idx = prefs.getUShort("lgi", 0) % 100;
  char k[8]; snprintf(k, sizeof k, "lg%u", idx);
  char v[64]; snprintf(v, sizeof v, "%lu,%u,%u,%u",
                       (unsigned long)time(nullptr), ch, ml, ok);
  prefs.putString(k, v);
  prefs.putUShort("lgi", (idx + 1) % 100);
}
static void onEvent(uint8_t ch, const uint8_t* pl, uint16_t n) {
  if (ch > 1 || n < 1) return;
  uint16_t ml = (n >= 3) ? (pl[1] | (pl[2] << 8)) : 0;
  lastDoneMs[ch] = millis();
  time_t t = time(nullptr);
  if (t > 1700000000) {
    lastDoneEpoch[ch] = (uint32_t)t;
    char k[8]; snprintf(k, sizeof k, "rd%u", ch);
    prefs.putUInt(k, (uint32_t)t);
  }
  logRing(ch, pl[0], ml);
}
static void drainRx() {
  int av = Serial1.available();
  while (av > 0 && rxLen < sizeof(rxBuf)) {
    rxBuf[rxLen++] = (uint8_t)Serial1.read();
    rxBytesSeen++; av--;
  }
  uint16_t i = 0;
  while (i < rxLen) {
    if (rxBuf[i] != SOP) { i++; continue; }
    if (rxLen - i < 3) break;
    uint16_t ln = (uint16_t)rxBuf[i + 1] | ((uint16_t)rxBuf[i + 2] << 8);
    if (ln < 8 || ln > 8 + MAX_PAYLOAD) { i++; continue; }
    if (rxLen - i < ln) break;
    uint16_t c = crc16(rxBuf + i, ln - 2);
    uint16_t g = rxBuf[i + ln - 2] | (rxBuf[i + ln - 1] << 8);
    if (c != g) { i++; continue; }
    uint8_t code = rxBuf[i + 3], ch = rxBuf[i + 4], sq = rxBuf[i + 5];
    const uint8_t* pl = rxBuf + i + 6;
    uint16_t pn = ln - 8;
    if (code == EVT_DONE) onEvent(ch, pl, pn);
    else if (inflight && sq == inflight->seq) {
      inflight->rsp = code;
      uint16_t cp = pn < sizeof(inflight->resp) ? pn : sizeof(inflight->resp);
      if (cp) memcpy(inflight->resp, pl, cp);
      inflight->resplen = cp;
      gotResp = true;
    }
    i += ln;
  }
  if (i) { memmove(rxBuf, rxBuf + i, rxLen - i); rxLen -= i; }
  if (rxLen >= sizeof(rxBuf)) rxLen = 0;
}
static void sendFrame(uint8_t code, uint8_t ch, uint8_t seq,
                      const uint8_t* pl, uint8_t n) {
  if (n > MAX_PAYLOAD) return;
  uint16_t ln = (uint16_t)n + 8;
  uint8_t f[MAX_PAYLOAD + 8];
  f[0] = SOP; f[1] = ln & 0xFF; f[2] = ln >> 8;
  f[3] = code; f[4] = ch; f[5] = seq;
  if (n) memcpy(f + 6, pl, n);
  uint16_t c = crc16(f, n + 6);
  f[n + 6] = c & 0xFF; f[n + 7] = c >> 8;
  Serial1.write(f, ln);
}
static bool transact(Slot* s, uint32_t timeout) {
  drainRx();
  rxBytesSeen = 0;
  inflight = s; gotResp = false;
  s->seq = nextSeq();
  sendFrame(s->cmd, s->ch, s->seq, s->pl, s->pllen);
  uint32_t t0 = millis();
  while (millis() - t0 < timeout) {
    drainRx();
    if (gotResp) break;
    esp_task_wdt_reset();
    vTaskDelay(pdMS_TO_TICKS(10));
  }
  drainRx();
  inflight = nullptr;
  if (gotResp) { failStreak = 0; uartFault = false; return true; }
  if ((int32_t)(millis() - rebootGraceUntil) >= 0 && rxBytesSeen == 0) {
    if (++failStreak >= 3) {
      uartFault = true;
      Serial1.end();
      Serial1.setRxBufferSize(1536);
      Serial1.begin(115200, SERIAL_8N1, PIN_RX, PIN_TX);
      rxLen = 0; failStreak = 0;
    }
  } else if (rxBytesSeen) failStreak = 0;
  return false;
}
uint8_t linkFlags() {
  uint8_t f = 0;
  if (WiFi.status() == WL_CONNECTED) f |= L_WIFI;
  if (apActive)   f |= L_AP;
  if (remEnabled) f |= L_REM;
  if (uartFault)  f |= L_UARTF;
  if (restUp)     f |= L_REST;
  if (certFault)  f |= L_CERTF;
  if (time(nullptr) > 1700000000) f |= L_TIME;
  return f;
}
static void internalCall(uint8_t cmd, uint8_t ch, const uint8_t* pl, uint8_t pln) {
  Slot* s = &slots[3];
  s->cmd = cmd; s->ch = ch; s->pllen = pln;
  if (pln) memcpy(s->pl, pl, pln);
  s->resplen = 0; s->rsp = 0xFF;
  transact(s, INT_TIMEOUT_MS);
}
static void uartTask(void*) {
  esp_task_wdt_add(nullptr);
  for (;;) {
    esp_task_wdt_reset();
    drainRx();
    uint8_t idx = 0xFF;
    if (xQueueReceive(qHigh, &idx, 0) != pdTRUE) xQueueReceive(qLow, &idx, 0);
    if (idx != 0xFF && idx < 3) {
      Slot* s = &slots[idx];
      bool run = false;
      taskENTER_CRITICAL(&poolMux);
      if (s->state == S_QUEUED) { s->state = S_INFLIGHT; run = true; }
      else if (s->state == S_ABANDONED) { s->state = S_FREE; }
      taskEXIT_CRITICAL(&poolMux);
      if (run) {
        s->resplen = 0; s->rsp = 0xFF;
        transact(s, UART_TIMEOUT_MS);
        taskENTER_CRITICAL(&poolMux);
        if (s->state == S_ABANDONED) s->state = S_FREE;
        else { s->state = S_DONE; xSemaphoreGive(s->sem); }
        taskEXIT_CRITICAL(&poolMux);
      }
    } else {
      uint32_t now = millis();
      if (now - lastLinkPush >= LINK_PUSH_MS) {
        lastLinkPush = now;
        uint8_t f = linkFlags();
        internalCall(CMD_LINK, 0, &f, 1);
      } else {
        if (resyncStep == 0 && now - lastResync >= RESYNC_MS) resyncStep = 1;
        if (resyncStep == 1) {
          internalCall(remEnabled ? CMD_REM_ON : CMD_REM_OFF, 0, nullptr, 0);
          resyncStep = 2;
        } else if (resyncStep == 2) {
          Slot* s = &slots[3];
          s->cmd = CMD_STATUS; s->ch = 0; s->pllen = 0; s->resplen = 0;
          bool ok = transact(s, INT_TIMEOUT_MS);
          bool mismatch = true;
          if (ok && s->rsp == RSP_OK) {
            String j((char*)s->resp, s->resplen);
            mismatch = ((j.indexOf("\"remote_enabled\":true") >= 0) != remEnabled);
          }
          resyncStep = mismatch ? 3 : 0;
          lastResync = now;
        } else if (resyncStep == 3) {
          internalCall(remEnabled ? CMD_REM_ON : CMD_REM_OFF, 0, nullptr, 0);
          resyncStep = 0; lastResync = now;
        }
      }
    }
    vTaskDelay(pdMS_TO_TICKS(5));
  }
}
bool linkCall(uint8_t cmd, uint8_t ch, bool high,
              uint8_t* out, uint16_t& outlen, uint16_t maxlen, uint8_t& rsp,
              const uint8_t* pl, uint8_t pln) {
  outlen = 0; rsp = 0xFF;
  int idx = -1;
  taskENTER_CRITICAL(&poolMux);
  for (int i = 0; i < 3; i++) if (slots[i].state == S_FREE) { idx = i; break; }
  if (idx >= 0) {
    slots[idx].state = S_QUEUED;
    slots[idx].cmd = cmd; slots[idx].ch = ch; slots[idx].pllen = 0;
    if (pln && pln <= sizeof(slots[idx].pl)) {
      memcpy(slots[idx].pl, pl, pln); slots[idx].pllen = pln;
    }
  }
  taskEXIT_CRITICAL(&poolMux);
  if (idx < 0) return false;
  Slot* s = &slots[idx];
  while (xSemaphoreTake(s->sem, 0) == pdTRUE) {}
  uint8_t u = (uint8_t)idx;
  if (xQueueSend(high ? qHigh : qLow, &u, pdMS_TO_TICKS(50)) != pdTRUE) {
    taskENTER_CRITICAL(&poolMux); s->state = S_FREE; taskEXIT_CRITICAL(&poolMux);
    return false;
  }
  xSemaphoreTake(s->sem, pdMS_TO_TICKS(CALL_TIMEOUT_MS));
  bool res = false;
  taskENTER_CRITICAL(&poolMux);
  if (s->state == S_DONE) {
    uint16_t cp = s->resplen < maxlen ? s->resplen : maxlen;
    if (cp) memcpy(out, s->resp, cp);
    outlen = cp; rsp = s->rsp; res = true;
    s->state = S_FREE;
  } else {
    s->state = S_ABANDONED;
  }
  taskEXIT_CRITICAL(&poolMux);
  return res;
}
void linkNoteReboot() { rebootGraceUntil = millis() + REBOOT_GRACE_MS; }
void linkInit() {
  Serial1.setRxBufferSize(1536);
  Serial1.begin(115200, SERIAL_8N1, PIN_RX, PIN_TX);
  for (int i = 0; i < NSLOT; i++) {
    slots[i].state = S_FREE;
    slots[i].sem = xSemaphoreCreateBinary();
  }
  qHigh = xQueueCreate(8, sizeof(uint8_t));
  qLow  = xQueueCreate(8, sizeof(uint8_t));
  xTaskCreatePinnedToCore(uartTask, "uart", 8192, nullptr, 2, nullptr, 1);
}
