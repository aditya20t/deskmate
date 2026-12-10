import { lazy, Suspense } from "react";
import { useStaleness } from "./live";
import { Review } from "./Review";
import { Link, usePath } from "./router";
import { Today } from "./Today";
import { ThemeToggle } from "./Theme";

// These bring the Markdown, math and chart code with them, so load each only when it's opened.
const Tutor = lazy(() => import("./Tutor"));
const Mocks = lazy(() => import("./Mocks"));
const Papers = lazy(() => import("./Papers"));
const Progress = lazy(() => import("./Progress"));

const PAGES = [
  ["/", "Today"],
  ["/review", "Review"],
  ["/tutor", "Tutor"],
  ["/mocks", "Mocks"],
  ["/papers", "Papers"],
  ["/progress", "Progress"],
] as const;

export function App() {
  const path = usePath();
  const [, section = "", id = ""] = path.split("/");
  const current = `/${section}`;
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <Link to="/" className="brand">
            <img src="/icon.svg" alt="" width="28" height="28" />
            <span>Study App</span>
          </Link>
          <nav aria-label="Main">
            {PAGES.map(([to, name]) => (
              <Link key={to} to={to} current={current === to}>
                {name}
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
          {current === "/review" && <Review />}
          {current === "/tutor" && <Tutor chatId={id} />}
          {current === "/mocks" && <Mocks mockId={id} />}
          {current === "/papers" && <Papers />}
          {current === "/progress" && <Progress />}
          {!PAGES.some(([to]) => to === current) && (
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
          Study App was updated. To finish, restart it: press <kbd>Ctrl</kbd>+<kbd>C</kbd> where it
          runs, then run <code>uv run study-app</code> again.
        </p>
      ) : (
        <>
          <p>Study App was updated. Reload this page to use the new version.</p>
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
