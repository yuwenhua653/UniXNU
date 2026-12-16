#!/usr/bin/env python3
"""Run board publication and stale-source retirement on synthetic gauge reads."""
from pathlib import Path
import argparse
import subprocess
import tempfile

p=argparse.ArgumentParser()
p.add_argument('--device',type=Path,required=True)
p.add_argument('--cxx',default='c++')
a=p.parse_args()
touch=a.device.resolve()/'touch'
source=(touch/'MyronBattery.cpp').read_text()
publisher=source[source.index('class MyronBattery :'):source.index('extern "C" void myron_battery_worker')]
fixture=r'''
#include <cassert>
#include <cstdio>
#include <cstring>
#include "MyronGauge.h"
#define OSDeclareDefaultStructors(x)
#define OSDefineMetaClassAndStructors(x,y)
unsigned stage,pubs,retired,disposed,detaches,updates;
unsigned result,goodReads,failures,live;
MyronGauge::Sample sample{41,3990,2800,7000,-55};
MyronGauge::Status state=MyronGauge::Busy;
MyronGauge::Status readGauge(MyronGauge::Sample &s) {
    if (state==MyronGauge::Valid) s=sample;
    return state;
}
struct IOService {
    static IOService *getPlatform() { static IOService root;return stage==1?nullptr:&root; }
};
struct IOPMPowerSource {
    bool attached=false,started=false,installed=false,charging=false;
    unsigned percent=501,max=0,mv=0,raw=0,full=0;
    int ma=0;
    virtual ~IOPMPowerSource()=default;
    bool init(){return stage!=2;}
    bool attach(IOService *parent){assert(parent);attached=stage!=3;return attached;}
    bool start(IOService *parent){assert(parent&&attached);started=stage!=4;return started;}
    void detach(IOService *){assert(attached&&!started);++detaches;attached=false;}
    void release(){assert(!attached);++disposed;delete this;}
    void setName(const char *name){assert(started&&!strcmp(name,"battery"));}
    void setProperty(const char *key,const char *value) {
        assert(!strcmp(key,"DeviceName")&&!strcmp(value,"bq27z561"));
    }
    void setProperty(const char *key,unsigned long long value,unsigned width) {
        assert(width==32);
        if (!strcmp(key,"AppleRawMaxCapacity")) full=unsigned(value);
        else {assert(!strcmp(key,"AppleRawCurrentCapacity"));raw=unsigned(value);}
    }
    void setBatteryInstalled(bool flag){installed=flag;}
    void setMaxCapacity(unsigned v){max=v;}
    void setCurrentCapacity(unsigned v){percent=v;}
    void setVoltage(unsigned v){mv=v;}
    void setAmperage(int v){ma=v;}
    void setIsCharging(bool flag){charging=flag;}
    void updateStatus(){
        assert(started&&installed&&max==100&&percent==sample.percent&&mv==sample.mv);
        assert(ma==sample.ma&&charging==(ma>0)&&raw==sample.remaining&&full==sample.full);
        ++updates;
    }
    void registerService(){assert(updates&&percent<=100&&attached&&started);++pubs;}
    bool terminate(){
        assert(attached&&started);
        if (stage==5) return false;
        ++retired;attached=started=false;return true;
    }
};
''' + publisher + r'''
int main() {
    MyronBattery *b=nullptr;
    MyronGauge::Freshness age;
    updateGauge(b,age);
    assert(!b&&!live&&!pubs&&!updates&&result==MyronGauge::Busy);
    state=MyronGauge::Valid;
    for (stage=1;stage<=4;++stage) {
        updateGauge(b,age);
        assert(!b&&!live&&!pubs&&!updates&&result==MyronGauge::Registry);
    }
    assert(disposed==3&&detaches==1);
    stage=0;
    updateGauge(b,age);
    assert(b&&live&&pubs==1&&updates==1&&result==MyronGauge::Valid);
    sample.ma=9;sample.percent=42;sample.remaining=2940;
    updateGauge(b,age);
    assert(pubs==1&&updates==2&&goodReads==2);
    state=MyronGauge::Nack;
    updateGauge(b,age);updateGauge(b,age);
    assert(b&&live&&!retired&&updates==2);
    stage=5;updateGauge(b,age);
    assert(b&&live&&result==MyronGauge::Stale);
    stage=0;updateGauge(b,age);
    assert(!b&&!live&&retired==1&&disposed==4&&updates==2);
    state=MyronGauge::Valid;
    updateGauge(b,age);
    assert(b&&live&&pubs==2&&updates==3&&goodReads==3);
    assert(b->terminate());b->release();
    puts("PASS: real battery provider init, failure disposal, publication, stale withdrawal, reacquisition");
}
'''
with tempfile.TemporaryDirectory() as temp:
    src=Path(temp)/'battery.cpp'
    exe=Path(temp)/'battery'
    src.write_text(fixture)
    subprocess.run([a.cxx,'-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=undefined',
                    '-I',str(touch),str(src),'-o',str(exe)],check=True)
    subprocess.run([str(exe)],check=True)
