import copy
import glob
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp_jinja2
import jinja2
import pytest

from aiohttp import web

from app.objects.c_ability import Ability
from app.objects.c_adversary import Adversary
from app.objects.c_agent import Agent
from app.objects.c_operation import Operation
from app.objects.c_planner import Planner
from app.objects.c_source import Source
from app.objects.secondclass.c_executor import Executor
from app.objects.secondclass.c_fact import Fact
from app.objects.secondclass.c_link import Link
from app.objects.secondclass.c_relationship import Relationship
from app.service.data_svc import DataService
from app.service.knowledge_svc import KnowledgeService
from app.utility.base_service import BaseService
from app.utility.base_world import BaseWorld
from plugins.gameboard import hook

from .pages import PLUGIN_DIR

CORE_DIR = os.path.abspath(os.path.join(PLUGIN_DIR, '..', '..'))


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


@pytest.fixture
async def exercise(services):
    """Two red agents have each run every technique, always in the process `pid`. The operation that Response names in its settings has
    collected the GUIDs of that process. One of them has the text of `pid`, so this text is a right entry for each kind of detection."""
    data_svc, pid, guid = services['data_svc'], 4711, 'one'
    BaseWorld.apply_config('agents', BaseWorld.strip_yml(os.path.join(CORE_DIR, 'conf', 'agents.yml'))[0])
    BaseWorld.apply_config('response', dict(op_name='collection'))
    services.update(file_svc=Mock(), event_svc=AsyncMock())
    KnowledgeService()  # enters itself into the services
    for file in glob.glob(os.path.join(PLUGIN_DIR, 'data', 'abilities', '*', '*.yml')):
        await data_svc.load_ability_file(file, BaseWorld.Access.HIDDEN)

    red = Operation(id='red-id', name='red', agents=[], access=BaseWorld.Access.RED)
    blue, collection = (Operation(id=f'{name}-id', name=name, agents=[], source=Source(id=name, name=name, facts=[]), access=BaseWorld.Access.BLUE)
                        for name in ('blue', 'collection'))
    executor = Executor(name='sh', platform='linux')
    abilities = [Ability(ability_id=f'{technique}-ability', name=name, technique_id=technique, technique_name=name, tactic=tactic, access=BaseWorld.Access.RED)
                 for technique, name, tactic in (('T1033', 'Owner', 'discovery'), ('T1082', 'System', 'discovery'), ('T1560', 'Archive', 'collection'))]
    for host in ('first', 'second'):
        red.agents.append(Agent(0, 0, 0, paw=f'paw of {host}', host=host, group='red'))
        for ability in abilities:
            step = Link(id=f'{ability.technique_id} on {host}', command='', paw=red.agents[-1].paw, host=host, ability=ability, executor=executor, status=0)
            step.pid, step.finish = pid, '2026-01-01T08:00:00Z'
            red.chain.append(step)
    collected = Link(id='collected', command='', paw='blue', ability=Ability(ability_id='collected'), executor=executor)
    collected.relationships = [Relationship(source=Fact('host.process.id', str(pid)), edge='has', target=Fact('host.process.guid', text))
                               for text in (guid, str(pid))]
    collection.chain.append(collected)
    for stored in (*abilities, *red.agents, red, blue, collection):
        await data_svc.store(stored)
    return SimpleNamespace(pid=pid, guid=guid, techniques={ability.technique_id: ability.technique_name for ability in abilities},
                           steps={(link.host, link.ability.technique_id): link.id for link in red.chain})


@pytest.fixture
async def client(services, exercise, aiohttp_client, monkeypatch):
    """Asks the routes of the plugin on a web server, as somebody of the blue team."""
    app = web.Application()
    aiohttp_jinja2.setup(app, loader=jinja2.FileSystemLoader(os.path.join(PLUGIN_DIR, 'templates')))
    services.update(app_svc=SimpleNamespace(application=app), rest_svc=AsyncMock(),
                    auth_svc=AsyncMock(get_permissions=AsyncMock(return_value=[BaseWorld.Access.BLUE])))
    monkeypatch.chdir(CORE_DIR)
    await hook.enable(services)
    return await aiohttp_client(app)
