import { humanize, showValue } from "@/lib/format";
import { toInput } from "@/lib/payload";
import type { Action } from "@/lib/types";
import { Field, inputClass } from "./ui";

const LONG_FIELDS = new Set(["body", "summary", "need"]);
const URGENCIES = ["low", "medium", "high"];

export function PayloadView({ action }: { action: Action }) {
  const entries = Object.entries(action.payload);
  if (entries.length === 0) return null;
  return (
    <dl className="grid grid-cols-[minmax(7rem,auto)_1fr] gap-x-4 gap-y-1 text-sm">
      {entries.map(([name, value]) => (
        <div key={name} className="contents">
          <dt className="text-muted">{humanize(name)}</dt>
          <dd className="break-words whitespace-pre-wrap">{showValue(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

export function PayloadForm({
  action,
  inputs,
  onChange,
}: {
  action: Action;
  inputs: Record<string, string>;
  onChange: (name: string, text: string) => void;
}) {
  return (
    <div className="space-y-3">
      {Object.entries(action.payload).map(([name, value]) => {
        const label = humanize(name) + (Array.isArray(value) ? " (one per line)" : "");
        if (action.locked_fields.includes(name)) {
          return (
            <p key={name} className="text-sm">
              <span className="text-muted">{label} (fixed): </span>
              {showValue(value)}
            </p>
          );
        }
        const common = {
          className: inputClass,
          value: inputs[name] ?? toInput(value),
          onChange: (event: { target: { value: string } }) => onChange(name, event.target.value),
        };
        return (
          <Field key={name} label={label}>
            {name === "urgency" ? (
              <select {...common}>
                {URGENCIES.map((level) => (
                  <option key={level} value={level}>
                    {humanize(level)}
                  </option>
                ))}
              </select>
            ) : LONG_FIELDS.has(name) || Array.isArray(value) ? (
              <textarea rows={name === "body" ? 9 : 3} {...common} />
            ) : (
              <input type="text" {...common} />
            )}
          </Field>
        );
      })}
    </div>
  );
}
