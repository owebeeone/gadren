# Gadren

Read and follow the [C++ coding standards](dev-docs/CPP_CODING_STANDARDS.md)
and [C++ build and layout standard](dev-docs/CPP_ENVIRONMENTS_AND_REPO_LAYOUT_STANDARD.md)
for native work. These are copies of the Gyldan workspace standards. Preserve
the distinction between stated rules and proposals. Links to Gyldan sibling
projects in the original documents refer to that workspace.

Gadren packages its native adapters inside Python wheels. Keep the CPython
ABI entry points thin and select platform code in CMake. Check all maintained
native branches with `python -m pytest tests/test_native_source.py`.
Use the pinned formatter and the repository's `.clang-format`. Leave generated
TAUT bindings and third-party files in the build directory.
