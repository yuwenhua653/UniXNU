#!/usr/bin/env python3
"""Reuse the byte-identical first persistent Data seed; never reseed an install."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct

RUN = '45074791666'
COMMIT = 'c2df8b8c2b93878b0f159821e6da1a7df18ab59d'
TRANSPORT = '528d1c330b73d799ef1b6fa49c4b46d4d4ad69b8537e6acec617468c45568611'
LOGICAL = '6834ba25bba6e94b5d646538f6548a95abeaa2d30a8af13b8238031e7997b94a'
BYTES = 1073741824
BOOT_HASHES = {'dd9676f5ff641e11f6ddbfdb3be7d48512e14cb90cf23720c196b299187e6e9d',
               'cdbdcab96330a8143d332f18cec9229fdaea0686b742daeefaca0f9692aea962'}

def require(ok, message):
    if not ok: raise ValueError(message)

def save_seed(payload, output):
    require(hashlib.sha256(payload).hexdigest() == TRANSPORT, 'Retained Data seed differs')
    Path(output).write_bytes(payload)

def copy_retained_seed(seed_file, output, *, run_id, source_commit):
    # These artifacts predate producer.json. The selector checks the workflow
    # and commit, and download-artifact binds the artifact ID to that run.
    require(run_id and run_id > 0 and re.fullmatch(r'[0-9a-f]{40}', source_commit or ''),
            'Expected the selected seed artifact run and commit')
    source = Path(seed_file)
    require(source.name == 'retained-data.dbr' and source.is_file() and not source.is_symlink(),
            'Expected a regular retained-data.dbr artifact')
    save_seed(source.read_bytes(), output)

def extract(boot, manifest, output, *, run_id=None, source_commit=None):
    """Accept an original pinned boot or a native package bound to the selected CI run."""
    raw=Path(boot).read_bytes()
    boot_hash = hashlib.sha256(raw).hexdigest()
    from_ci = run_id is not None or source_commit is not None
    if not from_ci:
        require(boot_hash in BOOT_HASHES, 'Wrong retained-seed boot image')
    manifest = Path(manifest)
    manifest_bytes = manifest.read_bytes()
    d = json.loads(manifest_bytes)
    r=d['image_reports']['root-startup.img']
    if from_ci:
        require(run_id and source_commit, 'Both the source run and commit are required')
        producer = json.loads(manifest.with_name('producer.json').read_bytes())
        require(producer['run_id'] == str(run_id) and producer['source_commit'] == source_commit,
                'Native producer does not match the selected run and commit')
        require(producer['manifest_sha256'] == hashlib.sha256(manifest_bytes).hexdigest(),
                'Native deployment manifest digest mismatch')
        require(producer['boot_sha256'] == boot_hash == r['sha256'] and
                d['files']['root-startup.img'] == dict(bytes=len(raw), sha256=boot_hash),
                'Native boot image identity mismatch')
        require(d['device'] == 'myron' and d['partition'] == 'unixnu' and d['device_bound'] is True
                and r['android_header_version'] == 4 and raw.startswith(b'ANDROID!')
                and 0 < r['fat_offset'] <= len(raw) - 512, 'Unexpected native boot format or target')
        require(r['embedded_files']['EFI/UniXNU/Payloads/scratch-data.img'] == TRANSPORT,
                'Native manifest declares a different retained Data seed')
    f=raw[r['fat_offset']:]
    require(hashlib.sha256(f).hexdigest()==r['payload_sha256'], 'FAT payload mismatch')
    u16=lambda o:struct.unpack_from('<H',f,o)[0]
    u32=lambda o:struct.unpack_from('<I',f,o)[0]
    bs=u16(11);cs=f[13]*bs;fb=u16(14)*bs;db=(u16(14)+f[16]*u32(36))*bs
    require(f[82:90]==b'FAT32   ' and bs==512, 'Unexpected FAT layout')
    def chain(cl):
        result=[];seen=set()
        while 2<=cl<0xffffff8:
            require(cl not in seen and fb+cl*4+4<=db, 'Invalid FAT chain')
            seen.add(cl);off=db+(cl-2)*cs
            require(off+cs<=len(f), 'FAT extent outside image')
            result.append(f[off:off+cs]);cl=u32(fb+cl*4)&0xfffffff
        require(cl>=0xffffff8, 'Truncated FAT chain')
        return b''.join(result)
    cl=u32(44)
    for part in ('EFI','UniXNU','Payloads','scratch-data.img'):
        found=[];lf={};data=chain(cl)
        for off in range(0,len(data),32):
            e=data[off:off+32]
            if e[0]==0:break
            if e[0]==229:lf={};continue
            if e[11]==15:
                lf[e[0]&31]=(e[1:11]+e[14:26]+e[28:32]).decode('utf-16le');continue
            short=e[:8].decode().strip();ext=e[8:11].decode().strip()
            name=''.join(lf[k] for k in sorted(lf)).split('\0')[0].rstrip('\uffff') if lf else short+('.'+ext if ext else '')
            lf={}
            if name.lower()==part.lower():found.append(((struct.unpack_from('<H',e,20)[0]<<16)|struct.unpack_from('<H',e,26)[0],struct.unpack_from('<I',e,28)[0]))
        require(len(found)==1, 'Missing/ambiguous seed path')
        cl,size=found[0]
    save_seed(chain(cl)[:size], output)

def unpack(seed, raw):
    import data_seed
    report=data_seed.inspect_seed(seed)
    require(report['transport_sha256']==TRANSPORT and report['logical_sha256']==LOGICAL and
            report['logical_bytes']==BYTES and report['encoding']=='packed', 'Refusing foreign persistent Data seed')
    with Path(seed).open('rb') as src, Path(raw).open('xb') as dst:
        header=src.read(32);count=struct.unpack_from('<Q',header,24)[0]
        entries=[struct.unpack('<QQ',src.read(16)) for _ in range(count)]
        dst.truncate(BYTES)
        for offset,length in entries:
            dst.seek(offset)
            while length:
                block=src.read(min(length,1024*1024));require(block,'Truncated seed')
                dst.write(block);length-=len(block)
    require(data_seed.sha(raw)==LOGICAL, 'Unpacked Data hash mismatch')
    return report

def reuse(seed, output):
    import prepare_data_volume as volume
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    raw=output/'data.cdr';packed=output/'data.dbr'
    encoded=unpack(seed,raw)
    shutil.copyfile(seed,packed)
    with volume.attached(raw,output/'read-mount',True) as mounted:
        volume.run('diskutil','verifyVolume',mounted['device'])
        uuid=mounted['uuid'];free=shutil.disk_usage(mounted['path']).free
    require(volume.sha(raw)==LOGICAL, 'Readonly APFS check changed retained seed')
    report=dict(format=1,volume_uuid=uuid,seed_path=str(packed),raw_path=str(raw),
                initial_free_bytes=free,filesystem='apfs',raw_reopened_readonly=True,
                filesystem_verified=True,**encoded,runtime_qualified=False,persistent=False,
                phone_written=False,reused_from_run=RUN,reused_from_commit=COMMIT)
    (output/'volume.json').write_text(json.dumps(report,indent=2)+'\n')
    return report

def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--boot', type=Path)
    source.add_argument('--seed-file', type=Path)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--run-id', type=int)
    parser.add_argument('--source-commit')
    args = parser.parse_args(argv)
    if (args.boot is None) != (args.manifest is None):
        parser.error('--boot and --manifest must be supplied together')
    if args.seed_file is not None:
        copy_retained_seed(args.seed_file, args.out, run_id=args.run_id, source_commit=args.source_commit)
    else:
        extract(args.boot, args.manifest, args.out, run_id=args.run_id, source_commit=args.source_commit)
    print('PASS: retained Data seed '+TRANSPORT)

if __name__ == '__main__':
    main()
