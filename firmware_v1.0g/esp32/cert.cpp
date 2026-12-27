#include "config.h"
#include <mbedtls/pk.h>
#include <mbedtls/ecp.h>
#include <mbedtls/x509_crt.h>
#include <mbedtls/entropy.h>
#include <mbedtls/ctr_drbg.h>

static uint8_t* certBuf = nullptr; static size_t certLen = 0;
static uint8_t* keyBuf  = nullptr; static size_t keyLen  = 0;
static bool ready = false;
static const uint32_t PARSE_STACK_BYTES = 16384;
static const uint32_t CERT_STACK_BYTES  = 16384;

bool     certReady() { return ready; }
uint8_t* certData()  { return certBuf; }
size_t   certSize()  { return certLen; }
uint8_t* keyData()   { return keyBuf; }
size_t   keySize()   { return keyLen; }

static void freeBufs() {
  if (certBuf) { free(certBuf); certBuf = nullptr; }
  if (keyBuf)  { free(keyBuf);  keyBuf  = nullptr; }
  certLen = keyLen = 0;
}
static int parseBufs(const uint8_t* cb, size_t cl, const uint8_t* kb, size_t kl) {
  if (!cb || !kb || !cl || !kl) return CERT_BAD;
  mbedtls_x509_crt*         crt  = (mbedtls_x509_crt*)calloc(1, sizeof(mbedtls_x509_crt));
  mbedtls_pk_context*       pk   = (mbedtls_pk_context*)calloc(1, sizeof(mbedtls_pk_context));
  mbedtls_entropy_context*  ent  = (mbedtls_entropy_context*)calloc(1, sizeof(mbedtls_entropy_context));
  mbedtls_ctr_drbg_context* drbg = (mbedtls_ctr_drbg_context*)calloc(1, sizeof(mbedtls_ctr_drbg_context));
  if (!crt || !pk || !ent || !drbg) {
    free(drbg); free(ent); free(pk); free(crt);
    return CERT_NOMEM;
  }
  mbedtls_x509_crt_init(crt);   mbedtls_pk_init(pk);
  mbedtls_entropy_init(ent);    mbedtls_ctr_drbg_init(drbg);
  int res = CERT_BAD;
  do {
    if (mbedtls_ctr_drbg_seed(drbg, mbedtls_entropy_func, ent,
                              (const unsigned char*)"pair", 4)) { res = CERT_NOMEM; break; }
    if (mbedtls_x509_crt_parse(crt, cb, cl) != 0) { res = CERT_BAD; break; }
#if ESP_IDF_VERSION_MAJOR >= 5
    if (mbedtls_pk_parse_key(pk, kb, kl, nullptr, 0, nullptr, nullptr) != 0) { res = CERT_BAD; break; }
#else
    if (mbedtls_pk_parse_key(pk, kb, kl, nullptr, 0) != 0) { res = CERT_BAD; break; }
#endif
    if (mbedtls_pk_check_pair(&crt->pk, pk, mbedtls_ctr_drbg_random, drbg) != 0) { res = CERT_BAD; break; }
    res = CERT_OK;
  } while (0);
  mbedtls_ctr_drbg_free(drbg); mbedtls_entropy_free(ent);
  mbedtls_x509_crt_free(crt);  mbedtls_pk_free(pk);
  free(drbg); free(ent); free(pk); free(crt);
  return res;
}
struct ParseJob {
  const uint8_t* cb; size_t cl;
  const uint8_t* kb; size_t kl;
  volatile int result;
  SemaphoreHandle_t sem;
};
static void parseTask(void* p) {
  ParseJob* j = (ParseJob*)p;
  j->result = parseBufs(j->cb, j->cl, j->kb, j->kl);
  xSemaphoreGive(j->sem);
  vTaskDelete(nullptr);
}
static int parseBufsSafe(const uint8_t* cb, size_t cl, const uint8_t* kb, size_t kl) {
  ParseJob j;
  j.cb = cb; j.cl = cl; j.kb = kb; j.kl = kl; j.result = CERT_NOMEM;
  j.sem = xSemaphoreCreateBinary();
  if (!j.sem) return CERT_NOMEM;
  if (xTaskCreatePinnedToCore(parseTask, "certparse", PARSE_STACK_BYTES,
                              &j, 1, nullptr, 0) != pdPASS) {
    vSemaphoreDelete(j.sem);
    return CERT_NOMEM;
  }
  xSemaphoreTake(j.sem, portMAX_DELAY);
  int r = j.result;
  vSemaphoreDelete(j.sem);
  return r;
}
bool certSetFromPem(const String& c, const String& k, int* err) {
  if (err) *err = CERT_OK;
  size_t cl = c.length() + 1, kl = k.length() + 1;
  uint8_t* cb = (uint8_t*)malloc(cl);
  uint8_t* kb = (uint8_t*)malloc(kl);
  if (!cb || !kb) {
    free(cb); free(kb);
    if (err) *err = CERT_NOMEM;
    return false;
  }
  memcpy(cb, c.c_str(), cl);
  memcpy(kb, k.c_str(), kl);
  int r = parseBufsSafe(cb, cl, kb, kl);
  if (r != CERT_OK) {
    free(cb); free(kb);
    if (err) *err = r;
    return false;
  }
  prefs.putBytes("cert", cb, cl);
  prefs.putBytes("pkey", kb, kl);
  freeBufs();
  certBuf = cb; certLen = cl;
  keyBuf  = kb; keyLen  = kl;
  ready = true; certFault = false;
  return true;
}
#if defined(MBEDTLS_X509_CRT_WRITE_C) && defined(MBEDTLS_PK_WRITE_C) && defined(MBEDTLS_ECP_C)
static bool generate() {
  bool ok = false;
  uint8_t* cb = (uint8_t*)malloc(1536);
  uint8_t* kb = (uint8_t*)malloc(512);
  mbedtls_pk_context key; mbedtls_pk_init(&key);
  mbedtls_x509write_cert crt; mbedtls_x509write_crt_init(&crt);
  mbedtls_entropy_context ent; mbedtls_entropy_init(&ent);
  mbedtls_ctr_drbg_context drbg; mbedtls_ctr_drbg_init(&drbg);
  mbedtls_mpi ser; mbedtls_mpi_init(&ser);
  do {
    if (!cb || !kb) break;
    if (mbedtls_ctr_drbg_seed(&drbg, mbedtls_entropy_func, &ent,
                              (const unsigned char*)"roza", 4)) break;
    if (mbedtls_pk_setup(&key, mbedtls_pk_info_from_type(MBEDTLS_PK_ECKEY))) break;
    if (mbedtls_ecp_gen_key(MBEDTLS_ECP_DP_SECP256R1, mbedtls_pk_ec(key),
                            mbedtls_ctr_drbg_random, &drbg)) break;
    mbedtls_x509write_crt_set_md_alg(&crt, MBEDTLS_MD_SHA256);
    mbedtls_x509write_crt_set_subject_key(&crt, &key);
    mbedtls_x509write_crt_set_issuer_key(&crt, &key);
    if (mbedtls_x509write_crt_set_subject_name(&crt, "CN=roza-esp32")) break;
    if (mbedtls_x509write_crt_set_issuer_name(&crt, "CN=roza-esp32")) break;
    mbedtls_mpi_lset(&ser, 1);
    mbedtls_x509write_crt_set_serial(&crt, &ser);
    mbedtls_x509write_crt_set_version(&crt, MBEDTLS_X509_CRT_VERSION_3);
    mbedtls_x509write_crt_set_validity(&crt, CERT_NOT_BEFORE, CERT_NOT_AFTER);
    int cl = mbedtls_x509write_crt_der(&crt, cb, 1536, mbedtls_ctr_drbg_random, &drbg);
    if (cl <= 0) break;
    int kl = mbedtls_pk_write_key_der(&key, kb, 512);
    if (kl <= 0) break;
    freeBufs();
    certBuf = (uint8_t*)malloc(cl); keyBuf = (uint8_t*)malloc(kl);
    if (!certBuf || !keyBuf) break;
    memcpy(certBuf, cb + 1536 - cl, cl); certLen = cl;
    memcpy(keyBuf,  kb + 512  - kl, kl); keyLen  = kl;
    ok = true;
  } while (0);
  mbedtls_mpi_free(&ser); mbedtls_x509write_crt_free(&crt); mbedtls_pk_free(&key);
  mbedtls_ctr_drbg_free(&drbg); mbedtls_entropy_free(&ent);
  free(cb); free(kb);
  return ok;
}
#else
static bool generate() { return false; }
#endif
static void certTask(void*) {
  provisioning = true;
  uint32_t t0 = millis();
  bool g = generate();
  int r = CERT_NOMEM;
  if (g && (millis() - t0) <= CERT_BUDGET_MS)
    r = parseBufs(certBuf, certLen, keyBuf, keyLen);
  if (r == CERT_OK) {
    prefs.putBytes("cert", certBuf, certLen);
    prefs.putBytes("pkey", keyBuf, keyLen);
    ready = true; certFault = false;
  } else {
    certFault = true; ready = false;
  }
  provisioning = false;
  if (ready) restStart();
  else       apRequest(3);
  vTaskDelete(nullptr);
}
void certInit() {
  certLen = prefs.getBytesLength("cert");
  keyLen  = prefs.getBytesLength("pkey");
  if (certLen && keyLen) {
    certBuf = (uint8_t*)malloc(certLen);
    keyBuf  = (uint8_t*)malloc(keyLen);
    if (!certBuf || !keyBuf) {
      freeBufs(); certFault = true; ready = false; apRequest(3);
      return;
    }
    prefs.getBytes("cert", certBuf, certLen);
    prefs.getBytes("pkey", keyBuf, keyLen);
    int r = parseBufsSafe(certBuf, certLen, keyBuf, keyLen);
    if (r == CERT_OK) { ready = true; certFault = false; return; }
    if (r == CERT_NOMEM) {
      certFault = true; ready = false; apRequest(3);
      return;
    }
    freeBufs();
    prefs.remove("cert"); prefs.remove("pkey");
  }
  xTaskCreatePinnedToCore(certTask, "cert", CERT_STACK_BYTES, nullptr, 1, nullptr, 0);
}
