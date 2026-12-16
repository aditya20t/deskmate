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
import { Link, navigate } from "./router";

/** Each state, from known well to not started, as the legend shows them. */
const STATES: { state: UnitState; name: string }[] = [
  { state: "solid", name: "Solid" },
  { state: "fading", name: "Fading" },
  { state: "shaky", name: "Shaky" },
  { state: "gap", name: "Gap" },
  { state: "new", name: "Not tested" },
  { state: "none", name: "Not started" },
];
const STATE_NAMES = Object.fromEntries(STATES.map(({ state, name }) => [state, name])) as Record<
  UnitState,
  string
>;
const RANK: Record<SkillState, number> = { gap: 0, shaky: 1, new: 2, fading: 3, solid: 4 };

/** A plan unit and the lane it is in. */
interface Placed {
  unit: SkillUnit;
  area: SkillArea;
}

/** What a piece of evidence said, in the words of where it came from. */
function verdictName(evidence: SkillEvidence): string {
  if (evidence.source === "card") return evidence.verdict === "strong" ? "Right" : "Missed";
  return { strong: "Strong", shaky: "Shaky", gap: "Gap", studied: "Studied" }[evidence.verdict];
}

/** Open a chat with Buddy, or say why it couldn't be opened. */
function useOpenChat(start: () => Promise<{ chat: string }>) {
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState("");
  const open = async () => {
    setOpening(true);
    setError("");
    try {
      navigate(`/buddy/${(await start()).chat}`);
    } catch (problem) {
      setError(errorText(problem));
      setOpening(false);
    }
  };
  return { opening, error, open: () => void open() };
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
  const units = useMemo(
    () =>
      new Map(
        map.areas.flatMap((area) =>
          area.groups.flatMap((group) => group.units.map((unit) => [unit.key, { unit, area }])),
        ),
      ),
    [map.areas],
  );
  const [open, setOpen] = useState<string | null>(null);
  const toggle = (key: string) => {
    setOpen(open === key ? null : key);
  };
  return (
    <>
      <NextUp map={map} skills={skills} units={units} />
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

interface NextUpProps {
  map: SkillMap;
  skills: Map<string, Skill>;
  units: Map<string, Placed>;
}

/** The one thing to do next, and what changed this week. */
function NextUp({ map, skills, units }: NextUpProps) {
  const weak = map.next.skills.flatMap((id) => skills.get(id) ?? []);
  const untested = map.next.units.flatMap((key) => units.get(key) ?? []);
  const total = weak.length + untested.length;
  const { opening, error, open } = useOpenChat(() =>
    api.practise({ skills: map.next.skills, units: map.next.units }),
  );
  const title = untested.length
    ? `Practise ${total === 1 ? "this one" : `these ${total}`}, about ${map.next.minutes} minutes`
    : `Practise your ${count(total, "weakest spot")}, about ${map.next.minutes} minutes`;
  return (
    <div className="panel next-up">
      <div className="next-main">
        <h3>Next up</h3>
        {total === 0 ? (
          <p className="next-title">
            {map.skills.some((skill) => skill.checks > 0)
              ? "Nothing weak right now. Everything you've been checked on holds up."
              : "Nothing checked yet. Review your cards or study with Buddy, and how you do shows up here."}
          </p>
        ) : (
          <>
            <p className="next-title">{title}</p>
            <ul className="next-skills">
              {weak.map((skill) => (
                <li key={skill.id}>
                  <span className="skill-name">{skill.name}</span>
                  <StatePill state={skill.state} />
                  <p className="skill-why">{skill.why}</p>
                </li>
              ))}
              {untested.map(({ unit, area }) => (
                <li key={unit.key}>
                  <span className="skill-name">{unit.title}</span>
                  <StatePill state="new" />
                  <p className="skill-why">
                    {unit.code ? `${unit.code} in ${area.name}` : area.name}, done but never
                    checked.
                  </p>
                </li>
              ))}
            </ul>
            <div className="next-action">
              <button type="button" className="primary" disabled={opening} onClick={open}>
                {opening ? "Opening" : "Practise them"}
              </button>
              <p className="note">Buddy asks fresh questions on each, and notes how they go.</p>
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
                <p className="change-names">{named(list)}</p>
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
          <span className="folded-names">{groups.map((group) => group.name).join(" · ")}</span>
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
          <h4>{group.name}</h4>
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
      <span className="unit-title">{unit.title}</span>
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
    <div className="panel unit-detail" id={id} role="region" aria-label={unit.title}>
      <div className="unit-detail-head">
        <div>
          {unit.code && <p className="unit-code">{unit.code}</p>}
          <Heading>{unit.title}</Heading>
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
              ? "Done, but never checked. Buddy can check it with a few fresh questions."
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

/** The next step for a unit: practise its skills that aren't solid, check them all when they
 * are, check a unit done or studied but never checked, or study one not started. */
function UnitAction({ unit, skills }: { unit: SkillUnit; skills: Skill[] }) {
  const weak = skills.filter((skill) => skill.state !== "solid").map((skill) => skill.id);
  const { lane, item } = unit;
  const { opening, error, open } = useOpenChat(() => {
    if (skills.length > 0)
      return api.practise({ skills: weak.length ? weak : skills.map((skill) => skill.id) });
    if (unit.state === "none" && lane !== null && item !== null) return api.studyItem(lane, item);
    return api.practise({ units: [unit.key] });
  });
  if (skills.length === 0 && lane === null) return null;
  const label =
    skills.length > 0
      ? weak.length
        ? "Practise these"
        : "Check them"
      : unit.state === "none"
        ? "Study it with Buddy"
        : "Check it";
  return (
    <div className="unit-action">
      <button type="button" disabled={opening} onClick={open}>
        {opening ? "Opening" : label}
      </button>
      {error && <p className="inline-problem">{error}</p>}
    </div>
  );
}

function StatePill({ state }: { state: UnitState }) {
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
        <span className="skill-name">{skill.name}</span>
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
                  {evidence.link ? <Link to={evidence.link}>{evidence.what}</Link> : evidence.what}
                  <span className="evidence-verdict">{verdictName(evidence)}</span>
                </p>
                {evidence.note && <p className="evidence-note">{evidence.note}</p>}
              </div>
            </li>
          ))}
        </ol>
      )}
    </details>
  );
}
