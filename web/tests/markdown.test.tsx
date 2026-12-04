import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { Markdown } from '../src/components/Markdown'

const render = (text: string) => renderToStaticMarkup(<Markdown text={text} />)

describe('Markdown in an answer', () => {
  it('keeps a <script> in the text as text', () => {
    const html = render('Before <script>alert(1)</script> after')
    expect(html).not.toContain('<script')
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
  })

  it('keeps block HTML as text too', () => {
    const html = render('<iframe src="https://example.com"></iframe>')
    expect(html).not.toContain('<iframe')
    expect(html).toContain('&lt;iframe')
  })

  it('loads no image: an image shows its alt text as plain text', () => {
    const html = render('![a chart](http://example.com/a.png)')
    expect(html).not.toContain('<img')
    expect(html).not.toContain('example.com/a.png')
    expect(html).toContain('a chart')
  })

  it('opens a link in a new tab, without the opener, showing its real target as its title', () => {
    const html = render('[the trailhead](https://maps.example.com/trailhead)')
    expect(html).toContain(
      '<a href="https://maps.example.com/trailhead" title="https://maps.example.com/trailhead" target="_blank" rel="noopener noreferrer">the trailhead</a>',
    )
  })

  it('drops a javascript: link target', () => {
    const html = render('[click](javascript:alert(1))')
    expect(html).not.toContain('javascript:')
  })

  it('renders paragraphs, lists, bold and code', () => {
    const html = render('One.\n\n- **Meals.** Per city.\n- Two\n\nUse `portal` or:\n\n```\nbook --now\n```')
    expect(html).toContain('<p>One.</p>')
    expect(html).toContain('<li><strong>Meals.</strong> Per city.</li>')
    expect(html).toContain('<code>portal</code>')
    expect(html).toContain('<pre><code>book --now\n</code></pre>')
  })

  it('marks an answer still being written, for its caret', () => {
    expect(renderToStaticMarkup(<Markdown text="Hi" live />)).toContain('class="answer answer-live"')
    expect(render('Hi')).toContain('class="answer"')
  })

  it('renders a table inside a box that scrolls sideways, and struck-out text', () => {
    const html = render('| Day | Plan |\n| --- | --- |\n| Sat | Hike |\n\n~~Sunday~~')
    expect(html).toContain('<div class="table-box"><table>')
    expect(html).toContain('<th>Day</th>')
    expect(html).toContain('<td>Hike</td>')
    expect(html).toContain('<del>Sunday</del>')
  })

  it('gives a bare link the same care as a written one', () => {
    const html = render('See https://maps.example.com/trailhead for the way.')
    expect(html).toContain('target="_blank" rel="noopener noreferrer"')
  })

  it('leaves an email address as plain text', () => {
    const html = render('With mark.davies@example.com and [Mark](mailto:mark.davies@example.com).')
    expect(html).toBe('<div class="answer"><p>With mark.davies@example.com and Mark.</p></div>')
  })
})
