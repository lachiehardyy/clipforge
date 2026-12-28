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

ClipForge installs new versions by itself. It waits for a quiet moment: no clip being posted, no recording being worked on, and nothing changed by you for 10 minutes. If a new version doesn't start, it puts the old one back. You can switch this off in **Settings → Updates & app**.

To get a new version sooner, click **Update now** in the banner at the top of ClipForge: it downloads the update, restarts itself and reloads in about 30 seconds. Your account, videos, clips and connected accounts live in the `data` folder and are never touched.

Updates come from a GitHub repository. Set it once in **Settings → Updates** (for example `your-name/clipforge`). If the repository is private, add a read-only access token there too.

No GitHub yet? Download a new `ClipForge.zip` and open ClipForge: it notices the zip in your Downloads folder and asks **Update now?** (You can also drop the zip in the `Update` folder.)

**Settings → Quit ClipForge** stops the app fully. Reopen it any time from Spotlight.

## Make clips

1. On **Projects**, paste a YouTube or Twitch link, or drop in a video file.
2. Pick the clip length (15–60 s), framing, how many clips, and whether to burn in captions.
3. Tick the box confirming you have the right to clip the video, then **Find clips**.
4. Watch progress on the project page. You can leave and come back.

**Remove dead air (jump cuts)** is on by default. It cuts out pauses where nobody is talking (anything over half a second), leaving a tiny breath either side of each cut. Screams, laughs and loud reactions without words are kept; silence and quiet background music are cut. Clips come out shorter than the length you picked when there were lots of pauses. Turn it off with the **Remove dead air (jump cuts)** box when you add a video, or for one clip in the clip editor's **Trim** tab.

For very long videos (streams, podcasts), use **Analyze only part of the video** (for example `1:00:00` to `2:00:00`) so you aren't waiting on hours of transcription.

## The Viral Judge score

Every clip gets a verdict from the **Viral Judge**: four scores out of 100 and a weighted total.

| Part | Weight | What it looks at |
|---|---|---|
| Hook strength | 40% | How hard the first seconds grab you. The **hook detector** finds the strongest line, when it lands, and whether the payoff delivers. |
| Engagement | 25% | Keeps moving: reactions, pace, no long gaps, a clear story. |
| Viral potential | 20% | Quotable lines, laughs, conflict, a payoff people would send to a friend. |
| Trend fit | 15% | Gen Z slang and streamer culture, and trends that are active right now (see Social Intelligence). |

It also suggests the best length, layout (face cam, screen or split) and caption style, who it appeals to, and lists the clip's weaknesses. It ends with **Publish**, **Review first** or **Skip**. It is an estimate from the transcript, audio and timing. It is never a prediction or a promise of views.

After 30 of your approve/reject decisions (you can change the number in **Settings**), ClipForge can learn its own weights from what you keep. A learned version is only used if it ranks your past decisions better than the standard weights, and every version is kept in **Social Intelligence** so you can compare or go back.

## Quality check

After every render, ClipForge checks the actual file: 1080x1920, H.264 video with AAC audio, the right length, no black screen, has sound, no distortion, no long silences, captions clear of the app buttons, and not cutting someone off mid-word. If a render has a technical fault it is rendered again by itself. Clips that still fail stay out of the **Review Queue** and show up under **Clip Opportunities → Needs fixes**.

## Captions

Four styles: **Bold** (white, purple highlight), **Gaming** (big, yellow highlight), **Minimal** (smaller, normal case) and **Word pop** (one word at a time). Pick one for each video when importing, change it on any clip under **Caption style & watermark** (with size), or set a default in **Settings**. Clips are 20–60 seconds by default; change that in **Settings → Footage & production**. A campaign's own length rules always win.

## Creators, campaigns and the library
- **Add streamers by name** (Creator Management): type one name or a list. ClipForge finds their Kick, Twitch and YouTube channels and adds the ones that are provably theirs; anything it isn't sure about waits for one click.
- **Trending streamers** (Creator Management): finds streamers who are growing fast on Kick, Twitch and YouTube from the platforms' own free data, adds the best (3 at once at most), and stops following them when they cool down.
- **Creator Management** monitors streamers on Kick, Twitch and YouTube. Every finished stream it finds is clipped automatically, once, by reading it part by part and saving only the high-scoring parts. To find streams ClipForge uses the official APIs you set up in **Settings → Monitoring**: YouTube (your connected account or an API key), Twitch (app keys) and Kick (app keys, live status only: Kick's API doesn't list past broadcasts).
- **Campaign Manager**: paste a campaign's brief and press **Read the brief**. ClipForge pulls out the payout, length, platforms, hashtags and do/don't rules, showing the line each one came from, and can fill in the campaign for you. **Find the clips that best fit** gives each clip a match score out of 100 with reasons.
- **Submissions & earnings**: track each clip you post for a campaign. Mark it posted and a 30-minute submit timer starts (or the campaign's own window); you get a reminder at 10 minutes left. Record views and what you were paid. Estimates (views × CPM) are always labelled as estimates.
- ClipForge never joins a campaign, accepts terms or submits anything for you. "I joined this campaign" is a box you tick after doing it yourself.
- **Social Intelligence**: trends with where they came from and when they stop counting (Google Trends searches last 2 days; add your own), the humour types in your clips and how often you keep each, and the learned ranker.
- **Live clipping** (Live Creators page): when a creator you follow goes live, ClipForge watches along by itself. It keeps only the last few minutes, listens and reads chat, and when something stands out it cuts just that part and sends it to the Viral Judge (75+, at most 3 per stream, 20 s minimum). The stream is never saved and its replay isn't clipped again. You can also clip your own stream from OBS: in OBS → Settings → Stream pick Custom and paste the server ClipForge shows, or point ClipForge at the file OBS is recording.
- **Clip → Results**: record views, likes, watch time and earnings after posting. These real numbers are compared with the Viral Judge score.

## Publish to YouTube and TikTok

Open **Publishing**. You bring your own developer keys from each platform (free), which is why there are no per-post fees. Each card lists the steps and shows the exact redirect address to register. Your keys and sign-ins are stored encrypted on your Mac.

**Modes** (on the Publishing page):
- **Manual review** (default): only clips you approved are uploaded, and only when you press Publish.
- **Community guidelines**: every clip is checked against YouTube's, TikTok's and Instagram's rules before it can go up. Spoken slurs are muted, curse words are starred out, and gambling, hate, threats, sexual content, bullying, dangerous acts and ads for alcohol, vapes or guns are never posted.
- **Campaigns about one video or stream**: that video is all there is to clip, so ClipForge takes every good moment from it (78+, up to 30 clips) and posts those first. Then come clips from other campaigns (78+). Clips without a campaign (85+) only go up when no campaign clip is left, or once an app has taken more than 10 posts in a day. The campaign's own rules, the gambling block and the caption checks still apply. Change it on the Publishing page.
- **Campaign automation** (off): ClipForge may post by itself, but only when every check passes: a learned ranker trained on at least 30 of your decisions, a campaign you joined and marked OK for automatic posting, a passed quality check, and a Viral Judge "Publish" verdict above your minimum. It posts as private / only me unless you choose otherwise.
- **Videos to post a day** (top of the Publishing page): one number for everything ClipForge posts by itself. Type it or pick one (10 unless you change it, 50 at most). A video that goes to both YouTube and TikTok counts once. What you post yourself isn't limited.
- **Full manual**: ClipForge never uploads; export and post yourself, then press **I posted it**.

A clip can't be posted twice to the same platform by accident. If the connection drops before the upload starts, ClipForge tries again (up to 3 times). If it drops during the upload it does not retry by itself, because the video may already be there: check your account first.

**YouTube**
- Make a project at console.cloud.google.com, enable YouTube Data API v3, set up the OAuth consent screen (add yourself as a test user), then create a Web application OAuth client with the redirect address shown in the app.
- Google keeps uploads from new API projects **private** until the project passes their API audit. You can still make them public by hand in YouTube Studio.
- The default quota allows roughly 6 uploads per day.

**TikTok (easy way, free)**
- Sign up at buffer.com (Free plan), connect your TikTok there, make an API key with every box ticked, and paste it in the TikTok card on the Publishing page. No TikTok developer app.
- Every clip ClipForge puts on YouTube by itself (publicly) then goes to TikTok too, at most 15 in 24 hours. When YouTube takes no more clips for now, TikTok gets the next ones first and YouTube gets them later. Switch that off in the card. TikTok allows 5 hashtags, so a campaign's own hashtags go first, then #explore #fyp #foryoupage #trending #foryou #capcut #viral, in that order, until there are 5. Clips from a campaign get TikTok's "Paid partnership" label.
- **Your own TikTok app instead (hard):** make one at developers.tiktok.com with Login Kit and Content Posting API. It needs an **https** redirect address (**Settings → Public address**), and posts stay "Only me" until TikTok approves the app.

**Instagram**: ClipForge doesn't upload to Instagram. Its official API needs a Business or Creator account linked to a Facebook app and the video at a public web address, which an app on your Mac doesn't have. Export the clip, post it in Instagram, and press **I posted it** to keep track.

## Rules you should know

Posting another creator's footage can get your accounts struck or demonetized, and downloading from YouTube is against YouTube's terms. Use ClipForge on your own content, with the creator's permission, or for clipping programs that explicitly allow it.

## Speed

- With an NVIDIA graphics card, an hour of video transcribes in a few minutes.
- On a regular processor it is closer to real time. Pick a smaller model in **Settings** (`tiny` or `base`) for speed or `small`/`medium` for accuracy.
- Rendering a clip takes 5–20 seconds.

## Troubleshooting

- **"Python is not installed"**: install it from python.org and tick Add Python to PATH, then start again.
- **Install failed**: check your internet connection, then open ClipForge again.
- **Captions missing**: Settings shows whether this computer's video tools support captions.
- **Face crop is off-centre**: open the clip's **Trim & layout** tab and set Layout to **Blur fill**.
- **A clip isn't in the Review Queue**: it failed the quality check, or scored under your minimum (Settings). Look in **Clip Opportunities** under **Needs fixes** or **Below your minimum score**.
- **"Approve this clip first"** when publishing: you are in Manual review mode. Tick **Approve this clip** in the Publish window.
- **"Already on YouTube/TikTok"**: that clip was posted there before. Tick **Post it again** only if you really want a second copy.
- **No clips found in a short video**: the 20 s minimum may be too long for it. Pick a shorter clip length when importing, or lower the minimum in Settings.
- **Stop ClipForge**: **Settings → Updates & app → Quit ClipForge**. Open it again from Spotlight.
- **A download fails**: the platform may be blocking it. Upload the video file instead.

What works today and what is still to come is listed in [docs/FEATURE_STATUS.md](docs/FEATURE_STATUS.md).

## Files

`app.py` server · `engine.py` video tools · `scoring.py` clip finder · `judge.py` Viral Judge · `qc.py` quality check · `intel.py` Social Intelligence · `campaigns.py` campaigns · `publishing.py` / `publish.py` publishing · `permissions.py` footage permission · `vault.py` encryption · `schema.py` database upgrades · `frontend/` dashboard source (built into `static/dist`) · `tests/` automatic tests (`python -m pytest tests`) · `data/` your accounts, videos and clips (created on first run).
