# AWAI SharedCore

`awaicore` is a small C++17 core with a pure C ABI for the watch and companion
targets. Inputs and returned JSON use UTF-8. Every non-null returned pointer is
freed with `awai_free`.

The current deterministic tools cover a quadratic equation, a local FTS5
probe, and a small local search smoke test. Other subject modes return a safe
fallback so the UI can delegate generation to its selected model.

```sh
cmake -S SharedCore -B build -G Ninja -DBUILD_TESTING=ON
cmake --build build
ctest --test-dir build --output-on-failure
```

The first configure downloads SQLite amalgamation 3.55.0 and verifies its
SHA-256. `sqlite3.c` is included only by `src/sqlite_embed.c` and its public
symbols are hidden with `SQLITE_API static`.
