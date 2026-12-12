Dataset `multi-session-v1`, 5 seeds, 30 sessions, top-k 5, 150-token budget, `latest` reader. Mean [95 % bootstrap interval over seeds].

| Configuration | Task success | Precision | Recall | Repeated mistakes | Contradictions | Context tokens | Active memories | Learning gain |
|---|---|---|---|---|---|---|---|---|
| `raw` | 0.802 [0.764, 0.839] | 0.796 [0.792, 0.800] | 0.861 [0.816, 0.913] | 0.170 [0.127, 0.216] | 0.163 [0.110, 0.213] | 62.695 [61.863, 63.513] | 314.800 [312.600, 317.000] | n/a |
| `raw_hybrid` | 0.831 [0.784, 0.875] | 0.797 [0.793, 0.801] | 0.901 [0.842, 0.953] | 0.170 [0.127, 0.216] | 0.123 [0.065, 0.190] | 61.663 [60.482, 62.843] | 314.800 [312.600, 317.000] | n/a |
| `rem` | 0.944 [0.936, 0.955] | 0.429 [0.405, 0.453] | 1.000 [1.000, 1.000] | 0.011 [0.000, 0.024] | 0.016 [0.015, 0.019] | 77.865 [75.200, 79.958] | 141.800 [130.200, 153.400] | -0.001 [-0.001, 0.000] |

Task success by category:

| Configuration | changing | conflicting | multi | persistent | procedure |
|---|---|---|---|---|---|
| `raw` | 0.630 | 0.926 | 0.681 | 1.000 | 0.790 |
| `raw_hybrid` | 0.748 | 0.926 | 0.741 | 1.000 | 0.790 |
| `rem` | 1.000 | 0.918 | 1.000 | 1.000 | 0.880 |

Paired difference in task success against `raw`:

- `raw_hybrid`: 0.029 [0.005, 0.062]
- `rem`: 0.142 [0.101, 0.183]
