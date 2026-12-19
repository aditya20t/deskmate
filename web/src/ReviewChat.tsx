import { useEffect, useState } from "react";
import { api, type ReviewData, type ReviewTopic } from "./api";
import { count, onDay } from "./dates";
import { Inline } from "./Markdown";
import { plainText } from "./markup";
import { OUTCOMES } from "./Parts";
import { Link } from "./router";
import { useOpenChat } from "./useOpenChat";

/** How far a review is, pinned above its messages: a segment for each topic, and the one that
 * Buddy is asking about. */
export function ReviewProgress({ topics }: { topics: ReviewTopic[] }) {
  const now = topics.findIndex((topic) => !topic.verdict);
  const current = topics[now];
  return (
    <div className="review-progress">
      <p>
        {current ? (
          <>
            <span>
              Topic {now + 1} of {topics.length}
            </span>
            <strong>
              <Inline text={current.name} />
            </strong>
            <span className="review-where">
              <Inline text={current.where} />
            </span>
          </>
        ) : (
          <>
            <span>{count(topics.length, "topic")}</span>
            <strong>All done</strong>
          </>
        )}
      </p>
      <ol aria-label="Topics in this review">
        {topics.map((topic, index) => (
          <li
            key={topic.key}
            data-verdict={topic.verdict}
            data-current={index === now || undefined}
            title={plainText(topic.name) + (topic.verdict ? `: ${OUTCOMES[topic.verdict]}` : "")}
          >
            <span className="visually-hidden">
              <Inline text={topic.name} />: {topic.verdict ? OUTCOMES[topic.verdict] : "to do"}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}

/** Ways to ask for help with a question, each with what it says to Buddy. */
const HELP = [
  ["Hint", "Give me a hint."],
  ["Say it another way", "Can you ask that another way, in simpler words?"],
  ["More background", "Can you give me more background first, without giving the answer away?"],
  ["I don't know", "I don't know this one."],
  ["Haven't studied this", "I haven't studied this yet."],
] as const;

export function ReviewHelp({
  disabled,
  ask,
}: {
  disabled: boolean;
  ask: (text: string) => Promise<void>;
}) {
  return HELP.map(([label, text]) => (
    <button key={label} type="button" disabled={disabled} onClick={() => void ask(text)}>
      {label}
    </button>
  ));
}

/** How a finished review went, and where to go from here. */
export function ReviewEnd({ topics }: { topics: ReviewTopic[] }) {
  const finished = topics.every((topic) => topic.verdict);
  const [data, setData] = useState<ReviewData | null>(null);
  const { opening, error, open } = useOpenChat(() => api.startReview(), "/review");
  useEffect(() => {
    if (!finished) return;
    api.review().then(setData, () => undefined); // the review itself is saved either way
  }, [finished]);
  if (!finished) return null;
  return (
    <section className="panel review-end" aria-labelledby="review-end-heading">
      <h2 id="review-end-heading">Review done</h2>
      <TopicResults topics={topics} />
      <div className="review-end-actions">
        <Link to="/" className="button primary">
          Back to Today
        </Link>
        {data !== null && data.left === 0 && data.more > 0 && (
          <button type="button" disabled={opening} onClick={open}>
            Review {data.more} more
          </button>
        )}
      </div>
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

/** Reviewed topics with how each went and when it comes back. */
export function TopicResults({ topics }: { topics: ReviewTopic[] }) {
  return (
    <ul className="review-results">
      {topics.map((topic) => (
        <li key={topic.key} data-verdict={topic.verdict}>
          <span className="topic-name">
            <Inline text={topic.name} />
          </span>
          {topic.verdict && <span className="topic-verdict">{OUTCOMES[topic.verdict]}</span>}
          <span className="review-back">{topic.back ? `back ${onDay(topic.back)}` : ""}</span>
        </li>
      ))}
    </ul>
  );
}
