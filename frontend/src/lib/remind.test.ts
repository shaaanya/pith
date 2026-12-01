import { dayAt, fromInput, remindDay, remindLine, toInput } from "./remind";

describe("reminder dates", () => {
  const now = new Date(2026, 11, 8, 15, 30); // Tue 8 Dec, mid-afternoon, local time

  it("sends local midnight with the local offset", () => {
    const at = dayAt(now, 1);
    expect(at).toMatch(/^2026-12-09T00:00:00[+-]\d{2}:\d{2}$/);
    expect(new Date(at).getTime()).toBe(new Date(2026, 11, 9).getTime());
  });

  it("counts Tomorrow and Next week across a month end", () => {
    expect(toInput(dayAt(new Date(2026, 11, 31), 1))).toBe("2027-01-01");
    expect(toInput(dayAt(now, 7))).toBe("2026-12-15");
  });

  it("reads a date input and refuses what is not a day", () => {
    expect(toInput(fromInput("2026-12-09"))).toBe("2026-12-09");
    expect(fromInput("2026-02-30")).toBeNull();
    expect(fromInput("")).toBeNull();
    expect(toInput(null)).toBe("");
  });

  it("says the day calmly", () => {
    const at = dayAt(now, 1);
    expect(remindDay(at)).toBe("Wed 9 Dec");
    expect(remindLine(at)).toBe("I'll bring this back on Wed 9 Dec.");
  });
});
