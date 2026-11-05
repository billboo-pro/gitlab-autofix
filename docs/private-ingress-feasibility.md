# Distinct private HTTPS ingress — feasibility

**2026-11-03 · planning research only; no topology, hostname or activation approved.**
Current Context7 documentation was consulted, then checked against the first-party
docs/source below. No live host, tailnet, cloud account or company GitLab was
queried; no services, probes, tests, Runtime or operational state were used.

## Decision summary

**Ordinary Serve on the existing Windows node cannot supply the required second
HTTPS hostname. Tailscale Services can, including through the Windows client's
L7 HTTPS implementation, but a Service host must already be tagged or receive
explicit approval for an identity change.** Services have their own DNS name/VIP;
they are not another path or port on the public node hostname.[^serve][^services][^windows]

The existing device's version, identity and effective policy are unknown. Therefore
there is **no established, approved distinct-name route today**. Even if it is
already suitably tagged, adding the Service, private hostname/certificate and
access policy still requires owner approval. If it is user-owned and retagging
remains prohibited, another ingress host/node/process or DNS/certificate design
must be approved; no second physical machine or paid hosting is inherently
required.[^services][^tsnet]

### Fixed inputs, not deployment observations

The [proposal](remote-access-backend-proposal.md), [backend plan](remote-dashboard-implementation-plan.md),
[latest handoff](frontend-handoff-execution.md) and [readiness gates](go-live-readiness.md),
together with the owner's research brief, establish:

- Keep Windows Tailscale and public Funnel **443 → webhook 5000** unchanged.
  One Runtime owns separate webhook 5000, API-only 5001 and optional dashboard 5173.
- Dashboard private authority requires an **IPv4-loopback peer and original
  Host/Origin**. Forwarded/tailnet identity headers confer no authority;
  individual dashboard accounts authenticate both operators.
- Invitee gets permitted dashboard connectivity, not SSH/filesystem/admin access.
  Owner Mac loopback SSH forwarding may coexist. No retagging, second WSL daemon,
  new daemon or paid infrastructure has been approved. The operational hold remains.

## Supported facts and documented limits

| Topic | Current first-party evidence |
| --- | --- |
| Ordinary Serve / Funnel | Serve is tailnet-private; Funnel is internet-public. Ordinary Serve uses the device's tailnet DNS name. On the device endpoint, Serve and Funnel cannot share a port: the latest configuration makes that port private or public. Funnel permits only 443, 8443 and 10000; Serve has configurable listening ports. Do not configure ordinary Serve on existing 443 to investigate.[^serve][^funnel] |
| Hostname separation | Private 8443 on the public hostname is a different origin, **not cookie isolation**: cookies are not port-scoped. A DNS alias alone does not add a matching certificate/second supported ordinary-Serve HTTPS name. Renaming the device changes its MagicDNS name, conflicting with the unchanged webhook URL.[^cookies][^serve][^https][^magicdns] |
| Services naming / TLS | A Service has a stable MagicDNS name, TailVIP addresses and backend hosts. Its URL has the schematic form `https://<service-label>.<tailnet-name>.ts.net`; these are placeholders, not a proposed name. HTTPS Serve for a Service automatically provisions its certificate. TCP L7 HTTPS and L4 forwarding are supported; only L3 `--tun` is Linux-only.[^services] |
| Services and existing Funnel | The current implementation keeps Service TCP/Web configuration separate from node TCP/Web/Funnel configuration and dispatches by destination VIP. Thus Service VIP:443 and node Funnel:443 are separate endpoints, not the ordinary same-endpoint port conflict. The CLI rejects Funnel with `--service`. This supports coexistence structurally, **not proof that this host's configuration is safe or working**.[^service-source] |
| Windows / versions | Windows is not excluded from L7/L4 Services; the current cross-platform Serve/VIP implementation includes Windows. Current Windows clients require Windows 10+ or Server 2016+. Services docs give a functional minimum of v1.86.0. For clients, use the more precise GA announcement's **v1.94.1+** baseline for automatic VIP routes without accepting general subnet routes; older Linux clients need explicit route acceptance.[^windows][^services][^ga] |
| Security baseline | **Do not equate v1.86 feature availability with live readiness.** TS-2026-007 fixed access to unrelated loopback listeners through non-advertised Service ports in v1.98.9; TS-2026-008 fixed a Serve/Funnel denial of service there. Latest published stable release is **v1.104.4**; October Serve fixes also landed there. Plan against a current patched release; installed versions and any upgrade approval are unverified.[^security] |
| Host identity / approval | Service hosts must be tag-owned, not user-owned. Tagging only the Service does **not** satisfy that requirement. Owner/Admin/Network admin defines/approves the host, or a scoped `autoApprovers.services` rule approves its advertisement. Service Serve runs in background mode by default and persists; that requires an explicit ingress-lifecycle decision, not backend autostart.[^services][^serve] |
| Certificates | HTTPS names appear in public certificate-transparency logs even when connectivity is private. Select a non-sensitive name. Serve manages certificates automatically; exported `tailscale cert` files instead require an owner-managed renewal/install procedure.[^https][^serve] |

## Conditional options — none selected

Potential zero incremental cost assumes existing equipment and sufficient current
subscription allowances; it is not a billing determination.

| Option | Fit and necessary approval |
| --- | --- |
| **A. Native Windows Service → IPv4 localhost dashboard 5173** | Smallest native distinct-name design: reuse the existing Tailscale process, add one Service/VIP/HTTPS certificate, leave node Funnel routed to 5000. **Conditional on already-suitable host tags**, a patched client, grants and the Windows→WSL loopback requirements below. If untagged, blocked unless the owner approves retagging and reviews all affected rights/Funnel capability. New Service/name/certificate approval is required regardless.[^services][^service-source][^tags] |
| **B. Ordinary Serve on the existing owner Mac → its existing loopback SSH forward → backend loopback 5173** | A supported building-block composition, not a verified deployment. If the Mac already has a compatible Tailscale client and a distinct non-public node hostname/available endpoint, it can supply HTTPS without a new WSL daemon or retagging Windows. Serve preserves authority; SSH forwards TCP to the remote target. Invitee uses only private HTTPS plus dashboard credentials; **only the owner operates SSH**. Approve using this additional ingress host/name/certificate. Availability depends on the Mac, owner tunnel and backend remaining available; it is not an always-on-host promise.[^serve][^proxy][^ssh] |
| **C. Additional userspace `tsnet` ingress node on the Windows side** | Official Go embedding provides a separate node IP/DNS identity and `ListenTLS` certificates without installing a second system `tailscaled`. A loopback-only upstream could preserve the existing Runtime/Funnel. But it needs a maintained gateway program, additional node identity/state and long-running process: **not approved**, and not a ready-made feature of this Python backend. OS packaging/coexistence/reachability still need verification. `ListenService`, if chosen instead, retains tagged-host/Service approval requirements.[^tsnet] |
| **D. Separate local TLS proxy, distinct owner-controlled DNS name, unused private tailnet port** | Caddy supports interface-specific binding and DNS-challenge certificates without public inbound ports. This could leave Funnel 443 untouched while forwarding HTTP to IPv4 localhost 5173. Requires approval of the new proxy process, hostname/DNS control, browser-trusted certificate/renewal and any DNS-provider credentials/module. Zero added hosting/domain cost is conditional on an already-available suitable DNS name/provider; none is known or approved.[^caddy] |

Another existing ingress host can likewise use its own ordinary Serve hostname,
but it needs an owner-controlled path terminating on the backend's IPv4 loopback.
Services' support for remote destinations does **not** make this loopback-only
dashboard directly reachable from a different machine.[^services][^ssh]

### Blocked shortcuts

- **Same public hostname + another port/path**, or changing ordinary device 443:
  violates the selected hostname direction or risks changing Funnel.[^serve][^cookies]
- **Retag and assume nothing else changes:** tags replace user identity. Existing
  reachability and Funnel authorization must be reviewed; it is not a cosmetic
  label or an approved workaround.[^tags][^funnel]
- **Second full Windows/WSL Tailscale clients:** excluded by the brief; official
  guidance warns simultaneous clients can break nested encrypted traffic and
  recommends Windows-only. That warning is not evidence that an untested embedded
  WSL design is safe.[^wsl]
- **Self-signed/internal-CA HTTPS without client trust provisioning:** Caddy's
  private CA requires clients to trust its root, adding an invitee setup step
  beyond Tailscale plus dashboard credentials. Do not substitute browser warnings,
  Host/Origin rewrites, widened cookie Domain, or broader network access.[^caddy]

## Authority and Windows→WSL requirements

- For L7 Serve, current TCP-upstream source explicitly sets outgoing Host to the
  incoming Host. Go clones request headers; Serve's rewrite does not replace
  normal browser Origin. This fits the prepared request policy at the source
  level. Use an explicit **HTTP IPv4-loopback upstream to 5173**, preserving both
  assets and `/api/v1` through the dashboard adapter; not 5000/5001. Unix-socket
  targets have different Host behavior and do not meet the IPv4-peer contract.
  Ignore injected forwarding/identity/capability headers as already selected.[^proxy]
- Microsoft documents Windows→WSL localhost access in NAT mode, with
  `localhostForwarding` defaulting true. Mirrored networking requires Windows 11
  22H2+ and supports `127.0.0.1` connectivity. **Windows being able to dial
  127.0.0.1 is not proof of the peer address observed inside WSL.** Future,
  separately authorized verification must establish that the intended 5173
  adapter receives an IPv4-loopback peer, unchanged Host/Origin and no unintended
  LAN/tailnet exposure. Existing webhook 5000 reachability proves none of these
  dashboard properties.[^wsl]
- If the adapter observes a NAT gateway/non-loopback peer or `::1`, this topology
  does not satisfy the current policy. Do not silently bind `0.0.0.0`, trust
  forwarded headers, change WSL networking/firewalls or widen trusted peers.
  A loopback relay/additional process or policy change would need owner approval.
  The existing Mac tunnel is compatible only if its remote endpoint has the same
  required IPv4-loopback properties.[^wsl][^ssh]

## Access, cost assumptions and owner decisions

**Access:** scope eventual network permission to the selected people/devices and
the single HTTPS destination: `svc:<approved-service>` with `tcp:443` for A, or
the exact ingress node/port for B–D. These are selector shapes, not a proposed
policy. `tagOwners` and Service advertisement approval are administration, not
dashboard connectivity or application login. Grants/ACLs are additive: a narrow
rule cannot cancel an existing allow-all. Review effective policy, including
other rules, before granting invitee access; add no new invitee access to SSH,
raw backend ports, filesystem or unrelated administration/services.[^services][^grants][^tags]

**Pricing:** the GA announcement says Services are available on all plans with
up to 10 Services, including Personal. Current pricing lists Personal $0 for up
to **6 users**, 50 included tagged resources, Standard $8/user/month, Premium
$18/user/month and additional tagged resources $1/month each. The pricing FAQ
restricts Personal to non-commercial use. Remaining Service/resource allowance,
legacy/beta exceptions, commercial eligibility and invitee seat cost require
owner verification. Do not assume the company-related dashboard qualifies for
Personal or promise $0 simply because there are two operators.[^ga][^pricing]

Owner decisions, **before** implementation or live verification:

1. Approve a candidate and its additional Service/ingress-host or virtual-node,
   hostname/certificate and process footprint. If A needs retagging or an upgrade,
   explicitly approve that maintenance/constraint change; otherwise keep it blocked.
2. Verify eligible plan/quota, supported patched clients and effective narrow
   grants privately. Preserve owner SSH rights and the original Funnel route.
3. Select the exact private HTTPS origin, coordinated backend/frontend release,
   certificate lifecycle and manual availability expectations. No name is chosen here.
4. Separately authorize later loopback/authority, TLS/cookie, unauthorized-peer
   exclusion and unchanged-public-webhook verification. Until then the
   [remote-dashboard gate](go-live-readiness.md#separate-remote-dashboard-gate)
   remains **prepared but blocked**, not live-ready.

## Primary sources

All external sources accessed 2026-11-03. Repository documents above supply only
the existing constraints; vendor claims use current first-party documentation
and, where stated, source pinned to Tailscale v1.104.4.

[^serve]: Tailscale [Serve](https://tailscale.com/docs/features/tailscale-serve) and [Serve CLI](https://tailscale.com/docs/reference/tailscale-cli/serve).
[^funnel]: Tailscale [Funnel requirements/limitations](https://tailscale.com/docs/features/tailscale-funnel#requirements-and-limitations).
[^cookies]: [RFC 6265 §8.5](https://www.rfc-editor.org/rfc/rfc6265#section-8.5), cookie isolation limitations.
[^services]: Tailscale [Services](https://tailscale.com/docs/features/tailscale-services), last validated 2026-10-07.
[^service-source]: Tailscale v1.104.4 [configuration separation](https://github.com/tailscale/tailscale/blob/v1.104.4/ipn/serve.go#L34-L68), [VIP versus node dispatch](https://github.com/tailscale/tailscale/blob/v1.104.4/ipn/ipnlocal/serve.go#L618-L688), and [Service-only configuration / Funnel exclusion](https://github.com/tailscale/tailscale/blob/v1.104.4/cmd/tailscale/cli/serve_v2.go#L999-L1031).
[^windows]: Tailscale [supported Windows versions](https://tailscale.com/docs/reference/troubleshooting/windows/supported-windows-versions); v1.104.4 [cross-platform Service CLI](https://github.com/tailscale/tailscale/blob/v1.104.4/cmd/tailscale/cli/serve_v2.go#L400-L488) and [Windows-capable VIP netstack](https://github.com/tailscale/tailscale/blob/v1.104.4/wgengine/netstack/netstack.go#L1253-L1322).
[^ga]: Tailscale [Services GA announcement, 2026-02-19](https://tailscale.com/blog/services-ga), especially client routes and plan limits.
[^security]: Tailscale [TS-2026-007](https://tailscale.com/security-bulletins#ts-2026-007), [TS-2026-008](https://tailscale.com/security-bulletins#ts-2026-008), [TS-2026-017](https://tailscale.com/security-bulletins#ts-2026-017), and [v1.104.4 release](https://github.com/tailscale/tailscale/releases/tag/v1.104.4) (published 2026-10-28).
[^https]: Tailscale [HTTPS certificates](https://tailscale.com/docs/how-to/set-up-https-certificates).
[^magicdns]: Tailscale [MagicDNS naming](https://tailscale.com/docs/features/magicdns#assigning-and-editing-machine-names).
[^tags]: Tailscale [tags: identity, permissions and ownership](https://tailscale.com/docs/features/tags).
[^ssh]: OpenSSH [ssh(1), local TCP forwarding (`-L`)](https://man.openbsd.org/ssh.1#L).
[^tsnet]: Tailscale [tsnet](https://tailscale.com/docs/features/tsnet), [Server API](https://tailscale.com/docs/reference/tsnet-server-api) and [v1.104.4 package overview](https://github.com/tailscale/tailscale/blob/v1.104.4/tsnet/tsnet.go#L4-L27).
[^caddy]: Caddy [automatic HTTPS / DNS challenges / client CA trust](https://caddyserver.com/docs/automatic-https), [interface binding](https://caddyserver.com/docs/caddyfile/directives/bind), and [reverse-proxy headers](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#defaults).
[^proxy]: Tailscale v1.104.4 [proxy Host handling](https://github.com/tailscale/tailscale/blob/v1.104.4/ipn/ipnlocal/serve.go#L985-L1029); Go 1.27.3 [reverse-proxy cloning/header handling](https://github.com/golang/go/blob/go1.27.3/src/net/http/httputil/reverseproxy.go#L434-L501) and [Request.Clone](https://github.com/golang/go/blob/go1.27.3/src/net/http/request.go#L391-L400).
[^wsl]: Microsoft [WSL networking](https://learn.microsoft.com/en-us/windows/wsl/networking), [current WSL settings](https://learn.microsoft.com/en-us/windows/wsl/wsl-config#main-wsl-settings), and Tailscale [Windows/WSL guidance](https://tailscale.com/docs/install/windows/wsl2#considerations).
[^grants]: Tailscale [grants syntax, union semantics and protocol/port scope](https://tailscale.com/docs/reference/syntax/grants); [default-policy/additive-rule warning](https://tailscale.com/docs/solutions/host-private-server-docker#step-5-optional-restrict-who-can-reach-the-server) (no Docker deployment proposed).
[^pricing]: Tailscale [current pricing and FAQs](https://tailscale.com/pricing).
