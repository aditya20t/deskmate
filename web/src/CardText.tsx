import { lazy, Suspense } from "react";
import { Block } from "./Markdown";

// The math renderer is large, so it loads only for cards that have math.
const Rich = lazy(() => import("./Rich").then((module) => ({ default: module.Rich })));

const MATH = /\$\$[\s\S]+?\$\$|\$[^\s$][^$\n]*?\$|\\\(|\\\[/;

/** A card's question or answer: plain text and code, or Markdown with math when it has some. */
export function CardText({ text }: { text: string }) {
  if (!MATH.test(text)) return <Block text={text} />;
  return (
    <Suspense fallback={<Block text={text} />}>
      <Rich text={text} />
    </Suspense>
  );
}
