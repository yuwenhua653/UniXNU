#!/usr/bin/env python3
"""Stage audited iPhone27 Metal addon/owner trust without changing Data or boot.

Inputs are local verified artifacts. Output is NOT a flashable image. The
loader/install/capacity integration must separately qualify before enabling
myron-gpu-metal=1. Original Apple modules and signed plugin bytes stay exact.
"""
import argparse, hashlib, json, os, plistlib, struct, uuid, zipfile, zlib
from pathlib import Path
from audit_userspace_artifact import audit, image, require, sha
ORIGINAL_SHA = '095605d6abf4e82545579930d54a3476dfac35f754c504f87b456daa058cb9d4'
ORIGINAL_MODULES = (
 '3d81f304c3bc3c05ed32e729b64788ba245f69302ff6ede8c1272a38a7136ec5',
 '4a9332cd17629a94587fe3899157a397b4b9e0a48adad88f8bdf4b293a953ae9',
)
# Repacking changes the archive digest even when the signed binaries are identical.
# Keep transport pins in one place and check the build and binary identities below.
CONTRACT = json.loads(Path(__file__).with_name('metal-addon-contract.json').read_text())
COMPONENT = CONTRACT['component']
DATA_HELPER = {
    'run': 46138629408,
    'commit': '04e7cd30dfc27121a76da657e8a270df7cce3252',
    'artifact_sha256': CONTRACT['data_helper']['artifact_sha256'],
    'binary_sha256': 'f366e8b64c47e77948ee3b3ff9cd12b4e5946ebe4816095783051692294a0722',
    'cdhash': '3dd19ecadbfdcd0c62772e75ab5a304ae1e91cc3',
    'earlyboot_sha256': 'a55c32fbe93a46f249ef36cd6348d5b2bb22d0236eaab2084af0058f9a03127b',
    'earlyboot_cdhash': '45f55d762e4127e05bb9dbb08ab1938a33a0fd4e',
}


def verify_helper_sources(report):
 expected=json.loads(Path(__file__).with_name('data-helper-sources.json').read_text())
 require(isinstance(report,dict) and report.get('source_sha256')==expected,
         'Data helper contains older or unverified expansion sources; repair startup and rebuild the helper before packaging')

def data_helper(archive):
 raw=Path(archive).read_bytes()
 require(sha(raw)==DATA_HELPER['artifact_sha256'],'Wrong Data helper artifact')
 with zipfile.ZipFile(archive) as z:
  require(set(z.namelist())=={'myron-data-grow','HorizonSetup','build.json','entitlements.plist','earlyboot-entitlements.plist','host-checks.json'},'Data helper inventory')
  verify_helper_sources(json.loads(z.read('build.json')))
  binary=z.read('myron-data-grow');report=image(binary,2,{})
  require(report['sha256']==DATA_HELPER['binary_sha256'] and report['cdhash']==DATA_HELPER['cdhash'],'Data helper signature identity')
  early=z.read('HorizonSetup')
  ent={k:True for k in ('platform-application','com.apple.private.security.no-container',
                      'com.apple.private.security.no-sandbox')}
  early_report=image(early,2,{},identifier='com.apple.HorizonSetup',entitlements=ent)
  require(early_report['sha256']==DATA_HELPER['earlyboot_sha256'] and
          early_report['cdhash']==DATA_HELPER['earlyboot_cdhash'],'Early adapter signature identity')
 return {'addons/myron-data-grow':(0o755,binary),
         'addons/myron-data-earlyboot/HorizonSetup':(0o755,early)}



def modules(data):
 require(len(data)>=8,'Short trust bundle')
 count=struct.unpack_from('<I',data)[0]
 require(0<count<=128 and 4+count*4<=len(data),'Trust bundle count')
 offsets=struct.unpack_from('<'+str(count)+'I',data,4)
 require(offsets[0]==4+4*count and all(a<b for a,b in zip(offsets,offsets[1:])),'Trust offsets')
 out=[]
 for start,end in zip(offsets,(*offsets[1:],len(data))):
  require(start%4==0 and end<=len(data) and end-start>=24,'Trust module bounds')
  block=data[start:end];version,ident,n=struct.unpack_from('<I16sI',block)
  require(version==2 and any(ident) and len(block)==24+24*n,'Trust module shape')
  hashes=[]
  for at in range(24,len(block),24):
   h=block[at:at+20]
   require(1<=block[at+20]<=4 and (not hashes or hashes[-1]<h),'Trust entry order/type')
   hashes.append(h)
  out.append(block)
 require(len({x[4:20] for x in out})==len(out),'Trust UUID collision')
 return out


def owner_trust(original,cdhashes):
 require(sha(original)==ORIGINAL_SHA,'Wrong iPhone12,1/24A446 original trust bundle')
 old=modules(original)
 require(tuple(map(sha,old))==ORIGINAL_MODULES,'Changed original Apple trust modules')
 hashes=sorted(bytes.fromhex(x) for x in cdhashes)
 require(len(hashes)==4 and len(set(hashes))==4 and all(len(x)==20 for x in hashes) and
         bytes.fromhex(DATA_HELPER['cdhash']) in hashes and bytes.fromhex(DATA_HELPER['earlyboot_cdhash']) in hashes,
         'Plugin, Turnip, Data helper and early adapter CDHashes required')
 # HorizonSetup is launched as a system service (type 1) by PID 1. Category
 # zero is not a system-service category in the retained 24A446 AMFI and
 # triggers its rejecting fallback on our Data-backed union. Category 5
 # requires trusted code and the original parent constraint; it is explicitly
 # accepted by the donor's system-service policy. All other entries stay zero.
 entries=b''.join(x+bytes([2,0,5 if x.hex()==DATA_HELPER['earlyboot_cdhash'] else 0,0]) for x in hashes)
 ident=uuid.uuid5(uuid.NAMESPACE_URL,'org.unixnu.myron.24A446.metal-policy:'+entries.hex())
 own=struct.pack('<I16sI',2,ident.bytes,len(hashes))+entries
 blocks=[own,*old];cursor=4+4*len(blocks);offsets=[]
 for block in blocks: offsets.append(cursor);cursor+=len(block)
 out=struct.pack('<I',len(blocks))+struct.pack('<3I',*offsets)+b''.join(blocks)
 require(modules(out)[1:]==old,'Original trust preservation failed')
 verify_owner_policy(out,cdhashes)
 return out


def owner_categories(cdhashes):
 return {h:(5 if h==DATA_HELPER['earlyboot_cdhash'] else 0) for h in sorted(cdhashes)}


def verify_owner_policy(trust,cdhashes):
 blocks=modules(trust)
 require(len(blocks)==3 and tuple(map(sha,blocks[1:]))==ORIGINAL_MODULES,
         'Launch policy requires unchanged original Apple trust modules')
 expected=owner_categories(cdhashes)
 require(len(expected)==4 and DATA_HELPER['earlyboot_cdhash'] in expected,
         'Early boot launch policy identity missing')
 actual={}
 for at in range(24,len(blocks[0]),24):
  h=blocks[0][at:at+20].hex();kind,flags,category,reserved=blocks[0][at+20:at+24]
  require((kind,flags,reserved)==(2,0,0),'Unexpected owner trust type/flags/reserved')
  actual[h]=category
 require(actual==expected,'Wrong owner launch constraint categories; HorizonSetup requires category 5')
 return actual


def addon(files):
 pad=lambda x:x+bytes(-len(x)%8)
 body=b''
 require(bool(files) and len(files)<=4096,'Addon count')
 for name,(mode,data) in sorted(files.items()):
  path=name.encode()+b'\0'
  require(1<len(path)<=160 and '\0' not in name and name.startswith('addons/') and
          all(p not in ('','.','..') for p in name.split('/')) and mode in (0o644,0o755),'Addon path/mode')
  packed=zlib.compress(data,9)
  body+=struct.pack('<IIQQ',len(path),mode,len(data),len(packed))+pad(path)+pad(packed)
 return b'NGPUADD2'+struct.pack('<IIQ',len(files),0,24+len(body))+body


def verified_files(archive,helper_archive,component=None):
 component = COMPONENT if component is None else component
 report=audit(archive,component['artifact_sha256'])
 require(report['source_manifest_sha256']==component.get('source_manifest_sha256'),
         'Component is not bound to the approved resolved Metal sources')
 require(bool(helper_archive),'Pinned Data helper artifact required')
 helper_files=data_helper(helper_archive)
 files={}
 with zipfile.ZipFile(archive) as z:
  base='build/adreno-metal-plugin27/'
  for path,digest in report['addon_files'].items():
   raw=z.read(base+path.removeprefix('addons/'))
   require(sha(raw)==digest,'Component changed after audit')
   files[path]=(0o755 if path.split('/')[-1] in report['images'] else 0o644,raw)
 require(len(files)==5,'Unexpected component bundle')
 # Publication marker is outside the sealed bundle; code signatures unchanged.
 files['addons/NativeAdrenoMetal.publish']=(0o644,b'1\n')
 files.update(helper_files)
 return report,files


def prepare(archive,original_path,out,helper_archive=None,*,component=None):
 component = COMPONENT if component is None else component
 report,files=verified_files(archive,helper_archive or os.environ.get('MYRON_DATA_HELPER_ARTIFACT'),component)
 original=original_path.read_bytes()
 hashes=[x['cdhash'] for x in report['images'].values()]+[DATA_HELPER['cdhash'],DATA_HELPER['earlyboot_cdhash']]
 trust=owner_trust(original,hashes)
 blob=addon(files)
 result=dict(format=1,target='iPhone12,1/24A446',component=component,
  images=report['images'],original_trust_sha256=ORIGINAL_SHA,
  original_modules=list(ORIGINAL_MODULES),original_modules_unchanged=True,
  owner_cdhashes=sorted(hashes),owner_constraint_categories=owner_categories(hashes),data_helper=DATA_HELPER,
  data_helper_sources_sha256=sha(Path(__file__).with_name('data-helper-sources.json').read_bytes()),
  earlyboot_task='restore-datapartition',earlyboot_program='/usr/libexec/HorizonSetup',
  service_cache_modified=False,
  outputs={'gpuaddon.bin':dict(bytes=len(blob),sha256=sha(blob)),
           'kernel.macho.trustcache':dict(bytes=len(trust),sha256=sha(trust))},
  addon_files={p:dict(mode=mode,bytes=len(raw),sha256=sha(raw)) for p,(mode,raw) in files.items()},
  required_plugin_name='NativeAdrenoMetal',required_plugin_class='NativeAdrenoMetalDevice',
  probe_daemon_installed=False,data_seed_modified=False,
  installed=False,boot_capacity_qualified=False,hardware_tested=False,flashable=False)
 out.mkdir(parents=True,exist_ok=False)
 (out/'gpuaddon.bin').write_bytes(blob);(out/'kernel.macho.trustcache').write_bytes(trust)
 (out/'metal-sidecars.json').write_text(json.dumps(result,indent=2)+'\n')
 return result


if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--artifact',type=Path,required=True);p.add_argument('--original-trust',type=Path,required=True)
 p.add_argument('--out',type=Path,required=True);p.add_argument('--data-helper',type=Path)
 a=p.parse_args()
 r=prepare(a.artifact,a.original_trust,a.out,a.data_helper)
 print('PASS: unchanged signed plugin/Turnip, publication marker and owner trust; not installed or flashable')
 print(json.dumps(r['outputs'],indent=2))
