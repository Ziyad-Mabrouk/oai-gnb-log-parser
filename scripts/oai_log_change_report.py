#!/usr/bin/env python3
"""Report changes to OAI log-producing source lines between weekly tags.

This is a review aid: it never edits the parser or creates a commit/PR.
"""

from __future__ import annotations

import argparse
import difflib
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
# Functions writing the stats files, located by name anywhere in the tree so
# that a move to another file or directory is still tracked.
PRODUCERS = {
    "nrMAC_stats.log": ["nrmac_stats_thread", "dump_mac_stats"],
    "nrL1_stats.log": ["nrL1_stats_thread", "dump_L1_meas_stats", "dump_nr_I0_stats",
                       "dump_pdsch_stats", "dump_pusch_stats"],
    # Timing lines of both files: their format is read by the parser, their labels are not
    "nrL1_stats.log, nrMAC_stats.log": ["print_meas_log_header", "print_meas_log"],
    "nrRRC_stats.log": ["write_rrc_stats", "print_rrc_meas", "print_meas_result_quantity", "dump_du_info"],
}
# Literals passed to these calls go to the console log, not to the stats files.
SKIP_CALLS_RE = re.compile(r"^(?:LOG_[A-Z_]+|AssertFatal|DevAssert|AssertError)$")
# Literals passed to these calls are measurement labels: the parser exports any
# label, so a label change is reported but does not count as a format change.
LABEL_CALLS_RE = re.compile(r"^print_meas_log$")
LABEL_PREFIX = "[label] "
C_TOKEN_RE = re.compile(
    r'(?P<str>"(?:\\.|[^"\\\n])*")|(?P<chr>\'(?:\\.|[^\'\\\n])*\')'
    r"|(?P<com>//[^\n]*|/\*.*?\*/)|(?P<id>[A-Za-z_]\w*)|(?P<p>[(){};,])|(?P<ws>\s+)|(?P<o>.)",
    re.S,
)
NOT_FOUND = "<NOT FOUND>"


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


def find_function(repo: Path, tag: str, name: str) -> tuple[str, str] | None:
    """Return (path, source) of the first non-test C definition of `name` at `tag`."""
    grep = subprocess.run(["git", "-C", str(repo), "grep", "-l", "-E", rf"\b{name}\s*\(", tag, "--", "*.c"],
                          text=True, capture_output=True)
    for row in grep.stdout.splitlines():
        path = row.split(":", 1)[1]
        if "/SIMULATION/" in path or "/tests/" in path:
            continue
        src = run(["git", "-C", str(repo), "show", f"{tag}:{path}"])
        header = re.search(rf"^[A-Za-z_][^;{{}}()]*\b{name}\s*\([^;{{]*\)\s*\{{", src, re.M)
        if not header:
            continue
        depth = 0
        for tok in C_TOKEN_RE.finditer(src, header.end() - 1):
            if tok.group("p") == "{":
                depth += 1
            elif tok.group("p") == "}":
                depth -= 1
                if depth == 0:
                    return path, src[header.start():tok.end()]
    return None


def output_literals(body: str) -> list[str]:
    """Ordered string literals of a function body, adjacent literals and PRI* macros joined."""
    result: list[str] = []
    calls: list[str] = []
    last_id = ""
    current: list[str] | None = None

    def flush() -> None:
        nonlocal current
        if current and any(part.startswith('"') for part in current) \
                and not any(SKIP_CALLS_RE.match(call) for call in calls):
            literal = "".join(part[1:-1] if part.startswith('"') else f"<{part}>" for part in current)
            # The innermost named call decides: parentheses without a name are skipped
            innermost = next((call for call in reversed(calls) if call), "")
            result.append(LABEL_PREFIX + literal if LABEL_CALLS_RE.match(innermost) else literal)
        current = None

    for tok in C_TOKEN_RE.finditer(body):
        kind, text = tok.lastgroup, tok.group()
        if kind in ("ws", "com"):
            continue
        if kind == "str" or (kind == "id" and text.startswith("PRI")):
            current = (current or []) + [text]
            continue
        flush()
        if kind == "id":
            last_id = text
            continue
        if text == "(":
            calls.append(last_id)
        elif text == ")" and calls:
            calls.pop()
        last_id = ""
    flush()
    return result


def producer_signatures(repo: Path, tag: str) -> dict[tuple[str, str], tuple[str, list[str]]]:
    """Map (stats file, function) to (source path, output literals) at `tag`."""
    sigs = {}
    for log, names in PRODUCERS.items():
        for name in names:
            found = find_function(repo, tag, name)
            sigs[(log, name)] = (found[0], output_literals(found[1])) if found else (NOT_FOUND, [])
    return sigs


def producer_report(old_sigs: dict, new_sigs: dict) -> tuple[list[str], int, int]:
    """Markdown section listing literal changes per producer, the number of changed
    producers and the number of producers whose measurement labels only changed."""
    out: list[str] = []
    changed = 0
    labels_only = 0
    for key, (new_path, new_lits) in new_sigs.items():
        old_path, old_lits = old_sigs[key]
        log, name = key
        if old_path == new_path == NOT_FOUND:
            continue  # absent from both tags: nothing changed
        if new_path == NOT_FOUND:
            changed += 1
            out += [f"### ⚠️ `{log}`: function `{name}` not found", "",
                    "Renamed, removed or moved out of reach: update `PRODUCERS` and check the parser.", ""]
            continue
        if (old_path, old_lits) == (new_path, new_lits):
            continue
        if old_path == new_path and [lit for lit in old_lits if not lit.startswith(LABEL_PREFIX)] \
                == [lit for lit in new_lits if not lit.startswith(LABEL_PREFIX)]:
            labels_only += 1
            out += [f"### `{log}`: `{name}` (`{new_path}`), measurement labels only", "",
                    "Exported by the parser whatever the label: no parser change needed.", ""]
        else:
            changed += 1
            out += [f"### `{log}`: `{name}` (`{new_path}`)", ""]
        if old_path != new_path:
            out += [f"Moved from `{old_path}`.", ""]
        delta = [line for line in difflib.unified_diff(old_lits, new_lits, lineterm="", n=1)
                 if not line.startswith(("---", "+++"))]
        if delta:
            out += ["```diff", *delta, "```", ""]
    return out, changed, labels_only


def markdown_report(old_tag: str, new_tag: str, changes: list[Change], repository: str,
                    producers: tuple[list[str], int, int] = ([], 0, 0)) -> str:
    added = [change for change in changes if change.kind == "added"]
    removed = [change for change in changes if change.kind == "removed"]
    producer_lines, producers_changed, producers_labels_only = producers
    out = [
        f"# OAI log format watch: {old_tag} → {new_tag}",
        "",
        f"Source repository: `{repository}`. Static report based on changed lines containing log calls or format strings.",
        "Suggested fields are hints from the source code; confirm them before changing the parser.",
        "",
        f"- Changed stats file producer functions: **{producers_changed}**",
        f"- Producer functions with measurement label changes only: **{producers_labels_only}**",
        f"- Added log lines detected: **{len(added)}**",
        f"- Removed log lines detected: **{len(removed)}**",
        "",
        "## Stats file formats",
        "",
        "String literals of the functions writing `nrMAC_stats.log`, `nrL1_stats.log` and `nrRRC_stats.log`.",
        "",
    ]
    out += producer_lines or ["No change.", ""]
    out += ["## Other log lines (heuristic hints)", ""]
    if not changes:
        out += ["No log producer change detected in the watched scope.", ""]
    for kind, group in (("Added", added), ("Removed", removed)):
        out += [f"### {kind}", ""]
        if not group:
            out += ["None.", ""]
            continue
        for item in group:
            out += [f"#### `{item.path}`", "", "```c", item.line, "```", ""]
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
    parser.add_argument("--from-tag", help="Previous weekly tag (default: tag in --reviewed-tag-file, "
                                           "else second to last tag found)")
    parser.add_argument("--to-tag", help="Target weekly tag (default: last tag found)")
    parser.add_argument("--output", default="oai-log-change-report.md")
    parser.add_argument("--fail-on-producer-change", action="store_true",
                        help="Exit with code 1 if a stats producer function changed")
    parser.add_argument("--reviewed-tag-file", default="OAI_REVIEWED_TAG",
                        help="File holding the last OAI tag checked against the parser")
    opts = parser.parse_args()

    tags = weekly_tags(opts.repository)
    if len(tags) < 2:
        raise RuntimeError(f"Fewer than two weekly tags found in {opts.repository}")
    reviewed = Path(opts.reviewed_tag_file)
    # Comparing from the last reviewed tag keeps a change reported until it is reviewed,
    # even if a week is skipped or OAI publishes no new tag.
    old_tag = opts.from_tag or (reviewed.read_text().strip() if reviewed.is_file() else tags[-2])
    new_tag = opts.to_tag or tags[-1]
    if old_tag not in tags or new_tag not in tags:
        raise RuntimeError(f"Requested tags not found. Recent tags: {', '.join(tags[-8:])}")
    output = Path(opts.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if old_tag == new_tag:
        output.write_text(f"# OAI log format watch: {new_tag}\n\nNo OAI tag newer than {old_tag}.\n", encoding="utf-8")
        print(f"Report written: {output} (no tag newer than {old_tag})")
        return 0

    with tempfile.TemporaryDirectory(prefix="oai-log-watch-") as temp:
        repo = Path(temp) / "oai"
        run(["git", "init", "--quiet", str(repo)])
        run(["git", "-C", str(repo), "remote", "add", "origin", opts.repository])
        run(["git", "-C", str(repo), "fetch", "--quiet", "--depth", "1", "origin", f"refs/tags/{old_tag}:refs/tags/{old_tag}", f"refs/tags/{new_tag}:refs/tags/{new_tag}"])
        diff = run(["git", "-C", str(repo), "diff", "--no-ext-diff", "--unified=0", old_tag, new_tag, "--", "openair1", "openair2"])
        producers = producer_report(producer_signatures(repo, old_tag), producer_signatures(repo, new_tag))

    report = markdown_report(old_tag, new_tag, parse_diff(diff), opts.repository, producers)
    output.write_text(report, encoding="utf-8")
    print(f"Report written: {output} ({old_tag} → {new_tag})")
    if opts.fail_on_producer_change and producers[1]:
        # Distinct from errors (exit 2) so CI can flag the run for review.
        print(f"Stats formats changed: {producers[1]} function(s) to review", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(2)
