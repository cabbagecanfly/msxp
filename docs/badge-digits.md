# Level badge digits

The tracker reads the level from the orange badge with a small learned digit model
(`src/exp_tracker/badge_digits.py`, weights in `src/exp_tracker/data/badge-digits.json`).
Tesseract runs only when the model is unsure. The result fills the same fields as before
(`visual_level`, and one `visual_attempts` entry with variant `badge_digits`), so the level
guard, history and admin views are unchanged.

## Why

Tesseract handled the tiny badge font poorly. On the 1,589 readable badges below it read 911
(57%) and accepted 21 wrong levels (25 as 23, 58 as 38, 72 as 22, 91 as 31, 8 as 3, 9 as 8).
1,198 of those frames also had a stray attempt naming another level, which resets the level
guard's vote chains. On Windows it cost about 0.9 s per frame. Percentage-only HUDs, which
can only confirm a level from the badge, waited for five neural votes. Measured case
2026-11-26: Streamer_B stayed held at an old level for hours.

## How it reads

1. The orange tiles' bounding box (`level_tile_box`) is split into equal cells. The cell
   count is the one (1-3) whose cells are near-square. A box touching the crop edge
   (`clipped`), tiles under 9 px tall (`too_small`) and other widths (`tile_count`) are refused.
2. Each cell's white ink (RGB minimum, so the orange goes dark) is cropped to the ink's own
   box. Edge rows and columns with fewer than 2 ink pixels are tile-border specks and are
   dropped. The ink is scaled to 12 px tall, centred in a 12x12 grid and normalised. Scaling
   each digit to its own height makes 720p, 1080p and resized game windows look alike.
3. A linear softmax over the 144 values gives each digit's probability. Every tile's top
   digit must reach 0.9; the level must be 1-100 (`MAX_LEVEL`) without a leading zero.

Reading a badge takes about 0.4 ms in pure Python (Pillow only).

## Data

`private/training/badge-digits/` holds 1,925 badge crops, each checked by eye, from 178 sources:
frames from 90 roster streamers' public VODs at 720p (production captures the best rendition, usually 1080p, so VOD badges are the harder, smaller case), plus the
private recordings, live captures and investigation frames. 28 are labelled "x" (blends
during a level change, or too small to read by eye). Tesseract's and the model's reads were
only proposals. Retrain with:

```
python tools/train_badge_digits.py private/training/badge-digits --output src/exp_tracker/data/badge-digits.json
python tools/train_badge_digits.py private/training/badge-digits --folds 10   # cross-stream check
```

## Measured accuracy

| Check (gate 0.9) | Badge model read | Wrong | Tesseract read | Wrong |
| --- | ---: | ---: | ---: | ---: |
| 10-fold cross-stream (whole streams held out), 1,875 readable badges | 1,788 (95%) | 0 | | |
| First 1,589 of them | | | 911 (57%) | 21 |
| Older VODs (3rd-4th most recent), 286 badges, 72 streamers | 267 (93%) | 0 | | |
| Older VODs (5th-6th), 295 badges, 67 streamers, final model | 282 (96%) | 0 | 131 (44%) | 5 |

The first held-out VODs found one stream whose small, sharpened tiles made the first model
read 36 as 76 and 39 as 79 (3 of 286, confidence 0.93-0.97). Bright tile-border pixels were
stretching the ink box; dropping edge rows/columns with a single bright pixel fixed all three
without losing reads elsewhere (the 267 above). Those badges were then added to training, and
the final model was checked on the second, untouched set.

Blends during a level change can read as either level. The reader cannot see a tile the
crop cut off entirely (a crop starting between two tiles would read 89 as 9); Tesseract had
the same exposure, and the guard holds a level below the floor as a regression.

## Live A/B (2026-11-26)

Two fresh local trackers captured the same six live streams at the same time, one on the
previous code and one with the badge model:

| About 27 minutes, 5 HUD streams | Previous | Badge model |
| --- | ---: | ---: |
| HUD frames with a level read | 220 / 364 | 355 / 377 |
| Level read disagreeing with the neural read | 28 | 2 |
| Frames held by the level guard | 82 | 1 |
| Streamer_B frames accepted (percentage-only HUD) | 1 | 74 |
| Mean level-read time per frame | 0.6-1.5 s | 1-230 ms |

All five saved levels matched production's. Streamer_B never got a saved level under the
previous code; Tesseract read its 89 as 85, 99 or 893. Both disagreements and the one hold
under the model came from the Tesseract fallback (83 and 893 for 89) on frames the model
was unsure of. Over the same two minutes the two trackers' process trees used 61.0 and
50.8 CPU seconds; short-lived Tesseract processes between samples make the first figure a
lower bound.

Where the model is unsure, Tesseract still reads about half of the badges, so it stays as
the fallback. Across the cross-stream folds it was right on 45 and wrong on 2 of those badges.

## Nine-pixel tiles (2026-12-27)

The checked badges were shrunk to small tile heights (bicubic and bilinear) and read again:

| Tile height | Read right | Read wrong | Not read |
| --- | ---: | ---: | ---: |
| 9 px (every badge) | 2,319 | 41 (1.7% of reads) | 850 |
| 8 px (every third badge) | 516 | 70 (12% of reads) | 581 |

So 9 px tiles are read and 8 px ones refused. These include badges the model trained on. A wrong read cannot change a level alone: the neural reader
must agree, on two captures.

## Letters in the second reader (2027-01-01)

The neural reader reads any text, so it can answer `S7` for a 57: the badge font's 5 looks like an S. A level-up needs both
readers, and at 0.00% the EXP can't stand in for one, so Streamer_A stayed at 56 on a clear 57 badge for 44 captures in a row.
When that reader sees letters on a whole badge, the worker now asks it again with only digits to choose from. The level counts if every
digit reaches 0.90 and the letters are known look-alikes of those same digits (S 5, O and D 0, I and l 1, or a space).
B is left out: one 76 read as `7B`, and digits-only said 78. `neural_level.letters_read` keeps the original text. The level guard is unchanged.

| Hand-checked badges, neural reader at 0.90 | Before | After | Wrong |
| --- | ---: | ---: | ---: |
| 1,875 readable training badges | 1,734 | 1,812 | 0 |
| 295 readable held-out badges | 277 | 283 | 0 |

The neural reader wasn't trained on either set. Replaying those 44 captures, the old reader held all of them; the new one confirmed 57 on the
second. The second look takes about 20 ms on a PC and runs only when the read has letters in it; at most 6% of live captures had no
level from this reader. VPS time is not measured yet.

## Two streams the model was unsure of (2027-01-01)

Two 1080p/936p streams caused almost all Tesseract fallbacks (about 1,100 of the 13,000 latest badge reads). On Streamer_C's 93 the model was
split between 9 and 8, and Tesseract then read 93 as 33 in about 15% of captures. On Streamer_D's 14 px 87 it was split between 8 and 0.
Training had no level 93 badge at all. 22 badges from the two streams were added and the model retrained; its size and code are unchanged.

| Badges not used in training, gate 0.9 | Before | After | Wrong after |
| --- | ---: | ---: | ---: |
| Streamer_C, 45 different captures | 0 | 45 | 0 |
| Streamer_D, 26 different captures | 0 | 26 | 0 |
| Held-out VODs, 295 readable | 282 | 282 | 0 |
| 5-fold cross-stream, 1,875 readable | 1,795 | 1,799 | 0 |

Frames from 18 live streams recorded after the retraining had no wrong read; one 720p stream stayed unsure. Badges shrunk to 9 px were
read wrong slightly more often (15-22 instead of 14-19 of 590, over four training seeds). On the VPS these two streams' level reads averaged
24-78 ms with Tesseract; the model's average there is 1.4 ms. The time after deployment is not measured yet.

## What changes for tracking

With a reliable badge read on almost every frame, percentage-only HUDs get two independent
readers again: a badge read and a neural read that agree qualify a frame, and two such frames
within 120 s confirm the next level (skips still need the character name). The five-vote
neural path stays for frames the model cannot read. A wrong badge read disagrees with the
neural read and holds that frame, as a Tesseract misread did.
