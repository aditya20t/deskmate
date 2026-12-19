import {
  useDeferredValue,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type RefObject,
} from "react";
import type { Delivery, Hearing } from "./api";
import { Typed } from "./Markdown";
import { hasMarkup } from "./markup";
import { type HandsFree, Mic, type MicHandle } from "./Mic";

/** Seconds of quiet before a hands-free answer starts counting down to being sent. */
const QUIET_BEFORE_SENDING = 1.5;
/** Seconds the countdown runs; speaking again keeps the answer going. */
const COUNTDOWN = 2;

interface ComposerProps {
  error: string;
  running: boolean;
  disabled: boolean;
  send: (text: string, voice?: Delivery) => Promise<void>;
  stop?: () => Promise<void>;
  placeholder?: string;
  /** The message box's name, for screen readers. */
  label?: string;
  /** Show "Speak" beside the mic, where speaking is the usual way to answer. */
  speakLabel?: boolean;
  /** Words that help speech recognition, such as the last question asked. */
  hint?: string;
  /** Buttons for the chat as a whole, kept in reach above the message box. */
  actions?: React.ReactNode;
  /** Answer without touching anything: listen on the learner's turn, send after a pause. */
  handsFree?: HandsFree | null;
}

export function Composer(props: ComposerProps) {
  const { error, running, disabled, send, stop, placeholder = "Ask, discuss or plan" } = props;
  const [text, setText] = useState("");
  const [voice, setVoice] = useState<Delivery | undefined>();
  const [micError, setMicError] = useState("");
  const [hearing, setHearing] = useState<Hearing | null>(null); // the answer as it is spoken
  const [sendWhenFree, setSendWhenFree] = useState(false); // spoken hands-free over a reply
  const [waiting, setWaiting] = useState(false); // asked hands-free not to send this one yet
  const [countdown, setCountdown] = useState<number | null>(null);
  const composer = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const mic = useRef<MicHandle>(null);
  const live = hearing === null ? null : hearing.text;
  useEndInView(composer);

  useEffect(() => {
    // Phones open the keyboard on focus, which would cover the conversation.
    if (window.matchMedia("(hover: hover)").matches) box.current?.focus({ preventScroll: true });
  }, []);

  const shownText = live === null ? text : joined(text, live);
  useLayoutEffect(() => {
    if (!box.current) return;
    box.current.style.height = "auto";
    box.current.style.height = `${box.current.scrollHeight + 2}px`;
  }, [shownText]);

  // While speaking, the answer is sent with Done, or by itself when answering hands-free.
  const ready = text.trim() !== "" && !running && !disabled && live === null;
  const submit = () => {
    if (!ready) return;
    void send(text.trim(), voice);
    setText("");
    setVoice(undefined);
  };

  useEffect(() => {
    if (sendWhenFree && !running && !disabled) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- sending is the effect
      setSendWhenFree(false);
      submit();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- submit reads the latest text
  }, [sendWhenFree, running, disabled]);

  // Hands-free: after a pause, count down, then send; speaking again keeps the answer going.
  const paused =
    !!props.handsFree &&
    !waiting &&
    !!hearing?.heard &&
    !hearing.speaking &&
    hearing.quiet >= QUIET_BEFORE_SENDING;
  useEffect(() => {
    if (!paused) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- the countdown follows the pause
      setCountdown(null);
      return;
    }
    const began = Date.now();
    setCountdown(COUNTDOWN);
    const timer = window.setInterval(() => {
      const left = COUNTDOWN - (Date.now() - began) / 1000;
      if (left > 0) {
        setCountdown(Math.ceil(left));
        return;
      }
      window.clearInterval(timer);
      setCountdown(null);
      mic.current?.finish(true);
    }, 100);
    return () => {
      window.clearInterval(timer);
    };
  }, [paused]);

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  };

  const shown = micError || error;
  return (
    <div className="composer" ref={composer}>
      {props.actions && <div className="chat-actions">{props.actions}</div>}
      {shown && (
        <p className="inline-problem" role="alert">
          {shown}
        </p>
      )}
      {countdown !== null && (
        <p className="delivery sending" role="status">
          Sending in {countdown}. Keep talking to go on, or{" "}
          <button
            type="button"
            className="link"
            onClick={() => {
              setWaiting(true);
            }}
          >
            wait
          </button>{" "}
          and press Done when you finish.
        </p>
      )}
      {voice && (
        <p className="delivery">
          Spoken: {delivery(voice)}. Edit the text if a word came out wrong.
        </p>
      )}
      {live === null && <Preview text={text} />}
      <div className="composer-row">
        <textarea
          ref={box}
          rows={1}
          value={shownText}
          readOnly={live !== null}
          aria-label={props.label ?? "Message"}
          placeholder={live === null ? placeholder : "Listening"}
          onChange={(event) => {
            setText(event.target.value);
          }}
          onKeyDown={onKeyDown}
        />
        <Mic
          hint={props.hint ?? ""}
          label={props.speakLabel}
          disabled={(running && !props.handsFree?.turn) || disabled}
          handsFree={props.handsFree}
          ref={mic}
          onHearing={(update) => {
            setMicError("");
            if (update === null || hearing === null) setWaiting(false); // a new answer
            setHearing(update);
          }}
          onText={(transcript, auto) => {
            setMicError("");
            const spoken = {
              seconds: transcript.seconds,
              wpm: transcript.wpm,
              fillers: transcript.fillers,
            };
            if (auto && !running) {
              void send(joined(text, transcript.text), spoken);
              setText("");
              setVoice(undefined);
              return;
            }
            if (auto) setSendWhenFree(true); // the interviewer was cut off mid-reply
            setText((before) => joined(before, transcript.text));
            setVoice(spoken);
            box.current?.focus();
          }}
          onError={setMicError}
        />
        {running && stop ? (
          <button type="button" onClick={() => void stop()}>
            Stop
          </button>
        ) : (
          <button type="button" className="primary" disabled={!ready} onClick={submit}>
            Send
          </button>
        )}
      </div>
    </div>
  );
}

/** How a message will look, while it has math, code or other formatting in it. */
export function Preview({ text }: { text: string }) {
  const shown = useDeferredValue(text); // typing never waits for it
  const preview = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    // What is being typed is mostly at the end.
    if (preview.current) preview.current.scrollTop = preview.current.scrollHeight;
  }, [shown]);
  if (!hasMarkup(shown)) return null;
  return (
    <div className="preview" role="group" aria-label="Preview" ref={preview}>
      <Typed text={shown} unfinished="show" />
    </div>
  );
}

/** Keeps the end of the chat in sight as the message box or its preview grows over it. */
function useEndInView(composer: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const element = composer.current;
    if (!element) return;
    let height = element.offsetHeight;
    const observer = new ResizeObserver(() => {
      const grown = element.offsetHeight - height;
      height = element.offsetHeight;
      const end = document.documentElement.scrollHeight;
      const below = end - window.innerHeight - window.scrollY;
      if (grown > 0 && below > 0 && below <= grown + 1) window.scrollTo(0, end);
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
    };
  }, [composer]);
}

function joined(before: string, after: string): string {
  return [before.trim(), after.trim()].filter(Boolean).join(" ");
}

export function delivery(voice: Delivery): string {
  const seconds = Math.round(voice.seconds);
  const length = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  const fillers = voice.fillers === 1 ? "1 filler word" : `${voice.fillers} filler words`;
  return `${length}, ${voice.wpm} words a minute, ${fillers}`;
}
