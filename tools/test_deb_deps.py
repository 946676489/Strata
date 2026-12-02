#!/usr/bin/env python3
"""Tests for app/desktop/scripts/deb_deps.py: the .deb must declare only the libraries it links.

The fixtures are real .deb files built with dpkg-deb, so the test runs the same code path a build
box does. Run it with `python3 tools/test_deb_deps.py`; on a machine without dpkg-deb it is skipped.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "app" / "desktop" / "scripts" / "deb_deps.py"
REQUIRED = "libgtk-3-0, libwebkit2gtk-4.1-0, libdbus-1-3"


def make_deb(folder: Path, depends: str | None, recommends: str | None = None, payload: bool = True) -> Path:
    """A small but structurally real .deb: the control fields this tool reads, and the payload it expects."""
    root = folder / "root"
    (root / "DEBIAN").mkdir(parents=True)
    control = (
        "Package: strata\n"
        "Version: 0.2.23\n"
        "Architecture: amd64\n"
        "Maintainer: Strata <dev@example.com>\n"
        "Section: utils\n"
        "Priority: optional\n"
    )
    if depends:
        control += f"Depends: {depends}\n"
    if recommends:
        control += f"Recommends: {recommends}\n"
    control += "Description: local AI, tuned to one model.\n A second, indented line.\n"
    (root / "DEBIAN" / "control").write_text(control, encoding="utf-8")
    if payload:
        for path, text in (
            ("usr/bin/strata-desktop", "#!/bin/sh\nexit 0\n"),
            ("usr/share/applications/strata-desktop.desktop", "[Desktop Entry]\nName=Strata\n"),
            ("usr/lib/Strata/BUNDLE.json", "{}\n"),
        ):
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
    deb = folder / "strata_0.2.23_amd64.deb"
    subprocess.run(["dpkg-deb", "--build", "--root-owner-group", str(root), str(deb)],
                   check=True, capture_output=True)
    return deb


def run(command: str, deb: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), command, str(deb)],
                          capture_output=True, text=True)


@unittest.skipUnless(shutil.which("dpkg-deb"), "dpkg-deb is needed to build the fixtures")
class DebDepsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="strata-test-deb-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_exact_list_passes(self) -> None:
        deb = make_deb(self.tmp, REQUIRED)
        done = run("check", deb)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("declares exactly", done.stdout)

    def test_extra_dependency_is_refused(self) -> None:
        deb = make_deb(self.tmp, REQUIRED + ", libfuse2, gstreamer1.0-plugins-base")
        done = run("check", deb)
        self.assertEqual(done.returncode, 1)
        self.assertIn("unnecessary dependency: libfuse2", done.stderr)
        self.assertIn("unnecessary dependency: gstreamer1.0-plugins-base", done.stderr)

    def test_missing_dependency_is_refused(self) -> None:
        deb = make_deb(self.tmp, "libgtk-3-0")
        done = run("check", deb)
        self.assertEqual(done.returncode, 1)
        self.assertIn("missing dependency: libwebkit2gtk-4.1-0", done.stderr)
        self.assertIn("missing dependency: libdbus-1-3", done.stderr)

    def test_recommends_is_refused(self) -> None:
        deb = make_deb(self.tmp, REQUIRED, recommends="libwebkit2gtk-4.1-0")
        done = run("check", deb)
        self.assertEqual(done.returncode, 1)
        self.assertIn("unnecessary Recommends", done.stderr)

    def test_fix_trims_and_keeps_the_rest(self) -> None:
        deb = make_deb(self.tmp, "libgtk-3-0, libfuse2", recommends="libnss3")
        done = run("fix", deb)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("rewrote", done.stdout)
        fields = subprocess.run(["dpkg-deb", "-f", str(deb)], capture_output=True, text=True).stdout
        self.assertIn(f"Depends: {REQUIRED}", fields)
        self.assertNotIn("Recommends", fields)
        self.assertNotIn("libfuse2", fields)
        self.assertIn("A second, indented line.", fields)          # the description survives
        self.assertEqual(run("check", deb).returncode, 0)

    def test_fix_leaves_a_correct_package_alone(self) -> None:
        deb = make_deb(self.tmp, REQUIRED)
        before = deb.read_bytes()
        done = run("fix", deb)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("already declares only what it needs", done.stdout)
        self.assertEqual(deb.read_bytes(), before)

    def test_missing_payload_is_refused(self) -> None:
        deb = make_deb(self.tmp, REQUIRED, payload=False)
        done = run("check", deb)
        self.assertEqual(done.returncode, 1)
        self.assertIn("no desktop binary", done.stderr)
        self.assertIn("no desktop entry", done.stderr)

    def test_report_prints_the_fields(self) -> None:
        deb = make_deb(self.tmp, REQUIRED)
        done = run("report", deb)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Package: strata", done.stdout)
        self.assertIn(f"Depends: {REQUIRED}", done.stdout)


if __name__ == "__main__":
    unittest.main()
