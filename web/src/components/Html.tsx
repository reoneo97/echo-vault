import { useLayoutEffect, useRef } from "react";
import renderMathInElement from "katex/contrib/auto-render";

const DELIMITERS = [
  { left: "$$", right: "$$", display: true },
  { left: "$", right: "$", display: false },
];

/** Server-rendered markdown (raw HTML disabled server-side) with KaTeX for $…$ math. */
export function Html({ html, className = "prose", inline = false }: { html: string; className?: string; inline?: boolean }) {
  const ref = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    if (!ref.current) return;
    try {
      renderMathInElement(ref.current, { delimiters: DELIMITERS, throwOnError: false });
    } catch {
      /* leave raw text */
    }
  }, [html]);
  const Tag = inline ? "span" : "div";
  return <Tag ref={ref as never} className={className} dangerouslySetInnerHTML={{ __html: html }} />;
}

/** Plain text that may contain math (choices, raw fields). */
export function MathText({ text, className }: { text: string; className?: string }) {
  const escaped = text.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]!);
  return <Html html={escaped} className={className ?? ""} inline />;
}
