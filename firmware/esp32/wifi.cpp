#include "config.h"
enum { W_INIT = 0, W_CONNECTING, W_CONNECTED, W_RETRY };
static uint8_t  wstate = W_INIT;
static uint32_t assocSince = 0, lastReconnect = 0, disconnectSince = 0;
static uint32_t btnT = 0; static bool btnPrev = true;
static bool bootIgnoreDone = false;
static volatile int8_t apReq = -1;
static volatile bool   apStopReq = false;
void apRequest(uint8_t reason) { apReq = (int8_t)reason; }
void apStopRequest()           { apStopReq = true; }
static void apStart(uint8_t reason) {
  if (apActive) return;
  if (WiFi.getMode() != WIFI_AP_STA) WiFi.mode(WIFI_AP_STA);
  int ch = (WiFi.status() == WL_CONNECTED) ? WiFi.channel() : 1;
  String name = "RozaESP_" + String((uint32_t)ESP.getEfuseMac(), HEX);
  WiFi.softAP(name.c_str(), apPass.c_str(), ch);
  dns.start(53, "*", WiFi.softAPIP());
  portalStart();
  apActive = true; apReason = reason;
  if (reason == 2 || reason == 3) apUntil = millis() + AP_WINDOW_MS;
}
static void apStop() {
  if (!apActive) return;
  portalStop(); dns.stop();
  WiFi.softAPdisconnect(true);
  apActive = false; apReason = 0;
}
void wifiInit() {
  WiFi.mode(WIFI_AP_STA);
  WiFi.setAutoReconnect(false);
  if (wifiSsid.length()) {
    WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
    wstate = W_CONNECTING; assocSince = millis();
  }
  configTime(0, 0, "pool.ntp.org");
  if (!wifiSsid.length())                 apStart(4);
  else if (prefs.getBool("retry", false)) apStart(2);
}
void bootButtonService() {
  uint32_t now = millis();
  bool cur = digitalRead(PIN_BOOT);
  if (!bootIgnoreDone && (int32_t)(now - BOOT_IGNORE_MS) >= 0) bootIgnoreDone = true;
  if (!cur && btnPrev) btnT = now ? now : 1;
  if (cur && !btnPrev && btnT) {
    uint32_t d = now - btnT; btnT = 0;
    if (bootIgnoreDone) {
      if (d >= 10000) {
        prefs.putString("ssid", ""); prefs.putString("pass", "");
        prefs.putBool("retry", false);
        wifiSsid = ""; wifiPass = "";
        prefs.remove("ap_pass"); prefs.remove("ba_usr"); prefs.remove("ba_pwd");
        apPass = AP_PASS; basicUser = BASIC_USR; basicPass = BASIC_PWD;
        WiFi.disconnect(false, true);
        apStop(); apStart(4);
      } else if (d >= 3000) {
        apStart(3);
      }
    }
  }
  btnPrev = cur;
}
void wifiLoop() {
  uint32_t now = millis();
  if (apStopReq) { apStopReq = false; apStop(); }
  int8_t r = apReq;
  if (r >= 0) { apReq = -1; apStart((uint8_t)r); }
  bool connected = (WiFi.status() == WL_CONNECTED);
  if (connected) {
    if (wstate != W_CONNECTED) { wstate = W_CONNECTED; disconnectSince = 0; }
    if (apActive && (apReason == 1 || apReason == 2 || apReason == 4)) {
      apStop(); prefs.putBool("retry", false);
    }
    if (apActive && apReason == 3 && (int32_t)(now - apUntil) >= 0) apStop();
    return;
  }
  if (!disconnectSince) disconnectSince = now;
  if (wstate == W_CONNECTED) { wstate = W_RETRY; assocSince = now; }
  if (!wifiSsid.length()) {
    wstate = W_INIT;
  } else {
    if (wstate != W_CONNECTING && now - lastReconnect >= RECONNECT_MS) {
      lastReconnect = now;
      WiFi.reconnect();
      wstate = W_CONNECTING; assocSince = now;
    }
    if (wstate == W_CONNECTING && now - assocSince >= ASSOC_GRACE_MS) wstate = W_RETRY;
  }
  bool need = !wifiSsid.length() || prefs.getBool("retry", false)
              || ((int32_t)(now - disconnectSince) >= (int32_t)AP_OUTAGE_MS);
  if (need && !apActive)
    apStart(!wifiSsid.length() ? 4 : (prefs.getBool("retry", false) ? 2 : 1));
  if (apActive && (apReason == 2 || apReason == 3) && (int32_t)(now - apUntil) >= 0) {
    bool wasRetry = (apReason == 2);
    apStop();
    if (wasRetry) prefs.putBool("retry", false);
  }
}
