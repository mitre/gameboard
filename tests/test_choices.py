"""What somebody chooses on a page reaches the server as the server knows it.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import json
import os
import re

import pytest

from .pages import WEB_FILES, needs_node, on_page, read_choices, read_page

UNKNOWN = 'unknown'
CHOICE = re.compile(r'</select>|^ *select\W|type="radio"(?!.*type="radio")', re.MULTILINE | re.DOTALL)  # and the last radio button of the page

# Fills in a page in every way that its choices offer, like somebody who opens it anew each time. Gives for each way what the page showed for
# the choices and what it then asked the server. For each choice that the server gets: the requests with it, beside the same with an unknown value.
FILL_IN = """
  const { choices, operations, typed, UNKNOWN } = %s, ways = [], asked = [];
  const run = (code, page, names = {}) => new Function('page', ...Object.keys(names), `with (page) { return ${code}; }`)(page, ...Object.values(names));
  const offered = (page, { options }) => options.flatMap(({ loop, sends, shows }) => {
    const [, item, place = 'place', list] = loop?.match(/^\\(?(\\w+)(?:, (\\w+))?\\)? in (.+)$/) ?? [, 'item', , '[0]'];
    return run(list, page).map((value, at) => [sends, shows].map((code) => run(code, page, { [item]: value, [place]: at })));
  }).filter(([value]) => value !== '');
  const set = (page, { sets }, value) => run(`${sets} = value_`, page, { value_: value });
  const ask = async (page) => {
    asked.length = 0;
    for (const method of methods) { try { await page[method](); } catch { /* a method that needs something else */ } }
    await wait();
    return asked.filter(({ body }) => body);
  };
  const fill = async (chosen) => {
    const page = make(async (path, body) => { asked.push({ path, body: body && JSON.stringify(body) }); return { data: { ...operations, points: [], exchanges: [] } }; }, typed);
    await page.initGameboard();
    for (const [at, [value]] of chosen.entries()) {
      set(page, choices[at], value);
      if (choices[at].calls) await run(choices[at].calls, page)?.call?.(page);
    }
    if (chosen.length < choices.length) {
      for (const option of offered(page, choices[chosen.length])) await fill([...chosen, option]);
      return;
    }
    const way = { shown: Object.fromEntries(chosen.map(([, text], at) => [choices[at].name, text])), asked: await ask(page), sent: {} };
    for (const [at, choice] of choices.entries()) {
      set(page, choice, UNKNOWN);
      const pairs = (await ask(page)).map((other, place) => [way.asked[place], other]).filter(([, { body }]) => body.includes(UNKNOWN));
      if (pairs.length) way.sent[choice.name] = pairs;
      set(page, choice, chosen[at][0]);
    }
    ways.push(way);
  };
  await fill([]);
  return ways;
"""


@pytest.fixture(params=[file for file in WEB_FILES if read_choices(read_page(file))])
async def ways(request, client, exercise, tmp_path):
    """Every way to fill in a page of the plugin, with a text typed that is a right entry for each kind of detection."""
    page = request.param
    if page.startswith('templates'):  # the server fills in this page
        page = tmp_path / os.path.basename(page)
        page.write_text(await (await client.get('/plugin/gameboard/gui')).text(), encoding='utf-8')
    operations = await (await client.get('/plugin/gameboard/ops')).json()
    return on_page(FILL_IN % json.dumps(dict(choices=read_choices(read_page(page)), operations=operations, UNKNOWN=UNKNOWN,
                                             typed=dict(detectionID=str(exercise.pid)))), page)


async def _answer(client, asked, **other):
    body = json.dumps(dict(json.loads(asked['body']), **other))
    answer = await client.post(asked['path'], data=body, headers={'Content-Type': 'application/json'})
    return await answer.text()


@needs_node
async def test_server_knows_each_choice_that_a_page_sends(ways, client):
    """It answers something else than for an unknown value. Here every operation, host and technique that the pages offer belongs to a step."""
    wrong = set()
    for way in ways:
        for name, pairs in way['sent'].items():
            if all([await _answer(client, asked) == await _answer(client, unknown) for asked, unknown in pairs]):
                wrong.add((name, way['shown'][name]))

    assert len({name for way in ways for name in way['sent']}) >= 4
    assert wrong == set()


def test_every_choice_is_found():
    found = {file: len(read_choices(read_page(file))) for file in WEB_FILES}

    assert len(found) >= 2 and min(found.values()) >= 6
    assert found == {file: len(CHOICE.findall(read_page(file))) for file in WEB_FILES}


@needs_node
def test_page_asks_something_else_for_each_way_to_fill_it_in(ways):
    """A choice that is meant to change only what the page shows would need an exception here."""
    asked = [json.dumps(way['asked']) for way in ways]

    assert len(ways) >= 24
    assert [way['shown'] for way, text in zip(ways, asked) if asked.count(text) > 1] == []


@needs_node
async def test_right_entry_is_accepted_and_gives_points(ways, client, exercise):
    """The page shows a technique with its id and its name."""
    async def points():
        return json.loads(await _answer(client, next(asked for asked in ways[0]['asked'] if asked['path'].endswith('/pieces'))))['points']

    red, blue = await points()
    for way in ways:
        entry = next(asked for asked in way['asked'] if asked['path'].endswith('/detection'))
        technique, name = way['shown']['technique-select'].split(': ')
        assert exercise.techniques[technique] == name
        assert json.loads(await _answer(client, entry, info='1'))['verified'] is False
        assert json.loads(await _answer(client, entry))['verified'] == exercise.steps[way['shown']['host-select'], technique]
    red_after, blue_after = await points()

    assert red_after < red and blue_after > blue
