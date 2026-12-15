import { useEffect, useRef, useState } from "react";
import {
  api,
  type Chat,
  type ChatMessage,
  type Delivery,
  type FeedbackStyle,
  type Scorecard,
  type TutorReply,
} from "./api";
import { Composer } from "./Composer";
import { DeleteButton, isRunning, lastTutorText, Messages, useChat } from "./Conversation";
import { mockName } from "./mockTypes";
import { ScorecardView } from "./Parts";
import { Rich } from "./Rich";
import { Link, navigate } from "./router";

/** The interview room: a lobby before it starts, the stage while it runs, the report after. */
export function InterviewRoom({ id }: { id: string }) {
  const { chat, error, lost, sending, act, talk } = useChat(id);
  useReadAloud(chat);

  if (!chat) {
    return lost ? <p className="inline-problem">{lost}</p> : <p className="loading">Loading</p>;
  }
  const remove = async () => {
    if (await act(() => api.deleteChat(id))) navigate("/interviews");
  };
  const running = isRunning(chat);
  const state = chat.meta.state ?? "ready";
  if (state === "ready") {
    return (
      <Lobby
        chat={chat}
        error={error}
        sending={sending}
        start={(style) => talk(() => api.startMock(id, style))}
        remove={remove}
      />
    );
  }
  if (state === "done" && !running) {
    return <Report chat={chat} error={error} act={act} remove={remove} />;
  }
  return (
    <Stage
      chat={chat}
      error={lost || error}
      running={running}
      sending={sending}
      send={(text, voice) => talk(() => api.send(id, text, voice))}
      stop={() => act(() => api.stop(id)).then(() => undefined)}
      end={() => talk(() => api.endMock(id))}
    />
  );
}

function Title({ chat, kind }: { chat: Chat; kind?: string }) {
  return (
    <div className="interview-title">
      <p className="head-kind">{kind ?? mockName(chat.meta.type)}</p>
      {/* An interview's title is cut short for lists; its focus is the whole topic. */}
      <h1>{chat.meta.focus || chat.title}</h1>
    </div>
  );
}

interface LobbyProps {
  chat: Chat;
  error: string;
  sending: boolean;
  start: (style: FeedbackStyle) => Promise<void>;
  remove: () => Promise<void>;
}

const STYLES: { style: FeedbackStyle; name: string; about: string }[] = [
  {
    style: "real",
    name: "Like the real thing",
    about: "Short, neutral replies as you go. All the feedback comes at the end.",
  },
  {
    style: "coach",
    name: "Coach me as I go",
    about: "A line on each answer, what was strong and what was missing, then the next question.",
  },
];

function Lobby({ chat, error, sending, start, remove }: LobbyProps) {
  const [style, setStyle] = useState<FeedbackStyle>("real");
  return (
    <section className="lobby panel" aria-label="Before you start">
      <Title chat={chat} />
      <p className="lobby-about">
        {chat.meta.minutes} minutes with your interviewer. The clock starts when you do.
        {chat.source?.briefed && (
          <>
            {" "}
            It was set up from your chat{" "}
            <Link to={`/tutor/${chat.source.id}`}>{chat.source.title}</Link>, and your interviewer
            knows where you got stuck there.
          </>
        )}
      </p>
      <fieldset className="styles">
        <legend>Feedback</legend>
        {STYLES.map((option) => (
          <label key={option.style} className="choice">
            <input
              type="radio"
              name="style"
              checked={style === option.style}
              onChange={() => {
                setStyle(option.style);
              }}
            />
            <span>
              <strong>{option.name}</strong>
              <small>{option.about}</small>
            </span>
          </label>
        ))}
      </fieldset>
      <ul className="expect">
        <li>One question at a time, with follow-up questions on your answers.</li>
        <li>Answer out loud with the mic, as you would in the room, or type.</li>
        <li>
          Stuck? Ask for a hint, or say you don't know. The interviewer moves on, as a real one
          would.
        </li>
        <li>At the end: your score, how each topic went, and review cards for the gaps.</li>
      </ul>
      <ReadAloudToggle />
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
      <div className="lobby-actions">
        <button
          type="button"
          className="primary"
          disabled={sending}
          onClick={() => void start(style)}
        >
          Start interview
        </button>
        <DeleteButton remove={remove} label="Delete interview" />
      </div>
    </section>
  );
}

interface StageProps {
  chat: Chat;
  error: string;
  running: boolean;
  sending: boolean;
  send: (text: string, voice?: Delivery) => Promise<void>;
  stop: () => Promise<void>;
  end: () => Promise<void>;
}

const HINT = "Could I have a hint?";
const DONT_KNOW = "I don't know this one.";

function Stage({ chat, error, running, sending, send, stop, end }: StageProps) {
  const [transcript, setTranscript] = useState(false);
  const { answer, reply } = lastExchange(chat.messages);
  const text = reply ? replyText(reply) : "";
  const scoring = chat.meta.state === "done";
  const status = !running
    ? "Your turn"
    : scoring
      ? "Writing your scorecard"
      : text
        ? "Asking"
        : "Thinking";
  const busy = running || sending;
  return (
    <section className="interview" data-transcript={transcript || undefined}>
      <header className="interview-bar">
        <Title chat={chat} />
        {chat.progress && (
          <Topics {...chat.progress} unit={chat.meta.type === "coding" ? "Problem" : "Topic"} />
        )}
        <Clock started={chat.meta.started ?? ""} minutes={chat.meta.minutes ?? 30} />
        <button type="button" disabled={busy} onClick={() => void end()}>
          End interview
        </button>
      </header>
      <div className="interview-body">
        <div className="stage">
          <div className="stage-head">
            <p className="interviewer" data-status={running ? "busy" : "waiting"} role="status">
              <span className="voice" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              <span className="who">Interviewer</span>
              <span className="what">{status}</span>
            </p>
            <button
              type="button"
              className="quiet"
              aria-expanded={transcript}
              onClick={() => {
                setTranscript((open) => !open);
              }}
            >
              {transcript ? "Hide transcript" : "Transcript"}
            </button>
          </div>
          {answer && (
            <p className="said">
              <span>You:</span> {answer.text}
            </p>
          )}
          <div className="question" aria-live="polite">
            {text ? <Rich text={text} /> : null}
          </div>
          {reply?.state === "failed" && (
            <p className="inline-problem" role="alert">
              {reply.error}
            </p>
          )}
        </div>
        {transcript && (
          <aside
            className="transcript"
            aria-label="Transcript"
            ref={(aside) => {
              // Open at the latest message, which is the one to look back from.
              if (aside) aside.scrollTop = aside.scrollHeight;
            }}
          >
            <Messages
              messages={chat.messages}
              actions={{ answer: async () => undefined, removeCard: async () => undefined }}
            />
          </aside>
        )}
      </div>
      <Composer
        error={error}
        running={running}
        disabled={sending || scoring}
        send={send}
        stop={stop}
        hint={lastTutorText(chat.messages).slice(-300)}
        placeholder="Type your answer, or press Speak and say it"
        label="Your answer"
        speakLabel
        actions={
          !scoring && (
            <>
              <button type="button" disabled={busy} onClick={() => void send(HINT)}>
                Ask for a hint
              </button>
              <button type="button" disabled={busy} onClick={() => void send(DONT_KNOW)}>
                I don't know
              </button>
              <RepeatButton text={text} disabled={running} />
            </>
          )
        }
      />
    </section>
  );
}

/** Dots for the interview's topics: done, the one under way, and those still to come. */
function Topics({ topics, done, unit }: { topics: number; done: number; unit: string }) {
  const current = Math.min(done + 1, topics);
  return (
    <div className="topics">
      <ol aria-hidden="true">
        {Array.from({ length: topics }, (_, index) => (
          <li
            key={index}
            data-state={index < done ? "done" : index === done ? "current" : undefined}
          />
        ))}
      </ol>
      <span>
        {unit} {current} of {topics}
      </span>
    </div>
  );
}

/** The learner's last answer, unless the app wrote it, and the interviewer's reply after it. */
function lastExchange(messages: ChatMessage[]) {
  const reply = messages.findLast((message) => message.role === "tutor") as TutorReply | undefined;
  const index = reply ? messages.lastIndexOf(reply) : messages.length;
  const before = messages[index - 1];
  const answer = before?.role === "learner" && !before.prompted ? before : undefined;
  return { answer, reply };
}

function replyText(reply: TutorReply): string {
  return reply.parts
    .map((part) => (part.kind === "text" ? part.text : ""))
    .filter(Boolean)
    .join("\n\n");
}

interface ReportProps {
  chat: Chat;
  error: string;
  act: (action: () => Promise<unknown>) => Promise<boolean>;
  remove: () => Promise<void>;
}

function Report({ chat, error, act, remove }: ReportProps) {
  const [opening, setOpening] = useState(false);
  const card = scorecard(chat.messages);
  const review = async () => {
    setOpening(true);
    await act(async () => {
      const { chat: tutorChat } = await api.reviewMock(chat.id);
      navigate(`/tutor/${tutorChat}`);
    });
    setOpening(false);
  };
  const finished = chat.meta.finished ? new Date(chat.meta.finished) : null;
  return (
    <section className="report" aria-label="How the interview went">
      <header className="report-head">
        <Title
          chat={chat}
          kind={`${mockName(chat.meta.type)}${finished ? `, ${finished.toLocaleDateString(undefined, { day: "numeric", month: "long" })}` : ""}`}
        />
      </header>
      {card ? (
        <ScorecardView card={card} results={chat.results} />
      ) : (
        <p className="panel empty-report">This interview ended without a scorecard.</p>
      )}
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
      <div className="report-actions">
        <button type="button" className="primary" disabled={opening} onClick={() => void review()}>
          Go over it with the tutor
        </button>
        <Link to="/interviews" className="button">
          Set up another
        </Link>
        <DeleteButton remove={remove} label="Delete interview" />
      </div>
      <details className="transcript-fold">
        <summary>Transcript</summary>
        <Messages
          messages={withoutScorecard(chat.messages)}
          actions={{ answer: async () => undefined, removeCard: async () => undefined }}
        />
      </details>
    </section>
  );
}

/** The messages without the scorecard, which the report shows above them. */
function withoutScorecard(messages: ChatMessage[]): ChatMessage[] {
  return messages.map((message) =>
    message.role === "tutor"
      ? { ...message, parts: message.parts.filter((part) => part.kind !== "scorecard") }
      : message,
  );
}

function scorecard(messages: ChatMessage[]): Scorecard | undefined {
  for (const message of messages.toReversed()) {
    if (message.role !== "tutor") continue;
    const part = message.parts.find((candidate) => candidate.kind === "scorecard");
    if (part) return part;
  }
  return undefined;
}

function Clock({ started, minutes }: { started: string; minutes: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      window.clearInterval(timer);
    };
  }, []);
  const used = Math.max(0, Math.floor((now - new Date(started).getTime()) / 1000));
  const over = used > minutes * 60;
  const text = `${Math.floor(used / 60)}:${String(used % 60).padStart(2, "0")}`;
  return (
    <p className="clock" data-over={over || undefined} aria-label={`${text} of ${minutes} minutes`}>
      {text} <span>/ {minutes}:00</span>
    </p>
  );
}

const READ_ALOUD = "deskmate:read-aloud";

function ReadAloudToggle() {
  const [on, setOn] = useState(() => localStorage.getItem(READ_ALOUD) === "on");
  if (!("speechSynthesis" in window)) return null;
  return (
    <label className="toggle">
      <input
        type="checkbox"
        checked={on}
        onChange={(event) => {
          setOn(event.target.checked);
          localStorage.setItem(READ_ALOUD, event.target.checked ? "on" : "off");
          if (!event.target.checked) speechSynthesis.cancel();
        }}
      />
      Read the questions aloud
    </label>
  );
}

function RepeatButton({ text, disabled }: { text: string; disabled: boolean }) {
  if (!text || !("speechSynthesis" in window) || localStorage.getItem(READ_ALOUD) !== "on") {
    return null;
  }
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={() => {
        speak(text);
      }}
    >
      Repeat the question
    </button>
  );
}

/** Read each finished question aloud, if the learner turned that on. */
function useReadAloud(chat: Chat | null) {
  const spoken = useRef(-1);
  useEffect(() => {
    if (!chat || !("speechSynthesis" in window)) return;
    const index = chat.messages.length - 1;
    const last = chat.messages[index];
    if (spoken.current === -1) {
      spoken.current = index; // don't read old messages when the page opens
      return;
    }
    if (last?.role !== "tutor" || last.state !== "done" || spoken.current >= index) return;
    spoken.current = index;
    if (localStorage.getItem(READ_ALOUD) !== "on") return;
    speak(lastTutorText(chat.messages));
  }, [chat]);
  useEffect(
    () => () => {
      if ("speechSynthesis" in window) speechSynthesis.cancel();
    },
    [],
  );
}

function speak(markdown: string) {
  speechSynthesis.cancel();
  speechSynthesis.speak(new SpeechSynthesisUtterance(plain(markdown)));
}

function plain(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?```/g, " (code shown on screen) ")
    .replace(/\$\$[\s\S]*?\$\$/g, " (formula shown on screen) ")
    .replace(/[*_`#>$]/g, "");
}
