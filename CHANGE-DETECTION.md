# OAI log format change detection

Every Monday, the workflow `.github/workflows/oai-log-change-report.yml` compares the two most recent OAI weekly tags. It watches the C/C++ files under `openair1/` and `openair2/`, then writes a report with the added/removed log lines and the source identifiers that may match new fields.

The report can be downloaded as an artifact of the GitHub Actions run (kept 90 days). The workflow does not change the parser, creates no commit or pull request and uses no repository secret. The script can also be run locally:

```sh
python3 scripts/oai_log_change_report.py --from-tag 2026.w45 --to-tag 2026.w46 --output /tmp/oai-report.md
```

The OAI repository can be changed with `--repository` or the `OAI_REPOSITORY` environment variable.

## Scope and limitations

- Code lines are static hints. Macros, formats built over several lines and runtime conditions can prevent a complete detection.
- Suggested names are source identifiers, not confirmed log fields.
- Detection covers log producers in `openair1/` and `openair2/`. If the stats code moves elsewhere, the scope must be widened.
- The report prepares a human review; no parser regex is generated or applied automatically.
