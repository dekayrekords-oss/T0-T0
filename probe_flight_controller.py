"""Identify the attached Betaflight board with read-only MSP v1 requests.

Fixed query allowlist: no configuration, CLI, calibration, arming or motor writes.
Uses the identified USB by-id path; does not scan or open other serial devices.
"""
import argparse
import json
import struct
import time
import serial

PORT='/dev/serial/by-id/usb-Betaflight_Betaflight_STM32F405_0x8000000-if00'
QUERIES=((1,'api_version'),(2,'firmware_variant'),(3,'firmware_version'),
         (4,'board_info'),(5,'build_info'),(101,'status'),(102,'raw_imu'))

def query(stream, command):
    stream.write(b'$M<'+bytes((0,command,command)))
    deadline=time.monotonic()+1.5; buffer=bytearray()
    while time.monotonic()<deadline:
        buffer.extend(stream.read(256))
        while len(buffer)>=6:
            start=buffer.find(b'$M')
            if start<0:
                buffer[:]=buffer[-1:];break
            if start:del buffer[:start]
            if len(buffer)<6:break
            size=buffer[3];length=size+6
            if len(buffer)<length:break
            frame=bytes(buffer[:length]);del buffer[:length]
            checksum=0
            for value in frame[3:-1]:checksum^=value
            if checksum!=frame[-1]:continue
            if frame[4]!=command:continue
            if frame[2]==ord('!'):return None
            if frame[2]==ord('>'):return frame[5:-1]
    raise TimeoutError('No valid reply for query '+str(command))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',default=PORT,choices=(PORT,
        '/dev/serial/by-id/usb-ButterFlight_OmnibusF4_0x8000000-if00',
        '/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0'))
    parser.add_argument('--baud',type=int,default=115200,choices=(57600,115200,230400))
    parser.add_argument('--listen',action='store_true',help='Only listen for incoming bytes; sends no query')
    args=parser.parse_args()
    result={}
    stream=serial.Serial(port=None,baudrate=args.baud,timeout=.1,write_timeout=.3,exclusive=True)
    stream.dtr=False;stream.rts=False;stream.port=args.port
    with stream:
        if args.listen:
            received=bytearray();deadline=time.monotonic()+3
            while time.monotonic()<deadline and len(received)<8192:
                received.extend(stream.read(256))
            print(json.dumps(dict(baud=args.baud,bytes_received=len(received),
                sample_hex=bytes(received[:48]).hex(),ld19_headers=received.count(b'\x54\x2c'))))
            return
        for command,name in QUERIES:
            try:
                data=query(stream,command)
                result[name]=None if data is None else dict(length=len(data),hex=data.hex())
                if data is not None and name=='firmware_variant':result[name]['text']=data.decode('ascii',errors='replace')
                if data is not None and name=='firmware_version' and len(data)>=3:
                    result[name]['version']='.'.join(str(v) for v in data[:3])
                if data is not None and name=='api_version' and len(data)>=3:
                    result[name].update(protocol=data[0],api='{}.{}'.format(data[1],data[2]))
                if data is not None and name=='board_info' and len(data)>=6:
                    result[name].update(board_id=data[:4].decode('ascii',errors='replace'),hardware_revision=struct.unpack_from('<H',data,4)[0])
                    if len(data)>=8:
                        offset=8
                        for label in ('target','board_name','manufacturer_id'):
                            if offset>=len(data):break
                            length=data[offset];offset+=1
                            if offset+length>len(data):break
                            result[name][label]=data[offset:offset+length].decode('ascii',errors='replace')
                            offset+=length
                if data is not None and name=='build_info' and len(data)>=26:
                    result[name].update(date=data[:11].decode('ascii',errors='replace'),
                        time=data[11:19].decode('ascii',errors='replace'),revision=data[19:26].decode('ascii',errors='replace'))
                if data is not None and name=='status' and len(data)>=10:
                    cycle,errors,sensors,modes=struct.unpack_from('<HHHI',data)
                    result[name].update(sensors_mask=sensors,sensors={label:bool(sensors&(1<<bit))
                        for bit,label in enumerate(('accelerometer','barometer','magnetometer','gps','rangefinder','gyroscope'))},mode_flags=modes,i2c_errors=errors)
                if data is not None and name=='raw_imu' and len(data)>=18:
                    values=struct.unpack_from('<9h',data)
                    result[name].update(accelerometer=list(values[:3]),gyro=list(values[3:6]),magnetometer=list(values[6:9]))
            except (TimeoutError,serial.SerialException) as error:result[name]=dict(error=str(error))
    print(json.dumps(result,indent=2))

if __name__=='__main__':main()
