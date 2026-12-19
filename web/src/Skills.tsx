import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  errorText,
  type Skill,
  type SkillArea,
  type SkillChange,
  type SkillEvidence,
  type SkillGroup,
  type SkillMap,
  type SkillState,
  type SkillUnit,
  type UnitState,
} from "./api";
import { count, shortDay } from "./dates";
import { useLive } from "./live";
import { Inline } from "./Markdown";
import { plainText } from "./markup";
import { Link } from "./router";
import { useOpenChat } from "./useOpenChat";

/** Each state, from known well to not started, as the legend shows them. */
const STATES: { state: UnitState; name: string }[] = [
  { state: "solid", name: "Solid" },
  { state: "fading", name: "Fading" },
  { state: "shaky", name: "Shaky" },
  { state: "gap", name: "Gap" },
  { state: "new", name: "Not checked" },
  { state: "none", name: "Not started" },
];
const STATE_NAMES = Object.fromEntries(STATES.map(({ state, name }) => [state, name])) as Record<
  UnitState,
  string
>;
const RANK: Record<SkillState, number> = { gap: 0, shaky: 1, new: 2, fading: 3, solid: 4 };

function verdictName(evidence: SkillEvidence): string {
  return { strong: "Strong", shaky: "Shaky", gap: "Gap", studied: "Studied" }[evidence.verdict];
}

/** The skill map: the plan unit by unit, and how well each skill in it is known. */
export function Skills() {
  const [map, setMap] = useState<SkillMap | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setMap(await api.skills());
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

  return (
    <section aria-labelledby="skills-heading" className="skills">
      <h2 id="skills-heading">Skills</h2>
      {error && <p className="inline-problem">{error}</p>}
      {map === null ? (
        !error && <p className="loading">Loading skills</p>
      ) : (
        <SkillMapView map={map} />
      )}
    </section>
  );
}

function SkillMapView({ map }: { map: SkillMap }) {
  const skills = useMemo(() => new Map(map.skills.map((skill) => [skill.id, skill])), [map.skills]);
  const [open, setOpen] = useState<string | null>(null);
  const toggle = (key: string) => {
    setOpen(open === key ? null : key);
  };
  return (
    <>
      <NextUp map={map} skills={skills} />
      {map.areas.length > 0 && (
        <ul className="skill-legend" aria-label="What the colours mean">
          {STATES.map(({ state, name }) => (
            <li key={state} data-state={state}>
              <span className="swatch" aria-hidden="true" />
              {name}
            </li>
          ))}
        </ul>
      )}
      {map.areas.map((area) => (
        <AreaMap key={area.name} area={area} skills={skills} open={open} toggle={toggle} />
      ))}
    </>
  );
}

/** Today's review, and what changed this week. */
function NextUp({ map, skills }: { map: SkillMap; skills: Map<string, Skill> }) {
  const { review } = map;
  const { opening, error, open } = useOpenChat(() => api.startReview(), "/review");
  const waiting = review.topics.filter((topic) => !topic.verdict);
  return (
    <div className="panel next-up">
      <div className="next-main">
        <h3>Next up</h3>
        {waiting.length === 0 ? (
          <p className="next-title">
            {review.done.length > 0
              ? "Today's review is done."
              : map.skills.some((skill) => skill.checks > 0)
                ? "Nothing to review today. What you've studied holds up."
                : "Nothing checked yet. Study with Buddy, and how you do shows up here."}
          </p>
        ) : (
          <>
            <p className="next-title">
              Review {count(waiting.length, "topic")}, about {review.minutes} minutes
            </p>
            <ul className="next-skills">
              {waiting.map((topic) => (
                <li key={topic.key}>
                  <span className="skill-name">
                    <Inline text={topic.name} />
                  </span>
                  {topic.state && <StatePill state={topic.state} />}
                  <p className="skill-why">
                    <Inline text={topic.why ?? ""} />
                  </p>
                </li>
              ))}
            </ul>
            <div className="next-action">
              <button type="button" className="primary" disabled={opening} onClick={open}>
                {opening ? "Opening" : review.chat ? "Continue review" : "Start review"}
              </button>
              <p className="note">One short question on each, from what you studied.</p>
            </div>
            {error && <p className="inline-problem">{error}</p>}
          </>
        )}
      </div>
      <Week changes={map.week} skills={skills} />
    </div>
  );
}

/** Skills that got stronger, started fading or turned out weak in the last seven days. */
function Week({ changes, skills }: { changes: SkillChange[]; skills: Map<string, Skill> }) {
  const named = (list: SkillChange[]) =>
    list.map((change) => skills.get(change.id)?.name ?? "").join(", ");
  const stronger = changes.filter((change) => change.to === "solid");
  const fading = changes.filter((change) => change.to === "fading");
  const weak = changes.filter((change) => change.to === "gap" || change.to === "shaky");
  const lines = [
    { key: "stronger", list: stronger, say: `${count(stronger.length, "skill")} got solid` },
    { key: "fading", list: fading, say: `${fading.length} started fading` },
    { key: "weak", list: weak, say: `${weak.length} turned out weak` },
  ].filter(({ list }) => list.length > 0);
  return (
    <div className="skill-week">
      <h3>This week</h3>
      {lines.length === 0 ? (
        <p className="note">No changes yet this week.</p>
      ) : (
        <ul>
          {lines.map(({ key, list, say }) => (
            <li key={key} data-change={key}>
              <span className="change-mark" aria-hidden="true" />
              <div>
                <p>{say}</p>
                <p className="change-names">
                  <Inline text={named(list)} />
                </p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

interface AreaMapProps {
  area: SkillArea;
  skills: Map<string, Skill>;
  open: string | null;
  toggle: (key: string) => void;
}

/** A run of groups to show together: in play, or not started and folded into one line. */
type Run = { kind: "shown"; group: SkillGroup } | { kind: "folded"; groups: SkillGroup[] };

/** One lane of the plan, group by group in the plan's order. Groups with nothing started fold
 * into one line, except the group the plan goes on with next. */
function AreaMap({ area, skills, open, toggle }: AreaMapProps) {
  const all = area.groups.flatMap((group) => group.units);
  const started = all.filter((unit) => unit.state !== "none").length;
  const solid = all.filter((unit) => unit.state === "solid").length;
  const inPlan = area.lane !== null;
  const named = area.groups.length > 1 || !inPlan;
  const current = area.groups.findIndex((group) => group.units.some((unit) => !unit.done));
  const runs: Run[] = [];
  area.groups.forEach((group, index) => {
    const quiet = group.units.every((unit) => unit.state === "none") && index !== current;
    const last = runs.at(-1);
    if (!quiet || !named) runs.push({ kind: "shown", group });
    else if (last?.kind === "folded") last.groups.push(group);
    else runs.push({ kind: "folded", groups: [group] });
  });
  const groupProps = { area, skills, open, toggle, named };
  return (
    <div className="skill-map-area" data-subjects={inPlan ? undefined : ""}>
      <div className="area-head">
        <h3>{area.name}</h3>
        <p>
          {inPlan
            ? `${started} of ${count(all.length, "item")} started, ${solid} solid`
            : `${count(all.length, "skill")}, ${solid} solid`}
        </p>
      </div>
      {runs.map((run) =>
        run.kind === "shown" ? (
          <GroupTiles key={run.group.name} group={run.group} {...groupProps} />
        ) : (
          <Folded key={run.groups[0]?.name} groups={run.groups} {...groupProps} />
        ),
      )}
    </div>
  );
}

interface GroupProps {
  area: SkillArea;
  skills: Map<string, Skill>;
  open: string | null;
  toggle: (key: string) => void;
  /** Whether groups show their names: not when a lane has only one. */
  named: boolean;
}

/** Groups not started yet, as one line that opens to their tiles. */
function Folded({ groups, ...props }: GroupProps & { groups: SkillGroup[] }) {
  const units = groups.flatMap((group) => group.units);
  const holds = units.some((unit) => unit.key === props.open);
  return (
    <details className="folded" open={holds || undefined}>
      <summary>
        <span className="folded-text">
          <span className="folded-count">
            {groups.length === 1
              ? `${count(units.length, "item")}, not started`
              : `${groups.length} groups, ${count(units.length, "item")}, not started`}
          </span>
          <span className="folded-names">
            <Inline text={groups.map((group) => group.name).join("\u00a0· ")} links={false} />
          </span>
        </span>
        <span className="folded-squares" aria-hidden="true">
          {units.map((unit) => (
            <i key={unit.key} />
          ))}
        </span>
      </summary>
      {groups.map((group) => (
        <GroupTiles key={group.name} group={group} {...props} />
      ))}
    </details>
  );
}

/** A group's units as tiles in plan order, and the tile that is open. */
function GroupTiles({
  group,
  area,
  skills,
  open,
  toggle,
  named,
}: GroupProps & { group: SkillGroup }) {
  const started = group.units.filter((unit) => unit.state !== "none").length;
  const opened = group.units.find((unit) => unit.key === open);
  const detail = `unit-detail-${area.name}-${group.name}`.replace(/\W+/g, "-");
  return (
    <div className="skill-group">
      {named && (
        <div className="group-head">
          <h4>
            <Inline text={group.name} />
          </h4>
          {area.lane !== null && <p>{`${started} of ${group.units.length} started`}</p>}
        </div>
      )}
      <div className="unit-grid">
        {group.units.map((unit) => (
          <UnitTile
            key={unit.key}
            unit={unit}
            skills={unit.skills.flatMap((id) => skills.get(id) ?? [])}
            open={unit.key === open}
            controls={detail}
            toggle={() => {
              toggle(unit.key);
            }}
          />
        ))}
      </div>
      {opened && (
        <UnitDetail
          id={detail}
          unit={opened}
          skills={opened.skills.flatMap((id) => skills.get(id) ?? [])}
          heading={named ? "h5" : "h4"}
          close={() => {
            toggle(opened.key);
          }}
        />
      )}
    </div>
  );
}

interface UnitTileProps {
  unit: SkillUnit;
  skills: Skill[];
  open: boolean;
  controls: string;
  toggle: () => void;
}

function UnitTile({ unit, skills, open, controls, toggle }: UnitTileProps) {
  return (
    <button
      type="button"
      className="unit"
      data-state={unit.state}
      aria-expanded={open}
      aria-controls={controls}
      onClick={toggle}
    >
      {(unit.code || unit.done) && (
        <span className="unit-code">
          {unit.code}
          {unit.done && <span className="unit-done">Done</span>}
        </span>
      )}
      <span className="unit-title">
        <Inline text={unit.title} links={false} />
      </span>
      <span className="unit-foot">
        <span className="unit-state">{STATE_NAMES[unit.state]}</span>
        {skills.length > 1 && (
          <span className="unit-dots" aria-hidden="true">
            {skills.map((skill) => (
              <i key={skill.id} data-state={skill.state} />
            ))}
          </span>
        )}
      </span>
    </button>
  );
}

interface UnitDetailProps {
  id: string;
  unit: SkillUnit;
  skills: Skill[];
  heading: "h4" | "h5";
  close: () => void;
}

function UnitDetail({ id, unit, skills, heading: Heading, close }: UnitDetailProps) {
  const sorted = [...skills].sort((a, b) => RANK[a.state] - RANK[b.state]);
  return (
    <div className="panel unit-detail" id={id} role="region" aria-label={plainText(unit.title)}>
      <div className="unit-detail-head">
        <div>
          {unit.code && <p className="unit-code">{unit.code}</p>}
          <Heading>
            <Inline text={unit.title} />
          </Heading>
          {unit.done !== null && (
            <p className="note">{unit.done ? "Done in your plan" : "Not done in your plan yet"}</p>
          )}
        </div>
        <button type="button" className="quiet" onClick={close}>
          Close
        </button>
      </div>
      {sorted.length === 0 ? (
        <p className="skill-why">
          {unit.state === "none"
            ? "Not started yet. Study it with Buddy, and how you do shows up here."
            : unit.done
              ? "Done, but never checked. Buddy can check it with one short question."
              : "Studied with Buddy, but not checked yet."}
        </p>
      ) : (
        <ul className="unit-skills">
          {sorted.map((skill) => (
            <li key={skill.id}>
              <SkillRow skill={skill} />
            </li>
          ))}
        </ul>
      )}
      <UnitAction unit={unit} skills={sorted} />
    </div>
  );
}

/** The next step for a unit: review what isn't solid, or check it all when it is; learn what the
 * learner hasn't studied; check a unit done or studied but never checked. */
function unitAction(unit: SkillUnit, skills: Skill[]): Action {
  const { lane, item } = unit;
  const studied = skills.filter((skill) => skill.place === "review");
  const weak = studied.filter((skill) => skill.state !== "solid");
  if (studied.length > 0) {
    const topics = (weak.length ? weak : studied).map((skill) => `skill:${skill.id}`);
    const label = weak.length ? (weak.length === 1 ? "Review it" : "Review these") : "Check again";
    return { label, home: "/review", start: () => api.startReview(topics) };
  }
  if (lane !== null && item !== null && (skills.length > 0 || unit.state === "none"))
    return {
      label: "Study it with Buddy",
      home: "/buddy",
      start: () => api.studyItem(lane, item),
    };
  const [skill] = skills;
  if (skill)
    return { label: "Learn with Buddy", home: "/buddy", start: () => api.learnSkill(skill.id) };
  return { label: "Check it", home: "/review", start: () => api.startReview([`item:${unit.key}`]) };
}

interface Action {
  label: string;
  home: "/buddy" | "/review";
  start: () => Promise<{ chat: string }>;
}

function UnitAction({ unit, skills }: { unit: SkillUnit; skills: Skill[] }) {
  const { label, home, start } = unitAction(unit, skills);
  const { opening, error, open } = useOpenChat(start, home);
  return (
    <div className="unit-action">
      <button type="button" disabled={opening} onClick={open}>
        {opening ? "Opening" : label}
      </button>
      {error && <p className="inline-problem">{error}</p>}
    </div>
  );
}

export function StatePill({ state }: { state: UnitState }) {
  return (
    <span className="state" data-state={state}>
      {STATE_NAMES[state]}
    </span>
  );
}

function SkillRow({ skill }: { skill: Skill }) {
  return (
    <details className="skill">
      <summary>
        <span className="skill-name">
          <Inline text={skill.name} links={false} />
        </span>
        <span className="skill-checks">{skill.checks ? count(skill.checks, "check") : ""}</span>
        <StatePill state={skill.state} />
        <span className="skill-last">{skill.last ? shortDay(skill.last) : ""}</span>
      </summary>
      {skill.evidence.length > 0 && (
        <ol className="evidence">
          {skill.evidence.map((evidence, index) => (
            <li key={index} data-verdict={evidence.verdict}>
              <span className="evidence-day">{shortDay(evidence.at)}</span>
              <div>
                <p>
                  {evidence.link ? (
                    <Link to={evidence.link}>
                      <Inline text={evidence.what} links={false} />
                    </Link>
                  ) : (
                    <Inline text={evidence.what} />
                  )}
                  <span className="evidence-verdict">{verdictName(evidence)}</span>
                </p>
                {evidence.note && (
                  <p className="evidence-note">
                    <Inline text={evidence.note} />
                  </p>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}
    </details>
  );
}
