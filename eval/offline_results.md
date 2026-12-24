## Evaluation: offline-rules

20 simulated runs (seeds 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20), 6 injected incidents each.

| Metric | Result |
|---|---|
| Log lines per run (avg) | 27,099 |
| Error lines per run (avg) | 1,234 |
| Grouping purity | 100% |
| Groups per true error type (1.0 = ideal) | 1.00 |
| Incident recall | 100% |
| Alert precision | 99% |
| Symptoms merged into their cause | 100% |
| Incidents before correlation -> alerts (avg) | 8.1 -> 6.0 |
| Root-cause category accuracy | 83% |
| Root cause names the real trigger | 50% |
| Pipeline time per run (avg) | 0.05s |

| Incident | Category correct | Trigger named |
|---|---|---|
| I1 | 20/20 | 20/20 |
| I2 | 20/20 | 20/20 |
| I3 | 20/20 | 0/20 |
| I4 | 20/20 | 0/20 |
| I5 | 0/20 | 0/20 |
| I6 | 20/20 | 20/20 |

False or duplicate alerts: Counter({'noise:card-declined': 1})
