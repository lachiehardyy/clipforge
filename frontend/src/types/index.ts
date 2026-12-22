export interface Me { user: { username: string } | null; first_run: boolean; version: number }

export interface Permission {
  id: number; creator_id: number; basis: 'campaign' | 'direct'; source: string; evidence: string;
  granted: string | null; expires: string | null; editing: string; status: 'active' | 'revoked';
  platforms: string[]; campaign_ids: number[]; in_force: boolean;
  state: 'active' | 'expiring' | 'expired' | 'not_started' | 'revoked'; created: number; revoked_at: number | null;
}

export interface Stream {
  id: number; creator_id?: number; creator?: string; title: string; url: string; started: number | null;
  duration: number | null; state: string; status: string; project_id: number | null; error: string | null;
  attempts: number; next_try: number | null; platform: string; found?: number; kind?: 'stream' | 'video';
}

export interface Creator {
  id: number; name: string; platform: 'kick' | 'twitch' | 'youtube'; handle: string; url: string; channel_id: string | null;
  status: 'active' | 'paused'; permission: number; permission_note: string; auto: number; campaign_id: number | null;
  profile_id: number | null; watermark_id: number | null; instructions: string; clip_profile: string | null; last_check: number | null;
  last_ok: number | null; last_status: string | null; last_error: string | null; fails: number; next_retry: number | null;
  verified: number; automation: { label: string; level: string; how: string }; latest: Stream | null;
  processed: number; next_scan: number | null; busy: boolean; link_import: boolean; permissions: Permission[]; warning?: string | null;
  posts: 'streams' | 'videos' | 'both' | null; track: 'streams' | 'videos' | null; found_by?: string | null;
}

/** A channel found from just a streamer's name (finder.py). */
export interface FoundChannel { platform: Creator['platform']; handle: string; url: string; name: string; followers: number | null; verified: boolean; live: boolean; why: string }
export interface FoundCreator { name: string; person: string; added: FoundChannel[]; already: FoundChannel[]; maybe: FoundChannel[]; missing: string[]; failed: string[] }

export interface RisingPick {
  id: number; platform: Creator['platform']; handle: string; name: string; url: string; score: number; growth: number | null;
  viewers: number; days: number; why: string; category: string | null; status: string; creator_id: number | null;
  added: number | null; ended: number | null; ended_why: string | null;
}
export interface RisingState {
  settings: Record<'rising_on' | 'rising_max' | 'rising_min_viewers' | 'rising_post', string>; bar: number; blocked: string | null;
  sources: { platform: Creator['platform']; ready: boolean; days: number; error: string | null; last: number | null; learning: boolean }[];
  following: RisingPick[]; candidates: RisingPick[]; dropped: RisingPick[];
}

export interface CaptionOption { text: string; kind?: string; top?: boolean; best?: boolean }
export interface Caption { main: string; alts: string[]; tags: string[]; title: string; attribution?: string; options?: CaptionOption[]; writer?: string }
export interface Check { label: string; ok: boolean; detail: string; kind: 'auto' | 'manual' }
export interface TextCard { text: string; start: number; end: number }

export interface Clip {
  id: number; idx: number; start: number; end: number; duration: number; title: string; score: number;
  subs: Record<string, number>; reasons: string[]; transcript: string; layout: string; captions: boolean;
  status: 'queued' | 'rendering' | 'ready' | 'error'; error: string | null; version: number; has_thumb: boolean;
  w: number | null; h: number | null; used: string | null; cap: Caption | null; cards: TextCard[];
  decision: 'approved' | 'rejected' | null; qa: 'pass' | 'fail' | 'none' | null; checks: Check[];
  wm: Record<string, unknown> | null; cap_pos: number | null; project_id: number;
  dead_air?: boolean; jumpcut?: { cuts: number; removed: number; length: number } | null;
  edit?: ClipEdit | null;
  cleared?: boolean; cleared_why?: string | null;
  judge?: Judge | null; qc?: QC | null; cap_style?: string; cap_size?: number | null;
  // library / clip detail extras
  project_title?: string; creator?: string | null; platform?: string | null; campaign?: string | null; created?: number;
  project?: Project; source?: ClipSource | null;
}

/** The stream or video a clip was cut from (Review Queue groups). released is when it went out; estimated = when found/added instead. */
export interface ClipSource { key: string; creator: string; title: string; platform: string | null; released: number | null; estimated: boolean; url: string | null; live: boolean }

export interface Project {
  id: number; title: string; source: string; kind: string; status: string; progress: number; message: string;
  duration: number | null; error: string | null; created: number; opts: Record<string, unknown>;
  creator_id: number | null; creator_name: string | null; platform: string | null; campaign_id: number | null;
  stream_id: number | null; profile_id: number | null; has_thumb: boolean; analyzed: [number, number];
  timings: Record<string, number> | null; stage: string | null; mode: string | null; clip_count: number;
  top_score: number | null; clips?: Clip[];
}

export interface Campaign {
  id: number; name: string; url: string; start_date: string; end_date: string; platforms: string; min_len: number;
  max_len: number; watermark_id: number | null; profile_id: number | null; clip_profile: string | null; attribution: string; hashtags: string;
  editing: string; restrictions: string; instructions: string; active: number;
  creators: { id: number; name: string; platform: string }[]; clips: number;
  payout_type?: string | null; cpm?: number | null; flat_fee?: number | null; budget?: number | null; currency?: string | null;
  approval_required?: number | null; brief?: string | null; submit_url?: string | null; joined?: number | null; joined_at?: number | null; auto_publish_ok?: number | null;
  video_url?: string | null; video_from?: number | null; video_to?: number | null;
  video_project?: { id: number; status: string; message: string; title: string } | null;
  submit_minutes?: number | null; analysis?: BriefAnalysis | null; money?: { text: string; can_estimate: boolean };
}

export interface Profile { id: number; name: string; instructions: string; avoid: string; priorities: Record<string, number>; used_by: number }
export interface Watermark { id: number; name: string; kind: 'image' | 'text'; text: string; size: number; pos: string; opacity: number; start: number; duration: number; enabled: number; used_by: number; creator_ids: number[]; campaign_ids: number[] }

export interface Lookups { campaigns: Campaign[]; profiles: Profile[]; priorityKeys: Record<string, string>; watermarks: Watermark[]; clipProfiles: ClipProfile[] }

export interface Overview {
  creators: number; monitored: number; live: number; new_videos: number; processing_projects: number;
  processing_clips: number; awaiting_review: number; post_by_hand: number; finished: number; top_score_today: number | null;
  active_campaigns: number; published: number; views: number | null; earnings: number | null;
  expiring_permissions: number; unread: number;
}

export interface Notification { id: number; text: string; link: string; seen: number; created: number }
export interface Connection { platform: string; label: string; connected: boolean; account: string | null; configured: boolean; via_buffer?: boolean }
export interface Publish { id: number; clip_id?: number; platform: string; status: string; url: string | null; message: string; created: number; title?: string; score?: number }

export type Settings = Record<string, string> & { secrets_set: Record<string, boolean>; redirects: Record<string, string> };

export interface ClipEdit { category?: string; zooms?: number; sfx?: string[]; emph?: number; speakers?: number }
export interface QualityCheck { key: string; label: string; ok: boolean | null; detail: string }
export interface Quality { checks: QualityCheck[]; passed: number; of: number; pass: boolean; fails?: string[] }
export interface JudgeHook { t: number; sentence: string; why: string; early: boolean; payoff: string; delivers: boolean }
export interface Judge {
  quality?: Quality;
  version: string; weights: Record<string, number>; scores: { hook: number; engagement: number; viral: number; trend: number };
  total: number; explain: Record<string, string>; hook: JudgeHook | null; duration: number; layout: 'face' | 'screen' | 'split';
  caption_style: string; audience: string[]; weaknesses: string[]; recommendation: 'publish' | 'review' | 'reject'; note: string; finder_score?: number | null;
  profile?: { key: string; name: string; color?: string; icon?: string; looks_for: string[] }; campaign_fit?: CampaignFit;
  fits?: ProfileFit[]; best_fit?: string; picked?: string | null;
}
export interface ProfileFit { key: string; name: string; number: number; color: string; icon: string; score: number; recommendation: 'publish' | 'review' | 'reject' }
export interface CampaignFit { score: number; eligible: boolean; broke: boolean; items: { label: string; max: number; got: number; detail: string }[] }

export interface ProfileSignal { key: string; label: string; sub: string; penalty: boolean; examples: string[] }
export interface ClipProfile {
  key: string; number: number; name: string; summary: string; looks_for: string[]; icon: string; color: string; audience: string;
  signals: ProfileSignal[]; style: Record<string, number>; finder: Record<string, number>; judge: Record<string, number>;
  length: [number, number]; caption: string | null; late_payoff: boolean; calm: boolean; uses: 'campaign' | 'trends' | null; standard: boolean;
  creators: { id: number; name: string; platform: string }[]; campaigns: { id: number; name: string }[]; best_fit_clips?: number;
  notes?: ProfileNotes; has_notes?: boolean;
}
export interface ProfileNotes { instructions: string; avoid: string; priorities: Record<string, number>; updated?: number | null }
export interface LegacyProfile { id: number; name: string; instructions: string; avoid: string; priorities: Record<string, number>; used_by: number;
  suggested: string; creators: string[]; campaigns: string[] }
export interface ProfileTry { key: string; number: number; name: string; color: string; icon: string; score: number; finder: number;
  recommendation: 'publish' | 'review' | 'reject'; looks_for: string[]; reasons: string[]; flags: string[] }
export interface QCCheck { key: string; label: string; ok: boolean; detail: string; level: 'fail' | 'warn' }
export interface QC { ok: boolean | null; checks: QCCheck[]; version?: string; at?: number; fixable?: boolean; rerendered?: boolean; error?: string }

export interface BriefAnalysis { found: Record<string, unknown>; evidence: Record<string, string>; dos: string[]; donts: string[]; summary: string; note: string }
export interface Submission { id: number; campaign_id: number; clip_id: number | null; platform: string | null; post_url: string | null; status: string; posted_at: number | null; submit_by: number | null;
  submitted_at: number | null; views: number | null; earnings: number | null; paid_at: number | null; note: string | null; created: number; seconds_left: number | null; overdue: boolean;
  estimated_earnings: number | null; clip_title?: string | null; campaign?: string | null; submit_page?: string | null }
