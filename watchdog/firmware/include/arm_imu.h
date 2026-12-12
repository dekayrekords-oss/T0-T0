#pragma once
#include <cstdint>

namespace tw {

class ArmImuBus {
public:
    virtual ~ArmImuBus() = default;
    virtual bool write(uint8_t address, uint8_t reg, uint8_t value) = 0;
    virtual bool read(uint8_t address, uint8_t reg, uint8_t* data, uint8_t length) = 0;
};

enum class ArmImuError : uint8_t { None, Nack, WrongIdentity, ShortRead, Io, StalledDataReady, ConfigMismatch };
enum class ArmImuState : uint8_t { Idle, Starting, Ready, Stale, Paused, Fault };

struct ArmImuSample {
    int16_t gyro[3] = {}, accel[3] = {};
    uint32_t sequence = 0;
    uint32_t millis = 0;
};

struct ArmImuStatus {
    ArmImuState state = ArmImuState::Idle;
    ArmImuError error = ArmImuError::None;
    uint8_t address = 0;
    uint8_t identity = 0;
    uint8_t gyro_config = 0, accel_config = 0;
    uint32_t sequence = 0, errors = 0, stale_polls = 0;
    bool has_sample = false;
    ArmImuSample sample{};
};

class ArmImu {
public:
    explicit ArmImu(ArmImuBus& bus) : bus_(bus) {}
    void set_address(uint8_t address) { status_.address = address; explicit_address_ = true; }
    void start(uint32_t now);
    // Performs at most one I2C transaction. Returns true only when a new sample was made.
    bool poll(uint32_t now);
    void pause(bool paused);
    void cancel();
    const ArmImuStatus& status() const { return status_; }
private:
    enum class Step : uint8_t { Identity, WriteAccel, ReadAccelConfig, WriteGyro, ReadGyroConfig, WriteCtrl3, ReadCtrl3, Status, Burst };
    bool read(uint8_t reg, uint8_t* data, uint8_t n, ArmImuError error);
    bool fail(ArmImuError e);
    ArmImuBus& bus_;
    ArmImuStatus status_{};
    Step step_ = Step::Identity;
    uint32_t last_ready_ = 0, last_status_poll_ = 0, cooldown_until_ = 0;
    uint32_t now_ = 0;
    bool explicit_address_ = false, cooldown_active_ = false, status_poll_recorded_ = false;
};
} // namespace tw
