"""Stage the board and its embedded Mu source snapshot for the 4 GiB, two-CPU profile."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
BASE_SNAPSHOT = 'c81874564a4ff9e09ec6144d8603f05bbda37da32ea3ed6fd88a568108897b32'
PROFILE_SNAPSHOT = 'c326b4327b2da832ba42b66bc79c266ec7f554472e7676d865e77e653dd8bbf7'
BOARD_FILES = (
    'Library/MyronBootManagerLib/MemoryWindow.h',
    'Library/MyronBootManagerLib/BootMemory.c',
    'Library/MyronBootManagerLib/MyronBootManagerLib.c',
    'Library/MyronPlatformSecLib/StockDisplay.c',
)


def stage_menu_firmware(device):
    """Apply the phone's dispatch and framebuffer changes to a freshly staged builder."""
    subprocess.run(['patch', '-s', '--batch', '-F', '0', '-p1', '-i', str(HERE / 'myron-menu-build.patch')],
                   cwd=device, check=True)
    for name in ('myron-menu-dispatch.patch', 'myron-menu-gop.patch'):
        shutil.copyfile(HERE / name, device / name)


def apply(root):
    device = root / 'device/myron27'
    path = device / 'fixtures/firmware-source.json'
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != BASE_SNAPSHOT:
        raise ValueError('Unrecognized myron Mu source snapshot')
    firmware = json.loads(raw)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in BOARD_FILES:
            source = work / name
            source.parent.mkdir(parents=True, exist_ok=True)
            row = firmware['files']['Platforms/Xiaomi/myronPkg/' + name]
            source.write_bytes(row['content'].encode())
        for patch in ('myron-memory-publisher.patch', 'myron-stock-display.patch'):
            subprocess.run(['patch', '-s', '--batch', '-F', '0', '-p1', '-i', str(HERE / patch)],
                           cwd=work, check=True)
        for name in BOARD_FILES:
            content = (work / name).read_bytes()
            row = firmware['files']['Platforms/Xiaomi/myronPkg/' + name]
            row.update(content=content.decode(), sha256=hashlib.sha256(content).hexdigest())
    new_snapshot = (json.dumps(firmware, indent=2) + '\n').encode()
    if hashlib.sha256(new_snapshot).hexdigest() != PROFILE_SNAPSHOT:
        raise ValueError('Myron 4 GiB firmware snapshot differs from reviewed sources')
    subprocess.run(['patch', '-s', '-F', '0', '-p1', '-i', str(HERE / 'myron-compute-profile.patch')],
                   cwd=root, check=True)
    subprocess.run(['patch', '-s', '-F', '0', '-p1', '-i', str(HERE / 'myron-boot-stall.patch')],
                   cwd=root, check=True)
    subprocess.run(['patch', '-s', '-F', '0', '-p1', '-i', str(HERE / 'myron-scanout-handoff.patch')],
                   cwd=root, check=True)
    subprocess.run(['patch', '-s', '-F', '0', '-p1', '-i', str(HERE / 'myron-smp-irq.patch')],
                   cwd=root, check=True)
    subprocess.run(['patch', '-s', '-F', '0', '-p1', '-i', str(HERE / 'myron-cpu-wake.patch')],
                   cwd=root, check=True)
    subprocess.run(['patch', '-s', '-F', '0', '-p1', '-i', str(HERE / 'myron-firmware-logo.patch')],
                   cwd=root, check=True)
    subprocess.run(['patch', '-s', '-F', '0', '-p1', '-i', str(HERE / 'myron-logo-handoff.patch')],
                   cwd=root, check=True)
    stage_menu_firmware(device)
    # The userland pass reconstructs sources in the same native build directory.
    shutil.copyfile(HERE / 'myron_cpu_menu.py', device / 'myron_cpu_menu.py')
    kernel_patches = device / 'patches/xnu'
    cpu_patch = HERE / 'myron-cpu-boot-stage.patch'
    shutil.copyfile(cpu_patch, kernel_patches / cpu_patch.name)
    with (kernel_patches / 'series').open('a') as series:
        series.write(cpu_patch.name + '\n')
    path.write_bytes(new_snapshot)
