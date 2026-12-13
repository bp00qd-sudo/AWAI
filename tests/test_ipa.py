"""Exercise the offline IPA checks using only private, temporary fixtures."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import plistlib
import struct
import tempfile
import unittest
import zipfile

from knowledge.build import build
from tools import verify_ipa as checker

ROOT = Path(__file__).resolve().parents[1]
SHA = 'abc1234' + '0'*33
WATCH = checker.WATCH


def macho(platform, minimum):
    name = b'/usr/lib/libc++.1.dylib\0'
    length = (24+len(name)+7)//8*8
    command = struct.pack('<6I', 0x32, 24, platform, minimum << 16, (27 << 16)+512, 0)
    library = struct.pack('<6I', 12, length, 24, 0, 0, 0) + name.ljust(length-24, b'\0')
    header = struct.pack('<8I', 0xfeedfacf, 0x100000c, 0, 2, 2, 24+length, 0, 0)
    return header + command + library


class VerifyIPATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.base = Path(folder.name)
        db = cls.base/'awai.sqlite'
        build(ROOT/'knowledge/cards.tsv', db)
        cls.resources = {WATCH+'awai.sqlite':db.read_bytes()}
        for name in ('manifest.json','benchmark.json'):
            cls.resources[WATCH+name] = (ROOT/'models'/name).read_bytes()

    def make(self, variant='engine', profile='B', *, watch_changes=None, replace=None):
        files = dict(self.resources)
        meta = {}
        for watch in (False,True):
            root = WATCH if watch else checker.PHONE
            key, plat, device, os, exe = (('WATCHOS','WatchOS',4,27,'AWAIWatch') if watch
                                          else ('IOS','iPhoneOS',1,26,'AWAI'))
            bundle = checker.BUNDLE + ('.watchkitapp' if watch else '')
            pl = dict(CFBundleIdentifier=bundle, CFBundleExecutable=exe, UIDeviceFamily=[device],
                      MinimumOSVersion=f'{os}.0', CFBundleSupportedPlatforms=[plat],
                      CFBundlePackageType='APPL', DTPlatformVersion='27.2', DTSDKName=plat.lower()+'27.2',
                      CFBundleShortVersionString='0.1.0', CFBundleVersion='1', AWAIVariant=variant,
                      AWAIRevision=SHA)
            if watch:
                pl.update(WKApplication=True, WKCompanionAppBundleIdentifier=checker.BUNDLE,
                          WKRunsIndependentlyOfCompanionApp=True, AWAIProbeATS=profile=='B')
                if profile == 'B':
                    pl['NSAppTransportSecurity'] = {'NSAllowsLocalNetworking':True}
                pl.update(watch_changes or {})
            else:
                pl.update(UIFileSharingEnabled=True, LSSupportsOpeningDocumentsInPlace=True)
            files[root+'Info.plist'] = plistlib.dumps(pl,fmt=plistlib.FMT_BINARY)
            files[root+exe] = macho(4 if watch else 2, os)
            meta[key] = dict(bundle=bundle,build=f'platform {key}\nminos {os}.0\nsdk 27.2',
                             linked=f'{exe}:\n\t/usr/lib/libc++.1.dylib (compatibility version 1.0.0)')
        files.update(replace or {})
        path = self.base/f'AWAI-{variant}-{profile}.ipa'
        with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as z:
            for name, body in files.items():
                if body is not None:
                    z.writestr(name,body)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        meta.update(bytes=path.stat().st_size,sha256=sha)
        path.with_suffix('.json').write_text(json.dumps(meta),encoding='utf8')
        path.with_suffix('.sha256').write_text(f'{sha}  {path.name}\n',encoding='utf8')
        return path

    def test_four_original_profiles_and_batch(self):
        paths = [self.make(v,p) for v in ('probe','engine') for p in 'AB']
        for path in paths:
            r = checker.verify(path,SHA[:7])
            self.assertTrue(r['ok'],r)
            self.assertEqual(r['cards'],160)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(checker.main([str(self.base),'--revision',SHA]),0)
            self.assertEqual(checker.main([str(paths[0]),str(paths[1])]),0)
            self.assertNotEqual(checker.main([str(paths[0]),str(self.base/'absent')]),0)

    def test_sidecars_and_revision(self):
        p = self.make()
        self.assertFalse(checker.verify(p,'0'*40)['ok'])
        p.with_suffix('.sha256').write_text('invalid',encoding='utf8')
        self.assertFalse(checker.verify(p)['ok'])
        for field in ('bytes','sha256','build','linked','bundle'):
            p = self.make()
            report = p.with_suffix('.json')
            data = json.loads(report.read_bytes())
            target = data if field in data else data['WATCHOS']
            target[field] = 'invalid'
            report.write_text(json.dumps(data),encoding='utf8')
            with self.subTest(field=field):
                self.assertFalse(checker.verify(p)['ok'])

    def test_invalid_plists_with_recomputed_hashes(self):
        for key, value in [('WKCompanionAppBundleIdentifier','wrong'),('MinimumOSVersion','26.0'),
                           ('AWAIProbeATS',False),('NSAppTransportSecurity',{'NSAllowsArbitraryLoads':True}),
                           ('AWAIVariant','probe'),('AWAIRevision','0'*40),('CFBundleVersion','2'),
                           ('WKRunsIndependentlyOfCompanionApp',False)]:
            with self.subTest(key=key):
                p=self.make(watch_changes={key:value})
                self.assertFalse(checker.verify(p)['ok'])

    def test_modified_resources_and_macho(self):
        for path, data in [('manifest.json',b'[]'),('benchmark.json',None),('awai.sqlite',b'x'),
                           ('AWAIWatch',macho(4,26)),('AWAIWatch',macho(2,27)),('AWAIWatch',b''),
                           ('embedded.mobileprovision',b'signed'),('../escape',b'invalid')]:
            with self.subTest(path=path):
                p = self.make(replace={WATCH+path:data})
                self.assertFalse(checker.verify(p)['ok'])


if __name__ == '__main__':
    unittest.main()
