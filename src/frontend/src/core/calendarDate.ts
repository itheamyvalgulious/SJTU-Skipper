// Calendar dates (year/month/day) are timezone-free values. They are
// communicated as structured parts end to end and never round-tripped
// through `Date` objects, ISO instants, or the local timezone. The only
// string form allowed is the `<input type="date">` widget format, handled
// here by splitting/padding components.
export interface CalendarDate {
  year: number;
  month: number;
  day: number;
}

const DAYS_IN_MONTH = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

function isLeapYear(year: number): boolean {
  return year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
}

export function isCalendarDate(value: unknown): value is CalendarDate {
  if (!value || typeof value !== "object") return false;
  const parts = value as Partial<CalendarDate>;
  const year = parts.year;
  const month = parts.month;
  const day = parts.day;
  if (
    typeof year !== "number" ||
    typeof month !== "number" ||
    typeof day !== "number" ||
    !Number.isInteger(year) ||
    !Number.isInteger(month) ||
    !Number.isInteger(day)
  ) {
    return false;
  }
  if (year < 1 || year > 9999 || month < 1 || month > 12) return false;
  const maxDay =
    month === 2 ? (isLeapYear(year) ? 29 : 28) : (DAYS_IN_MONTH[month - 1] ?? 31);
  return day >= 1 && day <= maxDay;
}

export function calendarDateFromUnknown(value: unknown): CalendarDate | null {
  if (isCalendarDate(value)) {
    return { year: value.year, month: value.month, day: value.day };
  }
  if (typeof value === "string") return fromInputValue(value);
  return null;
}

export function fromInputValue(value: string): CalendarDate | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim());
  if (!match) return null;
  const candidate: CalendarDate = {
    year: Number(match[1]),
    month: Number(match[2]),
    day: Number(match[3]),
  };
  return isCalendarDate(candidate) ? candidate : null;
}

export function toInputValue(value: CalendarDate): string {
  const year = String(value.year).padStart(4, "0");
  const month = String(value.month).padStart(2, "0");
  const day = String(value.day).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function formatCalendarDate(value: CalendarDate | null | undefined): string {
  return value ? toInputValue(value) : "";
}

export function compareCalendarDate(left: CalendarDate, right: CalendarDate): number {
  if (left.year !== right.year) return left.year - right.year;
  if (left.month !== right.month) return left.month - right.month;
  return left.day - right.day;
}
