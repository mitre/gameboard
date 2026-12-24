"""The pages of the plugin without a browser: node runs their methods."""
import json
import os
import shutil
import subprocess

import pytest

PLUGIN_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
PAGE = os.path.join('gui', 'views', 'gameboard.vue')

# Stands in for the browser. Makes a page with some of its data and a server, and prints what the given steps return.
# Every pop-up is kept: the place of the page that opened it, its words, and whether it got them as text.
RUN = r"""
const script = [...require('fs').readFileSync(process.argv[1], 'utf8').matchAll(/<script>([\s\S]*?)<\/script>/g)].at(-1)[1]
  .replace(/import\s*{([^}]*)}\s*from[^;]*;/g, (_, names) => `const {${names.replace(/ as /g, ': ')}} = known;`)
  .replace('export default', 'return')
  .replace(/^\s*function (\w+)\(\)/, 'return $1(); function $1()').replace(/{{.*?}}/g, '[]');  // the older page is a function in a template
const popups = [], shown = [];
const open = (message, place) => { popups.push({ place, words: message.text ?? message, isText: typeof message !== 'string' }); shown.push(popups.at(-1).words); };
const toast = (popup) => open(popup.message ?? popup, new Error().stack.split('\n')[2]);
const known = { toast, b64DecodeUnicode: (text) => Buffer.from(text, 'base64').toString() };
Object.assign(globalThis, known, { document: { createTextNode: (text) => ({ text }) }, bulmaToast: { toast }, setInterval: () => {} });
console.error = () => {};
const create = () => new Function('known', script)(new Proxy(known, { get: (all, name) => all[name] ?? (() => '') }));
const make = (server, state) => {
  const component = create();
  globalThis.restRequest = (method, body, then, path = '/api/rest') => server(path, body).then(({ data }) => then(data));
  const page = { ...(component.data?.() ?? component), ...state, $refs: {}, $api: { get: server, post: server, put: server, patch: server, delete: server } };
  for (const [name, method] of Object.entries(component.methods ?? {})) page[name] = method.bind(page);
  return page;
};
const wait = () => new Promise((done) => setTimeout(done));
const methods = Object.entries(create().methods ?? create()).filter(([, method]) => typeof method === 'function').map(([name]) => name);
new (async () => {}).constructor('make', 'shown', 'popups', 'wait', 'methods', process.argv[2])(make, shown, popups, wait, methods)
  .then((result) => console.log(JSON.stringify(result)));
"""

needs_node = pytest.mark.skipif(not shutil.which('node'), reason='needs node')


def on_page(steps, page=PAGE):
    done = subprocess.run(['node', '-e', RUN, os.path.join(PLUGIN_DIR, page), steps], capture_output=True, text=True, timeout=60)
    assert done.stderr == ''
    return json.loads(done.stdout)


def read_page(page=PAGE):
    with open(os.path.join(PLUGIN_DIR, page), encoding='utf-8') as f:
        return f.read()
