const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const root = path.resolve(__dirname, '..');
let handler, denied = false;
const context = {
  require(name) {
    if (name === 'http') return { createServer(fn) { handler = fn; return { listen() {} }; } };
    if (name === 'fs') return {
      mkdirSync() {},
      readdirSync() { if (denied) throw Object.assign(new Error('Permission denied'), { code: 'EACCES' }); return ['pw_frontend.vhdx']; },
      statSync() { return { size: 1024, mtime: new Date(0) }; }
    };
    if (name === 'busboy') return () => {};
    return require(name);
  },
  process: { env: {} }, __dirname: path.join(root, '03_artifact_server'),
  console: { log() {}, error() {} }, URL
};
vm.runInNewContext(fs.readFileSync(path.join(root, '03_artifact_server/server.js'), 'utf8'), context);
function request() {
  const result = {};
  handler({ method: 'GET', url: '/api/files', headers: { host: 'localhost' } }, {
    writeHead(status) { result.status = status; }, end(body) { result.body = JSON.parse(body); }
  });
  return result;
}
assert.equal(request().body.files[0].name, 'pw_frontend.vhdx');
denied = true;
const failure = request();
assert.equal(failure.status, 503);
assert.match(failure.body.error, /storage is unavailable/);
assert.equal(failure.body.files, undefined);
denied = false;
assert.equal(request().status, 200);

(async () => {
  const html = fs.readFileSync(path.join(root, '03_artifact_server/public/index.html'), 'utf8');
  const script = html.slice(html.indexOf('    async function loadFiles()'), html.indexOf('    function esc(str)'));
  const fileList = { innerHTML: '' };
  const ui = { fileList, fetch: async () => ({ ok: false, json: async () => failure.body }), esc: s => s };
  vm.runInNewContext(script, ui);
  await ui.loadFiles();
  assert.match(fileList.innerHTML, /storage is unavailable/);
  assert.doesNotMatch(fileList.innerHTML, /not built yet/);
  console.log('PASS: storage permission errors return 503, UI shows the error, and listing recovers');
})().catch(error => { console.error(error); process.exitCode = 1; });
