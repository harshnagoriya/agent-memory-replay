# Version 1.0.0

*When a Source Changes: Correcting Agent Memory and Validating Delegated Results*

The release includes 480 fictional scenarios, the Python implementation and two tables of reference measurements. The quick example shows how one missing dependency can affect a later read and the result of a booking request.

Run the commands in the [README](README.md) with Python 3.12 and PyYAML 6.0.3. The full replay checks 4,320 rows for dependency omissions and return policies, then checks 960 rows for item-level and unit-level tracking. At the 10% omission setting, the mean stale-read rate across seeds is 8.5% and 17 of 265 commits use stale inputs.

These checks cover the scripted experiments. They exclude external benchmarks, model-generated answers, model judgments and timing comparisons.
