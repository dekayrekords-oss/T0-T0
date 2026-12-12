#pragma once
#include "esp_task_wdt.h"
#include "Wire.h"
constexpr int ESP_FAIL = -1;
inline int i2cWrite(uint8_t, uint16_t address, const uint8_t* data, size_t size, uint32_t) {
    Wire.beginTransmission(static_cast<uint8_t>(address));
    for (size_t i = 0; i < size; ++i) Wire.write(data[i]);
    return Wire.endTransmission(true) == 0 ? ESP_OK : ESP_FAIL;
}
inline int i2cWriteReadNonStop(uint8_t, uint16_t address, const uint8_t* data, size_t size,
                             uint8_t* result, size_t count, uint32_t, size_t* received) {
    Wire.beginTransmission(static_cast<uint8_t>(address));
    for (size_t i = 0; i < size; ++i) Wire.write(data[i]);
    Wire.endTransmission(false);
    *received = Wire.requestFrom(static_cast<uint8_t>(address), static_cast<uint8_t>(count), true);
    for (size_t i = 0; i < *received; ++i) result[i] = static_cast<uint8_t>(Wire.read());
    return *received == count ? ESP_OK : ESP_FAIL;
}
