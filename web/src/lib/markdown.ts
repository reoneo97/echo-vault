import MarkdownIt from "markdown-it";

// Raw HTML off: tutor text is model output. Math ($…$, $$…$$) is pulled out before markdown-it so
// underscores / backslashes inside it survive, then KaTeX renders it (components/Html.tsx).
const md = new MarkdownIt({ html: false, linkify: true, breaks: true });
const MATH = /\$\$[\s\S]+?\$\$|(?<![\\$])\$(?!\s)[^$\n]+?(?<!\s)\$/g;
const OPEN = "", CLOSE = "";

const escape = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export function renderMarkdown(text: string): string {
  const math: string[] = [];
  const protectedText = text.replace(MATH, (m) => `${OPEN}${math.push(m) - 1}${CLOSE}`);
  return md.render(protectedText).replace(new RegExp(`${OPEN}(\\d+)${CLOSE}`, "g"), (_, i) => escape(math[Number(i)]));
}
