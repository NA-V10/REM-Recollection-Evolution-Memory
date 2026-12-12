Dataset `multi-session-v1`, 10 seeds, 12 sessions, top-k 5, 150-token budget, `confident` reader. Mean [95 % bootstrap interval over seeds].

| Configuration | Task success | Precision | Recall | Repeated mistakes | Contradictions | Context tokens | Active memories | Learning gain |
|---|---|---|---|---|---|---|---|---|
| `raw` | 0.757 [0.722, 0.795] | 0.703 [0.700, 0.706] | 0.878 [0.840, 0.917] | 0.013 [0.000, 0.040] | 0.178 [0.138, 0.215] | 65.503 [64.200, 66.762] | 139.500 [138.300, 140.700] | n/a |
| `raw_hybrid` | 0.800 [0.758, 0.842] | 0.706 [0.703, 0.708] | 0.936 [0.901, 0.969] | 0.013 [0.000, 0.040] | 0.116 [0.078, 0.153] | 64.662 [63.613, 65.827] | 139.500 [138.300, 140.700] | n/a |
| `rem` | 0.808 [0.780, 0.835] | 0.344 [0.339, 0.349] | 1.000 [1.000, 1.000] | 0.020 [0.000, 0.060] | 0.100 [0.089, 0.113] | 80.428 [78.532, 82.518] | 94.500 [92.600, 96.300] | 0.023 [0.022, 0.024] |

Task success by category:

| Configuration | changing | conflicting | multi | persistent | procedure |
|---|---|---|---|---|---|
| `raw` | 0.689 | 0.778 | 0.678 | 1.000 | 0.713 |
| `raw_hybrid` | 0.845 | 0.778 | 0.811 | 1.000 | 0.713 |
| `rem` | 0.878 | 0.778 | 0.845 | 1.000 | 0.708 |

Paired difference in task success against `raw`:

- `raw_hybrid`: 0.043 [0.017, 0.072]
- `rem`: 0.052 [0.020, 0.082]
