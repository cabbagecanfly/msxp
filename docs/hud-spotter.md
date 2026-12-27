# HUD spotter: does this frame show the Classic bar at all?

**Status: on trial in a branch; not deployed.** A full-frame HUD search reads the whole picture with Tesseract to learn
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

Bars covered except for the buttons at the right still count as a bar, so those streams keep paying for full searches.

An [earlier check](hidden-hud-check.md) needed a remembered place and was removed. This one needs none.
