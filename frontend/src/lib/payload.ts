import type { Payload, PayloadValue } from "./types";

/** Fields that stay text when emptied; every other empty field means "no value". */
const TEXT_FIELDS = new Set(["title", "summary", "subject", "body", "start", "end"]);

export function toInput(value: PayloadValue | undefined): string {
  if (Array.isArray(value)) return value.join("\n");
  return value === null || value === undefined ? "" : String(value);
}

function fromInput(name: string, text: string, original: PayloadValue | undefined): PayloadValue {
  if (Array.isArray(original)) {
    return text
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
  }
  return text.trim() === "" && !TEXT_FIELDS.has(name) ? null : text;
}

/** Only the fields the reviewer changed, converted back to their original kind. */
export function changedFields(original: Payload, inputs: Record<string, string>): Payload {
  const changes: Payload = {};
  for (const [name, text] of Object.entries(inputs)) {
    if (text !== toInput(original[name])) changes[name] = fromInput(name, text, original[name]);
  }
  return changes;
}
