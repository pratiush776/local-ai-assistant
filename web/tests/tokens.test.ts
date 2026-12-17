import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import { cssTimeMs } from '../src/theme/motion'

const SRC = join(import.meta.dirname, '..', 'src')
const TOKENS = join(SRC, 'theme', 'tokens.css')
const NAMES = ['bone', 'paper', 'tint', 'rule', 'ink', 'ink-muted', 'amber', 'now-line', 'bubble', 'on-bubble', 'danger', 'on-danger']

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    return statSync(path).isDirectory() ? files(path) : [path]
  })
}

/** Ways a colour can be written without naming a token. */
const COLOUR_VALUE = [
  /#[0-9a-f]{3,8}\b/i,
  /\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix)\(/i,
  // Tailwind's built-in colours (cleared from the theme, but a class could still name one).
  /\b(?:bg|text|border|fill|stroke|outline|ring|decoration|from|to|via|shadow)-(?:white|black|(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3})\b/,
]

describe('the Token Rule', () => {
  it('no colour value appears in src/ outside theme/tokens.css', () => {
    const offences: string[] = []
    for (const path of files(SRC)) {
      if (path === TOKENS) continue
      readFileSync(path, 'utf8')
        .split('\n')
        .forEach((line, index) => {
          if (COLOUR_VALUE.some((pattern) => pattern.test(line))) {
            offences.push(`${relative(SRC, path)}:${index + 1}: ${line.trim()}`)
          }
        })
    }
    expect(offences).toEqual([])
  })

  it('tokens.css gives all page tokens a value in both themes', () => {
    const css = readFileSync(TOKENS, 'utf8')
    const block = (selector: string) => {
      const start = css.indexOf(selector)
      return css.slice(start, css.indexOf('}', start))
    }
    for (const selector of [':root', "[data-theme='dark']"]) {
      const defined = [...block(selector).matchAll(/--([a-z-]+):\s*#[0-9a-f]{6};/gi)].map((m) => m[1])
      expect(defined, selector).toEqual(NAMES)
    }
  })

  it('Splash island has its own set in both themes, and inside it (not Splash) the page names take it', () => {
    const css = readFileSync(TOKENS, 'utf8')
    /** The declarations of every block opened by `selector`, in order. */
    const blocks = (selector: string) =>
      css.split(`${selector} {`).slice(1).map((rest) => rest.slice(0, rest.indexOf('}')))
    const island = ['island', 'island-ink', 'island-ink-muted', 'island-rule', 'island-tint', 'island-danger', 'island-on-danger']
    for (const selector of [':root', "[data-theme='dark']"]) {
      const [, own] = blocks(selector)
      const defined = [...own.matchAll(/--([a-z-]+):\s*#[0-9a-f]{6};/gi)].map((m) => m[1])
      expect(defined, selector).toEqual(island)
    }
    // Splash, at rest, is of the page's own material.
    expect(css).not.toMatch(/\.splash\b/)
    const [scope] = blocks('.island')
    for (const [name, value] of [
      ['paper', 'island'],
      ['tint', 'island-tint'],
      ['rule', 'island-rule'],
      ['ink', 'island-ink'],
      ['ink-muted', 'island-ink-muted'],
      ['danger', 'island-danger'],
      ['on-danger', 'island-on-danger'],
    ]) {
      expect(scope).toContain(`--${name}: var(--${value});`)
      // Tailwind's own names are resolved once on the root, so they are given again here.
      expect(scope).toContain(`--color-${name}: var(--${name});`)
    }
  })

  it("the island's text and muted text read at 4.5:1 on it and on its tint, and it stands off the page, in both themes", () => {
    const css = readFileSync(TOKENS, 'utf8')
    const blocks = (selector: string) =>
      css.split(`${selector} {`).slice(1).map((rest) => rest.slice(0, rest.indexOf('}')))
    const values = (block: string) =>
      Object.fromEntries([...block.matchAll(/--([a-z-]+):\s*(#[0-9a-f]{6});/gi)].map((m) => [m[1], m[2]]))
    for (const [selector, apart] of [
      [':root', 10],
      ["[data-theme='dark']", 2.5],
    ] as const) {
      const [page, island] = blocks(selector).map(values)
      for (const text of [island['island-ink'], island['island-ink-muted']]) {
        expect(contrast(text, island.island), `${selector} ${text}`).toBeGreaterThanOrEqual(4.5)
        expect(contrast(text, island['island-tint']), `${selector} ${text} on tint`).toBeGreaterThanOrEqual(4.5)
      }
      expect(contrast(island.island, page.bone), selector).toBeGreaterThanOrEqual(apart)
    }
  })

  it('a danger fill carries its label at 4.5:1, and on the island stands off it at 3:1, in both themes', () => {
    const css = readFileSync(TOKENS, 'utf8')
    const blocks = (selector: string) =>
      css.split(`${selector} {`).slice(1).map((rest) => rest.slice(0, rest.indexOf('}')))
    const values = (block: string) =>
      Object.fromEntries([...block.matchAll(/--([a-z-]+):\s*(#[0-9a-f]{6});/gi)].map((m) => [m[1], m[2]]))
    for (const selector of [':root', "[data-theme='dark']"]) {
      const [page, island] = blocks(selector).map(values)
      expect(contrast(page['on-danger'], page.danger), `${selector} page`).toBeGreaterThanOrEqual(4.5)
      expect(contrast(island['island-on-danger'], island['island-danger']), `${selector} island`).toBeGreaterThanOrEqual(4.5)
      expect(contrast(island['island-danger'], island.island), `${selector} island fill`).toBeGreaterThanOrEqual(3)
    }
  })
})

/** The WCAG contrast ratio of two colours written `#rrggbb`. */
function contrast(a: string, b: string): number {
  const light = (hex: string) => {
    const [r, g, b] = [1, 3, 5]
      .map((at) => parseInt(hex.slice(at, at + 2), 16) / 255)
      .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
  }
  const [high, low] = [light(a), light(b)].sort((x, y) => y - x)
  return (high + 0.05) / (low + 0.05)
}

/** A length written in pixels: `12px`, `0.5px`, `calc(1rem+22px)`. */
const PX_LENGTH = /(?<![\w.])(\d*\.?\d+)px\b/g

/** The pixel lengths in `text` that the Rem Rule does not allow, as "line: text". */
function remOffences(text: string): string[] {
  const offences: string[] = []
  let inFocusRing = false
  text.split('\n').forEach((line, index) => {
    if (/:focus-visible\s*\{/.test(line)) inFocusRing = true
    for (const [, value] of line.matchAll(PX_LENGTH)) {
      // A hairline anywhere; the focus ring's 2px only inside its own rule.
      if (Number(value) === 1 || (Number(value) === 2 && inFocusRing)) continue
      offences.push(`${index + 1}: ${line.trim()}`)
    }
    if (line.includes('}')) inFocusRing = false
  })
  return offences
}

describe('the Rem Rule', () => {
  it('no pixel length appears in src/ but a 1px hairline and the 2px focus ring', () => {
    const offences = files(SRC).flatMap((path) =>
      remOffences(readFileSync(path, 'utf8')).map((offence) => `${relative(SRC, path)}:${offence}`),
    )
    expect(offences).toEqual([])
  })

  it('catches a pixel length in a class, a token, a calc and a 2px outside the focus ring', () => {
    expect(remOffences('<div className="w-[280px] text-[16.5px]" />')).toHaveLength(2)
    expect(remOffences('  --text-body: 16.5px;')).toHaveLength(1)
    expect(remOffences('max-h-[calc(6lh+22px)]')).toHaveLength(1)
    expect(remOffences('.caret {\n  width: 2px;\n}')).toEqual(['2: width: 2px;'])
    expect(remOffences('  border: 0.5px solid var(--color-rule);')).toHaveLength(1)
  })

  it('allows a hairline, the focus ring, and rem and em', () => {
    const css = [
      ':focus-visible {',
      '  outline: 2px solid var(--color-ink);',
      '  outline-offset: 2px;',
      '}',
      '.box {',
      '  border: 1px solid var(--color-rule);',
      '  padding: 0.75rem 1em;',
      '}',
    ].join('\n')
    expect(remOffences(css)).toEqual([])
    expect(remOffences('<p className="px-4 max-w-[84%]" />')).toEqual([])
  })
})

describe('motion tokens in scripts', () => {
  // The built page's CSS writes `520ms` as `.52s`: a script that read the number alone
  // moved the new-chat screen in half a millisecond.
  it('a CSS time is read with its unit', () => {
    expect(cssTimeMs('520ms')).toBe(520)
    expect(cssTimeMs('.52s')).toBe(520)
    expect(cssTimeMs(' 0.14s ')).toBe(140)
    expect(cssTimeMs('')).toBe(0)
    expect(cssTimeMs('fast')).toBe(0)
  })

  it('every script reads a motion token through motionMs', () => {
    // A token read straight, or any custom property's value taken as a bare number.
    const straight = [/getPropertyValue\(\s*['"`]--motion-/, /parseFloat\(.*getPropertyValue\(/]
    const readers = files(SRC)
      .filter((file) => /\.tsx?$/.test(file) && !file.endsWith(join('theme', 'motion.ts')))
      .flatMap((file) =>
        readFileSync(file, 'utf8')
          .split('\n')
          .flatMap((line, index) =>
            straight.some((pattern) => pattern.test(line)) ? [`${relative(SRC, file)}:${index + 1}`] : [],
          ),
      )
    expect(readers).toEqual([])
  })
})
