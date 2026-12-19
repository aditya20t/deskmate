export interface Resource {
  title: string;
  url: string;
  by: string;
  minutes: number | null;
  note: string;
}

export interface PlanItem {
  key: string;
  code: string;
  title: string;
  detail: string;
  /** Links to problems your coding profiles show as solved. */
  solved: string[];
  modules: string[];
  watch: Resource[];
  read: Resource[];
  /** The chat this item was studied in, on Today. */
  chat?: string;
  /** How far it is, on Today, once Buddy has split it into pieces. */
  pieces?: Pieces | null;
}

/** An item split into pieces of 10 to 15 minutes. */
export interface Pieces {
  done: number;
  total: number;
  /** The next one to do, or "" when all are done. */
  next: string;
}

export interface Lane {
  id: string;
  name: string;
  readOnly: boolean;
  note: string;
  problem: string;
  done: number;
  total: number;
  group: { name: string; done: number; total: number } | null;
  next: PlanItem | null;
  /** Items counted done because their problems are solved, though the file isn't ticked yet. */
  solvedNote: string;
  /** Where the tutor saves the lessons it plans with the learner. */
  lessons: boolean;
}

export type MockType = "concept" | "coding" | "design" | "research";

/** How an interviewer gives feedback: "real" keeps it for the end, as in the real thing, and
 * "coach" gives a line on each answer. */
export type FeedbackStyle = "real" | "coach";

/** How one topic of a finished interview went, from the interviewer's notes. */
export interface TopicResult {
  topic: string;
  verdict: "strong" | "shaky" | "gap";
  note: string;
}

export interface MockMeta {
  type?: MockType;
  focus?: string;
  minutes?: number;
  style?: FeedbackStyle;
  state?: "ready" | "running" | "done";
  started?: string;
  finished?: string;
  score?: number;
  paper?: string;
  title?: string;
}

/** What the page knows about any chat. */
export interface ChatMeta extends MockMeta {
  /** Planning the day, started from Today. */
  checkIn?: boolean;
  /** Looking back at this cycle, started from Today. */
  lookBack?: string;
  /** A review: its topics, in the order Buddy asks about them, and how each went. */
  review?: { day: string; topics: ReviewTopic[] };
}

export interface TodayData {
  date: string;
  folder: string;
  phase: { name: string; daysLeft: number } | null;
  review: ReviewData;
  lanes: Lane[];
  mocks: ({ id: string; title: string } & MockMeta)[];
  checkIn: CheckIn;
  /** Recent study sessions left without a wrap-up, newest first. */
  unwrapped: { id: string; title: string; updated: string }[];
  lookBack: LookBack | null;
  /** What a few minutes are best spent on, or null when every item is done. */
  short: ShortSitting | null;
}

/** An item to get on with in a few minutes, one piece of it. */
export interface ShortSitting {
  lane: string;
  key: string;
  name: string;
  /** Its next piece, or "" until Buddy has split it. */
  piece: string;
  minutes: number;
}

/** A cycle ending or just ended, to look back at with the tutor. */
export interface LookBack {
  name: string;
  end: string;
  /** Negative once the cycle has ended. */
  daysLeft: number;
  /** The cycle that follows, if one is set. */
  next: string;
  /** The look-back chat, once it has been started. */
  chat: string;
}

/** One thing to do today. Lane and review items tick themselves; the learner ticks a task. */
export interface DayPlanItem {
  kind: "lane" | "reviews" | "task";
  text: string;
  minutes: number;
  done: boolean;
  /** The day it was first planned, when it was left undone then. */
  carried?: string;
  /** The chat it was started in from Today, while that chat exists. */
  chat?: string;
  /** For a lane item: today's plan is one piece of it, not all of it. */
  piece?: boolean;
  /** How far the lane item is, once it is split into pieces. */
  pieces?: Pieces | null;
}

/** A day's plan, made with the tutor. */
export interface DayPlan {
  date: string;
  chat: string;
  start: string;
  note: string;
  items: DayPlanItem[];
  done: number;
  total: number;
  minutes: number;
}

/** Where the learner stands as the day starts. */
export interface CheckIn {
  today: string;
  studiedToday: boolean;
  yesterday: { date: string; studied: boolean };
  lastStudied: string | null;
  /** Days in a row, up to today if studied, else up to yesterday. */
  streak: number;
  /** The last seven days, oldest first, ending today. */
  week: { date: string; studied: boolean }[];
  previous: (DayPlan & { studied: boolean }) | null;
  plan: DayPlan | null;
}

/** How a topic went in a review: what the learner knew, or why it wasn't asked. */
export type Outcome = "strong" | "shaky" | "gap" | "skipped" | "unstudied" | "dropped";

/** Something the learner studied, for Review to ask about. */
export interface ReviewTopic {
  key: string;
  name: string;
  /** What they studied it in, such as "C1-K2 in Concepts". */
  where: string;
  /** How well it is known, and what shows that, while it is still to do. */
  state?: SkillState;
  why?: string;
  /** How it went, once it is finished. */
  verdict?: Outcome;
  /** One sentence on what they showed. */
  note?: string;
  /** The day it comes back, if it does. */
  back?: string | null;
}

/** Today's review, and what comes after it. */
export interface ReviewData {
  /** Today's topics; once the review has started, with how each went. */
  topics: ReviewTopic[];
  /** How many of them are still to do, and about how many minutes that takes. */
  left: number;
  minutes: number;
  /** Topics that are due too, but wait for another day. */
  later: number;
  /** How many of those another review today would take. */
  more: number;
  /** The review under way, if one is. */
  chat: string;
  /** Topics checked today, oldest first. */
  done: ReviewTopic[];
  nextDue: string | null;
  /** What came up before the learner had studied it, so Review doesn't ask about it. */
  learn: { id: string; name: string; why: string }[];
}

export type TutorApp = "claude" | "codex";

/** The tutor apps on this computer, and the one the tutor runs on. */
export interface TutorApps {
  accounts: Account[];
  tutor: TutorApp;
}

export interface Account {
  id: TutorApp;
  name: string;
  state: "ready" | "signed_out" | "missing" | "unknown";
  command: string;
  url: string;
}

export interface Figure {
  paper: string;
  label: string;
  page: number;
  top: number;
  bottom: number;
  left: number;
  right: number;
  caption: string;
}

export interface Scorecard {
  score: number;
  summary: string;
  strengths: string[];
  fixes: string[];
  /** What a strong answer would have said at the weakest moment (older scorecards have none). */
  better_answer?: string;
}

export type ReplyPart =
  | {
      kind: "text" | "step";
      text: string;
      /** In an interview the learner listens to: what the interviewer says, to read aloud. */
      spoken?: string;
      /** The whole of ``spoken`` has arrived. */
      spokenDone?: boolean;
    }
  | {
      kind: "change";
      id: string;
      file: string;
      isNew: boolean;
      diff: { kind: "added" | "removed" | "same" | "gap"; text: string }[];
      state: "waiting" | "allowed" | "declined";
    }
  | ({ kind: "reviewed" } & ReviewTopic)
  | { kind: "pieces"; pieces: string[] }
  | MockPart
  | {
      kind: "paper";
      slug: string;
      title: string;
      authors: string[];
      published: string;
      pages: number;
    }
  | ({ kind: "figure" } & Figure)
  | ({ kind: "scorecard" } & Scorecard)
  | ({ kind: "dayplan" } & Pick<DayPlan, "date" | "start" | "note" | "total" | "minutes"> & {
        items: { text: string; minutes: number; carried: string | null }[];
      });

/** A mock interview set up in a chat, with where that interview is now. */
export type MockPart = { kind: "mock"; id: string; title: string } & Omit<MockMeta, "state"> & {
    state?: MockMeta["state"] | "deleted";
  };

export interface TutorReply {
  role: "tutor";
  state: "running" | "done" | "stopped" | "failed";
  parts: ReplyPart[];
  error: string;
}

export interface Delivery {
  seconds: number;
  wpm: number;
  fillers: number;
}

export type ChatMessage =
  | {
      role: "learner";
      text: string;
      at?: string;
      voice?: Delivery;
      /** The app wrote it, from a button, such as starting an interview. */
      prompted?: boolean;
    }
  | TutorReply;

export type ChatKind = "chat" | "mock" | "paper" | "review" | "imported";

export interface ChatSummary {
  id: string;
  title: string;
  updated: string;
  kind: ChatKind;
  meta: ChatMeta;
}

export interface Chat extends ChatSummary {
  readOnly: boolean;
  messages: ChatMessage[];
  /** For a mock interview, the chat that set it up, and whether it left the interviewer a brief. */
  source?: { id: string; title: string; briefed: boolean } | null;
  /** For an interview with a plan: how many topics it has, and how many are done. */
  progress?: { topics: number; done: number };
  /** For a finished interview: how each topic went. */
  results?: TopicResult[];
}

export interface Transcript extends Delivery {
  text: string;
  words: number;
}

/** A spoken answer so far, while it is spoken. */
export interface Hearing {
  /** What has been written down. */
  text: string;
  /** Whether any speech has been heard yet. */
  heard: boolean;
  /** Whether the learner is speaking right now. */
  speaking: boolean;
  /** Seconds of quiet since they last spoke. */
  quiet: number;
  /** What went wrong writing it down, if anything. */
  problem: string;
}

/** The interviewer's voice: it can't run here, isn't downloaded, is on its way, or is ready. */
export interface SpeechStatus {
  state: "unavailable" | "missing" | "downloading" | "ready";
  /** How much of the download is done, from 0 to 1. */
  progress: number;
  problem: string;
}

export interface Paper {
  slug: string;
  kind: string;
  title: string;
  authors: string[];
  published: string;
  venue: string;
  abstract: string;
  pageUrl: string;
  added: string;
  pages: number;
  figures: number;
  chat: string | null;
}

export interface FoundPaper {
  id: string;
  title: string;
  authors: string[];
  published: string;
  summary: string;
  pageUrl: string;
  pdfUrl: string;
  upvotes?: number;
}

export interface ActivityDay {
  date: string;
  reviews: number;
  tutor: number;
  mocks: number;
  notes: number;
  [log: string]: number | string;
}

/** How well a skill is known now: tested right lately, right but long ago, mixed, wrong, or
 * studied and never tested. */
export type SkillState = "solid" | "fading" | "shaky" | "gap" | "new";

/** A unit of the plan: as its weakest tested skill, "new" when done or studied but never tested,
 * and "none" when not started. */
export type UnitState = SkillState | "none";

/** One thing that showed how well a skill is known: how it went in a review or an interview, or
 * what Buddy saw in a chat. */
export interface SkillEvidence {
  at: string;
  source: "review" | "interview" | "chat";
  verdict: "strong" | "shaky" | "gap" | "studied";
  /** Where it happened, such as "Review" or "Concept interview". */
  what: string;
  note: string;
  link: string | null;
}

export interface Skill {
  id: string;
  name: string;
  state: SkillState;
  /** Whether Review asks about it, it is to learn first, or it is left out of both. */
  place: "review" | "learn" | "out";
  /** How many times it was tested: the evidence behind the state. */
  checks: number;
  /** The latest evidence behind the state, in a sentence. */
  why: string;
  /** The day of its newest evidence; null when there is none yet. */
  last: string | null;
  /** Newest first. */
  evidence: SkillEvidence[];
}

/** One item of a plan, or a skill outside every plan, with the skills it covers. */
export interface SkillUnit {
  /** Unique on the map. */
  key: string;
  /** The plan item's lane and key, to study it; null outside a plan. */
  lane: string | null;
  item: string | null;
  code: string;
  title: string;
  /** Done in the plan; null outside a plan. */
  done: boolean | null;
  state: UnitState;
  skills: string[];
}

/** A heading of a plan, or a subject outside every plan. */
export interface SkillGroup {
  name: string;
  units: SkillUnit[];
}

/** A lane of the plan, or the skills outside every plan (lane null). */
export interface SkillArea {
  name: string;
  lane: string | null;
  groups: SkillGroup[];
}

/** A skill whose state changed in the last seven days. */
export interface SkillChange {
  id: string;
  from: SkillState;
  to: SkillState;
}

export interface SkillMap {
  review: ReviewData;
  week: SkillChange[];
  areas: SkillArea[];
  skills: Skill[];
}

export type Strength = "new" | "week" | "month" | "longer" | "learn";

export interface ProgressData {
  today: string;
  days: ActivityDay[];
  logs: string[];
  reviews: {
    /** Topics by how long they are likely remembered. */
    strength: { key: Strength; count: number }[];
    /** Topics reviewed in the last 30 days, and how many of them the learner knew. */
    done30: number;
    right30: number;
  };
  mocks: { id: string; title: string; type: MockType; date: string; score: number | null }[];
}

export type Platform = "leetcode" | "codeforces" | "atcoder";

/** A username or a profile link for each site to change; "" takes one away. */
export type Handles = Partial<Record<Platform, string>>;

export interface CodingProfile {
  platform: Platform;
  handle: string;
  url: string;
  ok: boolean;
  stale: boolean;
  error: string;
  fetchedAt: string;
  solved: number | null;
  breakdown: Record<string, number>;
  rating: number | null;
  maxRating: number | null;
  rank: string | null;
  contests: number;
  ratingHistory: { date: string; rating: number; contest: string }[];
  daily: Record<string, number>;
  dailyKind: "submissions" | "accepted" | "contests";
  recent: { title: string; url: string; date: string }[];
}

class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    /** Where a browser can get a PDF that the site wouldn't give Deskmate. */
    readonly saveFrom = "",
    /** What was wrong with each field of a form, by the field's name. */
    readonly fields: Record<string, string> = {},
  ) {
    super(message);
  }
}

async function request<T>(path: string, body?: unknown, method = "POST"): Promise<T> {
  const raw = body instanceof Blob || body instanceof ArrayBuffer;
  let response: Response;
  try {
    response = await fetch(
      path,
      body === undefined
        ? undefined
        : {
            method,
            headers: {
              "Content-Type": raw ? "application/octet-stream" : "application/json",
              "X-Deskmate": "1",
            },
            body: raw ? body : JSON.stringify(body),
          },
    );
  } catch {
    throw new ApiError("Deskmate isn't running. Start it again in your terminal, then retry.", 0);
  }
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const { detail, saveFrom, fields } = (data ?? {}) as {
      detail?: unknown;
      saveFrom?: unknown;
      fields?: unknown;
    };
    throw new ApiError(
      typeof detail === "string" ? detail : "Something went wrong. Try again.",
      response.status,
      typeof saveFrom === "string" ? saveFrom : "",
      fieldProblems(fields),
    );
  }
  return data as T;
}

const query = (values: Record<string, string>) => new URLSearchParams(values).toString();

export const api = {
  version: () => request<{ running: string; installed: string }>("/api/version"),
  today: () => request<TodayData>("/api/today"),
  /** Ask the coding sites Today links problems on again, if the last look is half a minute old. */
  checkSolved: () => request<{ checked: string[] }>("/api/today/check", {}),
  tickTask: (index: number, done: boolean) =>
    request<DayPlan>(`/api/today/plan/${String(index)}`, { done }),
  /** The chat one of today's items was started in, or a new one for it. */
  startItem: (index: number) =>
    request<{ chat: string }>(`/api/today/plan/${String(index)}/start`, {}),
  review: () => request<ReviewData>("/api/review"),
  /** The chat that reviews these topics, or with none given, what is due today. */
  startReview: (topics: string[] = []) => request<{ chat: string }>("/api/review", { topics }),
  accounts: () => request<TutorApps>("/api/accounts"),
  /** Run the tutor on this app from the next message on. */
  chooseTutor: (app: TutorApp) => request<{ tutor: TutorApp }>("/api/tutor-app", { app }),
  setDone: (lane: string, key: string, done: boolean) =>
    request<Lane>(`/api/lanes/${encodeURIComponent(lane)}/items/${key}`, { done }),
  /** The chat a lane's item was studied in, or a new one for it. With ``minutes``, Buddy goes
   * straight to its next piece there and keeps to that time. */
  studyItem: (lane: string, key: string, minutes = 0) =>
    request<{ chat: string }>(`/api/lanes/${encodeURIComponent(lane)}/items/${key}/study`, {
      minutes,
    }),
  chats: () => request<ChatSummary[]>("/api/chats"),
  chat: (chat: string) => request<Chat>(`/api/chats/${chat}`),
  /** Start a chat; it can carry on from an imported chat. */
  startChat: (
    text: string,
    from: {
      continues?: string;
      check_in?: boolean;
      look_back?: boolean;
      /** The app wrote the text, from a button, so it doesn't count as study on its own. */
      prompted?: boolean;
      /** A short name for the chat, instead of the text. */
      title?: string;
    } = {},
  ) => request<Chat>("/api/chats", { text, ...from }),
  /** ``listening``: in an interview, the reply is read aloud, so it comes with what to say. */
  send: (chat: string, text: string, voice?: Delivery, prompted = false, listening = false) =>
    request<Chat>(`/api/chats/${chat}/messages`, { text, voice, prompted, listening }),
  /** The tutor saves the session: what was learned, a journal entry and the next step. */
  wrapUp: (chat: string) => request<Chat>(`/api/chats/${chat}/wrap-up`, {}),
  /** Leave a session off Today's list of ones to wrap up. */
  skipWrapUp: (chat: string) => request(`/api/chats/${chat}/wrap-up/skip`, {}),
  answerChange: (chat: string, change: string, allow: boolean) =>
    request(`/api/chats/${chat}/changes/${change}`, { allow }),
  stop: (chat: string) => request(`/api/chats/${chat}/stop`, {}),
  deleteChat: (chat: string) => request(`/api/chats/${chat}`, {}, "DELETE"),
  createMock: (type: MockType, focus: string, minutes: number) =>
    request<Chat>("/api/mocks", { type, focus, minutes }),
  startMock: (chat: string, style: FeedbackStyle, listening = false) =>
    request<Chat>(`/api/mocks/${chat}/start`, { style, listening }),
  /** Go over a finished interview with the tutor: the chat to open for it. */
  reviewMock: (chat: string) => request<{ chat: string }>(`/api/mocks/${chat}/review`, {}),
  endMock: (chat: string, listening = false) =>
    request<Chat>(`/api/mocks/${chat}/end`, { listening }),
  voiceStatus: () => request<{ downloaded: boolean }>("/api/voice"),
  /** Begin a spoken answer to ``hint``, the question, written down while it is spoken. */
  startAnswer: (hint: string) =>
    request<{ id: string }>(`/api/voice/live?${query({ hint: hint.slice(0, 300) })}`, {}),
  /** The next piece of the answer, 16 kHz mono 16-bit samples, and what it says so far. */
  addAudio: (id: string, pcm: ArrayBuffer) => request<Hearing>(`/api/voice/live/${id}`, pcm),
  finishAnswer: (id: string) => request<Transcript>(`/api/voice/live/${id}/finish`, {}),
  dropAnswer: (id: string) =>
    request<{ ok: boolean }>(`/api/voice/live/${id}`, {}, "DELETE").catch(() => undefined),
  speechStatus: () => request<SpeechStatus>("/api/speech"),
  downloadSpeech: () => request<SpeechStatus>("/api/speech/download", {}),
  /** The interviewer's words, spoken: WAV audio. */
  speak: async (text: string): Promise<ArrayBuffer> => {
    const response = await fetch("/api/speech", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Deskmate": "1" },
      body: JSON.stringify({ text }),
    });
    if (!response.ok) throw new ApiError("The question couldn't be read aloud.", response.status);
    return response.arrayBuffer();
  },
  papers: () => request<Paper[]>("/api/papers"),
  addPaper: (source: string) => request<Paper>("/api/papers", { source }),
  /** Upload a PDF; source is the link it was saved from, so the paper keeps that link. */
  uploadPaper: (file: File, source = "") =>
    request<Paper>(`/api/papers/upload?${query({ filename: file.name, source })}`, file),
  searchPapers: (q: string) => request<FoundPaper[]>(`/api/papers/search?${query({ q })}`),
  suggestedPapers: () => request<FoundPaper[]>("/api/papers/suggested"),
  trendingPapers: () => request<FoundPaper[]>("/api/papers/trending"),
  readPaper: (slug: string) => request<{ id: string }>(`/api/papers/${slug}/read`, {}),
  progress: () => request<ProgressData>("/api/progress"),
  skills: () => request<SkillMap>("/api/skills"),
  /** A chat with Buddy that asks fresh questions on these skills and plan items (by their key on
   * the map), and notes how each goes. */
  /** The chat that teaches a skill the learner hasn't studied yet. */
  learnSkill: (id: string) =>
    request<{ chat: string }>(`/api/skills/${encodeURIComponent(id)}/learn`, {}),
  coding: (refresh = false) =>
    request<{ profiles: CodingProfile[] }>(`/api/progress/coding${refresh ? "?refresh=true" : ""}`),
  saveCoding: (handles: Handles) =>
    request<{ profiles: CodingProfile[] }>("/api/progress/coding", handles, "PUT"),
};

function fieldProblems(fields: unknown): Record<string, string> {
  if (typeof fields !== "object" || fields === null) return {};
  return Object.fromEntries(
    Object.entries(fields).filter(
      (entry): entry is [string, string] => typeof entry[1] === "string",
    ),
  );
}

export function figureUrl(figure: Figure): string {
  const { page, top, bottom, left, right } = figure;
  const values = { page, top, bottom, left, right };
  const params = Object.entries(values).map(([key, value]) => [key, String(value)]);
  return `/api/papers/${figure.paper}/crop?${new URLSearchParams(params).toString()}`;
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function errorStatus(error: unknown): number {
  return error instanceof ApiError ? error.status : 0;
}

export function errorSaveFrom(error: unknown): string {
  return error instanceof ApiError ? error.saveFrom : "";
}

export function errorFields(error: unknown): Record<string, string> {
  return error instanceof ApiError ? error.fields : {};
}
