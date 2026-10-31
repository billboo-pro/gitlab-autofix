# Browser verification tools: MCP, CLI and durable tests

Researched **2026-10-29** against first-party repositories, documentation and browser
vendor material. Research only: no package installation, browser launch, MCP/config
change, application repair or remote publication was performed. This note deliberately
omits private target-app identifiers, source paths, hosts, credentials and findings.

## Recommendation

**Keep native TypeScript Playwright Test and unit/integration tests as the verification
foundation. Add ONE local browser-control interface, preferably Microsoft's Playwright
CLI with its matching skill; choose Playwright MCP instead when direct MCP exploration
is preferable. Add Chrome DevTools MCP only when deeper runtime/worker/network inspection
is needed. Do not install an entire browser-agent/cloud stack by default.**

This is a fit recommendation, not an executed benchmark. Microsoft itself recommends
CLI + skills for coding agents and MCP for persistent, exploratory loops. Its claimed
token-efficiency advantage has not been measured on this workload. [S1][S2]

Three distinct jobs must not be conflated:

1. **Explore:** inspect the page, network and worker to understand behavior.
2. **Regress:** encode exact, repeatable assertions with controlled inputs/time.
3. **Accept:** demonstrate the real application's behavior, then actual OS/device/provider
   behavior where required. A mocked notification API or mobile viewport is not this proof.

## Capability and tradeoff matrix

| Tool | Documented capability | Important limit / cost | Role here |
| --- | --- | --- | --- |
| **Playwright Test / library** | Assertions, isolated contexts, browser API mocks, controlled clocks, worker access and traces. [S3–S6] | Mocked API calls establish application logic, not real OS delivery. Features depend on pinned version. | Durable regression foundation |
| **Microsoft Playwright CLI + skill** | Snapshots, interaction, page evaluation, network inspection/mocking, named sessions, tracing, video and recording-to-code. Default profile is in memory within a session. [S2] | Separate from the ordinary `playwright test` runner; browser/session processes persist between commands and need owned teardown. | Preferred single exploration add-on |
| **Microsoft Playwright MCP** | Structured accessibility snapshots, interactions, screenshots, console/network inspection, page initialization, permissions and optional extra tools. [S1] | Persistent profile is the default; use isolated mode. More tool/snapshot context. Unsafe server-side code execution is explicitly RCE-equivalent. | Alternative to CLI, not a required second copy |
| **Chrome DevTools MCP / CLI** | Source-mapped console, network details, performance traces, worker evaluation/console, screenshots, screencasts and optional memory/PWA tools. [S7–S9] | Chrome/Chrome for Testing only officially supported; private browser content is exposed. Telemetry and CrUX URL lookups are on by default. | Optional debugging specialist |
| **Vercel agent-browser CLI / MCP** | Native Rust CLI/daemon with direct CDP, snapshots, screenshots/diffs, HAR, React introspection, optional MCP tool profiles, and an Appium-backed iOS path. [S10][S11] | Another session/daemon lifecycle; auth/profile reuse and restore state create disclosure risks. iOS path needs extra platform setup. No local footprint benchmark. | Credible alternative to Playwright CLI, not an additional default |
| **Context7 MCP / CLI** | Version-oriented library documentation and examples. [S12] | Cannot drive a browser or verify behavior. Indexed-library accuracy/coverage is not guaranteed; queries cross a vendor boundary. | Optional docs convenience |
| **Browser Use / Stagehand / Browserbase** | Local or hosted browser agents, natural-language actions, extraction and cloud session/replay infrastructure. Stagehand also offers deterministic page methods. [S13–S15] | Additional agent/model/browser lifecycle, inference cost and, for hosted mode, credentials/data sharing. Agent success is not a regression oracle. | Defer unless local tools cannot meet a concrete requirement |
| **Appium / device cloud** | Platform-driver UI automation; real-device setup and provider-specific mobile browser lanes. [S16–S19] | Device access/trust/signing or cloud credentials; installed-PWA and OS-notification support must be proven for the chosen lane. | Separate physical-device acceptance, not desktop emulation |

### What the newer tools actually add

Chrome DevTools' current tool reference includes **service-worker evaluation and
console filtering**. Its opt-in PWA category can install/launch/uninstall an app and
read OS integration state, but that state is **badge count and registered file handlers**,
not notification-banner contents. PWA tools require a pipe connection, not the normal
attach/auto-connect options. Do not mislabel them as an OS notification acceptance tool.
[S8][S9]

Agent-browser now offers a **stdio MCP interface** as well as a CLI. Its default `core`
profile can be extended selectively with `network`/`react`, instead of exposing every
state/debug/install command. React inspection is useful during diagnosis, but durable
tests should assert public behavior rather than private React fiber state. Its iOS
integration controls Safari through Appium; simulator support does not establish real
provider/lock-screen behavior. [S10][S11]

## Matching tools to notification-preview requirements

The table below proposes test designs; it is not a claim that those tests already exist
or pass in a particular application.

| Requirement | Strong verification seam | Browser-tool contribution | What remains unproved |
| --- | --- | --- | --- |
| Exact shown/hidden title/body | Shared pure composer plus notification adapter-call assertions | Capture submitted notification options, inspect profile state and real UI wiring | OS truncation, persistence and actual display |
| Tenant/user precedence | All four settings combinations at policy/composer interface | Verify readback and rendered controls | Server durability unless real API/storage is exercised |
| One alert per source message | Feed message and mention events in both orders; replay same source id; assert exactly one notification call | Drive the real caller path and inspect event/network behavior | A single visible banner can hide multiple submissions |
| 60-second fail-closed freshness | Controlled time at 59,999 / 60,000 / 60,001 ms, deferred reads, unknown/error states | Playwright clock and network faults reproduce timing without minute-long sleeps | Page clock does not advance the server, OS or push-provider clocks |
| At most one background refresh | Burst multiple alerts while stale; hold one read; assert request count/cadence | Network inspection verifies real page request behavior | Manual clicking does not exhaust race schedules |
| Serialized Pause/preview writes | Deferred API responses plus final server readback; both write orders and failures | Rapid UI actions, request inspection and visual independent-lane checks | Shared-account concurrent tests can interfere without fixture isolation |
| No ephemeral source in history/cache | DTO projection/cache assertions plus storage/reconnect checks | Inspect requests and browser state during diagnosis | Reading one screen cannot prove every persistence path |
| Mixed-version fallback | Explicit older/newer schema fixtures and missing-projection events | Exercise older response shapes in a controlled browser lane | Current-success screenshots do not establish rollback compatibility |
| Worker decoding and delivery | Pure worker handler tests plus activated real worker/real API lane | Chromium worker inspection and context-level request capture | Mocked push event does not prove provider delivery |

Playwright officially documents setting browser API mocks **before page load**, recording
calls through a page-to-test function, and controlling page time. These mechanisms are
appropriate for payload/count/freshness tests. They must be labelled as mock-based proof,
not a genuine OS alert. [S3][S4]

**Notification `tag` is not sufficient deduplication proof.** MDN documents that an already
displayed notification with the same tag can be closed and replaced by another. Assert
the application's emission count per source id, not merely one current notification in
the OS tray. [S20]

For real-time applications, wait on an explicit decoded response, worker activation,
rendered readiness or expected event—not a fixed sleep or a universal `networkidle`
assumption. Tool exploration should be promoted into tests with an independent expected
result and a demonstrated red-before case.

## Version boundaries: do not copy latest examples into an older runner

An inspected target used **Playwright 1.52.0**. Its installed type declarations expose
clock, WebSocket routing, permissions and worker access; this was static inspection,
not a browser execution. Current upstream docs describe newer versions. [S21]

Relevant release boundaries from Microsoft's release notes:

- **1.56:** planner/generator/healer Test Agents and `init-agents`.
- **1.57:** Chromium service-worker network events/routing and worker console reporting.
- **1.59:** browser binding, CLI debugger and CLI trace analysis.
- **1.61:** HAR/trace recording includes WebSocket requests.
- **1.62:** bundled MCP and CLI via `playwright mcp` / `playwright cli`.

Therefore an older runner's installed `playwright` command is **not** necessarily the new
agent-facing CLI. A standalone reviewed CLI/MCP can be selected without silently upgrading
the application; keep the regression runner/browser version pinned, and record the tool,
browser and application build identities separately. Worker-routing behavior and trace
compatibility need a version-specific smoke test before being relied on. [S21]

### Caution: automatic test healing

Playwright's official healer documentation says its output may be **a skipped test when
functionality is broken**. Planner/generator assistance can be useful, but a required
check that becomes skipped, has weakened assertions or simply gets a longer wait is not
a repair pass. Review every generated/healed change and retain failure counts and
red-before evidence. No autonomous healer loop is recommended as the acceptance gate.
[S22]

## Physical notifications and mobile proof

Notifications appear **outside the web page at system level**. Desktop page screenshots
and browser traces do not by themselves capture or certify that surface. MDN also warns
that `new Notification()` throws on most mobile browsers; those generally need the
service-worker `showNotification()` path. A mobile viewport alone cannot establish the
actual supported mobile path. Permission requests need appropriate user interaction and
secure-context handling. [S20]

Apple's WebKit material documents Web Push for **Home Screen web apps on iOS/iPadOS 16.4+**,
with a user-initiated permission request, system notification settings, lock-screen /
Notification Center integration and Focus controls. Desktop WebKit or an iPhone-emulated
Chromium viewport is not an installed physical iPhone PWA. [S23]

Appium requires platform drivers and clients. The documented iOS device path includes
device trust, Developer Mode/UI Automation/Web Inspector and WebDriverAgent provisioning;
agent-browser's iOS setup uses macOS/Xcode/Appium. BrowserStack documents separate Android
and iOS Playwright lanes, but the retrieved overview does **not** certify their ability
to install the needed Home Screen app, receive real Web Push, inspect an OS banner or
record the required lock-screen flow. Verify those operations before adopting/purchasing
that lane. Manual seeded-device evidence remains a valid, potentially smaller option.
[S11][S16–S19]

No new provider credentials/activation, device trust changes or cloud account setup is
authorized by this research.

## Privacy, permissions and resource ownership

1. **Use an isolated test browser, never the personal/default authenticated profile.**
   Playwright MCP and Chrome DevTools MCP document persistent default profiles; use their
   isolated modes. CLI named sessions are bookkeeping, not OS security isolation.
   Avoid auto-connect, profile copying and shared browser contexts by default. [S1][S2][S7][S10]
2. **Auth state and artifacts are sensitive.** Browser state can contain impersonation
   cookies/headers, and traces include DOM/network/source data. Keep state, raw traces,
   HAR, screenshots and videos private; use seeded fixtures and redact before sharing.
   Tool-specific secret replacement is not a complete security boundary. [S1][S5][S6][S10]
3. **Chrome DevTools external calls:** default usage statistics are enabled, independently
   of browser metrics; performance tools can send trace URLs to Google CrUX. For private
   app work review `--no-usage-statistics` and `--no-performance-crux`; also review update
   checks and header redaction. `CI` disables tool statistics but is not a substitute for
   reviewing CrUX. [S7][S8]
4. **Keep startup argv reviewed/pinned and tool exposure narrow.** Local MCP servers execute
   with client privileges. Human approval and client permissions remain necessary;
   read-only annotations and URL guardrails do not prove a sandbox. Do not expose the
   Playwright server's RCE-equivalent unsafe-code tool as harmless introspection. [S1][S24]
5. **Disable unneeded experimental page tools initially.** Playwright and agent-browser
   document experimental WebMCP discovery; page-provided schemas/results are untrusted.
   Use `--no-webmcp` where available; leave Chrome's experimental categories off unless
   a specific reviewed need exists. Do not add WebMCP endpoints to the application just
   to test ordinary browser behavior. [S1][S8][S10]
6. **Close exactly owned resources.** CLI/browser daemons can outlive a command. Track a
   unique session/profile and the process tree; close it on success, failure and cancellation.
   Do not use broad `kill-all`/`close-all` against other user sessions. Idle cleanup is
   fallback, not a job-lifecycle guarantee. Measure MCP + browser child memory, not only
   the launcher; start serially with one browser/test worker. No RAM minimum is established
   by this document. [S2][S10]
7. **Cloud is opt-in.** Browserbase's hosted MCP and session replay are vendor infrastructure;
   Browser Use distinguishes local agent/browser operation from hosted services. Keep
   private app content and credential/profile synchronization local unless an explicit
   data-boundary review approves the remote target. [S13–S15]

### WSL

A local Linux browser avoids adding a Windows-CDP bridge for the first smoke test. If a
Windows browser is needed, Microsoft's WSL guide distinguishes Windows-to-Linux localhost
access from Linux-to-Windows host-IP access under NAT; mirrored networking changes this.
Do not assume localhost is symmetric or solve it by exposing unauthenticated debugging
ports on every interface. Chrome's remote-debugging guidance requires a non-default
profile and warns that local applications can control the debugging port. [S9][S25]

## OpenCode V2 integration

Use OpenCode's **V2** documentation, not client snippets in a browser tool's older README:

- Servers live under **`mcp.servers`**, local `command` is an argv array, optional
  `cwd`/`environment` are supported, and **`disabled: true`** retains a definition without
  connecting it. Enabled servers connect automatically. [S26]
- Permission rules are ordered **`permissions`** entries with `action`, `resource` and
  `effect`; the last match wins. MCP tool resources are `*`, so these are not per-origin
  browser sandboxes. Keep risky actions approval-gated and discover actual tool names
  before choosing narrow exceptions. [S27]
- Local server environment entries extend the invoking environment: never give the
  browser/controller administrative database credentials it does not need. [S26]
- Use project-scoped configuration for an opt-in repair capability, rather than enabling
  a global browser for every job. OAuth, when applicable, belongs in the user-facing
  authorization flow; never request credential values in chat. [S26]
- A skill is a reusable workflow instruction bundle, not a browser installation or an
  independent correctness oracle. Keep the skill matched to its runtime version. [S28]

No OpenCode configuration was changed by this research.

## Skills worth reviewing, not auto-installing

Popularity was checked after reading the owning repositories. Counts are approximate
snapshots from skills.sh/GitHub on the research date, not security/quality guarantees.

| Skill | Source / observed popularity | Fit |
| --- | --- | --- |
| `playwright-cli` | Microsoft; about 199.7K skill installs / 14.7K repository stars. [S2][S29] | Best matching workflow if that CLI is selected; runtime still needs installation |
| `agent-browser` | Vercel Labs; about 1.3M installs / 44.8K stars. [S10][S30] | Source skill is now a discovery stub pointing to installed-version instructions |
| `webapp-testing` | Anthropic; about 191.3K installs / 184.5K stars. [S31] | Python Playwright/server helper largely duplicates an existing TypeScript lane; do not adopt its blanket network-idle/fixed-delay patterns uncritically |

Installing all three adds competing workflows, not three independent proofs. Existing
TDD/diagnosis skills plus one runtime-matched browser skill are the smaller default.

## Adoption plan — only after approval

1. Keep application work paused while choosing **CLI OR MCP** as the primary exploration
   interface; retain existing typed test frameworks.
2. Pin/review a released tool version. Install the matching browser needed for the actual
   runner and smoke-test a harmless local fixture with a disposable profile.
3. Check tool discovery, localhost reachability, process ownership, cancellation/cleanup,
   private artifact paths and measured peak memory. Do not start Docker/Redis merely to
   prove the browser-control interface works.
4. Resume feature work through agreed public seams. Establish failing composer/dedup/
   freshness/write-order regressions before changing logic; promote browser discoveries
   into exact tests rather than accepting an agent's walkthrough narration.
5. Use a separately authorized real API + seeded fixtures for wiring evidence. A browser
   tool does not supply authentication, migrations, a mail/OTP sink, a worker or provider.
6. Schedule physical Android/iPhone/desktop OS acceptance separately. Record exact build,
   browser/device versions, executed/skipped counts and claim-specific artifacts.

Open questions before setup: chosen interface; released version; approved target URL;
available physical devices or cloud lane; permitted artifact retention; measured browser
footprint. None of these are answered merely by installing an MCP server.

## Sources and snapshot limits

Important source snapshots read from the default branches (not installed releases):

| Repository | Observed source commit |
| --- | --- |
| microsoft/playwright-mcp | `0c4107acbecb75472b23c05c0e42471a0011874f` |
| microsoft/playwright-cli | `b1a5903c5b633b8c9f843ad7b629c2a78437040c` |
| ChromeDevTools/chrome-devtools-mcp | `63170b11a2fa74d5ceea757194d7b25f3e145f68` |
| vercel-labs/agent-browser | `1453dd37a40c730fe00f592bc32198a896ff8747` |

Default-branch docs can be ahead of a published package. Revalidate flags against the
chosen release before installation. No claims here establish local runtime compatibility,
browser resource usage, cloud-device notification support or complete application acceptance.

- **S1:** [Microsoft Playwright MCP README](https://github.com/microsoft/playwright-mcp)
- **S2:** [Microsoft Playwright CLI README](https://github.com/microsoft/playwright-cli)
- **S3:** [Playwright Clock](https://playwright.dev/docs/clock)
- **S4:** [Playwright browser API mocks/call assertions](https://playwright.dev/docs/mock-browser-apis)
- **S5:** [Playwright traces](https://playwright.dev/docs/trace-viewer-intro)
- **S6:** [Playwright authentication/isolation](https://playwright.dev/docs/auth)
- **S7:** [Chrome DevTools MCP README](https://github.com/ChromeDevTools/chrome-devtools-mcp)
- **S8:** [Chrome DevTools configuration](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/main/docs/configuration.md)
- **S9:** [Chrome DevTools tool reference](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/main/docs/tool-reference.md), [advanced use](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/main/docs/advanced-usage.md)
- **S10:** [Vercel agent-browser README](https://github.com/vercel-labs/agent-browser)
- **S11:** [agent-browser iOS/device setup](https://agent-browser.dev/ios)
- **S12:** [Context7 README and limitations](https://github.com/upstash/context7), [official overview](https://context7.com/docs)
- **S13:** [Browser Use README](https://github.com/browser-use/browser-use)
- **S14:** [Stagehand official documentation](https://docs.stagehand.dev/)
- **S15:** [Browserbase hosted MCP](https://docs.browserbase.com/integrations/mcp/introduction)
- **S16:** [Appium architecture](https://appium.io/docs/en/latest/intro/)
- **S17:** [XCUITest real-device preparation](https://appium.github.io/appium-xcuitest-driver/latest/getting-started/device-setup/)
- **S18:** [BrowserStack mobile lane overview](https://www.browserstack.com/docs/automate/playwright/test-on-mobile-devices)
- **S19:** [BrowserStack Android](https://www.browserstack.com/docs/automate/playwright/playwright-android), [iOS](https://www.browserstack.com/docs/automate/playwright/playwright-ios)
- **S20:** [MDN Notifications API: system display, permission, mobile API and tag replacement](https://developer.mozilla.org/en-US/docs/Web/API/Notifications_API/Using_the_Notifications_API)
- **S21:** [Playwright release notes](https://playwright.dev/docs/release-notes), [worker behavior/limitations](https://playwright.dev/docs/service-workers)
- **S22:** [Playwright Test Agents/healer output](https://playwright.dev/docs/test-agents)
- **S23:** [WebKit iOS Home Screen Web Push](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/)
- **S24:** [MCP tools and consent](https://modelcontextprotocol.io/specification/2025-11-25/server/tools), [MCP security](https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices)
- **S25:** [Microsoft WSL networking](https://learn.microsoft.com/en-us/windows/wsl/networking)
- **S26:** [OpenCode V2 MCP](https://opencode.ai/v2/docs/mcp-servers)
- **S27:** [OpenCode V2 permissions](https://opencode.ai/v2/docs/permissions)
- **S28:** [OpenCode V2 skills](https://opencode.ai/v2/docs/skills)
- **S29:** [Playwright CLI skill metadata](https://skills.sh/microsoft/playwright-cli/playwright-cli)
- **S30:** [agent-browser skill metadata](https://skills.sh/vercel-labs/agent-browser/agent-browser)
- **S31:** [Anthropic skill metadata](https://skills.sh/anthropics/skills/webapp-testing), [owning skill source](https://github.com/anthropics/skills/blob/main/skills/webapp-testing/SKILL.md)
