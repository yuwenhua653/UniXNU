# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the Myron WCN7860 objects with this kernel's own C and C++ recipes."""
import json
from pathlib import Path
import subprocess

# Do not pick up old platform adapters or build a partial radio stack.
PEACH = ('Apple80211', 'Ce', 'Htc', 'Htt', 'MhiFirmware', 'MhiHost', 'Net',
         'Rsn', 'Rx', 'Srng', 'Station', 'Tx', 'Wlfw', 'Wmi')
CTOR = '__GLOBAL__sub_I_MyronWlanHost.cpp'
KEEP = ('_myron_wlan_start', '_myron_wlan_report', '_myron_wlan_worker',
        '_myron_wlan_state_init', '_myron_wlan_bss', '_peach_wlan_publish',
        '_peach_net_init', '_peach_net_attach', '_peach_apple80211_ioctl',
        '_myron_wlan_classes', CTOR)


def compile_wlan(tree, here, out, builder, target, env, record):
    """Called from compile_gpu with the staged wlan directory and GPU out/wlan."""
    from build_ufs_dormant import require, sha, macho, initializers
    from display_build import check_object_imports
    from root_runtime import kernel_c_command

    out.mkdir(parents=True, exist_ok=True)
    vendor = here/'vendor/wcn7860'
    smmu = out.parent/'source/ArmSmmu4K'
    require((smmu/'ArmSmmu4KStreams.h').is_file(), 'Missing GPU ArmSmmu4K stream API')
    xnu = tree/'.cache/xnu-work'
    recipe = tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/bsd_init.o.json'
    bsd = json.loads(recipe.read_text().strip().rstrip(','))
    require((Path(bsd['directory'])/bsd['file']).resolve() == (xnu/'bsd/kern/bsd_init.c').resolve(),
            'WLAN needs the prepared BSD kernel recipe')
    includes = [x for p in (here, vendor, smmu, xnu/'osfmk', xnu/'bsd') for x in ('-I', str(p))]
    objcopy = Path(subprocess.check_output(['brew', '--prefix', 'llvm'], text=True).strip())/'bin/llvm-objcopy'

    # Keep the direct reference separate from the compiler-generated function.
    # Only prepareRadio calls it, between preModLoad and postModLoad.
    init = out/'MyronWlanInit.c'
    init.write_text('extern void myron_wlan_ctor(void) __asm__("' + CTOR + '");\n'
                    'void myron_wlan_classes(void);\n'
                    'void myron_wlan_classes(void) { myron_wlan_ctor(); }\n')
    host = here/'MyronWlanHost.cpp'
    sources = [host, init, here/'myron_wifi.c', *(vendor/('Peach'+stem+'.c') for stem in PEACH)]
    objects, evidence, failures = [], [], []
    exports = set()

    def inspect(obj):
        raw = obj.read_bytes()
        target.check_object(raw, obj.name)
        info = macho(raw, 1)
        check_object_imports(info)
        return info

    def compile_one(src):
        obj = out/(src.stem+'.o')
        if src == host:
            rec = record
            cmd = builder.compile_command(rec, src, obj, includes,
                ['-Wno-overloaded-virtual'])
        else:
            rec = bsd
            cmd = kernel_c_command(rec, src, obj, includes)
            # Imported C uses different diagnostic conventions. Keep prototype,
            # conversion and return type errors fatal even for the vendor units.
            cmd += ['-mgeneral-regs-only', '-Wno-error', '-Werror=implicit-function-declaration',
                    '-Werror=incompatible-pointer-types', '-Werror=int-conversion', '-Werror=return-type']
        (out/(src.stem+'-command.json')).write_text(json.dumps(list(map(str, cmd)), indent=2)+'\n')
        log = out/(src.stem+'-compile.log')
        with log.open('w') as stream:
            result = subprocess.run(cmd, cwd=rec['directory'], env=env,
                                    stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode:
            raise ValueError('compiler exited %d\n%s' % (result.returncode, log.read_text(errors='replace')[-6000:]))
        info = inspect(obj)
        sections = initializers(info)
        if src == host:
            require(sections and CTOR in info['defined'], 'Missing WLAN class initializer')
            require('_myron_wlan_classes' in info['undefined'], 'WLAN host does not call the late initializer')
            late = out/(src.stem+'.late.o')
            subprocess.run([objcopy, *('--remove-section='+s['segment']+','+s['name'] for s in sections),
                            '--globalize-symbol='+CTOR, obj, late], env=env, check=True)
            obj = late
            info = inspect(obj)
            require(CTOR in info['external_defined'], 'WLAN class initializer is not externally visible')
        elif src == init:
            require(CTOR in info['undefined'], 'Missing WLAN constructor call')
        require(not initializers(info), 'Automatic WLAN initializer remains in '+obj.name)
        exports.update(info['external_defined'])
        objects.append(obj)
        evidence.append(dict(source=src.name, source_sha256=sha(src), object_sha256=sha(obj)))

    for src in sources:
        try:
            compile_one(src)
        except (ValueError, OSError, subprocess.SubprocessError, SystemExit) as exc:
            failures.append(dict(source=src.name, error=str(exc)))
    if not failures:
        missing = sorted(set(KEEP)-exports)
        if missing:
            failures.append(dict(source='WLAN', error='Missing providers: '+', '.join(missing)))
    report = dict(objects=evidence, failures=failures, native_objects_compiled=not failures,
                  hardware_tested=False, late_initializers=[CTOR] if CTOR in exports else [])
    (out/'wlan-build.json').write_text(json.dumps(report, indent=2)+'\n')
    require(not failures, 'WLAN build failed\n'+'\n'.join(f["source"]+': '+f["error"] for f in failures))
    return objects, KEEP, report
