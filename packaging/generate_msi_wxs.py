"""Emit a WiX v5 .wxs describing the frozen onedir tree as an MSI.

WiX v5 has no directory-globbing front-end (v3's heat is gone), so the
component tree is generated here: every file under dist/Vocabloom becomes a
Component with an automatic Guid, nested directories mirrored exactly (Qt's
plugin discovery walks relative to the executable, so flattening would break
it). Run via `wix build` on the Windows release job; the version comes from
argv so the MSI and the git tag can never drift silently.

Usage: generate_msi_wxs.py <version> <output.wxs> [--source dist/Vocabloom]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from xml.sax.saxutils import escape

UPGRADE_CODE = "7C1E4A56-9B3D-4F8A-B6C2-0D5E7A9F1B34"


def _assign_dirs(base: Path) -> dict[Path, str]:
    """Map every directory (including the install root) to a WiX Directory id."""
    mapping: dict[Path, str] = {base: "INSTALLFOLDER"}
    counter = 0

    def walk(directory: Path) -> None:
        nonlocal counter
        for entry in sorted(directory.iterdir()):
            if entry.is_dir():
                counter += 1
                mapping[entry] = f"D{counter}"
                walk(entry)

    walk(base)
    return mapping


def _tree_xml(mapping: dict[Path, str], base: Path) -> str:
    lines: list[str] = []

    def walk(directory: Path) -> None:
        for entry in sorted(directory.iterdir(), key=lambda p: (p.is_file(), p.name)):
            if not entry.is_dir():
                continue
            lines.append(f'<Directory Id="{mapping[entry]}" Name="{escape(entry.name)}">')
            walk(entry)
            lines.append("</Directory>")

    walk(base)
    return "\n".join(lines)


def _components_xml(mapping: dict[Path, str], base: Path) -> str:
    comps: list[str] = []
    for entry in sorted(base.rglob("*")):
        if not entry.is_file():
            continue
        comp_id = "C" + "".join(ch for ch in str(entry.relative_to(base)) if ch.isalnum())[:40]
        comps.append(
            f'<Component Id="{comp_id}" Guid="*" Directory="{mapping[entry.parent]}">'
            f'<File Source="{escape(str(entry))}" Name="{escape(entry.name)}" KeyPath="yes"/>'
            "</Component>"
        )
    return "\n".join(comps)


def build_wxs(version: str, source: Path) -> str:
    mapping = _assign_dirs(source)
    tree = _tree_xml(mapping, source)
    comps = _components_xml(mapping, source)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Wix xmlns="http://schemas.microsoft.com/wix/2006/wi">
  <Product Id="*" Name="Vocabloom" Language="1033" Version="{version}"
          Manufacturer="vocabloom" UpgradeCode="{UPGRADE_CODE}">
    <Package InstallerVersion="500" Compressed="yes" InstallScope="perMachine"/>
    <MajorUpgrade DowngradeErrorMessage="A newer version of Vocabloom is already installed."/>
    <MediaTemplate EmbedCab="yes"/>
    <Directory Id="TARGETDIR" Name="SourceDir">
      <Directory Id="ProgramFiles64Folder">
        <Directory Id="INSTALLFOLDER" Name="Vocabloom">
{tree}
        </Directory>
      </Directory>
    </Directory>
    <!-- WiX v3 forbids Components groups inside Directory elements; they are
         top-level siblings whose components point back via Directory=. -->
    <Components Id="AppFiles">
{comps}
    </Components>
    <Feature Id="Main" Title="Vocabloom {version}" Level="1">
      <ComponentRef Id="AppFiles"/>
    </Feature>
  </Product>
</Wix>
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("output")
    parser.add_argument("--source", default="dist/Vocabloom")
    args = parser.parse_args(argv)
    source = Path(args.source)
    if not source.is_dir():
        print(f"generate_msi_wxs: missing {source}", file=sys.stderr)
        return 1
    Path(args.output).write_text(build_wxs(args.version, source), encoding="utf-8")
    print(f"generate_msi_wxs: wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
