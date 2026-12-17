"""Generate the C++ codec and change masks from the installed TAUT generator."""

import sys
from pathlib import Path

from taut.gen import cpp, cpp_runtime

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from gadren import protocol as wire
from gadren.model import LINUX_BOOT_TICK


def generate(directory: Path) -> None:
    for name, data in cpp_runtime.canonical_sources(validation=False).items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    # The runtime and emitter are pinned together in the build environment.
    types = cpp._emit_types(wire.SCHEMA)
    (directory / "wire.hpp").write_text(types, encoding="utf-8")
    changes = []
    for bit, name in enumerate(wire.FIELDS):
        changes.append(
            f"if (before.{name} != after.{name}) {{\n"
            f"    patch.{name} = after.{name};\n"
            f"    patch.mask |= 1LL << {bit};\n"
            "}"
        )
    (directory / "changes.inc").write_text("\n".join(changes), encoding="utf-8")
    (directory / "limits.hpp").write_text(
        "#pragma once\nnamespace gadren {\n"
        f"constexpr auto linux_boot_tick = {LINUX_BOOT_TICK}LL;\n"
        f"constexpr auto max_batch = {wire.MAX_BATCH}u;\n"
        f"constexpr auto max_frame = {wire.MAX_FRAME}u;\n"
        f"constexpr auto chunk_size = {wire.CHUNK}u;\n"
        f"constexpr auto max_parts = {wire.MAX_PARTS}u;\n"
        f"constexpr auto push_type = {wire.stream.StreamMsgType.push.value}u;\n"
        "}\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
