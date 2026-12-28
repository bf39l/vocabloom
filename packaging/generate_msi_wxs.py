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
import hashlib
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


def _tree_and_components(mapping: dict[Path, str], base: Path) -> tuple[str, list[str]]:
    """Emit the directory tree with Components inline (v3 schema).

    WiX v3 allows <Component> directly inside a <Directory>; top-level grouping
    for Feature references is a <ComponentGroup> of <ComponentRef>s — neither
    <Components>-in-Directory nor <Components>-under-Product is valid.
    """
    lines: list[str] = []
    comp_ids: list[str] = []

    def walk(directory: Path) -> None:
        for entry in sorted(directory.iterdir(), key=lambda pth: (pth.is_file(), pth.name)):
            if not entry.is_file():
                continue
            # Hash-based ids: truncated alphanumerics of deep Qt plugin paths can
            # collide, and a duplicate Id fails the whole build opaquely.
            comp_id = "C" + hashlib.md5(str(entry.relative_to(base)).encode()).hexdigest()[:16]
            comp_ids.append(comp_id)
            # Explicit File Ids: the frozen tree legitimately contains same-named
            # DLLs in two directories (exe root + _internal/); without unique Ids
            # light rejects them as duplicate symbols (LGHT0091).
            lines.append(
                f'<Component Id="{comp_id}" Guid="*">'
                f'<File Id="{comp_id}_f" Source="{escape(str(entry))}" '
                f'Name="{escape(entry.name)}" KeyPath="yes"/>'
                "</Component>"
            )
        for entry in sorted(directory.iterdir()):
            if not entry.is_dir():
                continue
            lines.append(f'<Directory Id="{mapping[entry]}" Name="{escape(entry.name)}">')
            walk(entry)
            lines.append("</Directory>")

    walk(base)
    return "\n".join(lines), comp_ids


def build_wxs(version: str, source: Path) -> str:
    mapping = _assign_dirs(source)
    tree, comp_ids = _tree_and_components(mapping, source)
    assert len(set(comp_ids)) == len(comp_ids), "duplicate component ids generated"
    refs = "\n".join(f'<ComponentRef Id="{cid}"/>' for cid in comp_ids)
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
    <!-- WiX v3 ComponentRef resolves Components only (LGHT0094 on a group id),
         so the Feature lists every generated component directly. -->
    <Feature Id="Main" Title="Vocabloom {version}" Level="1">
{refs}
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
    import xml.dom.minidom

    wxs = build_wxs(args.version, source)
    xml.dom.minidom.parseString(wxs)  # well-formedness guard before candle sees it
    Path(args.output).write_text(wxs, encoding="utf-8")
    print(f"generate_msi_wxs: wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
