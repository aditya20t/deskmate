import { useCallback, useEffect, useState } from "react";
import { api, errorText, type ChatSummary, type MockType } from "./api";
import { Preview } from "./Composer";
import { InterviewRoom } from "./Interview";
import { chatTime } from "./dates";
import { useLive } from "./live";
import { Inline } from "./Markdown";
import { MOCK_TYPES, mockName } from "./mockTypes";
import { Link, navigate } from "./router";

const LENGTHS = [15, 30, 45, 60];

export default function Mocks({ mockId }: { mockId: string }) {
  useEffect(() => {
    document.title = "AI interviewer - Deskmate";
  }, []);
  if (mockId) {
    return (
      <div className="mock-room">
        <Link to="/interviews" className="back">
          All interviews
        </Link>
        <InterviewRoom key={mockId} id={mockId} />
      </div>
    );
  }
  return <MockList />;
}

function MockList() {
  const [mocks, setMocks] = useState<ChatSummary[] | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setMocks((await api.chats()).filter((chat) => chat.kind === "mock"));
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

  const open = (mocks ?? []).filter((mock) => mock.meta.state !== "done");
  const done = (mocks ?? []).filter((mock) => mock.meta.state === "done");
  return (
    <div className="mocks">
      <div className="heading">
        <h1>AI interviewer</h1>
        <p>
          Practise out loud with an interviewer who follows up on your answers, then see how each
          topic went and what to fix.
        </p>
      </div>
      {error && <p className="inline-problem">{error}</p>}
      <NewMock />
      {open.length > 0 && (
        <section aria-labelledby="ready-heading">
          <h2 id="ready-heading">Ready to start</h2>
          <ul className="panel mock-list">
            {open.map((mock) => (
              <MockRow key={mock.id} mock={mock} />
            ))}
          </ul>
        </section>
      )}
      {done.length > 0 && (
        <section aria-labelledby="done-heading">
          <h2 id="done-heading">Done</h2>
          <ul className="panel mock-list">
            {done.map((mock) => (
              <MockRow key={mock.id} mock={mock} />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function MockRow({ mock }: { mock: ChatSummary }) {
  const { state, minutes, score } = mock.meta;
  return (
    <li>
      <Link to={`/interviews/${mock.id}`}>
        <span className="mock-title">
          <span className="lane-name">{mockName(mock.meta.type)}</span>
          <span>
            <Inline text={mock.title} links={false} />
          </span>
        </span>
        <span className="mock-meta">
          {state === "done" ? (
            <>
              <strong className="mock-score">{score ?? "-"}</strong>/10, {chatTime(mock.updated)}
            </>
          ) : state === "running" ? (
            "In progress"
          ) : (
            `${String(minutes)} min`
          )}
        </span>
      </Link>
    </li>
  );
}

function NewMock() {
  const [type, setType] = useState<MockType>("concept");
  const [focus, setFocus] = useState("");
  const [minutes, setMinutes] = useState(30);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const create = async () => {
    setSaving(true);
    try {
      const mock = await api.createMock(type, focus.trim(), minutes);
      navigate(`/interviews/${mock.id}`);
    } catch (problem) {
      setError(errorText(problem));
      setSaving(false);
    }
  };

  return (
    <form
      className="panel new-mock"
      aria-labelledby="new-mock-heading"
      onSubmit={(event) => {
        event.preventDefault();
        void create();
      }}
    >
      <h2 id="new-mock-heading">Set up an interview</h2>
      <fieldset className="mock-types">
        <legend>Kind</legend>
        {MOCK_TYPES.map((option) => (
          <label key={option.type} className="choice">
            <input
              type="radio"
              name="type"
              value={option.type}
              checked={type === option.type}
              onChange={() => {
                setType(option.type);
              }}
            />
            <span>
              <strong>{option.name}</strong>
              <small>{option.about}</small>
            </span>
          </label>
        ))}
      </fieldset>
      <div className="mock-options">
        <label className="field">
          <span>Focus (optional)</span>
          <input
            value={focus}
            maxLength={200}
            placeholder="For example: transformers and the KV cache"
            onChange={(event) => {
              setFocus(event.target.value);
            }}
          />
          <Preview text={focus} />
        </label>
        <fieldset className="lengths">
          <legend>Length</legend>
          <div>
            {LENGTHS.map((length) => (
              <label key={length}>
                <input
                  type="radio"
                  name="minutes"
                  checked={minutes === length}
                  onChange={() => {
                    setMinutes(length);
                  }}
                />
                <span>{length} min</span>
              </label>
            ))}
          </div>
        </fieldset>
      </div>
      {error && (
        <p className="inline-problem" role="alert">
          {error}
        </p>
      )}
      <button type="submit" className="primary" disabled={saving}>
        Set up interview
      </button>
    </form>
  );
}
