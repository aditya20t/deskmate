import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  errorText,
  type Grade,
  type ReviewCard,
  type ReviewData,
  type Verdict,
  type WaitingFor,
} from "./api";
import { count, inDays, shortDay } from "./dates";
import { CardEditor } from "./CardEditor";
import { CardText } from "./CardText";
import { Mic } from "./Mic";
import { Problem } from "./Problem";
import { Link, navigate } from "./router";

export function Review() {
  const [data, setData] = useState<ReviewData | null>(null);
  const [results, setResults] = useState<Grade[]>([]);
  const [shown, setShown] = useState(false);
  const [editing, showEditor] = useState(false);
  // The key handler reads this, since it learns of a new state only after the screen shows it.
  const editingNow = useRef(false);
  const setEditing = useCallback((on: boolean) => {
    editingNow.current = on;
    showEditor(on);
  }, []);
  const [notice, setNotice] = useState("");
  const [answer, setAnswer] = useState("");
  const [live, setLive] = useState<string | null>(null); // the answer as it is spoken
  const [verdict, setVerdict] = useState<Verdict | "checking" | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const cardRef = useRef<HTMLElement>(null);
  const busy = useRef(false);

  const load = useCallback(async () => {
    try {
      const next = await api.review();
      setData(next);
      setResults([]);
      setShown(false);
      setEditing(false);
      setNotice("");
      setError("");
    } catch (problem) {
      setError(errorText(problem));
    }
  }, [setEditing]);

  useEffect(() => {
    document.title = "Review - Deskmate";
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the request
    void load();
  }, [load]);

  const card = data?.cards[results.length];

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a new card starts blank
    setAnswer("");
    setVerdict(null);
    if (card) cardRef.current?.focus({ preventScroll: true });
  }, [card]);

  // One save at a time, so a double press can't rate the next card.
  const save = useCallback(async (action: () => Promise<void>) => {
    if (busy.current) return;
    busy.current = true;
    setSaving(true);
    try {
      await action();
      setError("");
    } catch (problem) {
      setError(errorText(problem));
    } finally {
      busy.current = false;
      setSaving(false);
    }
  }, []);

  const rate = useCallback(
    (grade: Grade) => {
      if (!card) return;
      void save(async () => {
        await api.rate(card, grade, answer.trim());
        setResults((before) => [...before, grade]);
        setShown(false);
        setNotice("");
      });
    },
    [card, save, answer],
  );

  /** Put ``cards`` where the card being reviewed is: itself as edited, or nothing once it is
   * retired or deleted. A card split from it comes right after it. */
  const replace = (cards: ReviewCard[]) => {
    const index = results.length;
    setData(
      (before) =>
        before && {
          ...before,
          cards: [...before.cards.slice(0, index), ...cards, ...before.cards.slice(index + 1)],
          due: before.due + cards.length - 1,
        },
    );
    setEditing(false);
    cardRef.current?.focus({ preventScroll: true });
  };

  const check = async () => {
    if (!card || !answer.trim()) return;
    setShown(true);
    setVerdict("checking");
    try {
      setVerdict(await api.check(card, answer.trim()));
    } catch (problem) {
      setVerdict(null);
      setError(errorText(problem));
    }
  };

  const undo = useCallback(() => {
    void save(async () => {
      await api.undo();
      setResults((before) => before.slice(0, -1));
      setShown(true);
    });
  }, [save]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (editingNow.current) return; // the editor has its own keys
      const typing = event.target instanceof Element && event.target.closest("textarea, input");
      if (typing) {
        // In the answer box, Cmd or Ctrl and Enter shows the answer; other keys are typing.
        if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !shown) {
          event.preventDefault();
          setShown(true);
        }
        return;
      }
      if (event.metaKey || event.ctrlKey || event.altKey || event.repeat) return;
      const onControl = event.target instanceof Element && event.target.closest("a, button");
      if ((event.key === " " || event.key === "Enter") && !onControl && card && !shown) {
        event.preventDefault();
        setShown(true);
      } else if (shown && GRADES.some((each) => each.key === event.key)) {
        rate(GRADES.find((each) => each.key === event.key)?.grade ?? "right");
      } else if (event.key.toLowerCase() === "e" && card) {
        event.preventDefault();
        setEditing(true);
      } else if (event.key.toLowerCase() === "z" && results.length > 0) {
        undo();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [card, shown, results.length, rate, undo, setEditing]);

  if (!data) {
    return error ? <Problem message={error} retry={load} /> : <p className="loading">Loading</p>;
  }
  const undoButton = results.length > 0 && (
    <button type="button" className="quiet" disabled={saving} onClick={undo}>
      Undo last <kbd>Z</kbd>
    </button>
  );

  if (!card) {
    return (
      <div className="review">
        {error && <Problem message={error} retry={load} action="Reload cards" />}
        <Finished data={data} results={results} more={load} />
        <div className="review-foot">{undoButton}</div>
      </div>
    );
  }

  return (
    <div className="review">
      <div className="review-progress">
        <p>
          Card {results.length + 1} of {data.cards.length}
        </p>
        <div className="meter" aria-hidden="true">
          <span style={{ width: `${(results.length / data.cards.length) * 100}%` }} />
        </div>
      </div>
      {error && <Problem message={error} retry={load} action="Reload cards" />}
      {notice && (
        <p className="review-notice" role="status">
          {notice}
        </p>
      )}
      <article className="panel flashcard" ref={cardRef} tabIndex={-1} aria-label="Question">
        {editing ? (
          <CardEditor
            key={card.id}
            card={card}
            saved={(cards) => {
              replace(cards);
              setNotice(
                cards.length > 1
                  ? `Saved, and split into ${cards.map((each) => each.id).join(" and ")}.`
                  : "",
              );
            }}
            gone={(how) => {
              replace([]);
              setShown(false);
              setNotice(`${card.id} ${how === "retired" ? "is retired" : "is deleted"}.`);
            }}
            cancel={() => {
              setEditing(false);
              cardRef.current?.focus({ preventScroll: true });
            }}
          />
        ) : (
          <>
            <div className="card-head">
              <p className="lane-name">
                {card.track}
                <span>{card.topic}</span>
              </p>
              <button
                type="button"
                className="quiet"
                onClick={() => {
                  setEditing(true);
                }}
              >
                Edit <kbd>E</kbd>
              </button>
            </div>
            <div className="question">
              <CardText text={card.question} />
            </div>
            {shown ? (
              answer.trim() && (
                <div className="your-answer">
                  <p className="answer-label">Your answer</p>
                  <p className="your-answer-text">{answer.trim()}</p>
                </div>
              )
            ) : (
              <div className="answer-box">
                <label htmlFor="answer">Your answer</label>
                <div className="answer-row">
                  <textarea
                    id="answer"
                    rows={3}
                    value={live === null ? answer : [answer.trim(), live].filter(Boolean).join(" ")}
                    readOnly={live !== null}
                    placeholder="Type it, or press Speak and say it as you would in an interview"
                    onChange={(event) => {
                      setAnswer(event.target.value);
                    }}
                  />
                  <Mic
                    label
                    hint={card.question}
                    onHearing={(hearing) => {
                      setLive(hearing && hearing.text);
                    }}
                    onText={(transcript) => {
                      setAnswer((before) =>
                        [before.trim(), transcript.text].filter(Boolean).join(" "),
                      );
                      setError("");
                    }}
                    onError={setError}
                  />
                </div>
              </div>
            )}
            <div aria-live="polite">
              {shown && (
                <div className="answer">
                  <p className="answer-label">Answer</p>
                  <CardText text={card.answer} />
                </div>
              )}
              {shown && card.lastTime && (
                <div className="last-time">
                  <p className="answer-label">
                    Last time, {shortDay(card.lastTime.date)}:{" "}
                    {card.lastTime.result === "partly" ? "partly right" : "missed"}
                  </p>
                  <p className="your-answer-text">{card.lastTime.answer}</p>
                </div>
              )}
              {verdict === "checking" && <p className="step thinking">Checking your answer</p>}
              {verdict && verdict !== "checking" && (
                <p className="verdict" data-verdict={verdict.verdict}>
                  <strong>{VERDICTS[verdict.verdict]}</strong> {verdict.feedback}
                </p>
              )}
            </div>
          </>
        )}
      </article>
      {editing ? null : shown ? (
        <>
          <RatingButtons
            card={card}
            suggested={verdict && verdict !== "checking" ? SUGGESTED[verdict.verdict] : null}
            disabled={saving}
            rate={rate}
          />
          {answer.trim() && verdict === null && (
            <button type="button" className="quiet check" onClick={() => void check()}>
              Check my answer with Buddy
            </button>
          )}
        </>
      ) : (
        <div className="reveal">
          <button
            type="button"
            className="primary"
            onClick={() => {
              setShown(true);
            }}
          >
            Show answer <kbd>{answer ? `${MOD} Enter` : "Space"}</kbd>
          </button>
          {answer.trim() ? (
            <button type="button" onClick={() => void check()}>
              Show and check
            </button>
          ) : (
            <p>Answering first, even roughly, makes it stick.</p>
          )}
        </div>
      )}
      <div className="review-foot">{undoButton}</div>
    </div>
  );
}

const MOD = /Mac|iPhone|iPad/.test(navigator.userAgent) ? "⌘" : "Ctrl";

const VERDICTS = { right: "Right.", partly: "Partly right.", wrong: "Not quite." } as const;

/** The grade that goes with Buddy's check of an answer. */
const SUGGESTED: Record<Verdict["verdict"], Grade> = {
  wrong: "missed",
  partly: "partly",
  right: "right",
};

const GRADES: { grade: Grade; label: string; key: string }[] = [
  { grade: "missed", label: "Missed it", key: "1" },
  { grade: "partly", label: "Partly", key: "2" },
  { grade: "right", label: "Got it", key: "3" },
];

interface RatingButtonsProps {
  card: ReviewCard;
  /** The grade Buddy's check points to, if the answer was checked. */
  suggested: Grade | null;
  disabled: boolean;
  rate: (grade: Grade) => void;
}

function RatingButtons({ card, suggested, disabled, rate }: RatingButtonsProps) {
  return (
    <div className="ratings" role="group" aria-label="How did you do?">
      {GRADES.map(({ grade, label, key }) => (
        <button
          key={grade}
          type="button"
          className={grade}
          data-suggested={suggested === grade || undefined}
          disabled={disabled}
          onClick={() => {
            rate(grade);
          }}
        >
          <span>
            {label} <kbd>{key}</kbd>
          </span>
          <small>Back {inDays(card.waits[grade])}</small>
        </button>
      ))}
    </div>
  );
}

interface FinishedProps {
  data: ReviewData;
  results: Grade[];
  more: () => Promise<void>;
}

function Finished({ data, results, more }: FinishedProps) {
  const tally = (grade: Grade) => results.filter((result) => result === grade).length;
  const missed = data.cards.filter((_, index) => (results[index] ?? "right") !== "right");
  const left = data.due - results.length;
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState("");

  // The tutor gets each missed card and what was answered, so it can find the gap behind it.
  const goOver = async () => {
    setOpening(true);
    try {
      const chat = await api.startChat(goOverMessage(missed), {
        cards: missed.map((card) => card.id),
        prompted: true,
      });
      navigate(`/buddy/${chat.id}`);
    } catch (problem) {
      setError(errorText(problem));
      setOpening(false);
    }
  };

  return (
    <div className="panel finished">
      <h1>{results.length > 0 ? "Review done" : "Nothing to review"}</h1>
      <p>
        {results.length > 0
          ? `${[
              `${tally("right")} right`,
              tally("partly") > 0 && `${tally("partly")} partly right`,
              `${tally("missed")} missed`,
            ]
              .filter(Boolean)
              .join(", ")}.`
          : nextCard(data.nextDue)}
      </p>
      {data.waiting.length > 0 && <p>{waitingText(data.waiting)}</p>}
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
      <div className="finished-actions">
        <Link to="/" className={left > 0 || missed.length > 0 ? "button" : "button primary"}>
          Back to Today
        </Link>
        {missed.length > 0 && (
          <button
            type="button"
            className={left > 0 ? undefined : "primary"}
            disabled={opening}
            onClick={() => void goOver()}
          >
            {opening ? "Opening the chat" : "Go over the misses with Buddy"}
          </button>
        )}
        {left > 0 && (
          <button type="button" className="primary" onClick={() => void more()}>
            Keep going, {left} left
          </button>
        )}
      </div>
    </div>
  );
}

function goOverMessage(cards: ReviewCard[]): string {
  const topics = [...new Set(cards.map((card) => card.topic))];
  const list =
    topics.length > 1 ? `${topics.slice(0, -1).join(", ")} and ${topics.at(-1) ?? ""}` : topics[0];
  const count = cards.length === 1 ? "the card" : `the ${String(cards.length)} cards`;
  return `Let's go over ${count} I just missed: ${list ?? ""}.`;
}

/** What the cards that wait for their plan item wait for. */
function waitingText(waiting: WaitingFor[]): string {
  const cards = waiting.reduce((sum, each) => sum + each.cards, 0);
  const names = waiting.map((each) => {
    if (!each.inPlan) return `${each.name} (not in your plans)`;
    return each.total > 1 ? `${each.name} (${each.done} of ${each.total} done)` : each.name;
  });
  const list =
    names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1) ?? ""}` : names[0];
  const verb = cards === 1 ? "waits" : "wait";
  return `${count(cards, "card")} ${verb} until you study ${list ?? ""}.`;
}

function nextCard(nextDue: string | null): string {
  return nextDue
    ? `The next card is due on ${shortDay(nextDue)}.`
    : "Your deck has no cards waiting.";
}
