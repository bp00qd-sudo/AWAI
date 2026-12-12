#!/usr/bin/env bash
set -euo pipefail
mkdir -p build/toolchain build/reports
sudo xcode-select -s /Applications/Xcode_27.2.app
{
  printf 'Image %s %s\n' "$ImageOS" "$ImageVersion"
  xcodebuild -version
  xcrun --sdk watchos --show-sdk-version
  xcrun --sdk iphoneos --show-sdk-version
  cmake --version
} | tee build/reports/toolchain.txt
test "$(xcrun --sdk watchos --show-sdk-version)" = 27.2
test "$(xcrun --sdk iphoneos --show-sdk-version)" = 27.2
xcrun --sdk watchos clang -target arm64-apple-watchos27.0 -E -dM - </dev/null | grep '__ARM_FEATURE' > build/reports/arm.txt
curl -fsSL --retry 3 https://github.com/yonaskolb/XcodeGen/releases/download/2.49.1/xcodegen.zip -o build/toolchain/xcodegen.zip
echo '85a9fc411a8d0c1679093b9cd56f6cc4d6b360758eb8a0819cc730e10730f63b  build/toolchain/xcodegen.zip' | shasum -a 256 -c -
ditto -x -k build/toolchain/xcodegen.zip build/toolchain
bin="$(find "$PWD/build/toolchain" -type f -name xcodegen | head -1)"
"$bin" --version
echo "$(dirname "$bin")" >> "$GITHUB_PATH"
