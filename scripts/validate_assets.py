#!/usr/bin/env python3
"""Validate the profile README assets (stdlib only).

Checks:
  1. Every local asset referenced in README.md exists.
  2. Every local SVG parses as valid XML and has a viewBox.
  3. Every local image is under 200 KB (keeps the profile fast).
  4. Both workflow files exist and contain the required triggers/permissions.

Usage: python3 scripts/validate_assets.py
Exit code 0 = all checks passed.
"""

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
MAX_IMAGE_BYTES = 200 * 1024

errors = []
warnings = []


def fail(msg):
    errors.append(msg)
    print(f"FAIL: {msg}")


def warn(msg):
    warnings.append(msg)
    print(f"WARN: {msg}")


def main():
    if not README.exists():
        fail("README.md is missing")
        return 1

    text = README.read_text(encoding="utf-8")

    # 1. Local asset references: src="assets/..." and (assets/...)
    refs = set(re.findall(r'(?:src="|srcset="|\()(assets/[A-Za-z0-9_./-]+)', text))
    # srcset entries may carry a trailing quote; strip it.
    refs = {r.rstrip('"') for r in refs}
    print(f"Local asset references in README: {len(refs)}")
    total_bytes = 0
    for ref in sorted(refs):
        path = ROOT / ref
        if not path.exists():
            # Generated assets (metrics/snake) do not exist until the
            # workflows run for the first time — that is expected.
            if ref.startswith(("assets/metrics/", "assets/contributions/")):
                warn(f"generated asset not present yet (created by workflow): {ref}")
            else:
                fail(f"referenced asset is missing: {ref}")
            continue
        size = path.stat().st_size
        total_bytes += size
        print(f"  OK {ref} ({size} bytes)")
        if size > MAX_IMAGE_BYTES:
            fail(f"asset over 200 KB: {ref} ({size} bytes)")
    print(f"Total referenced local payload: {total_bytes} bytes")

    # 2. All local SVGs must be valid XML with a viewBox.
    for svg in sorted((ROOT / "assets").rglob("*.svg")):
        try:
            root = ET.parse(svg).getroot()
        except ET.ParseError as exc:
            fail(f"invalid SVG XML: {svg.relative_to(ROOT)}: {exc}")
            continue
        if "viewBox" not in root.attrib:
            fail(f"SVG without viewBox: {svg.relative_to(ROOT)}")
        # No scripts or external resource references inside local SVGs.
        # (The xmlns="http://www.w3.org/2000/svg" namespace declaration is
        # not a fetched resource, so only href/url references count.)
        raw = svg.read_text(encoding="utf-8")
        if "<script" in raw.lower() or "javascript:" in raw.lower():
            fail(f"SVG contains script: {svg.relative_to(ROOT)}")
        if re.search(r'(?:href|xlink:href)\s*=\s*"https?://', raw) or "url(http" in raw:
            fail(f"SVG references an external URL: {svg.relative_to(ROOT)}")

    # 3. Workflow files.
    for name in ("metrics.yml", "contribution-snake.yml"):
        wf = ROOT / ".github" / "workflows" / name
        if not wf.exists():
            fail(f"workflow missing: {wf.relative_to(ROOT)}")
            continue
        content = wf.read_text(encoding="utf-8")
        for needle in ("workflow_dispatch", "contents: write", "schedule"):
            if needle not in content:
                fail(f"{name} is missing '{needle}'")
        if "secrets." in content and "GITHUB_TOKEN" not in content:
            fail(f"{name} references a non-GITHUB_TOKEN secret")

    # 4. README must not contain forbidden constructs.
    for needle in ("<script", "<iframe", "javascript:"):
        if needle in text.lower():
            fail(f"README contains forbidden construct: {needle}")

    print(f"\n{len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
