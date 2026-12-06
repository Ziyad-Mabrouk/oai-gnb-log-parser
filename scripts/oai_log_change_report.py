#!/usr/bin/env python3
"""Report changes to OAI log-producing source lines between weekly tags.

This is a review aid: it never edits the parser or creates a commit/PR.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_REPOSITORY = "https://gitlab.eurecom.fr/oai/openairinterface5g.git"
TAG_RE = re.compile(r"^(\d{4})\.w(\d{1,2})$")
LOG_CALL_RE = re.compile(
    r"\b(?:LOG_[A-Z]+|LOG_[A-Z]+_[A-Z]+|printf|fprintf|snprintf|asprintf)\s*\("
)
FORMAT_RE = re.compile(r'"((?:\\.|[^"\\])*)"')
CONVERSION_RE = re.compile(r"%(?:[-+#0 ]?\d*(?:\.\d+)?(?:hh|h|ll|l|z|t|j)?[diuoxXfFeEgGaAcsp])")
IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
RELEVANT_PATH_PREFIXES = (
    "openair1/PHY/NR_TRANSPORT/",
    "openair1/PHY/NR_ESTIMATION/",
    "openair2/LAYER2/NR_MAC_gNB/",
    "openair2/RRC/NR/",
)
STATS_HINT_RE = re.compile(
    r"\b(?:stats?|BLER|DLSCH|ULSCH|MCS|CQI|PMI|HARQ|goodput|PRB|I0|SNR|RSSI|"
    r"PCMAX|RSRP|PH|ARFCN|SCS|SSB|PUCCH|PRACH|CCE fail|sync_pos|current_Qm|"
    r"current_RI|total_bytes|ulsch_power|noise_power|UE RNTI)\b",
    re.IGNORECASE,
)


@dataclass
class Change:
    path: str
    line: str
    kind: str
    fields: list[str]
    suggestions: list[str]


def run(args: list[str], cwd: Path | None = None) -> str:
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"Command failed: {' '.join(args)}\n{result.stderr.strip()}")
    return result.stdout


def weekly_tags(repository: str) -> list[str]:
    output = run(["git", "ls-remote", "--tags", "--refs", repository, "refs/tags/20*.w*"])
    tags = []
    for row in output.splitlines():
        ref = row.split()[-1].removeprefix("refs/tags/")
        if TAG_RE.match(ref):
            tags.append(ref)
    return sorted(set(tags), key=lambda tag: tuple(map(int, TAG_RE.match(tag).groups())))


def extract_log_info(line: str) -> tuple[list[str], list[str]]:
    formats = FORMAT_RE.findall(line)
    fields: list[str] = []
    for fmt in formats:
        fields.extend(CONVERSION_RE.findall(fmt))
    # Prefer identifiers passed as values after the format string over words in
    # the human-readable message (which otherwise create noisy suggestions).
    value_args = re.search(r'"(?:\\.|[^"\\])*"\s*,\s*(.*)', line)
    identifiers = IDENT_RE.findall(value_args.group(1) if value_args else "")
    excluded = {"LOG", "LOG_I", "LOG_W", "LOG_E", "LOG_D", "LOG_A", "LOG_T", "printf", "fprintf"}
    identifiers = [name for name in identifiers if name not in excluded and len(name) > 1]
    # Keep suggestions conservative: identifiers are source-level hints, not confirmed log fields.
    suggestions = list(dict.fromkeys(identifiers[-12:]))
    return fields, suggestions


def is_log_line(line: str) -> bool:
    return bool(LOG_CALL_RE.search(line) or (FORMAT_RE.search(line) and "%" in line))


def parse_diff(diff: str) -> list[Change]:
    changes: list[Change] = []
    path = "(unknown path)"
    for line in diff.splitlines():
        # Track the path from both headers: deleted files have "+++ /dev/null",
        # so "--- a/" is the only place their path appears.
        if line.startswith("--- a/"):
            path = line[6:]
        elif line.startswith("+++ b/"):
            path = line[6:]
        elif line.startswith(("+", "-")) and not line.startswith(("+++", "---")):
            content = line[1:].strip()
            if not content or not is_log_line(content):
                continue
            if not path.endswith((".c", ".h", ".cc", ".cpp")) or not path.startswith(RELEVANT_PATH_PREFIXES):
                continue
            if not STATS_HINT_RE.search(content):
                continue
            fields, suggestions = extract_log_info(content)
            changes.append(Change(path, content, "added" if line[0] == "+" else "removed", fields, suggestions))
    return changes


def markdown_report(old_tag: str, new_tag: str, changes: list[Change], repository: str) -> str:
    added = [change for change in changes if change.kind == "added"]
    removed = [change for change in changes if change.kind == "removed"]
    out = [
        f"# OAI log format watch: {old_tag} → {new_tag}",
        "",
        f"Source repository: `{repository}`. Static report based on changed lines containing log calls or format strings.",
        "Suggested fields are hints from the source code; confirm them before changing the parser.",
        "",
        f"- Added log lines detected: **{len(added)}**",
        f"- Removed log lines detected: **{len(removed)}**",
        "",
    ]
    if not changes:
        out += ["No log producer change detected in the watched scope.", ""]
    for kind, group in (("Added", added), ("Removed", removed)):
        out += [f"## {kind}", ""]
        if not group:
            out += ["None.", ""]
            continue
        for item in group:
            out += [f"### `{item.path}`", "", "```c", item.line, "```", ""]
            if item.fields:
                out += [f"- Format specifiers found: `{', '.join(item.fields)}`"]
            if item.suggestions:
                out += [f"- Source identifiers to review as possible fields: `{', '.join(item.suggestions)}`"]
            out += ["- Suggestion: check whether these fields appear in the targeted stats logs, then consider a parsing rule and a matching Prometheus metric.", ""]
    out += ["## Limitations", "", "This report does not prove the actual runtime output. Formats built over several lines, indirect macros and wrapped calls may need a manual review. The parser is never changed automatically.", ""]
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=os.environ.get("OAI_REPOSITORY", DEFAULT_REPOSITORY),
                        help="Git URL or local path of the OAI source repository")
    parser.add_argument("--from-tag", help="Previous weekly tag (default: second to last tag found)")
    parser.add_argument("--to-tag", help="Target weekly tag (default: last tag found)")
    parser.add_argument("--output", default="oai-log-change-report.md")
    opts = parser.parse_args()

    tags = weekly_tags(opts.repository)
    if len(tags) < 2:
        raise RuntimeError(f"Fewer than two weekly tags found in {opts.repository}")
    old_tag = opts.from_tag or tags[-2]
    new_tag = opts.to_tag or tags[-1]
    if old_tag not in tags or new_tag not in tags:
        raise RuntimeError(f"Requested tags not found. Recent tags: {', '.join(tags[-8:])}")

    with tempfile.TemporaryDirectory(prefix="oai-log-watch-") as temp:
        repo = Path(temp) / "oai"
        run(["git", "init", "--quiet", str(repo)])
        run(["git", "-C", str(repo), "remote", "add", "origin", opts.repository])
        run(["git", "-C", str(repo), "fetch", "--quiet", "--depth", "1", "origin", f"refs/tags/{old_tag}:refs/tags/{old_tag}", f"refs/tags/{new_tag}:refs/tags/{new_tag}"])
        diff = run(["git", "-C", str(repo), "diff", "--no-ext-diff", "--unified=0", old_tag, new_tag, "--", "openair1", "openair2"])

    report = markdown_report(old_tag, new_tag, parse_diff(diff), opts.repository)
    output = Path(opts.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report, encoding="utf-8")
    print(f"Report written: {output} ({old_tag} → {new_tag})")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(2)
