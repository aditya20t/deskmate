import type { Nodes, Parents, Root } from "mdast";
import { memo, useMemo } from "react";
import Markdown, { type Components, type Options } from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { SKIP, visit } from "unist-util-visit";
import { asTyped, withMath, type Unfinished } from "./markup";
import { Link } from "./router";

/*
 * Every text that isn't the app's own goes through here: what Buddy writes, what the learner types,
 * and what comes from files and sites. ``Rich`` is for text with paragraphs, ``Typed`` for what the
 * learner wrote, and ``Inline`` for names, titles and notes. Raw HTML always stays plain text.
 */

type Plugins = NonNullable<Options["remarkPlugins"]>;
/** The source a plugin works on. */
type File = { toString(): string };

const GFM: Plugins[number] = [remarkGfm, { singleTilde: false }]; // "~5 to ~6" is not struck out
const KATEX: NonNullable<Options["rehypePlugins"]> = [
  [rehypeKatex, { strict: "ignore", errorColor: "inherit" }],
];

/** Text between two places in the source. */
function source(file: File, node: Nodes): string {
  return String(file).slice(node.position?.start.offset, node.position?.end.offset);
}

/** A formula in double dollars stands on its own line, wherever it was written. */
function displayMath() {
  return (tree: Root, file: File) => {
    visit(tree, "inlineMath", (node) => {
      if (!source(file, node).startsWith("$$")) return;
      node.data = {
        ...node.data,
        hProperties: { className: ["language-math", "math-display"] },
      };
    });
  };
}

/** Stars in "n*m*k", "2**3" or "__init__" are part of the text. Around a word or a phrase they
 * are emphasis. */
function wholeWordEmphasis() {
  return (tree: Root, file: File) => {
    visit(tree, ["emphasis", "strong"], (node, index, parent) => {
      if (index === undefined || !parent || !("children" in node)) return;
      const text = String(file);
      const mark = source(file, node).slice(0, node.type === "strong" ? 2 : 1);
      const before = text[(node.position?.start.offset ?? 0) - 1] ?? " ";
      const after = text[node.position?.end.offset ?? text.length] ?? " ";
      if (mark !== "__" && /[\s\p{P}]/u.test(before) && /[\s\p{P}]/u.test(after)) {
        if (!/[([{]/.test(after) && !/[)\]}]/.test(before)) return;
      }
      (parent as Parents).children.splice(
        index,
        1,
        { type: "text", value: mark },
        ...(node as Parents).children,
        { type: "text", value: mark },
      );
      return [SKIP, index];
    });
  };
}

/** In what the learner typed, a new line is a new line, and "memo[i](n)" is not a link. */
function asWritten() {
  return (tree: Root, file: File) => {
    visit(tree, ["link", "text"], (node, index, parent) => {
      if (index === undefined || !parent) return;
      const { children } = parent as Parents;
      if (node.type === "link" && !/^(?:https?:|mailto:)/i.test((node as { url: string }).url)) {
        children.splice(index, 1, { type: "text", value: source(file, node as Nodes) });
        return [SKIP, index + 1];
      }
      if (node.type !== "text") return;
      const lines = (node as { value: string }).value.split("\n");
      if (lines.length === 1) return;
      const broken = lines.flatMap((value, at) =>
        at === 0
          ? [{ type: "text" as const, value }]
          : [{ type: "break" as const }, { type: "text" as const, value }],
      );
      children.splice(index, 1, ...broken);
      return [SKIP, index + broken.length];
    });
  };
}

/** Turn off kinds of Markdown, so that their signs stay in the text. */
function without(this: { data(): object }, names: string[]) {
  const data = this.data() as { micromarkExtensions?: unknown[] };
  (data.micromarkExtensions ??= []).push({ disable: { null: names } });
}

const HTML = ["htmlFlow", "htmlText"];
const BLOCKS = [
  ...HTML,
  "blockQuote",
  "codeFenced",
  "codeIndented",
  "definition",
  "gfmFootnoteDefinition",
  "headingAtx",
  "list",
  "setextUnderline",
  "thematicBreak",
];

const REPLY: Plugins = [GFM, remarkMath, displayMath];
const TYPED: Plugins = [
  GFM,
  remarkMath,
  displayMath,
  wholeWordEmphasis,
  asWritten,
  [without, [...HTML, "codeIndented", "definition", "setextUnderline"]],
];
const ONE_LINE: Plugins = [GFM, remarkMath, wholeWordEmphasis, [without, BLOCKS]];

const components: Components = {
  // A link to a page of the app (Buddy sends some) opens in place; any other in a new tab.
  a: ({ href = "", children }) =>
    /^\/(?!\/)/.test(href) ? (
      <Link to={href}>{children}</Link>
    ) : (
      <a href={href} target="_blank" rel="noreferrer">
        {children}
      </a>
    ),
  // Loading an image would contact another site without asking, so show its description.
  img: ({ alt }) => <>{alt}</>,
  table: ({ children }) => (
    <div className="table-scroll">
      <table>{children}</table>
    </div>
  ),
};

/** A reply or a longer note: Markdown with tables, code and math. While it is being written
 * (``live``), a formula shows once it is whole. */
export const Rich = memo(function Rich({ text, live = false }: { text: string; live?: boolean }) {
  return (
    <div className="rich">
      <Markdown remarkPlugins={REPLY} rehypePlugins={KATEX} components={components}>
        {withMath(text, live ? "hide" : "text")}
      </Markdown>
    </div>
  );
});

/** What the learner typed: the same Markdown and math, keeping lines and indents as typed. */
export const Typed = memo(function Typed({
  text,
  unfinished,
}: {
  text: string;
  unfinished?: Unfinished;
}) {
  return (
    <div className="rich typed">
      <Markdown remarkPlugins={TYPED} rehypePlugins={KATEX} components={components}>
        {withMath(asTyped(text), unfinished)}
      </Markdown>
    </div>
  );
});

const MARKUP = /[\\$`*_~[\]<&@]|https?:|www\./;
const NONE: readonly string[] = [];

/**
 * One line: links, `code`, **bold** and math. Nothing else changes, so "1. " or "# " stay as they
 * are. Links in ``solved`` get a check mark: problems already solved. Inside a link or a button,
 * ``links`` is false, and a link shows as its words.
 */
export const Inline = memo(function Inline({
  text,
  solved = NONE,
  links = true,
}: {
  text: string;
  solved?: readonly string[];
  links?: boolean;
}) {
  const parts = useMemo<Components>(
    () => ({
      p: ({ children }) => <>{children}</>,
      img: ({ alt }) => <>{alt}</>,
      a: ({ href = "", children }) => {
        if (!links || !/^(?:https?:|mailto:)/i.test(href)) return <>{children}</>;
        const done = solved.includes(href);
        return (
          <a className={done ? "solved" : undefined} href={href} target="_blank" rel="noreferrer">
            {done && (
              <>
                <Check />
                <span className="visually-hidden">Solved: </span>
              </>
            )}
            {children}
          </a>
        );
      },
    }),
    [solved, links],
  );
  if (!MARKUP.test(text)) return <>{text}</>;
  return (
    <Markdown remarkPlugins={ONE_LINE} rehypePlugins={KATEX} components={parts}>
      {withMath(text.replace(/[ \t\r\n]+/g, " "))}
    </Markdown>
  );
});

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
