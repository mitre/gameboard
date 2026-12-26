"""The pages of the plugin without a browser: node runs their methods."""
import html
import json
import os
import re
import shutil
import subprocess

import pytest

PLUGIN_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
PAGE = os.path.join('gui', 'views', 'gameboard.vue')
WEB_FILES = sorted(os.path.relpath(os.path.join(folder, name), PLUGIN_DIR) for part in ('gui', 'templates', 'static')
                   for folder, _, names in os.walk(os.path.join(PLUGIN_DIR, part)) for name in names if name.endswith(('.vue', '.html', '.js')))
# A tag with its id, its attributes and the text behind it. A page that is made for Vue is written in pug, where a div needs no name.
PUG = re.compile(r'<template lang="pug">\n(.*)\n</template>', re.DOTALL)
PUG_TAG = re.compile(r'^ *(\w+|(?=[.#]))(?:#([\w-]+))?[.\w-]*(?:\(((?:[^()"]|"[^"]*")*)\))?(.*)$', re.MULTILINE)
HTML_TAG = re.compile(r'<(\w+)()((?:[^<>"]|"[^"]*")*)>([^<]*)')
ATTRIBUTE = re.compile(r'([:@\w.-]+)(?:="([^"]*)")?')
# v-text and x-text are both read as "text", v-bind:value and x-bind:value as ":value"
PREFIX, SHORT = re.compile(r'^[vx]-(for$|bind:|on:)?'), {'for': 'loop', 'bind:': ':', 'on:': '@'}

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
    assert done.stderr == '', done.stderr
    return json.loads(done.stdout)


def read_page(page=PAGE):
    with open(os.path.join(PLUGIN_DIR, page), encoding='utf-8') as f:
        return f.read()


def read_tags(page):
    pug = PUG.search(page)
    for tag, name, attributes, words in (PUG_TAG if pug else HTML_TAG).findall(pug[1] if pug else page):
        attributes = {PREFIX.sub(lambda found: SHORT.get(found[1], ''), key): html.unescape(code) for key, code in ATTRIBUTE.findall(attributes)}
        yield tag, dict(attributes, id=name or attributes.get('id')), re.sub('{{(.*?)}}', r'${\1}', html.unescape(words).strip())


def read_choices(page):
    """The selects and the radio buttons of a page: what a choice sets and calls, and the code for what each option sends and shows."""
    choices, loop, convert = {}, None, '' if PUG.search(page) else 'String'  # only Vue keeps a value that is no text
    for tag, attributes, words in read_tags(page):
        kind = attributes.get('type', tag)
        loop = attributes.get('loop') or (loop if kind in ('template', 'option') else None)
        sets = attributes.get('model') or attributes.get('model.number')
        shows = attributes.get('text') or f'`{words}`'
        sends = '%s(%s)' % (convert, attributes.get(':value') or (json.dumps(attributes['value']) if 'value' in attributes else shows))
        if kind == 'radio':
            shows = json.dumps(attributes['id'])
            if not sets:
                sets, sends = attributes['@click'].split(' = ')
            elif 'model.number' in attributes:
                sends = f'Number({sends})'
        if kind in ('select', 'radio'):
            choice = choices.setdefault(sets, dict(name=attributes['id'], sets=sets, calls=attributes.get('@change'), options=[]))
        if kind in ('option', 'radio'):
            choice['options'].append(dict(loop=loop, sends=sends, shows=shows))
    return list(choices.values())
