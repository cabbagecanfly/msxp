# HUD spotter: does this frame show the Classic bar at all?

**Status: live since 2026-12-28, after a one-day side-by-side trial.** A full-frame HUD search reads the whole picture with Tesseract to learn
that there is no bar (modern MapleStory, a browser, a break screen). The spotter answers that from the bar's look, first.

## How it works

`src/exp_tracker/ocr/hud_spotter.py` shrinks the frame to 393 px high and matches five parts of the bar (level tile,
gauges, CASH SHOP, MENU/SHORT CUT, icon row) at 20 sizes: a coarse pass everywhere, then the best 8 finds in detail. The
score is the mean of the **two** best parts, so an overlay may cover the rest. The reference is `data/hud-pattern.png`,
187 x 22 px: the median of 34 streams' bars, only those parts, with no readable name, number or chat.

It runs in the resident neural worker, whose environment already has OpenCV. No new install or process.

- It only replaces the *full* search. Bars found near their last place never reach it.
- Score below 0.70: the full search is skipped and the attempt is an ordinary `missing_hud` (`hud_layout.path` = `look`).
- Score 0.70 or more, or no answer from the worker: search as before. The spotter never supplies a place, level or EXP.
- Each channel still gets an ordinary full search at least every 10 minutes. If that finds a bar the spotter denied, the
  channel stops using the spotter until restart (`look.missed`).

## Measured offline (2026-12-27)

| Check | Result |
| --- | --- |
| 1,023 saved pictures: lowest score with a visible bar / highest without | 0.75 / 0.64 |
| 79 pictures stretched by hand, 0.7 to 1.15 times as wide | all found |
| The same, 1.25 to 1.33 times as wide | 77 of 79 found |
| Time on one VPS core, without shrinking or hand-over | about 0.2 s, against 3.5 s for a full search that finds nothing |

## A bar in view that cannot be read

The full search needs the HP label, so a webcam over the level, name and HP made every check a failed 3 to 5 s search.
The spotter also scores the HP gauge at the bar's place. Below 0.45 it counts as covered, and the full search is skipped
(`hud_layout.reason` = `bar_covered`), but only once three full searches in a row over at least 2 minutes found nothing
while the bar was in view. An uncovered gauge, a found bar or the 10-minute full search ends that at once.

The score alone would not be safe: 3 of 257 readable saved bars fall below 0.45 (very low HP). A successful search resets
the count, so those are not skipped. All 25 frames of one covered stream fell below it; none of 411 frames from three
streams with banners, sharing bars or tiny bars did. EXP that is still visible beside the webcam is not read.

An [earlier check](hidden-hud-check.md) needed a remembered place and was removed. This one needs none.
