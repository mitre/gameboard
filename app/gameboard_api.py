import logging
import uuid
from base64 import b64encode
from collections import defaultdict
from copy import deepcopy

from aiohttp import web

from app.objects.c_ability import Ability
from app.objects.c_source import Source
from app.objects.secondclass.c_executor import Executor
from app.objects.secondclass.c_fact import Fact
from app.utility.base_service import BaseService
from app.service.auth_svc import for_all_public_methods, check_authorization


@for_all_public_methods(check_authorization)
class GameboardApi(BaseService):
    """The routes of the Gameboard page: the steps of a red and a blue operation side by side, with points for both teams. The decorator checks the login."""

    RED_TEAM = 'red'
    BLUE_TEAM = 'blue'
    PID_FACT = 'host.process.id'
    AUTOCOLLECT_NAME = 'Auto-Collect'
    RED_POINT_MAPPING = {'collection': 2,
                         'credential-access': 3,
                         'defense-evasion': 4,
                         'exfiltration': 3,
                         'impact': 3,
                         'lateral-movement': 5,
                         'persistence': 6,
                         'privilege-escalation': 3}
    BLUE_POINT_MAPPING = {'detection': 2,
                          'hunt': 3,
                          'response': 3}

    def __init__(self, services):
        self.auth_svc = services.get('auth_svc')
        self.data_svc = services.get('data_svc')
        self.app_svc = services.get('app_svc')
        self.rest_svc = services.get('rest_svc')
        self.gameboard_svc = services.get('gameboard_svc')

    async def get_ops(self, request):
        """Answer with what the page offers to choose from: the operations of both teams, the hosts of the red agents, and the techniques by tactic.

        :param request: the request, nothing in it is used
        :return: JSON with red_ops, blue_ops, hosts and tactics
        """
        red_ops = [red.display for red in await self.data_svc.locate('operations', dict(access=self.Access.RED))]
        blue_ops = [blue.display for blue in await self.data_svc.locate('operations', dict(access=self.Access.BLUE))]
        agents = await self.data_svc.locate('agents', match=dict(access=BaseService.Access.RED))
        hosts = set(agt.host for agt in agents)
        hosts = list(hosts)
        abilities = await self.data_svc.locate('abilities', match=dict(access=BaseService.Access.RED))
        tactics = await self._construct_tactics(abilities)
        return web.json_response(dict(red_ops=red_ops, blue_ops=blue_ops, hosts=hosts, tactics=tactics))

    async def get_pieces(self, request):
        """Answer with the steps of two operations, matched by the process that they belong to, and the points.

        :param request: its JSON has the IDs of the operations as red and blue; each can be missing
        :return: JSON with the team of the caller as access, the state of both operations, the exchanges and the points of red and blue
        """
        data = await request.json()
        red_op = await self.data_svc.locate('operations', dict(id=data.get(self.RED_TEAM)))
        blue_op = await self.data_svc.locate('operations', dict(id=data.get(self.BLUE_TEAM)))
        access = await self.auth_svc.get_permissions(request)
        exchanges = await self._get_exchanges(red_op, blue_op)
        self._add_points_to_exchanges(red_op, blue_op, exchanges)
        response = dict(access=self.BLUE_TEAM if self.Access.BLUE in access else self.RED_TEAM,
                        red_op_state=red_op[0].state if red_op else None,
                        blue_op_state=blue_op[0].state if blue_op else None,
                        exchanges=list(exchanges.items()),
                        points=self._total_points(exchanges))
        return web.json_response(response)

    async def update_pin(self, request):
        """Set the process that a step of the blue team belongs to.

        :param request: its JSON has link_id and updated_pin, a process ID; with is_child_pid the host too, and the parent of that process is used
        :return: JSON with a message, and with the steps to choose from if several parents match; status 404 without such a step, 400 without a number
        """
        data = await request.json()
        link = await self.app_svc.find_link(str(data.get('link_id')))
        if not link:
            return web.json_response(dict(error='There is no step with this link_id.'), status=404)
        host, is_child_pid = data.get('host'), data.get('is_child_pid')
        if is_child_pid and not host:
            return web.json_response(dict(message='Host not selected', multiple_links=False))
        try:
            pid = int(data['updated_pin'])
        except (KeyError, TypeError, ValueError, OverflowError):  # the last one for infinity
            return web.json_response(dict(error='It needs a number as updated_pin.'), status=400)

        if is_child_pid:
            matches = await self._match_child_process(pid, host)
            if len(matches) == 1:
                link.pin = matches[0]
                return web.json_response(dict(message='Pinned to parent PID: {}'.format(link.pin),
                                              multiple_links=False))
            elif len(matches) > 1:
                links = await self._pids_to_links(matches, host)
                return web.json_response(dict(message='Select the correct ability below', multiple_links=True,
                                              links=links))
            else:
                return web.json_response(dict(message='Child PID not matched to any parent PIDs', multiple_links=False))

        else:
            link.pin = pid
            return web.json_response(dict(message='Pinned to PID: {}'.format(data['updated_pin']),
                                          multiple_links=False))

    async def verify_detection(self, request):
        """Check a detection that a user reports, and add it to a blue operation if a red step matches it.

        :param request: its JSON has host, technique, verify (pid or guid), info (the value to check) and, if there is one, blueOpId
        :return: JSON with the ID of the step as verified, both operations and a message; status 404 if there is no operation with this blueOpId
        """
        data = await request.json()
        host = data.get('host')
        technique_id = data.get('technique')
        verify_type = data.get('verify')
        verify_info = data.get('info')
        blue_op_id = data.get('blueOpId')
        if blue_op_id and not await self.data_svc.locate('operations', match=dict(id=blue_op_id)):
            return web.json_response(dict(error='There is no operation with this blueOpId.'), status=404)
        red_op = None
        blue_op = None
        msg = None
        verified = await self.gameboard_svc.does_verify_info_match_any_run_link(host, technique_id, verify_type,
                                                                                verify_info)
        if verified:
            red_op, blue_op, msg = await self.gameboard_svc.add_detection(verify_type, verified, blue_op_id)
        return web.json_response(dict(verified=verified, red_operation=red_op, blue_operation=blue_op, message=msg))

    async def analytic(self, request):
        """Start a blue operation with a query of the user for Elasticsearch.

        :param request: its JSON has the name and the query, both as text
        :return: JSON text success, or an error with status 400 if one of them is missing, and 500 if the operation cannot be created
        """
        data = await request.json()
        if not all(data.get(field) and isinstance(data[field], str) for field in ('name', 'query')):
            return web.json_response(dict(error='It needs a name and a query, both as text.'), status=400)
        try:
            await self._start_custom_analytic_operation(data['name'], data['query'])
        except Exception:
            logging.getLogger('gameboard_api').exception('The analytic was not created')
            return web.json_response(dict(error='The log of the server says why.'), status=500)
        return web.json_response('success')

    async def _get_exchanges(self, red_ops, blue_ops):
        """Match the finished steps of both teams by the ID of their process.

        :param red_ops: list with the red operation, or empty
        :param blue_ops: list with the blue operation, or empty; the pins of its steps are set first
        :return: dictionary of process ID and the steps, as lists under red and blue
        """
        exchanges = dict()
        await self._set_pins(blue_ops)
        exchanges = self._add_links_to_exchanges(exchanges, self._get_sorted_links(blue_ops), team=self.BLUE_TEAM)
        exchanges = self._add_links_to_exchanges(exchanges, self._get_sorted_links(red_ops), team=self.RED_TEAM)
        return exchanges

    async def _set_pins(self, blue_ops):
        """Set the pin of each step of the blue operation to the process that its first used fact belongs to. An operation of Auto-Collect stays as it is.

        :param blue_ops: list with the blue operation, or empty
        """
        if blue_ops and self.AUTOCOLLECT_NAME not in blue_ops[0].name:
            sources = defaultdict(list)
            for relationship in await blue_ops[0].all_relationships():
                if relationship.target:
                    sources[relationship.target.unique].append(relationship.source)
            for lnk in blue_ops[0].chain:
                if lnk.used:
                    lnk.pin = self._find_original_pid(sources, lnk.used[0])

    def _add_links_to_exchanges(self, exchanges, links, team):
        for link in links:
            key = link.pid if team == self.RED_TEAM else link.pin
            if key in exchanges.keys():
                exchanges[key][team].append(link.display)
            else:
                if team == self.RED_TEAM:
                    exchanges[key] = dict(red=[link.display], blue=[])
                else:
                    exchanges[key] = dict(red=[], blue=[link.display])
        return exchanges

    def _find_original_pid(self, sources, fact):
        """The id of the process that a fact belongs to, also by way of other facts, or 0. Looks at each fact once.

        A process id that is no number stands for no process, so the search goes on with the other facts.
        """
        seen, to_check = set(), [fact]
        while to_check:
            fact = to_check.pop()
            if fact.trait == self.PID_FACT:
                try:
                    return int(fact.value)
                except (TypeError, ValueError, OverflowError):  # the last one for infinity
                    continue
            if fact.unique not in seen:
                seen.add(fact.unique)
                to_check += reversed(sources.get(fact.unique, []))
        return 0

    @staticmethod
    def _get_sorted_links(ops):
        return sorted([lnk for op in ops for lnk in op.chain if lnk.finish and lnk.cleanup == 0], key=lambda i: i.finish)

    def _add_points_to_exchanges(self, red_op, blue_op, exchanges):
        for exchange in exchanges.values():
            if red_op:
                self._calc_red_points(blue_op, exchange)
            if blue_op:
                self._calc_blue_points(red_op, exchange)

    def _calc_red_points(self, blue_op, exchange):
        blue_detected = blue_op and len(exchange[self.BLUE_TEAM]) != 0

        for red_link in exchange[self.RED_TEAM]:
            if blue_detected:
                red_link['points'] = dict(value=0, reason='{} team detected this activity'.format(self.BLUE_TEAM))
            else:
                red_link['points'] = self._add_points(red_link, self.RED_POINT_MAPPING)

    def _calc_blue_points(self, red_op, exchange):
        for blue_link in exchange[self.BLUE_TEAM]:
            if red_op and len(exchange[self.RED_TEAM]) == 0:
                blue_link['points'] = dict(value=-1, reason='activity not performed by {} team'.format(self.RED_TEAM))
            else:
                blue_link['points'] = self._add_points(blue_link, self.BLUE_POINT_MAPPING)

        if len(exchange[self.BLUE_TEAM]) == 0 and len(exchange[self.RED_TEAM]) > 0:
            for red_link in exchange[self.RED_TEAM]:
                points_link = dict(points=self._adjust_blue_points(red_link))
                exchange[self.BLUE_TEAM].append(points_link)

    def _total_points(self, exchanges):
        red_points = 0
        blue_points = 0
        for exchange in exchanges.values():
            for link in exchange.get(self.RED_TEAM, []):
                red_points += link.get('points', {}).get('value', 0)
            for link in exchange.get(self.BLUE_TEAM, []):
                blue_points += link.get('points', {}).get('value', 0)
        return [red_points, blue_points]

    @staticmethod
    def _add_points(link, mapping):
        if link['status'] != 0:
            return dict(value=0, reason='link not in an okay state')
        tactic = link['ability']['tactic']
        return dict(value=mapping.get(tactic, 1), reason='performed {}'.format(tactic))

    def _adjust_blue_points(self, red_link):
        if red_link['visibility']['score'] >= 50:
            return dict(value=-2, reason='high visibility {} team activity not detected'.format(self.RED_TEAM))
        return dict(value=-1, reason='low visibility {} team activity not detected'.format(self.RED_TEAM))

    @staticmethod
    async def _construct_tactics(abilities):
        """Sort the techniques of the abilities by tactic: {tactic: [(id, name)]}. Those of abilities without a tactic stand under None."""
        tactics = dict()
        for ab in abilities:
            technique = (ab.technique_id, ab.technique_name)
            tactics.setdefault(ab.tactic, set()).add(technique)
        for tactic in tactics:
            tactics[tactic] = list(tactics[tactic])
        return tactics

    async def _start_custom_analytic_operation(self, name, query):
        adversary = await self._create_analytic_adversary(name, query)
        operation = await self._create_analytic_operation(operation_name=name, adversary=adversary)
        return operation

    @staticmethod
    async def _create_analytic_source():
        source_id = str(uuid.uuid4())
        source_name = 'analytic-{}'.format(source_id)
        facts = [Fact(trait='test', value='test')]
        return Source(id=source_id, name=source_name, facts=facts)

    async def _create_analytic_adversary(self, name, query):
        adversary_id = str(uuid.uuid4())
        adversary_data = dict(id=adversary_id,
                              name=name + ' adversary',
                              description='custom analytic profile',
                              objective=[])
        abilities = await self._create_analytic_ability(name, query)
        adversary_data['atomic_ordering'] = abilities
        await self.rest_svc.persist_adversary(dict(access=[self.rest_svc.Access.BLUE]), adversary_data)
        return adversary_id

    async def _create_analytic_ability(self, name, query):
        reference_ability = (await self.data_svc.locate('abilities', match=dict(ability_id='bf565e6a-0037-4aa4-852f-1afa222c76db')))[0]  #TODO: replace
        ability_id = str(uuid.uuid4())
        executors = []
        for pl in ['windows', 'darwin', 'linux']:
            reference_executor = reference_ability.find_executor('elasticsearch', pl)
            if not reference_executor:
                continue
            parsers = deepcopy(reference_executor.parsers)
            executors.append(Executor(platform=pl, name='elasticsearch', command=query, parsers=parsers, timeout=60))

        ability = Ability(ability_id=ability_id,
                          name=name,
                          description='custom analytic',
                          tactic='analytic',
                          technique_name='analytic',
                          technique_id='x',
                          buckets=['analytic'],
                          access=self.Access.BLUE,
                          executors=executors)
        await self.data_svc.store(ability)
        return [dict(ability_id=ability.ability_id)]

    async def _create_analytic_operation(self, operation_name, adversary):
        access = dict(access=[self.Access.BLUE])
        data = dict(name=operation_name, group='blue', adversary_id=adversary,
                    planner='batch', auto_close=True)
        await self.rest_svc.create_operation(access=access, data=data)
        return data

    async def _match_child_process(self, target_pid, host):
        processtree = await self.data_svc.locate('processtrees', match=dict(host=host))
        if processtree:
            parent_pids = await processtree[0].find_original_processes_by_pid(target_pid)
            if parent_pids and len(parent_pids) > 1:
                return await self._handle_multiple_parent_pids_for_child_pid(parent_pids)
            return parent_pids
        return []

    async def _handle_multiple_parent_pids_for_child_pid(self, parent_pids):
        matches = []
        ops = [op for op in (await self.data_svc.locate('operations')) if op.access is not self.Access.BLUE]
        for link in [lnk for op in ops for lnk in op.chain]:
            if link.pid in parent_pids:
                matches.append(link.pid)
        return matches

    @staticmethod
    def _get_fact_value(link, trait):
        for fact in (link.facts + link.used):
            if fact.trait == trait:
                return fact.value
        return None

    async def _pids_to_links(self, pids, host):
        target_links = []
        red_ops = await self.data_svc.locate('operations', match=dict(access=self.Access.RED))
        all_links = [link for op in red_ops for link in op.chain]
        for pid in pids:
            for link in all_links:
                if link.pid == pid and link.host == host:
                    target_links.append(link.display)
        return target_links
