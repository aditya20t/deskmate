import type { ReactNode } from "react";

const INLINE = /\[([^\]]+)\]\(([^()\s]+(?:\([^()\s]*\)[^()\s]*)*)\)|`([^`]+)`|\*\*([^*]+)\*\*/g;

/**
 * Links, `code` and **bold**. Everything else stays plain text, and no HTML is ever parsed.
 * Links in ``solved`` get a check mark: problems already solved.
 */
export function Inline({ text, solved = [] }: { text: string; solved?: readonly string[] }) {
  const parts: ReactNode[] = [];
  let end = 0;
  for (const match of text.matchAll(INLINE)) {
    const [whole, label, href, code, bold] = match;
    if (match.index > end) parts.push(text.slice(end, match.index));
    if (label && href) {
      parts.push(
        /^https?:\/\//i.test(href) ? (
          solved.includes(href) ? (
            <a key={match.index} className="solved" href={href} target="_blank" rel="noreferrer">
              <Check />
              <span className="visually-hidden">Solved: </span>
              {label}
            </a>
          ) : (
            <a key={match.index} href={href} target="_blank" rel="noreferrer">
              {label}
            </a>
          )
        ) : (
          label
        ),
      );
    } else if (code) {
      parts.push(<code key={match.index}>{code}</code>);
    } else {
      parts.push(<strong key={match.index}>{bold}</strong>);
    }
    end = match.index + whole.length;
  }
  parts.push(text.slice(end));
  return <>{parts}</>;
}

/** The text the reader sees, without the markup ``Inline`` renders. */
export function plainText(text: string): string {
  return text.replace(INLINE, (_, label, _href, code, bold) => label ?? code ?? bold);
}

export function Check() {
  return (
    <svg className="check" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path
        d="M3.25 8.5 6.5 11.75l6.25-7.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

const FENCE = /^[ \t]*(```|~~~)[^\n]*\n([\s\S]*?)^[ \t]*\1[ \t]*$/gm;

/** Paragraphs and fenced code, which is all a flashcard needs. */
export function Block({ text }: { text: string }) {
  const parts: ReactNode[] = [];
  let end = 0;
  const addText = (chunk: string, at: number) => {
    const trimmed = chunk.trim();
    if (trimmed) {
      parts.push(
        <p key={at}>
          <Inline text={trimmed} />
        </p>,
      );
    }
  };
  for (const match of text.matchAll(FENCE)) {
    addText(text.slice(end, match.index), end);
    parts.push(
      <pre key={`code-${match.index}`}>
        <code>{match[2]}</code>
      </pre>,
    );
    end = match.index + match[0].length;
  }
  addText(text.slice(end), end);
  return <div className="prose">{parts}</div>;
}
