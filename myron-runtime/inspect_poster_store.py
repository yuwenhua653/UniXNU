"""Read the committed myron Data volume from recovery and summarize only PosterBoard diagnostics."""
import argparse
import bisect
import datetime
import functools
import hashlib
import json
from pathlib import Path
import shutil
import struct
import sys
import zlib

B = 4096
ORIGINAL = 262144
GROWN = 4194304
DB = 'PBFPosterExtensionDataStoreSQLiteDatabase.sqlite3'


def check(ok, message):
    if not ok:
        raise ValueError(message)


def u32(buf, at):
    return struct.unpack_from('<I', buf, at)[0]


def u64(buf, at):
    return struct.unpack_from('<Q', buf, at)[0]


class Seed:
    def __init__(self, boot, manifest):
        image = boot.read_bytes()
        expected = manifest['files']['root-startup.img']
        check(len(image) == expected['bytes'] and hashlib.sha256(image).hexdigest() == expected['sha256'],
              'Boot image differs from deployment')
        hashes = manifest['image_reports']['root-startup.img']['embedded_files']
        wanted = hashes['EFI/UniXNU/Payloads/scratch-data.img']
        magic = struct.pack('<8sII', b'DBRDISK1', 1, B)
        ix = image.find(magic)
        while ix != -1:
            if ix + 32 <= len(image):
                size, count = struct.unpack_from('<QQ', image, ix + 16)
                end = ix + 32 + count * 16
                if size == ORIGINAL * B and 0 < count <= ORIGINAL and end <= len(image):
                    spans = list(struct.iter_unpack('<QQ', image[ix+32:end]))
                    stop = end + sum(n for _, n in spans)
                    if stop <= len(image) and hashlib.sha256(memoryview(image)[ix:stop]).hexdigest() == wanted:
                        break
            ix = image.find(magic, ix + len(magic))
        check(ix != -1, 'Cannot locate the verified sparse Data seed in this boot package')
        self.spans = []
        self.starts = []
        self.image = image
        digest = hashlib.sha256()
        zeros = bytes(1024 * 1024)
        pos = 0
        def gap(n):
            while n > 0:
                take = min(n, len(zeros))
                digest.update(memoryview(zeros)[:take])
                n -= take
        for start, n in spans:
            check(pos <= start and n > 0 and start+n <= size, 'Invalid seed extent')
            gap(start-pos)
            digest.update(memoryview(image)[end:end+n])
            self.starts.append(start)
            self.spans.append((start, start+n, end))
            end += n
            pos = start+n
        gap(size-pos)
        self.digest = digest.digest()

    def page(self, index):
        start = index*B
        result = bytearray(B)
        i = max(0, bisect.bisect_right(self.starts, start)-1)
        while i < len(self.spans):
            lo, hi, origin = self.spans[i]
            if lo >= start+B:
                break
            a, b = max(start,lo), min(start+B,hi)
            if b > a:
                result[a-start:b-start] = self.image[origin+a-lo:origin+b-lo]
            i += 1
        return bytes(result)


class Volume:
    def __init__(self, device, manifest, seed, reader):
        self.device, self.seed = device, seed
        reader.window(manifest)
        self.layout = device.layout()
        check(self.layout[0] == manifest['layout'], 'Device GPT differs from this package')
        g = manifest['geometry']
        original = g['last']+1-g['reserveBlocks']-(2+ORIGINAL//32768+ORIGINAL)
        length = 2+GROWN//32768+GROWN
        self.first = original-length
        root_end = g['first']+(manifest['files']['root-container.raw']['bytes']+B-1)//B
        check(self.first >= root_end+1024, 'Expanded Data overlaps the root guard')
        marker = device.read(self.first, 1)
        check(len(marker) == B and marker[:8] == b'MYRDATA1' and
              struct.unpack_from('<IIQQ', marker, 8) == (1,2,self.first,length) and
              u32(marker,32) == zlib.crc32(marker[:32]), 'No committed 16 GiB Data marker')
        header = device.read(self.first+1,1)
        check(len(header) == B and header[:8] == b'SHNGDATA' and
              struct.unpack_from('<IIQ',header,8) == (1,64,GROWN) and
              header[24:56] == seed.digest and u32(header,60) == zlib.crc32(header[:60]),
              'Selected Data overlay does not match this boot seed')
        self.marker, self.header = marker, header
        self.bits = device.read(self.first+2,GROWN//32768)
        check(len(self.bits) == GROWN//8, 'Short overlay bitmap')
        self.data = self.first+2+GROWN//32768

    def present(self, i):
        return (self.bits[i>>3] >> (i&7)) & 1

    def pages(self, i, count):
        check(0 <= i < GROWN and 1 <= count <= GROWN-i, 'APFS extent outside expanded Data')
        end = i+count
        while i < end:
            if not self.present(i):
                yield self.seed.page(i)
                i += 1
                continue
            n = 1
            while n < min(128,end-i) and self.present(i+n):
                n += 1
            packet = self.device.read(self.data+i,n)
            check(len(packet) == n*B, 'Short Data read in recovery')
            for j in range(n):
                yield packet[j*B:(j+1)*B]
            i += n

    def finished(self):
        dev = self.device
        check(self.marker == dev.read(self.first,1) and self.header == dev.read(self.first+1,1)
              and self.bits == dev.read(self.first+2,GROWN//32768) and self.layout == dev.layout(),
              'Device or active overlay changed during inspection')


def checked(raw):
    check(len(raw) == B, 'Short APFS object')
    words = struct.iter_unpack('<I', raw[8:])
    sums = total = 0
    for word, in words:
        sums += word
        total += sums
    mod = 0xffffffff
    a = mod-(sums+total)%mod
    check(struct.unpack_from('<II',raw) == (a, mod-(sums+a)%mod), 'APFS object checksum failed')
    return raw


class Filesystem:
    def __init__(self, vol):
        self.vol = vol
        base = self.block(0)
        check(base[32:36] == b'NXSB' and u32(base,36) == B, 'Unsupported APFS container')
        self.blocks = u64(base,40)
        count, start = u32(base,104), u64(base,112)
        check(0 < self.blocks <= GROWN and 0 < count <= 4096 and start+count <= self.blocks,
              'Unsupported APFS checkpoint descriptors')
        latest = base
        for blob in vol.pages(start,count):
            if blob[32:36] != b'NXSB' or blob[72:88] != base[72:88]:
                continue
            try:
                checked(blob)
            except ValueError:
                continue
            if u64(blob,16) > u64(latest,16):
                latest = blob
        self.blocks = u64(latest,40)
        check(0 < self.blocks <= GROWN, 'Invalid checkpoint block count')
        self.xid = u64(latest,16)
        maxvol = u32(latest,180)
        check(0 < maxvol <= 100, 'Invalid filesystem table')
        ids = [u64(latest,184+8*i) for i in range(maxvol) if u64(latest,184+8*i)]
        check(len(ids) == 1, 'Expected the single myron Data filesystem')
        vsb = self.block(self.resolve(u64(latest,160),ids[0]))
        check(vsb[32:36] == b'APSB', 'Invalid APFS volume')
        self.map = u64(vsb,128)
        self.root = self.resolve(self.map,u64(vsb,136))

    @functools.lru_cache(maxsize=4096)
    def block(self, index):
        check(0 <= index < getattr(self,'blocks',GROWN), 'Bad block address')
        return checked(next(self.vol.pages(index,1)))

    def group(self, root, wanted, tree_map=0, depth=0):
        check(depth < 16, 'APFS tree exceeds depth limit')
        buf = self.block(root)
        check(u32(buf,24)&0xffff in (2,3), 'Invalid B-tree node')
        flags, level, count, off, span = struct.unpack_from('<HHIHH',buf,32)
        fixed = bool(flags&4)
        end = B-(40 if flags&1 else 0)
        toc = 56+off
        base = toc+span
        stride = 4 if fixed else 8
        check(toc+count*stride <= base <= end, 'Invalid node table bounds')
        rows = []
        for i in range(count):
            if fixed:
                ko, vo = struct.unpack_from('<HH',buf,toc+i*stride)
                kl, vl = 16, (8 if level else 16)
            else:
                ko, kl, vo, vl = struct.unpack_from('<4H',buf,toc+i*stride)
            check(kl>=8 and base+ko+kl<=end and vl<=vo<=end-base, 'Invalid APFS record')
            k,v = buf[base+ko:base+ko+kl],buf[end-vo:end-vo+vl]
            oid = u64(k,0)
            rows.append((oid&((1<<60)-1) if tree_map else oid,k,v))
        for i,(oid,k,v) in enumerate(rows):
            if not level:
                if oid==wanted:
                    yield k,v
            elif oid<=wanted and (i+1==len(rows) or rows[i+1][0]>=wanted):
                child = u64(v,0)
                block = self.resolve(tree_map,child) if tree_map else child
                yield from self.group(block,wanted,tree_map,depth+1)

    @functools.lru_cache(maxsize=16384)
    def resolve(self, omap, oid):
        header = self.block(omap)
        check(u32(header,24)&0xffff == 11, 'Invalid object map')
        candidates = [(u64(k,8),v) for k,v in self.group(u64(header,48),oid) if u64(k,8)<=self.xid]
        check(candidates, 'Object missing from active checkpoint')
        _,v = max(candidates,key=lambda item:item[0])
        check(not (u32(v,0)&1), 'Deleted object in active checkpoint')
        return u64(v,8)

    @functools.lru_cache(maxsize=2048)
    def rows(self, oid):
        return tuple(self.group(self.root,oid,self.map))

    def children(self, oid):
        result = {}
        if not oid:
            return result
        for k,v in self.rows(oid):
            if u64(k,0)>>60 != 9:
                continue
            if len(k)>=12 and len(k)-12==(u32(k,8)&0x3ff):
                name = k[12:]
            else:
                check(len(k)>=10 and len(k)-10==struct.unpack_from('<H',k,8)[0], 'Invalid directory key')
                name = k[10:]
            result[name.rstrip(b'\0').decode('utf-8','replace')] = u64(v,0)
        return result

    def path(self, parts, oid=2):
        for part in parts.split('/'):
            oid = self.children(oid).get(part)
            if not oid:
                return None
        return oid

    def inode(self, oid):
        values = [v for k,v in self.rows(oid) if u64(k,0)>>60==3]
        check(len(values)==1 and len(values[0])>=92,'Missing inode')
        return values[0]

    def prefix(self, oid, limit):
        """Read only plaintext file extents. Do not decode encrypted or compressed files."""
        inode=self.inode(oid)
        fields=self.rows(oid)
        if any(u64(k,0)>>60==4 and k[10:].rstrip(b'\0')==b'com.apple.decmpfs' for k,v in fields):
            return None
        if len(inode)<96:
            return None
        n=struct.unpack_from('<H',inode,92)[0]
        data=96+4*n
        if data>len(inode):
            return None
        length=None
        for j in range(n):
            typ,_,sz=struct.unpack_from('<BBH',inode,96+4*j)
            check(data+sz<=len(inode),'Invalid inode extra field')
            if typ==8 and sz>=8:
                length=u64(inode,data)
            data+=(sz+7)&~7
        if length is None:
            return None
        want=min(limit,length)
        result=bytearray(want)
        stream=u64(inode,8) or oid
        for k,v in self.rows(stream):
            if u64(k,0)>>60!=8:
                continue
            pos=u64(k,8)
            if pos>=want:
                continue
            size=u64(v,0)&((1<<56)-1)
            block=u64(v,8)
            if u64(v,16):
                return None
            if not block:
                continue
            take=min(want-pos,size)
            if not take:
                continue
            count=(take+B-1)//B
            check(block+count<=self.blocks, 'File extent outside APFS')
            result[pos:pos+take]=b''.join(self.vol.pages(block,count))[:take]
        return bytes(result),length


def folder_state(fs, ino):
    v=fs.inode(ino)
    return dict(uid=u32(v,72),gid=u32(v,76),mode=format(struct.unpack_from('<H',v,80)[0]&0o7777,'04o'),
                protection_class=u32(v,60))


def store_report(fs):
    root=fs.path('mobile/Containers/Data/Application')
    check(root, 'Mobile application container directory missing')
    out=[]
    for container in fs.children(root).values():
        store=fs.path('Library/Application Support/PRBPosterExtensionDataStore',container)
        if not store:
            continue
        versions=fs.children(store)
        for name in sorted((k for k in versions if k.isascii() and k.isdigit() and len(k)<=10),key=int)[-8:]:
            children=fs.children(versions[name])
            row={'version':int(name),'directory':folder_state(fs,versions[name]),
                 'Extensions':folder_state(fs,children['Extensions']) if 'Extensions' in children else None,
                 'GalleryCache':folder_state(fs,children['GalleryCache']) if 'GalleryCache' in children else None,
                 'database_exists':DB in children,
                 'sidecars':{suffix:DB+suffix in children for suffix in ('-wal','-shm','-journal')}}
            if DB in children:
                row['database']=folder_state(fs,children[DB])
                head=fs.prefix(children[DB],100)
                if head is not None:
                    b,length=head
                    row['database_bytes']=length
                    row['sqlite3_header']=b[:16]==b'SQLite format 3\0'
                    if row['sqlite3_header'] and len(b)>=100:
                        row['sqlite_user_version']=int.from_bytes(b[60:64],'big')
                else:
                    row['sqlite3_header']='unavailable'
            out.append(row)
    return out


def crash_report(fs):
    out=[]
    roots=('mobile/Library/Logs/CrashReporter','root/Library/Logs/CrashReporter',
           'mobile/Library/Logs/DiagnosticReports')
    found={}
    for path in roots:
        top=fs.path(path)
        if not top:
            continue
        children=fs.children(top)
        for group in (children,fs.children(children.get('Retired'))):
            for name,oid in group.items():
                for proc in ('PosterBoard','Preferences','configd'):
                    if name.endswith('.ips') and name.startswith((proc+'-',proc+'.')):
                        found[(proc,oid)]=u64(fs.inode(oid),24)
    for proc in ('PosterBoard','Preferences','configd'):
        ids=sorted(((time,oid) for (p,oid),time in found.items() if p==proc),reverse=True)[:2]
        for _,oid in ids:
            report={'process':proc}
            snapshot=fs.prefix(oid,2*1024*1024)
            if snapshot is None:
                report['status']='no readable plain extent'
            else:
                blob,length=snapshot
                if len(blob)<length:
                    report['status']='report exceeds size limit'
                else:
                    try:
                        decoder=json.JSONDecoder()
                        txt=blob.decode('utf-8-sig').strip()
                        obj,end=decoder.raw_decode(txt)
                        tail=txt[end:].lstrip()
                        if tail:
                            obj,_=decoder.raw_decode(tail)
                        check(isinstance(obj,dict),'Invalid crash JSON')
                    except (ValueError,UnicodeError):
                        report['status']='unrecognized report format'
                    else:
                        report['status']='parsed'
                        for k in ('captureTime','exception','termination'):
                            v=obj.get(k)
                            if k=='captureTime' and isinstance(v,str):
                                report[k]=v[:50]
                            if isinstance(v,dict):
                                report[k]={i:v[i] for i in ('type','signal','codes','namespace','code','indicator')
                                           if isinstance(v.get(i),(int,str)) and len(str(v[i]))<180}
                        # Keep only system diagnostic text mentioning database setup, plus error codes.
                        import re
                        text=json.dumps(obj.get('asi',{}),ensure_ascii=False)
                        report['database_errors']=re.findall(r'(?:SQLITE_[A-Z_]+|(?:NSSQLiteErrorDomain|NSCocoaErrorDomain|NSPOSIXErrorDomain|SQLite(?: error)?)[ "\x27:=,A-Za-z]*?[-]?\d+)',text,re.I)[:12]
            out.append(report)
    return out


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--package',type=Path,help='Extracted #226 boot package')
    p.add_argument('--out',type=Path)
    a=p.parse_args()
    name='myron-ios27-continuous-47121090695'
    homes=[a.package] if a.package else [Path.cwd(),Path.cwd().parent,Path(__file__).resolve().parent,
                                          Path.home()/'Downloads'/name]
    package=next((d for d in homes if (d/'log-capture-47121090695/myron_read_log.py').is_file()),None)
    check(package is not None,'Extract package #226 first or supply --package PATH')
    package=package.resolve()
    capture=package/'log-capture-47121090695'
    boot=package/'continuous-boot-47121090695'
    a.out=a.out or package/('myron-poster-state-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'.json')
    check(not a.out.exists(),'Output already exists')
    m=json.loads((capture/'deployment.json').read_text())
    check(m==json.loads((boot/'deployment.json').read_text()),'Boot and log package differ')
    check(m['continuous_boot']['source_commit']=='c22be378d0fdde74406b23c304b16fda65661e29','Require verified #226')
    integrity=json.loads((capture/'persistent-log.json').read_text())
    check(integrity['source_commit']==m['continuous_boot']['source_commit'],'Log reader version mismatch')
    for filename in ('myron_read_log.py','device_layout.py'):
        check(hashlib.sha256((capture/filename).read_bytes()).hexdigest()==integrity['files'][filename],
              'Log reader file differs from package')
    sys.path.insert(0,str(capture))
    import myron_read_log
    adb=shutil.which('adb')
    if not adb:
        tools=Path.home()/'platform-tools-latest-windows/platform-tools/adb.exe'
        adb=str(tools) if tools.is_file() else None
    check(adb,'adb not found')
    print('Checking recovery and the Data seed from package #226...',flush=True)
    seed=Seed(boot/'root-startup.img',m)
    volume=Volume(myron_read_log.Recovery(adb),m,seed,myron_read_log)
    fs=Filesystem(volume)
    print('Checking PosterBoard directories and SQLite header...',flush=True)
    rows=store_report(fs)
    print('Reading selected system crash summaries...',flush=True)
    reports=crash_report(fs)
    volume.finished()
    result={'format':1,'device_writes':0,'checkpoint':fs.xid,'volume_blocks':fs.blocks,
            'stores':rows,'crashes':reports}
    with a.out.open('x',encoding='utf-8') as f:
        json.dump(result,f,indent=2,ensure_ascii=False)
    print('Report:',a.out.resolve(),flush=True)


if __name__=='__main__':
    main()
