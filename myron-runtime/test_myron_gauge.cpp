// SPDX-License-Identifier: BSD-2-Clause-Patent
// Simulate pulling individual SDA/SCL lines low. Exercise production readers,
// including addressing, exact pointer-only commands, ACKs and restoration.
#include <cassert>
#include <cstdio>
#include "MyronGauge.h"
using namespace MyronGauge;

struct Bus {
    unsigned cfg[2]{3,3}, latch[2]{}, irq[2]{}, stuck[2]{};
    unsigned values[5]{3800,57,0xfe70,3990,7000};
    unsigned writes=0, elapsed=0, words=0, starts=0, phase=0, clocks=0, sent=0;
    bool nak=false,stretch=false,arbitration=false,change=false;
    enum : unsigned { OE=1u<<9 };
    bool low(unsigned pin) const { return (cfg[pin]&OE)!=0; }
    unsigned read(unsigned pin,unsigned off) const {
        assert(pin<2);
        if (!off) return cfg[pin];
        if (off==8) return irq[pin];
        assert(off==4);
        bool released=!low(pin) && !stuck[pin];
        if (pin==1 && stretch && starts) released=false;
        if (pin==0 && !low(1) && phase) {
            if (arbitration && clocks==1) released=false;
            if (clocks==9 || (phase==1 && clocks==18)) released=nak;
            if (phase==2 && ((clocks>=10 && clocks<=17) || (clocks>=19 && clocks<=26))) {
                unsigned pos=clocks<19?17-clocks:34-clocks;
                released=(values[words]>>pos)&1;
            }
        }
        return (released?1u:0u)|latch[pin];
    }
    void control(unsigned pin,unsigned value) {
        assert(pin<2 && !(latch[pin]&2u) && !irq[pin]);
        assert((value^cfg[pin])==OE && (value&~OE)==3);
        cfg[pin]=value;
        ++writes;
        if (!pin && !low(1)) {
            if (low(0)) { ++starts;++phase;clocks=sent=0; }
            else { if (phase==2 && clocks==28) ++words; phase=0; }
        }
        if (pin && !low(1) && phase) {
            ++clocks;
            if (clocks<=8 || (phase==1 && clocks>=10 && clocks<=17))
                sent=2*sent+unsigned(!low(0));
            if (clocks==8) {
                assert(sent==(phase==1?0xaau:0xabu));
                sent=0;
            }
            if (clocks==17 && phase==1) {
                const unsigned allowed[]={0x08,0x2c,0x0c,0x10,0x12};
                assert(words<5 && sent==allowed[words]);
            }
            if (phase==2 && clocks==18) assert(low(0));
            if (phase==2 && clocks==27) assert(!low(0));
            if (change && clocks==2) cfg[0]=4;
        }
    }
    void pause(unsigned us) { elapsed+=us;assert(elapsed<10000); }
};

static Sample run(Bus b,Status expected) {
    Reader<Bus> reader(b);
    Sample out{31,3500,2000,7000,-1};
    unsigned before0=b.cfg[0],before1=b.cfg[1];
    assert(reader.sample(out)==expected);
    if (expected!=Valid) assert(out.percent==31 && out.mv==3500 && out.ma==-1);
    if (expected>=Mux && expected<=Busy) assert(!b.writes);
    if (expected==Valid) assert(b.words==5 && b.starts==10);
    assert(b.cfg[0]==(b.change?4u:before0) && b.cfg[1]==before1);
    return out;
}

int main() {
    Bus b;
    Sample a=run(b,Valid);
    assert(a.percent==57 && a.mv==3800 && a.ma==-400 && a.full==7000 && a.remaining==3990);
    b.values[1]=0;b.values[3]=0;assert(run(b,Valid).percent==0);
    b.values[1]=100;b.values[3]=7000;b.values[2]=100;assert(run(b,Valid).ma==100);
    for (unsigned pin=0;pin<2;++pin) {
        b=Bus{};b.cfg[pin]=4;run(b,Mux);
        b=Bus{};b.cfg[pin]|=Bus::OE;run(b,Output);
        b=Bus{};b.cfg[pin]|=1u<<11;run(b,Remote);
        b=Bus{};b.irq[pin]=1;run(b,Interrupt);
        b=Bus{};b.latch[pin]=2;run(b,Latch);
        b=Bus{};b.stuck[pin]=1;run(b,Busy);
    }
    b=Bus{};b.nak=true;run(b,Nack);
    b=Bus{};b.stretch=true;run(b,Stretch);
    b=Bus{};b.arbitration=true;run(b,Lost);
    b=Bus{};b.change=true;run(b,Lost);
    b=Bus{};b.values[1]=101;run(b,Invalid);
    b=Bus{};b.values[0]=0;run(b,Invalid);
    b=Bus{};b.values[1]=0;run(b,Invalid);
    b=Bus{};b.values[4]=0;run(b,Invalid);
    Freshness age;
    assert(!age.expire(false) && !age.expire(false) && !age.expire(true));
    assert(!age.expire(false) && !age.expire(false) && age.expire(false));
    assert(age.expire(false) && !age.expire(true));
    puts("PASS: gauge command sequence, open-drain release, denied pads, NACK, arbitration, stale samples");
}
