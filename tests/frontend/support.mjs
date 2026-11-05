import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { randomBytes, createHash } from 'node:crypto'
import { mkdtemp, rm } from 'node:fs/promises'
import { resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { pathToFileURL } from 'node:url'
import { backendRoot, frontendRoot, frontendRequire } from './playwright.config.mjs'

const { test: base, expect } = frontendRequire('@playwright/test')
const { build, preview, resolveConfig } = await import(pathToFileURL(frontendRequire.resolve('vite')).href)
export const ORIGIN = 'http://localhost:5173'
export { expect }
export const digest = (value) => createHash('sha256').update(value).digest('hex')

class OwnedBackend {
  constructor() {
    this.credentials = { username: 'owned-browser-fixture', password: randomBytes(32).toString('base64url') }
    this.pending = new Map()
    this.sequence = 0
    this.ready = new Promise((resolveReady, reject) => { this.resolveReady = resolveReady; this.rejectReady = reject })
    this.child = spawn(resolve(backendRoot, '.venv/bin/python'), [resolve(backendRoot, 'tests/frontend/backend_fixture.py')], {
      cwd: backendRoot,
      env: { PATH: process.env.PATH, PYTHONPATH: resolve(backendRoot, 'src'), PYTHONUNBUFFERED: '1' },
      stdio: ['pipe', 'pipe', 'pipe'],
    })
    this.exited = new Promise((resolveExit) => this.child.once('exit', resolveExit))
    this.child.once('error', (error) => this.rejectReady(error))
    this.child.once('exit', () => {
      const error = new Error('Owned fixture exited before completing its command.')
      this.rejectReady(error)
      for (const item of this.pending.values()) item.reject(error)
    })
    // stderr is deliberately not attached to test output: no raw credential-bearing artifacts.
    this.child.stderr.resume()
    createInterface({ input: this.child.stdout }).on('line', (line) => {
      const value = JSON.parse(line)
      if (value.ready) this.resolveReady(value)
      else {
        const pending = this.pending.get(value.id)
        this.pending.delete(value.id)
        if (value.error) pending?.reject(new Error(`Owned fixture command failed: ${value.error}`))
        else pending?.resolve(value.result)
      }
    })
    this.child.stdin.write(`${JSON.stringify(this.credentials)}\n`)
  }

  async start() {
    this.info = await this.ready
    assert.equal(this.info.fixture_only, true)
    assert.equal(this.info.workers, 0)
    assert.ok(this.info.state_root.startsWith('/tmp/opencode/frontend-owned-backend-'))
    assert.ok(this.info.port > 1024 && ![5000, 5001, 5173].includes(this.info.port))
  }

  command(operation, data = {}) {
    const id = ++this.sequence
    const response = new Promise((resolveResponse, reject) => this.pending.set(id, { resolve: resolveResponse, reject }))
    this.child.stdin.write(`${JSON.stringify({ id, operation, data })}\n`)
    return response
  }

  async close() {
    if (this.child.exitCode === null) {
      try { await this.command('exit') }
      finally { this.child.stdin.end() }
    }
    await this.exited
  }
}

export const test = base.extend({
  owned: [async ({}, use) => {
    const backend = new OwnedBackend()
    const directory = await mkdtemp('/tmp/opencode/frontend-owned-build-')
    let server
    try {
      await backend.start()
      const target = `http://127.0.0.1:${backend.info.port}`
      const common = { root: frontendRoot, configFile: resolve(frontendRoot, 'vite.config.ts'), mode: 'production', logLevel: 'silent' }
      await build({ ...common, build: { outDir: directory, emptyOutDir: true } })
      const options = { ...common, build: { outDir: directory }, preview: { proxy: { '/api': { target, changeOrigin: false } } } }
      const configuration = await resolveConfig(options, 'serve', 'production', 'production', true)
      // Refuse unsafe configuration before binding, not after briefly exposing it.
      assert.equal(configuration.preview.host, 'localhost')
      assert.equal(configuration.preview.port, 5173)
      assert.equal(configuration.preview.strictPort, true)
      assert.equal(configuration.preview.proxy['/api'].target, target)
      assert.equal(configuration.preview.proxy['/api'].changeOrigin, false)
      server = await preview(options)
      assert.equal(server.config.preview.host, 'localhost')
      assert.equal(server.config.preview.port, 5173)
      assert.equal(server.config.preview.strictPort, true)
      assert.equal(server.config.preview.proxy['/api'].target, target)
      assert.equal(server.config.preview.proxy['/api'].changeOrigin, false)
      await use(backend)
    } finally {
      if (server) await server.close()
      await backend.close()
      // This generated directory is owned by this exact fixture, never frontend dist/state.
      await rm(directory, { recursive: true, force: true })
    }
  }, { auto: true }],
})

export async function signIn(page, owned) {
  await page.getByLabel('Username', { exact: true }).fill(owned.credentials.username)
  await page.getByLabel('Password', { exact: true }).fill(owned.credentials.password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Review start', exact: true })).toBeEnabled()
  expect(await page.getByRole('heading', { name: 'Manual start', exact: true }).evaluate((heading) => ({
    id: heading.id, label: heading.closest('section').getAttribute('aria-labelledby'),
    target: heading.ownerDocument.getElementById('manual-start-heading') === heading,
  }))).toEqual({ id: 'manual-start-heading', label: 'manual-start-heading', target: true })
}

export async function protectNetwork(context) {
  const unexpected = []
  await context.route((url) => url.origin !== ORIGIN, async (route) => {
    unexpected.push(new URL(route.request().url()).hostname)
    await route.abort()
  })
  return unexpected
}

export async function sessionCookie(context) {
  const cookie = (await context.cookies()).find((item) => item.name === 'autofix_session')
  expect(Boolean(cookie)).toBe(true)
  return { digest: digest(cookie.value), httpOnly: cookie.httpOnly, sameSite: cookie.sameSite,
    path: cookie.path, domain: cookie.domain, expires: cookie.expires }
}
