import { lazy, Suspense, useEffect, useRef } from "react";
import { useStaleness } from "./live";
import { Link, redirect, usePath } from "./router";
import { Today } from "./Today";
import { ThemeToggle } from "./Theme";

// These bring the Markdown, math and chart code with them, so load each only when it's opened.
const Tutor = lazy(() => import("./Tutor"));
const Review = lazy(() => import("./Review"));
const Mocks = lazy(() => import("./Mocks"));
const Papers = lazy(() => import("./Papers"));
const Progress = lazy(() => import("./Progress"));

/** The pages in the top bar. A long name has a short one for narrow screens. */
const PAGES: { to: string; name: string; short?: string }[] = [
  { to: "/", name: "Today" },
  { to: "/review", name: "Review" },
  { to: "/buddy", name: "Buddy" },
  { to: "/interviews", name: "Interviewer", short: "Interview" },
  { to: "/papers", name: "Papers" },
  { to: "/progress", name: "Progress" },
];

/** Pages that had other names before, so that their old links still work. */
const RENAMED = new Map([
  ["mocks", "interviews"],
  ["tutor", "buddy"],
]);

export function App() {
  const path = usePath();
  const [, section = "", id = ""] = path.split("/");
  const renamed = RENAMED.get(section);
  const current = `/${renamed ?? section}`;
  useEffect(() => {
    if (renamed) redirect(path.replace(`/${section}`, `/${renamed}`));
  }, [renamed, section, path]);
  const nav = useRef<HTMLElement>(null);
  useEffect(() => {
    // On the narrowest phones the menu scrolls; keep the current page in sight.
    nav.current
      ?.querySelector("[aria-current]")
      ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [current]);
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <Link to="/" className="brand">
            <img src="/icon.svg" alt="" width="28" height="28" />
            <span>Deskmate</span>
          </Link>
          <nav aria-label="Main" ref={nav}>
            {PAGES.map(({ to, name, short }) => (
              <Link key={to} to={to} current={current === to}>
                {short ? (
                  <>
                    <span className="wide-only">{name}</span>
                    <span className="narrow-only">{short}</span>
                  </>
                ) : (
                  name
                )}
              </Link>
            ))}
          </nav>
          <ThemeToggle />
        </div>
      </header>
      <Stale />
      <main>
        <Suspense fallback={<p className="loading">Loading</p>}>
          {current === "/" && <Today />}
          {current === "/review" && <Review chatId={id} />}
          {current === "/buddy" && <Tutor chatId={id} />}
          {current === "/interviews" && <Mocks mockId={id} />}
          {current === "/papers" && <Papers />}
          {current === "/progress" && <Progress />}
          {!PAGES.some(({ to }) => to === current) && (
            <p className="panel empty">There's no page here.</p>
          )}
        </Suspense>
      </main>
    </>
  );
}

function Stale() {
  const stale = useStaleness();
  if (!stale) return null;
  return (
    <div className="stale" role="status">
      {stale === "restart" ? (
        <p>
          Deskmate was updated. To finish, restart it: press <kbd>Ctrl</kbd>+<kbd>C</kbd> where it
          runs, then run <code>uv run deskmate</code> again.
        </p>
      ) : (
        <>
          <p>Deskmate was updated. Reload this page to use the new version.</p>
          <button
            type="button"
            onClick={() => {
              window.location.reload();
            }}
          >
            Reload
          </button>
        </>
      )}
    </div>
  );
}
