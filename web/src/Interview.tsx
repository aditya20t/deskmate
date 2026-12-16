import { useEffect, useRef, useState } from "react";
import {
  api,
  errorText,
  type Chat,
  type ChatMessage,
  type Delivery,
  type FeedbackStyle,
  type ReplyPart,
  type Scorecard,
  type SpeechStatus,
  type TutorReply,
} from "./api";
import { Composer } from "./Composer";
import { Microphone } from "./microphone";
import { sentences, Speaker } from "./speaker";
import { DeleteButton, isRunning, lastTutorText, Messages, useChat } from "./Conversation";
import { mockName } from "./mockTypes";
import { Cards, ScorecardView } from "./Parts";
import { Rich } from "./Rich";
import { Link, navigate } from "./router";

/** The interview room: a lobby before it starts, the stage while it runs, the report after. */
export function InterviewRoom({ id }: { id: string }) {
  const { chat, error, lost, sending, act, talk } = useChat(id);
  const [readAloud, setReadAloud] = useSetting(READ_ALOUD);
  const [handsFree, setHandsFree] = useSetting(HANDS_FREE);
  const voice = useInterviewerVoice(chat, readAloud);
  const settings = { readAloud, setReadAloud, handsFree, setHandsFree, voice };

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
        start={(style) => talk(() => api.startMock(id, style, readAloud))}
        remove={remove}
        settings={settings}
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
      send={(text, spoken) => talk(() => api.send(id, text, spoken, false, readAloud))}
      stop={() => act(() => api.stop(id)).then(() => undefined)}
      end={() => talk(() => api.endMock(id, readAloud))}
      settings={settings}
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
  settings: VoiceSettings;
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

function Lobby({ chat, error, sending, start, remove, settings }: LobbyProps) {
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
            <Link to={`/buddy/${chat.source.id}`}>{chat.source.title}</Link>, and your interviewer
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
      <VoiceChoices settings={settings} />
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
  send: (text: string, spoken?: Delivery) => Promise<void>;
  stop: () => Promise<void>;
  end: () => Promise<void>;
  settings: VoiceSettings;
}

const HINT = "Could I have a hint?";
const DONT_KNOW = "I don't know this one.";

function Stage({ chat, error, running, sending, send, stop, end, settings }: StageProps) {
  const [transcript, setTranscript] = useState(false);
  const { answer, reply } = lastExchange(chat.messages);
  const text = reply ? replyText(reply) : "";
  const scoring = chat.meta.state === "done";
  const { voice, handsFree } = settings;
  const [micProblem, setMicProblem] = useState("");
  const microphone = useOpenMicrophone(handsFree, (problem) => {
    setMicProblem(problem);
    settings.setHandsFree(false);
  });
  // Cutting in stops the interviewer's voice; the answer is sent once its reply is written.
  const [cutIn, setCutIn] = useState(false);
  useCutIn(microphone, voice.speaking, () => {
    voice.stop();
    setCutIn(running);
  });
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a cut-in lasts for one reply
    if (!running) setCutIn(false);
  }, [running]);
  const turn = !scoring && !voice.speaking && (!running || cutIn);
  const status = voice.speaking
    ? "Speaking"
    : running && !cutIn
      ? scoring
        ? "Writing your scorecard"
        : text
          ? "Asking"
          : "Thinking"
      : microphone && turn
        ? "Listening"
        : "Your turn";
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
            <p
              className="interviewer"
              data-status={running || voice.speaking ? "busy" : "waiting"}
              role="status"
            >
              <span className="voice" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              <span className="who">Interviewer</span>
              <span className="what">{status}</span>
            </p>
            <div className="stage-tools">
              <VoiceSwitches settings={settings} />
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
          </div>
          <VoiceNote settings={settings} />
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
              messages={without(chat.messages, ["cards"])}
              actions={{ answer: async () => undefined, removeCard: async () => undefined }}
            />
          </aside>
        )}
      </div>
      <Composer
        error={micProblem || error}
        running={running}
        disabled={sending || scoring}
        send={send}
        stop={stop}
        handsFree={microphone && { microphone, turn }}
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
              {settings.readAloud && text && (
                <button
                  type="button"
                  disabled={running}
                  onClick={() => {
                    if (reply) voice.repeat(heard(reply).text);
                  }}
                >
                  Repeat the question
                </button>
              )}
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

/** What to read aloud of a reply, and whether all of it is there: the interviewer's transcript,
 * as it arrives. A reply that ends without one is read from the screen's text, with its formulas
 * put into words. */
function heard(reply: TutorReply): { text: string; whole: boolean } {
  const parts = reply.parts.filter((part) => part.kind === "text" && part.spoken);
  const done = reply.state !== "running";
  if (parts.length > 0) {
    const text = parts.map((part) => (part.kind === "text" ? (part.spoken ?? "") : "")).join(" ");
    const whole = parts.every((part) => part.kind === "text" && part.spokenDone);
    return { text, whole: done || whole };
  }
  return { text: done ? replyText(reply) : "", whole: done };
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
  // The cards the interviewer added for the gaps it found.
  const added = chat.messages.flatMap((message) =>
    message.role === "tutor"
      ? message.parts.flatMap((part) => (part.kind === "cards" ? part.cards : []))
      : [],
  );
  const review = async () => {
    setOpening(true);
    await act(async () => {
      const { chat: tutorChat } = await api.reviewMock(chat.id);
      navigate(`/buddy/${tutorChat}`);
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
      {added.length > 0 && (
        <Cards
          cards={added}
          open
          remove={async (id) => {
            await act(() => api.removeCard(chat.id, id));
          }}
        />
      )}
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
      <div className="report-actions">
        <button type="button" className="primary" disabled={opening} onClick={() => void review()}>
          Go over it with Buddy
        </button>
        <Link to="/interviews" className="button">
          Set up another
        </Link>
        <DeleteButton remove={remove} label="Delete interview" />
      </div>
      <details className="transcript-fold">
        <summary>Transcript</summary>
        <Messages
          messages={without(chat.messages, ["scorecard", "cards"])}
          actions={{ answer: async () => undefined, removeCard: async () => undefined }}
        />
      </details>
    </section>
  );
}

/** The messages without the parts the report shows above them: the scorecard and the cards. */
function without(messages: ChatMessage[], kinds: ReplyPart["kind"][]): ChatMessage[] {
  return messages.map((message) =>
    message.role === "tutor"
      ? { ...message, parts: message.parts.filter((part) => !kinds.includes(part.kind)) }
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
const HANDS_FREE = "deskmate:hands-free";
/** How long the interviewer's own voice is heard in the mic before cutting in is listened for. */
const ECHO_MS = 600;
/** How long the learner has to speak over the interviewer to cut in. */
const CUT_IN_MS = 300;

/** An on/off choice kept on this computer. */
function useSetting(key: string): [boolean, (on: boolean) => void] {
  const [on, setOn] = useState(() => localStorage.getItem(key) === "on");
  return [
    on,
    (value) => {
      localStorage.setItem(key, value ? "on" : "off");
      setOn(value);
    },
  ];
}

interface InterviewerVoice {
  speaking: boolean;
  status: SpeechStatus | null;
  stop: () => void;
  repeat: (text: string) => void;
  retry: () => void;
}

interface VoiceSettings {
  readAloud: boolean;
  setReadAloud: (on: boolean) => void;
  handsFree: boolean;
  setHandsFree: (on: boolean) => void;
  voice: InterviewerVoice;
}

/** Read each reply aloud while it is written, a sentence at a time, once the learner asks to.
 * The voice downloads the first time; until then, and where it can't run, the browser reads. */
function useInterviewerVoice(chat: Chat | null, on: boolean): InterviewerVoice {
  const [speaking, setSpeaking] = useState(false);
  const [status, setStatus] = useState<SpeechStatus | null>(null);
  const [attempt, setAttempt] = useState(0);
  const retrying = useRef(false); // the learner pressed Try again
  const ready = useRef(false);
  const speaker = useRef<Speaker | null>(null);
  const read = useRef<{ index: number; upTo: number } | null>(null);

  useEffect(() => {
    const created = new Speaker(setSpeaking, () => ready.current);
    speaker.current = created;
    return () => {
      created.close();
    };
  }, []);

  useEffect(() => {
    if (!on) {
      speaker.current?.stop();
      return;
    }
    let timer = 0;
    let stopped = false;
    const check = async () => {
      let found = await api.speechStatus();
      // Start the download once, and again after a failure only when asked to.
      if (found.state === "missing" && (!found.problem || retrying.current)) {
        retrying.current = false;
        found = await api.downloadSpeech();
      }
      if (stopped) return;
      ready.current = found.state === "ready";
      setStatus(found);
      if (found.state === "downloading") timer = window.setTimeout(() => void check(), 1000);
    };
    check().catch(() => undefined);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [on, attempt]);

  useEffect(() => {
    if (!chat) return;
    const index = chat.messages.length - 1;
    const last = chat.messages[index];
    const { text, whole } = last?.role === "tutor" ? heard(last) : { text: "", whole: false };
    if (read.current === null || !on) {
      read.current = { index, upTo: text.length }; // what was already there isn't read out
      return;
    }
    if (last?.role !== "tutor") return;
    if (read.current.index !== index) read.current = { index, upTo: 0 };
    const { parts, upTo } = sentences(text, read.current.upTo, whole);
    read.current.upTo = upTo;
    for (const part of parts) speaker.current?.say(part);
  }, [chat, on]);

  return {
    speaking,
    status,
    stop: () => speaker.current?.stop(),
    repeat: (text) => {
      speaker.current?.stop();
      speaker.current?.say(text);
    },
    retry: () => {
      retrying.current = true;
      setAttempt((count) => count + 1);
    },
  };
}

/** The microphone, open for the whole interview while answering hands-free. */
function useOpenMicrophone(on: boolean, fail: (problem: string) => void): Microphone | null {
  const [microphone, setMicrophone] = useState<Microphone | null>(null);
  useEffect(() => {
    if (!on) return;
    let opened: Microphone | null = null;
    let cancelled = false;
    Microphone.open().then(
      (mic) => {
        if (cancelled) mic.close();
        else {
          opened = mic;
          setMicrophone(mic);
        }
      },
      (problem: unknown) => {
        if (!cancelled) fail(errorText(problem));
      },
    );
    return () => {
      cancelled = true;
      opened?.close();
      setMicrophone(null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- opened once per switch-on
  }, [on]);
  return microphone;
}

/** Speaking over the interviewer cuts it off, as it would in the room. Its own voice comes back
 * through the mic a little, so speech must be clearly louder than that, for a moment. */
function useCutIn(microphone: Microphone | null, speaking: boolean, cutIn: () => void) {
  const latest = useRef(cutIn);
  useEffect(() => {
    latest.current = cutIn;
  });
  useEffect(() => {
    if (!microphone || !speaking) return;
    const began = Date.now();
    let echo = 0;
    let loudSince: number | null = null;
    const timer = window.setInterval(() => {
      const level = microphone.level();
      const now = Date.now();
      if (now - began < ECHO_MS) {
        echo = Math.max(echo, level);
        return;
      }
      if (level <= Math.max(0.12, echo * 2.5)) {
        loudSince = null;
        return;
      }
      loudSince ??= now;
      if (now - loudSince >= CUT_IN_MS) {
        window.clearInterval(timer);
        latest.current();
      }
    }, 50);
    return () => {
      window.clearInterval(timer);
    };
  }, [microphone, speaking]);
}

/** The voice choices before the interview starts. */
function VoiceChoices({ settings }: { settings: VoiceSettings }) {
  const { readAloud, setReadAloud, handsFree, setHandsFree, voice } = settings;
  const status = voice.status;
  return (
    <fieldset className="voice-choices">
      <legend>Voice</legend>
      <label className="toggle">
        <input
          type="checkbox"
          checked={readAloud}
          onChange={(event) => {
            setReadAloud(event.target.checked);
          }}
        />
        <span>
          Read the questions aloud
          <small>{voiceNote(status, readAloud)}</small>
        </span>
      </label>
      {readAloud && status?.problem && (
        <p className="inline-problem">
          {status.problem}{" "}
          <button type="button" className="quiet" onClick={voice.retry}>
            Try again
          </button>
        </p>
      )}
      <label className="toggle">
        <input
          type="checkbox"
          checked={handsFree}
          onChange={(event) => {
            setHandsFree(event.target.checked);
          }}
        />
        <span>
          Talk hands-free
          <small>
            The mic opens when it's your turn, your answer goes when you pause, and you can cut in.
          </small>
        </span>
      </label>
    </fieldset>
  );
}

function voiceNote(status: SpeechStatus | null, on: boolean): string {
  if (on && status?.state === "downloading") {
    return `Getting the interviewer's voice, ${Math.round(status.progress * 100)}% of 120 MB.`;
  }
  if (status?.state === "unavailable") return "In your browser's voice, on this computer.";
  if (on && status?.state === "missing" && status.problem) {
    return "In your browser's voice until the natural one is downloaded.";
  }
  return "In a natural voice that runs on this computer.";
}

/** During the interview: says so when the questions are read in the browser's voice because the
 * natural one is still on its way or couldn't be downloaded. */
function VoiceNote({ settings }: { settings: VoiceSettings }) {
  const { readAloud, voice } = settings;
  const status = voice.status;
  if (!readAloud || !status || status.state === "ready" || status.state === "unavailable") {
    return null;
  }
  if (status.problem) {
    return (
      <p className="voice-note" role="status">
        Reading in your browser's voice. {status.problem}{" "}
        <button type="button" className="link" onClick={voice.retry}>
          Try again
        </button>
      </p>
    );
  }
  return (
    <p className="voice-note" role="status">
      Reading in your browser's voice until the natural one is ready,{" "}
      {Math.round(status.progress * 100)}% of 120 MB.
    </p>
  );
}

/** The same choices, small, during the interview. */
function VoiceSwitches({ settings }: { settings: VoiceSettings }) {
  return (
    <div className="voice-switches">
      <label className="toggle">
        <input
          type="checkbox"
          checked={settings.readAloud}
          onChange={(event) => {
            settings.setReadAloud(event.target.checked);
          }}
        />
        Read aloud
      </label>
      <label className="toggle">
        <input
          type="checkbox"
          checked={settings.handsFree}
          onChange={(event) => {
            settings.setHandsFree(event.target.checked);
          }}
        />
        Hands-free
      </label>
    </div>
  );
}
