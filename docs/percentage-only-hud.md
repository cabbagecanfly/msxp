# The game hides the EXP number from 1,000,000

**Below 1,000,000 EXP into a level the HUD shows `EXP. 998,914[74.20%]`. From 1,000,000 it shows only `EXP. [74.29%]`.**
The number comes back after the next level-up. This is how the game client works, not a capture, OCR or stream fault.

| What you see | Meaning |
| --- | --- |
| A stream switches from full pairs to `diagnostic_percentage_only` near 1,000,000 EXP | Normal. Nothing to fix. |
| Percentage-only for hours at level 57 or higher | Normal |
| A mix of streams with fewer full pairs than an hour ago | Usually normal: some characters passed 1,000,000, or the streamer changed character |
| Percentage-only while level × percentage is clearly below 1,000,000 | Worth checking. First suspect a misread level badge. |
| `malformed_or_unavailable` or `unavailable` | A real missed reading; unrelated to this rule |

So the share of full pairs does not measure OCR health. When comparing before and after a change, count
full pairs **plus** percentage-only readings, or compare the same saved frames.

## When it happens

Levels 1 to 56 need less than 1,000,000 EXP in total, so they always show the number. From level 57 it disappears partway:

| Level | EXP needed | Number hidden from about |
| ---: | ---: | ---: |
| 57 | 1,031,036 | 96.99% |
| 60 | 1,209,994 | 82.65% |
| 70 | 2,062,925 | 48.47% |
| 80 | 3,517,093 | 28.43% |
| 90 | 11,938,059 | 8.38% |
| 95 | 487,562,361 | 0.21% |

For any level: `1,000,000 / EXP needed`, using `src/exp_tracker/data/community-exp-v2.json`.

## What the tracker does

It accepts the percentage and estimates EXP as percentage × the level's requirement. With no number to check the
digits against, these readings get extra checks: [6 read as 8](720p-hud-label-recovery.md#a-blurred-6-read-as-8-on-ordinary-huds-2026-12-27),
[opening bracket read as 1](720p-hud-label-recovery.md#an-opening-bracket-read-as-1-2026-12-27) and
[level badge votes](badge-digits.md). `/local` follows [the same rule](local-tracker.md).

## Evidence (2026-12-28)

Measured on 48,957 stored production readings from about 36 hours: 26,298 full pairs and 22,659 percentage-only.

- No full pair reached 1,000,000. The largest number was 999,892.
- Nine direct switches were caught on continuous streams. The last numbers ranged from 998,705 to 999,892.
- The smallest percentage-only estimates were 1,000,062, 1,000,123 and 1,000,195. One lower estimate was a level 93 badge misread as 33.
- After level-ups the number returned, starting from values such as 210 and 885.
- Every switch at a smaller number was a change of character, apart from one stream that passed 1,000,000 during a gap in readings.
- Live frames from two streams (1080p and 720p) showed a clear, uncovered HUD with only the percentage.

About 1,060 percentage-only readings had no readable level, so they could not be checked. Two web searches found no
published description of the rule; it rests on these measurements. Recheck it after a client patch that changes the HUD.
