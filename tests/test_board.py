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
GUID = ('host.process.guid', 'one')
USER = ('host.user.name', 'somebody')


def _step(link_id, used=()):
    link = Link(id=link_id, command='', paw='one', ability=Ability(ability_id=link_id, tactic='detection'), executor=Executor(name='sh', platform='linux'),
                status=0, used=[Fact(*fact) for fact in used])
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

    async def ask(used, relationships=(), origin=blue.id):
        knowledge_svc = KnowledgeService()
        for source, target in relationships:
            relationship = Relationship(source=Fact(*source), edge='has', origin=origin)
            relationship.target = target and Fact(*target)
            await knowledge_svc.add_relationship(relationship)
        blue.chain[:] = [_step('blue step', used)]
        answer = json.loads((await api.get_pieces(SimpleNamespace(json=AsyncMock(return_value=dict(red=red.id, blue=blue.id))))).text)
        return next(number for number, sides in answer['exchanges'] if sides['blue'] and 'id' in sides['blue'][0])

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
])
@pytest.mark.parametrize('origin', ['blue', 'source'])
async def test_step_stands_beside_the_process_that_its_fact_belongs_to(board, used, relationships, number, origin):
    assert await board(used, relationships, origin) == number


async def test_board_answers_however_the_facts_are_related(board):
    """Tries every way to relate three facts, also to themselves and in a circle."""
    facts = (PROCESS, GUID, USER)
    pairs = list(itertools.product(facts, repeat=2))
    ways = [way for size in range(len(pairs) + 1) for way in itertools.combinations(pairs, size)]
    wrong = []
    for way in ways:
        belong = {PROCESS}
        for _ in facts:
            belong |= {target for source, target in way if source in belong}
        try:
            number = await board([USER], way)
        except (RecursionError, TypeError) as e:
            number = type(e).__name__
        if number != (PID if USER in belong else 0):
            wrong.append((number, way))

    assert len(ways) == 2 ** 9
    assert wrong[:3] == []
