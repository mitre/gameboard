"""The numbers and lists of the pages say the same as the answer of the server.

What the three shares mean follows from the points that the server gives, always for one process of the board:
- true positive: red ran a step in it and blue has a step for it, so red gets no points;
- false negative: red ran a step in it and blue has none, so blue loses points;
- false positive: blue has a step for it and red ran none, so blue loses points.
A step that names no process stands under the number 0, so all such steps are one line of the board and count once.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import itertools
import json
import re

import pytest

from app.objects.c_ability import Ability
from app.objects.c_operation import Operation
from app.objects.secondclass.c_executor import Executor
from app.objects.secondclass.c_link import Link
from app.utility.base_world import BaseWorld

from .pages import WEB_FILES, read_tags, needs_node, on_page, read_page

# How many steps red and blue have for a process of each kind, and a word from the reason that the server then gives for the points
KINDS = {'True Positive': (1, 2), 'False Positive': (0, 1), 'False Negative': (2, 0)}
REASONS = {'True Positive': 'detected this activity', 'False Positive': 'not performed', 'False Negative': 'not detected'}
NOTHING = '-'
PAGES = [file for file in WEB_FILES if '/plugin/gameboard/pieces' in read_page(file)]
OPEN = "{ redOperation: { id: 'red' }, blueOperation: { id: 'blue' } }"

# Shows the boards one after the other on the same page. Gives for each the text of every place that has a name and a computed text.
SHOW = """
  const { places, boards } = %s;
  let board;
  const page = make(async () => ({ data: board }), """ + OPEN + """), all = [];
  for (board of boards) {
    await page.getGameboardData();
    await wait();
    all.push(places.map(([name, code]) => [name, String(new Function('page', `with (page) { return ${code}; }`)(page))]));
  }
  return all;
"""

# Cuts each list in the answers of the server down to one entry and then to none, and gives by its name: whether the page holds that entry,
# and whether it holds nothing of the answer before when the list is empty. Numbers are not entries of a list, such as the points of both teams.
CUT = """
  const answers = %s, found = {}, state = () => (""" + OPEN + """);
  const lists = (value, way) => Object.entries(value ?? {}).flatMap(([key, item]) => Array.isArray(item)
    ? (item.some((entry) => typeof entry !== 'number') ? [[...way, key]] : []) : typeof item === 'object' ? lists(item, [...way, key]) : []);
  const cut = (way, size) => {
    const copy = JSON.parse(JSON.stringify(answers)), key = way.at(-1), holder = way.slice(0, -1).reduce((value, name) => value[name], copy);
    holder[key] = holder[key].slice(0, size);
    return [copy, JSON.stringify(holder[key][0])];
  };
  const load = async (page) => { await page.initGameboard(); await page.getGameboardData(); await wait(); return JSON.stringify(page); };
  for (const way of lists(answers, [])) {
    const [one, entry] = cut(way, 1), [none] = cut(way, 0), asked = new Set();
    let answer = one;
    const server = async (path) => { asked.add(path); return { data: answer[path] }; };
    const page = make(server, state()), count = (text) => text.split(entry).length;
    const withOne = await load(page);
    answer = none;
    const after = await load(page), fresh = await load(make(server, state()));
    if (asked.has(way[0])) found[way.join(' ')] = [count(withOne) > count(fresh), after === fresh];
  }
  return found;
"""


def _places(page):
    """The places of a page that have a name, and the code of the text that they show."""
    return [(name, attributes['text']) for _, attributes, _ in read_tags(read_page(page))
            if 'text' in attributes and (name := attributes.get('title') or attributes.get('alt'))]


@pytest.fixture
def board(client, services):
    """Asks the server for the board of an exercise with these processes, given as how many steps red and blue have for each."""
    def step(team, place, number):
        link = Link(id=f'{team} {place}', command='', paw=team, ability=Ability(ability_id=team, tactic='detection'),
                    executor=Executor(name='sh', platform='linux'), status=0)
        link.pid = link.pin = number
        link.finish = '2026-01-01T08:00:00Z'
        return link

    async def ask(processes):
        for side, team in enumerate(('red', 'blue')):
            operation = Operation(id=team, name=team, access=BaseWorld.Access[team.upper()])
            numbers = [number for number, steps in enumerate(processes, start=100) for _ in range(steps[side])]
            operation.chain += [step(team, place, number) for place, number in enumerate(numbers)]
            for old in await services['data_svc'].locate('operations', dict(id=team)):
                services['data_svc'].ram['operations'].remove(old)
            await services['data_svc'].store(operation)
        answer = await client.post('/plugin/gameboard/pieces', json=dict(red='red', blue='blue'))
        assert answer.status == 200
        return await answer.json()
    return ask


@needs_node
@pytest.mark.parametrize('page', PAGES)
@pytest.mark.parametrize('processes, shares', [
    ([(1, 0)] * 3, (0, 0, 100)),                        # blue noticed nothing
    ([(1, 1)] * 3, (100, 0, 0)),                        # everything
    ([(1, 1), (1, 0), (1, 0), (0, 1)], (25, 25, 50)),   # something, and a false alarm
    ([(0, 1), (0, 1)], (0, 100, 0)),                    # only false alarms
    ([(1, 1)], (100, 0, 0)),                            # a single process, of each kind
    ([(1, 0)], (0, 0, 100)),
    ([(0, 1)], (0, 100, 0)),
    ([(1, 9), (1, 0)], (50, 0, 50)),                    # a process counts once, however many steps belong to it
    ([(9, 1), (1, 0)], (50, 0, 50)),
    ([(1, 1), (0, 1), (1, 0)], (33, 34, 33)),           # none is left over by the rounding
    ([], None),
])
async def test_shares_of_what_blue_noticed(board, page, processes, shares):
    places = [(name, code) for name, code in _places(page) if name in KINDS]

    [shown] = on_page(SHOW % json.dumps(dict(places=places, boards=[await board(processes)])), page)

    assert dict(shown) == dict(zip(KINDS, [f'{share}%' for share in shares] if shares else [NOTHING] * len(KINDS)))


@needs_node
@pytest.mark.parametrize('page', PAGES)
async def test_every_number_agrees_with_the_answer_of_the_server(board, page):
    """For every mix of processes, one after the other on the same page. The reasons of the server say of which kind a process is."""
    mixes = list(itertools.product(range(4), repeat=len(KINDS)))
    boards = [await board([steps for steps, times in zip(KINDS.values(), mix) for _ in range(times)]) for mix in mixes]
    boards += boards[:1]  # the board is empty again
    places, wrong = _places(page), []

    for answer, shown in zip(boards, on_page(SHOW % json.dumps(dict(places=places, boards=boards)), page)):
        numbers = {name: ''.join(text for other, text in shown if other == name) for name, _ in shown}
        reasons = [{step['points']['reason'] for step in (*sides['red'], *sides['blue'])} for _, sides in answer['exchanges']]
        counts = {kind: sum(any(word in reason for reason in process) for process in reasons) for kind, word in REASONS.items()}
        assert sum(counts.values()) == len(reasons), 'the server gives points for another reason than this test knows'
        expected = {f'{team} team points': f'{abs(points):02}' for team, points in zip(('Red', 'Blue'), answer['points'])}
        shares = {name: int(text.rstrip('%')) for name, text in numbers.items() if re.fullmatch(r'\d+%', text)}
        right = numbers.keys() == {*expected, *KINDS} and all(numbers[name] == text for name, text in expected.items())
        if reasons:
            right = right and shares.keys() == KINDS.keys() and sum(shares.values()) == 100
            right = right and all(abs(shares[kind] - 100 * count / len(reasons)) <= 1 for kind, count in counts.items())
            right = right and all(shares[kind] == 0 for kind, count in counts.items() if not count)
        else:
            right = right and all(numbers[kind] == NOTHING for kind in KINDS)
        if not right:
            wrong.append((counts, answer['points'], numbers))

    assert len(PAGES) >= 2 and len(boards) > 64
    assert wrong[:3] == []


@needs_node
@pytest.mark.parametrize('page, most', [(page, 1 if page.startswith('templates') else 5) for page in PAGES])
async def test_every_list_of_the_server_is_on_the_page_from_its_first_entry_on(client, board, page, most):
    """And nothing of it stays when it is empty at the next look. The server itself fills in the other lists of the older page."""
    answers = {'/plugin/gameboard/pieces': await board(KINDS.values()),
               '/plugin/gameboard/ops': await (await client.get('/plugin/gameboard/ops')).json()}

    found = on_page(CUT % json.dumps(answers), page)

    assert len(found) >= most
    assert {name: seen for name, seen in found.items() if seen != [True, True]} == {}
