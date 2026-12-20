"""Clip profiles: a library of specialised clipping profiles, each tuned to a different kind of short-form content.

A Gaming Highlights clip and a Podcast clip are not good for the same reasons, so each profile changes how ClipForge
judges a moment:

  style     how much each kind of moment the clip finder already hears counts (laughter, big reactions, conflict,
            money, Gen Z slang, and how much shouting matters)
  signals   extra words and phrases this kind of content is made of (a clutch play, "did you know", "step one",
            "I disagree"). They heat up the timeline so the finder looks there, add points to one sub-score, and
            show up in the clip's reasons. A few are penalties ("mean words" in Wholesome).
  finder    weights for the clip finder's four sub-scores (hook / flow / value / trend)
  judge     weights for the Viral Judge's four categories (hook / engagement / viral / trend)
  length    the length this kind of clip works best at (used for the Viral Judge's recommended length)
  prompt    what the local AI (built in, or Ollama) is told to look for, if one is set up

Everything works without the AI: the rules above are the profile. The AI, when present, is a second opinion that is
blended in, exactly as before.

Viral Moments is ClipForge's original behaviour and stays exactly as it was: no extra signals, the standard weights
and the standard AI prompt. Picking it changes nothing.

Every moment is scored under all 13 profiles (rules only, so it stays fast). Which score counts, first match wins:
the profile picked for this video -> the creator's -> the campaign's -> otherwise each clip's best fit (AUTO).
The local AI, when set up, is only asked about the shortlisted moments, with the prompt of each one's profile.
"""
import re

DEFAULT = "viral"
AUTO = "auto"                 # no profile picked: every clip uses the profile it fits best


def _rx(words):
    return re.compile(r"(?<![a-z0-9'])(?:" + "|".join(words) + r")(?![a-z0-9'])", re.I)


class Signal:
    """A kind of moment a profile looks for. pts per hit (up to 3 hits) go to one sub-score; heat marks the timeline."""

    def __init__(self, key, label, words, sub="value", pts=6, heat=1.0, hook=False, flag=None):
        self.key, self.label, self.sub, self.pts, self.heat, self.hook, self.flag = key, label, sub, pts, heat, hook, flag
        self.uid = key
        self.words = words
        self.rx = _rx(words)

    def public(self):
        return {"key": self.key, "label": self.label, "sub": self.sub, "penalty": self.pts < 0,
                "examples": [e for e in (_example(w) for w in self.words) if len(e) >= 3][:6]}


def _example(pattern):
    """A readable example from a regex fragment, for the profile card ("it'?s giving" -> "it's giving")."""
    s = pattern.replace("'?", "'").replace("\\$", "$").replace("(?:", "(")
    s = re.sub(r"\\d\+?", "10", s)
    s = re.sub(r"\\w[*+]", "", s)
    s = re.sub(r"\[(.)[^\]]*\]", r"\1", s)               # a character range: its first character
    for _ in range(3):
        s = re.sub(r"\(([^|()]*)(\|[^()]*)?\)\??", r"\1", s)   # a group: its first choice
    s = re.sub(r"[\\?*+^]", "", s)
    return re.sub(r"\s+", " ", s).strip()


class Profile:
    def __init__(self, key, number, name, summary, looks_for, icon, color, audience, prompt, style=None, signals=(),
                 finder=None, judge=None, length=(20, 60), caption=None, late_payoff=False, calm=False, trend_bonus=0,
                 uses=None):
        self.key, self.number, self.name, self.summary = key, number, name, summary
        self.looks_for, self.icon, self.color, self.audience, self.prompt = looks_for, icon, color, audience, prompt
        self.style = style or {}
        self.signals = list(signals)
        for s in self.signals:
            s.uid = f"{key}.{s.key}"                  # signal keys repeat between profiles ("emotion"), uids don't
        self.finder, self.judge = finder, judge          # None = ClipForge's standard weights
        self.length, self.caption = length, caption
        self.late_payoff = late_payoff                  # a payoff right at the end is the point (stories, final outcomes)
        self.calm = calm                                # talking content: what is said matters more than how loud it is
        self.trend_bonus = trend_bonus                  # extra points per trending term (Trend-Aware)
        self.uses = uses                                # "campaign" or "trends": draws on another part of ClipForge

    def public(self, finder_default, judge_default):
        return {"key": self.key, "number": self.number, "name": self.name, "summary": self.summary,
                "looks_for": self.looks_for, "icon": self.icon, "color": self.color, "audience": self.audience,
                "signals": [s.public() for s in self.signals], "style": self.style,
                "finder": self.finder or finder_default, "judge": self.judge or judge_default,
                "length": list(self.length), "caption": self.caption, "late_payoff": self.late_payoff,
                "calm": self.calm, "uses": self.uses, "standard": self.key == DEFAULT}


_BASE_PROMPT = ("You are an expert TikTok / Shorts clipper who edits streamer content (IShowSpeed, Kai Cenat, Adin Ross style) "
                "for a Gen Z audience. Judge this transcript excerpt as a standalone clip. A great clip has an immediate hook, "
                "an unexpected or over-the-top moment (shock, rage, laughter, a fail, a big win or loss, an argument, a funny "
                "line), and ends right after the payoff. Boring talking, housekeeping and chat-reading score low.")
# The standard of the top clipping channels (WClipMedia, Worthy Streamers), for every profile: what makes a moment.
STANDARD = (" Hold it to the standard of a top clipping channel: genuinely funny conversations and unexpected reactions, "
            "roasting and banter, controversial opinions, awkward or embarrassing situations, plot twists and reveals, "
            "funny real-life stories, genuine emotion, and conversations that make people curious and want to comment. "
            "It needs enough context to follow without the stream, and a payoff. Shouting, swearing or high energy on "
            "their own are NOT a moment: if nothing funny, surprising or interesting is actually said or happens, score "
            "it low.")

PROFILES = [
    Profile(
        "viral", 1, "Viral Moments",
        "General-purpose detection of highly engaging, surprising and shareable moments.",
        ["Big reactions", "Surprises", "Laughter", "Drama", "Money on the line", "Quotable lines"],
        "flame", "#f97316", "General short-form viewers", _BASE_PROMPT),

    Profile(
        "genz_comedy", 2, "Gen Z Comedy & Memes",
        "Irony, sarcasm, absurd humour, unexpected punchlines, relatable situations and meme-worthy moments.",
        ["Irony and sarcasm", "Absurd humour", "Unexpected punchlines", "Relatable situations", "Meme-worthy lines"],
        "laugh", "#eab308", "Gen Z viewers who send memes to friends",
        "You are a Gen Z comedy editor who finds clips that become memes. A great clip has irony, sarcasm, absurd or "
        "random humour, a punchline nobody saw coming, or a situation everyone relates to, and it works with no context. "
        "Timing matters: set-up, then the punchline, then out. Generic hype with no joke, long explanations and "
        "housekeeping score low.",
        style={"laugh": 1.8, "react": 1.2, "conflict": 0.8, "money": 0.7, "genz": 1.6},
        signals=[
            Signal("irony", "Irony or sarcasm", [r"yeah right", r"sure buddy", r"oh great", r"great job", r"love that for (you|me|him|her)",
                                                 r"as if", r"said no one", r"totally normal", r"very (normal|healthy)", r"what a surprise",
                                                 r"thanks i hate it", r"10 out of 10", r"ten out of ten", r"nailed it"], "value", 7, 1.2),
            Signal("absurd", "Absurd or random", [r"why is there a", r"what is happening", r"so random", r"unhinged", r"chaos",
                                                  r"chaotic", r"makes no sense", r"for no reason", r"out of nowhere", r"who let", r"bro what"],
                   "value", 6, 1.2),
            Signal("relatable", "Relatable", [r"literally me", r"every (single )?time", r"nobody", r"we all", r"be honest",
                                              r"tell me why", r"you know when", r"when you", r"every(one|body) (does|has)", r"relatable"],
                   "trend", 6, 0.8, hook=True),
            Signal("meme", "Meme-worthy line", [r"it'?s giving", r"the way", r"i'?m weak", r"rent free", r"ate", r"understood the assignment",
                                                r"caught in 4k", r"main character", r"not the", r"plot twist", r"emotional damage",
                                                r"i'?m deceased", r"pause"], "trend", 6, 1.0),
        ],
        finder={"hook": 0.30, "flow": 0.20, "value": 0.30, "trend": 0.20},
        judge={"hook": 0.35, "engagement": 0.20, "viral": 0.25, "trend": 0.20},
        length=(12, 35), caption="emphasis"),

    Profile(
        "gaming", 3, "Gaming Highlights",
        "Insane plays, clutch moments, unexpected wins, fails, funny gameplay and impressive skill.",
        ["Clutch plays", "Unexpected wins", "Fails and throws", "Funny gameplay", "Impressive skill"],
        "gamepad", "#22c55e", "Gamers and stream fans",
        "You are a gaming highlights editor. A great clip shows an insane play, a clutch, an unexpected win, a "
        "spectacular fail or funny gameplay, with the player's reaction right after. The play itself is the hook: it "
        "should start just before the action and end on the reaction. Menus, loading, inventory management, "
        "explaining settings and long quiet stretches score low.",
        style={"react": 1.6, "laugh": 1.0, "conflict": 0.9, "money": 0.6, "loud": 1.3},
        signals=[
            Signal("clutch", "Clutch or insane play", [r"clutch\w*", r"1 ?v ?[2-5]", r"one v (two|three|four|five)", r"ace", r"(triple|quad|penta) kill",
                                                       r"head ?shot", r"no ?scope", r"snip(ed|ing)", r"first try", r"world record",
                                                       r"speed ?run", r"insane play", r"cracked", r"diff", r"one tap(ped)?"], "value", 8, 1.5, hook=True),
            Signal("win", "Win", [r"we won", r"i won", r"victory", r"dub", r"gg", r"winner winner", r"champion", r"we got it",
                                  r"let'?s go+", r"easy", r"ez"], "value", 5, 1.0),
            Signal("fail", "Fail or throw", [r"i died", r"threw", r"throwing", r"missed", r"noob", r"skill issue", r"lag+(ed|ing)?",
                                             r"rage ?quit", r"glitch\w*", r"bugged", r"how did i (miss|die|lose)", r"sold"], "value", 6, 1.2),
            Signal("game", "Gameplay talk", [r"boss", r"ranked", r"round", r"respawn", r"loot", r"ult", r"lobby", r"squad",
                                             r"zone", r"storm", r"elo", r"match", r"kills?", r"spawn", r"build", r"pushing", r"rotate"],
                   "trend", 3, 0.4),
        ],
        finder={"hook": 0.30, "flow": 0.20, "value": 0.38, "trend": 0.12},
        judge={"hook": 0.35, "engagement": 0.30, "viral": 0.25, "trend": 0.10},
        length=(12, 35), caption="gaming"),

    Profile(
        "reactions", 4, "Streamer Reactions",
        "Authentic reactions, rage, laughter, shock, arguments, unexpected interactions and emotional responses.",
        ["Shock", "Rage", "Laughter", "Arguments", "Unexpected interactions", "Emotional responses"],
        "zap", "#ef4444", "Stream fans who share big reactions",
        "You are a streamer-reactions editor. A great clip is an authentic, over-the-top reaction: shock, rage, "
        "uncontrollable laughter, an argument with chat or a guest, an unexpected interaction, or a genuinely emotional "
        "moment. Show just enough of what caused it, then the full reaction. Calm commentary and reading chat aloud "
        "with no reaction score low.",
        style={"react": 1.8, "conflict": 1.4, "laugh": 1.4, "money": 0.9, "loud": 1.5},
        signals=[
            Signal("shock", "Shock", [r"no way", r"what the", r"are you serious", r"i can'?t believe", r"is this real", r"oh my god",
                                      r"bro what", r"ain'?t no way", r"you'?re lying", r"hold on"], "hook", 6, 1.2, hook=True),
            Signal("rage", "Rage", [r"i'?m so mad", r"are you kidding", r"i'?m done", r"i quit", r"shut up", r"get out",
                                    r"stop it", r"i'?m (crashing|tweaking)", r"crash(ing|ed)? out", r"this is rigged"], "value", 7, 1.3),
            Signal("emotion", "Emotional response", [r"i'?m (literally )?crying", r"i'?m shaking", r"my heart", r"i'?m speechless",
                                                     r"goosebumps", r"tears"], "value", 6, 1.0),
            Signal("interaction", "Unexpected interaction", [r"who is this", r"who are you", r"he called", r"she called", r"on stream",
                                                            r"in chat", r"just donated", r"raid(ed|ing)?", r"they pulled up", r"knock(ing)? on"],
                   "trend", 4, 0.8),
        ],
        finder={"hook": 0.30, "flow": 0.20, "value": 0.40, "trend": 0.10},
        judge={"hook": 0.40, "engagement": 0.30, "viral": 0.20, "trend": 0.10},
        length=(10, 30), caption="emphasis"),

    Profile(
        "podcast", 5, "Podcast & Conversations",
        "Interesting conversations, powerful statements, funny exchanges, unusual opinions and memorable quotes.",
        ["Powerful statements", "Memorable quotes", "Funny exchanges", "Unusual opinions", "Interesting conversations"],
        "mic", "#8b5cf6", "Podcast and long-form listeners",
        "You are a podcast clip editor. A great clip is a self-contained moment of conversation: a powerful statement, "
        "a memorable quote, an unusual opinion, an interesting story or a funny exchange between the hosts. It should "
        "open on the strongest line or a question and make sense with no context. Rambling, small talk, ad reads and "
        "clips that need the earlier conversation to make sense score low.",
        style={"laugh": 1.2, "react": 0.9, "conflict": 1.1, "loud": 0.6},
        signals=[
            Signal("statement", "Powerful statement", [r"the truth is", r"here'?s the thing", r"the problem is", r"nobody (tells|talks about)",
                                                       r"most people", r"the secret", r"i believe", r"the biggest", r"the reality is",
                                                       r"let me be clear", r"the one thing", r"if you want to"], "value", 7, 1.2, hook=True),
            Signal("opinion", "Unusual opinion", [r"unpopular opinion", r"hot take", r"i don'?t think", r"people don'?t realise",
                                                  r"people don'?t realize", r"overrated", r"underrated", r"i'?ll be honest",
                                                  r"controversial"], "trend", 7, 1.1, hook=True),
            Signal("question", "Big question", [r"what do you think", r"would you", r"do you think", r"have you ever", r"why do (people|we)",
                                                r"what would you"], "hook", 5, 0.6, hook=True),
            Signal("insight", "Memorable insight", [r"the lesson", r"what i learned", r"changed my life", r"the moment i realised",
                                                    r"the moment i realized", r"that'?s when i", r"never forget"], "value", 6, 1.0),
        ],
        finder={"hook": 0.25, "flow": 0.25, "value": 0.40, "trend": 0.10},
        judge={"hook": 0.35, "engagement": 0.30, "viral": 0.25, "trend": 0.10},
        length=(25, 60), caption="bold", calm=True),

    Profile(
        "debates", 6, "Debates & Hot Takes",
        "Controversial opinions, disagreements, compelling arguments and discussions that encourage comments.",
        ["Controversial opinions", "Disagreements", "Compelling arguments", "Comment bait"],
        "swords", "#f43f5e", "Commentary viewers who love to argue in the comments",
        "You are a debate and commentary editor. A great clip has a controversial opinion, a real disagreement, a sharp "
        "comeback or a compelling argument, and makes viewers want to comment and pick a side. Open on the hot take or "
        "the clash, keep both sides if there are two, and end on the strongest line. Polite agreement, filler and "
        "arguments that need lots of context score low.",
        style={"conflict": 1.8, "react": 1.2, "laugh": 0.9, "loud": 1.1},
        signals=[
            Signal("disagree", "Disagreement", [r"i disagree", r"that'?s not true", r"you'?re wrong", r"no no", r"hold on", r"let me finish",
                                                r"that'?s (a lie|false|ridiculous|crazy)", r"with all due respect", r"come on",
                                                r"you can'?t be serious", r"that makes no sense"], "value", 8, 1.4, hook=True),
            Signal("hot_take", "Hot take", [r"controversial", r"unpopular opinion", r"hot take", r"nobody wants to hear", r"i'?ll say it",
                                            r"offend", r"overrated", r"i don'?t care what", r"say what you want"], "trend", 8, 1.3, hook=True),
            Signal("argument", "Compelling argument", [r"the fact is", r"the evidence", r"prove it", r"statistic\w*", r"the point is",
                                                       r"because", r"think about it", r"name one", r"explain"], "value", 4, 0.6),
            Signal("challenge", "Challenge", [r"how can you", r"why would", r"do you really", r"so you'?re saying", r"answer the question",
                                              r"are you saying"], "hook", 6, 0.9, hook=True),
        ],
        finder={"hook": 0.30, "flow": 0.20, "value": 0.30, "trend": 0.20},
        judge={"hook": 0.30, "engagement": 0.30, "viral": 0.25, "trend": 0.15},
        length=(20, 60), caption="bold"),

    Profile(
        "storytelling", 7, "Storytelling & Confessions",
        "Personal stories, suspense, unexpected twists, confessions and satisfying narrative payoffs.",
        ["Personal stories", "Suspense", "Twists", "Confessions", "Satisfying payoffs"],
        "book", "#0ea5e9", "Storytime fans who watch to the end",
        "You are a storytime editor. A great clip is a complete short story: a hook that promises a story, rising "
        "suspense, a twist or confession, and a satisfying payoff at the end. The payoff can land right at the end. "
        "Stories with no ending, rambling with no point and clips that start mid-story score low.",
        style={"laugh": 1.0, "react": 1.0, "conflict": 1.0, "loud": 0.7},
        signals=[
            Signal("story", "Story opening", [r"so one time", r"story ?time", r"let me tell you", r"true story", r"back when",
                                              r"i remember", r"years ago", r"when i was", r"growing up", r"this one time",
                                              r"so basically", r"long story short"], "hook", 8, 0.8, hook=True),
            Signal("suspense", "Suspense", [r"and then", r"suddenly", r"out of nowhere", r"guess what", r"you won'?t believe",
                                            r"turns out", r"little did", r"that'?s when", r"all of a sudden", r"i look over"], "value", 5, 1.0),
            Signal("confession", "Confession", [r"i'?ve never told", r"confession", r"i have to admit", r"to be honest", r"i lied",
                                                r"secret", r"i regret", r"embarrass\w*", r"nobody knows", r"i never told"], "value", 7, 1.2, hook=True),
            Signal("payoff", "Payoff", [r"and that'?s (why|how)", r"ever since", r"plot twist", r"the end", r"to this day",
                                        r"and it turns out", r"the twist"], "value", 7, 1.4),
        ],
        finder={"hook": 0.25, "flow": 0.30, "value": 0.35, "trend": 0.10},
        judge={"hook": 0.30, "engagement": 0.35, "viral": 0.25, "trend": 0.10},
        length=(30, 75), caption="bold", late_payoff=True, calm=True),

    Profile(
        "education", 8, "Education & Interesting Facts",
        "Surprising facts, insights, explanations, useful knowledge and information people want to share.",
        ["Surprising facts", "Insights", "Clear explanations", "Useful knowledge", "Shareable information"],
        "lightbulb", "#14b8a6", "Curious viewers who share what they learn",
        "You are an educational short-form editor. A great clip opens with a surprising fact or a question, explains "
        "one idea clearly, and leaves the viewer knowing something worth sharing. Clarity matters more than energy. "
        "Rambling, clips that need earlier context, and tangents with no takeaway score low.",
        style={"react": 0.6, "laugh": 0.7, "conflict": 0.6, "money": 1.0, "loud": 0.4},
        signals=[
            Signal("fact", "Surprising fact", [r"did you know", r"fun fact", r"most people (don'?t|think)", r"it turns out", r"believe it or not",
                                               r"scientists", r"studies? (show|found)", r"research", r"\d+ ?(%|percent)", r"actually",
                                               r"the reason (is|why)", r"here'?s why"], "value", 7, 1.3, hook=True),
            Signal("explain", "Clear explanation", [r"because", r"which means", r"that'?s why", r"in other words", r"the way it works",
                                                    r"basically", r"for example", r"imagine", r"think of it"], "flow", 4, 0.6),
            Signal("insight", "Insight", [r"the key", r"the trick", r"the secret", r"the lesson", r"what this means", r"the takeaway",
                                          r"the difference (is|between)", r"the real reason"], "value", 6, 1.0, hook=True),
        ],
        finder={"hook": 0.30, "flow": 0.25, "value": 0.40, "trend": 0.05},
        judge={"hook": 0.35, "engagement": 0.30, "viral": 0.25, "trend": 0.10},
        length=(25, 60), caption="bold", calm=True),

    Profile(
        "tutorial", 9, "Tutorials & How-To",
        "Practical demonstrations, tips, shortcuts, problem-solving and immediately useful information.",
        ["Practical demos", "Tips and shortcuts", "Problem-solving", "Step-by-step", "Instantly useful"],
        "wrench", "#06b6d4", "People who save clips to try later",
        "You are a tutorial and how-to editor. A great clip solves one problem: it names the problem or promises the "
        "result up front, shows the steps or the trick, and ends once it works. Viewers should be able to use it "
        "immediately. Long intros, off-topic talk and steps that depend on earlier parts of the video score low.",
        style={"react": 0.6, "laugh": 0.6, "conflict": 0.5, "money": 0.9, "loud": 0.4},
        signals=[
            Signal("steps", "Step by step", [r"step (one|two|three|\d)", r"first(ly)?", r"next", r"then you", r"finally", r"here'?s how",
                                             r"how to", r"all you (have|need) to do", r"make sure", r"don'?t forget"], "flow", 5, 0.8, hook=True),
            Signal("tip", "Tip or shortcut", [r"tip", r"hack", r"shortcut", r"trick", r"pro tip", r"save (time|money)", r"easier",
                                              r"faster", r"instead of", r"the best way"], "value", 7, 1.3, hook=True),
            Signal("fix", "Problem solved", [r"problem", r"fix\w*", r"solve\w*", r"the issue", r"if you('?re| are) struggling", r"mistake",
                                             r"wrong way", r"right way", r"works every time", r"and that'?s it"], "value", 6, 1.0),
        ],
        finder={"hook": 0.30, "flow": 0.30, "value": 0.35, "trend": 0.05},
        judge={"hook": 0.35, "engagement": 0.35, "viral": 0.20, "trend": 0.10},
        length=(20, 60), caption="minimal", calm=True),

    Profile(
        "wholesome", 10, "Wholesome & Emotional",
        "Heartwarming interactions, inspirational moments, kindness, achievements and genuine emotion.",
        ["Heartwarming moments", "Kindness", "Achievements", "Inspiration", "Genuine emotion"],
        "heart", "#ec4899", "Viewers who share feel-good moments",
        "You are a wholesome and emotional moments editor. A great clip shows genuine kindness, a heartwarming "
        "interaction, an inspiring moment, a hard-won achievement or real emotion, and leaves the viewer feeling good. "
        "Build to the emotional moment and let it breathe. Mean-spirited humour, rage, insults and drama score low.",
        style={"conflict": 0.3, "laugh": 1.1, "react": 1.0, "money": 0.7, "loud": 0.8},
        signals=[
            Signal("kind", "Kindness", [r"thank you( so much)?", r"love you", r"proud of (you|me|him|her)", r"you deserve", r"so sweet",
                                        r"that'?s beautiful", r"made my day", r"appreciate", r"means a lot", r"god bless", r"you'?re amazing"],
                   "value", 7, 1.2),
            Signal("emotion", "Genuine emotion", [r"i'?m (so )?emotional", r"tears", r"i'?m crying", r"happy tears", r"goosebumps",
                                                  r"my heart", r"i'?m shaking"], "value", 6, 1.1),
            Signal("achieve", "Achievement", [r"i did it", r"we did it", r"finally", r"dream", r"first time", r"graduat(ed|ion|ing)",
                                              r"promoted", r"milestone", r"made it"], "value", 6, 1.2, hook=True),
            Signal("inspire", "Inspiration", [r"never give up", r"keep going", r"you can do", r"believe in", r"don'?t give up"],
                   "trend", 5, 0.8),
            Signal("mean", "Mean or angry words", [r"idiot", r"stupid", r"trash", r"i hate", r"shut up", r"loser", r"clown"],
                   "value", -8, 0.0, flag="Mean or angry words, which do not fit a wholesome clip"),
        ],
        finder={"hook": 0.25, "flow": 0.25, "value": 0.40, "trend": 0.10},
        judge={"hook": 0.30, "engagement": 0.30, "viral": 0.30, "trend": 0.10},
        length=(15, 50), caption="bold"),

    Profile(
        "challenges", 11, "Challenges & Competition",
        "High-stakes challenges, progression, close contests, pressure, comebacks and final outcomes.",
        ["High stakes", "Close contests", "Pressure moments", "Comebacks", "Final outcomes"],
        "trophy", "#f59e0b", "Viewers who stay to see who wins",
        "You are a challenge and competition editor. A great clip makes the stakes clear, shows the pressure or a close "
        "contest, and ends on the outcome: the win, the loss, the comeback. The result can land right at the end. "
        "Clips that cut before the outcome, rules explanations with no action, and low-stakes stretches score low.",
        style={"money": 1.4, "react": 1.4, "conflict": 1.0, "laugh": 0.9, "loud": 1.2},
        signals=[
            Signal("stakes", "High stakes", [r"last (chance|round|try)", r"final round", r"if i lose", r"if you win", r"for \$?\d+",
                                             r"eliminat(ed|ion|e)", r"winner", r"loser", r"prize", r"on the line", r"do or die",
                                             r"sudden death", r"winner takes all"], "hook", 7, 1.2, hook=True),
            Signal("progress", "Progression", [r"level \d+", r"round \d+", r"day \d+", r"attempt", r"try number", r"almost", r"so close",
                                               r"one more", r"halfway"], "flow", 4, 0.7),
            Signal("pressure", "Pressure", [r"seconds left", r"(\d+|ten|five|three) seconds", r"time'?s (up|running out)", r"hurry",
                                            r"countdown", r"pressure", r"nervous", r"clock"], "value", 6, 1.2),
            Signal("outcome", "Outcome or comeback", [r"comeback", r"came back", r"(i|you|he|she|we|they) won", r"(i|you|he|she|we|they) lost",
                                                      r"it'?s a tie", r"draw", r"it'?s over", r"did it", r"the winner is"], "value", 8, 1.5),
        ],
        finder={"hook": 0.28, "flow": 0.22, "value": 0.38, "trend": 0.12},
        judge={"hook": 0.35, "engagement": 0.30, "viral": 0.25, "trend": 0.10},
        length=(20, 60), caption="emphasis", late_payoff=True),

    Profile(
        "trend_aware", 12, "Trend-Aware Content",
        "Identifies current social formats, emerging humour patterns, relevant memes and opportunities to adapt trends.",
        ["Current formats", "Trending topics", "Emerging humour", "Relevant memes", "Trend adaptations"],
        "trending", "#a855f7", "Viewers following what is trending right now",
        "You are a trend-aware short-form editor. A great clip fits a current social format or meme, touches a topic "
        "that is trending right now, or could be adapted into a trend (a sound, a format, a catchphrase). Note which "
        "trend it fits. Dated memes, moments with no link to anything current and housekeeping score low.",
        style={"laugh": 1.2, "react": 1.1, "genz": 1.8},
        signals=[
            Signal("format", "Current format or meme", [r"pov", r"nobody", r"tell me (you|without)", r"it'?s giving", r"rent free",
                                                        r"(cottage|goblin|\w+)core", r"(my|this|our) \w+ era", r"understood the assignment",
                                                        r"caught in 4k", r"the ick", r"delulu", r"roman empire", r"npc", r"aura",
                                                        r"brain ?rot", r"very demure", r"6-?7", r"six seven", r"this is (so )?(peak|cinema)",
                                                        r"we listen and we don'?t judge", r"chat is this real"], "trend", 8, 1.2, hook=True),
            Signal("catchphrase", "Catchphrase people repeat", [r"say less", r"it'?s over", r"we'?re so back", r"let him cook",
                                                                r"he'?s cooking", r"crash(ing|ed)? out", r"locked in", r"no cap"],
                   "trend", 6, 1.0),
        ],
        finder={"hook": 0.25, "flow": 0.15, "value": 0.25, "trend": 0.35},
        judge={"hook": 0.30, "engagement": 0.15, "viral": 0.20, "trend": 0.35},
        length=(12, 40), caption="emphasis", trend_bonus=8, uses="trends"),

    Profile(
        "rewards", 13, "Content Rewards Optimiser",
        "Prioritises campaign requirements, creator eligibility, brief compliance, engaging moments and "
        "campaign-specific clip production.",
        ["Campaign requirements", "Creator eligibility", "Brief compliance", "Engaging moments", "Campaign-ready clips"],
        "badge", "#10b981", "The campaign's target audience",
        "You are a Content Rewards clipper. Clips are paid only if the campaign accepts them, so the campaign brief "
        "comes first: the topic, the required moments, the length and anything restricted. Among clips that follow the "
        "brief, prefer the most engaging ones with a clear hook. A clip that breaks a restriction or ignores the brief "
        "scores low however entertaining it is.",
        style={},
        signals=[],
        finder={"hook": 0.28, "flow": 0.25, "value": 0.32, "trend": 0.15},
        judge=None, length=(15, 60), uses="campaign"),
]

BY_KEY = {p.key: p for p in PROFILES}
CAMPAIGN_SHARE = 0.4          # Content Rewards Optimiser: how much of the final score is the campaign fit


def get(key):
    return BY_KEY.get(key or "") or BY_KEY[DEFAULT]


ALL_SIGNALS = [s for p in PROFILES for s in p.signals]


def valid(key):
    return key in BY_KEY or key == AUTO


def clean(key):
    """A stored value: a known key, 'auto', or '' (none picked here)."""
    key = str(key or "").strip()
    return key if valid(key) else ""


def name(key):
    return "All profiles (best fit)" if key == AUTO else get(key).name


def library():
    import judge
    import scoring
    return [p.public(scoring.WEIGHTS, judge.WEIGHTS) for p in PROFILES]


def resolve(opts=None, creator=None, campaign=None):
    """Which profile's score counts: this video's pick -> the creator's -> the campaign's -> AUTO (each clip's best fit)."""
    for v in ((opts or {}).get("clip_profile"), (creator or {}).get("clip_profile"), (campaign or {}).get("clip_profile")):
        if v and valid(v):
            return v
    return AUTO


def for_project(project, opts=None):
    """The profile key for a project, from its options, its creator and its campaign."""
    import rules
    if opts is None:
        opts = rules._j((project or {}).get("options"), {})
    if valid((opts or {}).get("clip_profile")):
        return opts["clip_profile"]
    if not project:
        return AUTO
    ctx = rules.context_for_project(project)
    return resolve(opts, ctx.get("creator"), ctx.get("campaign"))


# ---------------------------------------------------------------- applying a profile to the clip finder

def _scaled_weights(base, learned, default):
    """Keep what learning found (which sub-score you favour) on top of the profile's own weights."""
    if not learned:
        return dict(base)
    w = {k: base[k] * (learned.get(k, default[k]) / default[k] if default[k] else 1.0) for k in base}
    s = sum(w.values()) or 1.0
    return {k: v / s for k, v in w.items()}


def apply(brief, key, campaign=None):
    """Turn a parsed brief into one for this profile. The brief keeps everything it had (what you typed, what was learned)."""
    import scoring
    p = get(key)
    brief["profile_key"] = p.key
    brief["_signals"] = p.signals
    brief["_late_payoff"] = p.late_payoff
    brief["_trend_bonus"] = p.trend_bonus
    for k, m in p.style.items():
        brief["style"][k] = brief["style"].get(k, 1.0) * m
    if p.finder:
        brief["weights"] = _scaled_weights(p.finder, brief.get("weights"), scoring.WEIGHTS)
    if p.uses == "campaign" and campaign:
        words = campaign_words(campaign)
        have = set(brief.get("want", []))
        brief["want"] = list(brief.get("want", [])) + [w for w in words if w not in have][:30]
        avoid = [r.strip().lower() for r in re.split(r"[\n,;]+", campaign.get("restrictions") or "") if 2 < len(r.strip()) <= 40]
        brief["avoid"] = list(brief.get("avoid", [])) + [a for a in avoid if a not in brief.get("avoid", [])]
        rules_text = campaign_rules_text(campaign)
        if rules_text and rules_text not in (brief.get("text") or ""):
            brief["text"] = ((brief.get("text") or "") + "\n" + rules_text).strip()[:3000]
    return brief


_CAMP_STOP = set("that this with have from your they their there about would should could clips clip video videos must make "
                 "sure post posts posting content creator creators campaign views view only also into just more than when what "
                 "will been were them then each every other these those some such paid payout per thousand dollars cents "
                 "minimum maximum seconds second long length tiktok youtube instagram shorts reels hashtag hashtags submit "
                 "submission submissions approved approval budget rate original watermark please include including need "
                 "needs want wants must don't dont not allowed".split())


def campaign_words(camp):
    text = " ".join(str(camp.get(k) or "") for k in ("brief", "instructions", "name")).lower()
    seen, out = set(), []
    for w in re.findall(r"[a-z][a-z'\-]{3,}", text):
        if w in _CAMP_STOP or w in seen:
            continue
        seen.add(w)
        out.append(w)
    return out


def campaign_rules_text(camp):
    bits = []
    if camp.get("name"):
        bits.append(f"Campaign: {camp['name']}.")
    lo, hi = camp.get("min_len") or 0, camp.get("max_len") or 0
    if lo or hi:
        bits.append(f"Length {lo or 0:g} to {hi or 'any'} seconds.")
    for label, k in (("Instructions", "instructions"), ("Editing", "editing"), ("Restricted", "restrictions"), ("Brief", "brief")):
        if (camp.get(k) or "").strip():
            bits.append(f"{label}: {camp[k].strip()[:500]}")
    return " ".join(bits)[:1400]


# ---------------------------------------------------------------- scoring helpers used by scoring.py and judge.py

def signal_points(c, text, first, tl, signals, a, b):
    """Add each signal's points to the candidate's sub-scores. -> (bonus by sub-score, reasons, flags, hits)"""
    bonus = {"hook": 0.0, "flow": 0.0, "value": 0.0, "trend": 0.0}
    reasons, flags, hits = [], [], []
    sig_tl = (tl or {}).get("signals") or {}
    for s in signals:
        arr = sig_tl.get(s.uid)
        n = float(arr[a:b].sum()) if arr is not None and len(arr) else float(len(s.rx.findall(text)))
        if not n:
            continue
        hits.append(s.key)
        bonus[s.sub] += min(n, 3) * s.pts
        if s.hook and s.pts > 0 and s.rx.search(first):
            bonus["hook"] += 6
        if s.pts > 0:
            reasons.append(s.label)
        elif s.flag:
            flags.append(s.flag)
    return bonus, reasons, flags, hits


def profile_viral(text, key):
    """Extra Viral Judge 'viral' points for the moments this profile is made of (none for Viral Moments)."""
    p = get(key)
    v, labels = 0.0, []
    for s in p.signals:
        n = len(s.rx.findall(text or ""))
        if n:
            v += min(n, 3) * (4 if s.pts > 0 else -6)
            if s.pts > 0:
                labels.append(s.label)
    return v, labels


def campaign_fit(cand, camp, creator_id=None):
    """How well a moment fits a campaign, out of 100, with a reason for every part. Rule-based; no AI needed."""
    text = (cand.get("text") or "").lower()
    dur = float(cand.get("end", 0)) - float(cand.get("start", 0))
    items = []

    def add(label, mx, got, detail):
        items.append({"label": label, "max": mx, "got": round(got), "detail": detail})
    lo, hi = camp.get("min_len") or 0, camp.get("max_len") or 0
    if lo or hi:
        ok = (not lo or dur >= lo - 0.3) and (not hi or dur <= hi + 0.3)
        add("Campaign length", 25, 25 if ok else 0, f"{dur:.0f} s; the campaign wants {lo or 0:g}–{hi or 'any'} s")
    else:
        add("Campaign length", 25, 25 if 12 <= dur <= 90 else 12, f"{dur:.0f} s; the campaign sets no limit")
    words = campaign_words(camp)
    hit = sorted({w for w in words if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", text)})
    if words:
        add("Follows the brief", 35, min(35, 12 * len(hit)), ("says " + ", ".join(hit[:5])) if hit else "none of the brief's topics come up")
    else:
        add("Follows the brief", 35, 20, "the campaign has no brief text to compare with")
    bad = [r.strip() for r in re.split(r"[\n,;]+", (camp.get("restrictions") or "").lower()) if r.strip()]
    broke = [r for r in bad if any(re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", text) for w in re.findall(r"[a-z]{5,}", r))]
    add("Avoids restricted content", 25, 0 if broke else 25, ("may break: " + broke[0][:80]) if broke else "nothing restricted in the words")
    elig, why = True, "eligible"
    from datetime import date
    today = date.today().isoformat()
    if not camp.get("active", 1):
        elig, why = False, "the campaign is switched off"
    elif camp.get("end_date") and today > camp["end_date"]:
        elig, why = False, f"the campaign ended {camp['end_date']}"
    elif camp.get("start_date") and today < camp["start_date"]:
        elig, why = False, f"the campaign starts {camp['start_date']}"
    elif creator_id:
        try:
            import permissions
            ok, msg, _ = permissions.check(creator_id, campaign_id=camp.get("id"))
            if not ok:
                elig, why = False, msg or "no permission recorded for this creator"
        except Exception:
            pass
    add("Creator and campaign eligible", 15, 15 if elig else 0, why)
    score = int(max(0, min(100, round(sum(i["got"] for i in items)))))
    return {"score": score, "items": items, "eligible": elig, "broke": bool(broke)}


def ai_prompt(key, text, brief=""):
    """The prompt the local AI gets for one moment under this profile. Same JSON reply as always, so nothing else changes."""
    p = get(key)
    std = p.key == DEFAULT
    return (p.prompt + STANDARD + " "
            "Score each from 0-100: hook (first line grabs attention), flow (clean start and end), value ("
            + ("how entertaining the payoff is" if std else "how strong the moment is for this kind of clip") + "), trend ("
            + ("Gen Z humour, shareable, sparks comments" if std else "shareable, sparks comments, fits what is popular now") + ").\n"
            + (("The creator said they are looking for: " + brief[:600] + "\n") if brief else "") +
            "Also: share (0-100, would someone realistically send this to a friend?), loud_only (true when it is mostly "
            "shouting, swearing or hype with no joke, story, argument or surprise), payoff (true when it ends on a "
            "satisfying punchline, reveal or reaction).\n"
            'Reply with JSON only: {"hook":0,"flow":0,"value":0,"trend":0,"share":0,"loud_only":false,"payoff":true,'
            '"title":"catchy title, max 8 words","reason":"one short sentence"}\n\nTRANSCRIPT:\n' + (text or "")[:3500])


# ---------------------------------------------------------------- try a line under every profile (the Clip Profiles page)

def _fake_words(text):
    """Word timings for typed text, at a normal talking pace, so it can go through the real clip finder."""
    words, t = [], 0.0
    for w in text.split():
        d = 0.16 + 0.03 * min(len(w), 10)
        words.append({"w": w, "s": round(t, 2), "e": round(t + d, 2)})
        t += d + (0.45 if w[-1:] in ".!?" else 0.05)
    return words


def try_text(text, trend_terms=()):
    """Score typed text under every profile with the same finder and Viral Judge a real clip goes through. No AI."""
    import judge
    import scoring
    words = _fake_words(text)
    if not words:
        return []
    end = words[-1]["e"]
    sents = scoring.to_sentences(words)
    first = " ".join(w["w"] for w in sents[0]["words"]) if sents else text
    last = " ".join(w["w"] for w in sents[-1]["words"]) if sents else text
    trend_re = scoring.trend_regex(list(trend_terms)) if trend_terms else None
    out = []
    for p in PROFILES:
        brief = apply(scoring.parse_brief(""), p.key)
        tl = scoring.build_timeline(words, None, brief["style"], t_end=end, signals=brief["_signals"])
        c = {"start": 0.0, "end": end, "dur": end, "words": words, "text": text, "first": first, "last": last,
             "clean_start": True, "clean_end": True}
        scoring.score_candidate(c, 30, trend_re, tl, brief)
        jd = judge.evaluate(c, None, 5, 180, None, None, profile=p.key)
        out.append({"key": p.key, "number": p.number, "name": p.name, "color": p.color, "icon": p.icon, "score": jd["total"],
                    "finder": c["total"], "recommendation": jd["recommendation"], "looks_for": jd["profile"]["looks_for"],
                    "reasons": [r for r in c["reasons"] if r][:3], "flags": c.get("flags", [])[:2]})
    return sorted(out, key=lambda r: (-r["score"], r["number"]))


# ---------------------------------------------------------------- every profile on every moment

def in_play(campaign=None):
    """The profiles a moment is scored under. Content Rewards Optimiser only counts when there is a campaign
    (without one it would just repeat Viral Moments)."""
    return [p for p in PROFILES if p.uses != "campaign" or campaign]


def briefs_for(base_brief, campaign=None, notes=None):
    """{profile key: brief} for every profile in play, each a copy of what you asked for plus that profile, plus your own
    instructions for that profile (notes: {key: {"instructions", "avoid", "priorities"}})."""
    out = {}
    for p in in_play(campaign):
        b = dict(base_brief)
        b["style"] = dict(base_brief.get("style") or {})
        b["want"], b["avoid"] = list(base_brief.get("want") or []), list(base_brief.get("avoid") or [])
        b = apply_notes(b, (notes or {}).get(p.key))
        out[p.key] = apply(b, p.key, campaign)
    return out


# ---------------------------------------------------------------- your own instructions for each profile

PRIORITY_MULT = {0: 0.6, 1: 1.0, 2: 1.5, 3: 2.0}


def _pri(v):
    import json
    try:
        d = json.loads(v) if isinstance(v, str) else (v or {})
    except Exception:
        d = {}
    return {k: int(x) for k, x in (d or {}).items() if str(x).lstrip("-").isdigit() and 0 <= int(x) <= 3}


def note_json(row):
    row = row or {}
    return {"instructions": row.get("instructions") or "", "avoid": row.get("avoid") or "", "priorities": _pri(row.get("priorities")),
            "updated": row.get("updated")}


def has_note(n):
    n = n or {}
    return bool((n.get("instructions") or "").strip() or (n.get("avoid") or "").strip() or
                any(v != 1 for v in _pri(n.get("priorities")).values()))


def notes_for(user_id):
    import db
    try:
        rows = db.q("SELECT * FROM clip_profile_notes WHERE user_id=?", (user_id,))
    except Exception:
        return {}
    return {r["key"]: note_json(r) for r in rows if r["key"] in BY_KEY}


def save_note(user_id, key, instructions="", avoid="", priorities=None):
    import json
    import time
    import db
    db.x("INSERT INTO clip_profile_notes(user_id, key, instructions, avoid, priorities, updated) VALUES(?,?,?,?,?,?) "
         "ON CONFLICT(user_id, key) DO UPDATE SET instructions=excluded.instructions, avoid=excluded.avoid, "
         "priorities=excluded.priorities, updated=excluded.updated",
         (user_id, key, (instructions or "").strip()[:3000], (avoid or "").strip()[:1500], json.dumps(_pri(priorities)), time.time()))
    return notes_for(user_id).get(key) or note_json(None)


def apply_notes(brief, note):
    """Add your instructions for a profile to that profile's brief: words to look for or avoid, which kinds of moment
    count more, and the text the local AI reads."""
    if not has_note(note):
        return brief
    import scoring
    text = (note.get("instructions") or "").strip()
    avoid = [x.strip() for x in re.split(r"[\n;,]+", note.get("avoid") or "") if x.strip()]
    nb = scoring.parse_brief(text)
    # things to avoid go straight onto the avoid list (so "gambling" is avoided, not read as "more money moments")
    nb["avoid"] += [a.lower()[:60] for a in avoid]
    have_w, have_a = set(brief["want"]), set(brief["avoid"])
    brief["want"] += [w for w in nb["want"] if w not in have_w]
    brief["avoid"] += [w for w in dict.fromkeys(nb["avoid"]) if w not in have_a]
    for k, m in nb["style"].items():
        brief["style"][k] = brief["style"].get(k, 1.0) * m
    for k, lvl in _pri(note.get("priorities")).items():
        brief["style"][k] = brief["style"].get(k, 1.0) * PRIORITY_MULT.get(lvl, 1.0)
    extra = "\n".join([text] + [f"Avoid {a}." for a in avoid]).strip()
    if extra:
        brief["text"] = ((brief.get("text") or "") + "\n" + extra).strip()[:3000]
    return brief


def guess_for_text(text):
    """Which profile some written instructions sound most like (for moving old saved instructions into a profile)."""
    text = (text or "").lower()
    best, score = DEFAULT, 0
    for p in PROFILES:
        n = sum(len(s.rx.findall(text)) for s in p.signals if s.pts > 0)
        n += sum(1 for w in p.looks_for for t in re.findall(r"[a-z]{4,}", w.lower()) if t in text)
        n += sum(2 for t in re.findall(r"[a-z]{4,}", p.name.lower()) if t in text)
        if n > score:
            best, score = p.key, n
    return best


def score_everywhere(cands, target, trend_re, base_tl, briefs, primary=None):
    """Score each moment under every profile (rules only). The profile whose score counts is `primary` when one was
    picked, otherwise the one the moment fits best. Each moment keeps every profile's total in c['fits']."""
    import scoring
    tls = {k: scoring.derive_timeline(base_tl, b["style"], b.get("_signals")) for k, b in briefs.items()}
    for k, b in briefs.items():
        scoring.compile_brief(b)
    keys = ("subs", "reasons", "flags", "total", "auto_title", "peak_t", "brief_hits", "profile_hits")
    for c in cands:
        res = {}
        for k, b in briefs.items():
            x = dict(c)
            scoring.score_candidate(x, target, trend_re, tls[k], b)
            res[k] = x
        fits = {k: x["total"] for k, x in res.items()}
        best = max(fits, key=lambda k: (fits[k], -get(k).number))
        use = primary if primary in res else best
        for f in keys:
            if f in res[use]:
                c[f] = res[use][f]
        c["fits"], c["best_fit"], c["profile_key"] = fits, best, use
        c["_subs_by"] = {k: x["subs"] for k, x in res.items()}
    return cands


def union_timeline(base_tl, briefs):
    """One timeline for finding moments that any profile would want. Each profile's heat is put on the same scale first
    (its own busy-second level), so a quiet kind of content (facts, tutorials) still gets its peaks found next to a loud
    one (gaming, reactions)."""
    import numpy as np
    import scoring
    out = dict(base_tl)
    heats = [scoring.derive_timeline(base_tl, b["style"], b.get("_signals"))["heat"] for b in briefs.values()]
    if not heats:
        return out
    ref = briefs.get(DEFAULT)
    ref_heat = scoring.derive_timeline(base_tl, ref["style"], ref.get("_signals"))["heat"] if ref else heats[0]

    def level(h):
        nz = h[h > 0]
        return float(np.percentile(nz, 90)) if len(nz) > 20 else (float(nz.max()) if len(nz) else 0.0)
    ref_level = level(ref_heat) or 1.0
    scaled = [h * (ref_level / lv) if (lv := level(h)) > 0 else h for h in heats]
    out["heat"] = np.maximum.reduce(scaled + [ref_heat])
    return out
