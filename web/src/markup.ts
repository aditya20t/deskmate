/** Makes text ready for the Markdown parser. Math is written in many ways, by the AI apps, in
 * files and by hand; the parser knows one. */

/** What to do with a formula that has begun but not ended: it is plain text, or it is still being
 * written, so leave it out until it ends, or show what there is of it. */
export type Unfinished = "text" | "hide" | "show";

const ENVIRONMENT =
  /\\begin\{((?:align|aligned|alignat|alignedat|equation|gather|gathered|cases|split|array|[bBpvV]?matrix|smallmatrix)\*?)\}/y;
const OPENER = /`+|\$\$?|https?:\/\/[^\s<>]+|\\(?:begin\{|[\s\S]|$)/g;
/** LaTeX for words rather than math, as in the abstracts on arXiv. */
const WORDS = /\\(textbf|textit|emph|texttt|textsc|textrm|text|underline|url)\{([^{}]*)\}/y;
const LINK = /\\href\{([^{}\s]*)\}\{([^{}]*)\}/y;
const QUOTE = /``([^`\n]+?)''/y;
const MATH_SIGNS = /[\\^_=<>+*/|]/;
const NBSP = "\u00a0";

/** ``text`` with every formula as $...$, or $$...$$ when it stands on its own line, and every
 * other dollar sign kept a dollar sign. */
export function withMath(text: string, unfinished: Unfinished = "text"): string {
  return scan(text, unfinished).text;
}

function scan(text: string, unfinished: Unfinished): { text: string; formulas: number } {
  let out = "";
  let from = 0; // what comes before this is in ``out``
  let formulas = 0;
  const upTo = (end: number, put = "", next = end) => {
    out += text.slice(from, end) + put;
    from = next;
    OPENER.lastIndex = next;
  };

  OPENER.lastIndex = 0;
  for (let match = OPENER.exec(text); match; match = OPENER.exec(text)) {
    const [opener] = match;
    const start = match.index;
    const words = wordsAt(text, start);
    if (words) {
      upTo(start, words.put, words.end);
      continue;
    }
    if (opener.startsWith("`")) {
      upTo(codeEnd(text, start, opener));
      continue;
    }
    if (opener.startsWith("http")) continue;

    const math = mathAt(text, start, opener);
    if (math === null) {
      if (opener === "$" || opener === "$$") {
        upTo(start, opener.replaceAll("$", "\\$"), start + opener.length);
      }
    } else if (math.end !== null) {
      upTo(start, formula(text, start, math.tex, math.display), math.end);
      formulas += 1;
    } else if (unfinished === "hide") {
      upTo(start, "", text.length);
    } else if (unfinished === "show" && MATH_SIGNS.test(math.tex)) {
      upTo(start, formula(text, start, math.tex, math.display), text.length);
      formulas += 1;
    } else {
      upTo(start, opener.replaceAll("$", "\\$"), start + opener.length);
    }
  }
  return { text: out + text.slice(from), formulas };
}

/** Words in LaTeX at ``start``, as Markdown. */
function wordsAt(text: string, start: number): { put: string; end: number } | null {
  for (const pattern of [WORDS, LINK, QUOTE]) {
    pattern.lastIndex = start;
    const match = pattern.exec(text);
    if (!match) continue;
    const [whole, first = "", second = ""] = match;
    const end = start + whole.length;
    if (pattern === QUOTE) return { put: `\u201c${first}\u201d`, end };
    if (pattern === LINK) return { put: `[${second}](${first})`, end };
    const mark = { textbf: "**", textit: "*", emph: "*", texttt: "`" }[first] ?? "";
    const joined = /\w/.test(text[start - 1] ?? "") || /\w/.test(text[end] ?? "");
    return { put: second.trim() && !joined ? mark + second.trim() + mark : second, end };
  }
  return null;
}

interface Formula {
  tex: string;
  display: boolean;
  /** Where the text goes on; null when the formula hasn't ended. */
  end: number | null;
}

/** The formula that starts at ``start``, or null when ``opener`` doesn't start one. */
function mathAt(text: string, start: number, opener: string): Formula | null {
  const after = start + opener.length;
  if (opener === "\\begin{") {
    ENVIRONMENT.lastIndex = start;
    const name = ENVIRONMENT.exec(text)?.[1];
    if (!name) return null;
    const close = `\\end{${name}}`;
    const end = text.indexOf(close, start);
    if (end < 0) return { tex: text.slice(start), display: true, end: null };
    return { tex: text.slice(start, end + close.length), display: true, end: end + close.length };
  }
  if (opener === "$$" || opener === "\\[") {
    const end = closing(text, after, opener === "$$" ? "$$" : "\\]");
    const tex = text.slice(after, end ?? undefined);
    // Markdown also writes a plain bracket as \[, such as in "\[1\]".
    if (opener === "\\[" && !MATH_SIGNS.test(tex) && !startsLine(text, start)) return null;
    if (end !== null && tex.trim() === "") return null;
    return { tex, display: true, end: end === null ? null : end + 2 };
  }
  if (opener === "\\(") {
    const end = closing(text, after, "\\)", true);
    const tex = text.slice(after, end ?? undefined);
    if (end === null && paragraphEnd(text, after) < text.length) return null;
    return { tex, display: false, end: end === null ? null : end + 2 };
  }
  if (opener === "\\") return { tex: "", display: false, end: null }; // the text ends mid-sign
  if (opener === "$") return dollarMath(text, after);
  return null;
}

/** Math between single dollars, told from money as Pandoc does: no space just inside the dollars
 * (unless what's between them is plainly math), and no digit right after. */
function dollarMath(text: string, after: number): Formula | null {
  const end = closing(text, after, "$", true);
  if (end === null) {
    const rest = text.slice(after);
    const going =
      paragraphEnd(text, after) === text.length && !/^(?:\s|\d[\d,.]*(?:\s|$))/.test(rest);
    return going && rest.length < 400 ? { tex: rest, display: false, end: null } : null;
  }
  const tex = text.slice(after, end);
  const spaced = /^\s/.test(tex) || /\s$/.test(tex);
  const roomy = /^\s[\s\S]*\s$/.test(tex) && MATH_SIGNS.test(tex);
  if (tex.trim() === "" || (spaced && !roomy) || /\d/.test(text[end + 1] ?? "")) return null;
  return { tex, display: false, end: end + 1 };
}

/** Where ``close`` comes next, passing over escaped signs; null when it doesn't, or not in this
 * paragraph. */
function closing(text: string, from: number, close: string, inParagraph = false): number | null {
  const limit = inParagraph ? paragraphEnd(text, from) : text.length;
  for (let at = from; at < limit; at++) {
    if (text.startsWith(close, at)) return at;
    if (text[at] === "\\") at += 1;
  }
  return null;
}

function paragraphEnd(text: string, from: number): number {
  const blank = text.slice(from).search(/\n[ \t]*\n/);
  return blank < 0 ? text.length : from + blank;
}

/** Where the code that ``ticks`` open ends. A fence that hasn't closed runs to the end. */
function codeEnd(text: string, start: number, ticks: string): number {
  const after = start + ticks.length;
  const limit = ticks.length < 3 ? paragraphEnd(text, after) : text.length;
  for (const run of text.slice(after, limit).matchAll(/`+/g)) {
    if (run[0].length === ticks.length) return after + run.index + ticks.length;
  }
  return ticks.length < 3 ? after : text.length;
}

function startsLine(text: string, at: number): boolean {
  return /(?:^|\n)[ \t>]*(?:[-*+] |\d+[.)] )?[ \t]*$/.test(text.slice(0, at));
}

/** A formula the way the parser reads it: on one line, so that a line inside it that starts with
 * "-" or "=" is never taken for a list or a heading. */
function formula(text: string, start: number, tex: string, display: boolean): string {
  const line = text.slice(text.lastIndexOf("\n", start - 1) + 1, start).trimStart();
  let body = tex.replaceAll(NBSP, " ");
  if (line.startsWith(">")) body = body.replace(/\n[ \t]*(?:>[ \t]?)+/g, "\n");
  if (body.includes("\n")) body = body.replace(/(^|[^\\])%.*$/gm, "$1"); // comments
  body = body
    .replace(/\s*\n\s*/g, " ")
    .replace(/(^|[^\\])%/g, "$1\\%") // "93%" is meant as it looks, not as a comment
    .replaceAll("\\$", "\\char36 ");
  // A table ends its cells at every "|", even inside a formula.
  if (line.startsWith("|")) body = body.replace(/(^|[^\\])\|/g, "$1\\vert ");
  body = body.trim();
  return display ? `$$${body}$$` : `$${body}$`;
}

const LIST_ITEM = /^\s*(?:[-*]|\d{1,3}[.)])\s+\S/;
const TYPED_SIGN = /^(#|\+|>>>)(?=\s)/;

/** What the learner typed, ready for the parser. It is often code without a fence around it, so
 * indents stay, and "# a comment" is not a heading. */
export function asTyped(text: string): string {
  let fence = "";
  let list = false;
  const lines = text.split("\n").map((line) => {
    const mark = /^\s*(`{3,})/.exec(line)?.[1] ?? "";
    if (fence) {
      if (mark.startsWith(fence) && line.trim() === mark) fence = "";
      return line;
    }
    if (mark) {
      fence = mark;
      return line;
    }
    if (LIST_ITEM.test(line)) {
      list = true;
      return line;
    }
    if (/^\S/.test(line)) list = false;
    if (list || /^\s*\|/.test(line)) return line; // an indent in a list says what it belongs to
    return line
      .replace(/^[ \t]+/, (indent) => NBSP.repeat(indent.replaceAll("\t", "    ").length))
      .replace(/(\S) ( +)(?=\S)/g, (_, before: string, more: string) => {
        return `${before} ${NBSP.repeat(more.length)}`;
      })
      .replace(TYPED_SIGN, "\\$1");
  });
  return lines.join("\n");
}

const FORMATTED =
  /`[^`\n]+`|^\s*```|(?:^|[\s(])\*{1,2}[^\s*][^*\n]*\*{1,2}(?=$|[\s).,;:!?])|^#{2,6} \S|\[[^\]\n]+\]\(https?:|^\s*\|.*\|\s*\n\s*\|[\s:|-]+$/m;

/** Whether typed text will look different once it is sent, so that a preview helps. */
export function hasMarkup(text: string): boolean {
  return FORMATTED.test(text) || scan(asTyped(text), "show").formulas > 0;
}

/** Text with its markup left out, for names that can only be plain, such as a tooltip. */
export function plainText(text: string): string {
  return text
    .replace(/\[([^\]]+)\]\([^()\s]+(?:\([^()\s]*\)[^()\s]*)*\)/g, "$1")
    .replace(/\*\*([^*]+)\*\*|`([^`]+)`/g, (_, bold?: string, code?: string) => bold ?? code ?? "")
    .replace(/\$([^\s$](?:[^$]*[^\s$])?)\$(?!\d)/g, "$1");
}
