/** Read "2026-12-10" as a local day, not as midnight UTC. */
function localDay(iso: string): Date {
  const [year = 0, month = 1, day = 1] = iso.split("-").map(Number);
  return new Date(year, month - 1, day);
}

export function longDay(iso: string): string {
  return localDay(iso).toLocaleDateString(undefined, {
    weekday: "long",
    day: "numeric",
    month: "long",
  });
}

/** "Monday", or with width "narrow", "M". */
export function weekdayName(iso: string, width: "long" | "narrow" = "long"): string {
  return localDay(iso).toLocaleDateString(undefined, { weekday: width });
}

export function shortDay(iso: string): string {
  return localDay(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** When something comes back: "tomorrow", or "on 5 Jan". */
export function onDay(iso: string): string {
  const tomorrow = new Date();
  tomorrow.setDate(tomorrow.getDate() + 1);
  return localDay(iso).toDateString() === tomorrow.toDateString()
    ? "tomorrow"
    : `on ${shortDay(iso)}`;
}

/** A time for today's chats, a date for older ones. */
export function chatTime(iso: string): string {
  const then = new Date(iso);
  return then.toDateString() === new Date().toDateString()
    ? then.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })
    : then.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export function count(amount: number, noun: string): string {
  return `${amount} ${noun}${amount === 1 ? "" : "s"}`;
}
