# Performance metrics and evidence

- **Measured** values come directly from execution on the selected database and workload. They are specific to that run and environment.
- **Calculated** values apply an explicit formula to documented inputs. For latency improvement, `((original_ms - candidate_ms) / original_ms) * 100`; zero or invalid baselines produce no valid percentage. A measured difference inside observed sample noise is inconclusive.
- **Estimated** values use a heuristic (for example plan-derived I/O counts). They are not execution measurements.
- **Simulated** values come from a controlled sandbox model, such as seeded SQLite data or a what-if index. They do not establish production behavior.
- **Predicted** values require a documented predictive model and inputs. QueryPerf must return unavailable/insufficient data when there is no defensible model; it must not substitute a confidence or accuracy score.

Latency distribution statistics use measured samples. Standard deviation here is population standard deviation. Percentiles use linear interpolation between sorted observations. Outliers use the Tukey 1.5×IQR fences. These descriptive summaries do not themselves prove a performance improvement or statistical significance.
