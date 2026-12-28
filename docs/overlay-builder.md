# Overlay builder options

The builder is on each streamer's page and on [`/local`](local-tracker.md). Pick options, check the preview, then
**Copy URL** into an OBS Browser Source at the suggested size. The two builders keep separate settings.

| Option | Choices | Where | Notes |
| --- | --- | --- | --- |
| Layout | General, EXP bar, EXP rates, EXP chart | Both | `/local` also has Live and Items |
| Stats | 1 to 4, each with **Hide/Show** | General, EXP bar, EXP rates | A hidden stat keeps its settings. The suggested width follows the visible count. |
| Level | Show, Hide | General, EXP bar | Always hidden with one stat; your choice returns when you add another |
| Title | Site address, EXP Tracker, None | Both | |
| Names | Character, Twitch, both or neither | Twitch | `/local` has **Name → Show/Hide** |
| Corners | Rounded (default), Square | Twitch | |
| Last updated | Show (default), Hide | Twitch | Hide removes the footer: 21px shorter |
| Number animation | On (default), Off | Both | Off updates numbers and EXP bars instantly |

**Title → None** with **Show → Neither** halves the empty header: 14px shorter.

## When space is tight

- Names are hidden if they would crowd the title. With no title, long names end in "…".
- EXP-bar text shrinks to fit. With two stats the `EXP` caption is dropped, and if the full number would need text
  smaller than 11px, only the percentage is shown.
- A one-stat `/local` overlay drops the `/local` badge.

## Animation

- The page's scenery switch also turns off page animations and sets the builder's starting **Number animation** choice.
  A choice made in the builder wins. On mobile, the switch is also in About, beside Close.
- Numbers animate at up to 60 FPS on `/local` and 30 FPS on Twitch pages and overlays.
