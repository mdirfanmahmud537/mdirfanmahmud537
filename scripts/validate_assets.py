#!/usr/bin/env python3
"""Validate the profile README, assets, and workflows (stdlib + PyYAML).

Checks:
  1. Markdown structure: heading hierarchy, alt text on every image,
     no forbidden constructs, no known-false claims.
  2. Local asset references: every asset referenced in README.md exists
     (binary previews staged for web-UI upload only warn), is under the
     200 KB cap, and every local icon/project asset is actually used.
  3. SVG validity: every local SVG parses as valid XML, has a viewBox,
     and contains no scripts or external resource references.
  4. Workflow YAML: parses, has the required triggers/permissions/
     concurrency, uses SHA-pinned actions (no @latest/@vN), no known
     Node-20 checkout pin, and no two workflows share a cron schedule.
  5. Cross-checks: README references to generated assets match the
     filenames the workflows actually produce.
  6. Secret scan: no committed credentials or private keys.
  7. Internal links: relative links in README.md resolve to real files.

Usage: python3 scripts/validate_assets.py
Exit code 0 = all checks passed.
"""

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is installed in CI
    yaml = None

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


# ---------------------------------------------------------------- README
def check_readme():
    if not README.exists():
        fail("README.md is missing")
        return ""
    text = README.read_text(encoding="utf-8")

    # Forbidden constructs.
    for needle in ("<script", "<iframe", "javascript:"):
        if needle in text.lower():
            fail(f"README contains forbidden construct: {needle}")

    # Known-false claims (caught by the 2026-12-04 audit — never regress).
    false_claims = {
        "14 C exercises": "Semester 01 has 12 C programs, not 14",
        "Object-Oriented Programming (C": "C is procedural, not object-oriented",
        "used by real visitors": "no public evidence of real visitors",
        "repository bytes": "language share is sampled from recent commits, not repo bytes",
        "Python 100%": "do not hardcode a language share",
        "full-stack": "present plainly as a Software Engineering student",
        "Full-Stack": "present plainly as a Software Engineering student",
        "CGPA 3.50": "CGPA is 3.70",
        "DHAKA, BANGLADESH": "based in Tongi, Gazipur, Bangladesh",
    }
    for phrase, why in false_claims.items():
        if phrase in text:
            fail(f"README contains a known-false claim {phrase!r} ({why})")

    # Heading hierarchy: levels must not skip (## after # is fine, ### after
    # # is a skip). No H1 is accepted — the hero image is the title.
    levels = [len(m.group(1)) for m in re.finditer(r"^(#{1,6})\s", text, re.M)]
    prev = 0
    for lvl in levels:
        if prev and lvl > prev + 1:
            fail(f"heading level skips from H{prev} to H{lvl}")
        prev = lvl
    if not levels:
        fail("README has no headings")
    if 1 in levels:
        warn("README has an H1 heading in addition to the hero image")

    # Every <img> must have non-empty alt text.
    for img in re.finditer(r"<img[^>]*>", text):
        tag = img.group(0)
        alt = re.search(r'alt="([^"]*)"', tag)
        if not alt or not alt.group(1).strip():
            fail(f"image without alt text: {tag[:80]}")

    # Markdown images ![alt](src) must have alt text too.
    for m in re.finditer(r"!\[([^\]]*)\]\(([^)]+)\)", text):
        if not m.group(1).strip():
            fail(f"markdown image without alt text: {m.group(0)[:80]}")

    return text


# ---------------------------------------------------------------- assets
def check_assets(text):
    # Local asset references: src="...", srcset="...", and (assets/...).
    refs = set(re.findall(r'(?:src="|srcset="|\()(assets/[A-Za-z0-9_./-]+)', text))
    refs = {r.rstrip('"') for r in refs}
    print(f"Local asset references in README: {len(refs)}")
    total_bytes = 0
    for ref in sorted(refs):
        path = ROOT / ref
        if not path.exists():
            # Generated assets appear after the first workflow run; binary
            # previews are uploaded via the GitHub web UI (push-files
            # rejects binaries). Both cases warn instead of failing.
            if ref.startswith(("assets/metrics/", "assets/contributions/")):
                warn(f"generated asset not present yet (created by workflow): {ref}")
            elif ref.startswith("assets/projects/"):
                warn(f"binary preview not in repo yet (upload via web UI): {ref}")
            else:
                fail(f"referenced asset is missing: {ref}")
            continue
        size = path.stat().st_size
        total_bytes += size
        print(f"  OK {ref} ({size} bytes)")
        # The 200 KB cap applies to hand-authored assets only. Generated
        # files (metrics dashboard, contribution snake) are produced by
        # upstream actions and their size is not ours to control — the
        # metrics SVGs are legitimately ~216 KB (full dashboard +
        # isocalendar chart). Capping them fails Validate on every run
        # after the first successful render (Validate run 5, 2026-12-04:
        # both metrics SVGs 216,336 bytes). They are still checked for
        # valid XML + viewBox below.
        if size > MAX_IMAGE_BYTES and not ref.startswith(
            ("assets/metrics/", "assets/contributions/")
        ):
            fail(f"asset over 200 KB: {ref} ({size} bytes)")
    print(f"Total referenced local payload: {total_bytes} bytes")

    # Unreferenced local assets (icons/projects) — likely dead weight.
    for asset in sorted((ROOT / "assets").rglob("*")):
        if asset.is_file() and asset.suffix in (".svg", ".webp", ".png"):
            rel = str(asset.relative_to(ROOT))
            if rel not in text:
                warn(f"local asset not referenced by README: {rel}")

    # Every local SVG must be valid XML with a viewBox, no scripts, and no
    # external resource references. Generated metrics SVGs get their
    # viewBox from the workflow post-processing step; warn (don't fail)
    # for those until the next workflow run regenerates them.
    for svg in sorted((ROOT / "assets").rglob("*.svg")):
        rel = str(svg.relative_to(ROOT))
        try:
            root = ET.parse(svg).getroot()
        except ET.ParseError as exc:
            fail(f"invalid SVG XML: {rel}: {exc}")
            continue
        if "viewBox" not in root.attrib:
            if rel.startswith("assets/metrics/"):
                warn(f"generated SVG without viewBox (fixed by workflow): {rel}")
            else:
                fail(f"SVG without viewBox: {rel}")
        raw = svg.read_text(encoding="utf-8")
        if "<script" in raw.lower() or "javascript:" in raw.lower():
            fail(f"SVG contains script: {rel}")
        if re.search(r'(?:href|xlink:href)\s*=\s*"https?://', raw) or "url(http" in raw:
            fail(f"SVG references an external URL: {rel}")


# -------------------------------------------------------------- workflows
KNOWN_NODE20_CHECKOUT_SHA = "11d5960a326750d5838078e36cf38b85af677262"  # v4.4.0

def check_workflows():
    wf_dir = ROOT / ".github" / "workflows"
    crons = {}
    for wf in sorted(wf_dir.glob("*.yml")):
        rel = str(wf.relative_to(ROOT))
        content = wf.read_text(encoding="utf-8")
        if yaml is None:
            fail(f"PyYAML missing — cannot parse {rel}")
            continue
        try:
            data = yaml.safe_load(content)
        except yaml.YAMLError as exc:
            fail(f"invalid YAML: {rel}: {exc}")
            continue
        if not isinstance(data, dict) or "jobs" not in data:
            fail(f"workflow has no jobs: {rel}")
            continue

        # Triggers.
        on = data.get("on") or data.get(True)  # YAML 1.1 parses `on:` as True
        triggers = list(on) if isinstance(on, (list, dict)) else [on]
        if "workflow_dispatch" not in triggers and wf.name != "validate.yml":
            fail(f"{rel} is missing workflow_dispatch")
        if "schedule" in triggers:
            for entry in on["schedule"]:
                cron = entry.get("cron", "")
                if not re.match(r"^(\S+\s+){4}\S+$", cron.strip()):
                    fail(f"{rel} has a malformed cron: {cron!r}")
                if cron in crons:
                    fail(f"cron collision: {rel} and {crons[cron]} both use {cron!r}")
                crons[cron] = rel

        # Permissions.
        perms = data.get("permissions")
        if wf.name == "validate.yml":
            if perms != "contents: read" and not (
                isinstance(perms, dict) and perms.get("contents") == "read"
            ):
                fail(f"{rel} should be read-only (contents: read)")
        else:
            if perms != "contents: write" and not (
                isinstance(perms, dict) and perms.get("contents") == "write"
            ):
                fail(f"{rel} should request contents: write only")

        # Concurrency for the two asset-generating workflows.
        if wf.name in ("metrics.yml", "contribution-snake.yml"):
            if "concurrency" not in data:
                fail(f"{rel} is missing a concurrency group")

        # Action pins: every `uses:` must be a 40-hex SHA, never a tag.
        for m in re.finditer(r"uses:\s*([^\s#]+)", content):
            ref = m.group(1)
            if "@" not in ref:
                fail(f"{rel} uses an unpinned action: {ref}")
                continue
            _name, pin = ref.rsplit("@", 1)
            if not re.fullmatch(r"[0-9a-f]{40}", pin):
                fail(f"{rel} action is not SHA-pinned: {ref}")
            if pin == KNOWN_NODE20_CHECKOUT_SHA:
                fail(f"{rel} pins checkout v4.4.0 (Node 20, removed from runners)")

        # No non-GITHUB_TOKEN secrets.
        for m in re.finditer(r"secrets\.([A-Za-z0-9_]+)", content):
            if m.group(1) != "GITHUB_TOKEN":
                fail(f"{rel} references a non-GITHUB_TOKEN secret: {m.group(1)}")
    return crons


# ------------------------------------------------- cross-checks + secrets
def check_cross_refs(text):
    # README references to generated metrics files must match the filenames
    # the metrics workflow produces.
    metrics_wf = ROOT / ".github" / "workflows" / "metrics.yml"
    if metrics_wf.exists():
        produced = set(re.findall(r"filename:\s*(\S+)", metrics_wf.read_text()))
        for ref in re.findall(r"assets/metrics/[A-Za-z0-9_./-]+\.svg", text):
            if ref not in produced:
                fail(f"README references {ref} but metrics.yml produces {sorted(produced)}")

    # README snake references must match the snake workflow outputs.
    snake_wf = ROOT / ".github" / "workflows" / "contribution-snake.yml"
    if snake_wf.exists():
        produced = set()
        for m in re.finditer(r"assets/contributions/([A-Za-z0-9_.-]+\.svg)", snake_wf.read_text()):
            produced.add("assets/contributions/" + m.group(1))
        for ref in re.findall(r"assets/contributions/[A-Za-z0-9_./-]+\.svg", text):
            if ref not in produced:
                fail(f"README references {ref} but contribution-snake.yml produces {sorted(produced)}")


def check_secrets():
    patterns = {
        r"ghp_[A-Za-z0-9]{20,}": "GitHub personal access token",
        r"github_pat_[A-Za-z0-9_]{20,}": "GitHub fine-grained token",
        r"AKIA[0-9A-Z]{16}": "AWS access key",
        r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----": "private key",
        r"xox[baprs]-[A-Za-z0-9-]{10,}": "Slack token",
        r"sk-[A-Za-z0-9]{20,}": "secret API key",
    }
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or ".git/" in str(path):
            continue
        if path.suffix in (".svg", ".webp", ".png"):
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for pattern, label in patterns.items():
            if re.search(pattern, content):
                fail(f"possible {label} in {path.relative_to(ROOT)} (value not shown)")


def check_internal_links(text):
    for m in re.finditer(r"\]\((?!https?://|#|mailto:)([^)\s]+)\)", text):
        target = m.group(1).split("#")[0]
        if not target:
            continue
        if not (ROOT / target).exists():
            fail(f"internal link target missing: {target}")


def main():
    text = check_readme()
    if text:
        check_assets(text)
        check_cross_refs(text)
        check_internal_links(text)
    check_workflows()
    check_secrets()
    print(f"\n{len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
