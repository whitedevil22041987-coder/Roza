#include "config.h"
struct IpEnt {
  uint32_t ip; uint16_t fails; uint32_t win; uint32_t block; uint8_t lvl;
  uint16_t reqs; uint32_t rwin; uint32_t last;
};
static IpEnt ips[32];
static uint32_t ctrlWin = 0; static uint16_t ctrlN = 0;
static SemaphoreHandle_t tokMux = nullptr;
void limitsInit() {
  if (!tokMux) tokMux = xSemaphoreCreateMutex();
}
uint32_t peerIP(httpd_req_t* r) {
  int fd = httpd_req_to_sockfd(r);
  struct sockaddr_in6 a6; socklen_t l = sizeof(a6);
  if (getpeername(fd, (struct sockaddr*)&a6, &l) != 0) return 0;
  if (a6.sin6_family == AF_INET) {
    struct sockaddr_in* a4 = (struct sockaddr_in*)&a6;
    return ntohl(a4->sin_addr.s_addr);
  }
  const uint8_t* p = a6.sin6_addr.un.u8_addr;
  return ((uint32_t)p[12] << 24) | ((uint32_t)p[13] << 16) |
         ((uint32_t)p[14] << 8) | p[15];
}
static bool isAPNet(uint32_t ip) { return (ip & 0xFFFFFF00UL) == 0xC0A80400UL; }
static IpEnt* ent(uint32_t ip) {
  uint32_t now = millis();
  for (int i = 0; i < 32; i++) if (ips[i].ip == ip) { ips[i].last = now; return &ips[i]; }
  IpEnt* e = nullptr; uint32_t oldest = 0;
  for (int i = 0; i < 32; i++) {
    if (!ips[i].ip) { e = &ips[i]; break; }
    if (!ips[i].block) {
      if (!e || (int32_t)(ips[i].last - oldest) < 0) { oldest = ips[i].last; e = &ips[i]; }
    }
  }
  if (!e) return nullptr;
  memset(e, 0, sizeof(*e)); e->ip = ip; e->last = now;
  return e;
}
bool ipAllowed(uint32_t ip) {
  if (!ip) return false;
  if (isAPNet(ip)) return true;
  IpEnt* e = ent(ip);
  if (!e) return false;
  uint32_t now = millis();
  if (e->block && (int32_t)(now - e->block) < 0) return false;
  if (e->block) { e->block = 0; e->fails = 0; }
  if (now - e->rwin >= 60000) { e->rwin = now; e->reqs = 0; }
  return ++e->reqs <= IP_REQ_PER_MIN;
}
void ipFail(uint32_t ip) {
  if (!ip || isAPNet(ip)) return;
  IpEnt* e = ent(ip);
  if (!e) return;
  uint32_t now = millis();
  if (now - e->win >= 60000) { e->win = now; e->fails = 0; }
  if (++e->fails >= IP_FAIL_MAX) {
    uint32_t d = IP_BLOCK_MS << (e->lvl < 3 ? e->lvl : 3);
    if (d > IP_BLOCK_CAP_MS) d = IP_BLOCK_CAP_MS;
    if (e->lvl < 255) e->lvl++;
    e->block = now + d; e->fails = 0;
  }
}
void ipOk(uint32_t ip) {
  if (!ip || isAPNet(ip)) return;
  IpEnt* e = ent(ip);
  if (!e) return;
  e->fails = 0; e->lvl = 0; e->block = 0;
}
bool ctrlBudget() {
  uint32_t now = millis();
  if (now - ctrlWin >= 60000) { ctrlWin = now; ctrlN = 0; }
  return ++ctrlN <= CTRL_PER_MIN;
}
bool graceActive() {
  if (tokMux && xSemaphoreTake(tokMux, pdMS_TO_TICKS(50)) != pdTRUE) return false;
  time_t t = time(nullptr);
  bool res = tokPrev.length() && (int64_t)t >= 1700000000LL &&
             (int64_t)t <= (int64_t)tokPrevUntil;
  if (tokMux) xSemaphoreGive(tokMux);
  return res;
}
bool graceCheck(const String& tok) {
  if (!tok.length()) return false;
  if (tokMux && xSemaphoreTake(tokMux, pdMS_TO_TICKS(50)) != pdTRUE) return false;
  time_t t = time(nullptr);
  bool res = tokPrev.length() && (int64_t)t >= 1700000000LL &&
             (int64_t)t <= (int64_t)tokPrevUntil && tok == tokPrev;
  if (tokMux) xSemaphoreGive(tokMux);
  return res;
}
bool tokenCheck(const String& tok) {
  if (!tok.length()) return false;
  if (tokMux && xSemaphoreTake(tokMux, pdMS_TO_TICKS(50)) != pdTRUE) return false;
  bool res = (tok == tokCur);
  if (tokMux) xSemaphoreGive(tokMux);
  return res;
}
String tokenGetCur() {
  if (tokMux && xSemaphoreTake(tokMux, pdMS_TO_TICKS(50)) != pdTRUE) return tokCur;
  String c = tokCur;
  if (tokMux) xSemaphoreGive(tokMux);
  return c;
}
void tokenTick() {
  time_t t = time(nullptr);
  if (t < 1700000000) return;
  if (tokMux && xSemaphoreTake(tokMux, pdMS_TO_TICKS(50)) != pdTRUE) return;
  if (migPending) {
    tokPrevUntil = (uint32_t)t + TOKEN_GRACE_S;
    prefs.putUInt("tokpu", tokPrevUntil);
    prefs.putBool("mig", false);
    migPending = false;
  }
  if (!tokIssued) {
    tokIssued = (uint32_t)t;
    prefs.putUInt("toki", tokIssued);
    if (tokMux) xSemaphoreGive(tokMux);
    return;
  }
  if ((int64_t)t < (int64_t)tokIssued ||
      (uint32_t)((uint32_t)t - tokIssued) <= TOKEN_TTL_S) {
    if (tokMux) xSemaphoreGive(tokMux);
    return;
  }
  tokPrev = tokCur; tokPrevUntil = (uint32_t)t + TOKEN_GRACE_S;
  uint8_t rb[16];
  for (int i = 0; i < 16; i += 4) { uint32_t v = esp_random(); memcpy(rb + i, &v, 4); }
  char h[33]; for (int i = 0; i < 16; i++) sprintf(h + i * 2, "%02x", rb[i]);
  tokCur = String(h); tokIssued = (uint32_t)t;
  prefs.putString("tok", tokCur); prefs.putString("tokp", tokPrev);
  prefs.putUInt("toki", tokIssued); prefs.putUInt("tokpu", tokPrevUntil);
  if (tokMux) xSemaphoreGive(tokMux);
  ctrlWin = millis(); ctrlN = 0;
}
static String hdr(httpd_req_t* r, const char* n) {
  char b[96];
  if (httpd_req_get_hdr_value_str(r, n, b, sizeof b) != ESP_OK) return "";
  return String(b);
}
int authOk(httpd_req_t* r, int mode, String& tokenOut) {
  uint32_t ip = peerIP(r);
  tokenOut = hdr(r, "X-Token");
  if (!ip) return 1;
  if (!ipAllowed(ip)) return 2;
  if (tokenCheck(tokenOut)) { ipOk(ip); return 0; }
  if (graceCheck(tokenOut)) return (mode == 1) ? 0 : 1;
  ipFail(ip);
  return 1;
}
