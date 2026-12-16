import { useState } from "react";
import { api, errorText, type CardEdit, type ReviewCard } from "./api";

interface CardEditorProps {
  card: ReviewCard;
  /** The card as saved, and the new card split from it, if any. */
  saved: (cards: ReviewCard[]) => void;
  /** The card was retired or deleted. */
  gone: (how: "retired" | "deleted") => void;
  cancel: () => void;
}

/** Fix a card where you meet it: its topic, question and answer; split it in two, retire it
 * or delete it. Its schedule stays as it is. */
export function CardEditor({ card, saved, gone, cancel }: CardEditorProps) {
  const [topic, setTopic] = useState(card.topic);
  const [question, setQuestion] = useState(card.question);
  const [answer, setAnswer] = useState(card.answer);
  const [split, setSplit] = useState<{ question: string; answer: string } | null>(null);
  const [asking, setAsking] = useState<"retire" | "delete" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    try {
      await action();
    } catch (problem) {
      setError(errorText(problem));
      setBusy(false);
    }
  };

  const save = () =>
    run(async () => {
      const edit: CardEdit = { topic, question, answer };
      if (split) edit.split = split;
      saved((await api.editCard(card, edit)).cards);
    });

  const empty =
    !topic.trim() ||
    !question.trim() ||
    !answer.trim() ||
    (split !== null && (!split.question.trim() || !split.answer.trim()));

  return (
    <form
      className="card-editor"
      aria-label={`Edit card ${card.id}`}
      onSubmit={(event) => {
        event.preventDefault();
        if (!empty && !busy) void save();
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          cancel();
        } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !empty && !busy) {
          event.preventDefault();
          void save();
        }
      }}
    >
      <p className="answer-label">Edit card {card.id}</p>
      <label className="field">
        <span>Topic, the skill it checks</span>
        <input
          value={topic}
          onChange={(event) => {
            setTopic(event.target.value);
          }}
        />
      </label>
      <label className="field">
        <span>Question</span>
        <textarea
          autoFocus
          rows={rows(question)}
          value={question}
          onChange={(event) => {
            setQuestion(event.target.value);
          }}
        />
      </label>
      <label className="field">
        <span>Answer</span>
        <textarea
          rows={rows(answer)}
          value={answer}
          onChange={(event) => {
            setAnswer(event.target.value);
          }}
        />
      </label>
      {split && (
        <fieldset className="split-card">
          <legend>New card, after this one</legend>
          <label className="field">
            <span>Question</span>
            <textarea
              autoFocus
              rows={rows(split.question)}
              value={split.question}
              onChange={(event) => {
                setSplit({ ...split, question: event.target.value });
              }}
            />
          </label>
          <label className="field">
            <span>Answer</span>
            <textarea
              rows={rows(split.answer)}
              value={split.answer}
              onChange={(event) => {
                setSplit({ ...split, answer: event.target.value });
              }}
            />
          </label>
          <button
            type="button"
            className="link"
            onClick={() => {
              setSplit(null);
            }}
          >
            Keep it as one card
          </button>
        </fieldset>
      )}
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
      {asking ? (
        <div className="editor-confirm" role="group" aria-label="Confirm">
          <p>
            {asking === "retire"
              ? `Retire ${card.id}? It stays in your deck file but won't come back to review.`
              : `Delete ${card.id} from your deck file? This can't be undone here.`}
          </p>
          <div className="confirm">
            <button
              type="button"
              className="missed"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  if (asking === "retire") await api.retireCard(card);
                  else await api.deleteCard(card);
                  gone(asking === "retire" ? "retired" : "deleted");
                })
              }
            >
              {asking === "retire" ? "Retire it" : "Delete it"}
            </button>
            <button
              type="button"
              className="quiet"
              onClick={() => {
                setAsking(null);
              }}
            >
              Keep it
            </button>
          </div>
        </div>
      ) : (
        <div className="editor-actions">
          <button type="submit" className="primary" disabled={empty || busy}>
            {busy ? "Saving" : split ? "Save both" : "Save"}
          </button>
          <button type="button" onClick={cancel}>
            Cancel
          </button>
          <span className="editor-more">
            {!split && (
              <button
                type="button"
                className="quiet"
                onClick={() => {
                  setSplit({ question: "", answer: "" });
                }}
              >
                Split in two
              </button>
            )}
            <button
              type="button"
              className="quiet"
              onClick={() => {
                setAsking("retire");
              }}
            >
              Retire
            </button>
            <button
              type="button"
              className="quiet"
              onClick={() => {
                setAsking("delete");
              }}
            >
              Delete
            </button>
          </span>
        </div>
      )}
    </form>
  );
}

/** Enough rows to show the text, within reason. */
function rows(text: string): number {
  return Math.min(10, Math.max(3, text.split("\n").length + 1));
}
