import { useState } from "react";
import {
  api,
  errorStatus,
  errorText,
  figureUrl,
  type AddedCard,
  type MockPart,
  type ReplyPart,
  type TutorReply,
} from "./api";
import { longDay } from "./dates";
import { Inline } from "./Markdown";
import { mockName } from "./mockTypes";
import { Rich } from "./Rich";
import { Link, navigate } from "./router";

export interface PartActions {
  answer: (change: string, allow: boolean) => Promise<void>;
  removeCard: (card: string) => Promise<void>;
}

export function Reply({ reply, actions }: { reply: TutorReply; actions: PartActions }) {
  const last = reply.parts.at(-1);
  const thinking =
    reply.state === "running" &&
    !(last?.kind === "change" && last.state === "waiting") &&
    !(last?.kind === "text" && last.text);
  return (
    <>
      {reply.parts.map((part, index) => (
        <Part key={index} part={part} actions={actions} />
      ))}
      {thinking && <p className="step thinking">Thinking</p>}
      {reply.state === "stopped" && <p className="step">Stopped</p>}
      {reply.state === "failed" && (
        <p className="inline-problem" role="alert">
          <Inline text={reply.error} />
        </p>
      )}
    </>
  );
}

function Part({ part, actions }: { part: ReplyPart; actions: PartActions }) {
  switch (part.kind) {
    case "text":
      return <Rich text={part.text} />;
    case "step":
      return <p className="step">{part.text}</p>;
    case "change":
      return <Change part={part} answer={actions.answer} />;
    case "cards":
      return <Cards cards={part.cards} remove={actions.removeCard} />;
    case "mock":
      return <MockCard part={part} />;
    case "paper":
      return (
        <div className="attachment">
          <div>
            <p className="attachment-kind">Saved to your papers</p>
            <p className="attachment-title">{part.title}</p>
            <p className="attachment-note">
              {[authors(part.authors), part.published.slice(0, 4), `${part.pages} pages`]
                .filter(Boolean)
                .join(", ")}
            </p>
          </div>
          <a
            className="button"
            href={`/api/papers/${part.slug}/pdf`}
            target="_blank"
            rel="noreferrer"
          >
            Open PDF
          </a>
        </div>
      );
    case "figure":
      return (
        <figure className="paper-figure">
          <a
            href={`/api/papers/${part.paper}/pdf#page=${part.page}`}
            target="_blank"
            rel="noreferrer"
            title="Open this page of the PDF"
          >
            <img src={figureUrl(part)} alt={part.caption || part.label} loading="lazy" />
          </a>
          <figcaption>
            <strong>{part.label}</strong>, page {part.page}
          </figcaption>
        </figure>
      );
    case "dayplan":
      return <DayPlanCard part={part} />;
    case "scorecard":
      return (
        <section className="scorecard" aria-label="Scorecard">
          <p className="score">
            <strong>{part.score}</strong>
            <span>out of 10</span>
          </p>
          <Rich text={part.summary} />
          <div className="score-lists">
            <ScoreList title="What went well" items={part.strengths} />
            <ScoreList title="Fix next" items={part.fixes} />
          </div>
          {part.better_answer && (
            <div className="better-answer">
              <h3>A strong answer</h3>
              <Rich text={part.better_answer} />
            </div>
          )}
        </section>
      );
  }
}

/** The plan the tutor saved, as it was saved; Today shows how it is going. */
function DayPlanCard({ part }: { part: Extract<ReplyPart, { kind: "dayplan" }> }) {
  const start = part.start ? `Start ${part.start}, about` : "About";
  return (
    <div className="attachment day-plan-card">
      <div>
        <p className="attachment-kind">Plan for {longDay(part.date)}</p>
        <ul>
          {part.items.map((item, index) => (
            <li key={`${String(index)}-${item.text}`}>
              <span>{item.text}</span>
              <span className="day-meta">
                {item.carried && <span className="carried">carried over</span>}
                <span>{item.minutes} min</span>
              </span>
            </li>
          ))}
        </ul>
        <p className="attachment-note">
          {start} {part.minutes} min.{part.note && ` ${part.note}`}
        </p>
      </div>
      <Link to="/" className="button">
        See it on Today
      </Link>
    </div>
  );
}

function ScoreList({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3>{title}</h3>
      <ul>
        {items.map((item) => (
          <li key={item}>
            <Rich text={item} />
          </li>
        ))}
      </ul>
    </div>
  );
}

function authors(names: string[]): string {
  if (names.length === 0) return "";
  return names.length > 2 ? `${names[0] ?? ""} and others` : names.join(" and ");
}

function Cards({ cards, remove }: { cards: AddedCard[]; remove: PartActions["removeCard"] }) {
  const kept = cards.filter((card) => !card.removed).length;
  return (
    <details className="added-cards">
      <summary>
        {kept === 0
          ? cards.length === 1
            ? "Review card removed"
            : "Review cards removed"
          : `Added ${kept === 1 ? "a review card" : `${kept} review cards`}, first review tomorrow`}
      </summary>
      <ul>
        {cards.map((card) => (
          <li key={card.id} data-removed={card.removed || undefined}>
            <div>
              <p className="lane-name">
                {card.track}
                <span>{card.topic}</span>
              </p>
              <div className="added-question">
                <Rich text={card.question} />
              </div>
              <div className="added-answer">
                <Rich text={card.answer} />
              </div>
            </div>
            {card.removed ? (
              <span className="removed">Removed</span>
            ) : (
              <button type="button" className="quiet" onClick={() => void remove(card.id)}>
                Remove
              </button>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

type ChangePart = Extract<ReplyPart, { kind: "change" }>;

function Change({ part, answer }: { part: ChangePart; answer: PartActions["answer"] }) {
  const [sent, setSent] = useState(false);
  const waiting = part.state === "waiting";
  const title = part.isNew ? `Create ${part.file}` : `Change ${part.file}`;
  const respond = (allow: boolean) => {
    setSent(true);
    void answer(part.id, allow).finally(() => {
      setSent(false);
    });
  };
  const diff = (
    <pre className="diff" tabIndex={0} aria-label="Changes">
      {part.diff.map((line, index) => (
        <span key={index} className={line.kind}>
          {line.kind === "gap" ? "..." : line.text || " "}
        </span>
      ))}
    </pre>
  );
  return (
    <div className="change" data-state={part.state}>
      {waiting ? (
        <>
          <p className="change-title">{title}?</p>
          {diff}
          <div className="change-actions">
            <button
              type="button"
              className="primary"
              disabled={sent}
              onClick={() => {
                respond(true);
              }}
            >
              {part.isNew ? "Create file" : "Save change"}
            </button>
            <button
              type="button"
              disabled={sent}
              onClick={() => {
                respond(false);
              }}
            >
              Decline
            </button>
          </div>
        </>
      ) : (
        <details>
          <summary>
            {part.state === "allowed" ? "Saved" : "Declined"}: {part.file}
          </summary>
          {diff}
        </details>
      )}
    </div>
  );
}

/** A mock interview the tutor set up, as it is now: ready, in progress, scored or deleted. */
function MockCard({ part }: { part: MockPart }) {
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const room = `/mocks/${part.id}`;
  const about = `${mockName(part.type)}, ${String(part.minutes ?? 30)} minutes`;

  const start = async () => {
    setStarting(true);
    try {
      await api.startMock(part.id);
    } catch (problem) {
      // 409: it has already started, maybe in another tab, so just go to it.
      if (errorStatus(problem) !== 409) {
        setError(errorText(problem));
        setStarting(false);
        return;
      }
    }
    navigate(room);
  };

  const [kind, note, action] = {
    ready: [
      "Mock interview ready",
      `${about}. Start now, or later from Today.`,
      <button
        key="start"
        type="button"
        className="primary"
        disabled={starting}
        onClick={() => void start()}
      >
        Start interview
      </button>,
    ],
    running: [
      "Mock interview in progress",
      about,
      <Link key="open" to={room} className="button">
        Continue
      </Link>,
    ],
    done: [
      "Mock interview done",
      `${about}. Scored ${String(part.score ?? "-")}/10.`,
      <Link key="open" to={room} className="button">
        See scorecard
      </Link>,
    ],
    deleted: ["Mock interview deleted", about, null],
  }[part.state ?? "ready"];

  return (
    <div className="attachment" data-state={part.state}>
      <div>
        <p className="attachment-kind">{kind}</p>
        <p className="attachment-title">{part.focus || part.title}</p>
        <p className="attachment-note">{note}</p>
        {error && (
          <p className="inline-problem" role="alert">
            {error}
          </p>
        )}
      </div>
      {action}
    </div>
  );
}
