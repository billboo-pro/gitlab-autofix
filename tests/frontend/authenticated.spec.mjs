import { ORIGIN, expect, protectNetwork, sessionCookie, signIn, test } from './support.mjs'

test('real cookie authentication, protected screens, reload, HTTP/store restart and logout', async ({ page, context, browser, owned }) => {
  const unexpected = await protectNetwork(context)
  const errors = []
  page.on('pageerror', (error) => errors.push(error.name))
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Sign in to Autofix' })).toBeVisible()
  await expect(page.getByText('Demo — no backend controls.')).toHaveCount(0)
  const anonymousCookie = await sessionCookie(context)
  const denied = await page.evaluate(async () => (await fetch('/api/v1/jobs', { cache: 'no-store' })).status)
  expect(denied).toBe(401)
  await signIn(page, owned)
  const authenticatedCookie = await sessionCookie(context)
  expect(authenticatedCookie.digest !== anonymousCookie.digest).toBe(true)
  expect({ ...authenticatedCookie, digest: undefined }).toEqual({ digest: undefined, httpOnly: true,
    sameSite: 'Strict', path: '/api/v1', domain: 'localhost', expires: -1 })
  expect(await page.evaluate(() => ({ cookieReadable: document.cookie.includes('autofix_session'),
    localKeys: Object.keys(localStorage), sessionKeys: Object.keys(sessionStorage) }))).toEqual({
    cookieReadable: false, localKeys: [], sessionKeys: [],
  })
  const beforeInvalid = await owned.command('stats')
  const csrfDenied = await page.evaluate(async () => (await fetch('/api/v1/jobs', {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': 'missing-csrf' },
    body: JSON.stringify({ project_id: 123, resource_type: 'issue', resource_iid: 999 }),
  })).status)
  expect(csrfDenied).toBe(403)
  expect((await owned.command('stats')).jobs).toEqual(beforeInvalid.jobs)

  await page.reload()
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible()
  expect((await sessionCookie(context)).digest === authenticatedCookie.digest).toBe(true)
  await owned.command('restart')
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible()
  expect((await sessionCookie(context)).digest === authenticatedCookie.digest).toBe(true)

  for (const link of ['Jobs', 'Budgets', 'Receipts', 'Actions']) {
    await page.getByRole('link', { name: link, exact: true }).click()
    await expect(page.getByRole('heading', { name: link, exact: true, level: 1 })).toBeVisible()
    await expect(page.getByRole('alert')).toHaveCount(0)
  }
  await page.getByRole('link', { name: 'Jobs', exact: true }).click()
  await page.getByRole('table', { name: 'Job history' }).getByRole('link', { name: 'Job #1', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Job #1', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'View Owned fixture JSON', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Owned fixture JSON content' })).toContainText('<script>not executable</script>')
  expect(await page.locator('main script').count()).toBe(0)

  const peerContext = await browser.newContext({ baseURL: ORIGIN })
  try {
    const peerUnexpected = await protectNetwork(peerContext)
    const peer = await peerContext.newPage()
    await peer.goto('/')
    await signIn(peer, owned)
    const beforeLogout = await owned.command('stats')
    await page.getByRole('button', { name: 'Log out', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Sign in to Autofix' })).toBeVisible()
    await expect(page.getByRole('navigation', { name: 'Primary' })).toHaveCount(0)
    await peer.reload()
    await expect(peer.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible()
    expect((await owned.command('stats')).jobs).toEqual(beforeLogout.jobs)
    const audit = (await owned.command('stats')).requests
    const login = audit.find((item) => item.path === '/api/v1/auth/login' && item.status === 200)
    expect({ host: login.host, origin: login.origin, cookie: login.cookie_present, csrf: Boolean(login.csrf_digest) })
      .toEqual({ host: 'localhost:5173', origin: ORIGIN, cookie: true, csrf: true })
    expect(peerUnexpected).toEqual([])
  } finally { await peerContext.close() }
  expect(unexpected).toEqual([])
  expect(errors).toEqual([])
})

test('real polling is serial, slow snapshots go stale, outage recovery and incremental logs work', async ({ page, context, owned }) => {
  const unexpected = await protectNetwork(context)
  const starts = []
  await page.addInitScript(() => {
    window.__ownedOnlineEvents = []
    window.addEventListener('online', () => window.__ownedOnlineEvents.push(performance.now()))
  })
  page.on('request', (request) => { if (new URL(request.url()).pathname === '/api/v1/overview') starts.push(performance.now()) })
  await page.goto('/')
  await signIn(page, owned)
  starts.length = 0
  await expect.poll(() => starts.length).toBeGreaterThanOrEqual(3)
  const intervals = starts.slice(1).map((time, index) => time - starts[index])
  const onlineEvents = await page.evaluate(() => window.__ownedOnlineEvents.length)
  const auditStarts = (await owned.command('stats')).requests.filter((item) => item.path === '/api/v1/overview').map((item) => item.started)
  const wireIntervals = auditStarts.slice(1).map((time, index) => Math.round((time - auditStarts[index]) * 1000))
  expect(intervals.every((time) => time >= 1700), `Monotonic poll intervals (ms): ${intervals.join(', ')}; wire intervals: ${wireIntervals.join(', ')}; online events: ${onlineEvents}`).toBe(true)

  let release
  let arrived
  const gate = new Promise((resolve) => { release = resolve })
  const intercepted = new Promise((resolve) => { arrived = resolve })
  let held = false
  const delay = async (route) => {
    if (held) return route.continue()
    held = true
    const response = await route.fetch()
    arrived()
    await gate
    await route.fulfill({ response })
  }
  await page.route('**/api/v1/overview', delay)
  try {
    await intercepted
    const count = starts.length
    const addition = await owned.command('enqueue', { iid: 40 })
    await expect(page.getByText('Stale / disconnected.', { exact: true }).first()).toBeVisible()
    await expect(page.getByRole('table', { name: 'Queued jobs' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Review start' })).toBeDisabled()
    expect(starts.length).toBe(count)
    release()
    await expect(page.getByRole('table', { name: 'Queued jobs' }).getByRole('link', { name: `Job #${addition.job_id}`, exact: true })).toBeVisible({ timeout: 5000 })
    await expect(page.getByRole('button', { name: 'Review start' })).toBeEnabled()
  } finally { release(); await page.unroute('**/api/v1/overview', delay) }

  await owned.command('stop')
  await expect(page.getByText(/Session connection stale \/ disconnected/)).toBeVisible()
  await expect(page.getByRole('table', { name: 'Queued jobs' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Review start' })).toBeDisabled()
  await expect(page.getByRole('heading', { name: 'Sign in to Autofix' })).toHaveCount(0)
  const duringOutage = await owned.command('enqueue', { iid: 41 })
  await owned.command('start')
  await expect(page.getByText(/Session connection stale \/ disconnected/)).toHaveCount(0)
  await expect(page.getByRole('table', { name: 'Queued jobs' }).getByRole('link', { name: `Job #${duringOutage.job_id}`, exact: true })).toBeVisible({ timeout: 5000 })
  await expect(page.getByRole('button', { name: 'Review start' })).toBeEnabled()
  await owned.command('health', { status: 'degraded' })
  await expect(page.getByRole('region', { name: 'Health & capacity snapshot' }).getByText('degraded', { exact: true })).toBeVisible()
  await expect(page.getByText(/Session connection stale \/ disconnected/)).toHaveCount(0)

  await page.getByRole('link', { name: 'Jobs', exact: true }).click()
  await page.getByRole('table', { name: 'Job history' }).getByRole('link', { name: `Job #${owned.info.running_job_id}`, exact: true }).click()
  const log = page.getByRole('region', { name: 'Job log text' })
  await expect(log).toContainText('Owned fixture initial output.')
  await owned.command('append_log', { text: 'Owned fixture subsequent output.\n' })
  await expect(log).toContainText('Owned fixture subsequent output.')
  expect((await log.textContent()).match(/Owned fixture initial output/g)).toHaveLength(1)
  const requests = (await owned.command('stats')).requests.filter((item) => item.path.endsWith('/logs'))
  expect(requests.some((item) => item.query.includes('cursor='))).toBe(true)
  await owned.command('revoke')
  await expect(page.getByRole('heading', { name: 'Sign in to Autofix' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Primary' })).toHaveCount(0)
  await expect(log).toHaveCount(0)
  expect(unexpected).toEqual([])
})

test('a lost committed control response is not automatically retried and survives real revocation/relogin', async ({ page, context, owned }) => {
  const unexpected = await protectNetwork(context)
  await page.goto('/')
  await signIn(page, owned)
  let lost = false
  await page.route('**/api/v1/jobs', async (route) => {
    if (route.request().method() !== 'POST' || lost) return route.continue()
    lost = true
    const response = await route.fetch()
    expect(response.status()).toBe(202)
    await route.abort()
  })
  const start = page.getByRole('region', { name: 'Manual start', exact: true })
  await expect(start).toBeVisible()
  await start.getByRole('combobox', { name: 'Project', exact: true }).selectOption('123')
  await start.getByLabel('Resource number (IID)').fill('501')
  await start.getByRole('button', { name: 'Review start' }).click()
  await page.getByRole('button', { name: 'Queue work', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Control outcome unknown' })).toBeVisible()
  await page.getByRole('link', { name: 'Actions', exact: true }).click()
  await expect(page.getByRole('table', { name: 'Operator action history' })).toBeVisible()
  const beforeRetry = await owned.command('stats')
  expect(beforeRetry.requests.filter((item) => item.method === 'POST' && item.path === '/api/v1/jobs')).toHaveLength(1)
  await owned.command('revoke')
  await expect(page.getByRole('heading', { name: 'Sign in to Autofix' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Control outcome unknown' })).toHaveCount(0)
  await page.getByLabel('Username', { exact: true }).fill(owned.credentials.username)
  await page.getByLabel('Password', { exact: true }).fill(owned.credentials.password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Retry same intent', exact: true })).toBeEnabled()
  await page.getByRole('button', { name: 'Retry same intent', exact: true }).click()
  await expect(page.getByText('Matching replay: no additional effect.', { exact: true })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Linked job' }).getByText('queued', { exact: true })).toBeVisible()
  const afterRetry = await owned.command('stats')
  expect(afterRetry.jobs).toEqual(beforeRetry.jobs)
  expect(afterRetry.actions).toEqual(beforeRetry.actions)
  expect(afterRetry.workers).toBe(0)
  const posts = afterRetry.requests.filter((item) => item.method === 'POST' && item.path === '/api/v1/jobs')
  expect(posts).toHaveLength(2)
  expect(posts[0].key_digest === posts[1].key_digest).toBe(true)
  expect(posts[0].csrf_digest !== posts[1].csrf_digest).toBe(true)
  expect(unexpected).toEqual([])
})

test('an overlapping anonymous session poll cannot replace the rotated login cookie', async ({ page, context, owned }) => {
  const unexpected = await protectNetwork(context)
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Sign in to Autofix' })).toBeVisible()
  // Delay at the backend, after the browser has sent its actual anonymous cookie.
  // Browser-route continuation can recompute Cookie and would miss this real race.
  await owned.command('hold_session')
  try {
    await expect.poll(async () => (await owned.command('stats')).requests.some((item) => item.held && item.status === null)).toBe(true)
    await signIn(page, owned)
    const cookie = await sessionCookie(context)
    await owned.command('release_session')
    await expect.poll(async () => (await owned.command('stats')).requests.some((item) => item.held && item.status === 200)).toBe(true)
    expect(await page.evaluate(async () => (await fetch('/api/v1/jobs', { cache: 'no-store' })).status)).toBe(200)
    expect((await sessionCookie(context)).digest === cookie.digest).toBe(true)
    await page.reload()
    await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible()
  } finally { await owned.command('release_session') }
  expect(unexpected).toEqual([])
})
