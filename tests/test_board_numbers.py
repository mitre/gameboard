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
from app.objects.secondclass.c_fact import Fact
from app.objects.secondclass.c_link import Link
from app.utility.base_world import BaseWorld

from .pages import WEB_FILES, read_tags, needs_node, on_page, read_page

# How many steps red and blue have for a process of each kind, and a word from the reason that the server then gives for the points
KINDS = {'True Positive': (1, 2), 'False Positive': (0, 1), 'False Negative': (2, 0)}
REASONS = {'True Positive': 'detected this activity', 'False Positive': 'not performed', 'False Negative': 'not detected'}
NOTHING = '-'
MIN_LOOPS = 11  # counted on the day this test was written; lower it only with a reason
ONE_OF_EACH = [(min(red, 1), min(blue, 1)) for red, blue in KINDS.values()]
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

# Draws the page for each of the answers, as it opens and after each click that it then offers, and tries each entry of every list alone and
# MANY times: of the lists that the page holds then, and, as it opens, of those in the answers of the server. Both have to be seen in the same
# places. And if one entry of a list that the page holds can be seen, all of them can. Gives by the name of the list what is not so, and what
# stays of a list that is empty at the next look. And all places that were seen.
LISTS = """
  const { boards, tags, tactic, MANY } = %s, wrong = {}, seen = new Set();
  const kind = (item) => (Array.isArray(item) ? 'list' : typeof item), copy = structuredClone;
  // The numbers of the points, and a pair of a process id and its steps, are no lists that can be longer or shorter
  const isList = (item) => Array.isArray(item) && new Set(item.map(kind)).size === 1 && kind(item[0]) !== 'number';
  const lists = (value, way = []) => Object.entries(value ?? {}).flatMap(([key, item]) => (typeof item !== 'object' ? []
    : [...(isList(item) ? [[...way, key]] : []), ...lists(item, [...way, key])]));
  const holder = (value, way) => way.slice(0, -1).reduce((part, name) => part[name], value);
  const look = (page) => { const { drawn } = draw(page, tags); drawn.forEach((place) => seen.add(place)); return drawn; };
  const compare = (name, one, many) => {
    const other = [[one, many], [many, one]].flatMap(([some, others]) => [...some].filter(([key]) => !others.has(key)).map(([, place]) => place));
    if (other.length) wrong[name] = [...new Set(other)];
  };
  // What the page holds, with equal entries of a list only once
  const once = (value) => {
    if (Array.isArray(value)) return [...new Map(value.map(once).map((item) => [JSON.stringify(item), item])).values()];
    return value && typeof value === 'object' ? Object.fromEntries(Object.entries(value).map(([key, item]) => [key, once(item)])) : value;
  };
  const held = (value) => JSON.stringify(once(value));
  const load = async (page) => { await page.initGameboard(); await page.getGameboardData(); await wait(); return held(page); };
  const open = async (server) => {
    const page = make(server, { redOperation: { id: 'red' }, blueOperation: { id: 'blue' }, selectedTactic: tactic });
    return [page, await load(page)];
  };
  for (const answers of boards) {
    const done = new Set(), ways = [[]];
    for (const way of ways) {
      const [page] = await open(async (path) => ({ data: copy(answers[path] ?? {}) }));
      for (const code of way) await act(page, code, draw(page, tags).actions.get(code));
      look(page);
      for (const code of draw(page, tags).actions.keys()) if (!done.has(code)) { done.add(code); ways.push([...way, code]); }
      for (const place of lists(page)) {
        const part = holder(page, place), key = place.at(-1), all = part[key], name = `${way} ${place.join('.')}`;
        const hidden = all.filter((entry) => {
          const [none, one, many] = [0, 1, MANY].map((size) => { part[key] = Array(size).fill(entry); page.$watch(place[0]); return look(page); });
          compare(name, one, many);
          return String([...none.keys()]) === String([...one.keys()]);
        });
        if (hidden.length && hidden.length < all.length) wrong[`${name}, some entries`] = 'nobody ever sees these';
        part[key] = all;
        page.$watch(place[0]);
      }
    }
    for (const way of lists(answers)) {
      const cut = (entries) => { const other = copy(answers); holder(other, way)[way.at(-1)] = entries; return other; };
      const name = way.join('.');
      for (const entry of holder(answers, way)[way.at(-1)]) {
        let answer = cut(Array(MANY).fill(entry));
        const server = async (path) => ({ data: copy(answer[path] ?? {}) });
        const [many, ofMany] = await open(server);
        answer = cut([entry]);
        const [one, ofOne] = await open(server);
        compare(name, look(one), look(many));
        if (ofOne !== ofMany) wrong[`${name} with one entry`] = 'the page holds something else';
        answer = cut([]);
        if (await load(one) !== (await open(server))[1]) wrong[`${name} when it is empty`] = 'something stays';
      }
    }
  }
  return { wrong, seen: [...seen] };
"""


def _places(page):
    """The places of a page that have a name, and the code of the text that they show."""
    return [(name, attributes['text']) for _, attributes, _ in read_tags(read_page(page))
            if 'text' in attributes and (name := attributes.get('title') or attributes.get('alt'))]


@pytest.fixture
def board(client, services):
    """Asks the server for the board of an exercise with these processes, given as how many steps red and blue have for each."""
    def step(team, place, number):
        link = Link(id=f'{team} {place}', command='', paw=team, ability=Ability(ability_id=team, tactic='detection', technique_id='T1', technique_name=team),
                    executor=Executor(name='sh', platform='linux'), status=0)
        link.pid = link.pin = number
        link.finish, link.facts, link.output = '2026-01-01T08:00:00Z', [Fact('host.process.recordid', number)], team == 'red'  # gives a query
        return link

    async def ask(processes):
        for side, team in enumerate(('red', 'blue')):
            operation = Operation(id=team, name=team, access=BaseWorld.Access[team.upper()])
            numbers = [number for number, steps in enumerate(processes) for _ in range(steps[side])]  # 0 is what a step without a process has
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
@pytest.mark.parametrize('page', PAGES)
@pytest.mark.parametrize('mixes', [[ONE_OF_EACH, []], [*([process] for process in ONE_OF_EACH), []]], ids=['one board', 'a board for each process'])
async def test_every_list_is_drawn_from_its_first_entry_on(client, services, board, mixes, page, tmp_path):
    """One entry is seen in the same places as many, and nothing of a list stays when it is empty at the next look. The server has one of
    everything, and still each tag of the page has to be seen once. So a list that is never drawn, or that a click fills only from two entries
    on, is found too."""
    ram = services['data_svc'].ram
    ram['operations'], ram['agents'] = [], ram['agents'][:1]
    ram['abilities'] = [ability for ability in ram['abilities'] if ability.access == BaseWorld.Access.RED][:1]
    pieces, tags = [await board(processes) for processes in mixes], list(read_tags(read_page(page)))
    operations = await (await client.get('/plugin/gameboard/ops')).json()
    assert {len(entries) for entries in (*operations.values(), *operations['tactics'].values())} == {1}, 'the server has more than one of something'
    boards = [{'/plugin/gameboard/ops': operations, '/plugin/gameboard/pieces': dict(answer, access=team)} for answer in pieces for team in ('red', 'blue')]
    if page.startswith('templates'):  # the server fills in this page
        page = tmp_path / 'page.html'
        page.write_text(await (await client.get('/plugin/gameboard/gui')).text(), encoding='utf-8')

    result = on_page(LISTS % json.dumps(dict(boards=boards, tags=[attributes for _, attributes, _ in tags],
                                             tactic=next(iter(operations['tactics'])), MANY=9)), page)

    assert sum('loop' in attributes for _, attributes, _ in tags) >= MIN_LOOPS
    assert {name: [tags[place] for place in places] if isinstance(places, list) else places for name, places in result['wrong'].items()} == {}
    assert [tag for place, tag in enumerate(tags) if place not in result['seen']] == [], 'nobody ever sees these'
