from app.utility.base_world import BaseWorld
from plugins.gameboard.app.gameboard_api import GameboardApi
from plugins.gameboard.app.gameboard_svc import GameboardService

name = 'GameBoard'
description = 'Monitor a red-and-blue team operation'
address = None
# The place that Caldera has for the routes of this plugin
API = '/api/v2/plugins/gameboard'
# What Caldera can do with this plugin while the server runs
live = ('on', 'off', 'reload')


async def enable(services):
    """Read the settings of the plugin, start its service and add its routes. services holds the services of Caldera by name."""
    BaseWorld.apply_config('gameboard', BaseWorld.strip_yml('plugins/gameboard/conf/gameboard.yml')[0])
    gameboard_svc = GameboardService(services)
    gameboard_api = GameboardApi(services)
    app = services.get('app_svc').application
    app.router.add_route('GET', f'{API}/ops', gameboard_api.get_ops)
    app.router.add_route('POST', f'{API}/pieces', gameboard_api.get_pieces)
    app.router.add_route('POST', f'{API}/pin', gameboard_api.update_pin)
    app.router.add_route('POST', f'{API}/analytic', gameboard_api.analytic)
    app.router.add_route('POST', f'{API}/detection', gameboard_api.verify_detection)


async def expansion(services):
    """Finish what needs the loaded data: hide the abilities and the adversary that only the plugin uses, and give every saved detection a text as its ID.

    :param services: services of Caldera by name
    """
    data_svc = services.get('data_svc')
    await _apply_hidden_access_to_loaded_files(data_svc)
    await services.get('gameboard_svc').give_detections_a_text_as_id()


async def _apply_hidden_access_to_loaded_files(data_svc):
    objects_to_hide = dict(abilities=[
                                      '4a9b51ba-1a0d-4128-a040-5535fd147dc3',
                                      '0df4d46e-e202-4b29-9a19-c2540982002d',
                                     ],
                           adversaries=['7d1794bb-d7ce-4fe8-bae0-6959fa0a0a48'])
    for obj_type in ['abilities', 'adversaries']:
        for obj_id in objects_to_hide[obj_type]:
            if obj_type == 'abilities':
                match = dict(ability_id=obj_id)
            else:
                match = dict(adversary_id=obj_id)
            objects = await data_svc.locate(obj_type, match=match)
            for obj in objects:
                obj.access = BaseWorld.Access.HIDDEN
