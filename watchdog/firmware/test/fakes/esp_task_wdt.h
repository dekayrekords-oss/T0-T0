#pragma once
using esp_err_t = int;
constexpr int ESP_OK = 0;
inline int fake_wdt_result = 0;
inline int esp_task_wdt_init(unsigned, bool) { return fake_wdt_result; }
inline int esp_task_wdt_add(void*) { return fake_wdt_result; }
inline int esp_task_wdt_status(void*) { return fake_wdt_result; }
inline int esp_task_wdt_reset() { return fake_wdt_result; }
