import { describe, expect, it } from "vitest";
import { clipboardFiles, pastedName } from "./capture-files";

const at = new Date(2026, 11, 9, 8, 5, 3);
const png = (name = "image.png", type = "image/png") => new File(["x"], name, { type });

describe("pastedName", () => {
  it("gives a generic clipboard image a timestamped name", () => {
    expect(pastedName(png(), at)).toBe("pasted-20261209-080503.png");
  });
  it("maps the mime type to an extension", () => {
    expect(pastedName(png("image.jpeg", "image/jpeg"), at)).toBe("pasted-20261209-080503.jpg");
    expect(pastedName(png("image.svg", "image/svg+xml"), at)).toBe("pasted-20261209-080503.svg");
  });
  it("keeps a real file name", () => {
    expect(pastedName(png("diagram.png"), at)).toBe("diagram.png");
  });
  it("keeps several files from one paste apart", () => {
    expect(pastedName(png(), at, 0)).not.toBe(pastedName(png(), at, 1));
  });
});

describe("clipboardFiles", () => {
  it("is empty for a text-only clipboard", () => {
    expect(clipboardFiles(null)).toEqual([]);
    expect(clipboardFiles({ files: [] } as unknown as DataTransfer)).toEqual([]);
  });
  it("keeps names apart across pastes in the same second", () => {
    const later = new Date(2026, 11, 9, 9, 0, 0);
    const one = clipboardFiles({ files: [png()] } as unknown as DataTransfer, later);
    const two = clipboardFiles({ files: [png()] } as unknown as DataTransfer, later);
    expect(one[0]!.name).not.toBe(two[0]!.name);
  });
  it("renames generic images and keeps type and content", () => {
    const [a, b, c] = clipboardFiles({ files: [png(), png(), png("a.pdf", "application/pdf")] } as unknown as DataTransfer, at);
    expect([a!.name, b!.name, c!.name]).toEqual(["pasted-20261209-080503.png", "pasted-20261209-080503-2.png", "a.pdf"]);
    expect(a!.type).toBe("image/png");
  });
});
