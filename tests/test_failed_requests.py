"""The server and the page of the plugin say when something failed.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import json
import os
import re
import shutil
import subprocess

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from aiohttp import web

from app.objects.c_ability import Ability
from app.objects.secondclass.c_executor import Executor
from app.objects.secondclass.c_fact import Fact
from app.objects.secondclass.c_link import Link
from app.utility.base_service import BaseService
from app.utility.base_world import BaseWorld
from plugins.gameboard import hook

PLUGIN_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
PAGE = os.path.join(PLUGIN_DIR, 'gui', 'views', 'gameboard.vue')
ASKS_AGAIN = {'getGameboardData': 'asks every three seconds, so the next answer shows the state'}

BODY = dict(red='1', blue='1', link_id='1', is_child_pid=False, updated_pin='1', host='one', name='mine', query='user:*',
            technique='T1082', verify='pid', info='1')


class _Broken:
    """A service of Caldera of which every method fails."""

    def __init__(self, **attributes):
        vars(self).update(attributes)

    def __getattr__(self, name):
        return AsyncMock(side_effect=RuntimeError('broken'))


@pytest.fixture
async def routes(monkeypatch):
    """The routes of the plugin, on a server whose services fail."""
    app = web.Application()
    services = {name: _Broken() for name in ('data_svc', 'rest_svc', 'file_svc')}
    services.update(app_svc=_Broken(application=app), auth_svc=_Broken())
    monkeypatch.setattr(BaseService, '_services', dict(services))
    monkeypatch.setattr(BaseWorld, '_app_configuration', dict(BaseWorld._app_configuration))
    monkeypatch.chdir(os.path.join(PLUGIN_DIR, '..', '..'))
    app_api = hook.GameboardApi
    monkeypatch.setattr(hook, 'GameboardApi', lambda services: app_api(dict(services, gameboard_svc=_Broken())))
    await hook.enable(services)
    return list(app.router.routes())


async def _status(route, body):
    try:
        return (await route.handler(SimpleNamespace(json=AsyncMock(return_value=body)))).status
    except RuntimeError as e:
        assert str(e) == 'broken'
        return 500  # the answer of the web server for an error


async def test_no_route_says_done_when_the_server_failed(routes):
    answers = {f'{route.method} {route.resource.canonical}': await _status(route, BODY) for route in routes if route.method != 'HEAD'}

    assert len(answers) >= 6
    assert {name: status for name, status in answers.items() if status < 500} == {}


@pytest.mark.parametrize('missing', ['name', 'query'])
async def test_an_analytic_needs_a_name_and_a_query(routes, missing):
    route = next(route for route in routes if route.resource.canonical.endswith('/analytic'))

    assert await _status(route, dict(BODY, **{missing: ''})) == 400


# Stands in for the browser. Makes the page with some of its data and a server, and prints what the given steps return.
RUN = r"""
const script = require('fs').readFileSync(process.argv[1], 'utf8').match(/<script>([\s\S]*?)<\/script>/)[1]
  .replace(/import\s*{([^}]*)}\s*from[^;]*;/g, (_, names) => `const {${names.replace(/ as /g, ': ')}} = imported;`)
  .replace('export default', 'return');
const shown = [], known = { toast: ({ message }) => shown.push(message.text ?? message), b64DecodeUnicode: (text) => Buffer.from(text, 'base64').toString() };
globalThis.document = { createTextNode: (text) => ({ text }) };
globalThis.setInterval = () => {};
console.error = () => {};
const component = new Function('imported', script)(new Proxy(known, { get: (all, name) => all[name] ?? (() => '') }));
const make = (server, state) => {
  const page = { ...component.data(), ...state, $refs: {}, $api: { get: server, post: server, put: server, patch: server, delete: server } };
  for (const [name, method] of Object.entries(component.methods)) page[name] = method.bind(page);
  return page;
};
const wait = () => new Promise((done) => setTimeout(done));
new (async () => {}).constructor('make', 'shown', 'wait', 'methods', process.argv[2])(make, shown, wait, Object.keys(component.methods))
  .then((result) => console.log(JSON.stringify(result)));
"""


def _on_page(steps):
    done = subprocess.run(['node', '-e', RUN, PAGE, steps], capture_output=True, text=True, timeout=60)
    assert done.stderr == ''
    return json.loads(done.stdout)


needs_node = pytest.mark.skipif(not shutil.which('node'), reason='needs node')


@needs_node
def test_page_says_that_a_request_failed():
    """Finds the methods that ask the server itself. Each is called for what is open on the page."""
    messages = _on_page("""
      const messages = {}, operation = { id: 'x' }, open = { redOperation: operation, blueOperation: operation, modal: { content: { id: operation } } };
      for (const name of methods) {
        let asked = false;
        shown.length = 0;
        const page = make(async () => { asked = true; throw new Error('refused'); }, open);
        try { await page[name](operation); } catch { /* a method that needs something else */ }
        if (asked) messages[name] = [...shown];
      }
      return messages;
    """)

    assert len(messages) >= 5
    assert {name for name, shown in messages.items() if not shown} == set(ASKS_AGAIN)


@needs_node
def test_page_gives_the_reason_of_the_server():
    assert _on_page("""
      const refusal = Object.assign(new Error(), { response: { data: { error: 'It needs a name and a query.' } } });
      await make(async () => { throw refusal; }).createAnalytic({});
      return shown;
    """) == ['The analytic was not created. It needs a name and a query.']


@needs_node
@pytest.mark.parametrize('second, output', [('refused', ''), ('late', 'second')])
def test_window_shows_only_the_output_of_its_own_command(second, output):
    """Also when that output cannot be read, and when the output of the command before comes last."""
    assert _on_page("""
      const answers = {}, page = make((path, { link_id }) => new Promise((give, refuse) => { answers[link_id] = { give, refuse }; }));
      page.openModal('Facts', { id: 'first' });
      if ('%s' === 'refused') { answers.first.give({ data: { output: btoa('first') } }); await wait(); }
      page.openModal('Facts', { id: 'second' });
      if ('%s' === 'refused') { answers.second.refuse(new Error()); await wait(); return page.linkOutput; }
      answers.second.give({ data: { output: btoa('second') } }); await wait();
      answers.first.give({ data: { output: btoa('first') } }); await wait();
      return page.linkOutput;
    """ % (second, second)) == output


@needs_node
def test_window_says_nothing_about_the_command_before():
    assert _on_page("""
      const refusals = {}, page = make((path, { link_id }) => new Promise((give, refuse) => { refusals[link_id] = refuse; }));
      for (const id of ['first', 'second']) page.openModal('Facts', { id });
      refusals.first(new Error()); await wait();
      const before = shown.length;
      refusals.second(new Error()); await wait();
      return [before, shown.length];
    """) == [0, 1]


@needs_node
def test_searches_hold_every_fact_that_the_page_knows():
    with open(PAGE, encoding='utf-8') as f:
        traits = sorted(set(re.findall(r"fact\.trait === '([\w.]+)'", f.read())))

    searches = _on_page("""
      const facts = %s.map((trait) => ({ trait, value: `value of ${trait}` }));
      return make().generateQueries({ pin: 1, finish: '2026-01-01T08:00:00Z', facts }, 'blue');
    """ % json.dumps(traits))

    assert len(traits) >= 2
    assert [(name, trait) for name, texts in searches.items() for trait in traits if f'value of {trait}' not in ''.join(texts)] == []


@needs_node
@pytest.mark.parametrize('side', ['red', 'blue'])
def test_searches_hold_a_value_as_sysmon_writes_it(side):
    """The page gets a command as the server sends it. No space stands between a value and the quotes, braces or stars around it."""
    guid, command = '8a4c71d5-0c6b-68f1-0000-0010f29d2f00', 'whoami'
    link = Link(command=BaseWorld.encode_string(f'{command} /all'), paw='one', ability=Ability(ability_id='one'),
                executor=Executor(name='psh', platform='windows'))
    link.pid, link.pin, link.finish = 1, 1, '2026-01-01T08:00:00Z'
    link.facts = [Fact(trait='host.process.guid', value=guid), Fact(trait='host.process.recordid', value='7')]
    searches = _on_page('return Object.values(make().generateQueries(%s, "%s")).flat();' % (json.dumps(link.display), side))

    quoted = [text for search in searches for text in re.findall('"([^"]*)"', search)]
    assert ('{%s}' % guid if side == 'blue' else '*%s*' % command) in quoted
    assert len(searches) >= 6
    assert [text for text in quoted if re.search(r'^[{*]* | [}*]*$', text)] == []
