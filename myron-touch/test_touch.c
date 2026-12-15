/* SPDX-License-Identifier: GPL-2.0-only */
#include "MyronFT3683.h"
#include "MyronTouchBoard.h"
#include "MyronTouchPower.h"
#include "fts_myron_frame.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

struct controller {
    uint8_t id[2], mode, data[MYRON_FRAME_BYTES], report[MYRON_REPORT_BYTES];
    unsigned writes, calls, reports;
    int bad_crc, bad_status, reject, retry_once;
};
static void wait_us(void *p, unsigned n) { (void)p; assert(n > 0); }
static int transfer(void *p, const uint8_t *tx, uint8_t *rx, size_t n)
{
    struct controller *c = p;
    unsigned size = tx[2]*256u + tx[3];
    c->calls++;
    if (c->retry_once) { c->retry_once=0; return -EIO; }
    if (c->bad_status) { rx[3] = 0x80; return 0; }
    if (!tx[1]) {
        assert(tx[0]==0x9e && n==8 && size==1 && tx[7]==0);
        c->writes++; c->mode=tx[7]; return 0;
    }
    assert(tx[1]==0xa0 && n==size+9);
    switch (tx[0]) {
    case 1: assert(size==MYRON_FRAME_BYTES); memcpy(rx+7,c->data,size); break;
    case 0xa3: rx[7]=c->id[0]; break;
    case 0x9f: rx[7]=c->id[1]; break;
    case 0x9e: rx[7]=c->mode; break;
    default: assert(0);
    }
    uint16_t crc = fts_myron_crc(rx+7,size);
    rx[7+size]=(uint8_t)(crc ^ c->bad_crc); rx[8+size]=(uint8_t)(crc>>8);
    return 0;
}
static int submit(void *p, const uint8_t *data, size_t n)
{
    struct controller *c=p;
    assert(n==MYRON_REPORT_BYTES && data[0]==3);
    if (c->reject) return -EIO;
    memcpy(c->report,data,n);
    c->reports++;
    return 0;
}
static void point(uint8_t *p, unsigned flag, unsigned id, unsigned x, unsigned y)
{
    x*=16; y*=16;
    p[0]=(uint8_t)((flag<<6)|(x>>12)); p[1]=(uint8_t)(x>>4);
    p[2]=(uint8_t)((id<<4)|(y>>12)); p[3]=(uint8_t)(y>>4);
    p[4]=(uint8_t)((x<<4)|(y&15));
}
struct wires { unsigned cs,clk,mosi,bits,reads,cs_edges, settled; uint16_t sent; };
static uint32_t read_miso(void *p, enum myron_pin pin, unsigned off)
{
    struct wires *w=p;
    assert(w->settled);
    assert(pin==MISO && off==4 && w->cs==0 && w->clk==2 && w->bits==w->reads+1);
    return (0x9643u >> (15-w->reads++))&1;
}
static void write_wire(void *p, enum myron_pin pin, unsigned off, uint32_t v)
{
    struct wires *w=p; assert(off==4 && (v==0 || v==2));
    if (pin==CS) { assert(w->cs!=v && !w->clk); w->cs=v; w->cs_edges++; return; }
    assert(!w->cs);
    if (pin==MOSI) { assert(!w->clk); w->mosi=v; return; }
    assert(pin==SCLK && w->clk!=v);
    if (v) { w->sent=(uint16_t)(w->sent*2+(w->mosi!=0)); w->bits++; }
    w->clk=v; w->settled=0;
}
static void wire_wait(void *p, unsigned us)
{
    struct wires *w = p;
    assert(us);
    if (w->clk) w->settled=1;
}

static void wire_edge(void *p) { wire_wait(p,1); }

/* Walk the descriptor as a HID consumer would and verify report wire sizes. */
static void descriptor(void)
{
    unsigned id=0, size=0, count=0, page=0, usage=0, depth=0, fingers=0;
    unsigned input_bits=0, feature_bits=0, x=0, y=0, tips=0, valid=0;
    for (size_t i=0; i<myron_touch_descriptor_bytes;) {
        uint8_t tag=myron_touch_descriptor[i++];
        unsigned length=tag&3, v=0;
        if (length==3) length=4;
        assert(i+length<=myron_touch_descriptor_bytes);
        for (unsigned j=0; j<length; ++j) v|=(unsigned)myron_touch_descriptor[i++]<<(8*j);
        switch (tag&0xfc) {
        case 0x04: page=v; break;
        case 0x08: usage=v; break;
        case 0x84: id=v; break;
        case 0x74: size=v; break;
        case 0x94: count=v; break;
        case 0xa0:
            if (!depth) assert(page==13 && usage==4 && v==1);
            else { assert(page==13 && usage==0x22 && v==2); ++fingers; }
            ++depth; break;
        case 0xc0: assert(depth); --depth; break;
        case 0x80:
            assert(id==3); input_bits+=size*count;
            if ((v&1)==0 && page==1 && usage==0x30) ++x;
            if ((v&1)==0 && page==1 && usage==0x31) ++y;
            if ((v&1)==0 && page==13 && usage==0x42) ++tips;
            if (!(v&1) && page==13 && usage==0x37) {
                assert(size==1 && count==1 && (input_bits-1)%48==2);
                ++valid;
            }
            break;
        case 0xb0: assert(id==4 && page==13 && usage==0x55); feature_bits+=size*count; break;
        }
    }
    assert(!depth && fingers==10 && x==10 && y==10 && tips==10 && valid==10);
    assert(input_bits==8*(MYRON_REPORT_BYTES-1) && feature_bits==8);
}
/* Model the stock AP DRV2 layout and independent completion of its commands. */
struct rail_model {
    uint32_t regs[0x2000/4];
    int result;
    unsigned writes, commands;
};
enum { RSC_TCS = 0xd00, RSC_ACTIVE2 = RSC_TCS + 2*0x2a0 };
static uint32_t rail_read(void *p, unsigned off) {
    struct rail_model *m=p;
    assert(off < sizeof m->regs && !(off & 3));
    return m->regs[off/4];
}
static void rail_write(void *p, unsigned off, uint32_t value) {
    struct rail_model *m=p;
    assert(off < sizeof m->regs && !(off & 3));
    ++m->writes;
    m->regs[off/4]=value;
    if (off == RSC_TCS+8) m->regs[(RSC_TCS+4)/4] &= ~value;
    unsigned legacy = (m->regs[0] >> 16) == 2;
    unsigned ctrl = legacy ? 0x14 : 0x24;
    if (off != RSC_ACTIVE2+ctrl || value != 0x1010000) return;
    const unsigned address[3]={0x41230,0x41238,0x41234}, data[3]={1800,5,1};
    assert(rail_read(m,RSC_ACTIVE2+ctrl+8)==7 && rail_read(m,RSC_ACTIVE2+ctrl-4)==7);
    for (unsigned c=0;c<3;++c) {
        unsigned cmd=RSC_ACTIVE2+(legacy ? 0x30+20*c : 0x34+24*c);
        assert(rail_read(m,cmd)==0x10108);
        assert(rail_read(m,cmd+4)==address[c] && rail_read(m,cmd+8)==data[c]);
        ++m->commands;
        m->regs[(cmd+12)/4]=(c==1 && m->result==MYRON_POWER_RESPONSE) ? 0x100 : 0x10100;
    }
    if (m->result!=MYRON_POWER_TIMEOUT) m->regs[(RSC_TCS+4)/4] |= 4;
}
static void test_io_supply(void) {
    uint32_t db[64]={0};
    db[1]=0x0c0330db; db[2]=4; db[3]=1u<<16;
    db[36]=0x5f49344c; db[37]=0x3045; db[40]=0x41230;
    assert(myron_l4i_address(db,sizeof db)==0x41230);
    assert(!myron_l4i_address(db,167));
    db[37]++; assert(!myron_l4i_address(db,sizeof db)); db[37]--;
    db[2]=3; assert(!myron_l4i_address(db,sizeof db)); db[2]=4;
    memcpy(db+42,db+36,24); db[3]=2u<<16; assert(!myron_l4i_address(db,sizeof db));
    for (unsigned major=2;major<=4;++major) {
        struct rail_model m={0};
        struct myron_rsc_io io={&m,rail_read,rail_write,wait_us};
        m.regs[0]=(major<<16) | (7u<<8);
        m.regs[3]=(31u<<27) | (8u<<12);
        m.regs[(RSC_ACTIVE2+(major==2 ? 0x18 : 0x28))/4]=1;
        assert(myron_vote_l4i(&io,0x41230)==MYRON_POWER_OK && m.commands==3);
        if (major >= 3) {
            m.regs[(RSC_TCS+0x2c)/4]=1u<<25;
            m.regs[(RSC_TCS+0x38+25*24)/4]=0x41000;
            assert(myron_vote_l4i(&io,0x41230)==MYRON_POWER_OK && m.commands==6);
            m.regs[(RSC_TCS+0x38+25*24)/4]=0x41238;
            unsigned before=m.writes;
            assert(myron_vote_l4i(&io,0x41230)==MYRON_POWER_BUSY && m.writes==before);
        }
        unsigned before=m.writes;
        m.regs[(RSC_TCS+(major==2 ? 0x1c : 0x2c))/4]=1u<<31;
        assert(myron_vote_l4i(&io,0x41230)==MYRON_POWER_BUSY && m.writes==before);
    }
    const unsigned badConfig[]={0,0xffffffffu,(2u<<27)|(8u<<12),(16u<<27)|(2u<<12)};
    for (unsigned i=0;i<sizeof badConfig/sizeof badConfig[0];++i) {
        struct rail_model m={0};
        struct myron_rsc_io io={&m,rail_read,rail_write,wait_us};
        m.regs[0]=3u<<16;
        m.regs[3]=badConfig[i];
        assert(myron_vote_l4i(&io,0x41230)==MYRON_POWER_LAYOUT && !m.writes);
    }
    for (int code=MYRON_POWER_OK;code<=MYRON_POWER_RESPONSE;++code) {
        struct rail_model m={.result=code};
        struct myron_rsc_io bus={&m,rail_read,rail_write,wait_us};
        m.regs[0]=(code==MYRON_POWER_LAYOUT ? 1u : 3u)<<16;
        m.regs[3]=(16u<<27) | (8u<<12);
        m.regs[RSC_TCS/4]=0x20;
        for (unsigned i=0;i<3;++i) m.regs[(RSC_TCS+0x2a0*i+0x28)/4]=1;
        if (code==MYRON_POWER_BUSY) {
            m.regs[(RSC_TCS+0x2c)/4]=1;
            m.regs[(RSC_TCS+0x38)/4]=0x41234;
        }
        assert(myron_vote_l4i(&bus,code==MYRON_POWER_DB ? 0 : 0x41230)==code);
        if (code==MYRON_POWER_DB || code==MYRON_POWER_LAYOUT || code==MYRON_POWER_BUSY)
            assert(!m.writes && !m.commands);
        else {
            assert(m.commands==3 && rail_read(&m,RSC_TCS)==0x20);
            if (code==MYRON_POWER_OK) {
                assert(rail_read(&m,RSC_ACTIVE2+0x24)==0);
                assert(myron_vote_l4i(&bus,0x41230)==MYRON_POWER_OK && m.commands==6);
            }
            assert(rail_read(&m,RSC_ACTIVE2+0x2c)==(code==MYRON_POWER_TIMEOUT ? 7u : 0u));
        }
    }
}

static void one_point(struct controller *c, unsigned flag, unsigned x, unsigned y)
{
    c->data[1] = 0x21;
    point(c->data + 4, flag, 3, x, y);
}

static void test_home_swipe(void)
{
    struct controller c = {0};
    struct myron_touch t = {.bus={&c,transfer,wait_us}, .ready=1};
    struct swipe_case {
        unsigned start_x, start_y, end_x, end_y, duration, expected;
    } cases[] = {
        {600,2600,610,2380,310,1}, {600,2540,600,2380,240,1},
        {600,2600,600,2600,90,0}, {600,2100,600,1800,300,0},
        {600,2600,870,2370,280,0}, {600,2600,600,2540,250,0},
        {600,2600,600,2200,1600,0}, {20,2600,20,2250,260,0}
    };
    for (unsigned i=0; i<sizeof cases/sizeof cases[0]; ++i) {
        struct swipe_case s = cases[i];
        unsigned before = t.home.swipes;
        one_point(&c,0,s.start_x,s.start_y);
        /* Cross the 32-bit millisecond clock rollover between down and lift. */
        uint32_t start = UINT32_MAX - 80;
        assert(!myron_touch_read_contacts(&t,submit,&c,start));
        c.data[1] = 0x20;
        assert(!myron_touch_read_contacts(&t,submit,&c,start+30));
        one_point(&c,2,s.end_x,s.end_y);
        assert(!myron_touch_read_contacts(&t,submit,&c,start+60));
        assert(t.home.swipes==before);
        one_point(&c,1,0,0);
        assert(!myron_touch_read_contacts(&t,submit,&c,start+s.duration));
        assert(!myron_touch_read_contacts(&t,submit,&c,start+s.duration+5));
        assert(t.home.swipes==before+s.expected);
    }
    unsigned before = t.home.swipes;
    for (unsigned cancel=0; cancel<6; ++cancel) {
        one_point(&c,0,600,2590);
        assert(!myron_touch_read_contacts(&t,submit,&c,10));
        one_point(&c,2,600,2300);
        assert(!myron_touch_read_contacts(&t,submit,&c,120));
        switch (cancel) {
        case 0: /* Another finger touched, then left before the first finger. */
            c.data[1]=0x22; point(c.data+12,0,4,700,1800);
            assert(!myron_touch_read_contacts(&t,submit,&c,130));
            break;
        case 1:
            one_point(&c,2,600,2570); /* Changed direction and returned to bottom. */
            assert(!myron_touch_read_contacts(&t,submit,&c,130));
            break;
        case 2:
            c.bad_crc=1; assert(myron_touch_read_contacts(&t,submit,&c,130)==-EBADMSG); c.bad_crc=0;
            break;
        case 3:
            assert(!myron_touch_release(&t,submit,&c));
            break;
        case 4:
            c.data[0]=c.data[1]=0xff;
            assert(!myron_touch_read_contacts(&t,submit,&c,130) && !t.ready);
            c.data[0]=0; t.ready=1;
            break;
        case 5:
            c.reject=1; one_point(&c,1,0,0);
            assert(myron_touch_read_contacts(&t,submit,&c,130)==-EIO); c.reject=0;
            break;
        }
        one_point(&c,1,0,0);
        assert(!myron_touch_read_contacts(&t,submit,&c,180) && t.home.swipes==before);
    }
    /* Protocol v1 can signal lift with a genuine empty contact snapshot. */
    memset(c.data,0xff,sizeof c.data);
    c.data[0]=0; c.data[1]=1; c.data[2]=2; c.data[3]=88;
    c.data[4]=0x3a; c.data[5]=40; /* id 3 at 600,2600 */
    assert(!myron_touch_read_contacts(&t,submit,&c,20));
    c.data[2]=0x82; c.data[4]=0x38; c.data[5]=252; /* move to 2300 */
    assert(!myron_touch_read_contacts(&t,submit,&c,180));
    c.data[1]=0; c.data[4]=0xff;
    assert(!myron_touch_read_contacts(&t,submit,&c,220));
    assert(t.home.swipes==before+1);
}

static void test_edge_limits(void)
{
    const uint32_t hz = 19200000;
    const uint64_t epoch = (UINT64_C(1)<<32) * hz;
    assert(myron_touch_time_us(epoch,0)==0);
    assert(myron_touch_time_us(epoch+hz/2,hz)==(UINT64_C(1)<<32)*1000000+500000);
    struct controller c = {0};
    struct myron_touch t = {.bus={&c,transfer,wait_us}, .ready=1};
    /* Start and lift on opposite sides of the millisecond wrap. Include
     * active move samples only: an explicit UP never supplies the distance. */
    const uint32_t start = UINT32_MAX-45;
    const struct {
        unsigned x,y,dx,dy,age,expected;
    } paths[] = {
        {600,2600,48,96,350,1}, {600,2600,49,96,350,0},
        {600,2600,0,96,351,0}, {600,2600,0,95,90,0},
        {120,2536,0,100,130,1}, {119,2536,0,100,130,0},
        {600,2535,0,100,130,0}, {1080,2600,0,200,170,0},
        {600,2600,120,144,1200,1}, {600,2600,120,144,1201,0},
        {600,2600,240,360,540,1}, {600,2600,241,400,540,0},
        {600,2600,160,239,280,0}, {600,2600,160,240,280,1},
        {600,2600,0,0,60,0}, {600,2600,220,4,60,0}
    };
    for (size_t i=0; i<sizeof paths/sizeof paths[0]; ++i) {
        unsigned before=t.home.swipes, reports=c.reports;
        one_point(&c,0,paths[i].x,paths[i].y);
        assert(!myron_touch_read_contacts(&t,submit,&c,start));
        one_point(&c,2,paths[i].x+paths[i].dx,paths[i].y-paths[i].dy);
        assert(!myron_touch_read_contacts(&t,submit,&c,start+40));
        assert(t.home.swipes==before);
        uint8_t active[MYRON_REPORT_BYTES];
        memcpy(active,c.report,sizeof active);
        one_point(&c,1,0,0);
        assert(!myron_touch_read_contacts(&t,submit,&c,start+paths[i].age));
        assert(t.home.swipes==before+paths[i].expected);
        assert(c.reports==reports+3 && c.report[1]==6 && active[1]==7);
        assert(!memcmp(c.report+2,active+2,sizeof active-2));
        assert(!t.home.contact && !t.active);
    }
    unsigned before=t.home.swipes;
    /* Reject a return toward the bottom, a sideways detour that straightens
     * only on lift, and an ID change. Keep the HID path active in each. */
    for (unsigned mode=0;mode<3;++mode) {
        one_point(&c,0,600,2590);
        assert(!myron_touch_read_contacts(&t,submit,&c,start));
        one_point(&c,2,mode==1?400:600,mode==1?2530:2200);
        assert(!myron_touch_read_contacts(&t,submit,&c,start+40));
        one_point(&c,2,600,mode==0?2480:2210);
        assert(!myron_touch_read_contacts(&t,submit,&c,start+80));
        point(c.data+4,1,mode==2?4:3,0,0);
        assert(!myron_touch_read_contacts(&t,submit,&c,start+100));
        assert(t.home.swipes==before && !t.active);
    }
    const struct myron_home_counts *s=&t.home.counts;
    assert(s->taps==1 && s->short_lifts==4 && s->sideways==4 && s->expired==1 && s->cancelled==1);
    assert(s->quick==2 && s->angled==2 && t.home.swipes==5);
    assert(t.home.starts==t.home.swipes+s->taps+s->short_lifts+s->sideways+s->expired+s->cancelled);
    puts("PASS: 19 edge paths, flick and diagonal limits, clock rollover, lift payload and rejection counts");
}

static void test_missing_down(void)
{
    struct controller c = {0};
    struct myron_touch t = {.bus={&c,transfer,wait_us}, .ready=1, .chip_id=0x3683};
    const uint32_t start=25; /* prior clean UP crosses the clock wrap */
    const struct {
        unsigned flag,x,y,dx,dy,age,pause,armed,home;
    } cases[] = {
        {2,400,2480,64,200,450,40,1,1}, {2,799,2535,0,250,200,100,1,1},
        {0,600,2520,0,420,130,90,0,0}, {2,600,2479,0,420,130,90,0,0},
        {2,399,2500,0,420,130,90,0,0}, {2,800,2500,0,420,130,90,0,0},
        {2,600,2500,65,300,130,90,1,0}, {2,600,2500,0,199,130,90,1,0},
        {2,600,2500,0,300,451,90,1,0}, {2,600,2500,0,300,240,39,0,0}
    };
    for (size_t i=0;i<sizeof cases/sizeof cases[0];++i) {
        unsigned before=t.home.swipes,late=t.home.counts.late;
        uint32_t up=start-cases[i].pause;
        one_point(&c,0,600,1000); assert(!myron_touch_read_contacts(&t,submit,&c,up-60));
        one_point(&c,2,600,1020); assert(!myron_touch_read_contacts(&t,submit,&c,up-30));
        one_point(&c,1,0,0); assert(!myron_touch_read_contacts(&t,submit,&c,up));
        c.data[1]=0x20; assert(!myron_touch_read_contacts(&t,submit,&c,start-1));
        one_point(&c,cases[i].flag,cases[i].x,cases[i].y);
        assert(!myron_touch_read_contacts(&t,submit,&c,start));
        assert(t.home.counts.late==late+cases[i].armed);
        one_point(&c,2,cases[i].x+cases[i].dx,cases[i].y-cases[i].dy);
        assert(!myron_touch_read_contacts(&t,submit,&c,start+50) && t.home.swipes==before);
        one_point(&c,1,0,0); assert(!myron_touch_read_contacts(&t,submit,&c,start+cases[i].age));
        assert(t.home.swipes==before+cases[i].home && !t.active);
    }
    assert(!t.home.starts && t.home.counts.outer==7 && t.home.counts.late==5 && t.home.counts.recovered==2);
    /* No fallback across a dirty boundary or after losing continuity. */
    for (unsigned mode=0;mode<16;++mode) {
        struct myron_touch s={.bus={&c,transfer,wait_us}, .ready=1, .chip_id=0x3683};
        if (mode) {
            one_point(&c,0,600,1200); assert(!myron_touch_read_contacts(&s,submit,&c,1));
            if (mode==1) {
                c.data[1]=0x22;point(c.data+12,0,4,500,1800);
                assert(!myron_touch_read_contacts(&s,submit,&c,15));
                one_point(&c,2,600,1000);assert(!myron_touch_read_contacts(&s,submit,&c,20));
            }
            if (mode==2) {
                c.bad_crc=1; assert(myron_touch_read_contacts(&s,submit,&c,20)==-EBADMSG); c.bad_crc=0;
            }
            one_point(&c,1,0,0); assert(!myron_touch_read_contacts(&s,submit,&c,40));
        }
        if (mode==3) {
            c.bad_crc=1;assert(myron_touch_read_contacts(&s,submit,&c,50)==-EBADMSG);c.bad_crc=0;
        }
        if (mode==4) {
            one_point(&c,0,600,2510);c.reject=1;
            assert(myron_touch_read_contacts(&s,submit,&c,50)==-EIO);c.reject=0;
        }
        if (mode==5) assert(!myron_touch_release(&s,submit,&c));
        if (mode==6) s.chip_id=0x5672;
        if (mode==7) {
            one_point(&c,2,600,2120);assert(!myron_touch_read_contacts(&s,submit,&c,90));
        }
        if (mode==8) c.retry_once=1;
        one_point(&c,2,600,2520);assert(!myron_touch_read_contacts(&s,submit,&c,100));
        assert(s.home.counts.late==(unsigned)(mode>=9));
        one_point(&c,2,600,2210);assert(!myron_touch_read_contacts(&s,submit,&c,125));
        switch (mode) {
        case 9: one_point(&c,2,600,2235);break; /* 25 px pull-back */
        case 10: one_point(&c,0,600,2210);break; /* unexpected second DOWN */
        case 11: c.data[1]=0x22;point(c.data+12,0,4,600,1800);break;
        case 12: point(c.data+4,2,5,600,2110);break;
        case 13: c.retry_once=1;break;
        case 14: c.data[1]=0;c.data[4]=0xff;break; /* v1 empty release */
        case 15: one_point(&c,2,600,2234);break; /* exact limit */
        default: c.data[1]=0x20;break;
        }
        assert(!myron_touch_read_contacts(&s,submit,&c,150) && !s.home.swipes);
        one_point(&c,1,0,0);assert(!myron_touch_read_contacts(&s,submit,&c,200));
        assert(s.home.swipes==(unsigned)(mode==15) && !s.home.contact);
    }
    puts("PASS: missed DOWN, ten edge boundaries and sixteen clean/dirty stream cases");
}

int main(void)
{
    test_home_swipe();
    test_edge_limits();
    test_missing_down();
    test_io_supply();
    descriptor();
    struct wires wires={.cs=2};
    struct myron_gpio_io io={&wires,read_miso,write_wire,wire_wait,wire_edge};
    uint8_t tx[]={0x81,0x3f},rx[2];
    assert(myron_spi_transfer(&io,tx,rx,2)==0 && wires.cs_edges==2 && wires.bits==16);
    assert(rx[0]==0x96 && rx[1]==0x43 && wires.sent==0x813f && wires.clk==0 && wires.cs==2);
    assert(fts_myron_crc((const uint8_t *)"123456789",9)==0x6f91);
    struct controller c={.id={0x36,0x83},.mode=0xaa};
    struct myron_touch t={.bus={&c,transfer,wait_us}};
    c.id[0]=0; assert(myron_touch_identify_and_start(&t)==-ENODEV && !c.writes);
    c.id[0]=0x36; assert(myron_touch_identify_and_start(&t)==0 && t.ready && c.writes==1);
    c.data[1]=0x21;
    for (unsigned flag=0; flag<3; ++flag) {
        const unsigned sequence[]={0,2,1};
        point(c.data+4,sequence[flag],0,20,30);
        assert(!myron_touch_read_contacts(&t,submit,&c,0));
        assert(c.report[61]==1 && c.report[2]==0 && c.report[1]==(flag==2?6:7));
        for (unsigned i=1;i<MYRON_FINGERS;++i) assert(!(c.report[1+6*i]&4));
    }
    c.data[1]=0x22;
    point(c.data+4,0,7,1199,2607); point(c.data+12,0,1,0,0);
    assert(!myron_touch_read_contacts(&t,submit,&c,0) && c.report[61]==2 && c.report[2]==1);
    assert(c.report[7]==7 && c.report[8]==7 && t.x[7]>32730 && t.y[7]>32730);
    c.data[1]=0x21; point(c.data+4,2,7,600,1304);
    c.reject=1; assert(myron_touch_read_contacts(&t,submit,&c,0)==-EIO && t.active==130);
    c.reject=0; assert(!myron_touch_read_contacts(&t,submit,&c,0) && t.active==128);
    assert(c.report[1]==7 && c.report[2]==7 && c.report[7]==6 && c.report[8]==1);
    uint16_t last=t.x[7]; assert(last>=16383 && last<=16384);
    unsigned count=c.reports;
    c.data[1]=0x20;
    for (unsigned i=0; i<30; ++i) assert(!myron_touch_read_contacts(&t,submit,&c,0));
    assert(t.active==128 && c.reports==count);
    c.bad_crc=1; unsigned before=c.calls;
    assert(myron_touch_read_contacts(&t,submit,&c,0)==-EBADMSG && c.calls-before==3);
    c.bad_crc=0; c.bad_status=1;
    assert(myron_touch_read_contacts(&t,submit,&c,0)==-EIO && t.active==128 && c.reports==count);
    c.bad_status=0; c.data[1]=0x22; point(c.data+12,2,7,1,2);
    assert(myron_touch_read_contacts(&t,submit,&c,0)==-EBADMSG && c.reports==count);
    c.data[1]=0x21; point(c.data+4,1,7,0,0);
    assert(!myron_touch_read_contacts(&t,submit,&c,0) && !t.active && c.report[1]==6);
    assert((unsigned)(c.report[3]|c.report[4]<<8)==last && c.report[61]==1);
    memset(c.data,0xff,sizeof(c.data)); c.data[0]=0; c.data[1]=1;
    c.data[2]=0; c.data[3]=40; c.data[4]=0x40; c.data[5]=80;
    assert(!myron_touch_read_contacts(&t,submit,&c,0) && t.active==16);
    memset(c.data,0xff,sizeof(c.data));
    assert(!myron_touch_read_contacts(&t,submit,&c,0) && !t.ready && !t.active && c.report[1]==6);
    puts("PASS: SPI, probe, CRC, v1/v2 contacts, moves, lifts and bottom-edge Home gesture with cancellation");
}
