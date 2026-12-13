"""Read-only checks for original unsigned AWAI IPAs, Python 3.11+.
Checksums detect corruption. For provenance use a trusted source and revision.
"""
import argparse
from contextlib import closing
import glob
import hashlib
import json
from pathlib import Path
import plistlib
import re
import sqlite3
import stat
import struct
import sys
import zipfile
import zlib
from xml.parsers.expat import ExpatError

PHONE = 'Payload/AWAI.app/'
WATCH = PHONE + 'Watch/AWAIWatch.app/'
BUNDLE = 'com.bp00qd.awai'
# Canonical digests ignore text line endings and SQLite page layout. Update
# these together with intentional changes to the reviewed resource files.
RESOURCES = {
    'manifest.json': '41804d38977a15f489173901b1d05f574e855fd4506df14a045dfe8c5da80ce2',
    'benchmark.json': '443ee7a53ef3175f0e798fa3ea35ac062f656ce5d901502aa9d513861e4c6ccf',
    'awai.sqlite': 'e2d8e0447f14f61e6ef57e5a38abd648fed30c0d24f2a33400b41229beb71258',
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), 'duplicate JSON key')
    return result


def content_digest(obj):
    canonical = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(canonical.encode()).hexdigest()


def version(raw):
    text = f'{raw >> 16}.{(raw >> 8) & 255}'
    return text + (f'.{raw & 255}' if raw & 255 else '')


def inspect_binary(data, platform, minimum, sdk, report):
    """Read arm64 Mach-O load commands directly without macOS tools."""
    magic, cpu, _, filetype, count, length = struct.unpack_from('<6I', data)
    require((magic, cpu, filetype) == (0xfeedfacf, 0x100000c, 2),
            f'{platform}: expected thin arm64 executable')
    off, end = 32, 32+length
    require(end <= len(data) and 0 < count <= length//8, 'invalid Mach-O header')
    builds, deps = [], []
    for _ in range(count):
        cmd, size = struct.unpack_from('<II', data, off)
        require(size >= 8 and size % 8 == 0 and off+size <= end, 'invalid Mach-O load command')
        require(cmd != 0x1d, f'{platform}: LC_CODE_SIGNATURE present, expected unsigned IPA')
        if cmd == 0x32:
            require(size >= 24, 'truncated LC_BUILD_VERSION')
            target, raw_min, raw_sdk = struct.unpack_from('<III', data, off+8)
            builds.append((target, version(raw_min), version(raw_sdk)))
        if cmd in (0xc, 0x80000018, 0x8000001f, 0x80000023, 0x20):
            start = struct.unpack_from('<I', data, off+8)[0]
            require(24 <= start < size, 'invalid library command')
            deps.append(data[off+start:off+size].split(b'\0')[0].decode())
        off += size
    require(off == end and builds == [(2 if platform == 'IOS' else 4, minimum, sdk)],
            f'{platform}: Mach-O platform/minimum/SDK mismatch')
    build = report['build']
    for tag, expected in (('platform', platform), ('minos', minimum), ('sdk', sdk)):
        require(re.findall(r'^\s*'+tag+r'\s+(\S+)\s*$', build, re.M) == [expected],
                f'{platform}: build report {tag} mismatch')
    linked = [line.strip().split(' (')[0] for line in report['linked'].splitlines()[1:]]
    require(deps == linked and deps, f'{platform}: library report mismatch')
    if platform == 'WATCHOS':
        require(any('/libc++.' in d for d in deps) and not any('/libsqlite3.' in d for d in deps),
                'unexpected Watch C++ or SQLite dependencies')


def inspect_knowledge(blob):
    require(blob.startswith(b'SQLite format 3\0'), 'invalid SQLite file')
    require(hasattr(sqlite3.Connection, 'deserialize'), 'need Python 3.11+ with SQLite deserialize and FTS5')
    with closing(sqlite3.connect(':memory:')) as db:
        db.deserialize(blob)
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        require(db.execute('PRAGMA application_id').fetchone() == (0x41574149,) and
                db.execute('PRAGMA user_version').fetchone() == (2,), 'wrong knowledge format')
        require(db.execute('PRAGMA integrity_check').fetchall() == [('ok',)], 'database integrity failed')
        cards = db.execute('SELECT subject,chapter,terms,body FROM cards ORDER BY rowid').fetchall()
        require(content_digest(cards) == RESOURCES['awai.sqlite'], 'knowledge card content mismatch')
        for subject, chapter, term in [('math','函数与导数','导数'), ('physics','磁场与电磁感应','洛伦'),
                                       ('chemistry','反应热与化学平衡','焓变'), ('biology','遗传与进化','转录')]:
            row = db.execute('SELECT bm25(cards) FROM cards WHERE subject=? AND chapter=? AND cards MATCH ? LIMIT 1',
                             (subject,chapter,term)).fetchone()
            require(row and row[0] <= 0, f'FTS5 lookup failed for {subject}/{chapter}')
        return len(cards)


def inspect_zip(archive, variant, profile, report, revision):
    names = set()
    for entry in archive.infolist():
        name = entry.filename
        require(name not in names and name.startswith('Payload/') and '\\' not in name
                and not set(name.rstrip('/').split('/')) & {'', '.', '..'}
                and not stat.S_ISLNK(entry.external_attr >> 16), f'unexpected or duplicate ZIP entry {name}')
        require('_CodeSignature/' not in name and not name.endswith('embedded.mobileprovision'),
                'signed files present')
        names.add(name)
    require({n for n in names if n.endswith('/Info.plist')} ==
            {PHONE+'Info.plist', WATCH+'Info.plist'}, 'unexpected app layout')
    require(archive.testzip() is None, 'IPA CRC check failed')
    phone, watch = [plistlib.loads(archive.read(root+'Info.plist')) for root in (PHONE, WATCH)]
    commit = phone['AWAIRevision']
    require(re.fullmatch('[0-9a-f]{40}', commit), 'invalid AWAIRevision')
    if revision is not None:
        require(re.fullmatch('[0-9a-fA-F]{7,40}',revision) and commit.startswith(revision.lower()),
                f'revision mismatch, embedded {commit}')
    for root, pl, exe, platform, key, os_min, device, bundle in [
        (PHONE,phone,'AWAI','iPhoneOS','IOS','26.0',1,BUNDLE),
        (WATCH,watch,'AWAIWatch','WatchOS','WATCHOS','27.0',4,BUNDLE+'.watchkitapp')
    ]:
        require(pl['CFBundleIdentifier'] == report[key]['bundle'] == bundle,
                f'{key}: bundle ID mismatch')
        require(pl['CFBundlePackageType']=='APPL' and pl['CFBundleExecutable']==exe and
                pl['MinimumOSVersion']==os_min and pl['CFBundleSupportedPlatforms']==[platform]
                and pl['UIDeviceFamily']==[device], f'{key}: unexpected platform or deployment target')
        require(pl['AWAIVariant']==variant and pl['AWAIRevision']==commit,
                f'{key}: variant or source commit mismatch')
        sdk = pl['DTPlatformVersion']
        require(pl['DTSDKName']==platform.lower()+sdk, f'{key}: SDK mismatch')
        inspect_binary(archive.read(root+exe), key, os_min, sdk, report[key])
    for key in ('CFBundleShortVersionString','CFBundleVersion'):
        require(phone[key] == watch[key] and re.fullmatch(r'\d+(?:\.\d+){0,2}',phone[key]),
                f'{key} mismatch')
    require(watch['WKCompanionAppBundleIdentifier']==phone['CFBundleIdentifier'] and
            watch['WKApplication'] is True and watch['WKRunsIndependentlyOfCompanionApp'] is True,
            'Watch pairing mismatch')
    require(phone['UIFileSharingEnabled'] is True and phone['LSSupportsOpeningDocumentsInPlace'] is True,
            'iPhone file sharing disabled')
    local = profile == 'B'
    ats = watch.get('NSAppTransportSecurity', {})
    require(phone.get('NSAppTransportSecurity',{}) == {} and watch['AWAIProbeATS'] is local and
            (ats == {} if not local else set(ats)=={'NSAllowsLocalNetworking'}
             and ats['NSAllowsLocalNetworking'] is True), 'ATS profile mismatch')
    for name in ('manifest.json','benchmark.json'):
        parsed = json.loads(archive.read(WATCH+name),object_pairs_hook=unique)
        require(content_digest(parsed) == RESOURCES[name], f'{name} content mismatch')
    count = inspect_knowledge(archive.read(WATCH+'awai.sqlite'))
    return dict(revision=commit, variant=variant, profile=profile, cards=count,
                version=phone['CFBundleShortVersionString'], build=phone['CFBundleVersion'])


def verify(path, revision=None):
    """Return a JSON-friendly result. No extraction or signing is performed."""
    path = Path(path)
    try:
        match = re.fullmatch(r'AWAI-(probe|engine)-([AB])\.ipa', path.name)
        require(match, 'expected AWAI-{probe|engine}-{A|B}.ipa')
        variant, profile = match.groups()
        meta = json.loads(path.with_suffix('.json').read_bytes(), object_pairs_hook=unique)
        side = path.with_suffix('.sha256').read_text(encoding='utf-8-sig')
        with path.open('rb') as stream:
            size = path.stat().st_size
            require(size == meta['bytes'] and (variant != 'probe' or size < 5_000_000),
                    'IPA byte count mismatch or oversized probe')
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            require(meta['sha256'] == digest and side.split() == [digest,path.name], 'SHA-256 mismatch')
            with zipfile.ZipFile(stream) as archive:
                info = inspect_zip(archive,variant,profile,meta,revision)
        return dict(file=path.name, ok=True, bytes=size, sha256=digest, **info)
    except (ValueError, KeyError, OSError, RuntimeError, TypeError, IndexError, AttributeError,
            OverflowError, EOFError, ExpatError, sqlite3.Error, zipfile.BadZipFile,
            plistlib.InvalidFileException, struct.error, zlib.error) as exc:
        return dict(file=path.name, ok=False, error=str(exc) or type(exc).__name__)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='+', help='IPA file, directory or wildcard')
    parser.add_argument('--revision', help='expected Git SHA, 7-40 hex characters')
    args = parser.parse_args(argv)
    reports = []
    for expression in args.paths:
        path = Path(expression)
        paths = sorted(path.rglob('*.ipa')) if path.is_dir() else (
            [path] if path.is_file() else sorted(map(Path,glob.glob(expression))))
        if not paths:
            reports.append(dict(file=expression, ok=False, error='no matching IPA'))
        reports.extend(verify(p,args.revision) for p in paths)
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    return 0 if reports and all(r['ok'] for r in reports) else 1


if __name__ == '__main__':
    sys.exit(main())
