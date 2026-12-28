"""Each route of the plugin on the server of Caldera: its answer, and what it says without a login and to a request that it cannot read.

The routes come from the server, so a new one is asked too.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import pickle
from functools import reduce
from unittest.mock import AsyncMock

import pytest
from aiohttp import web

from app.objects.c_ability import Ability
from app.objects.secondclass.c_executor import Executor
from app.service.auth_svc import HEADER_API_KEY
from plugins.gameboard.hook import API

from .conftest import NAME

OPERATIONS = dict(red='red-id', blue='blue-id')
# A request that each route can answer, and a name from the answer
REQUESTS = {
    ('GET', f'{API}/ops'): (None, 'red_ops'),
    ('POST', f'{API}/pieces'): (OPERATIONS, 'exchanges'),
    ('POST', f'{API}/pin'): (dict(link_id='T1033 on first', host='first', is_child_pid=False, updated_pin='1'), 'multiple_links'),
    ('POST', f'{API}/analytic'): (dict(name='mine', query='user:*'), None),
    ('POST', f'{API}/detection'): (dict(host='first', technique='T1033', verify='pid', info='4711', blueOpId='blue-id'), 'verified'),
}
NOT_FIELDS = [[1], 'text', ['ab'], 5, None, True]
MARK = 'mark of a value'
# Values that no field has, each with the mark in it: a list, an object, and many lists inside each other
NOT_VALUES = [[MARK], {MARK: MARK}, reduce(lambda inside, _: [inside], range(600), MARK)]


@pytest.fixture
def routes(client, services):
    """The routes that the server has while the plugin is on."""
    return {(route.method, route.resource.canonical) for route in services['app_svc'].plugin_routes}


def test_every_route_is_below_the_name_of_the_plugin(routes):
    assert routes == REQUESTS.keys()
    assert {path for _, path in routes if not path.startswith(f'/api/v2/plugins/{NAME}/')} == set()


@pytest.fixture
async def reference(services):
    """The ability of Response that an analytic is made from."""
    executor = Executor(name='elasticsearch', platform='linux')
    await services['data_svc'].store(Ability(ability_id='bf565e6a-0037-4aa4-852f-1afa222c76db', executors=[executor]))


class Body(dict):
    """What somebody has sent. Remembers which fields the server looks for."""
    def __init__(self, fields):
        super().__init__(fields)
        self.read = set()

    def get(self, name, default=None):
        self.read.add(name)
        return super().get(name, default)

    def __getitem__(self, name):
        self.read.add(name)
        return super().__getitem__(name)


@pytest.mark.parametrize('method, path', REQUESTS)
async def test_answer(reference, client, monkeypatch, method, path):
    """REQUESTS has every field that the route reads, so that the tests below try each of them."""
    fields, name = REQUESTS[method, path]
    body = Body(fields or {})
    monkeypatch.setattr(web.Request, 'json', AsyncMock(return_value=body))

    async with client.request(method, path, json=fields) as answer:
        assert (answer.status, answer.content_type) == (200, 'application/json')
        assert name in await answer.json() if name else await answer.json() == 'success'
    assert body.read == body.keys()


async def test_every_route_needs_a_login(routes, client):
    for method, path in routes:
        for key in ('', 'wrong'):
            async with client.request(method, path, headers={HEADER_API_KEY: key}, json={}, allow_redirects=False) as answer:
                assert answer.status == 401, (method, path)


async def test_a_pin_from_a_child_process_needs_a_host(client):
    known, _ = REQUESTS['POST', f'{API}/pin']
    async with client.post(f'{API}/pin', json=dict(known, is_child_pid=True, host='')) as answer:
        assert (answer.status, await answer.json()) == (200, dict(message='Host not selected', multiple_links=False))


async def test_a_request_that_cannot_be_read_is_refused(routes, client):
    """Such as a body that is no JSON, or JSON without fields. A route may also have an answer for a request without the fields that it knows."""
    posts = [path for method, path in routes if method != 'GET']
    for path in posts:
        for body in ('{', '', b'\xff{}'):
            async with client.post(path, data=body, headers={'Content-Type': 'application/json'}) as answer:
                assert answer.status == 400, (path, body)
        for fields in NOT_FIELDS:
            async with client.post(path, json=fields) as answer:
                assert answer.status == 400, (path, fields)
        for fields in ({}, dict(unknown=1)):
            async with client.post(path, json=fields) as answer:
                assert answer.status < 500, (path, fields)

    assert len(posts) >= 4


@pytest.mark.parametrize('fields, status', [
    (dict(link_id='unknown'), 404),
    (dict(is_child_pid=True, host='first', updated_pin='abc'), 400),
    (dict(updated_pin='abc'), 400),
    (dict(updated_pin=None), 400),
    (dict(updated_pin=float('inf')), 400),
])
async def test_a_pin_needs_a_step_and_a_number(client, exercise, services, fields, status):
    known, _ = REQUESTS['POST', f'{API}/pin']
    async with client.post(f'{API}/pin', json=dict(known, **fields)) as answer:
        assert answer.status == status and (await answer.json())['error']
    [operation] = await services['data_svc'].locate('operations', dict(id='red-id'))
    assert {link.pin for link in operation.chain} == {0}


async def test_a_detection_needs_an_operation_that_exists(client, exercise, services):
    """Somebody can delete the one that blue has chosen. Then nothing is added anywhere, and the answer says why."""
    known, _ = REQUESTS['POST', f'{API}/detection']
    before = pickle.dumps(services['data_svc'].ram)
    async with client.post(f'{API}/detection', json=dict(known, blueOpId='deleted')) as answer:
        assert answer.status == 404 and (await answer.json())['error']
    assert pickle.dumps(services['data_svc'].ram) == before


def _is_kept(services):
    """Whether the mark is in what the server saves, or in what the plugin has handed to a service of Caldera."""
    return MARK.encode() in pickle.dumps(services['data_svc'].ram) or MARK in repr(services['rest_svc'].mock_calls)


async def test_abilities_without_a_tactic_stand_together(client, services, tmp_path):
    """A file of an ability can leave the tactic out."""
    techniques = [['T1', 'One'], ['T2', 'Two']]
    for technique, name in techniques:
        file = tmp_path / f'{technique}.yml'
        file.write_text(f'- id: {technique}\n  name: {name}\n  technique: {{attack_id: {technique}, name: {name}}}\n  platforms: {{linux: {{sh: {{command: id}}}}}}\n')
        await services['data_svc'].load_ability_file(str(file), services['data_svc'].Access.RED)

    async with client.get(f'{API}/ops') as answer:
        assert answer.status == 200, await answer.text()
        tactics = (await answer.json())['tactics']

    assert sorted(tactics.pop('null')) == techniques
    assert {tactic: len(found) for tactic, found in tactics.items()} == dict(discovery=2, collection=1)


@pytest.mark.parametrize('path, field', [(path, field) for (_, path), (fields, _) in REQUESTS.items() for field in fields or ()])
async def test_a_value_that_no_field_has_is_not_kept(services, reference, client, path, field):
    """Such as a list where a text belongs."""
    known, _ = REQUESTS['POST', path]
    for value in NOT_VALUES:
        async with client.post(path, json={**known, field: value}) as answer:
            assert answer.status < 500, await answer.text()
        assert not _is_kept(services)


@pytest.mark.parametrize('field', ['name', 'query'])
async def test_an_analytic_keeps_its_texts(services, reference, client, field):
    async with client.post(f'{API}/analytic', json=dict(name='mine', query='user:*') | {field: MARK}) as answer:
        assert answer.status == 200 and _is_kept(services)
