import { describe, expect, test } from "bun:test";
import {
  calendarDateFromUnknown,
  compareCalendarDate,
  formatCalendarDate,
  fromInputValue,
  isCalendarDate,
  toInputValue,
} from "./calendarDate.ts";

describe("calendarDate", () => {
  test("round-trips the input-widget format by components only", () => {
    const value = fromInputValue("2026-11-05");
    expect(value).toEqual({ year: 2026, month: 11, day: 5 });
    expect(value && toInputValue(value)).toBe("2026-11-05");
    expect(formatCalendarDate(null)).toBe("");
  });

  test("rejects non-padded, impossible, and datetime-shaped values", () => {
    expect(fromInputValue("2026-1-5")).toBeNull();
    expect(fromInputValue("2026-02-30")).toBeNull();
    expect(fromInputValue("2026-11-05T00:00:00Z")).toBeNull();
    expect(fromInputValue("")).toBeNull();
    expect(calendarDateFromUnknown({ year: 2026, month: 2, day: 30 })).toBeNull();
    expect(calendarDateFromUnknown({ year: 2024, month: 2, day: 29 })).toEqual({
      year: 2024,
      month: 2,
      day: 29,
    });
    expect(isCalendarDate({ year: 2026, month: 13, day: 1 })).toBe(false);
  });

  test("compares by components across month and year boundaries", () => {
    const a = { year: 2026, month: 12, day: 31 };
    const b = { year: 2027, month: 1, day: 1 };
    expect(compareCalendarDate(a, b)).toBeLessThan(0);
    expect(compareCalendarDate(b, a)).toBeGreaterThan(0);
    expect(compareCalendarDate(a, { ...a })).toBe(0);
  });
});
