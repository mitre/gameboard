"""The plugin waits for every asynchronous function that it calls, of Caldera and its own.

Without `await` a call gives no result and does nothing. A call is known by its name. Where Caldera has the name both with and without
`async`, the service that it is called on tells which one it is: `self.data_svc.store(ability)` or `ability.store(ram)`. A function that is
kept under another name first is not seen.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import ast
import inspect
import re
from pathlib import Path

import pytest

from app.utility.base_service import BaseService

PLUGIN = Path(__file__).resolve().parents[1]
CORE = Path(inspect.getfile(BaseService)).resolve().parents[1]
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
HANDS_ON = (ast.Starred, ast.List, ast.Tuple, ast.IfExp, ast.GeneratorExp, ast.ListComp)
# These start what they get. Every other function of asyncio is itself waited for, so that an error in what it got is seen.
STARTS = ('create_task', 'ensure_future', 'run_in_background')


def _definitions(files):
    """Each function by its name, as pairs (the name of the file, whether it is asynchronous). An interface only names them."""
    found = {}
    for file in files:
        for node in ast.walk(ast.parse(file.read_text(encoding='utf-8'))):
            if isinstance(node, FUNCTIONS) and file.parent.name != 'interfaces':
                found.setdefault(node.name, set()).add((file.stem, isinstance(node, ast.AsyncFunctionDef)))
    return found


def _files_of_plugin():
    return [file for file in sorted(PLUGIN.rglob('*.py')) if 'tests' not in file.relative_to(PLUGIN).parts]


KNOWN = _definitions([*sorted(CORE.rglob('*.py')), *_files_of_plugin()])


def _is_asynchronous(call):
    name = getattr(call.func, 'attr', getattr(call.func, 'id', None))
    found = KNOWN.get(name, set())
    if len({waits for _, waits in found}) > 1:
        service = re.search(r"(\w+_svc)(?:'[)\]])?\.\w+$", ast.unparse(call.func))
        found = {(file, waits) for file, waits in found if (file == service[1] if service else not file.endswith('_svc'))} or found
    return any(waits for _, waits in found)


def _is_waited_for(node, parents):
    """Whether `await` stands before a call, or before the function of asyncio that it is handed on to."""
    parent = parents.get(node)
    if isinstance(parent, ast.Await):
        return True
    if isinstance(parent, ast.Call) and node is not parent.func:
        name = ast.unparse(parent.func)
        return name.split('.')[-1] in STARTS or name.startswith('asyncio.') and _is_waited_for(parent, parents)
    return isinstance(parent, HANDS_ON) and _is_waited_for(parent, parents)


def _calls(code):
    """The calls of an asynchronous function in some code, as pairs (the call, whether it is waited for)."""
    tree = ast.parse(code)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    return [(node, _is_waited_for(node, parents)) for node in ast.walk(tree) if isinstance(node, ast.Call) and _is_asynchronous(node)]


def test_every_asynchronous_function_is_waited_for():
    calls = [(f'{file.relative_to(PLUGIN)}:{call.lineno} {ast.unparse(call.func)}', waits)
             for file in _files_of_plugin() for call, waits in _calls(file.read_text(encoding='utf-8'))]

    assert len(calls) >= 51  # as many as on 26 Dec 2026, without the older page
    assert [name for name, waits in calls if not waits] == [], 'write await right before the call, or before the asyncio function that gets it'


@pytest.mark.parametrize('line', [
    'operation.all_facts()',
    'facts = operation.all_facts()',
    'len(operation.all_facts())',
    'for fact in operations[0].all_facts(): print(fact)',
    'if operation.is_finished(): print()',
    'return self.data_svc.locate("agents")',
    'self.data_svc.store(agent)',
    'self.get_service("data_svc").store(agent)',
    'services["data_svc"].store(agent)',
    'unknown_svc.store(agent)',
    'self._set_pins([])',
    '[self.data_svc.store(agent) for agent in agents]',
    'await self.show(operation.all_facts())',
    'await self.wait(operation.all_facts())',
    'actions[0](operation.all_facts())',
    'asyncio.wait_for(operation.all_facts(), 5)',
    'asyncio.gather(operation.all_facts(), agent.nothing())',
    'asyncio.gather(*[self.data_svc.store(agent) for agent in agents])',
    'done = asyncio.gather(operation.all_facts())',
    'asyncio.shield(operation.all_facts())',
])
def test_a_call_without_await_is_found(line):
    assert [waits for _, waits in _calls(f'async def something(self):\n    {line}')] == [False]


@pytest.mark.parametrize('line', [
    'await operation.all_facts()',
    'facts = (await operation.all_facts())[0]',
    'for fact in await operation.all_facts(): print(fact)',
    'if not await operation.is_finished(): return',
    'return [fact for fact in await operation.all_facts()]',
    'facts = await operation.all_facts() if operation else []',
    'await (operation.all_facts() if operation else self.nothing())',
    'await asyncio.gather(operation.all_facts(), agent.nothing())',
    'await asyncio.gather(*[self.data_svc.store(agent) for agent in agents])',
    'await asyncio.gather(*(self.data_svc.store(agent) for agent in agents))',
    'task = asyncio.create_task(operation.all_facts())',
    'await asyncio.wait_for(operation.all_facts(), 5)',
    'loop.create_task(operation.all_facts())',
    'task = asyncio.ensure_future(operation.all_facts())',
    'await asyncio.wait([asyncio.create_task(operation.all_facts())])',
    'run_in_background(self.data_svc.store(agent))',
])
def test_a_call_that_is_waited_for_is_accepted(line):
    assert [waits for _, waits in _calls(f'async def something(self):\n    {line}')] == [True]


def test_the_function_of_an_object_is_not_the_one_of_a_service():
    assert _calls('agent.store(ram)\noperation.has_link(1)\nprint(operation)') == []
