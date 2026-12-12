#include "arm_imu.h"
#include <cassert>
#include <cstdint>
#include <iostream>

struct Fake : tw::ArmImuBus {
    uint8_t regs[256]{};
    unsigned calls=0, reads=0, writes=0;
    uint8_t last_address=0, last_reg=0;
    bool ack_6a=true, ack_6b=true, fail_next_read=false, drop_writes=false;
    bool present(uint8_t address) const { return address==0x6A ? ack_6a : address==0x6B && ack_6b; }
    bool write(uint8_t address, uint8_t r, uint8_t v) override {
        ++calls; ++writes; last_address=address; last_reg=r;
        if (!present(address)) return false;
        if (!drop_writes) regs[r]=v;
        return true;
    }
    bool read(uint8_t address, uint8_t r, uint8_t* p, uint8_t n) override {
        ++calls; ++reads; last_address=address; last_reg=r;
        if (!present(address) || fail_next_read) { fail_next_read=false; return false; }
        for(uint8_t i=0;i<n;i++) p[i]=regs[static_cast<uint8_t>(r+i)];
        return true;
    }
};
static void load_sensor(Fake& f) {
    f.regs[0x0F]=0x6C; f.regs[0x1E]=3;
    const uint8_t sample[] = {0x80,0xFF, 0x34,0x12, 0x00,0x80, 0xFF,0x7F, 0x01,0x80, 0xFE,0xFF};
    for (uint8_t i=0;i<sizeof(sample);++i) f.regs[static_cast<uint8_t>(0x22+i)]=sample[i];
}
static bool poll_once(tw::ArmImu& imu, Fake& f, uint32_t now) {
    const unsigned before=f.calls;
    const bool result=imu.poll(now);
    assert(f.calls-before<=1);
    return result;
}
static uint32_t establish_sample(tw::ArmImu& imu, Fake& f, uint32_t now) {
    for (unsigned i=0;i<20 && !imu.status().has_sample;++i) poll_once(imu,f,now+i);
    assert(imu.status().has_sample && imu.status().state==tw::ArmImuState::Ready);
    return imu.status().sample.millis;
}
static void normal_sample_and_one_operation_limit() {
    Fake f; load_sensor(f); tw::ArmImu imu(f); imu.start(100);
    const uint32_t stamped=establish_sample(imu,f,100);
    assert(stamped==108 && imu.status().sample.sequence==1);
    assert(imu.status().sample.gyro[0]==-128 && imu.status().sample.gyro[1]==0x1234 && imu.status().sample.gyro[2]==static_cast<int16_t>(0x8000));
    assert(imu.status().sample.accel[0]==0x7FFF && imu.status().sample.accel[1]==static_cast<int16_t>(0x8001) && imu.status().sample.accel[2]==-2);
    assert(imu.status().gyro_config==0x40 && imu.status().accel_config==0x40);
    assert(f.regs[0x10]==0x40 && f.regs[0x11]==0x40 && f.regs[0x12]==0x44);
}
static void absent_6a_falls_back_to_6b() {
    Fake f; load_sensor(f); f.ack_6a=false; tw::ArmImu imu(f); imu.start(0);
    poll_once(imu,f,0); assert(f.last_address==0x6A && imu.status().address==0x6B && imu.status().error==tw::ArmImuError::None);
    establish_sample(imu,f,1); assert(imu.status().address==0x6B);
}
static void wrong_identity_and_retry_cooldown() {
    Fake f; f.regs[0x0F]=0; tw::ArmImu imu(f); imu.start(0);
    poll_once(imu,f,0); assert(imu.status().address==0x6B);
    poll_once(imu,f,1); assert(imu.status().error==tw::ArmImuError::WrongIdentity && imu.status().state==tw::ArmImuState::Starting);
    const unsigned calls=f.calls; poll_once(imu,f,500); assert(f.calls==calls);
    poll_once(imu,f,501); assert(f.calls==calls+1 && f.last_address==0x6A);
}
static void short_read_is_not_a_fresh_sample_and_recovers() {
    Fake f; load_sensor(f); tw::ArmImu imu(f); imu.start(20);
    const uint32_t stamped=establish_sample(imu,f,20);
    poll_once(imu,f,40); assert(f.last_reg==0x1E);  // STATUS advances to Burst.
    f.fail_next_read=true; poll_once(imu,f,41);
    assert(!imu.status().has_sample && imu.status().state==tw::ArmImuState::Stale && imu.status().error==tw::ArmImuError::ShortRead);
    assert(imu.status().sample.millis==stamped && imu.status().sample.sequence==1);
    const unsigned calls=f.calls; poll_once(imu,f,540); assert(f.calls==calls);
    f.regs[0x1E]=0;
    for (uint32_t t=541;t<=547;++t) poll_once(imu,f,t);  // Re-identify and verify all three controls.
    poll_once(imu,f,548); poll_once(imu,f,600); poll_once(imu,f,647);
    assert(!imu.status().has_sample && imu.status().error==tw::ArmImuError::ShortRead);
    f.regs[0x1E]=3;
    for (uint32_t t=648;t<655;++t) poll_once(imu,f,t);
    poll_once(imu,f,655); assert(poll_once(imu,f,656));
    assert(imu.status().sample.sequence==2 && imu.status().sample.millis>stamped);
}
static void config_mismatch_and_stalled_ready_recover() {
    Fake f; load_sensor(f); f.drop_writes=true; tw::ArmImu imu(f); imu.start(0);
    poll_once(imu,f,0); poll_once(imu,f,1); poll_once(imu,f,2);
    assert(imu.status().error==tw::ArmImuError::ConfigMismatch && !imu.status().has_sample);
    f.drop_writes=false; establish_sample(imu,f,502);
    const uint32_t stamped=imu.status().sample.millis;
    f.regs[0x1E]=0; poll_once(imu,f,600);
    poll_once(imu,f,703);
    assert(imu.status().error==tw::ArmImuError::StalledDataReady && !imu.status().has_sample && imu.status().sample.millis==stamped);
    f.regs[0x1E]=3; establish_sample(imu,f,1203);
}
static void retry_cooldown_is_wrap_safe() {
    Fake f; f.ack_6a=false; f.ack_6b=false; tw::ArmImu imu(f); imu.start(0xFFFFFFF0u);
    poll_once(imu,f,0xFFFFFFFAu); poll_once(imu,f,0xFFFFFFFBu);
    assert(imu.status().error==tw::ArmImuError::Nack);
    const unsigned calls=f.calls;
    poll_once(imu,f,0xFFFFFFFCu); poll_once(imu,f,0x000001EEu); assert(f.calls==calls);
    poll_once(imu,f,0x000001EFu); assert(f.calls==calls+1);
}
static void status_reads_are_throttled_without_hiding_new_data() {
    Fake f; load_sensor(f); f.regs[0x1E]=0; tw::ArmImu imu(f); imu.start(0);
    for (uint32_t t=0;t<=6;++t) poll_once(imu,f,t);  // Through verified CTRL3.
    poll_once(imu,f,7);
    const unsigned calls=f.calls;
    for (uint32_t t=8;t<15;++t) poll_once(imu,f,t);
    assert(f.calls==calls);
    poll_once(imu,f,15); assert(f.calls==calls+1 && f.last_reg==0x1E);
    f.regs[0x1E]=3;
    for (uint32_t t=16;t<23;++t) poll_once(imu,f,t);
    poll_once(imu,f,23); assert(poll_once(imu,f,24));
    assert(imu.status().has_sample && imu.status().sample.millis==24);
}
int main() {
    normal_sample_and_one_operation_limit();
    absent_6a_falls_back_to_6b();
    wrong_identity_and_retry_cooldown();
    short_read_is_not_a_fresh_sample_and_recovers();
    config_mismatch_and_stalled_ready_recover();
    retry_cooldown_is_wrap_safe();
    status_reads_are_throttled_without_hiding_new_data();
    std::cout << "7 arm imu tests passed\n";
}
