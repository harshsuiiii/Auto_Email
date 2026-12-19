import { humanize } from "@/lib/format";
import { highlight } from "@/lib/highlight";

/** Untrusted text, shown as plain text with the classifier's evidence marked. */
export function EvidenceText({
  text,
  evidence,
}: {
  text: string;
  evidence: Record<string, string[]>;
}) {
  return (
    <div className="text-sm leading-relaxed break-words whitespace-pre-wrap">
      {highlight(text, evidence).map((part, index) =>
        part.fields.length ? (
          <mark
            key={index}
            title={`Evidence for: ${part.fields.map(humanize).join(", ")}`}
            className="rounded-sm bg-evidence text-ink"
          >
            {part.text}
          </mark>
        ) : (
          <span key={index}>{part.text}</span>
        ),
      )}
    </div>
  );
}
