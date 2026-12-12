Dataset `multi-session-v1`, 10 seeds, 12 sessions, top-k 3, 60-token budget, `latest` reader. Mean [95 % bootstrap interval over seeds].

| Configuration | Task success | Precision | Recall | Repeated mistakes | Contradictions | Context tokens | Active memories | Learning gain |
|---|---|---|---|---|---|---|---|---|
| `raw` | 0.727 [0.677, 0.780] | 0.862 [0.858, 0.866] | 0.864 [0.817, 0.915] | 0.053 [0.020, 0.092] | 0.178 [0.120, 0.231] | 38.147 [37.545, 38.723] | 140.400 [139.100, 141.900] | n/a |
| `raw_hybrid` | 0.687 [0.630, 0.748] | 0.860 [0.856, 0.863] | 0.864 [0.817, 0.915] | 0.087 [0.033, 0.151] | 0.218 [0.153, 0.278] | 37.525 [36.822, 38.188] | 140.400 [139.100, 141.900] | n/a |
| `rem` | 0.797 [0.768, 0.825] | 0.559 [0.531, 0.584] | 1.000 [1.000, 1.000] | 0.109 [0.055, 0.167] | 0.056 [0.049, 0.062] | 39.658 [38.493, 40.745] | 94.600 [91.500, 97.600] | 0.005 [-0.002, 0.014] |

Task success by category:

| Configuration | changing | conflicting | multi | persistent | procedure |
|---|---|---|---|---|---|
| `raw` | 0.600 | 0.800 | 0.722 | 1.000 | 0.646 |
| `raw_hybrid` | 0.600 | 0.600 | 0.722 | 1.000 | 0.621 |
| `rem` | 1.000 | 0.722 | 1.000 | 1.000 | 0.596 |

Paired difference in task success against `raw`:

- `raw_hybrid`: -0.040 [-0.063, -0.020]
- `rem`: 0.070 [0.022, 0.113]
