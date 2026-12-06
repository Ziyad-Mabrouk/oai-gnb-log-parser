# OAI gNB log parser

Prometheus exporter for the statistics files written by the OpenAirInterface (OAI) gNB:

| File | Written by (OAI) | Content |
|---|---|---|
| `nrMAC_stats.log` | `nrmac_stats_thread`, `dump_mac_stats` | Per UE MAC stats, per cell scheduler timings |
| `nrL1_stats.log` | `nrL1_stats_thread`, `dump_*_stats`, `dump_L1_meas_stats` | I0 per PRB, DLSCH/ULSCH per UE, L1 timings |
| `nrRRC_stats.log` | `write_rrc_stats`, `dump_du_info` | Cell configuration |

The exporter reads the three files from `/oai-gnb-logs/` each time `/metrics` is requested (port 9090) and exports their current values. Metrics are rebuilt on each request, so values of UEs that left are not kept.

## Branches and images

The format of the stats files changes with OAI releases, so the parser has one branch per OAI weekly tag it was validated for (`2026.w46`, `2026.w49`, ...). Each push builds and pushes the image `ghcr.io/ziyad-mabrouk/oai-gnb-log-parser:<branch>` (`.github/workflows/build.yml`). Use the image of the branch matching the OAI version of the gNB, or the closest older one.

`master` follows the most recent parser branch and holds the format change detection (see below).

## Running

The exporter must see the directory where the gNB writes its stats files, e.g. as a sidecar container sharing that directory:

```sh
docker run --rm -p 9090:9090 -v /path/to/gnb/stats:/oai-gnb-logs ghcr.io/ziyad-mabrouk/oai-gnb-log-parser:2026.w49
curl -s localhost:9090/metrics | grep ^oai_gnb
```

A missing file is skipped: the other files are still exported.

## Metrics

All metrics are gauges prefixed with `oai_gnb_`.

| Source | Metrics | Labels |
|---|---|---|
| MAC, per UE | `mac_ph`, `mac_pcmax`, `mac_avg_rsrp`, `mac_avg_sinr_db`, `mac_cqi`, `mac_ri`, `mac_pmi` | `rnti` (`index` for PMI) |
| MAC, DL per UE | `mac_dlsch_rounds_a`..`_h`, `mac_dlsch_errors`, `mac_pucch0_dtx`, `mac_pucch_snr_avg_db`, `mac_pucch_snr_delta_db`, `mac_pucch_rssi`, `mac_dl_bler`, `mac_dl_mcs`, `mac_dl_cce_fail` | `rnti` |
| MAC, UL per UE | `mac_ulsch_rounds_a`..`_h`, `mac_ulsch_errors`, `mac_ulsch_dtx`, `mac_ul_bler`, `mac_ul_mcs`, `mac_ul_mcs_index`, `mac_qm`, `mac_delta_mcs`, `mac_nprb`, `mac_ul_snr_avg_db`, `mac_ul_snr_delta_db`, `mac_ul_rssi`, `mac_ul_cce_fail` | `rnti` |
| MAC, traffic per UE | `mac_dl_goodput_mbps`, `mac_ul_goodput_mbps`, `mac_lcid_active`, `mac_lcid_tx_bytes`, `mac_lcid_rx_bytes` | `rnti` (`lcid`) |
| MAC, scheduler timings | `mac_cpu_us`, `mac_cpu_trials` | `cell`, `name`, `stat` |
| L1, noise | `l1_total_prbs`, `l1_blacklisted_prbs_total`, `l1_blacklisted_prbs_ratio`, `l1_i0_noise_offset_db`, `l1_i0_max_db`, `l1_i0_min_db`, `l1_i0_avg_db`, `l1_i0_avg_antenna_db`, `l1_prach_i0_db` | `prb`, `prb_index`, `antenna` |
| L1, per UE | `l1_dlsch_current_qm`, `l1_dlsch_current_ri`, `l1_dlsch_tx_bytes`, `l1_ulsch_power`, `l1_ulsch_noise_power`, `l1_ulsch_power_antenna`, `l1_ulsch_noise_power_antenna`, `l1_ulsch_sync_pos` | `rnti` (`antenna`) |
| L1, timings | `l1_cpu_us`, `l1_cpu_trials` | `name`, `stat` |
| RRC | `rrc_arfcn`, `rrc_ssb_arfcn`, `rrc_scs_khz` | |

Notes:

- HARQ rounds: one metric per round printed by OAI, from 1 (`disable_harq`) to 8 (`dl_harq_round_max`/`ul_harq_round_max`).
- Blacklisted PRBs (printed `X` by OAI) are not exported, and the other PRBs keep their index.
- Timings (`*_cpu_us`, `*_cpu_trials`) come from the `print_meas_log` lines. `name` is the OAI label (`L1 Rx job`, `ULSCH decoding`, `dlsch scheduler`, ...), `stat` is one of `avg`, `max`, `std`, `min`, `d1`, `q1`, `median`, `q3`, `d9`, in microseconds of elapsed time (not CPU time). Any label is exported, so new OAI labels need no parser change. These lines only exist when the gNB runs with `-q` (cumulative since start) or `-q N` (reset every N seconds).

## Format change detection

OAI may change the stats file formats in any weekly tag. A changed line is no longer matched by the parser and its metrics silently disappear (or, in the worst case, values are assigned to the wrong UE). The workflow `.github/workflows/oai-log-change-report.yml` detects these changes before a new OAI version is deployed.

Every Monday (and on demand), it runs `scripts/oai_log_change_report.py`, which compares the tag stored in `OAI_REVIEWED_TAG` (last OAI tag checked against the parser) with the latest OAI weekly tag:

- For each OAI function writing the stats files (`PRODUCERS` in the script), it extracts the string literals of the function at both tags and diffs them. Functions are looked up by name in the whole OAI tree, so moves are reported and missing functions are flagged.
- Labels passed to `print_meas_log` are marked `[label]`: a function whose labels only changed is reported but does not fail the run, since the parser exports any label.
- Other added or removed log lines under `openair1/` and `openair2/` are listed as hints.

Run outcome:

| Result | Meaning |
|---|---|
| ✓, "No OAI tag newer than ..." | Nothing new since the reviewed tag |
| ✓ | New tags, no stats format change (label only changes may be listed) |
| ✗, exit code 1 | A stats format changed: review needed. The run fails every week until `OAI_REVIEWED_TAG` is updated |
| ✗, exit code 2 | Script error (OAI repository unreachable, tag in `OAI_REVIEWED_TAG` not found, ...) |

The report is shown in the run summary and kept 90 days as the `oai-log-change-report` artifact. More details and limitations: [CHANGE-DETECTION.md](CHANGE-DETECTION.md).

To run it locally:

```sh
python3 scripts/oai_log_change_report.py --from-tag 2026.w48 --to-tag 2026.w49 --output /tmp/oai-report.md
```

## Reacting to a detected format change

1. Read the report of the failed run:

   ```sh
   gh run list -R Ziyad-Mabrouk/oai-gnb-log-parser -w oai-log-change-report.yml -L 1
   gh run view <run id> -R Ziyad-Mabrouk/oai-gnb-log-parser
   ```

   The "Stats file formats" section shows, for each changed function, the diff of its format strings (`-` old tag, `+` new tag).

2. Check whether the parser reads the changed lines: search `gnb-log-parser.py` for the regex matching each changed format string. A change on a line the parser does not read (e.g. a new field on a line it ignores) needs no parser change.

3. If the parser is not affected, record the review on `master`:

   ```sh
   git checkout master
   echo 2026.w50 > OAI_REVIEWED_TAG
   git commit -m "Review OAI 2026.w50" OAI_REVIEWED_TAG
   git push origin master
   ```

4. If the parser is affected, create the branch of the new OAI tag from the latest parser branch and adapt the regexes:

   ```sh
   git checkout -b 2026.w50 2026.w49
   ```

   - Keep the regexes compatible with the older format when possible (optional groups), so the image also works with older gNBs.
   - Test with a stats file of the new OAI version (from a gNB, or rendered with the new OAI format strings) and compare `/metrics` before and after the change: the metrics of unchanged lines must stay identical.
   - Set `OAI_REVIEWED_TAG` to the new tag in the same branch, then push and move `master` to it:

   ```sh
   echo 2026.w50 > OAI_REVIEWED_TAG
   git commit -am "Review OAI 2026.w50"
   git push -u origin 2026.w50
   git checkout master
   git merge --ff-only 2026.w50
   git push origin master
   ```

   The push builds the image `:2026.w50`; use it for gNBs running this OAI version.

5. If a function is reported missing (⚠️), it was renamed or removed in OAI: find what now writes the corresponding lines, update `PRODUCERS` in `scripts/oai_log_change_report.py`, then proceed as above.
