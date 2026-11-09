import urllib.parse as urlparse
from urllib.parse import parse_qs
from urllib.parse import unquote
from utils.file_helpers import  clear
from multiprocessing import current_process
from random import choice
import re

def get_parameter(url, parameter_name):
    """Return a query parameter from an engine supplied URL, or None if absent."""
    try:
        parsed = urlparse.urlparse(url)
    except ValueError:
        return None
    values = parse_qs(parsed.query).get(parameter_name)
    if not values:
        return None
    return values[0]


def node_text(node):
    """clear(node.get_text()) for a node an engine page may simply not contain."""
    if node is None:
        return ""
    return clear(node.get_text())


def node_attr(node, attribute):
    """Read an attribute from a node an engine page may simply not contain."""
    if node is None:
        return ""
    value = node.get(attribute)
    return clear(value) if isinstance(value, str) else ""


def link_finder(engine_str, data_obj, parser_args):
    name = ""
    link = ""
    found_links = []

    def add_link():
        # Engine pages are untrusted input: drop entries we could not parse a link from.
        if not link or not str(link).strip():
            return
        found_links.append({"engine": engine_str, "name": name, "link": link})

    if engine_str == "ahmia":
        for r in data_obj.select('li.result h4'):
            name = node_text(r)
            href = node_attr(r.find('a'), 'href')
            link = href.split('redirect_url=')[1] if 'redirect_url=' in href else href
            add_link()

    if engine_str == "darksearchenginer":
        for r in data_obj.select('.table-responsive a'):
            name = node_text(r)
            link = node_attr(r, 'href')
            add_link()

    if engine_str == "darksearchio":
        # data_obj is JSON decoded from the engine, so its shape is not guaranteed.
        for r in (data_obj if isinstance(data_obj, list) else []):
            if not isinstance(r, dict):
                continue
            name = clear(str(r.get("title", "")))
            link = clear(str(r.get("link", "")))
            add_link()

    if engine_str == "deeplink":
        for tr in data_obj.find_all('tr'):
            cels = tr.find_all('td')
            if cels is not None and len(cels) == 4:
                name = node_text(cels[1])
                link = node_attr(cels[0].find('a'), 'href')
                add_link()

    if engine_str == "evosearch":
        for r in data_obj.select("#results .title a"):
            name = node_text(r)
            link = get_parameter(node_attr(r, 'href'), 'url')
            add_link()

    if engine_str == "haystack":
        for r in data_obj.select(".result b a"):
            name = node_text(r)
            link = get_parameter(node_attr(r, 'href'), 'url')
            add_link()

    if engine_str == "multivac":
        for r in data_obj.select("dl dt a"):
            href = node_attr(r, 'href')
            if href != "":
                name = node_text(r)
                link = href
                add_link()
            else:
                break

    if engine_str == "notevil":
        for r in data_obj.find_all("p"):
            r = r.find("a")
            if r is None:
                continue
            name = node_text(r)
            href = unquote(node_attr(r, 'href'))
            link = href.split('./r2d.php?url=')[1].split('&')[0] if './r2d.php?url=' in href else ""
            add_link()

    if engine_str == "clone_systems_engine":
        for r in data_obj.select('.result-block'):
            ad_span = r.select_one('span.label-ad')
            if not ad_span:
                name = node_text(r.select_one('div.title'))
                link = node_text(r.select_one('div.link'))
                add_link()

    if engine_str == "onionsearchengine":
        for r in data_obj.select("table a b"):
            name = node_text(r)
            link = get_parameter(node_attr(r.parent, 'href'), 'u')
            add_link()

    if engine_str == "onionsearchserver":
        for r in data_obj.select('.osscmnrdr.ossfieldrdr1 a'):
            name = node_text(r)
            link = node_attr(r, 'href')
            add_link()

    if engine_str == "phobos":
        for r in data_obj.select('.serp .titles'):
            name = node_text(r)
            link = node_attr(r, 'href')
            add_link()

    if engine_str == "tor66":
        separator = data_obj.find('hr')
        for i in (separator.find_all_next('b') if separator is not None else []):
            if i.find('a'):
                name = node_text(i.find('a'))
                link = node_attr(i.find('a'), 'href')
                add_link()

    if engine_str == "tordex":
        for r in data_obj.select('.container h5 a'):
            name = node_text(r)
            link = node_attr(r, 'href')
            add_link()

    if engine_str == "torgle":
        for i in data_obj.find_all('ul', attrs={"id": "page"}):
            for j in i.find_all('a'):
                if str(j.get_text()).startswith("http"):
                    link = node_text(j)
                else:
                    name = node_text(j)
            add_link()

    if engine_str == "torgle1":
        for r in data_obj.select("#results a.title"):
            name = node_text(r)
            link = node_attr(r, 'href')
            add_link()

    if engine_str == "tormax":
        section = data_obj.find("section", attrs={"id": "search-results"})
        for r in (section.find_all("article") if section is not None else []):
            name = node_text(r.find('a', attrs={"class": "title"}))
            link = node_text(r.find('div', attrs={"class": "url"}))
            add_link()

    if engine_str == "demon":
        for r in data_obj.select('div.search'):
            name = node_text(r.find('h4'))
            link = node_text(r.find('p', attrs={"class": "link"}))
            add_link()

    if engine_str == "torch":
        for r in data_obj.find_all("div", attrs={"class": "result mb-3"}):
            name = node_text(r.find('h5'))
            link = node_text(r.find('small'))
            add_link()

    if engine_str == "senator":
        for r in data_obj.find_all("div", attrs={"class": "result"}):
            anchors = r.find_all('a')
            name = node_text(r.find('b'))
            link = node_text(anchors[1]) if len(anchors) > 1 else ""
            add_link()

    if engine_str == "excavator":
        for r in data_obj.find_all("div", attrs={"class": "mx-auto"}):
            if r.find('h6'):
                name = node_text(r.find('a'))
                link = clear(str(r.contents[2])) if len(r.contents) > 2 else ""
                add_link()

    return found_links


def get_domain_from_url(link):
    fqdn_re = r"^[a-z][a-z0-9+\-.]*://([a-z0-9\-._~%!$&'()*+,;=]+@)?([a-z0-9\-._~%]+|\[[a-z0-9\-._~%!$&'()*+,;=:]+\])"
    domain_re = re.match(fqdn_re, link)
    if domain_re is not None:
        if domain_re.lastindex == 2:
            return domain_re.group(2)
    return None


def random_headers(desktop_agents):
    return {'User-Agent': choice(desktop_agents),
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8'}


def get_proc_pos():
    return (current_process()._identity[0]) - 1


def get_tqdm_desc(e_name, pos):
    return "%20s (#%d)" % (e_name, pos)
