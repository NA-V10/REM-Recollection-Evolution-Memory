Dataset `multi-session-v1`, 10 seeds, 12 sessions, top-k 3, 60-token budget, `latest` reader. Mean [95 % bootstrap interval over seeds].

| Configuration | Task success | Precision | Recall | Repeated mistakes | Contradictions | Context tokens | Active memories | Learning gain |
|---|---|---|---|---|---|---|---|---|
| `raw` | 0.732 [0.695, 0.768] | 0.857 [0.853, 0.861] | 0.874 [0.832, 0.915] | 0.096 [0.050, 0.152] | 0.200 [0.155, 0.251] | 38.660 [37.968, 39.317] | 139.500 [138.300, 140.700] | n/a |
| `raw_hybrid` | 0.725 [0.692, 0.763] | 0.858 [0.854, 0.863] | 0.878 [0.840, 0.917] | 0.111 [0.061, 0.166] | 0.198 [0.149, 0.247] | 38.322 [37.793, 38.842] | 139.500 [138.300, 140.700] | n/a |
| `rem` | 0.823 [0.790, 0.855] | 0.537 [0.521, 0.551] | 1.000 [1.000, 1.000] | 0.115 [0.043, 0.196] | 0.053 [0.047, 0.060] | 39.707 [38.555, 40.753] | 95.400 [93.600, 97.700] | 0.001 [-0.005, 0.006] |

Task success by category:

| Configuration | changing | conflicting | multi | persistent | procedure |
|---|---|---|---|---|---|
| `raw` | 0.678 | 0.689 | 0.678 | 1.000 | 0.688 |
| `raw_hybrid` | 0.689 | 0.678 | 0.678 | 1.000 | 0.671 |
| `rem` | 1.000 | 0.733 | 1.000 | 1.000 | 0.658 |

Paired difference in task success against `raw`:

- `raw_hybrid`: -0.007 [-0.035, 0.022]
- `rem`: 0.092 [0.067, 0.120]
