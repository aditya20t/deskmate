import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, test } from "vitest";
import { Inline, Rich, Typed } from "./Markdown";
import { hasMarkup, plainText } from "./markup";

/** The HTML, with each formula shortened to what it was made from: ⟨x^2⟩, or ⟪x^2⟫ when it stands
 * on its own line. A formula that can't be read becomes ⟨?...⟩. */
function html(node: ReactNode): string {
  const page = renderToStaticMarkup(node)
    .replace(/<span class="katex-error"[^>]*>(.*?)<\/span>/gs, "⟨?$1⟩")
    .replace(
      /<span class="katex"><span class="katex-mathml">.*?<annotation encoding="application\/x-tex">(.*?)<\/annotation>.*?<\/math><\/span>/gs,
      "⟨$1⟩",
    );
  return withoutLayout(page)
    .replace(/<span class="katex-display">⟨(.*?)⟩<\/span>/gs, "⟪$1⟫")
    .replace(/^<div class="rich[^>]*>|<\/div>$/g, "")
    .replaceAll("&lt;", "<")
    .replaceAll("&gt;", ">")
    .replaceAll("&quot;", '"')
    .replaceAll("&#x27;", "'")
    .replaceAll("&amp;", "&");
}

/** Drop KaTeX's visual half of each formula, and the end of the span that holds it. */
function withoutLayout(page: string): string {
  const start = page.indexOf('<span class="katex-html"');
  if (start < 0) return page;
  let depth = 0;
  const tags = /<(\/?)span[^>]*?>/g;
  tags.lastIndex = start;
  for (let tag = tags.exec(page); tag; tag = tags.exec(page)) {
    depth += tag[1] ? -1 : 1;
    if (depth < 0) return page.slice(0, start) + withoutLayout(page.slice(tags.lastIndex));
  }
  return page;
}

const rich = (text: string) => html(<Rich text={text} />);
const live = (text: string) => html(<Rich text={text} live />);
const typed = (text: string) => html(<Typed text={text} />);
const inline = (text: string) => html(<Inline text={text} />);

describe("math in a reply", () => {
  test.each([
    ["dollars", "the $\\sqrt{d_k}$ term", "<p>the ⟨\\sqrt{d_k}⟩ term</p>"],
    ["round brackets", "the \\(\\sqrt{d_k}\\) term", "<p>the ⟨\\sqrt{d_k}⟩ term</p>"],
    ["spaces inside", "let $ x + 1 $ be", "<p>let ⟨x + 1⟩ be</p>"],
    ["a formula in bold", "**The $n^2$ term**", "<p><strong>The ⟨n^2⟩ term</strong></p>"],
    ["right before a word", "the $n$th and $k$-NN", "<p>the ⟨n⟩th and ⟨k⟩-NN</p>"],
    ["a percent sign", "about $93%$ of it", "<p>about ⟨93\\%⟩ of it</p>"],
    ["a dollar inside", "so $\\$5 + x$", "<p>so ⟨\\char36 5 + x⟩</p>"],
    ["a line break inside", "so $a\n+ b$ holds", "<p>so ⟨a + b⟩ holds</p>"],
  ])("inline: %s", (_, text, expected) => {
    expect(rich(text)).toBe(expected);
  });

  test.each([
    ["on one line", "$$E = mc^2$$"],
    ["on its own lines", "$$\nE = mc^2\n$$"],
    ["in square brackets", "\\[ E = mc^2 \\]"],
    ["in square brackets, over lines", "\\[\nE = mc^2\n\\]"],
    ["started beside the dollars", "$$E\n= mc^2$$"],
  ])("display: %s", (_, text) => {
    expect(rich(text)).toBe("<p>⟪E = mc^2⟫</p>");
  });

  test("display math inside a sentence, a list and a quote", () => {
    expect(rich("So $$x$$ holds")).toBe("<p>So ⟪x⟫ holds</p>");
    expect(rich("1. First\n   $$x\n   - y$$\n2. Second")).toBe(
      "<ol>\n<li>First\n⟪x - y⟫</li>\n<li>Second</li>\n</ol>",
    );
    expect(rich("> $$x\n> - y$$")).toBe("<blockquote>\n<p>⟪x - y⟫</p>\n</blockquote>");
  });

  test("environments, with or without dollars", () => {
    const aligned = "\\begin{aligned} a &= b \\\\ &= c \\end{aligned}";
    const overLines = "\\begin{aligned}\na &= b \\\\\n&= c\n\\end{aligned}";
    expect(rich(`$$${overLines}$$`)).toBe(`<p>⟪${aligned}⟫</p>`);
    expect(rich(overLines)).toBe(`<p>⟪${aligned}⟫</p>`);
    expect(rich("$$\na % the first\n+ b\n$$")).toBe("<p>⟪a + b⟫</p>");
  });

  test("a bar inside a formula doesn't end a table cell", () => {
    expect(rich("| a | b |\n|---|---|\n| $|x|$ | $p(y|x)$ |")).toContain(
      "<td>⟨\\vert x\\vert⟩</td><td>⟨p(y\\vert x)⟩</td>",
    );
  });

  test("LaTeX for words, as in abstracts", () => {
    expect(rich("\\textbf{no} loss, \\emph{less} memory, \\textsc{Ours}, 59.2\\% of it")).toBe(
      "<p><strong>no</strong> loss, <em>less</em> memory, Ours, 59.2% of it</p>",
    );
    expect(inline("\\textbf{X}LNet is ``fit for purpose''")).toBe("XLNet is “fit for purpose”");
    expect(inline("at \\href{https://a.b/c}{our site}")).toContain(">our site</a>");
  });

  test("a formula KaTeX can't read shows as it was written", () => {
    expect(rich("so $\\frac{a$ ok")).toBe("<p>so ⟨?\\frac{a⟩ ok</p>");
  });
});

describe("dollars and brackets that aren't math", () => {
  test.each([
    "It costs $5 and then $10 more",
    "from $20-$30 a month",
    "between $5M and $10M",
    "set $HOME and $PATH",
    "just one $ sign",
    "two $$ signs",
  ])("%s", (text) => {
    expect(rich(text)).toBe(`<p>${text}</p>`);
    expect(inline(text)).toBe(text);
    expect(typed(text)).toBe(`<p>${text}</p>`);
  });

  test("money beside math", () => {
    expect(rich("It costs $5 and $x$ is 3")).toBe("<p>It costs $5 and ⟨x⟩ is 3</p>");
  });

  test("code keeps its dollars and backslashes", () => {
    expect(rich("run `echo $A $B` now")).toBe("<p>run <code>echo $A $B</code> now</p>");
    expect(rich("```sh\necho $A$ \\(x\\)\n```")).toContain("echo $A$ \\(x\\)");
    expect(rich("```sh\necho $A$ \\(x\\)")).toContain("echo $A$ \\(x\\)");
  });

  test("a bracket with a backslash is a bracket", () => {
    expect(rich("as shown \\[1\\]")).toBe("<p>as shown [1]</p>");
  });
});

describe("a reply while it is written", () => {
  test.each([
    ["so $\\frac{a", "<p>so </p>"],
    ["so $", "<p>so </p>"],
    ["so\n\n$$\n\\frac{a}{b", "<p>so</p>"],
    ["so \\[ x = ", "<p>so </p>"],
    ["so \\", "<p>so </p>"],
    ["it costs $5 and then", "<p>it costs $5 and then</p>"],
    ["so $x$ and", "<p>so ⟨x⟩ and</p>"],
  ])("%j", (text, expected) => {
    expect(live(text).replace(" </p>", "</p>")).toBe(expected.replace(" </p>", "</p>"));
  });
});

describe("what the learner typed", () => {
  test("math, bold and code", () => {
    expect(typed("is $x^2$ **always** in `O(n)`?")).toBe(
      "<p>is ⟨x^2⟩ <strong>always</strong> in <code>O(n)</code>?</p>",
    );
  });

  test("lines stay lines", () => {
    expect(typed("one\ntwo $x$\nthree")).toBe("<p>one<br/>\ntwo ⟨x⟩<br/>\nthree</p>");
  });

  test("code without a fence keeps its indents and signs", () => {
    const code =
      "# setup\ndef f(*args, **kwargs):\n    # add\n    return a*b*c  # done\n\n    x = 2**3**4";
    const kept = typed(code).replaceAll("<br/>", "").replaceAll("</p>\n<p>", "\n\n");
    expect(kept.replaceAll("\u00a0", " ")).toBe(`<p>${code}</p>`);
  });

  test("signs in names and products aren't emphasis", () => {
    const text = "__init__ is O(n*m*k), and memo[i](n) < 5 > 3 <b>";
    expect(typed(text)).toBe(`<p>${text}</p>`);
  });

  test("lists, nested and numbered", () => {
    expect(typed("Steps:\n1. sort\n2. scan\n   - left\n   - right")).toBe(
      "<p>Steps:</p>\n<ol>\n<li>sort</li>\n<li>scan\n" +
        "<ul>\n<li>left</li>\n<li>right</li>\n</ul>\n</li>\n</ol>",
    );
  });

  test("an answer over lines that start with a sign", () => {
    expect(typed("a\n+ b\n= c\n---")).toContain("a<br/>\n+ b<br/>\n= c");
  });

  test("an unfinished formula shows in the preview once there is math in it", () => {
    const preview = (text: string) => html(<Typed text={text} unfinished="show" />);
    expect(preview("so $\\sqrt{d_k}")).toBe("<p>so ⟨\\sqrt{d_k}⟩</p>");
    expect(preview("it costs $5 and")).toBe("<p>it costs $5 and</p>");
  });

  test.each([
    ["plain words", false],
    ["- a list\n- of things", false],
    ["it costs $5 and $10", false],
    ["a*b*c and __init__", false],
    ["so $\\sqrt{d_k}$", true],
    ["so $\\sqrt{d_k", true],
    ["so \\(x\\)", true],
    ["use `dict`", true],
    ["**no**", true],
    ["```py\nx = 1", true],
  ])("previewed: %j is %s", (text, shown) => {
    expect(hasMarkup(text)).toBe(shown);
  });
});

describe("one line", () => {
  test.each([
    ["Scaling by $\\sqrt{d_k}$", "Scaling by ⟨\\sqrt{d_k}⟩"],
    [
      "the **off-diagonal** term in `softmax`",
      "the <strong>off-diagonal</strong> term in <code>softmax</code>",
    ],
    ["so $$x$$ holds", "so ⟨x⟩ holds"],
    ["1. First things", "1. First things"],
    ["# of heads - and more", "# of heads - and more"],
    ["O(n*m*k) and snake_case_name", "O(n*m*k) and snake_case_name"],
    ["a < b & c", "a < b & c"],
    ["over\ntwo lines of $x$", "over two lines of ⟨x⟩"],
  ])("%j", (text, expected) => {
    expect(inline(text)).toBe(expected);
  });

  test("links, solved links, and links shown as words", () => {
    const url = "https://leetcode.com/problems/two-sum/";
    const text = `[Two Sum](${url}) and [notes](notes.md)`;
    const link = `<a href="${url}" target="_blank" rel="noreferrer">`;
    expect(inline(text)).toBe(`${link}Two Sum</a> and notes`);
    expect(html(<Inline text={text} links={false} />)).toBe("Two Sum and notes");
    const solved = html(<Inline text={text} solved={[url]} />);
    expect(solved).toContain('class="solved"');
    expect(solved).toContain("Solved: </span>Two Sum</a>");
  });

  test("the plain words, for a tooltip", () => {
    expect(plainText("[Two Sum](https://x.y/a) by **$n^2$** and `dict`, for $5")).toBe(
      "Two Sum by n^2 and dict, for $5",
    );
  });
});
