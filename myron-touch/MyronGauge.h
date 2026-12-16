// SPDX-License-Identifier: BSD-2-Clause-Patent
// Myron charger DT: one BQ27Z561 on QUP1 SE5, address 0x55. The charger
// shares the bus. A read only sends the gauge's standard command pointer.
// See TI SLUUBY5, chapter 13, and qcom/canoe-pinctrl.dtsi.
#pragma once
#include <stdint.h>

namespace MyronGauge {
enum Status : unsigned {
    Waiting, Valid, Mapping, Mux, Output, Remote, Interrupt, Latch, Busy,
    Lost, Stretch, Nack, Invalid, Registry, Stale, Disabled
};
struct Sample {
    unsigned percent, mv, remaining, full;
    int ma;
};
struct Freshness {
    unsigned misses = 0;
    bool expire(bool fresh) {
        if (fresh) misses = 0;
        else if (misses < 3) ++misses;
        return misses == 3;
    }
};

// pinctrl-canoe.c: IN=0, OUT=1, MUX=2..5, OE=9, eGPIO=11/12.
// Only use pads already handed off as local GPIO inputs with low output
// latches. Leave pull, drive, mux, latch, IRQ routing, QUP, GPI and clocks
// as found. The only transition permitted is input <-> drive low.
template<class Pins> class Reader {
    enum : unsigned { Data=0, Clock=1, Enable=1u<<9 };
    Pins &pins;
    unsigned original[2]{}, current[2]{};
    Status error=Waiting;

    bool fail(Status s) { error=s;return false; }
    bool high(unsigned line) { return (pins.read(line,4)&1u)!=0; }
    bool owns(unsigned line) {
        return pins.read(line,0)==current[line] && !(pins.read(line,4)&2u)
            && !(pins.read(line,8)&1u);
    }
    bool line(unsigned n,bool release) {
        const unsigned want=original[n] | (release?0u:Enable);
        if (!owns(n)) return fail(Lost);
        if (current[n]!=want) {
            pins.control(n,want);
            current[n]=want;
            if (pins.read(n,0)!=want) return fail(Lost);
        }
        return true;
    }
    void releaseAll() {
        // Never restore a pad if someone else has changed its control bits.
        for (unsigned n=0;n<2;++n)
            if (current[n]!=original[n] && pins.read(n,0)==current[n])
                pins.control(n,original[n]);
    }
    bool acquire() {
        for (unsigned i=0;i<2;++i) {
            const unsigned cfg=pins.read(i,0);
            if (cfg & (15u<<2)) return fail(Mux);
            if (cfg & Enable) return fail(Output);
            if ((cfg & (1u<<11)) && !(cfg & (1u<<12))) return fail(Remote);
            if (pins.read(i,8)&1u) return fail(Interrupt);
            if (pins.read(i,4)&2u) return fail(Latch);
            current[i]=original[i]=cfg;
        }
        for (unsigned i=0;i<20;++i) {
            if (!high(Data) || !high(Clock)) return fail(Busy);
            pins.pause(5);
        }
        return owns(Data) && owns(Clock) ? true : fail(Lost);
    }
    bool rise() {
        if (!line(Clock,true)) return false;
        for (unsigned i=0;i<100;++i) {
            if (high(Clock)) return true;
            pins.pause(2);
        }
        return fail(Stretch);
    }
    bool start() {
        if (!line(Data,true)) return false;
        pins.pause(5);
        if (!rise()) return false;
        pins.pause(5);
        if (!high(Clock) || !high(Data)) return fail(Lost);
        if (!line(Data,false)) return false;
        pins.pause(5);
        return line(Clock,false);
    }
    bool stop() {
        if (!line(Data,false)) return false;
        pins.pause(5);
        if (!rise()) return false;
        pins.pause(5);
        if (!line(Data,true)) return false;
        pins.pause(5);
        return high(Data) && high(Clock) ? true : fail(Busy);
    }
    bool bit(bool release,bool transmit,unsigned &value) {
        if (!line(Data,release)) return false;
        pins.pause(5);
        if (!rise()) return false;
        pins.pause(3);
        value=high(Data)?1u:0u;
        if (!high(Clock) || (transmit && release && !value)) return fail(Lost);
        pins.pause(2);
        return line(Clock,false);
    }
    bool send(unsigned value) {
        unsigned b;
        for (unsigned mask=128;mask;mask>>=1)
            if (!bit((value&mask)!=0,true,b)) return false;
        if (!bit(true,false,b)) return false;
        return !b || fail(Nack);
    }
    bool receive(bool last,unsigned &byte) {
        unsigned b;
        byte=0;
        for (unsigned i=0;i<8;++i) {
            if (!bit(true,false,b)) return false;
            byte=(byte<<1)|b;
        }
        return bit(last,true,b);
    }
    bool word(unsigned command,unsigned &out) {
        unsigned lo=0,hi=0;
        if (!acquire()) return false;
        bool ok=start() && send(0x55u<<1) && send(command) && start() &&
            send((0x55u<<1)|1u) && receive(false,lo) && receive(true,hi);
        if (ok || error==Nack) ok=stop() && ok;
        releaseAll();
        if (ok) out=lo|(hi<<8);
        return ok;
    }
public:
    explicit Reader(Pins &p):pins(p) {}
    Status sample(Sample &out) {
        error=Waiting;
        unsigned mv,pct,ma,remaining,full;
        if (!word(0x08,mv) || !word(0x2c,pct) || !word(0x0c,ma) ||
            !word(0x10,remaining) || !word(0x12,full)) return error;
        const int currentMa=(ma&0x8000u)?int(ma)-65536:int(ma);
        if (mv<2500 || mv>5100 || pct>100 || currentMa < -20000 || currentMa>20000 ||
            full<1000 || full>11000 || remaining>full) return Invalid;
        const unsigned ratio=(100*remaining+full/2)/full;
        if (ratio>pct+10 || pct>ratio+10) return Invalid;
        out={pct,mv,remaining,full,currentMa};
        return Valid;
    }
};
} // namespace MyronGauge
