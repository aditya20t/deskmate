import { api } from "./api";

/** Reads the interviewer's words aloud, a piece at a time and in order, with the voice that runs
 * on this computer, or else the browser's own. */
export class Speaker {
  private context: AudioContext | null = null;
  private playing: AudioBufferSourceNode | null = null;
  private queue: Promise<void> = Promise.resolve();
  private round = 0; // stop() starts a new round, and what the old one queued is dropped
  private pending = 0;

  constructor(
    /** Called when it starts or stops speaking. */
    private readonly onSpeaking: (speaking: boolean) => void,
    /** Whether the app's own voice is ready; until it is, the browser's voice reads. */
    private readonly ownVoice: () => boolean,
  ) {}

  get speaking(): boolean {
    return this.pending > 0;
  }

  /** Read ``markdown`` aloud after whatever is already queued. */
  say(markdown: string): void {
    const round = this.round;
    this.begin();
    if (!this.ownVoice()) {
      this.queue = this.queue.then(() => (round === this.round ? browserSay(markdown) : undefined));
    } else {
      const audio = api.speak(markdown); // fetched now, while what comes before plays
      this.queue = this.queue.then(async () => {
        if (round !== this.round) return;
        const context = await this.audio();
        const buffer = await context.decodeAudioData(await audio);
        if (round === this.round) await this.play(context, buffer);
      });
    }
    this.queue = this.queue
      .catch(() => undefined) // a piece that can't be read is skipped, not the rest
      .finally(() => {
        if (round === this.round) this.end();
      });
  }

  /** Stop at once and forget everything queued. */
  stop(): void {
    this.round += 1;
    this.queue = Promise.resolve();
    this.playing?.stop();
    this.playing = null;
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    if (this.pending > 0) {
      this.pending = 0;
      this.onSpeaking(false);
    }
  }

  close(): void {
    this.stop();
    void this.context?.close();
    this.context = null;
  }

  private begin(): void {
    this.pending += 1;
    if (this.pending === 1) this.onSpeaking(true);
  }

  private end(): void {
    this.pending = Math.max(0, this.pending - 1);
    if (this.pending === 0) this.onSpeaking(false);
  }

  private async audio(): Promise<AudioContext> {
    this.context ??= new AudioContext();
    // Browsers hold sound until the page has been used; the learner pressed Start to get here.
    if (this.context.state === "suspended") await this.context.resume();
    return this.context;
  }

  private play(context: AudioContext, buffer: AudioBuffer): Promise<void> {
    return new Promise((resolve) => {
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(context.destination);
      source.onended = () => {
        if (this.playing === source) this.playing = null;
        resolve();
      };
      this.playing = source;
      source.start();
    });
  }
}

function browserSay(markdown: string): Promise<void> {
  if (!("speechSynthesis" in window)) return Promise.resolve();
  return new Promise((resolve) => {
    const utterance = new SpeechSynthesisUtterance(plain(markdown));
    utterance.onend = () => {
      resolve();
    };
    utterance.onerror = () => {
      resolve();
    };
    speechSynthesis.speak(utterance);
  });
}

/** Text for the browser's voice, which reads symbols out one by one. */
function plain(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?```/g, " The code is on your screen. ")
    .replace(/\$\$[\s\S]*?\$\$/g, " the formula on your screen ")
    .replace(/[*_`#>$]/g, "");
}

/** A full stop that ends a short form, not a sentence: "e.g.", "i.e.", "vs.", "etc." */
const ABBREVIATION = /(?:\b(?:e\.g|i\.e|vs|etc|cf))\.$/i;

/** The parts of a reply ready to be read aloud: whole sentences from ``from`` on, never inside
 * math or code, and all the rest once the reply is ``finished``. ``upTo`` is where the next
 * call starts. */
export function sentences(
  text: string,
  from: number,
  finished: boolean,
): { parts: string[]; upTo: number } {
  const parts: string[] = [];
  let start = from;
  let math = false;
  let code = false;
  for (let index = 0; index < text.length; index++) {
    if (text.startsWith("```", index) && (index === 0 || text[index - 1] === "\n")) {
      code = !code;
      index += 2;
      continue;
    }
    const char = text[index];
    if (code) continue;
    if (char === "$" && text[index - 1] !== "\\") {
      math = !math;
      if (text[index + 1] === "$") index += 1; // $$ opens or closes display math
      continue;
    }
    if (index < from) continue;
    const next = text[index + 1];
    const end =
      !math &&
      ((".?!".includes(char ?? "") &&
        (next === " " || next === "\n") &&
        !ABBREVIATION.test(text.slice(Math.max(0, index - 4), index + 1))) ||
        (char === "\n" && next === "\n"));
    if (end) {
      const part = text.slice(start, index + 1).trim();
      if (part) parts.push(part);
      start = index + 1;
    }
  }
  if (finished) {
    const rest = text.slice(start).trim();
    if (rest) parts.push(rest);
    start = text.length;
  }
  return { parts, upTo: start };
}
