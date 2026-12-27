"""Every address that the plugin names is one of the API that Caldera has now, and is there.

The addresses come from the files of the plugin: each text in quotes that starts with a slash, in a page also the start of a longer one,
and in every other text what looks like one. The server in front of an address does not count, and of a part that is filled in while the
plugin runs, any value will do. An address that is put together from pieces is not seen, so a request of the page has to name it as one text.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import ast
import re
from collections import namedtuple
from pathlib import Path

import pytest
from aiohttp.test_utils import make_mocked_request

from plugins.gameboard import hook

from .pages import PLUGIN_DIR, WEB_FILES, read_page

Address = namedtuple('Address', ['file', 'method', 'path'])
API = '/api/v2/'
PLUGIN = Path(PLUGIN_DIR)
PYTHON_FILES = [file for file in sorted(PLUGIN.rglob('*.py')) if 'tests' not in file.relative_to(PLUGIN).parts]
TEXT_FILES = [file for ending in ('md', 'yml') for file in sorted(PLUGIN.rglob(f'*.{ending}'))]
IN_PAGE = re.compile(r"""(?:\$api\.(\w+)\(\s*)?(["'`])(/[\w$][^"'`\s]*)""")
IN_TEXT = re.compile(r'(?<![\w.:/])/(?:api|plugins?|file)/[^\s"\'`)<>]*')  # a word with a slash in front can be a path of a computer
# What names the server in front of an address: a host with its port, this computer, or a part that is filled in
ORIGIN = re.compile(r'https?://(?:[^/\s"\'`]+:\d+|localhost|127\.0\.0\.1|0\.0\.0\.0)|\$\{[^{}]*\borigin\b[^{}]*\}|\$(?:\w+|\{[^{}]*\})(?=/(?:api|plugin)/)')
REQUEST = re.compile(r'\$api\.\w+\(')
FILLED_IN = re.compile(r'\$?\{[^{}]*\}')


def _addresses_of_page(name, text):
    return [Address(name, (method or '').upper(), path) for method, _, path in IN_PAGE.findall(ORIGIN.sub('', text))]


def _addresses_of_code(name, text):
    """A text with parts that are filled in counts as one, and the comments count too. The place of the plugin in the API is known here."""
    tree, found = ast.parse(text), _addresses_of_text(name, text)
    pieces = {piece for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for piece in ast.walk(node) if piece is not node}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            path = ''.join(str(piece.value) if isinstance(piece, ast.Constant) else str(getattr(hook, ast.unparse(piece.value), '{}')) for piece in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node not in pieces:
            path = node.value
        else:
            continue
        if re.match(r'/\w[^\s]*$', path):
            found.append(Address(name, '', path))
    return [address for address in found if address.path != hook.API]


def _addresses_of_text(name, text):
    return [Address(name, '', path.rstrip('.,;:')) for path in IN_TEXT.findall(ORIGIN.sub('', text))]


def _all_addresses():
    found = [address for file in WEB_FILES for address in _addresses_of_page(file, read_page(file))]
    for files, read in ((PYTHON_FILES, _addresses_of_code), (TEXT_FILES, _addresses_of_text)):
        found += [address for file in files for address in read(str(file.relative_to(PLUGIN)), file.read_text(encoding='utf-8'))]
    return found


async def _is_served(router, address):
    path = FILLED_IN.sub('x', address.path).split('?')[0]
    for method in [address.method] if address.method else ['GET', 'POST']:
        if (await router.resolve(make_mocked_request(method, path))).http_exception is None:
            return True
    return False


async def _wrong(client, addresses):
    router = client.server.app.router
    return [address for address in addresses if not (address.path.startswith(API) and await _is_served(router, address))]


async def test_every_address_is_there(client):
    addresses = _all_addresses()

    assert len({address.path for address in addresses}) >= 6
    assert await _wrong(client, addresses) == []


def test_every_request_of_a_page_names_its_address():
    for file in WEB_FILES:
        text = read_page(file)
        assert len(REQUEST.findall(text)) == sum(bool(method) for _, method, _ in _addresses_of_page(file, text)), file


@pytest.mark.parametrize('read, text', [
    (_addresses_of_page, 'this.$api.post("/api/rest", { index: "result" })'),
    (_addresses_of_page, 'this.$api.get("/plugin/gameboard/ops")'),
    (_addresses_of_page, 'this.$api.get(`/api/agents/${paw}`)'),
    (_addresses_of_page, 'this.$api.get("/api/v2/plugins/gameboard/op")'),
    (_addresses_of_page, 'this.$api.get("/api/v2/plugins/gameboard/pieces")'),
    (_addresses_of_page, 'this.$api.get("/api/v2/plugins/response/ops")'),
    (_addresses_of_page, 'this.$api.get(`/api/v2/operations/${id}/links/${link}/output`)'),
    (_addresses_of_page, 'window.open("/plugin/gameboard/gui")'),
    (_addresses_of_page, "fetch('/api' + '/rest')"),
    (_addresses_of_page, 'img(src="/gameboard/img/a.png")'),
    (_addresses_of_code, "app.router.add_route('GET', '/plugin/gameboard/ops', api.get_ops)"),
    (_addresses_of_page, 'window.open(`${window.location.origin}/plugin/gameboard/gui`)'),
    (_addresses_of_page, 'this.$api.get(`${this.server}/api/rest`)'),
    (_addresses_of_code, "address = f'/plugin/{name}/gui'"),
    (_addresses_of_code, "answer = get('http://127.0.0.1:8888/api/rest')"),
    (_addresses_of_code, "path = f'{API}/op'"),
    (_addresses_of_code, 'def get_ops():\n    """GET /plugin/gameboard/ops"""'),
    (_addresses_of_code, 'go()  # asks /api/rest'),
    (_addresses_of_text, 'Send a POST to `/api/rest`.'),
    (_addresses_of_text, 'Open http://localhost:8888/plugin/gameboard/gui.'),
    (_addresses_of_text, 'curl -H "KEY: $KEY" $SERVER/plugin/gameboard/gui'),
    (_addresses_of_text, 'curl https://<server>:8443/api/rest'),
    (_addresses_of_text, 'url: http://localhost:8888/x\npath: /plugin/gameboard/ops'),
])
async def test_an_address_that_is_not_there_is_found(client, read, text):
    assert await _wrong(client, read('file', text)) != []


@pytest.mark.parametrize('read, text, count', [
    (_addresses_of_page, 'this.$api.get("/api/v2/plugins/gameboard/ops")', 1),
    (_addresses_of_page, 'this.$api.get(`/api/v2/operations/${encodeURIComponent(id)}/links/${link}/result`)', 1),
    (_addresses_of_page, 'this.$api.get("/api/v2/agents?include=paw")', 1),
    (_addresses_of_page, 'fetch(`${window.location.origin}/api/v2/health`)', 1),
    (_addresses_of_page, 'Math.floor(points / 10) + "a / b" // no address', 0),
    (_addresses_of_code, "path = f'{API}/ops'", 1),
    (_addresses_of_text, 'Ask `/api/v2/health`. Commands stand in /etc/hosts.', 1),
    (_addresses_of_text, 'Ask http://localhost:8888/api/v2/health. More on https://caldera.example/plugins/ and in ~/caldera/plugins/README.md.', 1),
])
async def test_an_address_that_is_there_is_accepted(client, read, text, count):
    addresses = read('file', text)

    assert len(addresses) == count and await _wrong(client, addresses) == []
