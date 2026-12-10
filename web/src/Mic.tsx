import { useEffect, useRef, useState } from "react";
import { api, errorText, type Transcript } from "./api";
import { record, type Recording } from "./recorder";

interface MicProps {
  /** Words that help the speech model, such as the question being answered. */
  hint: string;
  onText: (transcript: Transcript) => void;
  onError: (message: string) => void;
  disabled?: boolean;
  /** Show "Speak" next to the icon. */
  label?: boolean;
}

/** Record a spoken answer and turn it into text on this computer. */
export function Mic({ hint, onText, onError, disabled = false, label = false }: MicProps) {
  const [state, setState] = useState<"idle" | "recording" | "working">("idle");
  const [seconds, setSeconds] = useState(0);
  const [firstUse, setFirstUse] = useState(false);
  const recording = useRef<Recording | null>(null);
  const meter = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    // Also loads the model in the background, so the first answer is quick.
    api.voiceStatus().then(
      (status) => {
        setFirstUse(!status.downloaded);
      },
      () => undefined,
    );
    return () => recording.current?.cancel();
  }, []);

  useEffect(() => {
    if (state !== "recording") return;
    const started = Date.now();
    let frame = 0;
    const tick = () => {
      setSeconds(Math.floor((Date.now() - started) / 1000));
      const level = recording.current?.level() ?? 0;
      meter.current?.style.setProperty("--level", String(level));
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
    };
  }, [state]);

  const start = async () => {
    try {
      recording.current = await record();
      setSeconds(0);
      setState("recording");
    } catch (problem) {
      onError(errorText(problem));
    }
  };

  const finish = async () => {
    const current = recording.current;
    recording.current = null;
    if (!current) return;
    setState("working");
    try {
      onText(await api.transcribe(await current.finish(), hint));
      setFirstUse(false);
    } catch (problem) {
      onError(errorText(problem));
    } finally {
      setState("idle");
    }
  };

  if (state === "recording") {
    return (
      <button type="button" className="mic recording" onClick={() => void finish()}>
        <span className="mic-level" ref={meter} aria-hidden="true" />
        Done <span className="mic-time">{clock(seconds)}</span>
      </button>
    );
  }
  if (state === "working") {
    return (
      <button type="button" className="mic" disabled>
        {firstUse ? "Getting speech ready (first time only)" : "Writing it down"}
      </button>
    );
  }
  return (
    <button
      type="button"
      className="mic"
      disabled={disabled}
      aria-label="Speak your answer"
      title="Speak your answer. It's turned into text on this computer."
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
