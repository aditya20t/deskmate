import { useCallback, useEffect, useState } from "react";
import { api, errorText, type ReviewData, type ReviewTopic } from "./api";
import { Conversation } from "./Conversation";
import { count, onDay } from "./dates";
import { useLive } from "./live";
import { Inline } from "./Markdown";
import { Problem } from "./Problem";
import { OUTCOMES } from "./Parts";
import { TopicResults } from "./ReviewChat";
import { Link } from "./router";
import { StatePill } from "./Skills";
import { useOpenChat } from "./useOpenChat";

/** Short questions on what the learner has studied, or one review, open. */
export default function Review({ chatId }: { chatId: string }) {
  useEffect(() => {
    document.title = "Review - Deskmate";
  }, []);
  if (chatId)
    return (
      <div className="review-room">
        <Conversation key={chatId} id={chatId} home="/review" />
      </div>
    );
  return <Overview />;
}

function Overview() {
  const [data, setData] = useState<ReviewData | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      setData(await api.review());
      setError("");
    } catch (problem) {
      setError(errorText(problem));
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the request
    void load();
  }, [load]);
  useLive(() => void load());

  if (!data) {
    return error ? <Problem message={error} retry={load} /> : <p className="loading">Loading</p>;
  }
  return (
    <div className="review">
      <div className="heading">
        <h1>Review</h1>
        <p>
          Buddy asks one short question on each thing you&rsquo;ve studied, just before you would
          forget it.
        </p>
      </div>
      {error && <Problem message={error} retry={load} />}
      <TodaysReview data={data} />
      {data.learn.length > 0 && <LearnFirst learn={data.learn} />}
      {data.done.length > 0 && data.left === 0 && (
        <section aria-labelledby="done-heading">
          <h2 id="done-heading">Reviewed today</h2>
          <div className="panel">
            <TopicResults topics={data.done} />
          </div>
        </section>
      )}
    </div>
  );
}

function TodaysReview({ data }: { data: ReviewData }) {
  const { opening, error, open } = useOpenChat(() => api.startReview(), "/review");
  const { left, more, chat, done } = data;
  const problem = error && (
    <p className="inline-problem" role="alert">
      {error}
    </p>
  );
  if (left === 0) {
    return (
      <section className="panel action-panel" aria-labelledby="today-heading">
        <div className="panel-summary">
          <h2 id="today-heading">
            {done.length > 0 ? "Done for today" : "Nothing to review today"}
          </h2>
          <p>{nextNote(data)}</p>
        </div>
        {more > 0 && (
          <button type="button" disabled={opening} onClick={open}>
            {opening ? "Opening" : `Review ${more} more`}
          </button>
        )}
        {problem}
      </section>
    );
  }
  return (
    <section className="panel todays-review" aria-labelledby="today-heading">
      <div className="action-panel">
        <div className="panel-summary">
          <h2 id="today-heading">
            {count(left, "topic")}
            {chat ? " left" : ""} today
          </h2>
          <p>
            About {data.minutes} minutes.
            {data.later > 0 && ` ${count(data.later, "more topic")} can wait for another day.`}
          </p>
        </div>
        <button type="button" className="primary" disabled={opening} onClick={open}>
          {opening ? "Opening" : chat ? "Continue review" : "Start review"}
        </button>
        {problem}
      </div>
      <ul className="review-topics">
        {data.topics.map((topic) => (
          <li key={topic.key} data-verdict={topic.verdict}>
            <TopicLine topic={topic} />
          </li>
        ))}
      </ul>
    </section>
  );
}

/** A topic to review, with why it is up, or how it went once it is done. */
function TopicLine({ topic }: { topic: ReviewTopic }) {
  return (
    <>
      <p>
        <span className="topic-name">
          <Inline text={topic.name} />
        </span>
        {topic.verdict ? (
          <span className="topic-verdict">{OUTCOMES[topic.verdict]}</span>
        ) : (
          topic.state && <StatePill state={topic.state} />
        )}
        <span className="review-where">
          <Inline text={topic.where} />
        </span>
      </p>
      <p className="skill-why">
        <Inline text={(topic.verdict ? topic.note : topic.why) ?? ""} />
      </p>
    </>
  );
}

/** When the next review is, or how to get one started. */
function nextNote({ nextDue, later, done }: ReviewData) {
  if (later > 0) return `${count(later, "more topic")} can wait for another day, or go on now.`;
  if (nextDue) return `The next topic comes back ${onDay(nextDue)}.`;
  if (done.length > 0) return "Nothing else is waiting.";
  return (
    <>
      Finish something on your plan or <Link to="/buddy">study with Buddy</Link>, and questions on
      it come up here.
    </>
  );
}

/** What came up before the learner had studied it, in an interview or a review. */
function LearnFirst({ learn }: { learn: ReviewData["learn"] }) {
  return (
    <section aria-labelledby="learn-heading">
      <h2 id="learn-heading">Learn these first</h2>
      <p className="section-note">
        These came up, but you haven&rsquo;t studied them yet. Once you do, they come up in Review.
      </p>
      <ul className="panel learn-first">
        {learn.map((skill) => (
          <LearnRow key={skill.id} skill={skill} />
        ))}
      </ul>
    </section>
  );
}

function LearnRow({ skill }: { skill: ReviewData["learn"][number] }) {
  const { opening, error, open } = useOpenChat(() => api.learnSkill(skill.id), "/buddy");
  return (
    <li>
      <div>
        <p className="topic-name">
          <Inline text={skill.name} />
        </p>
        <p className="skill-why">
          <Inline text={skill.why} />
        </p>
        {error && <p className="inline-problem">{error}</p>}
      </div>
      <button type="button" disabled={opening} onClick={open}>
        {opening ? "Opening" : "Learn with Buddy"}
      </button>
    </li>
  );
}
