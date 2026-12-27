"""How often the page asks the server: once for a click, and no longer after somebody has left it.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import json

import pytest

from .pages import needs_node, on_page, read_page, read_tags


@needs_node
@pytest.mark.parametrize('refuses', [False, True])
def test_two_quick_presses_send_one_request(refuses):
    """Finds the buttons that ask the server. After the answer the next press asks again. While the page waits for it, the button is off."""
    buttons = {attributes['@click']: attributes for tag, attributes, _ in read_tags(read_page()) if tag == 'button' and '@click' in attributes}
    asked = on_page("""
      const { clicks, refuses } = %s, asked = {}, operation = { id: 'x' };
      for (const click of clicks) {
        const count = () => { asked[click] = (asked[click] ?? 0) + 1; };
        const page = make(async () => { count(); await wait(); if (refuses) throw new Error('refused'); return { data: {} }; },
          { redOperation: operation, blueOperation: operation, modal: { content: operation, title: 'Facts' } });
        for (const atOnce of [2, 1]) await Promise.all(Array.from({ length: atOnce }, () => act(page, click, {})));
      }
      return asked;
    """ % json.dumps(dict(clicks=list(buttons), refuses=refuses)))

    assert len(asked) >= 2
    assert {click: number for click, number in asked.items() if number != 2} == {}
    assert [click for click in asked if buttons[click].get(':disabled') != 'isSending'] == []


@needs_node
def test_page_asks_no_more_after_it_was_left():
    """Also when somebody leaves it before the first answer has come."""
    assert on_page("""
      const running = new Map(), numbers = [];
      globalThis.setInterval = (run) => { running.set(running.size + 1, run); return running.size; };
      globalThis.clearInterval = (number) => running.delete(number);
      const open = make(async () => ({ data: {} })), left = make(async () => ({ data: {} }));
      await open.initGameboard();
      numbers.push(running.size);
      open.$leave();
      numbers.push(running.size);
      const opening = left.initGameboard();
      left.$leave();
      await opening;
      return [...numbers, running.size];
    """) == [1, 0, 0]


@needs_node
@pytest.mark.parametrize('second', [dict(red='second', blue='first'), dict(red='first', blue='second')], ids=['another red one', 'another blue one'])
def test_the_board_of_the_last_choice_stays(second):
    """The answer about the operations that somebody has chosen before comes last, or while the one about the present choice is still on its way."""
    late, early = on_page("""
      const results = [];
      for (const order of [[1, 0], [0, 1]]) {
        const answers = [], page = make((_, { red, blue }) => new Promise((give) => answers.push(() => give({ data: {
          red_op_state: red, blue_op_state: blue, points: [0, 0], access: 'red', exchanges: [] } }))));
        for (const chosen of [{ red: 'first', blue: 'first' }, %s]) {
          page.redOperation.id = chosen.red;
          page.blueOperation.id = chosen.blue;
          page.getGameboardData();
        }
        const states = [];
        for (const number of order) {
          answers[number]();
          await wait();
          states.push({ red: page.redOperation.state, blue: page.blueOperation.state, shown: { ...page.shownOperations } });
        }
        results.push(states);
      }
      return results;
    """ % json.dumps(second))
    nothing, last = dict(red='', blue='', shown=dict(red='', blue='')), dict(second, shown=second)
    assert (late, early) == ([last, last], [nothing, last])


@needs_node
def test_the_latest_board_stays():
    """The page asks again while an answer is on its way. An older one about the same two operations comes last, or comes first."""
    assert on_page("""
      const answers = [], states = [], page = make(() => new Promise((give) => answers.push((state) => give({ data: {
        red_op_state: state, blue_op_state: state, points: [0, 0], access: 'red', exchanges: [] } }))), { redOperation: { id: 'red' }, blueOperation: { id: 'blue' } });
      for (let asked = 0; asked < 4; asked += 1) page.getGameboardData();
      for (const number of [0, 2, 1, 3]) { answers[number](`answer ${number}`); await wait(); states.push(page.redOperation.state); }
      return states;
    """) == ['answer 0', 'answer 2', 'answer 2', 'answer 3']
