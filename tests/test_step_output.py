"""A click on a step of the board shows the output of this step, to the team that it belongs to.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import json
from itertools import product

import pytest

from app.service.auth_svc import HEADER_API_KEY
from app.utility.base_world import BaseWorld
from plugins.gameboard.app.gameboard_svc import GameboardService
from plugins.gameboard.hook import API

from .conftest import KEYS
from .pages import needs_node, on_page, read_page, read_tags

# Opens a page with one board, and clicks on every step there. Gives for each what the page asked the server and what it then shows.
CLICK = """
  const { board, tags, chosen } = %s, asked = [], clicked = [];
  const page = make(async (path, body) => { asked.push(path); return { data: body ? board : { result: btoa(`output of ${path}`) } }; },
    { redOperation: { id: 'red-id' }, blueOperation: { id: 'blue-id' } });
  await page.getGameboardData();
  Object.assign(page, chosen);
  for (const [text, names] of draw(page, tags).places.filter(([text]) => text.includes('Facts'))) {
    asked.length = 0;
    await act(page, text, names);
    clicked.push([page.modal.content.id ?? null, [...asked], page.linkOutput]);
  }
  return clicked;
"""


@pytest.fixture
async def board(client, services, exercise):
    """An exercise in which blue has found two of the steps: one of its own operation, and one that somebody has entered by hand."""
    red, blue = [(await services['data_svc'].locate('operations', dict(id=f'{team}-id')))[0] for team in KEYS]
    services['file_svc'].read_result_file = lambda link_id: BaseWorld.encode_string(f'output of {link_id}')
    service = GameboardService(services)
    for kind in ('pid', 'guid'):
        await service.add_detection(kind, red.chain[0].id, blue.id)
    blue.chain[0].id = 'id with/other signs?'
    answer = await client.post(f'{API}/pieces', json=dict(red=red.id, blue=blue.id))
    return dict(board=await answer.json(), steps={link.id: team for team, operation in dict(red=red, blue=blue).items() for link in operation.chain})


def _click_all(board, **chosen):
    return on_page(CLICK % json.dumps(dict(board=board['board'], tags=[attributes for _, attributes, _ in read_tags(read_page())], chosen=chosen)))


@needs_node
async def test_each_step_shows_its_own_output(client, board):
    clicked = _click_all(board)

    assert {step for step, *_ in clicked if step} == board['steps'].keys() and len(board['steps']) >= 8
    for (step, asked, shown), team in product([click for click in clicked if click[0]], KEYS):
        [path] = asked
        assert shown == f'output of {path}'
        async with client.get(path, headers={HEADER_API_KEY: KEYS[team]}) as answer:
            if team == board['steps'][step]:
                assert (answer.status, BaseWorld.decode_bytes((await answer.json())['result'])) == (200, f'output of {step}')
            else:
                assert answer.status in (403, 404), 'the output of a step belongs to its team'


@needs_node
async def test_a_step_belongs_to_the_operation_that_is_still_shown(board):
    """Somebody has already chosen other operations, and the answer about them has not come yet."""
    others = _click_all(board, redOperation=dict(id='other red'), blueOperation=dict(id='other blue'))

    assert [asked for _, asked, _ in others] == [asked for _, asked, _ in _click_all(board)]


@pytest.fixture
async def saved_detection(services, exercise):
    """A detection as an earlier version has saved it, with a number as its id. It is there before the plugin starts."""
    await GameboardService(services).add_detection('pid', next(iter(exercise.steps.values())), 'blue-id')
    [operation] = await services['data_svc'].locate('operations', dict(id='blue-id'))
    operation.chain[0].id = 123456
    services['file_svc'].read_result_file = BaseWorld.encode_string


async def test_the_output_of_a_detection_from_an_earlier_version(saved_detection, client):
    async with client.get('/api/v2/operations/blue-id/links/123456/result') as answer:
        assert (answer.status, BaseWorld.decode_bytes((await answer.json())['result'])) == (200, '123456')
