# Footage: real video instead of pictures

A `footage` scene shows real moving video. It replaces most Midjourney stills, so a video stops looking like a slideshow. There are four kinds, and one scene can use any of them:

| Kind | Where it comes from | Who does it |
|---|---|---|
| Stock video | Pexels and Pixabay, free for YouTube, no credit required | `vp footage` downloads it from the scene's `search` words |
| Public video | US government hearings and press conferences (public domain) | you screen-record 6-8 seconds |
| Screenshots | tweets, court filings, news headlines, price charts | you take a screenshot |
| Short clips from others | news or other YouTubers, a few seconds while we talk over them | you screen-record, sparingly |

## One-time setup: free stock video key (2 minutes)

1. Go to https://www.pexels.com/api/ and click "Get Started". Make a free account.
2. Fill in the short form (description: "Faceless documentary channel, stock clips as B-roll"). Copy the key it shows.
3. In the pipeline folder, run: `.\vp setkey pexels PASTE_THE_KEY_HERE`
4. Optional second source: make a free account at https://pixabay.com, open https://pixabay.com/api/docs/ and copy the key shown there, then run `.\vp setkey pixabay THE_KEY`.

## Making a video's footage

```powershell
.\vp footage ftx        # downloads the stock clips (also done by vp run)
.\vp board ftx          # click "Footage" to see what is left to grab
```

`footage_todo.md` in the video folder lists every scene that still needs a file: what to grab, where, and the credit shown on screen. Ways to grab:

- **Screenshot:** Win+Shift+S, drag over the tweet or headline, then click the scene on the board and press Ctrl+V.
- **Screen recording:** play the video full screen, press Win+Alt+R to start and stop (Xbox Game Bar; the file lands in Videos\Captures), then drop the file on the scene.
- A stock clip you don't like: `.\vp footage ftx --only S3-07 --force` fetches a different one, or drop your own.

Each stock clip is used once per video. The authors are listed in the description automatically, and so is each scene's `credit`.

## Rules that keep the channel monetized

- **Talk over everything.** YouTube pays for clips with real commentary or a story around them, and not for clips strung together ([YouTube's reused-content rules](https://support.google.com/youtube/answer/1311392)). Our narration covers this.
- **US government video is free to use:** hearings from the committee's own site or YouTube channel, DOJ, SEC and FBI press conferences. C-SPAN's copies of hearings are not free for monetized videos, so take the committee's own upload.
- **Other people's clips: a few seconds, with commentary, with a credit.** A TV network can still claim a clip and take that video's ad money, so lean on stock, public video and screenshots.
- **Screenshots of tweets, headlines and filings** are fine when the narration is about them.
- Never use a whole segment of someone else's video, music videos, or movie clips.
