import { api, type Hearing, type Transcript } from "./api";

const RATE = 16_000;
/** How often a spoken answer's audio goes to the app, in milliseconds. */
const SEND_EVERY = 250;
/** Seconds of audio kept from before an answer starts, so cutting in keeps its first words. */
const PREROLL = 0.6;

export class MicrophoneError extends Error {}

/** Copies the microphone's samples out of the audio thread. */
const TAP = `
class Tap extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel) this.port.postMessage(channel.slice(0));
    return true;
  }
}
registerProcessor("deskmate-tap", Tap);
`;

/** The microphone, open for as long as it's needed: for one answer, or a whole interview. */
export class Microphone {
  private readonly samples = new Float32Array(512);
  private preroll: Float32Array[] = [];
  private answer: SpokenAnswer | null = null;
  private carry = 0; // where the next 16 kHz sample falls among the incoming ones

  private constructor(
    private readonly stream: MediaStream,
    private readonly context: AudioContext,
    private readonly analyser: AnalyserNode,
  ) {}

  static async open(): Promise<Microphone> {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new MicrophoneError("This browser can't record. Try Chrome, Edge or Safari.");
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch {
      throw new MicrophoneError(
        "The microphone is blocked. Allow it for this page in the browser's site settings.",
      );
    }
    const context = new AudioContext();
    try {
      const url = URL.createObjectURL(new Blob([TAP], { type: "text/javascript" }));
      await context.audioWorklet.addModule(url);
      URL.revokeObjectURL(url);
    } catch {
      stream.getTracks().forEach((track) => {
        track.stop();
      });
      void context.close();
      throw new MicrophoneError("This browser can't record. Try Chrome, Edge or Safari.");
    }
    const source = context.createMediaStreamSource(stream);
    const analyser = context.createAnalyser();
    analyser.fftSize = 512;
    source.connect(analyser);
    const tap = new AudioWorkletNode(context, "deskmate-tap", { numberOfOutputs: 0 });
    source.connect(tap);
    const microphone = new Microphone(stream, context, analyser);
    tap.port.onmessage = (event: MessageEvent<Float32Array>) => {
      microphone.take(event.data);
    };
    return microphone;
  }

  /** Loudness from 0 to 1, for a meter and for telling when someone speaks. */
  level(): number {
    this.analyser.getFloatTimeDomainData(this.samples);
    let sum = 0;
    for (const sample of this.samples) sum += sample * sample;
    return Math.min(1, Math.sqrt(sum / this.samples.length) * 4);
  }

  /** Start an answer: from now, with the moment before it, its audio is written down as it is
   * spoken, and ``hear`` gets each update. */
  listen(hint: string, hear: (hearing: Hearing) => void): SpokenAnswer {
    this.answer?.cancel();
    const answer = new SpokenAnswer(hint, hear, this.preroll, () => {
      if (this.answer === answer) this.answer = null;
    });
    this.answer = answer;
    return answer;
  }

  close(): void {
    this.answer?.cancel();
    this.stream.getTracks().forEach((track) => {
      track.stop();
    });
    void this.context.close();
  }

  /** Bring a block of samples down to 16 kHz, averaging the ones each new sample stands for. */
  private take(block: Float32Array): void {
    const step = this.context.sampleRate / RATE;
    const out: number[] = [];
    let position = this.carry;
    while (position + step <= block.length) {
      const first = Math.floor(position);
      const last = Math.floor(position + step);
      let sum = 0;
      for (let index = first; index < last; index++) sum += block[index] ?? 0;
      out.push(sum / Math.max(1, last - first));
      position += step;
    }
    this.carry = position - block.length;
    const samples = Float32Array.from(out);
    this.preroll.push(samples);
    let kept = this.preroll.reduce((total, piece) => total + piece.length, 0);
    while (kept - (this.preroll[0]?.length ?? 0) >= PREROLL * RATE) {
      kept -= this.preroll.shift()?.length ?? 0;
    }
    this.answer?.add(samples);
  }
}

/** One answer being spoken: its audio goes to the app every quarter second, and comes back
 * written down. */
export class SpokenAnswer {
  private pieces: Float32Array[];
  private readonly id: Promise<string>;
  private sending: Promise<void> = Promise.resolve();
  private readonly timer: number;
  private ended = false;
  private failure: unknown = null;

  constructor(
    hint: string,
    private readonly hear: (hearing: Hearing) => void,
    preroll: Float32Array[],
    private readonly done: () => void,
  ) {
    this.pieces = [...preroll];
    this.id = api.startAnswer(hint).then((started) => started.id);
    this.id.catch((problem: unknown) => {
      this.failure = problem;
    });
    this.timer = window.setInterval(() => {
      this.send();
    }, SEND_EVERY);
  }

  add(samples: Float32Array): void {
    if (!this.ended) this.pieces.push(samples);
  }

  /** Stop listening, and return the whole answer written down. */
  async finish(): Promise<Transcript> {
    this.stop();
    this.send();
    await this.sending;
    if (this.failure) throw this.failure;
    return api.finishAnswer(await this.id);
  }

  cancel(): void {
    this.stop();
    // After any piece still on its way, so that one doesn't arrive at an answer already gone.
    void this.sending
      .then(() => this.id)
      .then(
        (id) => api.dropAnswer(id),
        () => undefined,
      );
  }

  private stop(): void {
    this.ended = true;
    window.clearInterval(this.timer);
    this.done();
  }

  /** Send what has been recorded since the last time, one piece at a time, in order. */
  private send(): void {
    if (this.pieces.length === 0 || this.failure) return;
    const pcm = toPcm(this.pieces);
    this.pieces = [];
    this.sending = this.sending.then(async () => {
      if (this.failure) return;
      try {
        const hearing = await api.addAudio(await this.id, pcm);
        if (!this.ended || hearing.text) this.hear(hearing);
      } catch (problem) {
        this.failure = problem;
      }
    });
  }
}

/** 16-bit little-endian samples, as the app takes them. */
function toPcm(pieces: Float32Array[]): ArrayBuffer {
  const length = pieces.reduce((total, piece) => total + piece.length, 0);
  const view = new DataView(new ArrayBuffer(length * 2));
  let offset = 0;
  for (const piece of pieces) {
    for (const sample of piece) {
      const clamped = Math.max(-1, Math.min(1, sample));
      view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
      offset += 2;
    }
  }
  return view.buffer;
}
