import fs from 'node:fs'
import net from 'node:net'
import tls from 'node:tls'
import http from 'node:http'
import https from 'node:https'
import http2 from 'node:http2'
import dgram from 'node:dgram'
import dns from 'node:dns'
import { syncBuiltinESMExports } from 'node:module'

const deny = (kind) => () => {
  fs.appendFileSync(process.env.AUTOFIX_RUNTIME_NETWORK_LOG, JSON.stringify({ kind }) + '\n', { mode: 0o600 })
  throw new Error('VERIFICATION_RUNTIME_NETWORK_FORBIDDEN')
}
net.Socket.prototype.connect = deny('net.connect')
net.Server.prototype.listen = deny('net.listen')
net.connect = deny('net.connect')
net.createConnection = deny('net.createConnection')
tls.connect = deny('tls.connect')
http.request = deny('http.request')
http.get = deny('http.get')
https.request = deny('https.request')
https.get = deny('https.get')
http2.connect = deny('http2.connect')
dgram.createSocket = deny('dgram.createSocket')
for (const name of Object.keys(dns)) {
  if (name !== 'lookup' && typeof dns[name] === 'function' && /^(lookup|resolve|reverse)/.test(name)) dns[name] = deny('dns.' + name)
}
for (const name of Object.keys(dns.promises)) {
  if (name !== 'lookup' && typeof dns.promises[name] === 'function' && /^(lookup|resolve|reverse)/.test(name)) dns.promises[name] = async () => deny('dns.' + name)()
}
const localhost = (hostname, options = {}) => {
  if (typeof hostname !== 'string' || hostname.toLowerCase() !== 'localhost') return deny('dns.lookup')()
  const settings = typeof options === 'number' ? { family: options } : options
  const family = settings.family === 6 || settings.family === 'IPv6' ? 6 : 4
  const result = { address: family === 6 ? '::1' : '127.0.0.1', family }
  return settings.all ? [result] : result
}
dns.lookup = (hostname, options, callback) => {
  if (typeof options === 'function') { callback = options; options = {} }
  if (typeof callback !== 'function') throw new TypeError('lookup callback required')
  const result = localhost(hostname, options)
  queueMicrotask(() => Array.isArray(result) ? callback(null, result) : callback(null, result.address, result.family))
}
dns.promises.lookup = async (hostname, options) => localhost(hostname, options)
globalThis.fetch = async () => deny('fetch')()
syncBuiltinESMExports()
