import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import type { Delivery } from "./api";
import { Mic } from "./Mic";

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
}

export function Composer(props: ComposerProps) {
  const { error, running, disabled, send, stop, placeholder = "Ask, discuss or plan" } = props;
  const [text, setText] = useState("");
  const [voice, setVoice] = useState<Delivery | undefined>();
  const [micError, setMicError] = useState("");
  const box = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    // Phones open the keyboard on focus, which would cover the conversation.
    if (window.matchMedia("(hover: hover)").matches) box.current?.focus({ preventScroll: true });
  }, []);

  useLayoutEffect(() => {
    if (!box.current) return;
    box.current.style.height = "auto";
    box.current.style.height = `${box.current.scrollHeight + 2}px`;
  }, [text]);

  const ready = text.trim() !== "" && !running && !disabled;
  const submit = () => {
    if (!ready) return;
    void send(text.trim(), voice);
    setText("");
    setVoice(undefined);
  };

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  };

  const shown = micError || error;
  return (
    <div className="composer">
      {props.actions && <div className="chat-actions">{props.actions}</div>}
      {shown && (
        <p className="inline-problem" role="alert">
          {shown}
        </p>
      )}
      {voice && (
        <p className="delivery">
          Spoken: {delivery(voice)}. Edit the text if a word came out wrong.
        </p>
      )}
      <div className="composer-row">
        <textarea
          ref={box}
          rows={1}
          value={text}
          aria-label={props.label ?? "Message"}
          placeholder={placeholder}
          onChange={(event) => {
            setText(event.target.value);
          }}
          onKeyDown={onKeyDown}
        />
        <Mic
          hint={props.hint ?? ""}
          label={props.speakLabel}
          disabled={running || disabled}
          onText={(transcript) => {
            setMicError("");
            setText((before) =>
              before.trim() ? `${before.trim()} ${transcript.text}` : transcript.text,
            );
            setVoice({
              seconds: transcript.seconds,
              wpm: transcript.wpm,
              fillers: transcript.fillers,
            });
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

export function delivery(voice: Delivery): string {
  const seconds = Math.round(voice.seconds);
  const length = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  const fillers = voice.fillers === 1 ? "1 filler word" : `${voice.fillers} filler words`;
  return `${length}, ${voice.wpm} words a minute, ${fillers}`;
}
