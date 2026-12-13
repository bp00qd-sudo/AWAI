#!/usr/bin/env bash
# macOS ships Bash 3.2, whose nounset rejects empty array expansion.
set -eo pipefail
variant=${1:-probe}
arm_arch=${2:-}
if [[ "$arm_arch" == baseline ]]; then arm_arch=""; fi
mkdir -p build/{lib,reports} artifacts
xcrun swiftc WatchApp/PaperMath.swift tests/PaperMathTests.swift -o build/check-paper-math
build/check-paper-math
python3 knowledge/build.py knowledge/cards.tsv knowledge/awai.sqlite
arch=(-DCMAKE_SYSTEM_NAME=watchOS -DCMAKE_OSX_SYSROOT=watchos -DCMAKE_OSX_ARCHITECTURES=arm64
      -DCMAKE_OSX_DEPLOYMENT_TARGET=27.0 -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF
      -DCMAKE_ARCHIVE_OUTPUT_DIRECTORY="$PWD/build/lib" -DCMAKE_EXPORT_COMPILE_COMMANDS=ON)
cmake -S SharedCore -B build/core "${arch[@]}" -DBUILD_TESTING=OFF
cmake --build build/core --target awaicore -j 3
nm -gU build/lib/libawaicore.a >build/reports/core-symbols.txt
if grep -E '[[:space:]]_sqlite3' build/reports/core-symbols.txt; then exit 1; fi
flags=()
profiles=(A B)
if [[ "$variant" == engine ]]; then
  pin=bbad387cf9a58ed19722e3a14ea7bdf35331f067
  mkdir -p build/llama
  curl -fLsS --retry 3 "https://codeload.github.com/ggml-org/llama.cpp/tar.gz/$pin" | tar xz -C build/llama --strip-components=1
  cmake -S Engine -B build/engine "${arch[@]}" -DLLAMA_SOURCE_DIR="$PWD/build/llama" \
    -DGGML_CPU_ARM_ARCH="$arm_arch" \
    -DGGML_CPU_ALL_VARIANTS=OFF -DGGML_CPU_KLEIDIAI=OFF -DLLAMA_BUILD_MTMD=OFF
  printf 'GGML_CPU_ARM_ARCH=%s\n' "$arm_arch" > build/reports/arm-build.txt
  if grep -E -- '-m(cpu|arch)=native' build/engine/compile_commands.json; then exit 1; fi
  cmake --build build/engine --target awaiengine -j 3
  flags+=(AWAI_C_FLAGS=AWAI_ENGINE=1 AWAI_SWIFT_FLAGS=AWAI_ENGINE
       "AWAI_ENGINE_LIBS=-lawaiengine -lllama -lggml -lggml-cpu -lggml-base")
fi
for lib in build/lib/*.a; do
  test "$(lipo -archs "$lib")" = arm64
  report="build/reports/$(basename "$lib").txt"
  otool -l "$lib" | awk '/LC_BUILD_VERSION/{s=1} s && ($1=="platform" || $1=="minos"){print} $1=="minos"{s=0}' > "$report"
  grep -qiE 'platform (4|watchos)$' "$report"
  if grep -ivE '^( *platform (4|watchos)| *minos 27.0)$' "$report"; then exit 1; fi
done
for profile in "${profiles[@]}"; do
  options=()
  if [[ "$profile" == B ]]; then options+=(--ats); fi
  python3 scripts/configure.py "$variant" "${options[@]}"
  xcodegen generate
  xcodebuild -project AWAI.xcodeproj -scheme AWAI -configuration Release \
    -destination 'generic/platform=iOS' -derivedDataPath build/DerivedData \
    CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO "${flags[@]}" build \
    2>&1 | tee "build/reports/xcode-$profile.log" | grep -E 'warning:|error:|BUILD|Undefined symbols|referenced from:' || {
      tail -60 "build/reports/xcode-$profile.log"
      exit 1
    }
  python3 scripts/package.py "$variant" "$profile"
done
