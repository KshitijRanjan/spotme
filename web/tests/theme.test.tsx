import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

// `?raw` on .css is processed by vitest's CSS pipeline (returns ""), so read from disk.
const themeCss = readFileSync(resolve(__dirname, "../app/theme.css"), "utf8");
const layoutSrc = readFileSync(resolve(__dirname, "../app/layout.tsx"), "utf8");

const TOKENS = [
  "--bg", "--surface", "--ink", "--muted", "--accent", "--accent-hover",
  "--line", "--radius", "--font-serif", "--font-sans", "--ease", "--dur",
];

describe("theme", () => {
  it("theme tokens exist on :root", () => {
    const root = /:root\s*\{([^}]*)\}/.exec(themeCss)?.[1] ?? "";
    for (const t of TOKENS) expect(root, t).toMatch(new RegExp(`${t}\\s*:`));
    expect(root).toMatch(/--bg:\s*#faf9f5/i);
    expect(root).toMatch(/--ink:\s*#1f1e1d/i);
    expect(root).toMatch(/--line:\s*#e8e6dc/i);
    expect(root).toMatch(/--radius:\s*14px/);
  });

  it("layout preloads both fonts with font-display swap", () => {
    const faces = (themeCss.match(/@font-face\s*\{[^}]*\}/g) ?? []).filter((f) => f.includes(".woff2"));
    expect(faces.length).toBeGreaterThanOrEqual(2);
    for (const f of faces) expect(f).toMatch(/font-display:\s*swap/);
    expect(themeCss).toContain("/fonts/newsreader-latin-wght-normal.woff2");
    expect(themeCss).toContain("/fonts/inter-latin-wght-normal.woff2");
    for (const file of ["newsreader-latin-wght-normal.woff2", "inter-latin-wght-normal.woff2"]) {
      const re = new RegExp(`<link[^>]*href="/fonts/${file}"[^>]*>`);
      const link = re.exec(layoutSrc)?.[0] ?? "";
      expect(link, file).toMatch(/rel="preload"/);
      expect(link).toMatch(/as="font"/);
      expect(link).toMatch(/type="font\/woff2"/);
      expect(link).toMatch(/crossOrigin="anonymous"/);
    }
  });

  it("fade-up animation disabled under prefers-reduced-motion", () => {
    expect(themeCss).toMatch(/\.fade-up\s*\{[^}]*animation:/);
    const i = themeCss.indexOf("@media (prefers-reduced-motion: reduce)");
    expect(i).toBeGreaterThan(-1);
    const block = themeCss.slice(i);
    expect(block).toMatch(/animation:\s*none\s*!important/);
    expect(block).toMatch(/transition:\s*none\s*!important/);
  });
});
