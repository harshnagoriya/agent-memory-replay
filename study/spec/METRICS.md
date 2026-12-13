# Reading the CSVs

Both files use the scenario identifier and seed. Each seed covers 48 scenarios. The analysis uses integer counts before calculating percentages.

| Field | Meaning |
|---|---|
| srr_stale / srr_reads | Stale probes divided by all probes of affected units |
| uwr_hidden / uwr_unit_steps | Withheld probes divided by probes of unaffected units |
| impacted_withheld | Affected probes that returned no current value |
| tp, fp, fn | Correct marks, unnecessary marks and missed marks at correction time |
| success / success_n | Matches to the expected workflow effects among eligible scenarios |
| sic_bad / committed | Commits based on stale inputs divided by all commits |
| dup, extra_effects | Repeated commits and excess effects |
| meta_total_bytes / meta_units | Serialized metadata bytes per unit |
| rebuilt | Number of units the method rebuilt |

The omission rows contain both memory and result counters. The other five settings test acceptance checks (accept), ownership checks (fence) and duplicate suppression (idem). A 1 enables the check. Blank memory counters in those five settings mean the counters were not collected. Zero means a measured count of zero.

The omission mask removes direct source links only. One missed source link can leave many dependent units reachable as current. The experiment keeps the task inputs and event sequence fixed when it varies the checks. The CSVs contain measurements from this implementation, so an exact replay tests repeatability. Independent validation would require a separate evaluator or implementation.
