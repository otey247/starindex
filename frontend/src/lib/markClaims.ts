/**
 * Rehype plugin that marks sentences of a rendered answer which the fact checker flagged.
 *
 * The checker reports each claim as the sentence it read in the markdown source. The rendered
 * tree no longer has the markdown syntax, so both sides are compared with emphasis markers and
 * whitespace removed, and citations in their linked form. A claim is marked only when it occurs
 * exactly once inside a single block (paragraph, list item, cell, heading); anything less
 * certain is left unmarked — a wrong highlight is worse than none.
 */
import { linkifyCitations } from "./citations";

interface HNode {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: HNode[];
}

const BLOCKS = new Set(["p", "li", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "dd", "dt"]);
const BOUNDARY = new Set([...BLOCKS, "ul", "ol", "table", "thead", "tbody", "tr", "pre", "div", "dl", "hr"]);
const DROPPED = /[\s*_`\\]/;

interface Ch {
  c: string;
  node: HNode | null;
  parent: HNode | null;
  offset: number;
}

/** Comparable form of a claim: citations expanded like the renderer does, syntax and spaces removed. */
export function normalizeClaim(claim: string): string {
  const linked = linkifyCitations(claim)
    .replace(/\[(E\d+)\]\(#cite-E\d+\)/g, "[$1]")
    .replace(/\[unverified\]\(#unverified\)/gi, "[unverified]");
  let out = "";
  for (const c of linked) if (!DROPPED.test(c)) out += c;
  return out;
}

function collect(node: HNode, parent: HNode | null, out: Ch[], root: boolean): void {
  if (node.type === "text") {
    const value = node.value ?? "";
    for (let i = 0; i < value.length; i++) {
      const c = value[i]!;
      if (!DROPPED.test(c)) out.push({ c, node, parent, offset: i });
    }
    return;
  }
  if (node.type !== "element") return;
  if (!root && BOUNDARY.has(node.tagName ?? "")) return;
  if (node.tagName === "a") {
    const href = String(node.properties?.href ?? "");
    const cite = /^#cite-(E\d+)$/.exec(href);
    const atom = cite ? `[${cite[1]}]` : href === "#unverified" ? "[unverified]" : null;
    if (atom) {
      for (const c of atom) out.push({ c, node: null, parent: null, offset: 0 });
      return;
    }
  }
  for (const child of node.children ?? []) collect(child, node, out, false);
}

function blocks(node: HNode, out: HNode[]): void {
  if (node.type === "element" && node.tagName === "pre") return;
  if (node.type === "element" && BLOCKS.has(node.tagName ?? "")) out.push(node);
  for (const child of node.children ?? []) blocks(child, out);
}

function countOccurrences(hay: string, needle: string): number {
  let n = 0;
  for (let at = hay.indexOf(needle); at !== -1; at = hay.indexOf(needle, at + 1)) n++;
  return n;
}

function wrap(chars: Ch[], index: number): void {
  // group the covered characters per text node, then split each node around its covered span
  const spans = new Map<HNode, { parent: HNode; from: number; to: number }>();
  for (const ch of chars) {
    if (!ch.node || !ch.parent) continue;
    const span = spans.get(ch.node);
    if (span) {
      span.from = Math.min(span.from, ch.offset);
      span.to = Math.max(span.to, ch.offset + 1);
    } else spans.set(ch.node, { parent: ch.parent, from: ch.offset, to: ch.offset + 1 });
  }
  for (const [node, { parent, from, to }] of spans) {
    const value = node.value ?? "";
    const at = parent.children?.indexOf(node) ?? -1;
    if (at === -1) continue;
    const parts: HNode[] = [];
    if (from > 0) parts.push({ type: "text", value: value.slice(0, from) });
    parts.push({ type: "element", tagName: "mark", properties: { dataFactMark: String(index) }, children: [{ type: "text", value: value.slice(from, to) }] });
    if (to < value.length) parts.push({ type: "text", value: value.slice(to) });
    parent.children!.splice(at, 1, ...parts);
  }
}

/** Mutates the tree; returns the indexes of the claims that were marked. */
export function markClaims(tree: HNode, claims: string[]): number[] {
  const marked: number[] = [];
  claims.forEach((claim, index) => {
    const needle = normalizeClaim(claim);
    if (needle.length < 12) return;
    const list: HNode[] = [];
    blocks(tree, list);
    let total = 0;
    let hit: { chars: Ch[]; at: number } | null = null;
    for (const block of list) {
      const chars: Ch[] = [];
      collect(block, null, chars, true);
      const hay = chars.map((ch) => ch.c).join("");
      const n = countOccurrences(hay, needle);
      if (n === 0) continue;
      total += n;
      if (!hit) hit = { chars, at: hay.indexOf(needle) };
    }
    if (total !== 1 || !hit) return;
    wrap(hit.chars.slice(hit.at, hit.at + needle.length), index);
    marked.push(index);
  });
  return marked;
}

export function rehypeMarkClaims(claims: string[]) {
  return (tree: unknown) => {
    if (claims.length) markClaims(tree as HNode, claims);
  };
}
