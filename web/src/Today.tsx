import { useCallback, useEffect, useState } from "react";
import {
  type Account,
  api,
  type CheckIn,
  type DayPlan,
  errorText,
  type Lane,
  type LookBack,
  type PlanItem,
  type ReviewData,
  type Resource,
  type ShortSitting,
  type TodayData,
  type TutorApp,
  type TutorApps,
} from "./api";
import { chatTime, count, longDay, onDay, shortDay, weekdayName } from "./dates";
import { useLive } from "./live";
import { mockName } from "./mockTypes";
import { Check, Inline } from "./Markdown";
import { plainText } from "./markup";
import { Problem } from "./Problem";
import { Link, navigate } from "./router";
import { useOpenChat } from "./useOpenChat";

export function Today() {
  const [data, setData] = useState<TodayData | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setData(await api.today());
      setError("");
    } catch (problem) {
      setError(errorText(problem));
    }
  }, []);

  useEffect(() => {
    document.title = "Today - Deskmate";
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the request
    void load();
  }, [load]);
  // Your files change in the tutor, an editor or another agent; show it as it happens.
  useLive(() => void load());

  // Problems solved on LeetCode in another tab show up when you come back here.
  useEffect(() => {
    let last = 0;
    const check = () => {
      if (document.visibilityState !== "visible" || Date.now() - last < 5_000) return;
      last = Date.now();
      api.checkSolved().then(
        ({ checked }) => {
          if (checked.length > 0) void load();
        },
        () => undefined, // the site being down only means nothing new to show
      );
    };
    check();
    window.addEventListener("focus", check);
    document.addEventListener("visibilitychange", check);
    return () => {
      window.removeEventListener("focus", check);
      document.removeEventListener("visibilitychange", check);
    };
  }, [load]);

  if (!data) {
    return error ? <Problem message={error} retry={load} /> : <p className="loading">Loading</p>;
  }

  const replaceLane = (lane: Lane) => {
    setData({ ...data, lanes: data.lanes.map((old) => (old.id === lane.id ? lane : old)) });
  };

  return (
    <div className="today">
      <div className="heading">
        <h1>{longDay(data.date)}</h1>
        {data.phase && (
          <p>
            {data.phase.name}, {daysLeft(data.phase.daysLeft)}
          </p>
        )}
      </div>
      {error && <Problem message={error} retry={load} />}
      <DayPanel
        check={data.checkIn}
        reviewing={data.review.chat !== ""}
        short={data.short}
        onTick={(plan) => setData({ ...data, checkIn: { ...data.checkIn, plan } })}
      />
      {data.unwrapped.length > 0 && (
        <UnwrappedPanel
          sessions={data.unwrapped}
          onSkip={(id) =>
            setData({ ...data, unwrapped: data.unwrapped.filter((session) => session.id !== id) })
          }
        />
      )}
      {data.lookBack && <LookBackPanel due={data.lookBack} />}
      <ReviewPanel
        review={data.review}
        planned={
          data.checkIn.plan?.items.some((item) => item.kind === "reviews" && !item.done) ?? false
        }
      />
      {data.mocks.length > 0 && (
        <section aria-labelledby="mocks-heading">
          <h2 id="mocks-heading">Interviews</h2>
          <ul className="panel mock-list">
            {data.mocks.map((mock) => (
              <li key={mock.id}>
                <Link to={`/interviews/${mock.id}`}>
                  <span className="mock-title">
                    <span className="lane-name">{mockName(mock.type)}</span>
                    <span>
                      <Inline text={mock.title} links={false} />
                    </span>
                  </span>
                  <span className="mock-meta">
                    {mock.state === "running"
                      ? "In progress"
                      : `${String(mock.minutes)} min, ready`}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section aria-labelledby="next-heading">
        <h2 id="next-heading">Up next</h2>
        {data.lanes.length > 0 ? (
          <div className="panel lanes">
            {data.lanes.map((lane) => (
              <LaneRow
                key={lane.id}
                lane={lane}
                onChange={replaceLane}
                folded={(data.checkIn.plan?.items.length ?? 0) > 0}
              />
            ))}
          </div>
        ) : (
          <p className="panel empty">
            Add a [[lanes]] entry to your settings to see your plan here.
          </p>
        )}
      </section>
      <Accounts />
    </div>
  );
}

/** The day's plan, or the nudge to make one, with the last seven days at a glance. */
function DayPanel({
  check,
  reviewing,
  short,
  onTick,
}: {
  check: CheckIn;
  /** Today's review is under way. */
  reviewing: boolean;
  short: ShortSitting | null;
  onTick: (plan: DayPlan) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [problem, setError] = useState("");
  const review = useOpenChat(() => api.startReview(), "/review");
  const sitting = useOpenChat(
    () => api.studyItem(short?.lane ?? "", short?.key ?? "", short?.minutes),
    "/buddy",
  );
  const error = problem || review.error || sitting.error;
  const { plan } = check;

  const talk = async () => {
    setBusy(true);
    try {
      if (plan?.chat) {
        navigate(`/buddy/${plan.chat}`);
        return;
      }
      const chat = await api.startChat(`Let's plan today, ${longDay(check.today)}.`, {
        check_in: true,
        prompted: true,
        title: `Plan for ${longDay(check.today)}`,
      });
      navigate(`/buddy/${chat.id}`);
    } catch (problem) {
      setError(errorText(problem));
      setBusy(false);
    }
  };

  // The tick shows at once; if it can't be saved, it goes back and says why.
  const tick = async (before: DayPlan, index: number, done: boolean) => {
    const items = before.items.map((item, at) => (at === index ? { ...item, done } : item));
    onTick({ ...before, items, done: items.filter((item) => item.done).length });
    setBusy(true);
    try {
      onTick(await api.tickTask(index, done));
      setError("");
    } catch (problem) {
      onTick(before);
      setError(errorText(problem));
    } finally {
      setBusy(false);
    }
  };

  // The chat an item was started in opens again, so coming back carries on where it was.
  const start = async (index: number) => {
    setBusy(true);
    try {
      const { chat } = await api.startItem(index);
      navigate(`/buddy/${chat}`);
    } catch (problem) {
      setError(errorText(problem));
      setBusy(false);
    }
  };

  const finished = plan !== null && plan.done === plan.total;
  const next = plan ? plan.items.findIndex((item) => !item.done) : -1;
  // The plan's own button already starts a short piece when that is what comes next.
  const offered = plan?.items[next]?.piece ? null : short;
  const shortButton = offered && (
    <button type="button" disabled={busy || sitting.opening} onClick={sitting.open}>
      {sitting.opening ? "Opening" : `I have ${String(offered.minutes)} minutes`}
    </button>
  );
  const shortNote = offered && (
    <p className="note day-note">
      <Inline text={pieceNote(offered)} links={false} />
    </p>
  );
  return (
    <section className="panel day-panel" aria-labelledby="day-heading">
      <div className="day-summary">
        <h2 id="day-heading">
          {plan ? (finished ? "Today's plan is done" : "Today's plan") : "Plan today"}
        </h2>
        <p>{plan ? planNote(plan) : standing(check)}</p>
      </div>
      <Week days={check.week} today={check.today} />
      {plan ? (
        <>
          <ul className="day-items">
            {plan.items.map((item, index) => (
              <li
                key={`${String(index)}-${item.text}`}
                data-done={item.done}
                data-next={index === next}
              >
                {item.kind === "task" ? (
                  <input
                    type="checkbox"
                    checked={item.done}
                    disabled={busy}
                    aria-label={plainText(item.text)}
                    onChange={(event) => void tick(plan, index, event.target.checked)}
                  />
                ) : (
                  <span
                    className="day-box"
                    role="img"
                    aria-label={item.done ? "Done" : "To do"}
                    title={
                      item.kind === "reviews"
                        ? "Ticks itself once today's review is done"
                        : "Ticks itself once it's ticked in your plan or solved"
                    }
                  >
                    {item.done && <Check />}
                  </span>
                )}
                <span className="day-text">
                  <Inline text={item.text} />
                  {item.pieces && !item.done && (
                    <>
                      {" "}
                      <span className="pieces-done">
                        {item.pieces.done} of {item.pieces.total} pieces
                      </span>
                    </>
                  )}
                  {item.carried && (
                    <>
                      {" "}
                      <span className="carried">from {weekday(item.carried, check.today)}</span>
                    </>
                  )}
                </span>
                <span className="day-meta">{item.minutes} min</span>
                {index === next && (
                  <div className="day-start">
                    {item.kind === "reviews" ? (
                      <button
                        type="button"
                        className="primary"
                        disabled={review.opening}
                        onClick={review.open}
                      >
                        {reviewing ? "Continue review" : "Start review"}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="primary"
                        disabled={busy}
                        onClick={() => void start(index)}
                      >
                        {item.chat ? "Continue" : "Start"}
                      </button>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ul>
          {plan.note && (
            <p className="note day-note">
              <Inline text={plan.note} />
            </p>
          )}
          <div className="day-actions">
            {shortButton}
            <button type="button" className="quiet" disabled={busy} onClick={() => void talk()}>
              Change plan
            </button>
          </div>
        </>
      ) : (
        <div className="day-actions">
          <button type="button" className="primary" disabled={busy} onClick={() => void talk()}>
            Plan with Buddy
          </button>
          {shortButton}
        </div>
      )}
      {shortNote}
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

/** Where the learner stands, in a sentence or two, before today is planned. */
function standing(check: CheckIn): string {
  const parts: string[] = [];
  if (check.streak >= 2) {
    parts.push(`You've studied ${String(check.streak)} days in a row.`);
  } else if (check.studiedToday) {
    parts.push("You've made a start today.");
  } else if (check.yesterday.studied) {
    parts.push("You studied yesterday.");
  } else if (check.lastStudied) {
    parts.push(`Your last study day was ${weekday(check.lastStudied, check.today)}.`);
  } else {
    parts.push("Nothing logged in the last two weeks.");
  }
  const left = check.previous?.items.filter((item) => !item.done).length ?? 0;
  if (check.previous && left > 0) {
    const day = weekday(check.previous.date, check.today);
    parts.push(`${count(left, "thing")} left from ${day}'s plan.`);
  }
  parts.push("Tell Buddy how much time you have, and it fits today to that.");
  return parts.join(" ");
}

/** What a short sitting covers: "15 minutes covers one piece of C1-K2 Masks: Padding masks." */
function pieceNote({ name, piece, minutes }: ShortSitting): string {
  return `${String(minutes)} minutes covers one piece of ${name}${piece ? `: ${piece}` : ""}.`;
}

/** "Start 9 pm, about 75 min, 1 of 3 done." Each part stays on one line. */
function planNote(plan: DayPlan): string {
  const keep = (text: string) => text.replaceAll(" ", "\u00a0");
  const parts = [
    plan.start && keep(`Start ${plan.start}`),
    keep(`about ${String(plan.minutes)} min`),
  ];
  if (plan.done < plan.total)
    parts.push(keep(`${String(plan.done)} of ${String(plan.total)} done`));
  const text = parts.filter(Boolean).join(", ");
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;
}

/** "yesterday", a weekday within the week, or a date further back. */
function weekday(iso: string, today: string): string {
  const days = Math.round((Date.parse(today) - Date.parse(iso)) / 86_400_000);
  if (days === 1) return "yesterday";
  if (days < 7) return weekdayName(iso);
  return shortDay(iso);
}

function Week({ days, today }: { days: CheckIn["week"]; today: string }) {
  const studied = days.filter((day) => day.studied).length;
  return (
    <ol className="week" aria-label={`Studied on ${String(studied)} of the last 7 days`}>
      {days.map((day) => {
        const name = weekdayName(day.date);
        const isToday = day.date === today;
        return (
          <li key={day.date} data-studied={day.studied} data-today={isToday}>
            <span
              className="week-box"
              title={`${longDay(day.date)}: ${dayState(day.studied, isToday)}`}
            >
              {day.studied && <Check />}
            </span>
            <span className="week-name" aria-hidden="true">
              {weekdayName(day.date, "narrow")}
            </span>
            <span className="visually-hidden">
              {name}: {dayState(day.studied, isToday)}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function dayState(studied: boolean, isToday: boolean): string {
  if (studied) return "studied";
  return isToday ? "nothing yet" : "nothing logged";
}

function daysLeft(days: number): string {
  return days === 0 ? "last day" : `${count(days, "day")} left`;
}

/** Sessions left without a wrap-up, so what they taught still gets saved. */
function UnwrappedPanel({
  sessions,
  onSkip,
}: {
  sessions: TodayData["unwrapped"];
  onSkip: (id: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  // Wrapping up happens in the chat, where the tutor's changes wait for approval.
  const act = async (id: string, wrap: boolean) => {
    setBusy(true);
    try {
      if (wrap) {
        await api.wrapUp(id);
        navigate(`/buddy/${id}`);
        return;
      }
      await api.skipWrapUp(id);
      onSkip(id);
      setError("");
    } catch (problem) {
      setError(errorText(problem));
    }
    setBusy(false);
  };

  return (
    <section className="panel unwrapped" aria-labelledby="unwrapped-heading">
      <div className="panel-summary">
        <h2 id="unwrapped-heading">Not wrapped up yet</h2>
        <p>Wrapping up saves what you learned for Review, a journal entry and your next step.</p>
      </div>
      <ul>
        {sessions.map((session) => (
          <li key={session.id}>
            <Link to={`/buddy/${session.id}`} className="unwrapped-title">
              <Inline text={session.title} links={false} />
            </Link>
            <time dateTime={session.updated}>{chatTime(session.updated)}</time>
            <div className="unwrapped-actions">
              <button type="button" disabled={busy} onClick={() => void act(session.id, true)}>
                Wrap up
              </button>
              <button
                type="button"
                className="quiet"
                disabled={busy}
                onClick={() => void act(session.id, false)}
              >
                Skip
              </button>
            </div>
          </li>
        ))}
      </ul>
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

/** A cycle ending, to look back at with the tutor and set the next one's pace. */
function LookBackPanel({ due }: { due: LookBack }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const open = async () => {
    setBusy(true);
    try {
      const chat =
        due.chat ||
        (
          await api.startChat(`Let's look back at ${due.name}.`, {
            look_back: true,
            prompted: true,
            title: `Look back at ${due.name}`,
          })
        ).id;
      navigate(`/buddy/${chat}`);
    } catch (problem) {
      setError(errorText(problem));
      setBusy(false);
    }
  };

  return (
    <section className="panel action-panel" aria-labelledby="look-back-heading">
      <div className="panel-summary">
        <h2 id="look-back-heading">{cycleEnd(due)}</h2>
        <p>
          Look back at it with Buddy: what worked, what slipped
          {due.next ? `, and the pace for ${due.next}.` : ", and what comes next."}
        </p>
      </div>
      <button type="button" disabled={busy} onClick={() => void open()}>
        {due.chat ? "Continue" : "Look back"}
      </button>
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

function cycleEnd({ name, daysLeft, end }: LookBack): string {
  if (daysLeft === 0) return `${name} ends today`;
  return `${name} ${daysLeft > 0 ? "ends" : "ended on"} ${weekdayName(end)}`;
}

/** Today's review, for any time. The day's plan holds the page's one main action. */
function ReviewPanel({
  review,
  planned,
}: {
  review: ReviewData;
  /** Today's plan has the review still to do, and starts it from there. */
  planned: boolean;
}) {
  const { opening, error, open } = useOpenChat(() => api.startReview(), "/review");
  const { left, chat, done } = review;
  return (
    <section className="panel action-panel" aria-labelledby="review-heading">
      <div className="panel-summary">
        <h2 id="review-heading">
          {left > 0
            ? `${count(left, "topic")} ${chat ? "left to review" : "to review"}`
            : done.length > 0
              ? "Review is done"
              : "Nothing to review"}
        </h2>
        <p>{reviewNote(review)}</p>
      </div>
      {left > 0 && !planned && (
        <button type="button" disabled={opening} onClick={open}>
          {opening ? "Opening" : chat ? "Continue review" : "Start review"}
        </button>
      )}
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

function reviewNote({ topics, left, minutes, nextDue }: ReviewData): React.ReactNode {
  if (left > 0) {
    const names = topics.filter((topic) => !topic.verdict).map((topic) => topic.name);
    return <Inline text={`About ${minutes} minutes. ${names.join("\u00a0· ")}`} />;
  }
  if (nextDue) return `The next topic comes back ${onDay(nextDue)}.`;
  return "What you finish or study with Buddy comes up here for a quick question.";
}

/**
 * A lane and its next item. Once today has a plan, the plan says what to do, so each lane folds
 * to one line that opens to show the rest.
 */
function LaneRow({
  lane,
  onChange,
  folded,
}: {
  lane: Lane;
  onChange: (lane: Lane) => void;
  folded: boolean;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [finished, setFinished] = useState("");

  const save = async (key: string, done: boolean) => {
    setSaving(true);
    try {
      onChange(await api.setDone(lane.id, key, done));
      setFinished(done ? key : "");
      setError("");
    } catch (problem) {
      setError(errorText(problem));
    } finally {
      setSaving(false);
    }
  };

  // An item carries on in the chat it was studied in, wherever that was started.
  const talk = async (open: () => Promise<string>) => {
    setSaving(true);
    try {
      navigate(`/buddy/${await open()}`);
    } catch (problem) {
      setError(errorText(problem));
      setSaving(false);
    }
  };
  const study = (item: PlanItem) => talk(async () => (await api.studyItem(lane.id, item.key)).chat);
  const planLessons = () =>
    talk(
      async () =>
        (
          await api.startChat("Let's plan a series of lessons.", {
            prompted: true,
            title: "Plan lessons",
          })
        ).id,
    );

  const { next, group } = lane;
  // A problem with the lane's file stays in view.
  const fold = folded && !lane.problem;
  const name = (
    <span className="lane-name">
      {lane.name}
      {next?.code && <span>{next.code}</span>}
    </span>
  );
  const row = (
    <article className="lane" aria-label={lane.name}>
      <div className="lane-main">
        {!fold && name}
        {next && (
          <>
            {!fold && (
              <h3>
                <Inline text={next.title} solved={next.solved} />
              </h3>
            )}
            {next.detail && (
              <p className="detail">
                <Inline text={next.detail} solved={next.solved} />
              </p>
            )}
            {next.pieces && (
              <p className="detail">
                {next.pieces.done} of {next.pieces.total} pieces done.
                {next.pieces.next && (
                  <>
                    {" "}
                    Next: <Inline text={next.pieces.next} />
                  </>
                )}
              </p>
            )}
            <Resources lane={lane.id} item={next} />
          </>
        )}
        {!next && !lane.problem && !fold && <h3>{emptyHeading(lane)}</h3>}
        {!next && !lane.problem && lane.lessons && (
          <p className="detail">Plan a series with Buddy, and the next lesson shows here.</p>
        )}
        {(lane.problem || error) && (
          <p className="inline-problem" role="alert">
            {lane.problem || error}
          </p>
        )}
      </div>
      <div className="lane-side">
        {group && <Meter done={group.done} total={group.total} label={group.name} />}
        {lane.note && (
          <p className="note">
            <Inline text={lane.note} />
          </p>
        )}
        {lane.solvedNote && (
          <p className="note solved-note">
            <Check />
            <span>{lane.solvedNote}</span>
          </p>
        )}
        {(next || lane.lessons || (finished && !lane.readOnly)) && (
          <div className="lane-actions">
            {!next && lane.lessons && (
              <button type="button" disabled={saving} onClick={() => void planLessons()}>
                Plan lessons
              </button>
            )}
            {next && (
              <button type="button" disabled={saving} onClick={() => void study(next)}>
                {next.chat ? "Continue" : "Study this"}
              </button>
            )}
            {!lane.readOnly && next && (
              <button
                type="button"
                className="quiet"
                disabled={saving}
                onClick={() => void save(next.key, true)}
              >
                Mark done
              </button>
            )}
            {finished && (
              <button
                type="button"
                className="quiet"
                disabled={saving}
                onClick={() => void save(finished, false)}
              >
                Undo
              </button>
            )}
          </div>
        )}
      </div>
    </article>
  );
  if (!fold) return row;
  return (
    <details className="lane-fold">
      <summary>
        {name}
        <span className="lane-fold-title">
          {next ? <Inline text={next.title} links={false} /> : emptyHeading(lane)}
        </span>
        {group && (
          <span className="lane-fold-count">
            {group.done} of {group.total}
          </span>
        )}
      </summary>
      {row}
    </details>
  );
}

function emptyHeading(lane: Lane): string {
  if (lane.lessons) return lane.total > 0 ? "Every lesson here is done" : "No lessons planned yet";
  return lane.total > 0 ? "Everything here is done" : "No checklist items yet";
}

function Resources({ lane, item }: { lane: string; item: NonNullable<Lane["next"]> }) {
  if (item.modules.length + item.watch.length + item.read.length === 0) return null;
  return (
    <dl className="resources">
      {item.modules.length > 0 && (
        <div>
          <dt>Notes</dt>
          <dd>
            {item.modules.map((ref) => (
              <a
                key={ref}
                href={`/api/lanes/${lane}/library/${ref}`}
                target="_blank"
                rel="noreferrer"
              >
                Module {ref}
              </a>
            ))}
          </dd>
        </div>
      )}
      <ResourceList label="Watch" resources={item.watch} />
      <ResourceList label="Read" resources={item.read} />
    </dl>
  );
}

function ResourceList({ label, resources }: { label: string; resources: Resource[] }) {
  if (resources.length === 0) return null;
  return (
    <div>
      <dt>{label}</dt>
      {resources.map((resource) => (
        <dd key={resource.url}>
          <a href={resource.url} target="_blank" rel="noreferrer">
            <Inline text={resource.title} links={false} />
          </a>
          <span>
            <Inline text={resourceNote(resource)} />
          </span>
        </dd>
      ))}
    </div>
  );
}

function resourceNote({ by, minutes, note }: Resource): string {
  return [by, minutes ? `${minutes} min` : "", note].filter(Boolean).join(", ");
}

function Meter({ done, total, label }: { done: number; total: number; label: string }) {
  return (
    <div className="meter-block">
      <p>
        <strong>
          {done} of {total}
        </strong>
        <span>
          <Inline text={label} />
        </span>
      </p>
      <div
        className="meter"
        role="progressbar"
        aria-label={plainText(label)}
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={done}
      >
        <span style={{ width: `${(done / total) * 100}%` }} />
      </div>
    </div>
  );
}

/** The AI apps, and with both signed in, the choice of which one Buddy runs on. */
function Accounts() {
  const [accounts, setAccounts] = useState<TutorApps | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const found = await api.accounts();
      // With only one app ready, the tutor runs on that one, whatever was chosen before.
      const ready = found.accounts.filter((account) => account.state === "ready");
      const only = ready.length === 1 ? ready[0] : undefined;
      if (only && only.id !== found.tutor) {
        found.tutor = (await api.chooseTutor(only.id)).tutor;
      }
      setAccounts(found);
      setError("");
    } catch (problem) {
      setError(errorText(problem));
    }
  }, []);

  // The choice shows at once; if it can't be saved, it goes back and says why.
  const choose = async (tutor: TutorApp) => {
    if (!accounts) return;
    const before = accounts;
    setAccounts({ ...accounts, tutor });
    try {
      await api.chooseTutor(tutor);
      setError("");
    } catch (problem) {
      setAccounts(before);
      setError(errorText(problem));
    }
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the request
    void load();
  }, [load]);

  const recheck = () => {
    setAccounts(null);
    void load();
  };

  const ready = accounts?.accounts.filter((account) => account.state === "ready") ?? [];
  const choosing = ready.length > 1;
  const current = accounts?.accounts.find((account) => account.id === accounts.tutor);
  let summary = "Checking which apps are signed in.";
  if (accounts) {
    const only = ready.length === 1 ? ready[0] : undefined;
    if (choosing) summary = "Choose the app Buddy runs on. Sign-in stays inside each app.";
    else if (only) summary = `Buddy runs on ${only.name}. Sign-in stays inside each app.`;
    else summary = "Install and sign in to Claude Code or Codex to use Buddy.";
  }

  return (
    <section className="accounts" aria-labelledby="accounts-heading">
      <div>
        <h2 id="accounts-heading">AI apps</h2>
        <p>{summary}</p>
      </div>
      {error ? (
        <p className="inline-problem">{error}</p>
      ) : (
        <ul aria-busy={!accounts} role={choosing ? "radiogroup" : undefined} aria-label="AI app">
          {accounts ? (
            accounts.accounts.map((account) => (
              <AccountRow
                key={account.id}
                account={account}
                chosen={choosing && account.state === "ready" ? current?.id === account.id : null}
                onChoose={() => void choose(account.id)}
              />
            ))
          ) : (
            <li className="checking">Checking</li>
          )}
        </ul>
      )}
      <button type="button" className="quiet" disabled={!accounts && !error} onClick={recheck}>
        Check again
      </button>
    </section>
  );
}

/** An app and its sign-in. ``chosen`` is null when there is no choice to make. */
function AccountRow({
  account,
  chosen,
  onChoose,
}: {
  account: Account;
  chosen: boolean | null;
  onChoose: () => void;
}) {
  return (
    <li data-state={account.state} className={chosen === null ? undefined : "choosable"}>
      {chosen === null ? (
        <strong>{account.name}</strong>
      ) : (
        <label>
          <input type="radio" name="tutor-app" checked={chosen} onChange={onChoose} />
          <strong>{account.name}</strong>
        </label>
      )}
      {account.state === "ready" && <span>Signed in</span>}
      {account.state === "signed_out" && (
        <span>
          Signed out, run <code>{account.command}</code>
        </span>
      )}
      {account.state === "missing" && (
        <span>
          Not installed,{" "}
          <a href={account.url} target="_blank" rel="noreferrer">
            see how
          </a>
        </span>
      )}
      {account.state === "unknown" && <span>Didn't respond</span>}
    </li>
  );
}
