import { useCallback, useEffect, useState } from "react";
import { api, errorText, type ChatKind, type ChatSummary } from "./api";
import { Composer } from "./Composer";
import { Conversation } from "./Conversation";
import { chatTime } from "./dates";
import { useLive } from "./live";
import { Inline } from "./Markdown";
import { Link, navigate } from "./router";

const STARTERS = [
  ["What should I do now?", "Look at where I am and tell me what to do next, and why."],
  ["Quiz me", "Quiz me on what I studied most recently, one question at a time."],
  ["Plan my week", "Help me plan the next seven days around what's left in my plan."],
  ["Find material", "Find me good videos and reading for my next concept."],
] as const;

const GROUPS: { kind: ChatKind; title: string }[] = [
  { kind: "chat", title: "Chats" },
  { kind: "paper", title: "Papers" },
  { kind: "review", title: "Reviews" },
  { kind: "imported", title: "From Claude Code" },
];

export default function Tutor({ chatId }: { chatId: string }) {
  const [chats, setChats] = useState<ChatSummary[]>([]);

  const refresh = useCallback(async () => {
    try {
      setChats(await api.chats());
    } catch {
      // The conversation itself reports connection problems.
    }
  }, []);

  useEffect(() => {
    document.title = "Buddy - Deskmate";
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the request
    void refresh();
  }, [refresh, chatId]);
  useLive(() => void refresh());

  const wide = window.matchMedia("(min-width: 44.01rem)").matches;
  return (
    <div className="tutor-page">
      <aside aria-label="Chats">
        <Link to="/buddy" className="button">
          New chat
        </Link>
        {GROUPS.map(({ kind, title }) => {
          const group = chats.filter((chat) => chat.kind === kind);
          if (group.length === 0) return null;
          const holdsCurrent = group.some((chat) => chat.id === chatId);
          const open = kind === "chat" || kind === "paper" || holdsCurrent;
          const home = kind === "review" ? "/review" : "/buddy";
          return (
            <details key={kind} open={wide && open}>
              <summary>
                {title} <span className="count">{group.length}</span>
              </summary>
              <ul>
                {group.map((chat) => (
                  <li key={chat.id}>
                    <Link to={`${home}/${chat.id}`} current={chat.id === chatId}>
                      <span>
                        <Inline text={chat.title} links={false} />
                      </span>
                      <time dateTime={chat.updated}>{chatTime(chat.updated)}</time>
                    </Link>
                  </li>
                ))}
              </ul>
            </details>
          );
        })}
      </aside>
      {chatId ? <Conversation key={chatId} id={chatId} home="/buddy" /> : <NewChat key="new" />}
    </div>
  );
}

function NewChat() {
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);

  const start = async (text: string) => {
    setStarting(true);
    try {
      const chat = await api.startChat(text);
      navigate(`/buddy/${chat.id}`);
    } catch (problem) {
      setError(errorText(problem));
      setStarting(false);
    }
  };

  return (
    <section className="conversation" aria-label="New chat">
      <div className="welcome">
        <h1>What are we working on?</h1>
        <p>
          Ask anything, or paste a paper link. Buddy knows your plan, notes what you learn so that
          Review can bring it back, and asks before it changes a file.
        </p>
        <div className="starters">
          {STARTERS.map(([label, text]) => (
            <button key={label} type="button" disabled={starting} onClick={() => void start(text)}>
              {label}
            </button>
          ))}
        </div>
      </div>
      <Composer error={error} running={false} disabled={starting} send={start} />
    </section>
  );
}
