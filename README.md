# ClipForge

A clip studio that runs on your own computer. Paste a link or drop in a video, and it finds the strongest moments, captions them, scores each one out of 100, and can publish to YouTube and TikTok. No credits, no subscription, no per-clip limits.

## Start it

**Mac (MacBook): one-time setup**
1. Double-click `ClipForge.zip` in your Downloads folder. Drag the `ClipForge` folder into your **Documents** folder (it should stay there).
2. Open **Terminal**: press Cmd + Space, type `Terminal`, press Enter.
3. Type `bash ` (with a space after it), drag the file `start.command` from the ClipForge folder into the Terminal window, and press Enter.
4. Wait about 5 minutes while it sets itself up (needs internet; if your Mac has no Python it downloads a private copy for ClipForge). It installs a **ClipForge app** and opens ClipForge in your browser.

**Every time after that:** press Cmd + Space, type `ClipForge`, press Enter. No Terminal. (Drag the app from Finder > Home > Applications to your Dock if you want an icon there.) ClipForge keeps running quietly in the background, which uses almost nothing when idle.

If macOS asks whether ClipForge can access your Documents folder, click Allow.

If setup stops at the Python step, install Python 3.12 from python.org (download the macOS installer, click through it) and run step 3 again.

**Windows:** install Python 3.10 – 3.12 from python.org (tick **Add Python to PATH**), then double-click `start.bat`.

You create your account on the first screen. It is stored only on your computer. You don't need to install ffmpeg: a copy comes with the install.

## Updating ClipForge

When a new version is ready, a banner appears at the top of ClipForge. Click **Update now**: it downloads the update, restarts itself and reloads in about 30 seconds. Your account, videos, clips and connected accounts live in the `data` folder and are never touched.

Updates come from a GitHub repository. Set it once in **Settings → Updates** (for example `your-name/clipforge`). If the repository is private, add a read-only access token there too.

No GitHub yet? Download a new `ClipForge.zip` and open ClipForge: it notices the zip in your Downloads folder and asks **Update now?** (You can also drop the zip in the `Update` folder.)

**Settings → Quit ClipForge** stops the app fully. Reopen it any time from Spotlight.

## Make clips

1. On **Projects**, paste a YouTube or Twitch link, or drop in a video file.
2. Pick the clip length (15–60 s), framing, how many clips, and whether to burn in captions.
3. Tick the box confirming you have the right to clip the video, then **Find clips**.
4. Watch progress on the project page. You can leave and come back.

**Remove dead air (jump cuts)** is on by default. It cuts out pauses where nobody is talking (anything over half a second), leaving a tiny breath either side of each cut. Screams, laughs and loud reactions without words are kept; silence and quiet background music are cut. Clips come out shorter than the length you picked when there were lots of pauses. Turn it off under **Find clips**, or for one clip in its **Trim / extend** editor.

For very long videos (streams, podcasts), use **Analyze only part of the video** (for example `1:00:00` to `2:00:00`) so you aren't waiting on hours of transcription.

## The score out of 100

Each clip gets four sub-scores and a weighted total:

| Part | Weight | What it looks at |
|---|---|---|
| Hook | 30% | Does the opening line grab attention: a question, a bold claim, a number, speaking to "you", no weak start like "and so…" |
| Flow | 25% | Clean start and end, pace, pauses, filler words ("um", "you know") |
| Value | 25% | Teaches something, tells a story with a turn, lands a payoff |
| Trend | 20% | Touches topics in a trending list: built-in topics, today's Google Trends titles for your region (when online), and your own list in `data/trends.txt`. Also rewards intensity and conflict. |

It is an estimate from the transcript, not a prediction of views. It can't see the visuals or how a creator's audience behaves. Use it to shortlist, then trust your eye. For a second opinion, install [Ollama](https://ollama.com), run `ollama pull llama3.1:8b`, and enter that name in **Settings**.

## Creators, campaigns and the library
- **Creators** monitors streamers on Kick, Twitch and YouTube. Platform support: YouTube and Twitch replays are downloaded with yt-dlp (Twitch listing can use the official API if you add free keys in Settings). Kick has no official video API, so it is best effort. When a platform blocks a download, upload the video yourself.
- Nothing downloads automatically until you confirm you have permission for that creator. A campaign listing is not permission.
- The daily scan (Perth time) only runs while ClipForge is open and catches up the next time you open it.
- **Campaigns** hold rules (length, hashtags, attribution, watermark, instructions). Clips are checked against them. Editing and content rules are listed on each clip for you to confirm by eye, as a program can't judge them.
- **Library** lists all clips. Approving and rejecting teaches ClipForge simple word and score patterns. It is a nudge, not a guarantee.
- Not built yet: background-noise reduction, caption fonts and colours, and understanding what is on screen (picking moments from the picture).

## Publish to YouTube and TikTok

Open **Connections**. You bring your own developer keys from each platform (free), which is why there are no per-post fees. Each card lists the steps and shows the exact redirect address to register.

**YouTube**
- Make a project at console.cloud.google.com, enable YouTube Data API v3, set up the OAuth consent screen (add yourself as a test user), then create a Web application OAuth client with the redirect address shown in the app.
- Google keeps uploads from new API projects **private** until the project passes their API audit. You can still make them public by hand in YouTube Studio.
- The default quota allows roughly 6 uploads per day.

**TikTok**
- Make an app at developers.tiktok.com with Login Kit and Content Posting API.
- TikTok requires an **https** redirect address, so on your own computer you need a tunnel (for example Cloudflare Tunnel). Put its address in **Settings → Public address**, then register the redirect shown in the app.
- Until TikTok approves your app, direct posts are limited to "Only me". "Send to my TikTok drafts" lets you finish in the TikTok app.

## Rules you should know

Posting another creator's footage can get your accounts struck or demonetized, and downloading from YouTube is against YouTube's terms. Use ClipForge on your own content, with the creator's permission, or for clipping programs that explicitly allow it. ClipForge asks you to confirm this before clipping and before publishing.

## Speed

- With an NVIDIA graphics card, an hour of video transcribes in a few minutes.
- On a regular processor it is closer to real time. Pick a smaller model in **Settings** (`tiny` or `base`) for speed or `small`/`medium` for accuracy.
- Rendering a clip takes 5–20 seconds.

## Troubleshooting

- **"Python is not installed"**: install it from python.org and tick Add Python to PATH, then start again.
- **Install failed**: check your internet connection, then double-click the launcher again.
- **Captions missing**: Settings shows whether this computer's video tools support captions.
- **Face crop is off-centre**: open the clip's **Trim / extend** editor and set Framing to **Blur fill**.
- **A download fails**: update the downloader by deleting the `.venv` folder and starting again.

## Files

`check_update.sh` / `apply_update.sh` / `install_app.sh` Mac app and updates · `app.py` server · `engine.py` video tools · `scoring.py` scoring · `pipeline.py` jobs · `publish.py` YouTube/TikTok · `static/` interface · `data/` your accounts, videos and clips (created on first run).
