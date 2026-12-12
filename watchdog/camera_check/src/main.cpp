#include <Arduino.h>
#include "esp_camera.h"

// XIAO ESP32-S3 Sense camera connector (Seeed pin map).
#define CAM_PIN_PWDN -1
#define CAM_PIN_RESET -1
#define CAM_PIN_XCLK 10
#define CAM_PIN_SIOD 40
#define CAM_PIN_SIOC 39
#define CAM_PIN_D7 48
#define CAM_PIN_D6 11
#define CAM_PIN_D5 12
#define CAM_PIN_D4 14
#define CAM_PIN_D3 16
#define CAM_PIN_D2 18
#define CAM_PIN_D1 17
#define CAM_PIN_D0 15
#define CAM_PIN_VSYNC 38
#define CAM_PIN_HREF 47
#define CAM_PIN_PCLK 13

namespace {
constexpr int RELAY_PIN = 4;
constexpr size_t MAX_JPEG = 200000;
bool camera_ok = false;
esp_err_t camera_error = ESP_FAIL;

void info() {
  sensor_t *s = camera_ok ? esp_camera_sensor_get() : nullptr;
  uint16_t pid = s ? s->id.PID : 0;
  Serial.printf("CAM1 INFO %s PID=0x%04X PSRAM=%s ERR=%d\n",
    camera_ok ? "OK" : "ERROR", pid, psramFound() ? "true" : "false", (int)camera_error);
}

void capture() {
  if (!camera_ok) { Serial.println("CAM1 ERROR CAMERA_INIT"); return; }
  camera_fb_t *fb = esp_camera_fb_get();
  if (!fb || !fb->buf || fb->len < 4 || fb->len > MAX_JPEG) {
    if (fb) esp_camera_fb_return(fb);
    Serial.println("CAM1 ERROR CAPTURE");
    return;
  }
  // Header is ASCII and the following exactly len bytes are the JPEG payload.
  const size_t frame_len = fb->len;
  Serial.printf("CAM1 JPEG %u\n", (unsigned)frame_len);
  size_t sent = 0;
  const uint32_t deadline = millis() + 5000;
  while (sent < frame_len && (int32_t)(deadline - millis()) > 0) {
    size_t available = Serial.availableForWrite();
    if (!available) { yield(); continue; }
    size_t n = Serial.write(fb->buf + sent, min(available, min((size_t)1024, frame_len - sent)));
    if (!n) break;
    sent += n;
    yield();
  }
  esp_camera_fb_return(fb);
  if (sent != frame_len) Serial.println("\nCAM1 ERROR SHORT_WRITE");
}
}

void setup() {
  // Safety invariant: relay is forced OFF before camera or serial initialization.
  digitalWrite(RELAY_PIN, LOW);
  pinMode(RELAY_PIN, OUTPUT);
  Serial.begin(115200);
  Serial.setTimeout(250);
  Serial.setTxTimeoutMs(0);
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0; c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = CAM_PIN_D0; c.pin_d1 = CAM_PIN_D1; c.pin_d2 = CAM_PIN_D2; c.pin_d3 = CAM_PIN_D3;
  c.pin_d4 = CAM_PIN_D4; c.pin_d5 = CAM_PIN_D5; c.pin_d6 = CAM_PIN_D6; c.pin_d7 = CAM_PIN_D7;
  c.pin_xclk = CAM_PIN_XCLK; c.pin_pclk = CAM_PIN_PCLK; c.pin_vsync = CAM_PIN_VSYNC;
  c.pin_href = CAM_PIN_HREF; c.pin_sccb_sda = CAM_PIN_SIOD; c.pin_sccb_scl = CAM_PIN_SIOC;
  c.pin_pwdn = CAM_PIN_PWDN; c.pin_reset = CAM_PIN_RESET;
  c.xclk_freq_hz = 20000000; c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size = FRAMESIZE_QVGA; c.jpeg_quality = 12; c.fb_count = 1;
  c.grab_mode = CAMERA_GRAB_WHEN_EMPTY;
  c.fb_location = psramFound() ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;
  camera_error = esp_camera_init(&c);
  camera_ok = camera_error == ESP_OK;
  info();
}

void loop() {
  if (!Serial.available()) { delay(5); return; }
  char line[128]; size_t n = 0; uint32_t deadline = millis() + 250;
  while ((int32_t)(deadline - millis()) > 0 && n < sizeof(line) - 1) {
    if (!Serial.available()) { yield(); continue; }
    char ch = (char)Serial.read();
    if (ch == '\n') break;
    if (ch != '\r') line[n++] = ch;
  }
  line[n] = 0;
  if (!strcmp(line, "CAM1 INFO")) info();
  else if (!strcmp(line, "CAM1 CAPTURE")) capture();
  else if (n) Serial.println("CAM1 ERROR COMMAND");
}
