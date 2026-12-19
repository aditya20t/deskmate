import { useEffect, useRef, useState } from "react";
import { api, errorStatus } from "./api";

// One connection for the whole page; every screen that shows the learner's files listens to it.
const listeners = new Set<() => void>();
let source: EventSource | null = null;

function open() {
  source = new EventSource("/api/events");
  source.onmessage = () => {
    listeners.forEach((listener) => {
      listener();
    });
  };
  // After the app restarts, the browser reconnects by itself; catch up on anything missed.
  source.onopen = () => {
    listeners.forEach((listener) => {
      listener();
    });
  };
}

/** Call `onChange` whenever the study files change, for example after the tutor saves a lesson. */
export function useLive(onChange: () => void) {
  const latest = useRef(onChange);
  useEffect(() => {
    latest.current = onChange;
  });
  useEffect(() => {
    const listener = () => {
      latest.current();
    };
    listeners.add(listener);
    if (!source) open();
    return () => {
      listeners.delete(listener);
      if (listeners.size === 0) {
        source?.close();
        source = null;
      }
    };
  }, []);
}

export type Staleness = "" | "restart" | "reload";

const pageBuild = import.meta.env.DEV
  ? ""
  : (new URL(import.meta.url).pathname.split("/").pop() ?? "");

/** Whether the running app or this page is older than the installed version. */
export function useStaleness(): Staleness {
  const [state, setState] = useState<Staleness>("");
  useEffect(() => {
    if (!pageBuild) return;
    const check = async () => {
      try {
        const { running, installed } = await api.version();
        setState(running !== installed ? "restart" : running !== pageBuild ? "reload" : "");
      } catch (problem) {
        // A version from before this check existed has no such address.
        if (errorStatus(problem) === 404) setState("restart");
      }
    };
    void check();
    listeners.add(check);
    window.addEventListener("focus", check);
    if (!source) open();
    return () => {
      listeners.delete(check);
      window.removeEventListener("focus", check);
    };
  }, []);
  return state;
}
