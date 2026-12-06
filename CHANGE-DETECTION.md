# OAI log format change detection

Every Monday, the workflow `.github/workflows/oai-log-change-report.yml` compares the last OAI tag reviewed against the parser, stored in `OAI_REVIEWED_TAG`, with the most recent OAI weekly tag (without this file: the two most recent tags). A format change thus keeps failing the run until it is reviewed, even if a week is skipped. When no newer tag exists, the run succeeds with a short report. The report has two parts:

1. **Stats file formats**: for each function writing `nrMAC_stats.log`, `nrL1_stats.log` or `nrRRC_stats.log` (`PRODUCERS` list in the script), the string literals of the function are extracted at both tags and compared. The function is looked up by name in the whole repository: a move to another file is reported, and a missing function is highlighted (⚠️). Labels passed to `print_meas_log` (L1 CPU measurements) are marked `[label]`: the parser exports any label, so a function whose labels only changed is listed apart and does not fail the run.
2. **Other log lines (heuristic hints)**: added/removed log lines under `openair1/` and `openair2/`, with the source identifiers that may match new fields.

The report is shown in the GitHub Actions run summary and can be downloaded as an artifact (kept 90 days). With `--fail-on-producer-change`, the run fails (code 1) when a stats producer function changed, which triggers the usual GitHub notification; code 2 is kept for errors. The workflow does not change the parser, creates no commit or pull request and uses no repository secret. The script can also be run locally:

```sh
python3 scripts/oai_log_change_report.py --from-tag 2026.w45 --to-tag 2026.w46 --output /tmp/oai-report.md
```

After reviewing a report (and updating the parser if needed), record the reviewed tag on the default branch:

```sh
echo 2026.w50 > OAI_REVIEWED_TAG
git commit -m "Review OAI 2026.w50" OAI_REVIEWED_TAG
```

The OAI repository can be changed with `--repository` or the `OAI_REPOSITORY` environment variable.

## Scope and limitations

- Code lines are static hints. Macros, formats built over several lines and runtime conditions can prevent a complete detection.
- Suggested names are source identifiers, not confirmed log fields.
- The heuristic part covers `openair1/` and `openair2/`; the formats part has no such limit, but a new producer function must be added to `PRODUCERS`.
- A literal change with no effect on the output (e.g. `%d` → `%u`) also shows up in the report.
- The report prepares a human review; no parser regex is generated or applied automatically.
