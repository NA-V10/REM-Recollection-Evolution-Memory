Dataset `multi-session-v1`, 10 seeds, 12 sessions, top-k 5, 150-token budget, `confident` reader. Mean [95 % bootstrap interval over seeds].

| Configuration | Task success | Precision | Recall | Repeated mistakes | Contradictions | Context tokens | Active memories | Learning gain |
|---|---|---|---|---|---|---|---|---|
| `raw` | 0.733 [0.688, 0.783] | 0.704 [0.698, 0.710] | 0.872 [0.824, 0.924] | 0.018 [0.000, 0.038] | 0.173 [0.120, 0.224] | 65.745 [64.600, 67.015] | 140.400 [139.100, 141.900] | n/a |
| `raw_hybrid` | 0.763 [0.733, 0.800] | 0.706 [0.699, 0.712] | 0.914 [0.878, 0.953] | 0.018 [0.000, 0.038] | 0.133 [0.093, 0.171] | 65.042 [63.522, 66.590] | 140.400 [139.100, 141.900] | n/a |
| `rem` | 0.797 [0.772, 0.823] | 0.349 [0.344, 0.354] | 1.000 [1.000, 1.000] | 0.011 [0.000, 0.027] | 0.091 [0.078, 0.102] | 82.167 [80.175, 84.118] | 94.000 [90.800, 97.000] | 0.023 [0.022, 0.024] |

Task success by category:

| Configuration | changing | conflicting | multi | persistent | procedure |
|---|---|---|---|---|---|
| `raw` | 0.622 | 0.778 | 0.745 | 1.000 | 0.654 |
| `raw_hybrid` | 0.756 | 0.778 | 0.811 | 1.000 | 0.654 |
| `rem` | 0.867 | 0.778 | 0.911 | 1.000 | 0.658 |

Paired difference in task success against `raw`:

- `raw_hybrid`: 0.030 [-0.000, 0.057]
- `rem`: 0.063 [0.030, 0.095]
