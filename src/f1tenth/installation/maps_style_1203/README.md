# Qualifier / 2025 style courses (12/03)

New layouts in the style of the reference courses, for training and held-out evaluation (the final course is a
different layout, so these are the proxy for it). `tools/style_tracks.py gen REF... --out DIR`.

| folder | reference | courses (x2 directions) | train / eval |
|---|---|---|---|
| `q1202` | Qualify1202 (mapped 12/02, 59 m, width 1.45 m, hairpins + S, no 90-degree corners), `--tol 1.2` | 30 | 24 / 6 |
| `qual` | Qualify1202 + Qualifier2026Photo (from photos) | 70 (68 nearest the photo map) | 56 / 14 |
| `c2025` | Course2025 copy | 40 | 32 / 8 |

- Flowing style (reference without 90-degree corners): the maze loop is smoothed along its length (0.4-1.0 m) so
  corner pairs merge into hairpins and S-bends.
- The race lines in these files are the hall generator's (cyan in `overview.png`). They are regenerated with the
  race-line algorithm under review before training.
- `*/style.json`: the style numbers of every course and its nearest reference.
