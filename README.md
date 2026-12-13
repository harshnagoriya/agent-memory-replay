# Agent memory replay

[**Read the author manuscript**](paper/source_changes-public.pdf) · [Study guide](paper/README.md) · [BibTeX](paper/citation.bib)

When a travel agent corrects a spending limit, a booking worker may already have a quote based on the old limit. This experiment asks two questions. Can another agent still read the obsolete quote? Can the worker get a result accepted using that quote?

Synthetic experiments for *When a Source Changes: Correcting Agent Memory and Validating Delegated Results* by Harsh Sanjaykumar Nagoriya and Sushma Chowdary Mallampati.

## Run one case

Use Python 3.12 in a fresh virtual environment. On Windows use `.venv\Scripts\python.exe` in place of `.venv/bin/python`. After installing PyYAML, both checks work offline.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python reproduce.py --quick
```

The [travel-booking scenario](study/scenarios/suite/travel_booking/out_of_order-6.yaml) changes the limit, then delivers an older version. With a complete dependency index, none of the 290 affected reads returns stale content. The system holds the worker's result for rework. Under the fixed 10% omission setting, the index misses a link. In this particular example, 141 of 290 affected reads return stale content and the system accepts one stale result.

## Reproduce the study subset

```sh
.venv/bin/python reproduce.py --out results
```

Use a new output directory, or omit `--out results` for a temporary run. The runner compares the regenerated rows with the two reference CSVs. It exits with an error on a mismatch. Reference checks used Python 3.12.16 and PyYAML 6.0.3. The GitHub workflow runs a quick check and a full replay.

### What to check

The 480 scripted scenarios span four domains, 12 event profiles and ten seeds. Four omission settings and five combinations of admission, ownership and duplicate checks produce 4,320 rows in [ablation_counts.csv](analysis/ablation_counts.csv). Forty scenarios have no returning result, leaving 440 for the workflow comparison.

| Probability of omitting a direct link | Stale affected reads | Stale-input commits / all commits | Successful workflows |
|---:|---:|---:|---:|
| 0 | 0.0% | 0 / 253 | 440 / 440 |
| 0.10 | 8.5% | 17 / 265 | 422 / 440 |
| 0.25 | 22.8% | 52 / 298 | 397 / 440 |
| 0.50 | 45.3% | 96 / 337 | 363 / 440 |

The [replay script](analysis/replay.py) uses a hash of the scenario, source and unit to omit links from the reverse lookup. The forward graph stays intact for scoring. An affected read probes a unit touched by a change at or before that step. A withheld answer counts as unavailable. To reproduce the stale percentage, divide the total stale reads by the affected reads within each seed, then average the ten rates. Pooling all seeds first gives a different percentage.

The [granularity comparison](analysis/granularity.csv) contains 960 rows. Each scenario runs once with field-aware item tracking (B4) and once with unit tracking (M). Both prevented stale reads with complete dependencies. B4 withheld 21.6% of unaffected reads and M withheld none. Serialized metadata averaged 16.4 and 96.2 bytes per unit, respectively. The unit policy still withheld some affected reads.

### Inspect the implementation

- [Memory manager](study/src/coherence/manager.py) follows dependencies and updates derived units.
- [Return checks](study/src/authority/methods.py) evaluate permissions, inputs, ownership and repeated requests.
- [Memory scoring](study/src/runners/memory_runner.py) and [workflow scoring](study/src/runners/authority_runner.py) compare observations with the scripted reference.
- [Metric definitions](study/spec/METRICS.md) explain the counters and scope.

The reference CSV for granularity retains the comparison fields from the study runs and excludes machine-specific timings. The original scripted replay code and fictional input scenarios accompany the verification runner. The optional embedding method in the baseline source is unused. Neither command calls a model, performs a real booking or downloads benchmark data. This release covers the synthetic memory and return checks only. It excludes LongMemEval, model judgments, live model runs and performance measurements. Results describe these workloads and do not estimate production failure rates.

## Citation and verification

See the [version 1.0.0 notes](RELEASE_NOTES.md) for the scope of this dataset and its replay code. Use [CITATION.cff](CITATION.cff) for attribution and include the Git commit in any report of a reproduction attempt. The [checksum manifest](SHA256SUMS.txt) covers all tracked files except itself.
