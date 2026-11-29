/* Execute the exact snapshot BDS source with mocked UEFI calls. No device I/O. */
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <setjmp.h>
#include <wchar.h>
#define STATIC static
#define CONST const
#define VOID void
#define EFIAPI
#define TRUE 1
#define FALSE 0
#define MYRON_MINIMAL 1
#ifndef TEST_GRAPHICAL
#define TEST_GRAPHICAL 0
#endif
#define DEBUG(x) ((void)0)
#define EFI_ERROR(x) ((x) != 0)
typedef uint8_t UINT8; typedef uint16_t UINT16; typedef uint32_t UINT32;
typedef size_t UINTN; typedef int BOOLEAN; typedef int EFI_STATUS;
typedef int EFI_GUID; typedef int EFI_DEVICE_PATH_PROTOCOL;
typedef int MYRON_BOOT_ENTRY; typedef int EFI_BOOT_MANAGER_LOAD_OPTION;
#define GET_GUID_HOB_DATA_SIZE(x) sizeof(MYRON_BOOT_ENTRY)
#define GET_GUID_HOB_DATA(x) (x)
enum {ConIn,ConOut,ErrOut};
enum {EfiBltVideoFill, EfiBltVideoToBltBuffer, EfiBltBufferToVideo};
EFI_GUID gEfiGraphicsOutputProtocolGuid, gMyronBootEntryHobGuid, gEfiEndOfDxeEventGroupGuid;
EFI_DEVICE_PATH_PROTOCOL KeypadDevicePath,DisplayDevicePath;
typedef struct {UINT8 Blue,Green,Red,Reserved;} EFI_GRAPHICS_OUTPUT_BLT_PIXEL;
typedef struct {UINT32 HorizontalResolution,VerticalResolution;} INFO;
typedef struct {INFO *Info;} MODE;
typedef struct GOP GOP;
struct GOP { EFI_STATUS (*Blt)(GOP*,EFI_GRAPHICS_OUTPUT_BLT_PIXEL*,int,UINTN,UINTN,UINTN,UINTN,UINTN,UINTN,UINTN); MODE *Mode; };
typedef GOP EFI_GRAPHICS_OUTPUT_PROTOCOL;
struct BS {EFI_STATUS (*LocateProtocol)(EFI_GUID*,VOID*,VOID**); EFI_STATUS (*InstallConfigurationTable)(EFI_GUID*,VOID*);};
static INFO info={1200,2608}; static MODE mode={&info}; static GOP gop;
static struct BS bs; static struct BS *gBS=&bs;
static jmp_buf stop;
static int stop_at, calls[32], count, missing_gop, bad_blt, load_error, memory_refused, draws;
static UINT8 pixels[288][288];
static VOID checkpoint(int id) {calls[count++]=id;if(stop_at==id)longjmp(stop,1);}
static EFI_STATUS locate(EFI_GUID*a,VOID*b,VOID**out){*out=missing_gop?NULL:&gop;return missing_gop;}
static EFI_STATUS table(EFI_GUID*a,VOID*b){checkpoint(10);return 0;}
static EFI_STATUS blt(GOP*g,EFI_GRAPHICS_OUTPUT_BLT_PIXEL*p,int op,UINTN sx,UINTN sy,UINTN x,UINTN y,UINTN w,UINTN h,UINTN d){
 assert(x+w<=info.HorizontalResolution && y+h<=info.VerticalResolution);
 if(TEST_GRAPHICAL) {
  assert(op==EfiBltBufferToVideo && sx==0 && sy==0 && d==0);
  assert(x==32 && y==208 && w==128 && h==40);
 } else {
  assert(op==EfiBltVideoFill);
 }
 if(bad_blt)return 1;
 if(y>=208){
  assert(x>=32&&x+w<=288&&y+h<=288);draws++;
  for(UINTN row=0;row<h;row++)for(UINTN col=0;col<w;col++){
   EFI_GRAPHICS_OUTPUT_BLT_PIXEL pixel=p[TEST_GRAPHICAL ? row*w+col : 0];
   assert(pixel.Red==pixel.Green && pixel.Red==pixel.Blue);
   pixels[y+row][x+col]=pixel.Red;
  }
 }
 return 0;
}
static VOID *GetFirstGuidHob(EFI_GUID*g){return &gMyronBootEntryHobGuid;}
static VOID EfiEventGroupSignal(EFI_GUID*g){checkpoint(1);}
static VOID EfiBootManagerDispatchDeferredImages(VOID){checkpoint(2);}
static VOID EfiBootManagerUpdateConsoleVariable(int c,EFI_DEVICE_PATH_PROTOCOL*p,VOID*n){checkpoint(3+c);}
static VOID EfiBootManagerConnectAll(VOID){checkpoint(11);}
BOOLEAN MyronAddBootMemory(VOID){checkpoint(12);return !memory_refused;}
VOID MyronAuditHandoff(VOID){checkpoint(13);}
VOID MyronPublishEmbeddedPayload(VOID){checkpoint(14);}
static VOID Print(const wchar_t *s,...){if(wcsstr(s,L"R64"))checkpoint(15);}
static EFI_STATUS MyronStartUniXNU(VOID){checkpoint(16);return load_error;}
static VOID CpuDeadLoop(VOID){assert(!"Unexpected deadloop");}
#if TEST_GRAPHICAL
static int MyronPrimeTouchPower(void) { checkpoint(17); return 0; }
#endif
#include "bds-under-test.c"
static VOID reset(VOID){mStarted=0;mBdsPhase=0;count=0;draws=0;stop_at=0;missing_gop=0;bad_blt=0;load_error=0;memory_refused=0;memset(pixels,0,sizeof pixels);info.HorizontalResolution=1200;info.VerticalResolution=2608;}
#if TEST_GRAPHICAL
/* Decode all four digits at the centres of their cells. */
static UINT16 visible_code(void) {
 const char *glyphs[]={"75557","26227","71747","71717","55711","74717","74757","71111",
                      "75757","75717","25755","65656","74447","65556","74647","74644"};
 UINT16 result=0;
 for(unsigned digit=0;digit<4;digit++) {
  char rows[6]={0};
  for(unsigned row=0;row<5;row++) {
   unsigned bits=0;
   for(unsigned col=0;col<3;col++)bits=bits*2+(pixels[212+row*8][36+digit*32+col*8]==255);
   rows[row]=(char)('0'+bits);
  }
  unsigned n=0;while(n<16 && strcmp(glyphs[n],rows)!=0)++n;
  assert(n<16);result=(UINT16)((result<<4)|n);
 }
 return result;
}
#endif
int main(VOID){
 gop.Blt=blt;gop.Mode=&mode;bs.LocateProtocol=locate;bs.InstallConfigurationTable=table;
 int ids[]={1,2,3,4,5,10,11,12,13,14,
#if TEST_GRAPHICAL
 17,
#else
 15,
#endif
 16};
 UINT16 phases[]={0xB001,0xB002,0xB003,0xB004,0xB005,0xB010,0xB011,0xB012,0xB013,0xB014,
 0xB015,
 0xB016};
 for(volatile unsigned i=0;i<sizeof ids/sizeof ids[0];i++){
  reset();stop_at=ids[i];
  if(setjmp(stop)==0){PlatformBootManagerBeforeConsole();PlatformBootManagerAfterConsole();assert(!"expected injected stall");}
  assert(mBdsPhase==phases[i]);
#if TEST_GRAPHICAL
  unsigned expected=phases[i]<0xB012 ? 0:phases[i]==0xB012 ? 1:phases[i]<0xB016 ? 2:3;
  assert(draws==(int)expected);
  if(expected)assert(visible_code()==(expected==1 ? 0xB012:expected==2 ? 0xB013:0xB016));
#else
  assert(draws>0 && pixels[208][32]==255 && pixels[208][64]==0);
#endif
 }
 reset();PlatformBootManagerBeforeConsole();assert(mBdsPhase==0xB006);PlatformBootManagerAfterConsole();assert(mBdsPhase==0xB017);
 assert(count==(int)(sizeof ids/sizeof ids[0]));assert(!memcmp(calls,ids,sizeof ids));
 PlatformBootManagerAfterConsole();assert(count==(int)(sizeof ids/sizeof ids[0])); /* No second launch. */
 reset();memory_refused=1;PlatformBootManagerAfterConsole();
 assert(mBdsPhase==(TEST_GRAPHICAL ? 0xB0E2 : 0xB012) && count==3 && calls[2]==12);
#if TEST_GRAPHICAL
 assert(draws==2 && visible_code()==0xB0E2);
#endif
 reset();load_error=1;PlatformBootManagerAfterConsole();assert(mBdsPhase==0xB0FF);
#if TEST_GRAPHICAL
 assert(draws==4 && visible_code()==0xB0FF);
#endif
 /* Drawing failures never prevent the original boot flow, and never write out of bounds. */
 for(int test=0;test<5;test++){
  reset();if(test==0)missing_gop=1;if(test==1)bad_blt=1;if(test==2)info.HorizontalResolution=TEST_GRAPHICAL ? 159:287;if(test==3)info.VerticalResolution=TEST_GRAPHICAL ? 247:287;if(test==4)gop.Blt=NULL;
  /* BeforeConsole's historical green stripe requires a usable GOP.Blt; renderer is independently optional. */
  MyronBdsPhase(0xB012);assert(mBdsPhase==0xB012);assert(draws==0);
  if(test!=4){PlatformBootManagerAfterConsole();assert(mBdsPhase==0xB017);}
  gop.Blt=blt;
 }
 puts(TEST_GRAPHICAL ? "PASS production graphical BDS: bounded stage digits, RAM refusal, loader failure and one-shot launch" : "PASS diagnostic BDS, milestones and display failure cases");
 return 0;
}
