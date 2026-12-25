"""The detections of a red operation, and the operation that holds them.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import copy
import os

import pytest

from app.objects.c_adversary import Adversary, DEFAULT_OBJECTIVE_ID
from app.objects.c_objective import Objective
from app.objects.c_planner import Planner
from app.service.data_svc import DataService
from app.utility.base_service import BaseService
from app.utility.base_world import BaseWorld
from plugins.gameboard.app.gameboard_svc import GameboardService

PLUGIN_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))


@pytest.fixture
async def services(monkeypatch):
    monkeypatch.setattr(BaseWorld, '_app_configuration', copy.deepcopy(BaseWorld._app_configuration))
    monkeypatch.setattr(BaseService, '_services', dict(BaseService._services))
    BaseWorld.apply_config('gameboard', BaseWorld.strip_yml(os.path.join(PLUGIN_DIR, 'conf', 'gameboard.yml'))[0])
    data_svc = DataService()
    await data_svc.store(Planner(name='atomic', planner_id='atomic', module='app.planners.atomic', params={}))
    adversary_id = BaseWorld.get_config(prop='adversary', name='gameboard')
    await data_svc.load_yaml_file(Adversary, os.path.join(PLUGIN_DIR, 'data', 'adversaries', '%s.yml' % adversary_id),
                                  BaseWorld.Access.BLUE)
    await data_svc._verify_default_objective_exists()
    return BaseService.get_services()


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


async def test_detection_can_be_looked_for_when_the_other_plugins_are_off(services, monkeypatch):
    """Tries each kind of detection that the plugin has an ability for, with no settings but its own."""
    settings = BaseWorld.get_config(name='gameboard')
    monkeypatch.setattr(BaseWorld, '_app_configuration', dict(gameboard=settings))
    kinds = [name.removesuffix('_ability') for name in settings if name.endswith('_ability')]

    assert len(kinds) >= 2
    assert [await GameboardService(services).does_verify_info_match_any_run_link('host', 'T1033', kind, '1') for kind in kinds] == [False] * len(kinds)
