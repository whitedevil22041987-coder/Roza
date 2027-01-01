#pragma once
#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <DNSServer.h>
#include <Preferences.h>
#include <time.h>
#include <esp_idf_version.h>
#include <esp_https_server.h>
#include <esp_task_wdt.h>
#include <esp_random.h>
#include <lwip/sockets.h>
static const int PIN_TX = 17, PIN_RX = 18, PIN_HB = 10, PIN_BOOT = 0;
static const char* AP_PASS   = "RozaVetrov";
static const char* BASIC_USR = "admin";
static const char* BASIC_PWD = "RozaVetrov";
static const char* CERT_NOT_BEFORE = "20000101000000";
static const char* CERT_NOT_AFTER  = "20991231235959";
enum { CERT_OK = 0, CERT_BAD = 1, CERT_NOMEM = 2 };
static const uint8_t SOP = 0xAA;
static const uint8_t CMD_STATUS = 0x01, CMD_AUTO_ON = 0x02, CMD_AUTO_OFF = 0x03;
static const uint8_t CMD_W100 = 0x10, CMD_W200 = 0x11, CMD_W300 = 0x12;
static const uint8_t CMD_REBOOT = 0x20, CMD_AUX_ON = 0x30, CMD_AUX_OFF = 0x31;
static const uint8_t CMD_REM_ON = 0x40, CMD_REM_OFF = 0x41, CMD_LINK = 0x42;
static const uint8_t EVT_DONE = 0x50;
static const uint8_t RSP_OK = 0;
static const uint16_t MAX_PAYLOAD = 512;
static const uint8_t L_WIFI=1, L_AP=2, L_REM=4, L_UARTF=8, L_REST=16, L_CERTF=32, L_TIME=64;
static const uint32_t UART_TIMEOUT_MS = 1500;
static const uint32_t INT_TIMEOUT_MS  = 800;
static const uint32_t CALL_TIMEOUT_MS = 2600;
static const uint32_t PUSHLOCK_BUDGET_MS = 6000;
static const uint32_t STATUS_TTL_MS   = 5000;
static const uint32_t STATUS_BACKOFF_MAX = 30000;
static const uint32_t LINK_PUSH_MS    = 5000;
static const uint32_t RESYNC_MS       = 60000;
static const uint32_t TOKEN_TICK_MS   = 1000;
static const uint32_t RECONNECT_MS    = 15000;
static const uint32_t ASSOC_GRACE_MS  = 10000;
static const uint32_t AP_OUTAGE_MS    = 3600000UL;
static const uint32_t AP_WINDOW_MS    = 900000UL;
static const uint32_t BOOT_IGNORE_MS  = 10000;
static const uint32_t GATE_MS         = 20000;
static const uint32_t REBOOT_GRACE_MS = 10000;
static const uint32_t HB_WIN_MS       = 5000;
static const uint32_t HB_WIN_PROV_MS  = 30000;
static const uint32_t CERT_BUDGET_MS  = 20000;
static const uint32_t TOKEN_TTL_S     = 2592000UL;
static const uint32_t TOKEN_GRACE_S   = 86400UL;
static const uint16_t CTRL_PER_MIN    = 20;
static const uint16_t IP_REQ_PER_MIN  = 60;
static const uint16_t IP_FAIL_MAX     = 5;
static const uint32_t IP_BLOCK_MS     = 900000UL;
static const uint32_t IP_BLOCK_CAP_MS = 3600000UL;
extern Preferences prefs;
extern WebServer   portalSrv;
extern DNSServer   dns;
extern httpd_handle_t restSrv;
extern volatile uint32_t loopProgress;
extern volatile bool provisioning, remEnabled, uartFault, certFault, restUp, migPending;
extern String   tokCur, tokPrev;
extern uint32_t tokIssued, tokPrevUntil;
extern String   wifiSsid, wifiPass;
extern String   apPass, basicUser, basicPass;
extern uint16_t restPort;
extern bool     apActive;
extern uint8_t  apReason;
extern uint32_t apUntil, bootMs, rebootGraceUntil;
extern uint32_t lastIssueMs[2], lastDoneMs[2], lastDoneEpoch[2];
void    linkInit();
bool    linkCall(uint8_t cmd, uint8_t ch, bool high,
                 uint8_t* out, uint16_t& outlen, uint16_t maxlen, uint8_t& rsp,
                 const uint8_t* pl = nullptr, uint8_t pln = 0);
uint8_t linkFlags();
void    linkNoteReboot();
bool     certReady();
void     certInit();
bool     certSetFromPem(const String& c, const String& k, int* err = nullptr);
uint8_t* certData(); size_t certSize(); uint8_t* keyData(); size_t keySize();
void wifiInit();
void wifiLoop();
void bootButtonService();
void apRequest(uint8_t reason);
void apStopRequest();
void portalInit();
void portalStart();
void portalStop();
void portalLoop();
void     limitsInit();
bool     ipAllowed(uint32_t ip);
void     ipFail(uint32_t ip);
void     ipOk(uint32_t ip);
bool     ctrlBudget();
uint32_t peerIP(httpd_req_t* r);
int      authOk(httpd_req_t* r, int mode, String& tokenOut);
bool     tokenCheck(const String& tok);
bool     graceCheck(const String& tok);
String   tokenGetCur();
void     tokenTick();
bool     graceActive();
void restStart();
