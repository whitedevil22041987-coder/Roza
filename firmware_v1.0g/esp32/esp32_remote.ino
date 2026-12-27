#include "config.h"
Preferences    prefs;
WebServer      portalSrv(80);
DNSServer      dns;
httpd_handle_t restSrv = nullptr;
volatile uint32_t loopProgress = 0;
volatile bool provisioning = false, remEnabled = false, uartFault = false;
volatile bool certFault = false, restUp = false, migPending = false;
String   tokCur, tokPrev;
uint32_t tokIssued = 0, tokPrevUntil = 0;
String   wifiSsid, wifiPass;
String   apPass, basicUser, basicPass;
uint16_t restPort = 443;
bool     apActive = false;
uint8_t  apReason = 0;
uint32_t apUntil = 0, bootMs = 0, rebootGraceUntil = 0;
uint32_t lastIssueMs[2] = {0,0}, lastDoneMs[2] = {0,0}, lastDoneEpoch[2] = {0,0};
static uint32_t lastTokenTick = 0;

size_t getArduinoLoopTaskStackSize(void) { return 16384; }

static void hbTask(void*) {
  pinMode(PIN_HB, OUTPUT);
  uint32_t lastCnt = 0, lastChange = millis();
  bool lvl = false;
  for (;;) {
    uint32_t c = loopProgress;
    if (c != lastCnt) { lastCnt = c; lastChange = millis(); }
    uint32_t win = provisioning ? HB_WIN_PROV_MS : HB_WIN_MS;
    if (millis() - lastChange < win) { lvl = !lvl; digitalWrite(PIN_HB, lvl); }
    vTaskDelay(pdMS_TO_TICKS(250));
  }
}
static void newToken() {
  uint8_t rb[16];
  for (int i = 0; i < 16; i += 4) { uint32_t v = esp_random(); memcpy(rb + i, &v, 4); }
  char h[33]; for (int i = 0; i < 16; i++) sprintf(h + i * 2, "%02x", rb[i]);
  tokPrev = tokCur; tokCur = String(h);
  prefs.putString("tok", tokCur); prefs.putString("tokp", tokPrev);
}
void setup() {
  bootMs = millis();
  xTaskCreatePinnedToCore(hbTask, "hb", 2048, nullptr, 3, nullptr, 1);
  prefs.begin("roza", false);
  limitsInit();
  wifiSsid = prefs.getString("ssid", "");
  wifiPass = prefs.getString("pass", "");
  apPass    = prefs.getString("ap_pass", AP_PASS);
  basicUser = prefs.getString("ba_usr",  BASIC_USR);
  basicPass = prefs.getString("ba_pwd",  BASIC_PWD);
  if (apPass.length() < 8 || apPass.length() > 63)       apPass = AP_PASS;
  if (basicUser.length() < 1 || basicUser.length() > 32) basicUser = BASIC_USR;
  if (basicPass.length() < 8 || basicPass.length() > 63) basicPass = BASIC_PWD;
  restPort = prefs.getUShort("port", 443);
  if (restPort == 80) restPort = 443;
  tokCur       = prefs.getString("tok", "");
  tokPrev      = prefs.getString("tokp", "");
  tokIssued    = prefs.getUInt("toki", 0);
  tokPrevUntil = prefs.getUInt("tokpu", 0);
  remEnabled   = prefs.getBool("rem", false);
  migPending   = prefs.getBool("mig", false);
  for (int i = 0; i < 2; i++) {
    char k[8]; snprintf(k, sizeof k, "rd%u", i);
    lastDoneEpoch[i] = prefs.getUInt(k, 0);
  }
  if (tokCur.length() != 32) {
    newToken();
    tokIssued = 0; prefs.putUInt("toki", 0);
    time_t t = time(nullptr);
    if (t > 1700000000) {
      tokPrevUntil = (uint32_t)t + TOKEN_GRACE_S;
      prefs.putUInt("tokpu", tokPrevUntil);
      prefs.putBool("mig", false); migPending = false;
    } else {
      migPending = true; prefs.putBool("mig", true);
    }
  }
  pinMode(PIN_BOOT, INPUT_PULLUP);
#if ESP_IDF_VERSION_MAJOR >= 5
  esp_task_wdt_config_t wc;
  memset(&wc, 0, sizeof wc);
  wc.timeout_ms = 10000; wc.idle_core_mask = 0; wc.trigger_panic = true;
  if (esp_task_wdt_init(&wc) == ESP_ERR_INVALID_STATE) {
    esp_task_wdt_reconfigure(&wc);
  }
#else
  esp_task_wdt_init(10, true);
#endif
  esp_task_wdt_add(nullptr);
  linkInit();
  portalInit();
  wifiInit();
  certInit();
  if (certReady()) restStart();
}
void loop() {
  esp_task_wdt_reset();
  loopProgress++;
  uint32_t now = millis();
  if (now - lastTokenTick >= TOKEN_TICK_MS) { lastTokenTick = now; tokenTick(); }
  bootButtonService();
  wifiLoop();
  portalLoop();
  delay(2);
}
