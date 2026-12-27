#include "config.h"
static bool registered = false;
static String esc(const String& s) {
  String o; o.reserve(s.length() + 8);
  for (unsigned i = 0; i < s.length(); i++) {
    char c = s[i];
    if      (c == '&')  o += "&amp;";
    else if (c == '<')  o += "&lt;";
    else if (c == '>')  o += "&gt;";
    else if (c == '\'') o += "&#39;";
    else if (c == '"')  o += "&quot;";
    else                o += c;
  }
  return o;
}
static bool guard() {
  if (!apActive) {
    portalSrv.send(403, "text/plain; charset=utf-8", "только в режиме настройки");
    return false;
  }
  if (!portalSrv.authenticate(basicUser.c_str(), basicPass.c_str())) {
    portalSrv.requestAuthentication(); return false;
  }
  return true;
}
static void p_root() {
  if (!guard()) return;
  String h = "<html><head><meta charset='utf-8'></head><body><h2>Roza ESP32 — настройка</h2>";
  h += "<form method='POST' action='/save'>";
  h += "SSID:<br><input name='ssid' value='" + esc(wifiSsid) + "'><br>";
  h += "Пароль:<br><input name='pass' type='password'><br>";
  h += "Порт REST:<br><input name='port' value='" + String(restPort) + "'><br>";
  h += "<input type='submit' value='Сохранить'></form><hr>Токен:<pre>" + esc(tokCur) + "</pre>";
  h += "<hr><b>BOOT 3 с</b> = режим настройки, <b>BOOT 10 с</b> = сброс Wi-Fi и учётных данных";
  if (certFault || !restUp) {
    h += "<hr><b>Требуется сертификат</b> (PEM, не более ~2 КБ на поле)";
    h += "<form method='POST' action='/cert'>";
    h += "CERT PEM:<br><textarea name='c' rows='8' cols='64'></textarea><br>";
    h += "KEY PEM:<br><textarea name='k' rows='8' cols='64'></textarea><br>";
    h += "<input type='submit' value='Загрузить'></form>";
  }
  h += "<hr><h3>Учётные данные портала</h3>";
  h += "<form method='POST' action='/creds'>";
  h += "Пароль Wi-Fi AP (8-63):<br><input name='ap' type='password' value='" + esc(apPass) + "'><br>";
  h += "Логин Basic Auth (1-32):<br><input name='bu' value='" + esc(basicUser) + "'><br>";
  h += "Пароль Basic Auth (8-63):<br><input name='bp' type='password' value='" + esc(basicPass) + "'><br>";
  h += "<input type='submit' value='Сохранить учётные данные'></form>";
  h += "<p><i>После смены пароля Wi-Fi переподключитесь с новым паролем.</i></p>";
  h += "</body></html>";
  portalSrv.send(200, "text/html; charset=utf-8", h);
}
static void p_save() {
  if (!guard()) return;
  String s = portalSrv.arg("ssid"), p = portalSrv.arg("pass");
  int pt = portalSrv.arg("port").toInt();
  if (s.length() < 1 || s.length() > 32 ||
      (p.length() != 0 && (p.length() < 8 || p.length() > 63))) {
    portalSrv.send(400, "text/plain; charset=utf-8", "неверный SSID или пароль"); return;
  }
  if (pt == 80 || pt < 1 || pt > 65535) pt = 443;
  prefs.putString("ssid", s); prefs.putString("pass", p);
  prefs.putUShort("port", pt); prefs.putBool("retry", true);
  portalSrv.send(200, "text/plain; charset=utf-8", "сохранено, перезагрузка");
  delay(300); ESP.restart();
}
static void p_cert() {
  if (!guard()) return;
  String c = portalSrv.arg("c"), k = portalSrv.arg("k");
  if (c.length() < 100 || c.length() > 4000 ||
      k.length() < 100 || k.length() > 4000 ||
      !c.startsWith("-----BEGIN") || !k.startsWith("-----BEGIN")) {
    portalSrv.send(400, "text/plain; charset=utf-8", "неверный формат cert/key"); return;
  }
  int err = CERT_OK;
  if (!certSetFromPem(c, k, &err)) {
    if (err == CERT_NOMEM)
      portalSrv.send(503, "text/plain; charset=utf-8", "недостаточно ресурсов, повторите позже");
    else
      portalSrv.send(400, "text/plain; charset=utf-8", "cert/key отклонены");
    return;
  }
  portalSrv.send(200, "text/plain; charset=utf-8", "сертификат сохранён, перезагрузка");
  delay(300); ESP.restart();
}
static void p_creds() {
  if (!guard()) return;
  String ap = portalSrv.arg("ap"), bu = portalSrv.arg("bu"), bp = portalSrv.arg("bp");
  if (ap.length() < 8 || ap.length() > 63) {
    portalSrv.send(400, "text/plain; charset=utf-8", "пароль Wi-Fi: 8-63 символа"); return;
  }
  if (bu.length() < 1 || bu.length() > 32) {
    portalSrv.send(400, "text/plain; charset=utf-8", "логин: 1-32 символа"); return;
  }
  if (bp.length() < 8 || bp.length() > 63) {
    portalSrv.send(400, "text/plain; charset=utf-8", "пароль Basic Auth: 8-63 символа"); return;
  }
  apPass = ap; basicUser = bu; basicPass = bp;
  prefs.putString("ap_pass", apPass);
  prefs.putString("ba_usr",  basicUser);
  prefs.putString("ba_pwd",  basicPass);
  if (apReason == 2 || apReason == 3) apUntil = millis() + AP_WINDOW_MS;
  portalSrv.send(200, "text/plain; charset=utf-8",
    "учётные данные сохранены; пароль Wi-Fi изменён — переподключитесь");
  delay(500);
  int ch = (WiFi.status() == WL_CONNECTED) ? WiFi.channel() : 1;
  String name = "RozaESP_" + String((uint32_t)ESP.getEfuseMac(), HEX);
  WiFi.softAPdisconnect(true);
  delay(200);
  WiFi.softAP(name.c_str(), apPass.c_str(), ch);
  dns.stop();
  dns.start(53, "*", WiFi.softAPIP());
}
void portalInit() {
  if (registered) return;
  portalSrv.on("/",      HTTP_GET,  p_root);
  portalSrv.on("/save",  HTTP_POST, p_save);
  portalSrv.on("/cert",  HTTP_POST, p_cert);
  portalSrv.on("/creds", HTTP_POST, p_creds);
  registered = true;
}
void portalStart() { portalInit(); portalSrv.begin(); }
void portalStop()  { portalSrv.stop(); }
void portalLoop()  { if (apActive) { dns.processNextRequest(); portalSrv.handleClient(); } }
