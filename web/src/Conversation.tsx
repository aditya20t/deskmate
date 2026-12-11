import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, errorText, type Chat, type ChatMessage, type Delivery } from "./api";
import { Composer, delivery } from "./Composer";
import { mockName } from "./mockTypes";
import { useLive } from "./live";
import { Reply } from "./Parts";
import { Link, navigate } from "./router";

interface ConversationProps {
  id: string;
  /** Where to go after the chat is deleted. */
  home: string;
}

/** One chat, mock interview or paper session, kept live while a reply is written. */
export function Conversation({ id, home }: ConversationProps) {
  const [chat, setChat] = useState<Chat | null>(null);
  const [error, setError] = useState("");
  const [lost, setLost] = useState("");
  const [round, setRound] = useState(0);
  const [sending, setSending] = useState(false);

  // Counts every change to `chat`, so a slow refresh can't put back an older copy.
  const version = useRef(0);
  const show = (next: Chat) => {
    version.current += 1;
    setChat(next);
  };

  useEffect(() => {
    // The stream sends the whole chat each time, so a reload or a dropped connection catches up.
    const live = new EventSource(`/api/chats/${id}/live`);
    live.onmessage = (event: MessageEvent<string>) => {
      const next = JSON.parse(event.data) as Chat;
      show(next);
      setLost("");
      if (!isRunning(next)) live.close();
    };
    live.onerror = () => {
      setLost(
        live.readyState === EventSource.CLOSED
          ? "This chat can't be opened. It may have been deleted."
          : "Lost the connection to Deskmate. Check that it's still running in your terminal.",
      );
    };
    return () => {
      live.close();
    };
  }, [id, round]);

  useStickToBottom(chat);
  useReadAloud(chat);

  // Between replies the stream is closed, so pick up changes made elsewhere: a mock interview
  // set up here that starts or gets its score, or the chat deleted in another tab.
  useLive(() => {
    if (!chat || isRunning(chat) || sending) return;
    const seen = version.current;
    api.chat(id).then(
      (next) => {
        if (version.current === seen) show(next);
      },
      () => undefined, // the stream reports a deleted chat or a lost connection
    );
  });

  const act = async (action: () => Promise<Chat | unknown>) => {
    try {
      const result = await action();
      if (result && typeof result === "object" && "messages" in result) show(result as Chat);
      setError("");
      return true;
    } catch (problem) {
      setError(errorText(problem));
      return false;
    }
  };

  const talk = async (action: () => Promise<Chat>) => {
    setSending(true);
    if (await act(action)) setRound((before) => before + 1);
    setSending(false);
  };

  if (!chat) {
    return (
      <section className="conversation">
        {lost ? <p className="inline-problem">{lost}</p> : <p className="loading">Loading</p>}
      </section>
    );
  }

  const running = isRunning(chat);
  const actions = {
    answer: async (change: string, allow: boolean) => {
      await act(() => api.answerChange(id, change, allow));
    },
    removeCard: async (card: string) => {
      await act(() => api.removeCard(id, card));
    },
  };
  const remove = async () => {
    if (await act(() => api.deleteChat(id))) navigate(home);
  };
  const lastQuestion = lastTutorText(chat.messages).slice(-300);

  return (
    <section className="conversation" aria-label={chat.title}>
      <Head chat={chat} remove={remove} end={() => talk(() => api.endMock(id))} running={running} />
      <ol className="messages">
        {chat.messages.map((message, index) => (
          <li
            key={index}
            className={message.role}
            data-state={message.role === "tutor" ? message.state : undefined}
          >
            {message.role === "learner" ? (
              <>
                <p>{message.text}</p>
                {message.voice && (
                  <small className="delivery">Spoken: {delivery(message.voice)}</small>
                )}
              </>
            ) : (
              <Reply reply={message} actions={actions} />
            )}
          </li>
        ))}
      </ol>
      <Foot
        chat={chat}
        error={lost || error}
        running={running}
        sending={sending}
        hint={lastQuestion}
        send={(text, voice) => talk(() => api.send(id, text, voice))}
        stop={() => act(() => api.stop(id)).then(() => undefined)}
        start={() => talk(() => api.startMock(id))}
        continueChat={async () => {
          try {
            const next = await api.startChat("Let's continue where we left off.", {
              continues: id,
              prompted: true,
            });
            navigate(`/tutor/${next.id}`);
          } catch (problem) {
            setError(errorText(problem));
          }
        }}
      />
    </section>
  );
}

interface HeadProps {
  chat: Chat;
  running: boolean;
  remove: () => Promise<void>;
  end: () => Promise<void>;
}

function Head({ chat, running, remove, end }: HeadProps) {
  const mock = chat.kind === "mock";
  return (
    <div className="conversation-head">
      <div>
        {chat.kind === "imported" && <p className="head-kind">From Claude Code</p>}
        {mock && <p className="head-kind">{mockName(chat.meta.type)}</p>}
        {/* A mock's title is cut short for lists; its focus is the whole topic. */}
        <h1>{(mock && chat.meta.focus) || chat.title}</h1>
      </div>
      <div className="head-actions">
        {chat.kind === "paper" && chat.meta.paper && (
          <a
            className="button quiet"
            href={`/api/papers/${chat.meta.paper}/pdf`}
            target="_blank"
            rel="noreferrer"
          >
            Open PDF
          </a>
        )}
        {mock && chat.meta.state === "running" && (
          <>
            <Clock started={chat.meta.started ?? ""} minutes={chat.meta.minutes ?? 30} />
            <ReadAloudToggle />
            <button type="button" disabled={running} onClick={() => void end()}>
              End interview
            </button>
          </>
        )}
        {!(mock && chat.meta.state === "running") && <DeleteButton remove={remove} />}
      </div>
    </div>
  );
}

interface FootProps {
  chat: Chat;
  error: string;
  running: boolean;
  sending: boolean;
  hint: string;
  send: (text: string, voice?: Delivery) => Promise<void>;
  stop: () => Promise<void>;
  start: () => Promise<void>;
  continueChat: () => Promise<void>;
}

function Foot(props: FootProps) {
  const { chat, error, running, sending } = props;
  const problem = error && (
    <p className="inline-problem" role="alert">
      {error}
    </p>
  );
  if (chat.readOnly) {
    return (
      <div className="composer read-only">
        {problem}
        <p>This chat is from Claude Code and stays as it was.</p>
        <button type="button" className="primary" onClick={() => void props.continueChat()}>
          Continue in a new chat
        </button>
      </div>
    );
  }
  if (chat.kind === "mock" && chat.meta.state === "ready") {
    return <Briefing chat={chat} error={error} sending={sending} start={props.start} />;
  }
  if (chat.kind === "mock" && chat.meta.state === "done" && !running) {
    const source = chat.source;
    return (
      <div className="composer read-only">
        {problem}
        {source ? (
          <>
            <p>Interview over. Its cards are in your deck, and your tutor knows how it went.</p>
            <div className="composer-actions">
              <Link to={`/tutor/${source.id}`} className="button primary">
                Back to the chat
              </Link>
              <Link to="/mocks" className="button">
                Set up another
              </Link>
            </div>
          </>
        ) : (
          <>
            <p>This interview is over. Its cards are in your deck, and the score is on Progress.</p>
            <Link to="/mocks" className="button primary">
              Set up another
            </Link>
          </>
        )}
      </div>
    );
  }
  // A planning chat has one job, and a mock interview its own way to end.
  const study = chat.kind !== "mock" && !chat.meta.checkIn;
  const answered = chat.messages.some(
    (message) => message.role === "tutor" && message.state === "done",
  );
  const busy = running || sending;
  return (
    <Composer
      error={error}
      running={running}
      disabled={sending}
      send={props.send}
      stop={props.stop}
      hint={props.hint}
      placeholder={chat.kind === "mock" ? "Answer, or press the mic and speak" : undefined}
      actions={
        study &&
        answered && (
          <>
            <button type="button" disabled={busy} onClick={() => void props.send(UPDATE_TODAY)}>
              Update today's plan
            </button>
            <button type="button" disabled={busy} onClick={() => void props.send(WRAP_UP)}>
              Wrap up and save
            </button>
          </>
        )
      }
    />
  );
}

const UPDATE_TODAY =
  "Update today's plan with what we've agreed here. Keep what's already on it unless I said " +
  "otherwise, and tick any task I've finished. If I have no plan for today yet, ask how much " +
  "time I have first.";

const WRAP_UP =
  "Let's wrap up this session. Add review cards for anything we haven't carded yet, save a " +
  "short journal entry if my study folder keeps one, update my next step, and tick any task " +
  "on today's plan that we finished. If you learned something lasting about how I learn or " +
  "what I keep getting wrong, add it to my profile notes.";

function Briefing({
  chat,
  error,
  sending,
  start,
}: {
  chat: Chat;
  error: string;
  sending: boolean;
  start: () => Promise<void>;
}) {
  return (
    <div className="briefing panel">
      <h2>Before you start</h2>
      <ul>
        <li>
          {chat.meta.minutes} minutes{chat.meta.focus ? `, on ${chat.meta.focus}` : ""}. The clock
          starts when you do.
        </li>
        {chat.source?.briefed && (
          <li>
            Set up from your chat <Link to={`/tutor/${chat.source.id}`}>{chat.source.title}</Link>.
            Your interviewer knows what you covered there and where you got stuck.
          </li>
        )}
        <li>One question at a time, with follow-ups, like the real thing. No hints.</li>
        <li>Speak with the mic, as you would in the room, or type. Code goes in the chat.</li>
        <li>At the end you get a score, what went well, what to fix, and review cards.</li>
      </ul>
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
      <button type="button" className="primary" disabled={sending} onClick={() => void start()}>
        Start interview
      </button>
    </div>
  );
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
      Read aloud
    </label>
  );
}

/** In a mock interview, read each finished question aloud if the learner turned that on. */
function useReadAloud(chat: Chat | null) {
  const spoken = useRef(-1);
  useEffect(() => {
    if (!chat || chat.kind !== "mock" || !("speechSynthesis" in window)) return;
    const index = chat.messages.length - 1;
    const last = chat.messages[index];
    if (spoken.current === -1) {
      spoken.current = index; // don't read old messages when the page opens
      return;
    }
    if (last?.role !== "tutor" || last.state !== "done" || spoken.current >= index) return;
    spoken.current = index;
    if (localStorage.getItem(READ_ALOUD) !== "on") return;
    speechSynthesis.cancel();
    speechSynthesis.speak(new SpeechSynthesisUtterance(plain(lastTutorText(chat.messages))));
  }, [chat]);
  useEffect(
    () => () => {
      if ("speechSynthesis" in window) speechSynthesis.cancel();
    },
    [],
  );
}

function plain(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?```/g, " (code shown on screen) ")
    .replace(/\$\$[\s\S]*?\$\$/g, " (formula shown on screen) ")
    .replace(/[*_`#>$]/g, "");
}

function lastTutorText(messages: ChatMessage[]): string {
  for (let index = messages.length - 1; index >= 0; index--) {
    const message = messages[index];
    if (message?.role === "tutor") {
      return message.parts.map((part) => (part.kind === "text" ? part.text : "")).join("\n");
    }
  }
  return "";
}

function DeleteButton({ remove }: { remove: () => Promise<void> }) {
  const [asking, setAsking] = useState(false);
  if (!asking) {
    return (
      <button
        type="button"
        className="quiet"
        onClick={() => {
          setAsking(true);
        }}
      >
        Delete
      </button>
    );
  }
  return (
    <div className="confirm">
      <button type="button" className="missed" onClick={() => void remove()}>
        Delete chat
      </button>
      <button
        type="button"
        className="quiet"
        onClick={() => {
          setAsking(false);
        }}
      >
        Keep
      </button>
    </div>
  );
}

export function isRunning(chat: Chat): boolean {
  const last = chat.messages.at(-1);
  return last?.role === "tutor" && last.state === "running";
}

/** Follow new text, unless the learner has scrolled up to read something. */
function useStickToBottom(chat: Chat | null) {
  const following = useRef(true);

  useEffect(() => {
    const onScroll = () => {
      const { scrollHeight } = document.documentElement;
      following.current = window.innerHeight + window.scrollY >= scrollHeight - 80;
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
    };
  }, []);

  const messages = chat?.messages.length ?? 0;
  useLayoutEffect(() => {
    following.current = true;
  }, [messages]);

  useLayoutEffect(() => {
    if (chat && following.current) window.scrollTo(0, document.documentElement.scrollHeight);
  }, [chat]);
}
