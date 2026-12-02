#!/usr/bin/env python3
"""The .deb's dependencies: the three libraries the desktop binary links, and nothing more.

Tauri writes the Depends field from `bundle.linux.deb.depends` and from nowhere else: no list
means no Depends field at all, and anything listed is installed on every machine. The desktop
binary itself needs exactly three libraries that a plain Debian/Ubuntu desktop does not
guarantee on its own (readelf -d on src-tauri/target/release/strata-desktop):

    libgtk-3.so.0             libgtk-3-0
    libwebkit2gtk-4.1.so.0    libwebkit2gtk-4.1-0   (this one brings JavaScriptCoreGTK, libsoup-3 and GLib)
    libdbus-1.so.3            libdbus-1-3

Everything else it links is provided by those. The AppImage's extra pieces (the bundled GStreamer
media framework, FUSE) are not needed by an installed .deb: the system libraries are used, so a
package that pulled them would install software the app never starts. That is what `check` refuses
and what `fix` removes.

    app/desktop/scripts/deb_deps.py check  <file.deb>   fail when a dependency is missing or a new one was added
    app/desktop/scripts/deb_deps.py fix    <file.deb>   rewrite Depends to the list above; remove Recommends/Suggests
    app/desktop/scripts/deb_deps.py report <file.deb>   print the control fields this package cares about

Only dpkg-deb is used, so this runs on any Debian/Ubuntu build box. `tools/test_deb_deps.py`
covers all three modes with a .deb built on the fly.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

#: The packages the binary's DT_NEEDED entries map to. Keep this list identical to
#: `bundle.linux.deb.depends` in src-tauri/tauri.conf.json; `check` compares the built .deb to it.
REQUIRED = ("libgtk-3-0", "libwebkit2gtk-4.1-0", "libdbus-1-3")

#: Fields the package must not carry: they install something nobody asked for.
FORBIDDEN_FIELDS = ("Recommends", "Suggests")

#: The payload a working .deb has, whatever else it contains.
PAYLOAD = (
    ("usr/bin/strata-desktop", "desktop binary"),
    ("usr/share/applications/", "desktop entry"),
)


def _dpkg_deb(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["dpkg-deb", *args], capture_output=True, text=True)


def field(deb: Path, name: str) -> str:
    """One control field, as dpkg-deb prints it (a multi-line field keeps its line breaks)."""
    done = _dpkg_deb("-f", str(deb), name)
    if done.returncode != 0:
        raise SystemExit(f"deb_deps: cannot read {deb}: {done.stderr.strip()}")
    return done.stdout.strip()


def package_names(value: str) -> list[str]:
    """`libgtk-3-0 (>= 3.24), libc6` -> `["libgtk-3-0", "libc6"]`."""
    return [re.split(r"[ (]", part.strip(), maxsplit=1)[0] for part in (value or "").split(",") if part.strip()]


def problems(deb: Path) -> list[str]:
    """Everything that keeps this .deb from declaring what it actually needs, in plain words."""
    found = []
    depends = package_names(field(deb, "Depends"))
    found += [f"missing dependency: {name}" for name in REQUIRED if name not in depends]
    found += [f"unnecessary dependency: {name}" for name in depends if name not in REQUIRED]
    for name in FORBIDDEN_FIELDS:
        value = field(deb, name)
        if value:
            found.append(f"unnecessary {name}: {value}")
    listing = _dpkg_deb("-c", str(deb)).stdout
    found += [f"the package has no {what} ({marker})" for marker, what in PAYLOAD if marker not in listing]
    return found


def _rewrite_control(text: str) -> str:
    """The same control file with Depends set to REQUIRED and the unwanted fields dropped.

    A file that already says exactly that comes back unchanged, so `fix` only touches a package
    whose list drifted."""
    lines = text.splitlines()
    kept: list[str] = []
    have_depends = False
    index = 0
    while index < len(lines):
        line = lines[index]
        if re.match(r"^Depends:", line):
            kept.append("Depends: " + ", ".join(REQUIRED))
            have_depends = True
            index += 1
            while index < len(lines) and lines[index][:1].isspace():          # a wrapped field
                index += 1
            continue
        if re.match(r"^(Recommends|Suggests):", line):
            index += 1
            while index < len(lines) and lines[index][:1].isspace():
                index += 1
            continue
        kept.append(line)
        index += 1
    if not any(line.startswith("Package:") for line in kept):
        raise SystemExit("deb_deps: the control file has no Package field")
    if not have_depends:
        depends = "Depends: " + ", ".join(REQUIRED)
        anchor = next((n for n, line in enumerate(kept)
                       if re.match(r"^(Priority|Section|Architecture|Package):", line)), None)
        if anchor is None:
            kept.append(depends)
        else:
            kept.insert(anchor + 1, depends)
    return "\n".join(kept) + "\n"


def fix(deb: Path) -> bool:
    """Rewrite the control file in place. Returns True when the package was rebuilt."""
    work = Path(tempfile.mkdtemp(prefix="strata-deb-"))
    try:
        unpacked = work / "root"
        done = _dpkg_deb("-R", str(deb), str(unpacked))
        if done.returncode != 0:
            raise SystemExit(f"deb_deps: cannot unpack {deb}: {done.stderr.strip()}")
        control = unpacked / "DEBIAN" / "control"
        before = control.read_text(encoding="utf-8")
        after = _rewrite_control(before)
        if after == before:
            return False
        control.write_text(after, encoding="utf-8")
        backup = deb.with_name(deb.name + ".orig")
        if not backup.exists():
            shutil.copy2(deb, backup)
        done = _dpkg_deb("--build", "--root-owner-group", str(unpacked), str(deb))
        if done.returncode != 0:
            shutil.copy2(backup, deb)                                      # never leave a broken package behind
            raise SystemExit(f"deb_deps: dpkg-deb could not write {deb}: {done.stderr.strip()}")
        return True
    finally:
        shutil.rmtree(work, ignore_errors=True)


def report(deb: Path) -> None:
    for name in ("Package", "Version", "Architecture", "Depends", *FORBIDDEN_FIELDS):
        value = field(deb, name)
        print(f"{name}: {value or '-'}")


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("check", "fix", "report"):
        print(__doc__.strip().splitlines()[-4].strip(), file=sys.stderr)
        print("usage: deb_deps.py check|fix|report <file.deb>", file=sys.stderr)
        return 2
    command, deb = argv[1], Path(argv[2])
    if not deb.is_file():
        print(f"deb_deps: {deb} is not a file", file=sys.stderr)
        return 2
    if shutil.which("dpkg-deb") is None:
        print("deb_deps: dpkg-deb is not here (install dpkg)", file=sys.stderr)
        return 2
    if command == "report":
        report(deb)
        return 0
    if command == "fix":
        if fix(deb):
            print(f"deb_deps: rewrote {deb.name}: Depends = {', '.join(REQUIRED)}")
        else:
            print(f"deb_deps: {deb.name} already declares only what it needs")
    bad = problems(deb)
    for line in bad:
        print(f"deb_deps: {line}", file=sys.stderr)
    if bad:
        print("deb_deps: fix it with `tauri.conf.json`'s bundle.linux.deb.depends, or run: deb_deps.py fix " + str(deb), file=sys.stderr)
        return 1
    print(f"deb_deps: {deb.name} declares exactly: {', '.join(REQUIRED)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
