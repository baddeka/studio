# List videos ("13 things old farm families stocked for winter")

The list template: AI photos and real footage, an item card ("SECRET 3 OF 13" with a polaroid photo) at the start of
each item, the numbers 1..N on the left with the current one in yellow, yellow pop words, burned-in subtitles, and one
Short per item.

## Turn it on

In `videos\<slug>\video.yaml`:

```yaml
format: list
list_label: SECRET        # the word on the cards: "SECRET 3 OF 13" (THING, TIP, TRICK ...)
```

## Script headings

```
# Working title

## Intro: Winter without the grid
...narration...

## Item 1: Water before the pump stops
...

## Item 13: The battery radio
...

## Outro: The one thing they never had
...
```

- Items are numbered 1, 2, 3 ... in order (3 to 30 of them). `Secret 4:`, `Tip 4:` or `Thing 4:` work too.
- The item name becomes the card title and the YouTube chapter ("Secret 4: Lard lamps"). Keep it under about 40 characters.
- Everything else (moods, `[pause]`, `*stress*`) is the same as in VOICE.md.

## Shot list (04_shotlist.json)

The same format as FORMAT.md. Part 1 is the intro (S1-01 ...), item k is part k+1, the outro is the last part.

- `still` / `motion`: `mj_prompt` is the picture prompt for fal.ai. Describe only the subject (the channel style from
  `config.yaml`, `fal: style:`, is added). No text, logos or real people.
- `motion`: the picture is animated on fal.ai with `kling_prompt` (slow, simple movement). At most 6 per video.
- `footage`: `search` (2-6 plain words) is tried on Wikimedia Commons first, then Pixabay and Pexels; if no video is
  found, a Commons photo is used with a camera move. Or name one file: `"commons": "File:Old farm kitchen.jpg"`.
  Commons files get their credit (author and license) on screen and in the description automatically.
- `pop` (new, any scene): 1-3 words that pop up in yellow, like `"VINEGAR"` or `"3 CENTS"`. They appear when the
  narrator says the first word, or just after the scene starts.
- Item cards, the number rail and subtitles are added by the pipeline. Make the first scene of every item a strong
  picture or clip of 4-6 seconds: it becomes the polaroid.

## Package (05_package.json)

Leave `"shorts": []` and every item becomes a Short (trimmed to whole sentences under 59 seconds), opening on its
item card. Set `disclaimer` to replace the last line of the description for one video; the channel default is
`channel: disclaimer:` in `config.yaml`.

## Making it

```
.\vp setkey fal <key>        once (fal.ai > Dashboard > Keys; add a few dollars of credit)
.\vp images <slug>           pictures for every still and motion scene (~$0.01 each; asks before spending over $6)
.\vp animate <slug>          the motion scenes as 5-second clips (~$0.20 each)
.\vp footage <slug>          Wikimedia Commons / Pixabay footage
.\vp cut <slug> --draft      quick low-resolution check
.\vp run <slug>              everything, including the full cut, Shorts and thumbnails
```

`vp run` does the pictures, clips and footage itself when a fal key is set. A picture you don't like:
`.\vp images <slug> --only S4-02 --force` (a new one), or drop your own on the scene board (`vp board`).
More realistic pictures: `--model fal-ai/nano-banana` (about 4 cents each).

Settings are in `config.yaml` under `fal:` (models, style, prices, limits) and `list:` (label, yellow, how long the
card stays, rail, subtitles, logo).
