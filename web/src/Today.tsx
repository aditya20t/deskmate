import { useCallback, useEffect, useState } from "react";
import {
  api,
  errorText,
  type Account,
  type Lane,
  type PlanItem,
  type Resource,
  type TodayData,
} from "./api";
import { count, longDay, shortDay } from "./dates";
import { useLive } from "./live";
import { mockName } from "./mockTypes";
import { Inline } from "./Markdown";
import { Problem } from "./Problem";
import { Link, navigate } from "./router";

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
    document.title = "Today - Study App";
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the request
    void load();
  }, [load]);
  // Your files change in the tutor, an editor or another agent; show it as it happens.
  useLive(() => void load());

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
      <ReviewPanel reviews={data.reviews} newCards={data.newCards} />
      {data.mocks.length > 0 && (
        <section aria-labelledby="mocks-heading">
          <h2 id="mocks-heading">Mock interviews</h2>
          <ul className="panel mock-list">
            {data.mocks.map((mock) => (
              <li key={mock.id}>
                <Link to={`/mocks/${mock.id}`}>
                  <span className="mock-title">
                    <span className="lane-name">{mockName(mock.type)}</span>
                    <span>{mock.title}</span>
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
              <LaneRow key={lane.id} lane={lane} onChange={replaceLane} />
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

function daysLeft(days: number): string {
  return days === 0 ? "last day" : `${count(days, "day")} left`;
}

function ReviewPanel({ reviews, newCards }: { reviews: TodayData["reviews"]; newCards: number }) {
  return (
    <section className="panel review-panel" aria-labelledby="review-heading">
      <div className="review-summary">
        <h2 id="review-heading">
          {reviews.due > 0 ? `${count(reviews.due, "card")} to review` : "Reviews are done"}
        </h2>
        <p>
          {reviewNote(reviews)}
          {newCards > 0 &&
            ` The tutor added ${count(newCards, "new card")} today, first review tomorrow.`}
        </p>
      </div>
      {reviews.due > 0 && (
        <Link to="/review" className="button primary">
          Start review
        </Link>
      )}
      {reviews.problems.length > 0 && (
        <ul className="problems">
          {reviews.problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

function reviewNote({ due, oldestDays, nextDue, total }: TodayData["reviews"]): string {
  if (due > 0) {
    if (oldestDays === 0) return "All due today.";
    return `The oldest has been waiting ${count(oldestDays, "day")}.`;
  }
  if (nextDue) return `The next card is due on ${shortDay(nextDue)}.`;
  return total > 0 ? "Every card is retired." : "Your deck has no cards yet.";
}

function LaneRow({ lane, onChange }: { lane: Lane; onChange: (lane: Lane) => void }) {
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

  const study = async (item: PlanItem) => {
    setSaving(true);
    try {
      const name = [item.code, item.title].filter(Boolean).join(" ");
      const chat = await api.startChat(`Let's study ${name}.`);
      navigate(`/tutor/${chat.id}`);
    } catch (problem) {
      setError(errorText(problem));
      setSaving(false);
    }
  };

  const { next, group } = lane;
  return (
    <article className="lane" aria-label={lane.name}>
      <div className="lane-main">
        <p className="lane-name">
          {lane.name}
          {next?.code && <span>{next.code}</span>}
        </p>
        {next && (
          <>
            <h3>
              <Inline text={next.title} />
            </h3>
            {next.detail && (
              <p className="detail">
                <Inline text={next.detail} />
              </p>
            )}
            <Resources lane={lane.id} item={next} />
          </>
        )}
        {!next && !lane.problem && (
          <h3>{lane.total > 0 ? "Everything here is done" : "No checklist items yet"}</h3>
        )}
        {(lane.problem || error) && (
          <p className="inline-problem" role="alert">
            {lane.problem || error}
          </p>
        )}
      </div>
      <div className="lane-side">
        {group && <Meter done={group.done} total={group.total} label={group.name} />}
        {lane.note && <p className="note">{lane.note}</p>}
        {(next || (finished && !lane.readOnly)) && (
          <div className="lane-actions">
            {next && (
              <button type="button" disabled={saving} onClick={() => void study(next)}>
                Study this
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
          <Inline text={`[${resource.title}](${resource.url})`} />
          <span>{resourceNote(resource)}</span>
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
        <span>{label}</span>
      </p>
      <div
        className="meter"
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={done}
      >
        <span style={{ width: `${(done / total) * 100}%` }} />
      </div>
    </div>
  );
}

function Accounts() {
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setAccounts(await api.accounts());
      setError("");
    } catch (problem) {
      setError(errorText(problem));
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the request
    void load();
  }, [load]);

  const recheck = () => {
    setAccounts(null);
    void load();
  };

  return (
    <section className="accounts" aria-labelledby="accounts-heading">
      <div>
        <h2 id="accounts-heading">Tutor apps</h2>
        <p>The tutor runs on Claude Code for now. Sign-in stays inside each app.</p>
      </div>
      {error ? (
        <p className="inline-problem">{error}</p>
      ) : (
        <ul aria-busy={!accounts}>
          {accounts ? (
            accounts.map((account) => <AccountRow key={account.id} account={account} />)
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

function AccountRow({ account }: { account: Account }) {
  return (
    <li data-state={account.state}>
      <strong>{account.name}</strong>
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
