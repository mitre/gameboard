"""The pages show a text of the server as text.

Such a text can hold the name of an operation, a host or a fact, so a name like <b>x</b> has to look the same on the page.

Run from the caldera root, e.g. ``python -m pytest plugins/gameboard/tests``.
"""
import os
import re

import pytest

from .pages import PLUGIN_DIR, needs_node, on_page, read_page

WEB_FILES = sorted(os.path.relpath(os.path.join(folder, name), PLUGIN_DIR) for part in ('gui', 'templates', 'static')
                   for folder, _, names in os.walk(os.path.join(PLUGIN_DIR, part)) for name in names if name.endswith(('.vue', '.html', '.js')))
NAME = '<b>x</b>'
POPUP = re.compile(r'\btoast\(')
# What takes page code: a property or function of the browser, or a word in a template
TAKES_PAGE_CODE = re.compile(r'[vx]-html|\b(?:inner|outer)-?html|\bsrcdoc|insertAdjacentHTML|setHTML|createContextualFragment|parseFromString|document\.write'
                             r'|\.html\(\s*[^)\s]|(?<!\|)\|\s*safe\b|\bautoescape\s+false', re.IGNORECASE)

# Calls every method of a page with a name in all that the page holds and gets, once for each answer of the server
OPEN_ALL = """
  const name = '%s', refusal = Object.assign(new Error(name), { response: { data: { error: name } } });
  process.on('unhandledRejection', () => {});
  for (const method of methods) {
    for (const answer of [{ verified: name, message: name }, { verified: false, message: name }, refusal]) {
      const page = make(async () => { if (answer === refusal) throw refusal; return { data: answer }; });
      for (const [key, value] of Object.entries(page)) if (value === '') page[key] = name;
      try { await page[method]({ id: name, name }, name); } catch { /* a method that needs something else */ }
      await wait();
    }
  }
  return popups;
""" % NAME


def _opens_popups(file):
    return bool(POPUP.search(read_page(file)))


@needs_node
@pytest.mark.parametrize('page', filter(_opens_popups, WEB_FILES))
def test_popups_get_their_words_as_text(page):
    popups = on_page(OPEN_ALL, page)

    assert len({popup['place'] for popup in popups}) == len(POPUP.findall(read_page(page))), 'a pop-up of this page was not opened here'
    assert any(NAME in popup['words'] for popup in popups)
    assert {popup['words'] for popup in popups if not popup['isText']} == set(), 'use message: document.createTextNode(...)'


def test_pages_write_no_page_code():
    assert len(list(filter(_opens_popups, WEB_FILES))) >= 2, 'both pages of the plugin have pop-ups'
    assert {(file, found) for file in WEB_FILES for found in TAKES_PAGE_CODE.findall(read_page(file))} == set()


@pytest.mark.parametrize('line, takes_page_code', [
    ('<p v-html="name"></p>', True),
    ('<p x-html="name"></p>', True),
    ('<p :innerHTML="name"></p>', True),
    ('<p :inner-html.prop="name"></p>', True),
    ('<p v-bind:outer-html="name"></p>', True),
    ('<iframe :srcdoc="name"></iframe>', True),
    ('<p>{{ name | safe }}</p>', True),
    ('<p>{{ name|upper|safe }}</p>', True),
    ('{% autoescape false %}', True),
    ('element.innerHTML = name;', True),
    ('element.insertAdjacentHTML("beforeend", name);', True),
    ('$("#name").html(name);', True),
    ('<p>{{ name }}</p>', False),
    ('<p v-text="name"></p>', False),
    ('<p>{{ names | tojson }}</p>', False),
    ('element.textContent = known || safe;', False),
    ('text = $("#name").html();', False),
    ('| table User | sort _time', False),
])
def test_page_code_is_known_by_its_words(line, takes_page_code):
    assert bool(TAKES_PAGE_CODE.search(line)) == takes_page_code
