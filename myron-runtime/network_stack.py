"""Keep the donor's IONetworkStack matching rule and its driver in the myron fileset."""
import hashlib
import json
from pathlib import Path
import plistlib
import sys


NETWORK_FAMILY = 'com.apple.iokit.IONetworkingFamily'


def install_bindings(fixture):
    """Add the reviewed IONetworkingFamily imports to all three native links."""
    extra = json.loads(Path(__file__).with_name('network-24A446-bindings.json').read_text())
    record = json.loads(fixture.read_text())
    if extra['inputs'] != record['inputs']:
        raise ValueError('Networking bindings and base fixture target different kernels')
    addresses = {int(row['original'], 16) for kind in ('functions', 'data') for row in record[kind]}
    names = {row['native_symbol'] for row in record['functions']}
    for row in extra['functions']:
        address = int(row['original'], 16)
        name = row['native_symbol']
        if address in addresses or name in names:
            raise ValueError(f'Conflicting networking binding for {name} at {address:#x}')
        addresses.add(address)
        names.add(name)
        record['functions'].append(row)
    # The normal fixture verifier checks the donor bytes and the native symbol
    # boundaries. XnuPrelink hashes the merged file when deciding map reuse.
    fixture.write_text(json.dumps(record, indent=2) + '\n')


def stack_rule(records, members):
    matches = []
    for entry in records:
        publisher = entry['CFBundleIdentifier']
        for name, rule in entry.get('IOKitPersonalities', {}).items():
            if rule.get('IOClass') != 'IONetworkStack':
                continue
            executable = rule.get('CFBundleIdentifier', publisher)
            if executable != NETWORK_FAMILY or executable not in members:
                raise ValueError('IONetworkStack matching rule has no networking family executable')
            if not rule.get('IOProviderClass'):
                raise ValueError('IONetworkStack matching rule has no provider')
            matches.append(dict(publisher=publisher, executable=executable, name=name,
                                provider=rule['IOProviderClass'],
                                personality_sha256=hashlib.sha256(plistlib.dumps(rule)).hexdigest()))
    if len(matches) != 1:
        raise ValueError(f'Expected one IONetworkStack matching rule, found {len(matches)}')
    return matches[0]


def inspect_stack(path, tool):
    sys.path.insert(0, str(tool))
    try:
        from kc_image import Image
        from fileset_emit import prelink_info
    finally:
        sys.path.pop(0)
    image = Image(Path(path).read_bytes())
    records = prelink_info(image)[1]['_PrelinkInfoDictionary']
    rule = stack_rule(records, image.entries)
    driver = Image(image.data, image.entries[rule['executable']][1])
    code = [section for section in driver.sections
            if section['name'] == '__text' and section['segment'] in ('__TEXT', '__TEXT_EXEC')
            and section['size'] > 0]
    if not code:
        raise ValueError('IONetworkStack driver has no executable text section')
    for section in code:
        offset = driver.offset(section['va'], section['size'])
        if offset + section['size'] > len(image.data):
            raise ValueError('Truncated IONetworkStack driver text')
    return rule


def include_stack(path, tool, roots):
    # The prelinker drops IOKitPersonalities on dependency-only entries.
    # Some matching rules are published by a separate codeless bundle.
    rule = inspect_stack(path, tool)
    for bundle in (rule['executable'], rule['publisher']):
        if bundle not in roots:
            roots.append(bundle)
    return rule


def verify_stack(path, tool, donor_rule):
    actual = inspect_stack(path, tool)
    if actual != donor_rule:
        raise ValueError('Prelinked IONetworkStack matching rule differs from the original iPhone kernelcache')
    return actual
