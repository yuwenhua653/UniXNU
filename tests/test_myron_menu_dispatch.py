#!/usr/bin/env python3
"""Run the built myron menu loop and GOP blit body with host input and cache spies."""
from pathlib import Path
import subprocess
import sys
import tempfile

MENU_TEST = r'''
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <wchar.h>
#define IN
#define TRUE 1
#define FALSE 0
#define EFI_ERROR(s) ((s) != 0)
#define SCAN_UP 1
#define SCAN_DOWN 2
#define SCAN_HOME 5
#define SCAN_END 6
#define SCAN_RIGHT 3
#define SCAN_ESC 0x17
#define SCAN_SUSPEND 0x102
#define CHAR_CARRIAGE_RETURN 13
#define CHAR_LINEFEED 10
typedef size_t UINTN;
typedef intptr_t INTN;
typedef uint32_t UINT32;
typedef int32_t INT32;
typedef int BOOLEAN;
typedef struct { unsigned ScanCode, UnicodeChar; } EFI_INPUT_KEY;
typedef struct { wchar_t Notice[96]; } UNIXNU_UI;
typedef struct { const char *Id; } entry;
typedef struct { UINTN EntryCount, DefaultIndex; int Timeout; entry Entries[4]; } UNIXNU_CONFIG;
typedef struct input { int (*ReadKeyStroke)(struct input *, EFI_INPUT_KEY *); } input;
static unsigned elapsed, steps, key_count;
static BOOLEAN physical;
static struct { unsigned ms; EFI_INPUT_KEY key; } sequence[8];
static int read_key(input *device, EFI_INPUT_KEY *key) {
    (void)device;
    if (steps == key_count || elapsed < sequence[steps].ms) return 1;
    *key = sequence[steps++].key;
    return 0;
}
static void delay(unsigned us) { assert(us && us % 1000 == 0); elapsed += us / 1000; assert(elapsed <= 12000); }
static input keypad = {read_key};
static struct { input *ConIn; } system_table;
static struct { void (*Stall)(unsigned); } services = {delay};
#define gST (&system_table)
#define gBS (&services)
#define CountInputDevices() (physical ? 1 : 0)
#define UniXNUUiDrawFrame(...) ((void)0)
#define UniXNUUiDrawEntry(...) ((void)0)
#define UniXNUUiDrawStatus(...) ((void)0)
#define UniXNULog(...) ((void)0)
#define DrawCountdown(...) ((void)0)
static void reset(int present) { elapsed = steps = key_count = 0; physical = present; gST->ConIn = present ? &keypad : NULL; }
static void key(unsigned t, unsigned scan, unsigned c) {
    sequence[key_count].ms=t;
    sequence[key_count++].key=(EFI_INPUT_KEY){scan,c};
}
'''
MENU_CASES = r'''
int main(void) {
    UNIXNU_CONFIG cfg = { .EntryCount=4, .DefaultIndex=0, .Timeout=5 };
    UNIXNU_UI ui={0};
    reset(1); assert(UniXNUMenuRun(&ui,&cfg,1)==0 && elapsed==5000);
    reset(0); assert(UniXNUMenuRun(&ui,&cfg,1)==0 && elapsed==5000);
    reset(1); key(50,0,0); key(150,0,'x'); key(250,0,'9');
    assert(UniXNUMenuRun(&ui,&cfg,1)==0 && elapsed==5000);
    reset(1); key(850,0,13); assert(UniXNUMenuRun(&ui,&cfg,1)==0 && elapsed==850);
    reset(1); key(4500,SCAN_DOWN,0); key(5500,SCAN_DOWN,0); key(6600,0,13);
    assert(UniXNUMenuRun(&ui,&cfg,1)==2 && elapsed==6600);
    reset(1); key(100,SCAN_ESC,0); key(7000,0,'2');
    assert(UniXNUMenuRun(&ui,&cfg,1)==1 && elapsed==7000);
    reset(1); key(7000,0,'3'); assert(UniXNUMenuRun(&ui,&cfg,0)==2 && elapsed==7000);
    cfg.Timeout=0; cfg.DefaultIndex=2; reset(1);
    assert(UniXNUMenuRun(&ui,&cfg,1)==2 && elapsed==0);
    return 0;
}
'''
GOP_TEST = r'''
#include <stdint.h>
#include <stddef.h>
#include <assert.h>
#define STATIC static
#define EFIAPI
#define EFI_ERROR(s) ((s)!=0)
#define VOID void
#define EFI_INVALID_PARAMETER 2
#define TPL_NOTIFY 16
enum { EfiBltVideoFill, EfiBltVideoToBltBuffer, EfiBltBufferToVideo, EfiBltVideoToVideo, EfiGraphicsOutputBltOperationMax };
typedef int EFI_STATUS, EFI_TPL, EFI_GRAPHICS_OUTPUT_PROTOCOL, EFI_GRAPHICS_OUTPUT_BLT_PIXEL, EFI_GRAPHICS_OUTPUT_BLT_OPERATION;
typedef size_t UINTN;
typedef uint32_t UINT32;
static struct {UINTN HorizontalResolution, VerticalResolution, PixelsPerScanLine;} mInfo={10,8,12};
static struct {UINTN FrameBufferBase, FrameBufferSize;} mMode={0x100000,8*48};
static UINTN address,length;
static int blits, fail, raised;
static EFI_TPL raise(EFI_TPL x){assert(x==TPL_NOTIFY && !raised);raised=1;return 4;}
static void restore(EFI_TPL x){assert(x==4 && raised);raised=0;}
static struct {EFI_TPL (*RaiseTPL)(EFI_TPL);void (*RestoreTPL)(EFI_TPL);} bs={raise,restore};
#define gBS (&bs)
#define FrameBufferBlt(...) (++blits,fail)
static void WriteBackInvalidateDataCacheRange(void *p,UINTN n){assert(raised);address=(UINTN)p;length=n;}
'''
GOP_CASES = r'''
int main(void) {
    EFI_GRAPHICS_OUTPUT_PROTOCOL g=0;
    for(int op=0;op<4;op++) for(UINTN x=0;x<10;x++) for(UINTN y=0;y<8;y++)
      for(UINTN w=1;w<=10-x;w++) for(UINTN h=1;h<=8-y;h++) {
        address=length=0;
        assert(!Blt(&g,NULL,op,0,0,x,y,w,h,0) && !raised);
        if(op==EfiBltVideoToBltBuffer) { assert(address==0 && length==0); continue; }
        assert(address==mMode.FrameBufferBase+y*48+x*4 && length==(h-1)*48+w*4);
        assert(address+length<=mMode.FrameBufferBase+mMode.FrameBufferSize);
      }
    int previous=blits;
    assert(Blt(&g,NULL,EfiBltVideoFill,0,0,0,0,0,1,0)==EFI_INVALID_PARAMETER);
    assert(Blt(&g,NULL,EfiBltBufferToVideo,0,0,9,7,2,1,0)==EFI_INVALID_PARAMETER);
    assert(Blt(&g,NULL,EfiBltVideoToVideo,0,0,(UINTN)-1,0,1,1,0)==EFI_INVALID_PARAMETER);
    assert(previous==blits);
    fail=1; length=0; assert(Blt(&g,NULL,EfiBltVideoFill,0,0,0,0,1,1,0)==1 && !length && !raised);
    return 0;
}
'''

def main(menu, gop):
    text = menu.read_text()
    tick = next(line for line in text.splitlines() if line.startswith('#define TICK_MS'))
    body = text[text.index('UINTN\nUniXNUMenuRun ('):text.index('\n//\n// The Tools submenu')]
    board = gop.read_text()
    blit = board[board.index('STATIC EFI_STATUS EFIAPI Blt ('):board.index('STATIC EFI_GRAPHICS_OUTPUT_PROTOCOL mGop')]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for name, source in [('menu', MENU_TEST+'\n'+tick+'\n'+body+MENU_CASES),
                             ('blit', GOP_TEST+'\n'+blit+GOP_CASES)]:
            c = root/(name+'.c')
            c.write_text(source)
            subprocess.run(['cc', '-std=c11', '-O2', '-Werror=implicit-function-declaration',
                            str(c), '-o', str(root/name)], check=True)
            subprocess.run([str(root/name)], check=True, timeout=12)
    print('PASS timed default, manual selection, invalid keys, manual retry, and bounded GOP writeback')

if __name__ == '__main__':
    main(*(Path(arg) for arg in sys.argv[1:]))
