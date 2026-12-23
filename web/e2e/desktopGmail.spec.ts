import { expect, test } from './fixtures'

test('from empty Mail, set up Gmail on this Mac and return to a live inbox', async ({ page }) => {
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  await page.route('**/v0/profile', route =>
    route.fulfill({ json: { name: 'Alex', meeting: { state: 'skipped', thread_id: null } } }))
  const gmail = { name: 'gmail', service: 'Gmail' }
  let state = ''
  const bodies: unknown[] = []
  await page.route('**/v0/connections', route => route.fulfill({
    json: { connections: state ? [{ ...gmail, state }] : [] },
  }))
  await page.route('**/v0/connections/gmail/signin', route => {
    if (!route.request().postData()) return route.fulfill({ status: 400, json: { error: 'no_saved_client' } })
    bodies.push(route.request().postDataJSON())
    state = 'signing_in'
    return route.fulfill({ status: 202, json: { ...gmail, state } })
  })
  await page.route('**/v0/apps/mail/items**', route => state === 'connected'
    ? route.continue()
    : route.fulfill({ status: 409, json: { error: 'not_connected' } }))
  await page.goto('/')
  const openMail = async () => {
    await page.getByRole('button', { name: 'Open apps', exact: true }).click()
    await page.getByRole('menuitem', { name: 'Mail' }).click()
  }
  await openMail()
  await page.getByRole('button', { name: 'Connect Gmail' }).click()
  const row = page.getByRole('dialog', { name: 'Settings' }).getByRole('group', { name: 'Gmail' })
  const saved = row.getByRole('button', { name: 'Use saved setup' })
  await expect(saved).toBeVisible()
  await saved.click()
  await expect(row).toContainText('No previous Gmail setup found')
  const link = await row.getByRole('link', { name: 'Open Google setup' }).getAttribute('href')
  const url = new URL(link!)
  expect(url.origin).toBe('https://console.cloud.google.com')
  expect(url.searchParams.get('clientType')).toBe('desktop')
  expect(url.searchParams.get('isAgent')).toBe('true')
  const file = row.getByLabel('Import Google client JSON')
  const choose = (body: unknown) => file.setInputFiles({
    name: 'google.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(body)),
  })
  const client = { client_id: '123-splash.apps.googleusercontent.com', client_secret: 'sample-value' }
  await choose({ web: client })
  await expect(row).toContainText('Choose the JSON for a Google Desktop app')
  await choose({ installed: { ...client, token_uri: 'https://unused.example', refresh_token: 'unused' } })
  await expect(row.getByLabel('Client ID')).toHaveValue(client.client_id)
  await expect(row.getByLabel('Client secret')).toHaveAttribute('type', 'password')
  expect(bodies).toEqual([])
  await row.getByRole('button', { name: 'Save and sign in' }).click()
  await expect(row).toContainText('Waiting for the browser')
  expect(bodies).toEqual([client])
  await expect(row.getByLabel('Client secret')).toHaveCount(0)
  state = 'connected'
  await expect(row).toContainText('Connected')
  await page.keyboard.press('Escape')
  await expect(row).toHaveCount(0)
  const mail = page.getByRole('region', { name: 'Splash island: Mail', exact: true })
  if (!(await mail.isVisible())) await openMail()
  await expect(mail.getByRole('button', { name: /Mark Davies/ })).toBeVisible()
})
