# C++ environments and repository layout standard

Status: 16 November 2026. Workspace baseline agreed for C++ repositories.
This records repository layout and build environments; the stated rules in
[CPP_CODING_STANDARDS.md](CPP_CODING_STANDARDS.md) continue to govern C++ code.

## Language and build

- C++23, with compiler extensions disabled.
- CMake 3.25 or newer; declare requirements on targets, including `cxx_std_23`.
- Header-only template libraries represented by an `INTERFACE` library target.
- Production consumers need only the library headers and standard library.
  Declare any component-specific exceptions in its dependency contract.
- GoogleTest for C++ tests; test dependencies do not become library usage
  requirements. Prefer an installed package, with an explicitly controlled,
  version-pinned download fallback for development and CI.
- Support both `add_subdirectory` and installed `find_package` consumers through
  the same namespaced target. Export headers, package configuration and version.
- Keep build output out of the source tree, normally under ignored `build/`.
  Commit shared CMake presets; keep machine-specific paths and settings in
  ignored `CMakeUserPresets.json`.

## Conventional repository layout

Use the familiar public `include/`, `tests/` and `cmake/` layout. For example:

```text
gyldan-key-encoding/
├── CMakeLists.txt
├── CMakePresets.json
├── README.md
├── cmake/
│   └── gyldan-key-encoding-config.cmake.in
├── include/
│   └── gyldan/
│       └── key_encoding/
│           ├── key_encoding.h
│           ├── types.h
│           ├── errors.h
│           ├── writer.h
│           ├── reader.h
│           ├── compare.h
│           ├── bounds.h
│           └── detail/
├── tests/
│   ├── CMakeLists.txt
│   └── data/
├── dev-docs/
│   ├── REQUIREMENTS.md
│   └── DESIGN.md
└── .github/
    └── workflows/
        └── ci.yml
```

The namespaced target for this example is `gyldan::key_encoding`; public
includes start with `gyldan/key_encoding/`. Private implementation headers
belong under `detail/`. Adapt module names to the component, keeping its public
include prefix distinct. Header-only libraries need no compiled `src/`
directory. Add `examples/` only when there are useful maintained examples.
Keep requirements and design in the existing `dev-docs/` convention.

The README explains the component, requirements, configure/build/test commands,
installation and a minimal consumer. Tests and portable expected-output data
belong in `tests/`; generated files and downloaded dependencies belong in the
build directory. Remote scratch material is reference implementation material:
selected source or tests may be adapted into these normal directories, without
mirroring remote scratch trees into local scratch trees.

This follows the [Modern CMake project structure guidance](https://cliutils.gitlab.io/modern-cmake/structure/)
and CMake's [interface-library model](https://cmake.org/cmake/help/latest/manual/cmake-buildsystem.7.html#interface-libraries).
There is no single universal C++ directory standard; these are the workspace's
conventional choices, intended to make projects familiar to contributors.

## GitHub Actions baseline

Use explicit runner labels rather than drifting `latest` aliases. The initial
matrix is:

| Hosted environment | Compiler | Purpose |
| --- | --- | --- |
| `ubuntu-24.04` | GCC | Main x86-64 Linux build; closest hosted counterpart to WSL |
| `ubuntu-24.04` | Clang | Independent compiler coverage; separate Debug AddressSanitizer/UndefinedBehaviorSanitizer check |
| `ubuntu-24.04-arm` | GCC | Native 64-bit ARM Linux coverage relevant to Raspberry Pi |
| `macos-15` | Apple Clang | Apple Silicon and libc++ coverage |
| `windows-2025` | MSVC | Native Windows and Microsoft standard-library coverage |

Run Debug and Release builds and tests for the compiler/platform matrix.
Also verify installing the package and building a separate `find_package`
consumer, with tests/downloads disabled in the installed consumer. Exercise
`add_subdirectory` consumption without fetching test dependencies. A sanitizer
job is additional to ordinary compiler coverage, not a substitute for it.

Choose and record compiler versions that support the C++23 facilities the
component actually uses. The language switch alone does not establish full
standard-library support. Install a specific suitable toolchain in a job when
the runner default is insufficient. The runner labels are explicit OS/image
families, not immutable image or compiler versions.

These labels are listed in [GitHub's hosted runner reference](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).
Availability, account allowances and billing depend on repository visibility
and account plan; consult that reference when enabling the workflow. This
document does not claim any workflow has already run.

## Real-machine compatibility checks

Maintain checks on WSL, `macOS` and `zt-rpi` in addition to hosted CI when
access is available. Use the same CMake configure/build/CTest entry points.
Record the OS, architecture, compiler and CMake versions with each result.

Local validation must closely mirror the hosted CI jobs, rather than simply
use whichever compiler happens to be installed. Match compiler families and
major versions, language/standard-library settings, CMake minimum, build modes,
test dependency versions and sanitizer settings as closely as the host allows.
Use shared presets and test commands so local and CI checks exercise the same
suite, package installation and consumer examples.

| Local machine | CI counterpart to reproduce |
| --- | --- |
| WSL | Ubuntu x86-64 GCC and Clang jobs, including sanitizers |
| `zt-rpi` | ARM Linux GCC job; match compiler major version and 64-bit target |
| `macOS` | Apple Silicon Apple Clang job; match Xcode/Command Line Tools generation where available |
| Windows development machine | Windows MSVC job; match Visual Studio toolset generation |

Installing additional compatible toolchains and build tools on these machines
is authorized when needed for this alignment. Prefer side-by-side installation
and explicit compiler selection in presets or configure arguments, preserving
existing working toolchains and other projects. Add the matching Clang and
sanitizer runtime to WSL where required, the matching GCC to the Pi, the suitable
MSVC build tools to Windows, and the suitable Apple toolchain/CMake to the Mac.
Do not silently substitute a different compiler and label it the same check.

An exact hosted image cannot always be reproduced locally, especially Apple
toolchains tied to an OS version and Pi distribution packages. Record any
version, OS, architecture or sanitizer differences beside the result and keep
the matching hosted job authoritative for its environment. A missing login,
installation privilege or unavailable package is a reported validation gap,
not a successful compatibility check.

- WSL exercises the user's actual Linux distribution and mounted workspace.
  An Ubuntu hosted job does not test WSL's filesystem integration.
- The Mac checks the actual installed Apple toolchain and local environment.
- Hosted ARM Ubuntu covers the architecture, but does not reproduce the Pi's
  distribution, memory constraints or installed compiler. Verify those on
  `zt-rpi` itself. The initial hosted ARM job assumes a 64-bit Pi userspace;
  a 32-bit Pi requires a separate compiler/target and verification.

Use an isolated build checkout or temporary staging directory for remote
verification; preserve reference scratch trees and existing remote work.
Do not claim a host passed until its build and tests actually completed.

## Shared test runner

[gyldan-gci](../gyldan-gci/README.md) is the installable Python CLI for dispatching
the same working-source snapshot to configured hosts. Select named platforms
with `--platforms rpi,win11-x64-ntfs,macos-arm,macos-x86`, followed by `--parallel` or
`--sequential`. Host/login/toolchain details belong in each controller's private
`~/.gci/config.yml`, never in a repository. Each platform explicitly identifies
its compiler executable and version, architecture, generator and build settings.
The runner checks actual CMake compiler selection before building.

The runner uses source snapshots over SSH rather than Git pushes so uncommitted
work can be tested. Host caches retain incremental builds and project-owned CTest
checks keep the test sequence aligned with CI. A Rosetta x86-64 run on Apple
Silicon must be reported as emulated, with native Intel Mac CI kept distinct.
