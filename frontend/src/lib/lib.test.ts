import { describe, expect, it } from "vitest";
import { errorMessage } from "./api";
import { age, humanize, percent, policyReasons, showValue, usd } from "./format";
import { highlight } from "./highlight";
import { changedFields, toInput } from "./payload";
import { niceTicks } from "./scale";
import type { Action } from "./types";

describe("highlight", () => {
  it("marks a quote despite case and whitespace differences, and keeps the text intact", () => {
    const text = "Hi,\nAmount  due:\nINR 18,450.00 today";
    const parts = highlight(text, { amount: ["amount due: INR 18,450.00"] });
    expect(parts.map((p) => p.text).join("")).toBe(text);
    expect(parts.filter((p) => p.fields.length).map((p) => p.text)).toEqual([
      "Amount  due:\nINR 18,450.00",
    ]);
  });

  it("splits overlapping quotes and lists both fields", () => {
    const parts = highlight("INR 100 total", { amount: ["INR 100"], currency: ["INR"] });
    expect(parts).toEqual([
      { text: "INR", fields: ["amount", "currency"] },
      { text: " 100", fields: ["amount"] },
      { text: " total", fields: [] },
    ]);
  });

  it("stays aligned after characters that lower-case to two units, and after emoji", () => {
    const parts = highlight("İ 😀 pay INR 5 now", { amount: ["INR 5"] });
    expect(parts.find((p) => p.fields.length)?.text).toBe("INR 5");
  });

  it("ignores quotes that are missing or empty", () => {
    expect(highlight("abc", { x: ["zzz", "  "] })).toEqual([{ text: "abc", fields: [] }]);
    expect(highlight("", { x: ["a"] })).toEqual([]);
  });
});

describe("payload edits", () => {
  const original = { title: "A", product: null, line_items: ["x"], amount: "5" };

  it("sends only what changed", () => {
    const inputs = { title: "A", product: "", line_items: "x", amount: "6" };
    expect(changedFields(original, inputs)).toEqual({ amount: "6" });
  });

  it("converts lists and cleared values", () => {
    const inputs = { title: "", line_items: "x\n\n y ", amount: " " };
    expect(changedFields(original, inputs)).toEqual({
      title: "",
      line_items: ["x", "y"],
      amount: null,
    });
    expect(toInput(undefined)).toBe("");
  });
});

describe("niceTicks", () => {
  it("covers the maximum with clean steps", () => {
    expect(niceTicks(7, true)).toEqual([0, 2, 4, 6, 8]);
    expect(niceTicks(2, true)).toEqual([0, 1, 2]);
    expect(niceTicks(0.0071, false)).toEqual([0, 0.002, 0.004, 0.006, 0.008]);
    expect(niceTicks(0, true)).toEqual([0]);
  });
});

describe("formatting", () => {
  it("formats ages, money, rates and values", () => {
    const now = Date.parse("2026-01-02T12:00:00Z");
    expect(age("2026-01-02T11:59:50Z", now)).toBe("just now");
    expect(age("2026-01-02T11:15:00Z", now)).toBe("45 min");
    expect(age("2026-01-01T12:00:00Z", now)).toBe("24 h");
    expect(age("2025-12-28T12:00:00Z", now)).toBe("5 days");
    expect([usd(null), usd(0), usd(0.00072), usd(1.5)]).toEqual(["–", "$0", "$0.00072", "$1.50"]);
    expect([percent(null), percent(0.666)]).toEqual(["–", "67%"]);
    expect([showValue([]), showValue(["a", "b"]), showValue(0)]).toEqual(["–", "a, b", "0"]);
    expect(humanize("invoice_number")).toBe("Invoice number");
    expect(humanize("gst_number")).toBe("GST number");
  });

  it("hides the starting tier unless it is the only reason", () => {
    const action = (tier: string, rules: string[], reasons: string[]) =>
      ({ risk_tier: tier, policy_rule_ids: rules, policy_reasons: reasons }) as Action;
    expect(policyReasons(action("high", ["base.x", "limit"], ["base", "too much"]))).toEqual([
      "too much",
    ]);
    expect(policyReasons(action("medium", ["base.x"], ["base"]))).toHaveLength(1);
    expect(policyReasons(action("low", ["base.x"], ["base"]))).toEqual([]);
  });

  it("explains API errors", () => {
    expect(errorMessage("nope")).toBe("nope");
    expect(errorMessage([{ field: "amount", problem: "bad" }])).toBe("amount: bad");
    expect(errorMessage([{ loc: ["body", "x"], msg: "missing" }])).toBe("x: missing");
    expect(errorMessage(undefined)).toBe("Something went wrong");
  });
});
