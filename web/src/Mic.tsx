import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";
import { api, errorText, type Hearing, type Transcript } from "./api";
import { Microphone, type SpokenAnswer } from "./microphone";

/** An interview's open microphone, for answering without touching anything. */
export interface HandsFree {
  microphone: Microphone;
  /** Whether it's the learner's turn: the mic listens by itself then. */
  turn: boolean;
}

/** What the message box can ask of the mic. */
export interface MicHandle {
  /** End the answer; ``auto`` when hands-free sends it after a pause. */
  finish: (auto: boolean) => void;
}

const NOTHING_YET: Hearing = { text: "", heard: false, speaking: false, quiet: 0, problem: "" };

interface MicProps {
  ref?: Ref<MicHandle>;
  /** Words that help the speech model, such as the question being answered. */
  hint: string;
  /** The answer so far, while it is spoken; null once listening stops. */
  onHearing: (hearing: Hearing | null) => void;
  /** The whole answer once it's done; ``auto`` when hands-free sent it after a pause. */
  onText: (transcript: Transcript, auto: boolean) => void;
  onError: (message: string) => void;
  disabled?: boolean;
  /** Show "Speak" next to the icon. */
  label?: boolean;
  handsFree?: HandsFree | null;
}

/** Speak an answer and see it written down on this computer as you go. */
export function Mic({ ref, ...props }: MicProps) {
  const { hint, onHearing, onText, onError, disabled = false, label = false, handsFree } = props;
  const [state, setState] = useState<"idle" | "listening" | "writing">("idle");
  const [heard, setHeard] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [firstUse, setFirstUse] = useState(false);
  const answer = useRef<SpokenAnswer | null>(null);
  const own = useRef<Microphone | null>(null);
  const meter = useRef<HTMLSpanElement>(null);
  const microphone = () => handsFree?.microphone ?? own.current;

  useEffect(() => {
    // Also loads the model in the background, so the first answer is quick.
    api.voiceStatus().then(
      (status) => {
        setFirstUse(!status.downloaded);
      },
      () => undefined,
    );
    return () => {
      answer.current?.cancel();
      own.current?.close();
    };
  }, []);

  useEffect(() => {
    if (state !== "listening") return;
    const started = Date.now();
    let frame = 0;
    const tick = () => {
      setSeconds(Math.floor((Date.now() - started) / 1000));
      meter.current?.style.setProperty("--level", String(microphone()?.level() ?? 0));
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the microphone is fixed while listening
  }, [state]);

  const start = async () => {
    try {
      if (!handsFree) own.current ??= await Microphone.open();
      const mic = microphone();
      if (!mic) return;
      setSeconds(0);
      setHeard(false);
      onHearing(NOTHING_YET);
      answer.current = mic.listen(hint, (update) => {
        setHeard(update.heard);
        if (update.problem) onError(update.problem);
        else onHearing(update);
      });
      setState("listening");
    } catch (problem) {
      onError(errorText(problem));
    }
  };

  const finish = async (auto: boolean) => {
    const current = answer.current;
    answer.current = null;
    if (!current) return;
    setState("writing");
    try {
      const transcript = await current.finish();
      onHearing(null);
      onText(transcript, auto);
      setFirstUse(false);
    } catch (problem) {
      onHearing(null);
      onError(errorText(problem));
    } finally {
      setState("idle");
      if (!handsFree) {
        own.current?.close();
        own.current = null;
      }
    }
  };

  useImperativeHandle(ref, () => ({ finish: (auto) => void finish(auto) }));

  // Hands-free: listen whenever it's the learner's turn. When the interviewer speaks again, as
  // when the question is repeated, step back unless the answer has begun, so its voice isn't
  // taken for the learner's.
  const turn = handsFree?.turn ?? false;
  useEffect(() => {
    if (turn && state === "idle" && !disabled) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- starting is the effect
      void start();
    } else if (handsFree && !turn && state === "listening" && !heard) {
      answer.current?.cancel();
      answer.current = null;
      setState("idle");
      onHearing(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- start reads the latest props
  }, [turn, state, disabled]);

  if (state === "listening") {
    return (
      <button type="button" className="mic recording" onClick={() => void finish(false)}>
        <span className="mic-level" ref={meter} aria-hidden="true" />
        {firstUse && !heard ? "Getting speech ready" : "Done"}{" "}
        <span className="mic-time">{clock(seconds)}</span>
      </button>
    );
  }
  if (state === "writing") {
    return (
      <button type="button" className="mic" disabled>
        Writing it down
      </button>
    );
  }
  return (
    <button
      type="button"
      className="mic"
      disabled={disabled}
      aria-label="Speak your answer"
      title="Speak your answer. It's written down on this computer as you speak."
      onClick={() => void start()}
    >
      <MicIcon />
      {label && "Speak"}
    </button>
  );
}

function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function MicIcon() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
      <rect
        x="9"
        y="3"
        width="6"
        height="11"
        rx="3"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
      />
      <path
        d="M5 11a7 7 0 0 0 14 0M12 18v3"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
      />
    </svg>
  );
}
