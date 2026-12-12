Dataset `multi-session-v1`, 5 seeds, 30 sessions, top-k 5, 150-token budget, `latest` reader. Mean [95 % bootstrap interval over seeds].

| Configuration | Task success | Precision | Recall | Repeated mistakes | Contradictions | Context tokens | Active memories | Learning gain |
|---|---|---|---|---|---|---|---|---|
| `raw` | 0.793 [0.753, 0.839] | 0.798 [0.794, 0.801] | 0.840 [0.784, 0.907] | 0.097 [0.078, 0.111] | 0.188 [0.116, 0.252] | 63.969 [63.343, 64.682] | 315.600 [314.200, 317.000] | n/a |
| `raw_hybrid` | 0.817 [0.781, 0.852] | 0.798 [0.795, 0.802] | 0.877 [0.831, 0.930] | 0.097 [0.078, 0.111] | 0.145 [0.093, 0.193] | 63.727 [62.854, 64.864] | 315.600 [314.200, 317.000] | n/a |
| `rem` | 0.929 [0.913, 0.943] | 0.397 [0.390, 0.402] | 1.000 [1.000, 1.000] | 0.038 [0.011, 0.066] | 0.016 [0.015, 0.019] | 83.036 [82.661, 83.583] | 131.200 [126.600, 135.200] | 0.000 [-0.001, 0.001] |

Task success by category:

| Configuration | changing | conflicting | multi | persistent | procedure |
|---|---|---|---|---|---|
| `raw` | 0.585 | 0.926 | 0.644 | 1.000 | 0.800 |
| `raw_hybrid` | 0.667 | 0.926 | 0.711 | 1.000 | 0.800 |
| `rem` | 1.000 | 0.918 | 1.000 | 1.000 | 0.837 |

Paired difference in task success against `raw`:

- `raw_hybrid`: 0.024 [0.000, 0.050]
- `rem`: 0.136 [0.089, 0.166]
