"""The board shows an exercise, whatever facts the steps of the blue team used.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import itertools
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.objects.c_ability import Ability
from app.objects.c_operation import Operation
from app.objects.c_source import Source
from app.objects.secondclass.c_executor import Executor
from app.objects.secondclass.c_fact import Fact
from app.objects.secondclass.c_link import Link
from app.objects.secondclass.c_relationship import Relationship
from app.service.data_svc import DataService
from app.service.knowledge_svc import KnowledgeService
from app.utility.base_service import BaseService
from app.utility.base_world import BaseWorld
from plugins.gameboard.app.gameboard_api import GameboardApi

PID = 4711
PROCESS = (GameboardApi.PID_FACT, str(PID))
OTHER_PROCESS = (GameboardApi.PID_FACT, '1')
NOT_NUMBERS = ['', 'unknown', None, float('inf')]
GUID = ('host.process.guid', 'one')
OTHER_GUID = ('host.process.guid', 'two')
USER = ('host.user.name', 'somebody')


def _step(link_id, used=(), pin=0):
    link = Link(id=link_id, command='', paw='one', ability=Ability(ability_id=link_id, tactic='detection'), executor=Executor(name='sh', platform='linux'),
                status=0, used=[Fact(*fact) for fact in used], pin=pin)
    link.pid, link.finish = PID, '2026-01-01T08:00:00Z'
    return link


@pytest.fixture
async def board(monkeypatch):
    """Asks the plugin for the board, with the objects and services of Caldera. The red step has the process number PID."""
    monkeypatch.setattr(BaseService, '_services', dict(event_svc=AsyncMock()))
    data_svc = DataService()
    red = Operation(id='red', name='red', access=BaseWorld.Access.RED)
    red.chain.append(_step('red step'))
    blue = Operation(id='blue', name='blue', access=BaseWorld.Access.BLUE, source=Source(id='source', name='source', facts=[]))
    for operation in (red, blue):
        await data_svc.store(operation)
    auth_svc = AsyncMock(get_permissions=AsyncMock(return_value=[BaseWorld.Access.BLUE]))
    api = GameboardApi(dict(data_svc=data_svc, auth_svc=auth_svc))

    async def ask(steps, relationships=(), origin=blue.id, name='blue', pin=0):
        """The number that each blue step stands beside. A step is given as the facts that it used, and has the number `pin` before."""
        knowledge_svc = KnowledgeService()
        for source, target in relationships:
            relationship = Relationship(source=Fact(*source), edge='has', origin=origin)
            relationship.target = target and Fact(*target)
            await knowledge_svc.add_relationship(relationship)
        blue.name = name
        blue.chain[:] = [_step(f'blue step {place}', used, pin) for place, used in enumerate(steps)]
        answer = json.loads((await api.get_pieces(SimpleNamespace(json=AsyncMock(return_value=dict(red=red.id, blue=blue.id))))).text)
        numbers = {link['id']: number for number, sides in answer['exchanges'] for link in (*sides['red'], *sides['blue']) if 'id' in link}
        assert numbers['red step'] == PID, 'the red step and the blue steps of its process stand in one row'
        return [numbers[link.id] for link in blue.chain]

    return ask


@pytest.mark.parametrize('used, relationships, number', [
    ([], [], 0),
    ([PROCESS], [], PID),
    ([USER], [], 0),
    ([GUID], [(PROCESS, GUID)], PID),
    ([USER], [(PROCESS, GUID), (GUID, USER)], PID),
    ([USER], [(GUID, USER)], 0),
    ([GUID], [(USER, None), (PROCESS, GUID)], PID),
    ([GUID], [(GUID, GUID), (PROCESS, GUID)], PID),
    ([GUID], [(GUID, GUID)], 0),
    ([GUID], [(USER, GUID), (GUID, USER)], 0),
    ([GUID], [(PROCESS, GUID), (OTHER_PROCESS, GUID)], PID),
    ([USER], [(GUID, USER), (OTHER_PROCESS, USER), (PROCESS, GUID)], PID),
    ([OTHER_GUID], [(OTHER_PROCESS, GUID), (PROCESS, OTHER_GUID)], PID),
    ([PROCESS, OTHER_PROCESS], [], PID),
])
@pytest.mark.parametrize('origin', ['blue', 'source'])
async def test_step_stands_beside_the_process_that_its_fact_belongs_to(board, used, relationships, number, origin):
    assert await board([used], relationships, origin) == [number]


async def test_each_step_stands_beside_its_own_process(board):
    assert await board([[PROCESS], [], [GUID], [OTHER_GUID]], [(PROCESS, OTHER_GUID), (OTHER_PROCESS, GUID)]) == [PID, 0, 1, PID]


async def test_step_that_used_no_fact_stays_where_it_is(board):
    assert await board([[], [PROCESS]], pin=1) == [1, PID]


async def test_steps_of_the_automatic_collection_stay_where_they_are(board):
    assert await board([[PROCESS]], name=f'{GameboardApi.AUTOCOLLECT_NAME} one') == [0]


@pytest.mark.parametrize('value', NOT_NUMBERS)
@pytest.mark.parametrize('used, relationships, number', [
    ('nobody', [], 0),
    (GUID, [('nobody', GUID)], 0),
    (GUID, [('nobody', GUID), (PROCESS, GUID)], PID),
    (GUID, [(PROCESS, GUID), ('nobody', GUID)], PID),
    (GUID, [(PROCESS, 'nobody'), ('nobody', GUID)], 0),
])
async def test_a_process_id_that_is_no_number_stands_for_no_process(board, value, used, relationships, number):
    def fact(name):
        return (GameboardApi.PID_FACT, value) if name == 'nobody' else name

    assert await board([[fact(used)]], [(fact(source), fact(target)) for source, target in relationships]) == [number]


@pytest.mark.parametrize('facts, most', [
    ((PROCESS, GUID, USER), 9),
    (((GameboardApi.PID_FACT, NOT_NUMBERS[0]), PROCESS, GUID, USER), 3),
])
async def test_board_answers_however_the_facts_are_related(board, facts, most):
    """Tries every way to relate some facts by at most so many relationships, also to themselves and in a circle."""
    pairs = list(itertools.product(facts, repeat=2))
    ways = [way for size in range(most + 1) for way in itertools.combinations(pairs, size)]
    wrong = []
    for way in ways:
        belong = {PROCESS}
        for _ in facts:
            belong |= {target for source, target in way if source in belong and target[1] not in NOT_NUMBERS}
        try:
            [number] = await board([[USER]], way)
        except (RecursionError, TypeError, ValueError) as e:
            number = type(e).__name__
        if number != (PID if USER in belong else 0):
            wrong.append((number, way))

    assert len(ways) >= 2 ** 9
    assert wrong[:3] == []
