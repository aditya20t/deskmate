import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  api,
  errorFields,
  errorText,
  type ActivityDay,
  type CodingProfile,
  type Platform,
  type ProgressData,
} from "./api";
import { chatTime, count, shortDay } from "./dates";
import { useLive } from "./live";
import { mockName } from "./mockTypes";
import { Problem } from "./Problem";
import { Link } from "./router";

const PLATFORM_NAMES: Record<Platform, string> = {
  leetcode: "LeetCode",
  codeforces: "Codeforces",
  atcoder: "AtCoder",
};

/** Each kind of activity, with how to say an amount of it. */
type Kind = [key: string, say: (amount: number) => string];

const KINDS: Kind[] = [
  ["reviews", (amount) => count(amount, "review")],
  ["tutor", (amount) => count(amount, "Buddy message")],
  ["mocks", (amount) => count(amount, "interview answer")],
  ["notes", (amount) => count(amount, "session note")],
];

const DAILY_NOUNS: Record<string, string> = {
  submissions: "submission",
  accepted: "accepted solution",
  contests: "contest",
};

export default function Progress() {
  const [data, setData] = useState<ProgressData | null>(null);
  const [coding, setCoding] = useState<CodingProfile[] | null>(null);
  const [codingError, setCodingError] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setData(await api.progress());
      setError("");
    } catch (problem) {
      setError(errorText(problem));
    }
  }, []);

  const loadCoding = useCallback(async (refresh = false) => {
    setRefreshing(true);
    try {
      setCoding((await api.coding(refresh)).profiles);
      setCodingError("");
    } catch (problem) {
      setCodingError(errorText(problem));
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    document.title = "Progress - Deskmate";
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the request
    void load();
    void loadCoding();
  }, [load, loadCoding]);
  useLive(() => void load());

  const days = useMemo(() => (data ? withCoding(data, coding ?? []) : []), [data, coding]);

  if (!data) {
    return error ? <Problem message={error} retry={load} /> : <p className="loading">Loading</p>;
  }
  const kinds: Kind[] = [
    ...KINDS,
    ...data.logs.map((log): Kind => [
      log,
      (amount) => `${amount} ${amount === 1 ? "entry" : "entries"} in ${log}`,
    ]),
    ...(coding ?? []).map((profile): Kind => {
      const noun = `${PLATFORM_NAMES[profile.platform]} ${DAILY_NOUNS[profile.dailyKind] ?? "activity"}`;
      return [profile.platform, (amount) => count(amount, noun)];
    }),
  ];
  const month = days.slice(-30);
  const monthly = kinds
    .map(([key, say]) => [key, total(month, key), say] as const)
    .filter(([, amount]) => amount > 0)
    .map(([key, amount, say]) => [key, say(amount)] as const);
  return (
    <div className="progress">
      <div className="heading">
        <h1>Progress</h1>
        <p>Everything you did, from your files, chats, interviews and coding profiles.</p>
      </div>
      <Tiles data={data} days={days} coding={coding ?? []} />
      <section aria-labelledby="activity-heading">
        <h2 id="activity-heading">Activity, last 26 weeks</h2>
        <div className="panel activity">
          <Heatmap days={days} kinds={kinds} today={data.today} />
          <div className="activity-month">
            <h3>Last 30 days</h3>
            {monthly.length === 0 ? (
              <p className="note">Nothing yet.</p>
            ) : (
              <ul>
                {monthly.map(([key, text]) => (
                  <li key={key}>{text}</li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </section>
      <div className="progress-columns">
        <section aria-labelledby="plan-heading">
          <h2 id="plan-heading">Plan</h2>
          <div className="panel bars">
            {data.lanes.length === 0 && <p className="empty">No plans in your settings yet.</p>}
            {data.lanes.map((lane) => (
              <Bar
                key={lane.name}
                label={lane.name}
                value={lane.done}
                max={lane.total}
                note={`${lane.done} of ${lane.total}`}
              />
            ))}
          </div>
        </section>
        <section aria-labelledby="deck-heading">
          <h2 id="deck-heading">Review deck</h2>
          <div className="panel bars">
            {data.reviews.boxes.map((box) => (
              <Bar
                key={box.box}
                label={box.box === "retired" ? "Retired" : `Box ${box.box}`}
                value={box.count}
                max={Math.max(1, ...data.reviews.boxes.map((other) => other.count))}
                note={String(box.count)}
              />
            ))}
            <p className="bars-note">
              Cards move up a box each time you get them right, and retire after the last box.
            </p>
          </div>
        </section>
      </div>
      <section aria-labelledby="mocks-heading">
        <h2 id="mocks-heading">Interviews</h2>
        {data.mocks.length === 0 ? (
          <p className="panel empty">
            No interviews yet. <Link to="/interviews">Set one up</Link> when you're ready.
          </p>
        ) : (
          <div className="panel bars">
            {data.mocks.map((mock) => (
              <Bar
                key={mock.id}
                label={`${mockName(mock.type)}, ${shortDay(mock.date)}`}
                value={mock.score ?? 0}
                max={10}
                note={mock.score === null ? "-" : `${mock.score}/10`}
                href={`/interviews/${mock.id}`}
              />
            ))}
          </div>
        )}
      </section>
      <section aria-labelledby="coding-heading">
        <div className="section-head">
          <h2 id="coding-heading">Coding profiles</h2>
          {coding && coding.length > 0 && !editing && (
            <div className="section-actions">
              <button
                type="button"
                className="quiet"
                onClick={() => {
                  setEditing(true);
                }}
              >
                Edit
              </button>
              <button
                type="button"
                className="quiet"
                disabled={refreshing}
                onClick={() => void loadCoding(true)}
              >
                {refreshing ? "Refreshing" : "Refresh"}
              </button>
            </div>
          )}
        </div>
        {codingError && <p className="inline-problem">{codingError}</p>}
        {coding === null ? (
          !codingError && <p className="loading">Loading profiles</p>
        ) : coding.length === 0 || editing ? (
          <ProfileForm
            saved={coding}
            cancel={
              coding.length > 0
                ? () => {
                    setEditing(false);
                  }
                : undefined
            }
            done={(profiles) => {
              setCoding(profiles);
              setEditing(false);
            }}
          />
        ) : (
          <div className="profiles">
            {coding.map((profile) => (
              <ProfileCard key={profile.platform} profile={profile} />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

function withCoding(data: ProgressData, coding: CodingProfile[]): ActivityDay[] {
  return data.days.map((day) => {
    const merged: ActivityDay = { ...day };
    for (const profile of coding) merged[profile.platform] = profile.daily[day.date] ?? 0;
    return merged;
  });
}

function dayTotal(day: ActivityDay): number {
  return Object.entries(day).reduce(
    (sum, [key, value]) => (key === "date" || typeof value !== "number" ? sum : sum + value),
    0,
  );
}

function total(days: ActivityDay[], key: string): number {
  return days.reduce(
    (sum, day) => sum + (typeof day[key] === "number" ? (day[key] as number) : 0),
    0,
  );
}

/** Days in a row with any study, counting today only once something happened. */
function streak(days: ActivityDay[]): number {
  let index = days.length - 1;
  if (index >= 0 && dayTotal(days[index] as ActivityDay) === 0) index--;
  let run = 0;
  while (index >= 0 && dayTotal(days[index] as ActivityDay) > 0) {
    run++;
    index--;
  }
  return run;
}

function Tiles({
  data,
  days,
  coding,
}: {
  data: ProgressData;
  days: ActivityDay[];
  coding: CodingProfile[];
}) {
  const active30 = days.slice(-30).filter((day) => dayTotal(day) > 0).length;
  const { right30, missed30 } = data.reviews;
  const rated = right30 + missed30;
  const lastMock = data.mocks[0];
  const leetcode = coding.find(
    (profile) => profile.platform === "leetcode" && profile.solved !== null,
  );
  const codeforces = coding.find(
    (profile) => profile.platform === "codeforces" && profile.rating !== null,
  );
  const tiles: [string, string, string][] = [
    ["Streak", count(streak(days), "day"), "in a row"],
    ["Active days", `${active30} of 30`, "last 30 days"],
    [
      "Reviews",
      String(rated),
      rated ? `${Math.round((right30 / rated) * 100)}% right` : "last 30 days",
    ],
    [
      "Interviews",
      String(data.mocks.length),
      lastMock?.score != null ? `last scored ${lastMock.score}/10` : "done so far",
    ],
  ];
  if (leetcode) tiles.push(["LeetCode", String(leetcode.solved), "solved"]);
  if (codeforces)
    tiles.push(["Codeforces", String(codeforces.rating), codeforces.rank ?? "rating"]);
  return (
    <dl className="tiles">
      {tiles.map(([label, value, note]) => (
        <div key={label} className="panel tile">
          <dt>{label}</dt>
          <dd>
            <strong>{value}</strong>
            <span>{note}</span>
          </dd>
        </div>
      ))}
    </dl>
  );
}

interface HeatmapProps {
  days: ActivityDay[];
  kinds: Kind[];
  today: string;
}

function Heatmap({ days, kinds, today }: HeatmapProps) {
  const [hover, setHover] = useState<{ day: ActivityDay; x: number; y: number } | null>(null);
  const totals = days.map(dayTotal);
  const top = Math.max(1, ...totals);
  // Four steps above zero, so one busy day doesn't wash out the rest.
  const level = (amount: number) => (amount === 0 ? 0 : Math.min(4, Math.ceil((amount / top) * 4)));
  const weeks: ActivityDay[][] = [];
  days.forEach((day, index) => {
    if (index % 7 === 0) weeks.push([]);
    weeks.at(-1)?.push(day);
  });
  const active = totals.filter(Boolean).length;
  return (
    <div className="heatmap-wrap">
      <div
        className="heatmap"
        role="img"
        aria-label={`Study activity over 26 weeks: ${active} active days.`}
        onMouseLeave={() => {
          setHover(null);
        }}
      >
        <div className="heatmap-days" aria-hidden="true">
          <span>Mon</span>
          <span />
          <span>Wed</span>
          <span />
          <span>Fri</span>
          <span />
          <span />
        </div>
        {weeks.map((week) => (
          <div key={week[0]?.date} className="heatmap-week">
            {week.map((day) => (
              <span
                key={day.date}
                className="heat"
                data-level={level(dayTotal(day))}
                data-today={day.date === today || undefined}
                onMouseEnter={(event) => {
                  const box = event.currentTarget.getBoundingClientRect();
                  setHover({ day, x: box.left + box.width / 2, y: box.top });
                }}
              />
            ))}
          </div>
        ))}
      </div>
      <div className="heatmap-legend" aria-hidden="true">
        Less
        {[0, 1, 2, 3, 4].map((step) => (
          <span key={step} className="heat" data-level={step} />
        ))}
        More
      </div>
      {hover && (
        <div className="tooltip" style={{ left: hover.x, top: hover.y }} role="tooltip">
          <strong>{shortDay(hover.day.date)}</strong>
          {dayTotal(hover.day) === 0 ? (
            <span>No study logged</span>
          ) : (
            kinds
              .filter(([key]) => (hover.day[key] as number) > 0)
              .map(([key, say]) => <span key={key}>{say(hover.day[key] as number)}</span>)
          )}
        </div>
      )}
    </div>
  );
}

interface BarProps {
  label: string;
  value: number;
  max: number;
  note: string;
  href?: string;
}

function Bar({ label, value, max, note, href }: BarProps) {
  const name = href ? <Link to={href}>{label}</Link> : label;
  return (
    <div className="bar-row">
      <span className="bar-label">{name}</span>
      <span className="bar-track" aria-hidden="true">
        <span style={{ width: `${max ? (value / max) * 100 : 0}%` }} />
      </span>
      <span className="bar-value">{note}</span>
    </div>
  );
}

const PLATFORMS = Object.keys(PLATFORM_NAMES) as Platform[];

interface ProfileFormProps {
  saved: CodingProfile[];
  /** Close the form without saving; none when there is nothing to go back to. */
  cancel?: () => void;
  done: (profiles: CodingProfile[]) => void;
}

/** Add, change or take away coding profiles. Each new username is looked up on its site. */
function ProfileForm({ saved, cancel, done }: ProfileFormProps) {
  const [handles, setHandles] = useState(() =>
    Object.fromEntries(
      PLATFORMS.map((platform) => [
        platform,
        saved.find((profile) => profile.platform === platform)?.handle ?? "",
      ]),
    ),
  );
  const [saving, setSaving] = useState(false);
  const [problems, setProblems] = useState<Record<string, string>>({});
  const [error, setError] = useState("");

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    try {
      done((await api.saveCoding(handles)).profiles);
    } catch (problem) {
      const fields = errorFields(problem);
      setProblems(fields);
      setError(Object.keys(fields).length ? "" : errorText(problem));
      setSaving(false);
    }
  };

  return (
    <form className="panel profile-form" onSubmit={(event) => void save(event)}>
      <p>
        {cancel
          ? "Clear a box to take that profile away."
          : "Add your public profiles to see your solves, ratings and contests here. Each one is optional, and there is no sign-in."}
      </p>
      <div className="profile-fields">
        {PLATFORMS.map((platform, index) => (
          <label key={platform} className="field">
            <span>{PLATFORM_NAMES[platform]}</span>
            <input
              value={handles[platform]}
              maxLength={300}
              placeholder="Username or profile link"
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              // Edit opens this form, so typing can start at once.
              autoFocus={Boolean(cancel) && index === 0}
              aria-invalid={platform in problems}
              aria-describedby={platform in problems ? `${platform}-problem` : undefined}
              onChange={(event) => {
                setHandles({ ...handles, [platform]: event.target.value });
              }}
            />
            {problems[platform] && (
              <small id={`${platform}-problem`} className="inline-problem">
                {problems[platform]}
              </small>
            )}
          </label>
        ))}
      </div>
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
      <div className="form-actions">
        <button type="submit" className="primary" disabled={saving}>
          {saving ? "Checking" : "Save"}
        </button>
        {cancel && (
          <button type="button" className="quiet" disabled={saving} onClick={cancel}>
            Cancel
          </button>
        )}
        <p className="note">Or tell Buddy your usernames in any chat.</p>
      </div>
    </form>
  );
}

function ProfileCard({ profile }: { profile: CodingProfile }) {
  const name = PLATFORM_NAMES[profile.platform];
  const facts: [string, string][] = [];
  if (profile.solved !== null) facts.push(["Solved", String(profile.solved)]);
  if (profile.rating !== null) facts.push(["Rating", String(profile.rating)]);
  if (profile.maxRating !== null && profile.maxRating !== profile.rating)
    facts.push(["Best", String(profile.maxRating)]);
  if (profile.contests) facts.push(["Contests", String(profile.contests)]);
  const breakdown = Object.entries(profile.breakdown);
  return (
    <article className="panel profile" aria-label={name}>
      <div className="profile-head">
        <h3>
          <a href={profile.url} target="_blank" rel="noreferrer">
            {name}
          </a>
        </h3>
        <span>{profile.rank ? `${profile.handle}, ${profile.rank}` : profile.handle}</span>
      </div>
      {!profile.ok && !profile.stale ? (
        <p className="inline-problem">{profile.error}</p>
      ) : (
        <>
          {facts.length === 0 && profile.ratingHistory.length === 0 && (
            <p className="note">No rated contests yet.</p>
          )}
          <dl className="facts">
            {facts.map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          {breakdown.length > 0 && (
            <p className="breakdown">
              {breakdown.map(([level, amount]) => `${amount} ${level.toLowerCase()}`).join(", ")}
            </p>
          )}
          <RatingLine history={profile.ratingHistory} />
          {profile.recent.length > 0 && (
            <details className="recent">
              <summary>Recently solved</summary>
              <ul>
                {profile.recent.map((problem) => (
                  <li key={problem.url}>
                    <a href={problem.url} target="_blank" rel="noreferrer">
                      {problem.title}
                    </a>
                    <span>{shortDay(problem.date)}</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
          {profile.stale && (
            <p className="note">
              Couldn't refresh: showing data from {chatTime(profile.fetchedAt)}.
            </p>
          )}
        </>
      )}
    </article>
  );
}

/** Contest rating over time, one series, so no legend; each point names its contest on hover. */
function RatingLine({ history }: { history: CodingProfile["ratingHistory"] }) {
  if (history.length < 2) return null;
  const width = 280;
  const height = 64;
  const pad = 6;
  const ratings = history.map((point) => point.rating);
  const dense = history.length > 24;
  const low = Math.min(...ratings);
  const high = Math.max(...ratings);
  const x = (index: number) => pad + (index / (history.length - 1)) * (width - pad * 2);
  const y = (rating: number) =>
    height - pad - ((rating - low) / Math.max(1, high - low)) * (height - pad * 2);
  const path = history
    .map(
      (point, index) => `${index ? "L" : "M"}${x(index).toFixed(1)},${y(point.rating).toFixed(1)}`,
    )
    .join("");
  return (
    <svg
      className="rating-line"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={`Rating from ${ratings[0]} to ${ratings.at(-1)} over ${history.length} contests`}
    >
      <path d={path} />
      {history.map((point, index) => (
        <circle
          key={`${point.date}-${index}`}
          // With many contests, dots would crowd the line: show the latest, keep the rest for hover.
          className={dense && index < history.length - 1 ? "hit" : undefined}
          cx={x(index)}
          cy={y(point.rating)}
          r="4"
        >
          <title>{`${point.contest}, ${shortDay(point.date)}: ${point.rating}`}</title>
        </circle>
      ))}
    </svg>
  );
}
