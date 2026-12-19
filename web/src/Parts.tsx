import { useState } from "react";
import {
  figureUrl,
  type MockPart,
  type Outcome,
  type ReplyPart,
  type ReviewTopic,
  type Scorecard,
  type TopicResult,
  type TutorReply,
} from "./api";
import { count, longDay, onDay } from "./dates";
import { Inline, Rich } from "./Markdown";
import { mockName } from "./mockTypes";
import { Link } from "./router";

export interface PartActions {
  answer: (change: string, allow: boolean) => Promise<void>;
}

export function Reply({ reply, actions }: { reply: TutorReply; actions: PartActions }) {
  const last = reply.parts.at(-1);
  const thinking =
    reply.state === "running" &&
    !(last?.kind === "change" && last.state === "waiting") &&
    !(last?.kind === "text" && last.text);
  const groups = stepRuns(reply.parts);
  return (
    <>
      {groups.map((group, index) =>
        Array.isArray(group) ? (
          <Steps
            key={index}
            steps={group}
            live={reply.state === "running" && index === groups.length - 1}
          />
        ) : (
          <Part
            key={index}
            part={group}
            actions={actions}
            live={reply.state === "running" && index === groups.length - 1}
          />
        ),
      )}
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

/** The parts in order, with each run of two or more steps in a row gathered into a list of their
 * lines. */
function stepRuns(parts: ReplyPart[]): (ReplyPart | string[])[] {
  const groups: (ReplyPart | string[])[] = [];
  parts.forEach((part, index) => {
    const last = groups.at(-1);
    if (part.kind !== "step") groups.push(part);
    else if (Array.isArray(last)) last.push(part.text);
    else if (parts[index + 1]?.kind === "step") groups.push([part.text]);
    else groups.push(part);
  });
  return groups;
}

/** A run of steps as one line that opens to the full list. While the tutor is still working,
 * the line is its latest step; after, a count of what it did, such as "Searched the web 8 times". */
function Steps({ steps, live }: { steps: string[]; live: boolean }) {
  return (
    <details className="steps">
      <summary>
        <Inline text={live ? (steps.at(-1) ?? "") : stepsDone(steps)} links={false} />
      </summary>
      <ol>
        {steps.map((step, index) => (
          <li key={index}>
            <Inline text={step} />
          </li>
        ))}
      </ol>
    </details>
  );
}

type StepKind = [RegExp, (count: number, first: string) => string];

// The steps the server writes (see Turn.step in tutor.py), each kind counted in a phrase.
const STEP_KINDS: StepKind[] = [
  [/^Searched the web for /, (n) => `searched the web${times(n)}`],
  [/^Read /, (n, first) => (n === 1 ? lowerFirst(first) : `read ${n} files`)],
  [/^Looked through /, (n) => `looked through your files${times(n)}`],
  [/^Changed /, (n, first) => (n === 1 ? lowerFirst(first) : `changed ${n} files`)],
  [/^Saving the paper/, () => "saved the paper"],
  [/^Finished piece /, (n, first) => (n === 1 ? lowerFirst(first) : `finished ${n} pieces`)],
  [/^Updated your coding profiles/, () => "updated your coding profiles"],
  [
    /^Noted on your skill map/,
    (n) => (n === 1 ? "noted a skill on your skill map" : `noted ${n} skills on your skill map`),
  ],
  [
    /^Skipped /,
    (n) => (n === 1 ? "skipped a file that isn't shared" : `skipped ${n} files that aren't shared`),
  ],
];
const OTHER: StepKind = [/^/, (n) => (n === 1 ? "one other step" : `${n} other steps`)];

function stepsDone(steps: string[]): string {
  const counts = new Map<StepKind, { count: number; first: string }>();
  for (const step of steps) {
    const kind = STEP_KINDS.find(([pattern]) => pattern.test(step)) ?? OTHER;
    const seen = counts.get(kind);
    if (seen) seen.count += 1;
    else counts.set(kind, { count: 1, first: step });
  }
  if (counts.size === 1 && counts.has(OTHER)) return `${steps.length} steps`;
  const phrases = [...counts].map(([[, phrase], { count, first }]) => phrase(count, first));
  const last = phrases.pop() ?? "";
  const line = phrases.length ? `${phrases.join(", ")} and ${last}` : last;
  return line.charAt(0).toUpperCase() + line.slice(1);
}

function times(count: number): string {
  return count === 1 ? "" : count === 2 ? " twice" : ` ${count} times`;
}

function lowerFirst(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1);
}

function Part({
  part,
  actions,
  live,
}: {
  part: ReplyPart;
  actions: PartActions;
  /** Still being written. */
  live: boolean;
}) {
  switch (part.kind) {
    case "text":
      return <Rich text={part.text} live={live} />;
    case "step":
      return (
        <p className="step">
          <Inline text={part.text} />
        </p>
      );
    case "change":
      return <Change part={part} answer={actions.answer} />;
    case "reviewed":
      return <Reviewed topic={part} />;
    case "pieces":
      return <PiecesCard pieces={part.pieces} />;
    case "mock":
      return <MockCard part={part} />;
    case "paper":
      return (
        <div className="attachment">
          <div>
            <p className="attachment-kind">Saved to your papers</p>
            <p className="attachment-title">
              <Inline text={part.title} />
            </p>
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
      return <ScorecardView card={part} />;
  }
}

/** An interview's scorecard, with how each topic went when the interviewer kept notes. */
export function ScorecardView({ card, results }: { card: Scorecard; results?: TopicResult[] }) {
  return (
    <section className="scorecard" aria-label="Scorecard">
      <p className="score">
        <strong>{card.score}</strong>
        <span>out of 10</span>
      </p>
      <Rich text={card.summary} />
      {results && results.length > 0 && (
        <div className="topic-results">
          <h3>Topic by topic</h3>
          <ul>
            {results.map((result) => (
              <li key={result.topic} data-verdict={result.verdict}>
                <span className="topic-verdict">{OUTCOMES[result.verdict]}</span>
                <div>
                  <p className="topic-name">
                    <Inline text={result.topic} />
                  </p>
                  <Rich text={result.note} />
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="score-lists">
        <ScoreList title="What went well" items={card.strengths} />
        <ScoreList title="Fix next" items={card.fixes} />
      </div>
      {card.better_answer && (
        <div className="better-answer">
          <h3>A strong answer</h3>
          <Rich text={card.better_answer} />
        </div>
      )}
    </section>
  );
}

/** How a topic went, in a word or two. */
export const OUTCOMES: Record<Outcome, string> = {
  strong: "Strong",
  shaky: "Shaky",
  gap: "Gap",
  skipped: "Another day",
  unstudied: "To learn first",
  dropped: "Left out",
};

/** A topic of a review, finished: how it went, and when it comes back. */
function Reviewed({ topic }: { topic: ReviewTopic }) {
  if (!topic.verdict) return null;
  return (
    <div className="reviewed" data-verdict={topic.verdict}>
      <p>
        <span className="topic-verdict">{OUTCOMES[topic.verdict]}</span>
        <span className="topic-name">
          <Inline text={topic.name} />
        </span>
        {topic.back && <span className="reviewed-back">back {onDay(topic.back)}</span>}
      </p>
      {topic.note && <Rich text={topic.note} />}
    </div>
  );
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
              <span>
                <Inline text={item.text} />
              </span>
              <span className="day-meta">
                {item.carried && <span className="carried">carried over</span>}
                <span>{item.minutes} min</span>
              </span>
            </li>
          ))}
        </ul>
        <p className="attachment-note">
          {start} {part.minutes} min. <Inline text={part.note} />
        </p>
      </div>
      <Link to="/" className="button">
        See it on Today
      </Link>
    </div>
  );
}

/** How Buddy split a plan item; Today shows how far it is. */
function PiecesCard({ pieces }: { pieces: string[] }) {
  return (
    <div className="attachment pieces-card">
      <div>
        <p className="attachment-kind">Split into {count(pieces.length, "piece")}</p>
        <ol>
          {pieces.map((piece) => (
            <li key={piece}>
              <Inline text={piece} />
            </li>
          ))}
        </ol>
        <p className="attachment-note">10 to 15 minutes each. Stop after any of them.</p>
      </div>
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

/** An interview the tutor set up, as it is now: ready, in progress, scored or deleted. */
function MockCard({ part }: { part: MockPart }) {
  const room = `/interviews/${part.id}`;
  const about = `${mockName(part.type)}, ${String(part.minutes ?? 30)} minutes`;

  const [kind, note, action] = {
    ready: [
      "Interview ready",
      `${about}. Start now, or later from Today.`,
      <Link key="open" to={room} className="button primary">
        Go to the interview
      </Link>,
    ],
    running: [
      "Interview in progress",
      about,
      <Link key="open" to={room} className="button">
        Continue
      </Link>,
    ],
    done: [
      "Interview done",
      `${about}. Scored ${String(part.score ?? "-")}/10.`,
      <Link key="open" to={room} className="button">
        See how it went
      </Link>,
    ],
    deleted: ["Interview deleted", about, null],
  }[part.state ?? "ready"];

  return (
    <div className="attachment" data-state={part.state}>
      <div>
        <p className="attachment-kind">{kind}</p>
        <p className="attachment-title">
          <Inline text={part.focus || part.title} />
        </p>
        <p className="attachment-note">{note}</p>
      </div>
      {action}
    </div>
  );
}
