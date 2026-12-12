#include "arm_imu.h"

namespace tw {
namespace {
constexpr uint8_t WHO_AM_I=0x0F, CTRL1_XL=0x10, CTRL2_G=0x11, CTRL3_C=0x12, STATUS_REG=0x1E;
constexpr uint8_t OUTX_L_G=0x22, ID=0x6C, CONFIG=0x40; // 104 Hz, +/-250 dps and +/-2 g
constexpr uint32_t STATUS_INTERVAL_MS=8, STALL_MS=100, RETRY_MS=500;
}

void ArmImu::start(uint32_t now) {
    const uint8_t address=status_.address;
    status_ = ArmImuStatus{}; status_.address=explicit_address_?address:0x6A;
    status_.state=ArmImuState::Starting; step_=Step::Identity;
    last_ready_=now; last_status_poll_=now; cooldown_until_=now;
    cooldown_active_=false; status_poll_recorded_=false;
}
void ArmImu::pause(bool paused) {
    if (paused && status_.state != ArmImuState::Fault) {
        // A paused stream must not be mistaken for a fresh sensor result.
        status_.state=ArmImuState::Paused;
        status_.has_sample=false;
    }
    else if (!paused && status_.state==ArmImuState::Paused) {
        // A sample gathered before a pause is not fresh after it resumes.
        status_.state=ArmImuState::Starting;
        status_.error=ArmImuError::None;
        status_.has_sample=false;
        step_=Step::Identity;
        cooldown_active_=false;
        status_poll_recorded_=false;
    }
}
void ArmImu::cancel() { status_.state=ArmImuState::Idle; }
bool ArmImu::read(uint8_t reg, uint8_t* data, uint8_t n, ArmImuError error) {
    if (!bus_.read(status_.address,reg,data,n)) return fail(error);
    return true;
}
bool ArmImu::fail(ArmImuError e) {
    const bool had_healthy_sample=status_.has_sample || status_.state==ArmImuState::Ready || status_.state==ArmImuState::Stale;
    status_.error=e; ++status_.errors;
    // Keep the old values for diagnostics, but never present them as a live sample.
    status_.has_sample=false;
    status_.state = had_healthy_sample ? ArmImuState::Stale : ArmImuState::Starting;
    step_=Step::Identity;
    status_poll_recorded_=false;
    if (!explicit_address_) status_.address=0x6A;
    cooldown_until_=now_+RETRY_MS;
    cooldown_active_=true;
    return false;
}
bool ArmImu::poll(uint32_t now) {
    if (status_.state==ArmImuState::Idle || status_.state==ArmImuState::Paused || status_.state==ArmImuState::Fault) return false;
    now_=now;
    if (cooldown_active_) {
        // Valid retry intervals are far below 2^31 ms, so this is wrap-safe.
        if (static_cast<int32_t>(now-cooldown_until_) < 0) return false;
        cooldown_active_=false;
    }
    uint8_t b[12]{};
    switch(step_) {
    case Step::Identity:
        // Probe 0x6A first, then 0x6B. Each poll issues only one bus operation.
        if (!status_.address) status_.address=0x6A;
        if (!bus_.read(status_.address,WHO_AM_I,b,1)) {
            if (!explicit_address_ && status_.address==0x6A) { status_.address=0x6B; return false; }
            return fail(ArmImuError::Nack);
        }
        status_.identity=b[0]; if (b[0]!=ID) {
            if (!explicit_address_ && status_.address==0x6A) { status_.address=0x6B; return false; }
            return fail(ArmImuError::WrongIdentity);
        }
        step_=Step::WriteAccel; return false;
    case Step::WriteAccel:
        if (!bus_.write(status_.address,CTRL1_XL,CONFIG)) return fail(ArmImuError::Nack);
        step_=Step::ReadAccelConfig; return false;
    case Step::ReadAccelConfig:
        if (!read(CTRL1_XL,b,1,ArmImuError::Io)) return false; status_.accel_config=b[0];
        if (b[0]!=CONFIG) return fail(ArmImuError::ConfigMismatch); step_=Step::WriteGyro; return false;
    case Step::WriteGyro:
        if (!bus_.write(status_.address,CTRL2_G,CONFIG)) return fail(ArmImuError::Nack);
        step_=Step::ReadGyroConfig; return false;
    case Step::ReadGyroConfig:
        if (!read(CTRL2_G,b,1,ArmImuError::Io)) return false; status_.gyro_config=b[0];
        if (b[0]!=CONFIG) return fail(ArmImuError::ConfigMismatch); step_=Step::WriteCtrl3; return false;
    case Step::WriteCtrl3:
        if (!bus_.write(status_.address,CTRL3_C,0x44)) return fail(ArmImuError::Nack);
        step_=Step::ReadCtrl3; return false;
    case Step::ReadCtrl3:
        if (!read(CTRL3_C,b,1,ArmImuError::Io)) return false;
        if (b[0]!=0x44) return fail(ArmImuError::ConfigMismatch);
        // A reset sensor may need up to a data period after its ODR is restored.
        // Do not compare that startup interval against the pre-fault sample time.
        last_ready_=now;
        status_poll_recorded_=false;
        step_=Step::Status; return false;
    case Step::Status:
        // LSM6DSOX runs at 104 Hz; avoid spending the whole 100 kHz bus budget
        // re-reading its data-ready latch between output periods.
        if (status_poll_recorded_ && static_cast<uint32_t>(now-last_status_poll_) < STATUS_INTERVAL_MS) return false;
        last_status_poll_=now;
        status_poll_recorded_=true;
        if (!read(STATUS_REG,b,1,ArmImuError::Io)) return false;
        if ((b[0]&0x03)!=0x03) {
            if (static_cast<uint32_t>(now-last_ready_)>STALL_MS) {
                ++status_.stale_polls;
                return fail(ArmImuError::StalledDataReady);
            }
            return false;
        }
        step_=Step::Burst; return false;
    case Step::Burst:
        if (!read(OUTX_L_G,b,12,ArmImuError::ShortRead)) return false;
        for(int i=0;i<3;i++) {
            status_.sample.gyro[i]=static_cast<int16_t>(static_cast<uint16_t>(b[2*i]) | (static_cast<uint16_t>(b[2*i+1]) << 8));
            status_.sample.accel[i]=static_cast<int16_t>(static_cast<uint16_t>(b[6+2*i]) | (static_cast<uint16_t>(b[7+2*i]) << 8));
        }
        status_.sample.millis=now; status_.sample.sequence=++status_.sequence; status_.has_sample=true; status_.error=ArmImuError::None; status_.state=ArmImuState::Ready; last_ready_=now; step_=Step::Status; return true;
    }
    return false;
}
} // namespace tw
