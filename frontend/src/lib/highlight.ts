export interface Segment {
  text: string;
  /** Names of the extracted fields this text supports; empty for plain text. */
  fields: string[];
}

/** Lower-case and collapse whitespace, remembering where each character came from. */
function normalize(text: string): { value: string; offsets: number[] } {
  let value = "";
  const offsets: number[] = [];
  let previousSpace = false;
  for (let i = 0; i < text.length; i++) {
    const isSpace = /\s/.test(text.charAt(i));
    if (isSpace && previousSpace) continue;
    // Lower-casing can yield more than one UTF-16 unit; each needs its own offset.
    const lower = isSpace ? " " : text.charAt(i).toLowerCase();
    for (let unit = 0; unit < lower.length; unit++) offsets.push(i);
    value += lower;
    previousSpace = isSpace;
  }
  return { value, offsets };
}

/** Split `text` into segments, marking every quote the classifier gave as evidence. */
export function highlight(text: string, evidence: Record<string, string[]>): Segment[] {
  const source = normalize(text);
  const ranges: { start: number; end: number; field: string }[] = [];
  for (const [field, quotes] of Object.entries(evidence)) {
    for (const quote of quotes) {
      const needle = normalize(quote.trim()).value;
      if (!needle) continue;
      const at = source.value.indexOf(needle);
      if (at < 0) continue;
      const start = source.offsets[at];
      const last = source.offsets[at + needle.length - 1];
      if (start !== undefined && last !== undefined) ranges.push({ start, end: last + 1, field });
    }
  }
  const cuts = new Set([0, text.length]);
  for (const range of ranges) cuts.add(range.start).add(range.end);
  const points = [...cuts].sort((a, b) => a - b);
  return points.slice(0, -1).map((start, index) => {
    const end = points[index + 1] ?? text.length;
    const covering = ranges.filter((r) => r.start <= start && r.end >= end).map((r) => r.field);
    return { text: text.slice(start, end), fields: [...new Set(covering)] };
  });
}
