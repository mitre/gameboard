"""The detections of a red operation, and the operation that holds them.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import pytest

from app.objects.c_adversary import Adversary, DEFAULT_OBJECTIVE_ID
from app.objects.c_objective import Objective
from app.utility.base_world import BaseWorld
from plugins.gameboard.app.gameboard_svc import GameboardService
from plugins.gameboard.hook import API


async def _create_operation(services):
    return (await GameboardService(services)._create_detection_operation('red', 'red-id', BaseWorld.Access.RED))[0]


@pytest.mark.parametrize('objective_id, name', [(DEFAULT_OBJECTIVE_ID, 'default'), (DEFAULT_OBJECTIVE_ID, 'renamed'), ('own', 'default')])
async def test_operation_has_the_default_objective(services, objective_id, name):
    services['data_svc'].ram['objectives'] = [Objective(id='other', name='other'), Objective(id=objective_id, name=name)]
    operation = await _create_operation(services)
    assert (operation.objective.id, operation.objective.name) == (objective_id, name)


async def test_operation_is_made_whatever_a_user_names_the_objects(services):
    """The objects are all that the plugin finds in the data service. Only a planner is known by its name."""
    renamed = [obj for kind, objects in services['data_svc'].ram.items() if kind != 'planners' for obj in objects]
    assert {type(obj) for obj in renamed} >= {Adversary, Objective}
    for obj in renamed:
        obj.name = 'renamed'
    operation = await _create_operation(services)
    assert (operation.objective.name, operation.adversary.name) == ('renamed', 'renamed')


@pytest.fixture
def other_plugins_off(exercise, monkeypatch):
    settings = BaseWorld._app_configuration
    monkeypatch.setattr(BaseWorld, '_app_configuration', {name: settings[name] for name in ('main', 'agents', 'gameboard') if name in settings})


def _kinds():
    """Each kind of detection that the plugin has an ability for."""
    kinds = [name.removesuffix('_ability') for name in BaseWorld.get_config(name='gameboard') if name.endswith('_ability')]
    assert len(kinds) >= 2
    return kinds


async def _look_for(client, host, technique, kind, text):
    answer = await client.post(f'{API}/detection', json=dict(host=host, technique=technique, verify=kind, info=text, blueOpId='blue-id'))
    assert answer.status == 200
    return (await answer.json())['verified']


@pytest.mark.parametrize('text', ['1', '', ' ', 'abc', None, float('inf')])
@pytest.mark.parametrize('others', ['exercise', 'other_plugins_off'])
async def test_text_that_belongs_to_no_process_finds_no_step(client, exercise, request, others, text):
    """Whatever somebody types, for each kind of detection, and also when no other plugin is on."""
    request.getfixturevalue(others)
    (host, technique), *_ = exercise.steps

    assert [await _look_for(client, host, technique, kind, text) for kind in _kinds()] == [False] * len(_kinds())


async def test_detection_finds_the_step_on_this_host_with_this_technique(client, exercise):
    hosts, techniques = ({*known, 'other'} for known in zip(*exercise.steps))
    for kind in _kinds():
        text = str(getattr(exercise, kind))
        found = {(host, technique): await _look_for(client, host, technique, kind, text) for host in hosts for technique in techniques}
        assert found == {place: exercise.steps.get(place, False) for place in found}


async def test_detection_can_be_added_when_the_other_plugins_are_off(services, exercise, other_plugins_off):
    """Each kind of detection once. The operation for them is made with the first one."""
    service = GameboardService(services)
    ((host, technique), step), *_ = exercise.steps.items()
    assert await service.does_verify_info_match_any_run_link(host, technique, 'pid', exercise.pid) == step
    added = [await service.add_detection(kind, step, None) for kind in _kinds() for _ in range(2)]

    operation = services['data_svc'].ram['operations'][-1]
    assert [blue and blue['id'] for _, blue, _ in added] == [operation.id, None] * len(_kinds())
    assert [link.ability.ability_id for link in operation.chain] == [BaseWorld.get_config(prop=f'{kind}_ability', name='gameboard') for kind in _kinds()]
