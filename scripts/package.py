import hashlib
import json
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys


def check(*args):
    return subprocess.check_output(args, text=True).strip()


def package(variant, profile):
    source = Path('build/DerivedData/Build/Products/Release-iphoneos/AWAI.app')
    label = f'AWAI-{variant}-{profile}'
    root = Path('build') / label
    phone = root / 'Payload/AWAI.app'
    watch = phone / 'Watch/AWAIWatch.app'
    if phone.exists():
        shutil.rmtree(phone)
    shutil.copytree(source, phone, symlinks=True)
    info = {}
    for app, platform, minos in [(phone,'IOS','26.0'), (watch,'WATCHOS','27.0')]:
        pl = plistlib.loads((app/'Info.plist').read_bytes())
        binary=app/pl['CFBundleExecutable']
        assert check('lipo','-archs',binary)=='arm64'
        build=check('vtool','-show-build',binary)
        assert re.search(r'platform\s+'+platform+r'\b',build),build
        assert re.search(r'minos\s+'+re.escape(minos)+r'\b',build),build
        deps=check('otool','-L',binary)
        if platform=='WATCHOS':
            assert 'libc++' in deps and 'libsqlite3.' not in deps, deps
            assert pl['WKCompanionAppBundleIdentifier']==info['IOS']['bundle']
            assert pl['WKApplication'] and pl['WKRunsIndependentlyOfCompanionApp']
            assert pl.get('NSAppTransportSecurity',{})==({'NSAllowsLocalNetworking':True} if profile=='B' else {})
            assert pl['AWAIVariant']==variant
            assert (app/'awai.sqlite').stat().st_size > 0
            if variant=='engine':
                for name in ('manifest.json','benchmark.json'):
                    assert (app/name).is_file(), name
        info[platform]={'bundle': pl['CFBundleIdentifier'], 'build':build, 'linked':deps}
    target=Path('artifacts') / (label+'.ipa')
    target.unlink(missing_ok=True)
    subprocess.run(['ditto','-c','-k','--norsrc','--keepParent',root/'Payload',target],check=True)
    info['bytes']=target.stat().st_size
    info['sha256']=hashlib.sha256(target.read_bytes()).hexdigest()
    if variant=='probe':
        assert info['bytes'] < 5_000_000,info['bytes']
    target.with_suffix('.sha256').write_text(info['sha256']+'  '+target.name+'\n')
    target.with_suffix('.json').write_text(json.dumps(info,indent=2))
    print(target,info['bytes'],info['sha256'])


if __name__=='__main__':
    package(*sys.argv[1:])
