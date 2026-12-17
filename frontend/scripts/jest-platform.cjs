// JSDOM used by CRA does not expose Node's standard text codecs.
// Install only missing globals before loading the real React Router modules.
const { TextEncoder, TextDecoder } = require("node:util");
globalThis.TextEncoder ??= TextEncoder;
globalThis.TextDecoder ??= TextDecoder;
