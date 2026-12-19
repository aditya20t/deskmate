import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, errorText, type Chat, type ChatMessage, type Delivery } from "./api";
import { Composer, delivery } from "./Composer";
import { useLive } from "./live";
import { Inline, Typed } from "./Markdown";
import { plainText } from "./markup";
import { Reply, type PartActions } from "./Parts";
import { ReviewEnd, ReviewHelp, ReviewProgress } from "./ReviewChat";
import { navigate } from "./router";

interface ConversationProps {
  id: string;
  /** Where to go after the chat is deleted. */
  home: string;
}

/** One chat, mock interview or paper session, kept live while a reply is written. */
export function Conversation({ id, home }: ConversationProps) {
  const { chat, error, lost, sending, act, talk } = useChat(id);

  useStickToBottom(chat);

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
  };
  const remove = async () => {
    if (await act(() => api.deleteChat(id))) navigate(home);
  };
  const lastQuestion = lastTutorText(chat.messages).slice(-300);

  return (
    <section className="conversation" aria-label={plainText(chat.title)}>
      <Head chat={chat} remove={remove} />
      {chat.meta.review && <ReviewProgress topics={chat.meta.review.topics} />}
      <Messages messages={chat.messages} actions={actions} />
      {chat.meta.review && !running && <ReviewEnd topics={chat.meta.review.topics} />}
      <Foot
        chat={chat}
        error={lost || error}
        running={running}
        sending={sending}
        hint={lastQuestion}
        send={(text, voice) => talk(() => api.send(id, text, voice))}
        ask={(text) => talk(() => api.send(id, text, undefined, true))}
        updateToday={() => talk(() => api.send(id, UPDATE_TODAY, undefined, true))}
        wrapUp={() => talk(() => api.wrapUp(id))}
        stop={() => act(() => api.stop(id)).then(() => undefined)}
        continueChat={async () => {
          await act(async () => {
            const next = await api.startChat("Let's continue where we left off.", {
              continues: id,
              prompted: true,
            });
            navigate(`/buddy/${next.id}`);
          });
        }}
      />
    </section>
  );
}

interface HeadProps {
  chat: Chat;
  remove: () => Promise<void>;
}

function Head({ chat, remove }: HeadProps) {
  return (
    <div className="conversation-head">
      <div>
        {chat.kind === "imported" && <p className="head-kind">From Claude Code</p>}
        <h1>
          <Inline text={chat.title} />
        </h1>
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
        <DeleteButton remove={remove} />
      </div>
    </div>
  );
}

/** The messages of a chat, in order. */
export function Messages({ messages, actions }: { messages: ChatMessage[]; actions: PartActions }) {
  return (
    <ol className="messages">
      {messages.map((message, index) => (
        <li
          key={index}
          className={message.role}
          data-state={message.role === "tutor" ? message.state : undefined}
        >
          {message.role === "learner" ? (
            <>
              <Typed text={message.text} />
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
  );
}

interface FootProps {
  chat: Chat;
  error: string;
  running: boolean;
  sending: boolean;
  hint: string;
  send: (text: string, voice?: Delivery) => Promise<void>;
  /** Send what a button says. */
  ask: (text: string) => Promise<void>;
  updateToday: () => Promise<void>;
  wrapUp: () => Promise<void>;
  stop: () => Promise<void>;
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
  // Planning the day and looking back have one job each.
  const study = !chat.meta.checkIn && !chat.meta.lookBack;
  const answered = chat.messages.some(
    (message) => message.role === "tutor" && message.state === "done",
  );
  const busy = running || sending;
  const { review } = chat.meta;
  if (review) {
    const asking = review.topics.some((topic) => !topic.verdict);
    return (
      <Composer
        error={error}
        running={running}
        disabled={sending}
        send={props.send}
        stop={props.stop}
        hint={props.hint}
        placeholder={asking ? "Answer, or ask anything about it" : undefined}
        actions={asking && answered && <ReviewHelp disabled={busy} ask={props.ask} />}
      />
    );
  }
  return (
    <Composer
      error={error}
      running={running}
      disabled={sending}
      send={props.send}
      stop={props.stop}
      hint={props.hint}
      actions={
        study &&
        answered && (
          <>
            <button type="button" disabled={busy} onClick={() => void props.updateToday()}>
              Update today's plan
            </button>
            <button type="button" disabled={busy} onClick={() => void props.wrapUp()}>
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

export function lastTutorText(messages: ChatMessage[]): string {
  for (let index = messages.length - 1; index >= 0; index--) {
    const message = messages[index];
    if (message?.role === "tutor") {
      return message.parts.map((part) => (part.kind === "text" ? part.text : "")).join("\n");
    }
  }
  return "";
}

export function DeleteButton({
  remove,
  label = "Delete chat",
}: {
  remove: () => Promise<void>;
  /** The confirming button, which says what goes. */
  label?: string;
}) {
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
        {label}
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

/** A chat kept live: the stream sends it whole while a reply is written, and changes made
 * elsewhere are picked up between replies. ``act`` runs a request and shows the chat it returns;
 * ``talk`` does the same for one that starts a reply, and follows that reply. */
export function useChat(id: string) {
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

  return { chat, error, lost, sending, act, talk };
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
