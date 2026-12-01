#!/usr/bin/env python3
"""Regenerate DARK-APOGEE-WALKTHROUGH.md from the per-act guides in solution/.

The guides in solution/ are the source of truth. This script concatenates them into a
single, self-contained walkthrough: it adds a table of contents, an explicit HTML anchor
before each section, and rewrites each guide's "Next Step" link (which points at the next
solution/NN_*.md file) into an in-file anchor link — so the combined document reads as one
continuous walkthrough rather than a pile of broken cross-file links.

Run this after editing any solution/*.md file:

    python3 scripts/build_walkthrough.py
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOL = ROOT / "solution"
OUT = ROOT / "DARK-APOGEE-WALKTHROUGH.md"

# Ordered by filename (00_, 01_, ... 07_) - this IS the act sequence.
GUIDES = [p.stem for p in sorted(SOL.glob("[0-9][0-9]_*.md"))]

sections = []
titles = {}
for g in GUIDES:
    text = (SOL / f"{g}.md").read_text().rstrip("\n")
    m = re.match(r"^#\s+(.+)$", text.splitlines()[0])
    titles[g] = m.group(1).strip() if m else g
    sections.append((g, text))


def relink(text: str) -> str:
    """[NN_name.md](NN_name.md) -> [Title](#NN_name) - keeps "Next Step" links working
    inside the single combined file instead of pointing at a separate file on disk."""
    def repl(m):
        stem = m.group(1)[:-3]
        return f"[{titles.get(stem, stem)}](#{stem})"
    return re.sub(r"\[(\d\d_[a-zA-Z0-9_]+\.md)\]\(\1\)", repl, text)


header = """# DARK APOGEE — Full Walkthrough

One continuous engagement, external web app to fleet-wide satellite command authority. This is
the single-file edition of the eight guides in [`solution/`](solution/); each section below is
the corresponding `solution/NN_*.md` file, kept in sync with it. See [README.md](README.md) for
setup and architecture, and [CONTRACT.md](CONTRACT.md) for the exact IPs/ports/credentials this
walkthrough assumes.

**Chain:** IDOR → VPN pivot → unauthenticated telecommand → firmware key recovery → fleet key
reuse → relay command injection + cron privesc → isolated-satellite control → contact-window forgery.

## Contents

"""
header += "\n".join(f"{i}. [{titles[g]}](#{g})" for i, g in enumerate(GUIDES, start=1)) + "\n"

out = [header, "\n---\n"]
for i, (g, text) in enumerate(sections):
    out.append(f'\n<a id="{g}"></a>\n\n{relink(text)}\n')
    if i < len(sections) - 1:
        out.append("\n---\n")

OUT.write_text("".join(out).rstrip() + "\n")
print(f"wrote {OUT.relative_to(ROOT)} from {len(GUIDES)} guides")
