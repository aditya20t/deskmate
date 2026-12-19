import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorSaveFrom, errorText, type FoundPaper, type Paper } from "./api";
import { shortDay } from "./dates";
import { useLive } from "./live";
import { Inline } from "./Markdown";
import { navigate } from "./router";

/** A link, a PDF (with the link it was saved from, if any), or a paper already saved. */
type Source = { link: string } | { file: File; link?: string } | { slug: string };

/** What went wrong, and for a PDF only a browser can get, where to save it from. */
interface Problem {
  text: string;
  saveFrom: string;
  link: string;
}

/** Save a paper if needed, then open a reading session with the tutor. */
async function readWithTutor(source: Source): Promise<void> {
  let slug: string;
  if ("slug" in source) slug = source.slug;
  else if ("file" in source) slug = (await api.uploadPaper(source.file, source.link)).slug;
  else slug = (await api.addPaper(source.link)).slug;
  const { id } = await api.readPaper(slug);
  navigate(`/buddy/${id}`);
}

export default function Papers() {
  const [library, setLibrary] = useState<Paper[] | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    try {
      setLibrary(await api.papers());
    } catch (error) {
      setProblem({ text: errorText(error), saveFrom: "", link: "" });
    }
  }, []);
  useEffect(() => {
    document.title = "Papers - Deskmate";
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the request
    void load();
  }, [load]);
  useLive(() => void load());

  const read = async (key: string, source: Source) => {
    setBusy(key);
    setProblem(null);
    try {
      await readWithTutor(source);
    } catch (error) {
      const link = "link" in source ? (source.link ?? "") : "";
      setProblem({ text: errorText(error), saveFrom: errorSaveFrom(error), link });
      setBusy("");
    }
  };

  return (
    <div className="papers">
      <div className="heading">
        <h1>Papers</h1>
        <p>Paste a link and Buddy walks you through the paper, with its real figures.</p>
      </div>
      <AddPaper busy={busy === "add"} read={(source) => read("add", source)} />
      {problem && (
        <div className="paper-problem" role="alert">
          <p className="inline-problem">{problem.text}</p>
          {problem.saveFrom && (
            <SaveAndUpload
              from={problem.saveFrom}
              upload={(file) => void read("add", { file, link: problem.link })}
            />
          )}
        </div>
      )}
      {library && library.length > 0 && (
        <section aria-labelledby="library-heading">
          <h2 id="library-heading">Your library</h2>
          <ul className="panel paper-list">
            {library.map((paper) => (
              <li key={paper.slug}>
                <PaperInfo
                  title={paper.title}
                  url={paper.pageUrl}
                  authors={paper.authors}
                  date={paper.published}
                  note={`${paper.pages} pages${paper.venue ? `, ${paper.venue}` : ""}`}
                />
                <div className="paper-actions">
                  {paper.chat ? (
                    <button
                      type="button"
                      onClick={() => {
                        navigate(`/buddy/${paper.chat ?? ""}`);
                      }}
                    >
                      Continue
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="primary"
                      disabled={busy !== ""}
                      onClick={() => void read(paper.slug, { slug: paper.slug })}
                    >
                      {busy === paper.slug ? "Opening" : "Read with Buddy"}
                    </button>
                  )}
                  <a
                    className="button quiet"
                    href={`/api/papers/${paper.slug}/pdf`}
                    target="_blank"
                    rel="noreferrer"
                  >
                    PDF
                  </a>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
      <Discover busy={busy} read={read} />
    </div>
  );
}

/** For a site that serves its PDFs only to browsers: open it there, then upload what you saved. */
function SaveAndUpload({ from, upload }: { from: string; upload: (file: File) => void }) {
  const file = useRef<HTMLInputElement>(null);
  return (
    <div className="save-steps">
      <a className="button" href={from} target="_blank" rel="noreferrer">
        Open the PDF
      </a>
      <button
        type="button"
        className="primary"
        onClick={() => {
          file.current?.click();
        }}
      >
        Upload the saved PDF
      </button>
      <input
        ref={file}
        type="file"
        accept="application/pdf,.pdf"
        hidden
        onChange={(event) => {
          const chosen = event.target.files?.[0];
          event.target.value = "";
          if (chosen) upload(chosen);
        }}
      />
    </div>
  );
}

function AddPaper({ busy, read }: { busy: boolean; read: (source: Source) => Promise<void> }) {
  // The tutor links here with ?link= when a site wouldn't give it the paper.
  const [link, setLink] = useState(
    () => new URLSearchParams(window.location.search).get("link") ?? "",
  );
  const file = useRef<HTMLInputElement>(null);
  return (
    <form
      className="panel add-paper"
      onSubmit={(event) => {
        event.preventDefault();
        if (link.trim()) void read({ link: link.trim() });
      }}
    >
      <label className="field">
        <span>arXiv or OpenReview link, or a link to a PDF</span>
        <input
          value={link}
          inputMode="url"
          placeholder="https://arxiv.org/abs/1706.03762"
          onChange={(event) => {
            setLink(event.target.value);
          }}
        />
      </label>
      <div className="add-actions">
        <button type="submit" className="primary" disabled={busy || !link.trim()}>
          {busy ? "Fetching the paper" : "Read with Buddy"}
        </button>
        <button
          type="button"
          className="quiet"
          disabled={busy}
          onClick={() => {
            file.current?.click();
          }}
        >
          Upload a PDF
        </button>
        <input
          ref={file}
          type="file"
          accept="application/pdf,.pdf"
          hidden
          onChange={(event) => {
            const chosen = event.target.files?.[0];
            event.target.value = "";
            if (chosen) void read({ file: chosen });
          }}
        />
      </div>
    </form>
  );
}

type Shelf = "search" | "interests" | "trending";

function Discover({
  busy,
  read,
}: {
  busy: string;
  read: (key: string, source: Source) => Promise<void>;
}) {
  const [shelf, setShelf] = useState<Shelf>("interests");
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<FoundPaper[] | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const latest = useRef(0);

  const show = useCallback(async (next: Shelf, search = "") => {
    const asked = ++latest.current; // only the last list asked for is shown
    setShelf(next);
    setLoading(true);
    setError("");
    try {
      const found =
        next === "search"
          ? await api.searchPapers(search)
          : next === "trending"
            ? await api.trendingPapers()
            : await api.suggestedPapers();
      if (asked === latest.current) setResults(found);
    } catch (problem) {
      if (asked !== latest.current) return;
      setError(errorText(problem));
      setResults(null);
    } finally {
      if (asked === latest.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the request
    void show("interests");
  }, [show]);

  const empty =
    shelf === "interests"
      ? 'Add interests under [papers] in your settings, such as interests = ["LLM evaluation"], to see new papers on them here.'
      : "Nothing found.";
  return (
    <section aria-labelledby="find-heading">
      <h2 id="find-heading">Find papers</h2>
      <form
        className="paper-search"
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          if (query.trim()) void show("search", query.trim());
        }}
      >
        <input
          type="search"
          value={query}
          aria-label="Search arXiv"
          placeholder="Search arXiv, for example: retrieval augmented generation calibration"
          onChange={(event) => {
            setQuery(event.target.value);
          }}
        />
        <button type="submit" disabled={!query.trim() || loading}>
          Search
        </button>
      </form>
      <div className="shelves" role="tablist" aria-label="Paper lists">
        {(
          [
            ["interests", "New on your interests"],
            ["trending", "Trending today"],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={shelf === key}
            onClick={() => void show(key)}
          >
            {label}
          </button>
        ))}
        {shelf === "search" && (
          <button type="button" role="tab" aria-selected>
            Search results
          </button>
        )}
      </div>
      {error && <p className="inline-problem">{error}</p>}
      {loading ? (
        <p className="loading">
          {shelf === "trending"
            ? "Asking Hugging Face"
            : "Asking arXiv. When it's busy, this can take up to a minute."}
        </p>
      ) : (
        results &&
        (results.length === 0 ? (
          <p className="panel empty">{empty}</p>
        ) : (
          <ul className="panel paper-list">
            {results.map((paper) => (
              <li key={paper.id}>
                <PaperInfo
                  title={paper.title}
                  url={paper.pageUrl}
                  authors={paper.authors}
                  date={paper.published}
                  note={paper.upvotes ? `${paper.upvotes} upvotes on Hugging Face` : ""}
                  summary={paper.summary}
                />
                <div className="paper-actions">
                  <button
                    type="button"
                    disabled={busy !== ""}
                    onClick={() => void read(paper.id, { link: paper.pageUrl })}
                  >
                    {busy === paper.id ? "Fetching" : "Read with Buddy"}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        ))
      )}
    </section>
  );
}

interface PaperInfoProps {
  title: string;
  url: string;
  authors: string[];
  date: string;
  note: string;
  summary?: string;
}

function PaperInfo({ title, url, authors, date, note, summary }: PaperInfoProps) {
  const byline =
    authors.length > 3 ? `${authors.slice(0, 3).join(", ")} and others` : authors.join(", ");
  return (
    <div className="paper-info">
      <p className="paper-title">
        {url ? (
          <a href={url} target="_blank" rel="noreferrer">
            <Inline text={title} links={false} />
          </a>
        ) : (
          <Inline text={title} />
        )}
      </p>
      <p className="paper-byline">
        {[byline, date && `${shortDay(date)} ${date.slice(0, 4)}`, note].filter(Boolean).join(", ")}
      </p>
      {summary && (
        <p className="paper-summary">
          <Inline text={summary} />
        </p>
      )}
    </div>
  );
}
