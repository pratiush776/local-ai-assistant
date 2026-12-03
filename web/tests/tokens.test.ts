import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = join(import.meta.dirname, '..', 'src')
const TOKENS = join(SRC, 'theme', 'tokens.css')
const NAMES = ['bone', 'paper', 'tint', 'rule', 'ink', 'ink-muted', 'amber']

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

  it('tokens.css gives the seven tokens a value in both themes', () => {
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
})
