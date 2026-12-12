"""Generate deterministic plists before XcodeGen. No account IDs or signing files."""
import argparse
from pathlib import Path
import plistlib
import os


def write_plists(out, variant, ats):
    out = Path(out)
    out.mkdir(exist_ok=True, parents=True)
    base = dict(CFBundleIdentifier='$(PRODUCT_BUNDLE_IDENTIFIER)',
                CFBundleInfoDictionaryVersion='6.0',
                CFBundleExecutable='$(EXECUTABLE_NAME)',
                CFBundleName='$(PRODUCT_NAME)', CFBundleDisplayName='AWAI',
                CFBundlePackageType='APPL', CFBundleDevelopmentRegion='zh_CN',
                CFBundleShortVersionString='$(MARKETING_VERSION)',
                CFBundleVersion='$(CURRENT_PROJECT_VERSION)',
                AWAIRevision=os.getenv('GITHUB_SHA', 'local'),
                AWAIVariant=variant)
    phone = dict(base, UIFileSharingEnabled=True, LSSupportsOpeningDocumentsInPlace=True,
                 UILaunchScreen={}, UIApplicationSceneManifest={'UIApplicationSupportsMultipleScenes': False},
                 UISupportedInterfaceOrientations=['UIInterfaceOrientationPortrait'])
    watch = dict(base, WKApplication=True, WKCompanionAppBundleIdentifier='com.bp00qd.awai',
                 WKRunsIndependentlyOfCompanionApp=True, AWAIProbeATS=ats)
    if ats:
        watch['NSAppTransportSecurity'] = {'NSAllowsLocalNetworking': True}
    for name, obj in [('Watch',watch),('Phone',phone)]:
        (out / (name+'.plist')).write_bytes(plistlib.dumps(obj))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('variant', choices=['probe','engine'])
    parser.add_argument('--ats', action='store_true')
    options=parser.parse_args()
    write_plists('build', options.variant, options.ats)
