# When a Source Changes: Correcting Agent Memory and Validating Delegated Results

Harsh Sanjaykumar Nagoriya and Sushma Chowdary Mallampati

[Author manuscript](source_changes-public.pdf), 9 pages. The public copy omits the contact footnote. The arXiv submission stamp is a temporary tracking number. This copy does not establish an arXiv announcement or journal publication.

## Which results can I reproduce?

The study asks when an agent may still serve a derived fact or accept work that began before a source changed. The replay tests the decisions made at those two points.

| Manuscript | Files to inspect |
| --- | --- |
| Table I. Checks on a returning result | [Receiver policies](../study/src/authority/methods.py) |
| Table II. Reads and reconstruction | [Granularity comparison](../analysis/granularity.csv) and [replay](../analysis/replay.py) |
| Tables III–IV. Ownership, duplicate suppression and event profiles | [Scenario-level counts](../analysis/ablation_counts.csv) and [runner](../reproduce.py) |

The public package covers the synthetic experiments. The LongMemEval answer judgments in Table V and the timings in Table VI are outside its scope. For an example where a missing dependency affects both the read and the returning result, start with the [travel scenario](../study/scenarios/suite/travel_booking/out_of_order-6.yaml).

[Return to the code and run instructions](../README.md) · [BibTeX](citation.bib) · [Repository citation](../CITATION.cff)
