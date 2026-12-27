#include "config.h"
static String   statusCache;
static uint32_t statusMs = 0, statusNext = 0, statusBackoff = STATUS_TTL_MS;
static bool     statusOk = false;
static String   pendExec, pendLock, pendExecOwner, pendLockOwner;
static uint32_t pendExecMs = 0, pendLockMs = 0;
static String qarg(httpd_req_t* r, const char* k) {
  char q[160], v[64];
  if (httpd_req_get_url_query_str(r, q, sizeof q) != ESP_OK) return "";
  if (httpd_query_key_value(q, k, v, sizeof v) != ESP_OK) return "";
  return String(v);
}
static bool parseCh(httpd_req_t* r, uint8_t& ch) {
  String s = qarg(r, "ch");
  if (s.length() != 1) return false;
  char c = s[0];
  if (c != '0' && c != '1') return false;
  ch = (uint8_t)(c - '0');
  return true;
}
static bool graceClient(httpd_req_t* r) {
  char b[96];
  if (httpd_req_get_hdr_value_str(r, "X-Token", b, sizeof b) != ESP_OK) return false;
  return graceCheck(String(b));
}
static void reply(httpd_req_t* r, int code, const char* baseType, const String& body) {
  httpd_resp_set_status(r,
      code == 200 ? "200 OK" : code == 202 ? "202 Accepted" :
      code == 401 ? "401 Unauthorized" : code == 403 ? "403 Forbidden" :
      code == 429 ? "429 Too Many Requests" :
      code == 503 ? "503 Service Unavailable" : "400 Bad Request");
  String t = String(baseType) + "; charset=utf-8";
  httpd_resp_set_type(r, t.c_str());
  if ((code == 200 || code == 202) && graceClient(r)) {
    String nt = tokenGetCur();
    httpd_resp_set_hdr(r, "X-New-Token", nt.c_str());
  }
  httpd_resp_send(r, body.c_str(), body.length());
}
static int authGate(httpd_req_t* r, int mode, String& tk) {
  int a = authOk(r, mode, tk);
  if (a == 2) { reply(r, 429, "text/plain", "ЛИМИТ: слишком частые запросы"); return 2; }
  if (a == 1) { reply(r, 401, "text/plain", "ДОСТУП: неверный или устаревший токен"); return 1; }
  return 0;
}
static bool gateOk(uint8_t ch) {
  uint32_t now = millis();
  if (lastIssueMs[ch] && now - lastIssueMs[ch] < GATE_MS) return false;
  if (lastDoneMs[ch]  && now - lastDoneMs[ch]  < GATE_MS) return false;
  time_t t = time(nullptr);
  if (t > 1700000000 && lastDoneEpoch[ch] &&
      (uint32_t)t - lastDoneEpoch[ch] < 20) return false;
  return true;
}
static int keyPos(const String& j, const char* key) {
  int p = j.indexOf(key);
  if (p < 0) return -1;
  p += (int)strlen(key);
  while (p < (int)j.length() && (j[p] == ':' || j[p] == ' ')) p++;
  return p;
}
static String readTok(const String& j, int p) {
  if (p < 0) return "";
  int e = p;
  while (e < (int)j.length() && j[e] != ',' && j[e] != ']' && j[e] != '}') e++;
  return j.substring(p, e);
}
static String jfield(const String& j, const char* key) {
  return readTok(j, keyPos(j, key));
}
static String flagsList(int fl) {
  const char* names[15] = {"ДИСП","ЦИКЛ","RTC","EEP","ЛЮКС","ИНИТ","СВЯЗЬ",
                           "ЗАМЕР","ОЧЕРЬ","СТОП","ДРЕНАЖ","ESP","ШИНА",
                           "КАЛ_ПОДДОН","БАТАРЕЯ"};
  String out = "["; bool first = true;
  for (int i = 0; i < 15; i++) {
    if (fl & (1 << i)) {
      if (!first) out += ",";
      out += "\""; out += names[i]; out += "\"";
      first = false;
    }
  }
  out += "]";
  return out;
}
static String buildSummary(const String& j) {
  int mp = j.indexOf("\"moisture\":[");
  String m1 = "--", m2 = "--";
  if (mp >= 0) {
    int s1 = mp + 12;
    m1 = readTok(j, s1);
    int s2 = j.indexOf(',', s1);
    if (s2 >= 0) m2 = readTok(j, s2 + 1);
  }
  if (m1 != "null" && m1 != "--") m1 += "%";
  if (m2 != "null" && m2 != "--") m2 += "%";
  String t = jfield(j, "\"temperature\"");
  String l = jfield(j, "\"light\"");
  String b = jfield(j, "\"vbat\"");
  String s = "К1 " + (m1 == "null" ? String("--") : m1);
  s += " | К2 " + (m2 == "null" ? String("--") : m2);
  s += " | T " + (t == "null" || t == "" ? String("--") : t + "C");
  s += " | L " + (l == "null" || l == "" ? String("--") : l + " лк");
  s += " | U " + (b == "null" || b == "" ? String("--") : b + "В");
  return s;
}
static String wateringState(int fl) {
  String s;
  if (fl & 512)  s += "АВАРИЯ (HALT)";
  if (fl & 128)  { if (s.length()) s += " + "; s += "ЗАМЕР влажности"; }
  if (fl & 256)  { if (s.length()) s += " + "; s += "ОЧЕРЬ ручного полива"; }
  if (fl & 1024) { if (s.length()) s += " + "; s += "ДРЕНАЖ поддонов"; }
  if (!s.length()) s = "простой";
  return s;
}
static esp_err_t h_status(httpd_req_t* r) {
  String tk;
  if (authGate(r, 1, tk)) return ESP_OK;
  uint32_t now = millis();
  if ((!statusOk || now - statusMs >= STATUS_TTL_MS) && (int32_t)(now - statusNext) >= 0) {
    uint8_t buf[MAX_PAYLOAD]; uint16_t n = 0; uint8_t rsp = 0xFF;
    if (linkCall(CMD_STATUS, 0, false, buf, n, sizeof buf, rsp) && rsp == RSP_OK) {
      statusCache = String((char*)buf, n);
      statusOk = true; statusMs = millis();
      statusBackoff = STATUS_TTL_MS; statusNext = statusMs + STATUS_TTL_MS;
    } else {
      statusNext = now + statusBackoff;
      if (statusBackoff < STATUS_BACKOFF_MAX) statusBackoff *= 2;
    }
  }
  String body;
  if (statusOk && statusCache.endsWith("}")) {
    uint32_t age = (millis() - statusMs) / 1000;
    int fl = jfield(statusCache, "\"flags\"").toInt();
    body  = statusCache.substring(0, statusCache.length() - 1);
    body += ",\"age\":" + String(age);
    body += ",\"stale\":" + String(age > 10 ? "true" : "false");
    body += ",\"uart_fault\":" + String(uartFault ? "true" : "false");
    body += ",\"rest\":" + String(restUp ? "true" : "false");
    body += ",\"ap\":" + String(apActive ? "true" : "false");
    body += ",\"cert\":" + String(certFault ? "false" : "true");
    body += ",\"link\":\"" + String(uartFault ? "СВЯЗЬ ПОТЕРЯНА" : "СВЯЗЬ OK") + "\"";
    body += ",\"watering\":\"" + wateringState(fl) + "\"";
    body += ",\"flags_list\":" + flagsList(fl);
    body += ",\"summary\":\"" + buildSummary(statusCache) + "\"";
    body += ",\"fw\":\"1.0g\"}";
  } else {
    body  = "{\"stale\":true,\"uart_fault\":" + String(uartFault ? "true" : "false");
    body += ",\"rest\":" + String(restUp ? "true" : "false");
    body += ",\"ap\":" + String(apActive ? "true" : "false");
    body += ",\"cert\":" + String(certFault ? "false" : "true");
    body += ",\"link\":\"" + String(uartFault ? "СВЯЗЬ ПОТЕРЯНА" : "СВЯЗЬ OK") + "\"";
    body += ",\"summary\":\"нет данных Pico\"";
    body += ",\"fw\":\"1.0g\"}";
  }
  reply(r, 200, "application/json", body);
  return ESP_OK;
}
static esp_err_t h_token(httpd_req_t* r) {
  String tk;
  if (authGate(r, 1, tk)) return ESP_OK;
  reply(r, 200, "application/json", "{\"token\":\"" + tokenGetCur() + "\"}");
  return ESP_OK;
}
static bool pushLock(bool en) {
  uint8_t buf[MAX_PAYLOAD]; uint16_t n = 0; uint8_t rsp = 0xFF;
  uint32_t t0 = millis();
  for (int a = 0; a < 2; a++) {
    if (millis() - t0 + CALL_TIMEOUT_MS > PUSHLOCK_BUDGET_MS) return false;
    if (!linkCall(en ? CMD_REM_ON : CMD_REM_OFF, 0, true, buf, n, sizeof buf, rsp))
      return false;
    n = 0; rsp = 0xFF;
    if (millis() - t0 + CALL_TIMEOUT_MS > PUSHLOCK_BUDGET_MS) return false;
    if (!linkCall(CMD_STATUS, 0, true, buf, n, sizeof buf, rsp))
      return false;
    if (rsp != RSP_OK) continue;
    String j((char*)buf, n);
    if ((j.indexOf("\"remote_enabled\":true") >= 0) == en) return true;
  }
  return false;
}
static esp_err_t h_lock(httpd_req_t* r) {
  String tk;
  if (authGate(r, 0, tk)) return ESP_OK;
  if (!ctrlBudget()) { reply(r, 429, "text/plain", "ЛИМИТ: слишком частые запросы"); return ESP_OK; }
  String op = qarg(r, "op");
  if (op != "on" && op != "off") {
    reply(r, 400, "text/plain", "ОШИБКА ЗАПРОСА: op должен быть on/off"); return ESP_OK;
  }
  String owner = tk + "@" + String(peerIP(r));
  uint32_t now = millis();
  if (pendLock == op && pendLockOwner == owner && now - pendLockMs < 5000) {
    pendLock = ""; pendLockOwner = "";
    bool en = (op == "off");
    remEnabled = en; prefs.putBool("rem", en);
    bool ok = pushLock(en);
    if (op == "on") reply(r, 200, "text/plain", ok ? "УУ ЗАБЛОКИРОВАНО" : "УУ ЗАБЛОКИРОВАНО (Pico не подтвердил)");
    else            reply(r, 200, "text/plain", ok ? "УУ РАЗБЛОКИРОВАНО" : "УУ РАЗБЛОКИРОВАНО (Pico не подтвердил)");
  } else {
    pendLock = op; pendLockOwner = owner; pendLockMs = now;
    reply(r, 202, "text/plain", "ВЗВОД: повторите запрос для подтверждения");
  }
  return ESP_OK;
}
static String picoErr(uint8_t rsp) {
  switch (rsp) {
    case 1: return "ОТКАЗ: операция отклонена Pico (блокировка/недопустимо)";
    case 2: return "ЗАНЯТО: активна фаза, замер или режим";
    case 3: return "ОТКАЗ: авария канала или нет калибровки";
    case 4: return "ОШИБКА ПАРАМЕТРОВ: проверьте ch/ml";
    default: return "ОТКАЗ Pico: код " + String(rsp);
  }
}
static esp_err_t h_exec(httpd_req_t* r) {
  String tk;
  if (authGate(r, 0, tk)) return ESP_OK;
  if (!remEnabled)   { reply(r, 403, "text/plain", "ОТКАЗ: удалённое управление заблокировано"); return ESP_OK; }
  if (!ctrlBudget()) { reply(r, 429, "text/plain", "ЛИМИТ: слишком частые запросы"); return ESP_OK; }
  String op = qarg(r, "op");
  uint8_t ch = 0;
  bool chOk = parseCh(r, ch);
  int ml = qarg(r, "ml").toInt();
  uint8_t cmd = 0;
  if      (op == "auto_on")  cmd = CMD_AUTO_ON;
  else if (op == "auto_off") cmd = CMD_AUTO_OFF;
  else if (op == "aux_on")   cmd = CMD_AUX_ON;
  else if (op == "aux_off")  cmd = CMD_AUX_OFF;
  else if (op == "reboot") { cmd = CMD_REBOOT; ch = 0; chOk = true; }
  else if (op == "water") {
    if      (ml == 100) cmd = CMD_W100;
    else if (ml == 200) cmd = CMD_W200;
    else if (ml == 300) cmd = CMD_W300;
    else { reply(r, 400, "text/plain", "ОШИБКА ЗАПРОСА: ml должен быть 100/200/300"); return ESP_OK; }
    if (!chOk) { reply(r, 400, "text/plain", "ОШИБКА ЗАПРОСА: ch должен быть 0 или 1"); return ESP_OK; }
    if (!gateOk(ch)) { reply(r, 200, "text/plain", "ЗАНЯТО: менее 20 с с завершения дозы"); return ESP_OK; }
  } else { reply(r, 400, "text/plain", "ОШИБКА ЗАПРОСА: проверьте op/ch/ml"); return ESP_OK; }
  if ((cmd == CMD_AUX_ON || cmd == CMD_AUX_OFF) && ch != 0) {
    reply(r, 400, "text/plain", "ОШИБКА ЗАПРОСА: доступен только AUX ch=0"); return ESP_OK;
  }
  String key = op + ":" + String(ch) + ":" + String(ml);
  String owner = tk + "@" + String(peerIP(r));
  uint32_t now = millis();
  if (pendExec == key && pendExecOwner == owner && now - pendExecMs < 5000) {
    pendExec = ""; pendExecOwner = "";
    uint8_t buf[MAX_PAYLOAD]; uint16_t n = 0; uint8_t rsp = 0xFF;
    if (!linkCall(cmd, ch, true, buf, n, sizeof buf, rsp)) {
      reply(r, 200, "text/plain", "ТАЙМАУТ: Pico не отвечает по UART"); return ESP_OK;
    }
    if (cmd == CMD_REBOOT && rsp == RSP_OK) linkNoteReboot();
    if (cmd >= CMD_W100 && cmd <= CMD_W300 && rsp == RSP_OK) lastIssueMs[ch] = millis();
    String res;
    if (rsp != RSP_OK) res = picoErr(rsp);
    else if (cmd >= CMD_W100 && cmd <= CMD_W300) res = "СТАРТ: канал " + String(ch+1) + ", " + String(ml) + " мл";
    else if (cmd == CMD_AUX_ON)   res = "AUX1 ВКЛ";
    else if (cmd == CMD_AUX_OFF)  res = "AUX1 ВЫКЛ";
    else if (cmd == CMD_AUTO_ON)  res = "АВТО ВКЛ";
    else if (cmd == CMD_AUTO_OFF) res = "АВТО ВЫКЛ";
    else if (cmd == CMD_REBOOT)   res = "ПЕРЕЗАПУСК ПОДТВЕРЖДЁН";
    else res = "ВЫПОЛНЕНО";
    reply(r, 200, "text/plain", res);
  } else {
    pendExec = key; pendExecOwner = owner; pendExecMs = now;
    reply(r, 202, "text/plain", "ВЗВОД: повторите запрос для подтверждения");
  }
  return ESP_OK;
}
static httpd_uri_t uStatus, uToken, uLock, uExec;
void restStart() {
  if (restSrv || !certReady()) return;
  httpd_ssl_config_t sc = HTTPD_SSL_CONFIG_DEFAULT();
#if ESP_IDF_VERSION_MAJOR >= 5
  sc.servercert  = certData(); sc.servercert_len = certSize();
  sc.privkey_pem = keyData();  sc.privkey_len    = keySize();
  sc.port_secure = restPort;
#else
  sc.cacert_pem  = certData(); sc.cacert_len     = certSize();
  sc.prvtkey_pem = keyData();  sc.prvtkey_len    = keySize();
  sc.port_secure = restPort;
#endif
  sc.httpd.server_port      = restPort;
  sc.httpd.ctrl_port        = 32769;
  sc.httpd.max_open_sockets = 4;
  sc.httpd.stack_size       = 12288;
  sc.httpd.core_id          = 0;
  if (httpd_ssl_start(&restSrv, &sc) != ESP_OK) {
    restSrv = nullptr; restUp = false; certFault = true;
    apRequest(3);
    return;
  }
  memset(&uStatus, 0, sizeof uStatus);
  uStatus.uri = "/status"; uStatus.method = HTTP_GET;  uStatus.handler = h_status;
  memset(&uToken, 0, sizeof uToken);
  uToken.uri = "/token";   uToken.method = HTTP_GET;   uToken.handler = h_token;
  memset(&uLock, 0, sizeof uLock);
  uLock.uri = "/lock";     uLock.method = HTTP_POST;   uLock.handler = h_lock;
  memset(&uExec, 0, sizeof uExec);
  uExec.uri = "/exec";     uExec.method = HTTP_POST;   uExec.handler = h_exec;
  httpd_register_uri_handler(restSrv, &uStatus);
  httpd_register_uri_handler(restSrv, &uToken);
  httpd_register_uri_handler(restSrv, &uLock);
  httpd_register_uri_handler(restSrv, &uExec);
  restUp = true;
}
