#include "driver/ledc.h"
#include "esp_camera.h"
#include "esp_http_server.h"
#include "esp_system.h"
#include "soc/rtc_cntl_reg.h"
#include "soc/soc.h"
#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>

// ================= KONFIGURASI WIFI =================
const char *ssid = "MOCCA";
const char *password = "qwerty123";

// ================= KONFIGURASI CLOUD VPS (CARA B2 - OPSIONAL) =================
// Isi URL Cloud Server Anda (mis. "https://iot.domain-anda.com" atau "http://<IP_VPS>:8000")
// dan kunci rahasia CLOUD_DEVICE_KEY yang sama dengan file .env di VPS.
// Biarkan kosong "" jika memakai mode lokal atau Cloudflare Tunnel (Cara B1).
const char *cloudServerUrl = "https://bulletin-complete-rolled-tom.trycloudflare.com";
const char *cloudDeviceKey = "esp32rahasia2026";
const unsigned long CLOUD_HEARTBEAT_INTERVAL_MS = 1000;
const unsigned long CLOUD_HTTP_TIMEOUT_MS = 4000;
const unsigned long CLOUD_CAPTURE_WARMUP_MS = 750;
volatile unsigned long cloudFrameIntervalMs = 900;

// ================= KONFIGURASI PIN (TETAP) =================
#define PIR_PIN 13
#define BUZZER_PIN 14
#define FLASH_LED_PIN 4 // LED Flash bawaan ESP32-CAM

// Pin Kamera AI-Thinker ESP32-CAM (Jangan diubah)
#define PWDN_GPIO_NUM 32
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 0
#define SIOD_GPIO_NUM 26
#define SIOC_GPIO_NUM 27
#define Y9_GPIO_NUM 35
#define Y8_GPIO_NUM 34
#define Y7_GPIO_NUM 39
#define Y6_GPIO_NUM 36
#define Y5_GPIO_NUM 21
#define Y4_GPIO_NUM 19
#define Y3_GPIO_NUM 18
#define Y2_GPIO_NUM 5
#define VSYNC_GPIO_NUM 25
#define HREF_GPIO_NUM 23
#define PCLK_GPIO_NUM 22

// PWM LED Flash agar tidak terjadi lonjakan arus / restart saat menyala
#define FLASH_LEDC_MODE LEDC_LOW_SPEED_MODE
#define FLASH_LEDC_TIMER LEDC_TIMER_1
#define FLASH_LEDC_CHANNEL LEDC_CHANNEL_2
#define FLASH_PWM_FREQ_HZ 10000
#define FLASH_PWM_MAX 160  // ~63% dari 255: terang tanpa drop tegangan berlebih
#define FLASH_RAMP_STEP 32 // Soft-start bertahap (~75 ms)
#define FLASH_RAMP_INTERVAL_MS 15

SemaphoreHandle_t cameraMutex = NULL;
httpd_handle_t apiServer = NULL;
httpd_handle_t streamServer = NULL;

// Tahan status PIR 4 detik setelah HIGH agar pasti terbaca oleh Python
const unsigned long PIR_HOLD_MS = 4000;
const unsigned long WIFI_RETRY_MS = 5000;

// Batas keamanan flash otomatis (dikendalikan siklus PIR -> 0.7s -> YOLO maks
// 3s -> mati dari Python)
const unsigned long FLASH_AUTO_SAFETY_MS = 10000;

enum FlashMode { FLASH_AUTO = 0, FLASH_MANUAL_ON = 1, FLASH_MANUAL_OFF = 2 };

portMUX_TYPE flashMux = portMUX_INITIALIZER_UNLOCKED;
volatile FlashMode flashMode = FLASH_AUTO;
volatile bool flashState = false;
volatile bool flashAutoActive = false;
volatile unsigned long flashAutoOffMs = 0;
volatile int flashCurrentDuty = 0;
volatile unsigned long flashLastRampMs = 0;
volatile unsigned long flashTurnedOnMs = 0;
volatile bool flashPulseActive = false;
volatile unsigned long flashPulseOffMs = 0;
char flashReason[64] = "IDLE";

volatile unsigned long lastPirHighMs = 0;

// State machine pola buzzer non-blocking (dikendalikan lewat endpoint /buzzer)
portMUX_TYPE buzzerMux = portMUX_INITIALIZER_UNLOCKED;
volatile bool buzzerPatternActive = false;
volatile int buzzerRemainingBeeps = 0;
volatile bool buzzerPinOn = false;
volatile unsigned long buzzerOnMs = 100;
volatile unsigned long buzzerOffMs = 100;
volatile unsigned long buzzerStepMs = 0;

unsigned long lastWifiRetryMs = 0;
int lastPirLogged = -1;

void initCamera() {
  camera_config_t config = {};
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;
  config.pin_d0 = Y2_GPIO_NUM;
  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;
  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;
  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;
  config.pin_d7 = Y9_GPIO_NUM;
  config.pin_xclk = XCLK_GPIO_NUM;
  config.pin_pclk = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;

  if (psramFound()) {
    // Mode Cloud B2 memakai HVGA (480x320) kualitas 16 (~10-14 KB) agar upload lebih cepat & spontan;
    // Mode Lokal tetap memakai VGA (640x480) kualitas 12.
    if (cloudServerUrl[0] != '\0') {
      config.frame_size = FRAMESIZE_HVGA;
      config.jpeg_quality = 16;
    } else {
      config.frame_size = FRAMESIZE_VGA; // 640x480: ideal untuk YOLO lokal
      config.jpeg_quality = 12;
    }
    config.fb_count = 2;
    config.fb_location = CAMERA_FB_IN_PSRAM;
    config.grab_mode = CAMERA_GRAB_LATEST;
  } else {
    config.frame_size = FRAMESIZE_QVGA;
    config.jpeg_quality = 14;
    config.fb_count = 1;
    config.fb_location = CAMERA_FB_IN_DRAM;
  }

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("Inisialisasi kamera gagal! Error: 0x%x\n", err);
    delay(2000);
    ESP.restart();
  }

  // Ubah ke 1 jika gambar terbalik saat dipasang
  sensor_t *s = esp_camera_sensor_get();
  if (s) {
    s->set_vflip(s, 0);
    s->set_hmirror(s, 0);
  }
}

const char *flashModeName(FlashMode mode) {
  switch (mode) {
  case FLASH_MANUAL_ON:
    return "on";
  case FLASH_MANUAL_OFF:
    return "off";
  default:
    return "auto";
  }
}

void initFlashPwm() {
  ledc_timer_config_t timer_conf = {};
  timer_conf.speed_mode = FLASH_LEDC_MODE;
  timer_conf.duty_resolution = LEDC_TIMER_8_BIT;
  timer_conf.timer_num = FLASH_LEDC_TIMER;
  timer_conf.freq_hz = FLASH_PWM_FREQ_HZ;
  timer_conf.clk_cfg = LEDC_AUTO_CLK;
  ledc_timer_config(&timer_conf);

  ledc_channel_config_t ch_conf = {};
  ch_conf.gpio_num = FLASH_LED_PIN;
  ch_conf.speed_mode = FLASH_LEDC_MODE;
  ch_conf.channel = FLASH_LEDC_CHANNEL;
  ch_conf.intr_type = LEDC_INTR_DISABLE;
  ch_conf.timer_sel = FLASH_LEDC_TIMER;
  ch_conf.duty = 0;
  ch_conf.hpoint = 0;
  ledc_channel_config(&ch_conf);
}

void applyFlashDuty(int duty) {
  ledc_set_duty(FLASH_LEDC_MODE, FLASH_LEDC_CHANNEL, (uint32_t)duty);
  ledc_update_duty(FLASH_LEDC_MODE, FLASH_LEDC_CHANNEL);
}

void setFlashReason(const char *reason) {
  strncpy(flashReason, reason, sizeof(flashReason) - 1);
  flashReason[sizeof(flashReason) - 1] = '\0';
}

void updateFlashControl(unsigned long now) {
  int dutyToApply = -1;
  bool safetyOffLog = false;

  portENTER_CRITICAL(&flashMux);
  bool desiredOn = false;

  if (flashPulseActive) {
    if ((long)(now - flashPulseOffMs) >= 0) {
      flashPulseActive = false;
    } else {
      desiredOn = true;
      setFlashReason("PULSE_FOTO");
    }
  }

  if (!flashPulseActive) {
    if (flashMode == FLASH_MANUAL_ON) {
      flashAutoActive = false;
      desiredOn = true;
      setFlashReason("MANUAL_ON");
    } else if (flashMode == FLASH_MANUAL_OFF) {
      flashAutoActive = false;
      desiredOn = false;
      setFlashReason("MANUAL_OFF");
    } else {
      if (flashAutoActive) {
        if ((long)(now - flashAutoOffMs) >= 0) {
          flashAutoActive = false;
          desiredOn = false;
          setFlashReason("SAFETY_TIMEOUT");
          safetyOffLog = true;
        } else {
          desiredOn = true;
          setFlashReason("AUTO_PIR_YOLO");
        }
      } else {
        desiredOn = false;
        if (strcmp(flashReason, "SAFETY_TIMEOUT") != 0 &&
            strcmp(flashReason, "AUTO_SELESAI") != 0) {
          setFlashReason("IDLE");
        }
      }
    }
  }

  if (desiredOn) {
    if (!flashState) {
      flashState = true;
      flashTurnedOnMs = now;
      flashLastRampMs = now;
      if (flashCurrentDuty < FLASH_RAMP_STEP) {
        flashCurrentDuty = FLASH_RAMP_STEP;
        dutyToApply = flashCurrentDuty;
      }
    } else if (flashCurrentDuty < FLASH_PWM_MAX &&
               (now - flashLastRampMs >= FLASH_RAMP_INTERVAL_MS)) {
      flashLastRampMs = now;
      flashCurrentDuty =
          min((int)FLASH_PWM_MAX, (int)flashCurrentDuty + FLASH_RAMP_STEP);
      dutyToApply = flashCurrentDuty;
    }
  } else {
    if (flashState || flashCurrentDuty != 0) {
      flashState = false;
      flashCurrentDuty = 0;
      dutyToApply = 0;
    }
  }
  portEXIT_CRITICAL(&flashMux);

  if (dutyToApply >= 0) {
    applyFlashDuty(dutyToApply);
  }

  if (safetyOffLog) {
    Serial.println("[FLASH] Safety timeout 10s -> Flash Auto OFF");
  }
}

// ================= HELPER BERSAMA (LOKAL & CLOUD B2) =================
String buildStatusJson() {
  unsigned long now = millis();
  bool pirRaw = (digitalRead(PIR_PIN) == HIGH);
  bool pirHold =
      pirRaw || (lastPirHighMs > 0 && (now - lastPirHighMs < PIR_HOLD_MS));

  char reasonCopy[64];
  portENTER_CRITICAL(&flashMux);
  bool isFlashOn = flashState;
  FlashMode curMode = flashMode;
  unsigned long flashOnMs = isFlashOn ? (now - flashTurnedOnMs) : 0;
  bool isPulse = flashPulseActive;
  strncpy(reasonCopy, flashReason, sizeof(reasonCopy) - 1);
  reasonCopy[sizeof(reasonCopy) - 1] = '\0';
  portEXIT_CRITICAL(&flashMux);

  String json = "{";
  json += "\"pir_raw\":" + String(pirRaw ? "true" : "false") + ",";
  json += "\"pir\":" + String(pirHold ? "true" : "false") + ",";
  json += "\"flash\":" + String(isFlashOn ? "true" : "false") + ",";
  json += "\"flash_mode\":\"" + String(flashModeName(curMode)) + "\",";
  json += "\"flash_reason\":\"" + String(reasonCopy) + "\",";
  json += "\"flash_on_ms\":" + String(flashOnMs) + ",";
  json += "\"flash_pulse\":" + String(isPulse ? "true" : "false") + ",";
  json += "\"uptime_ms\":" + String(now) + ",";
  json += "\"rssi\":" + String(WiFi.RSSI());
  json += "}";
  return json;
}

void triggerBuzzerPattern(int count, int onMs, int offMs) {
  count = constrain(count, 1, 10);
  onMs = constrain(onMs, 50, 3000);
  offMs = constrain(offMs, 50, 3000);

  portENTER_CRITICAL(&buzzerMux);
  buzzerOnMs = (unsigned long)onMs;
  buzzerOffMs = (unsigned long)offMs;
  buzzerRemainingBeeps = count;
  buzzerPinOn = true;
  buzzerStepMs = millis();
  buzzerPatternActive = true;
  digitalWrite(BUZZER_PIN, HIGH);
  portEXIT_CRITICAL(&buzzerMux);
}

void applyFlashStateCommand(const char *val, unsigned long msVal, bool hasMs) {
  unsigned long now = millis();
  if (strcmp(val, "on") == 0 || strcmp(val, "1") == 0) {
    portENTER_CRITICAL(&flashMux);
    flashMode = FLASH_MANUAL_ON;
    flashAutoActive = false;
    flashPulseActive = false;
    portEXIT_CRITICAL(&flashMux);
  } else if (strcmp(val, "off") == 0 || strcmp(val, "0") == 0) {
    portENTER_CRITICAL(&flashMux);
    flashMode = FLASH_MANUAL_OFF;
    flashAutoActive = false;
    flashPulseActive = false;
    portEXIT_CRITICAL(&flashMux);
  } else if (strcmp(val, "auto") == 0) {
    portENTER_CRITICAL(&flashMux);
    flashMode = FLASH_AUTO;
    flashAutoActive = false;
    flashPulseActive = false;
    setFlashReason("AUTO_SIAP");
    portEXIT_CRITICAL(&flashMux);
  } else if (strcmp(val, "auto_on") == 0) {
    unsigned long autoMs =
        hasMs ? (unsigned long)constrain((long)msVal, 1000L, 15000L)
              : FLASH_AUTO_SAFETY_MS;
    portENTER_CRITICAL(&flashMux);
    if (flashMode == FLASH_AUTO) {
      flashAutoActive = true;
      flashAutoOffMs = now + autoMs;
      setFlashReason("AUTO_PIR_YOLO");
    }
    portEXIT_CRITICAL(&flashMux);
  } else if (strcmp(val, "auto_off") == 0) {
    portENTER_CRITICAL(&flashMux);
    if (flashMode == FLASH_AUTO) {
      flashAutoActive = false;
      setFlashReason("AUTO_SELESAI");
    }
    portEXIT_CRITICAL(&flashMux);
  } else if (strcmp(val, "pulse") == 0) {
    unsigned long pulseMs =
        hasMs ? (unsigned long)constrain((long)msVal, 300L, 5000L) : 1600;
    portENTER_CRITICAL(&flashMux);
    flashPulseActive = true;
    flashPulseOffMs = now + pulseMs;
    portEXIT_CRITICAL(&flashMux);
  } else if (strcmp(val, "pulse_end") == 0) {
    portENTER_CRITICAL(&flashMux);
    flashPulseActive = false;
    setFlashReason("PULSE_FOTO_SELESAI");
    portEXIT_CRITICAL(&flashMux);
  }

  updateFlashControl(now);
}

// ================= HANDLER API (PORT 80) =================
static esp_err_t status_handler(httpd_req_t *req) {
  String json = buildStatusJson();

  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Connection", "close");
  return httpd_resp_send(req, json.c_str(), json.length());
}

static esp_err_t buzzer_handler(httpd_req_t *req) {
  int count = 1;
  int onMs = 100;
  int offMs = 100;
  char query[64], val[16];
  if (httpd_req_get_url_query_str(req, query, sizeof(query)) == ESP_OK) {
    bool hasN = (httpd_query_key_value(query, "n", val, sizeof(val)) == ESP_OK);
    if (hasN) {
      count = constrain(atoi(val), 1, 10);
    }
    if (httpd_query_key_value(query, "on_ms", val, sizeof(val)) == ESP_OK) {
      onMs = constrain(atoi(val), 50, 3000);
    } else if (!hasN &&
               httpd_query_key_value(query, "ms", val, sizeof(val)) == ESP_OK) {
      onMs = constrain(atoi(val), 50, 3000);
    }
    if (httpd_query_key_value(query, "off_ms", val, sizeof(val)) == ESP_OK) {
      offMs = constrain(atoi(val), 50, 3000);
    }
  }

  triggerBuzzerPattern(count, onMs, offMs);

  String resp = "{\"ok\":true,\"n\":" + String(count) +
                ",\"on_ms\":" + String(onMs) + ",\"off_ms\":" + String(offMs) +
                "}";
  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Connection", "close");
  return httpd_resp_send(req, resp.c_str(), resp.length());
}

static esp_err_t flash_handler(httpd_req_t *req) {
  char query[64], val[16], msVal[16];

  if (httpd_req_get_url_query_str(req, query, sizeof(query)) == ESP_OK) {
    if (httpd_query_key_value(query, "state", val, sizeof(val)) == ESP_OK) {
      bool hasMs =
          (httpd_query_key_value(query, "ms", msVal, sizeof(msVal)) == ESP_OK);
      unsigned long parsedMs = hasMs ? (unsigned long)atol(msVal) : 0;
      applyFlashStateCommand(val, parsedMs, hasMs);
    }
  }

  portENTER_CRITICAL(&flashMux);
  bool isFlashOn = flashState;
  FlashMode curMode = flashMode;
  bool isPulse = flashPulseActive;
  portEXIT_CRITICAL(&flashMux);

  String resp = "{\"flash\":" + String(isFlashOn ? "true" : "false") +
                ",\"mode\":\"" + String(flashModeName(curMode)) +
                "\",\"pulse\":" + String(isPulse ? "true" : "false") + "}";
  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Connection", "close");
  return httpd_resp_send(req, resp.c_str(), resp.length());
}

// Endpoint cadangan snapshot di Port 80 jika Port 81 diblokir WiFi kampus
static esp_err_t capture_handler(httpd_req_t *req) {
  if (xSemaphoreTake(cameraMutex, pdMS_TO_TICKS(1500)) == pdTRUE) {
    camera_fb_t *fb = esp_camera_fb_get();
    if (!fb) {
      xSemaphoreGive(cameraMutex);
      httpd_resp_send_500(req);
      return ESP_FAIL;
    }
    httpd_resp_set_type(req, "image/jpeg");
    httpd_resp_set_hdr(req, "Connection", "close");
    esp_err_t res = httpd_resp_send(req, (const char *)fb->buf, fb->len);
    esp_camera_fb_return(fb);
    xSemaphoreGive(cameraMutex);
    return res;
  }
  httpd_resp_send_500(req);
  return ESP_FAIL;
}

// ================= HANDLER STREAM MJPEG (PORT 81) =================
#define PART_BOUNDARY "123456789000000000000987654321"
static const char *_STREAM_CONTENT_TYPE =
    "multipart/x-mixed-replace;boundary=" PART_BOUNDARY;
static const char *_STREAM_BOUNDARY = "\r\n--" PART_BOUNDARY "\r\n";
static const char *_STREAM_PART =
    "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";

static esp_err_t stream_handler(httpd_req_t *req) {
  camera_fb_t *fb = NULL;
  esp_err_t res = httpd_resp_set_type(req, _STREAM_CONTENT_TYPE);
  if (res != ESP_OK)
    return res;

  char part_buf[64];
  while (true) {
    if (xSemaphoreTake(cameraMutex, pdMS_TO_TICKS(1000)) == pdTRUE) {
      fb = esp_camera_fb_get();
      if (!fb) {
        xSemaphoreGive(cameraMutex);
        res = ESP_FAIL;
      } else {
        size_t hlen =
            snprintf(part_buf, sizeof(part_buf), _STREAM_PART, fb->len);
        res = httpd_resp_send_chunk(req, _STREAM_BOUNDARY,
                                    strlen(_STREAM_BOUNDARY));
        if (res == ESP_OK)
          res = httpd_resp_send_chunk(req, part_buf, hlen);
        if (res == ESP_OK)
          res = httpd_resp_send_chunk(req, (const char *)fb->buf, fb->len);
        esp_camera_fb_return(fb);
        xSemaphoreGive(cameraMutex);
      }
    } else {
      vTaskDelay(pdMS_TO_TICKS(50));
      continue;
    }
    if (res != ESP_OK)
      break;
    vTaskDelay(pdMS_TO_TICKS(40));
  }
  return res;
}

void startServers() {
  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = 80;
  cfg.ctrl_port = 32768;
  cfg.lru_purge_enable = true;

  httpd_uri_t uStatus = {.uri = "/status",
                         .method = HTTP_GET,
                         .handler = status_handler,
                         .user_ctx = NULL};
  httpd_uri_t uBuzzer = {.uri = "/buzzer",
                         .method = HTTP_GET,
                         .handler = buzzer_handler,
                         .user_ctx = NULL};
  httpd_uri_t uFlash = {.uri = "/flash",
                        .method = HTTP_GET,
                        .handler = flash_handler,
                        .user_ctx = NULL};
  httpd_uri_t uCapture = {.uri = "/capture",
                          .method = HTTP_GET,
                          .handler = capture_handler,
                          .user_ctx = NULL};

  if (httpd_start(&apiServer, &cfg) == ESP_OK) {
    httpd_register_uri_handler(apiServer, &uStatus);
    httpd_register_uri_handler(apiServer, &uBuzzer);
    httpd_register_uri_handler(apiServer, &uFlash);
    httpd_register_uri_handler(apiServer, &uCapture);
  }

  httpd_config_t scfg = HTTPD_DEFAULT_CONFIG();
  scfg.server_port = 81;
  scfg.ctrl_port = 32769;
  scfg.lru_purge_enable = true;

  httpd_uri_t uStream = {.uri = "/stream",
                         .method = HTTP_GET,
                         .handler = stream_handler,
                         .user_ctx = NULL};
  if (httpd_start(&streamServer, &scfg) == ESP_OK) {
    httpd_register_uri_handler(streamServer, &uStream);
  }
}

// ================= MODE CLOUD VPS PUSH/PULL (CARA B2) =================
bool beginCloudHttp(HTTPClient &http, WiFiClient &plainClient,
                    WiFiClientSecure &tlsClient, const String &url) {
  http.setReuse(true);
  http.setTimeout(CLOUD_HTTP_TIMEOUT_MS);
  if (url.startsWith("https://")) {
    tlsClient.setInsecure();
    return http.begin(tlsClient, url);
  }
  return http.begin(plainClient, url);
}

bool uploadFrameToCloud(HTTPClient &http, WiFiClient &plainClient,
                        WiFiClientSecure &tlsClient, const String &frameUrl,
                        const char *reqId, bool flashUsed) {
  if (WiFi.status() != WL_CONNECTED || cloudServerUrl[0] == '\0') {
    return false;
  }

  uint8_t *bufCopy = NULL;
  size_t bufLen = 0;

  if (xSemaphoreTake(cameraMutex, pdMS_TO_TICKS(1500)) == pdTRUE) {
    camera_fb_t *fb = esp_camera_fb_get();
    if (fb && fb->len > 0) {
      bufLen = fb->len;
      bufCopy = (uint8_t *)(psramFound() ? ps_malloc(bufLen) : malloc(bufLen));
      if (bufCopy) {
        memcpy(bufCopy, fb->buf, bufLen);
      }
      esp_camera_fb_return(fb);
    } else if (fb) {
      esp_camera_fb_return(fb);
    }
    xSemaphoreGive(cameraMutex);
  }

  if (!bufCopy || bufLen == 0) {
    if (bufCopy)
      free(bufCopy);
    return false;
  }

  bool ok = false;
  if (beginCloudHttp(http, plainClient, tlsClient, frameUrl)) {
    http.addHeader("Content-Type", "image/jpeg");
    http.addHeader("X-Device-Key", cloudDeviceKey);
    http.addHeader("Connection", "keep-alive");
    if (reqId && reqId[0] != '\0') {
      http.addHeader("X-Capture-Req-Id", reqId);
    }
    http.addHeader("X-Flash-Used", flashUsed ? "1" : "0");
    int code = http.POST(bufCopy, bufLen);
    ok = (code >= 200 && code < 300);
    if (!ok) {
      Serial.printf("[CLOUD] Gagal upload frame (HTTP %d)\n", code);
      http.end();
      tlsClient.stop();
      plainClient.stop();
    } else {
      http.getString(); // Kuras body respon agar socket keep-alive siap dipakai ulang
    }
  }

  free(bufCopy);
  return ok;
}

void handleCloudCaptureCommand(HTTPClient &http, WiFiClient &plainClient,
                               WiFiClientSecure &tlsClient,
                               const String &frameUrl, bool withFlash,
                               const String &reqId) {
  portENTER_CRITICAL(&flashMux);
  bool alreadyOn = flashState;
  portEXIT_CRITICAL(&flashMux);

  bool needPulse = withFlash && !alreadyOn;
  if (needPulse) {
    applyFlashStateCommand("pulse", 2400, true);
    vTaskDelay(pdMS_TO_TICKS(CLOUD_CAPTURE_WARMUP_MS));
  }

  // Buang 1 frame lama di buffer kamera agar eksposur setelah flash segar
  if (xSemaphoreTake(cameraMutex, pdMS_TO_TICKS(1000)) == pdTRUE) {
    camera_fb_t *stale = esp_camera_fb_get();
    if (stale) {
      esp_camera_fb_return(stale);
    }
    xSemaphoreGive(cameraMutex);
  }

  uploadFrameToCloud(http, plainClient, tlsClient, frameUrl, reqId.c_str(),
                     needPulse);

  if (needPulse) {
    applyFlashStateCommand("pulse_end", 0, false);
  }
}

void processCloudResponseLines(HTTPClient &http, WiFiClient &plainClient,
                               WiFiClientSecure &tlsClient,
                               const String &frameUrl, const String &body) {
  int startIdx = 0;
  int len = body.length();
  while (startIdx < len) {
    int nlIdx = body.indexOf('\n', startIdx);
    String line =
        (nlIdx == -1) ? body.substring(startIdx) : body.substring(startIdx, nlIdx);
    startIdx = (nlIdx == -1) ? len : (nlIdx + 1);
    line.trim();
    if (line.length() == 0)
      continue;

    if (line.startsWith("FRAME_INTERVAL_MS=")) {
      long iv = line.substring(18).toInt();
      cloudFrameIntervalMs = (unsigned long)constrain(iv, 50L, 10000L);
    } else if (line.startsWith("CMD buzzer ")) {
      int n = 3, onMs = 100, offMs = 100;
      if (sscanf(line.c_str(), "CMD buzzer %d %d %d", &n, &onMs, &offMs) >= 1) {
        Serial.printf("[CLOUD] CMD buzzer n=%d on=%d off=%d\n", n, onMs, offMs);
        triggerBuzzerPattern(n, onMs, offMs);
      }
    } else if (line.startsWith("CMD flash ")) {
      char stateBuf[16] = {0};
      long msVal = 0;
      int parsed =
          sscanf(line.c_str(), "CMD flash %15s %ld", stateBuf, &msVal);
      if (parsed >= 1) {
        Serial.printf("[CLOUD] CMD flash state=%s ms=%ld\n", stateBuf, msVal);
        applyFlashStateCommand(stateBuf, (unsigned long)max(0L, msVal),
                               parsed >= 2 && msVal > 0);
      }
    } else if (line.startsWith("CMD capture ")) {
      int wf = 1;
      char reqIdBuf[32] = "manual";
      sscanf(line.c_str(), "CMD capture %d %31s", &wf, reqIdBuf);
      Serial.printf("[CLOUD] CMD capture flash=%d req=%s\n", wf, reqIdBuf);
      handleCloudCaptureCommand(http, plainClient, tlsClient, frameUrl,
                                wf != 0, String(reqIdBuf));
    }
  }
}

void cloudSyncTask(void *pvParameters) {
  (void)pvParameters;
  unsigned long lastHeartbeatMs = 0;
  unsigned long lastFrameMs = 0;
  int lastSentPir = -1;

  String baseUrl = String(cloudServerUrl);
  while (baseUrl.endsWith("/")) {
    baseUrl.remove(baseUrl.length() - 1);
  }
  String heartbeatUrl = baseUrl + "/api/device/heartbeat?format=lines";
  String frameUrl = baseUrl + "/api/device/frame";

  // Gunakan satu koneksi persisten (Keep-Alive) agar tidak mengulang TLS handshake tiap frame
  HTTPClient http;
  WiFiClient plainClient;
  WiFiClientSecure tlsClient;

  Serial.println("[CLOUD] Mode Cloud VPS (Cara B2 Keep-Alive) aktif -> " +
                 baseUrl);

  while (true) {
    if (WiFi.status() != WL_CONNECTED) {
      http.end();
      tlsClient.stop();
      plainClient.stop();
      vTaskDelay(pdMS_TO_TICKS(500));
      continue;
    }

    unsigned long now = millis();
    int curPir = (digitalRead(PIR_PIN) == HIGH) ? 1 : 0;
    bool pirChanged = (lastSentPir != -1 && curPir != lastSentPir);

    if (pirChanged || (now - lastHeartbeatMs >= CLOUD_HEARTBEAT_INTERVAL_MS)) {
      lastHeartbeatMs = now;
      lastSentPir = curPir;

      if (beginCloudHttp(http, plainClient, tlsClient, heartbeatUrl)) {
        http.addHeader("Content-Type", "application/json");
        http.addHeader("X-Device-Key", cloudDeviceKey);
        http.addHeader("Connection", "keep-alive");
        String payload = buildStatusJson();
        int code = http.POST(payload);
        if (code == 200) {
          String respBody = http.getString();
          processCloudResponseLines(http, plainClient, tlsClient, frameUrl,
                                    respBody);
        } else {
          Serial.printf("[CLOUD] Gagal heartbeat (HTTP %d)\n", code);
          http.end();
          tlsClient.stop();
          plainClient.stop();
        }
      }
    }

    now = millis();
    if (now - lastFrameMs >= cloudFrameIntervalMs) {
      lastFrameMs = now;
      uploadFrameToCloud(http, plainClient, tlsClient, frameUrl, "", false);
    }

    vTaskDelay(pdMS_TO_TICKS(10));
  }
}

void setup() {
  WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, 0);
  Serial.begin(115200);
  delay(500);

  pinMode(PIR_PIN, INPUT_PULLDOWN);
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(FLASH_LED_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);
  digitalWrite(FLASH_LED_PIN, LOW);
  initFlashPwm();

  Serial.printf("[BOOT] Reset reason: %d\n", (int)esp_reset_reason());

  cameraMutex = xSemaphoreCreateMutex();

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.begin(ssid, password);
  Serial.print("Menghubungkan ke WiFi");
  unsigned long wifiStartMs = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - wifiStartMs < 15000)) {
    vTaskDelay(pdMS_TO_TICKS(500));
    Serial.print(".");
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.println("\n========================================");
    Serial.println("WiFi Terhubung!");
    Serial.println("IP ESP32-CAM : " + WiFi.localIP().toString());
    Serial.println("Stream URL   : http://" + WiFi.localIP().toString() +
                   ":81/stream");
    Serial.println("========================================");
  } else {
    Serial.println("\n[WiFi] Belum terhubung saat boot. Mode mandiri "
                   "PIR+Buzzer tetap aktif, WiFi akan dicoba ulang.");
  }

  Serial.println("Kalibrasi sensor PIR (15 detik)...");
  unsigned long calStartMs = millis();
  while (millis() - calStartMs < 15000) {
    vTaskDelay(pdMS_TO_TICKS(100));
  }

  initCamera();
  startServers();

  // Buzzer bunyi 2x pendek tanda sistem siap
  digitalWrite(BUZZER_PIN, HIGH);
  vTaskDelay(pdMS_TO_TICKS(100));
  digitalWrite(BUZZER_PIN, LOW);
  vTaskDelay(pdMS_TO_TICKS(100));
  digitalWrite(BUZZER_PIN, HIGH);
  vTaskDelay(pdMS_TO_TICKS(100));
  digitalWrite(BUZZER_PIN, LOW);

  bool initPir = (digitalRead(PIR_PIN) == HIGH);
  lastPirLogged = initPir ? 1 : 0;
  Serial.println(initPir ? "PIR: GERAK TERDETEKSI" : "PIR: TIDAK ADA GERAKAN");

  if (cloudServerUrl[0] != '\0') {
    xTaskCreatePinnedToCore(cloudSyncTask, "cloudSync", 10240, NULL, 1, NULL,
                            0);
    Serial.println("ESP32-CAM Siap terhubung langsung ke Cloud Server (Cara B2)!");
  } else {
    Serial.println("ESP32-CAM Siap dihubungkan ke Python YOLO!");
  }
}

void updatePirStatus(unsigned long now) {
  bool pirRaw = (digitalRead(PIR_PIN) == HIGH);
  if (pirRaw) {
    lastPirHighMs = now;
  }

  // Tampilkan status PIR di Serial Monitor hanya saat berubah
  int pirInt = pirRaw ? 1 : 0;
  if (pirInt != lastPirLogged) {
    lastPirLogged = pirInt;
    Serial.println(pirRaw ? "PIR: GERAK TERDETEKSI" : "PIR: TIDAK ADA GERAKAN");
  }
}

void updateBuzzer(unsigned long now) {
  // Pola bunyi buzzer dikendalikan oleh Python lewat /buzzer (memakai millis,
  // tanpa delay)
  portENTER_CRITICAL(&buzzerMux);
  if (buzzerPatternActive) {
    unsigned long elapsed = now - buzzerStepMs;
    if (buzzerPinOn) {
      if (elapsed >= buzzerOnMs) {
        digitalWrite(BUZZER_PIN, LOW);
        buzzerPinOn = false;
        buzzerRemainingBeeps--;
        if (buzzerRemainingBeeps <= 0) {
          buzzerPatternActive = false;
        } else {
          buzzerStepMs = now;
        }
      }
    } else {
      if (elapsed >= buzzerOffMs) {
        digitalWrite(BUZZER_PIN, HIGH);
        buzzerPinOn = true;
        buzzerStepMs = now;
      }
    }
  }
  portEXIT_CRITICAL(&buzzerMux);
}

void loop() {
  unsigned long now = millis();

  if (WiFi.status() != WL_CONNECTED) {
    if (now - lastWifiRetryMs >= WIFI_RETRY_MS) {
      lastWifiRetryMs = now;
      WiFi.reconnect();
    }
  }

  updatePirStatus(now);
  updateFlashControl(now);
  updateBuzzer(now);
  vTaskDelay(pdMS_TO_TICKS(5));
}