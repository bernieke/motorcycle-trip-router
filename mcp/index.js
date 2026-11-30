#!/usr/bin/env node
// Minimal MCP server (JSON-RPC over stdio, no dependencies).
// Serves both protocol eras:
// modern (2026-07-28, server/discover, per-request _meta)
// and legacy (initialize handshake).
// Routes and GPX files never pass through the conversation.
'use strict';

const readline = require('readline');

const tools = require('./tools');

const MODERN = '2026-07-28';
const LEGACY = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'];
const META = 'io.modelcontextprotocol/';
const INFO = {name: 'router', version: '1.3.0'};
const CAPABILITIES = {tools: {}};
const INSTRUCTIONS =
  'Motorcycle route planning. Follow the plan-route skill of the router ' +
  'plugin to plan rides and its check-route skill to check them before ' +
  'riding.';
const CACHE = {ttlMs: 300000, cacheScope: 'public'};

let legacy = null;
let nextRequest = 1;
const pending = new Map();

function send(message) {
  process.stdout.write(JSON.stringify(message) + '\n');
}

class RpcError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

/** Sends a request to the client (legacy era) and waits for the answer. */
function request(method, params) {
  const id = `router-${nextRequest++}`;
  send({jsonrpc: '2.0', id, method, params});
  return new Promise((resolve, reject) => pending.set(id, {resolve, reject}));
}

function text(data, isError = false) {
  return {content: [{type: 'text', text: typeof data === 'string' ? data :
    JSON.stringify(data, null, 1)}], ...(isError ? {isError: true} : {})};
}

function confirmation(name) {
  const target = tools.target(name);
  return {
    message: `Save the routes of this trip in the routes folder as\n• ` +
      target.relative +
      (target.exists ? ' (replaces the existing file)' : '') +
      '\nChange the name below if you want another one.',
    requestedSchema: {
      type: 'object',
      properties: {
        name: {type: 'string', title: 'Name', default: target.name,
               description: 'File name without .gpx, in a subfolder as ' +
                 'folder/name'},
      },
      required: ['name'],
    },
  };
}

function named(args, answer) {
  if (!answer || answer.action !== 'accept') {
    return text('The rider declined or cancelled: ask in the chat which ' +
                'name to use.');
  }
  return text(tools.confirm((answer.content && answer.content.name) ||
                            args.name));
}

async function nameTrip(params, modern) {
  const args = params.arguments || {};
  if (args.name_confirmed === true) return text(tools.confirm(args.name));
  const ask = confirmation(args.name);
  if (modern) {
    const answer = (params.inputResponses || {}).confirm_name;
    if (answer) return named(args, answer);
    const capabilities = params._meta[META + 'clientCapabilities'] || {};
    if (capabilities.elicitation) {
      return {
        resultType: 'input_required',
        inputRequests: {
          confirm_name: {method: 'elicitation/create',
                         params: {mode: 'form', ...ask}},
        },
      };
    }
  } else if (legacy && legacy.capabilities.elicitation) {
    const params = legacy.version >= '2025-11-25' ?
      {mode: 'form', ...ask} : ask;
    return named(args, await request('elicitation/create', params));
  }
  return text('The client cannot ask the rider itself. Ask in the chat:\n' +
              ask.message + '\nthen call name_trip again with the name ' +
              'and name_confirmed: true.', true);
}

async function dispatch(method, params, modern) {
  switch (method) {
    case 'server/discover':
      return {supportedVersions: [MODERN], capabilities: CAPABILITIES,
              _meta: {[META + 'serverInfo']: INFO},
              instructions: INSTRUCTIONS, ...CACHE};
    case 'initialize': {
      const version = LEGACY.includes(params.protocolVersion) ?
        params.protocolVersion : LEGACY[0];
      legacy = {version, capabilities: params.capabilities || {}};
      return {protocolVersion: version, capabilities: CAPABILITIES,
              serverInfo: INFO, instructions: INSTRUCTIONS};
    }
    case 'ping':
      return {};
    case 'tools/list':
      return {tools: tools.TOOLS, ...CACHE};
    case 'tools/call':
      try {
        if (params.name === 'name_trip') {
          return await nameTrip(params, modern);
        }
        return text(await tools.call(params.name, params.arguments || {}));
      } catch (e) {
        return text(String(e.message || e), true);
      }
    default:
      throw new RpcError(-32601, `unknown method ${method}`);
  }
}

async function handle(message) {
  if (message.method === undefined) {
    // a response to a request we sent (legacy elicitation)
    const waiting = pending.get(message.id);
    if (waiting) {
      pending.delete(message.id);
      if (message.error) waiting.reject(new Error(message.error.message));
      else waiting.resolve(message.result);
    }
    return;
  }
  const {id, method} = message;
  const params = message.params || {};
  const modern = Boolean(params._meta &&
                         params._meta[META + 'protocolVersion']);
  if (id === undefined) return;
  try {
    const result = await dispatch(method, params, modern);
    if (modern && !result.resultType) result.resultType = 'complete';
    send({jsonrpc: '2.0', id, result});
  } catch (e) {
    send({jsonrpc: '2.0', id, error: {
      code: e.code || -32603, message: String(e.message || e)}});
  }
}

readline.createInterface({input: process.stdin}).on('line', (line) => {
  if (!line.trim()) return;
  let message;
  try {
    message = JSON.parse(line);
  } catch {
    send({jsonrpc: '2.0', id: null,
          error: {code: -32700, message: 'parse error'}});
    return;
  }
  handle(message);
});
