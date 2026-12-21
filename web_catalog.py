"""Lecteur expérimental de recherches publiques, sans URL d'API imposée.

Les schémas acceptés sont testés sur fixtures. Leur présence sur le site réel
reste à vérifier. Aucune note, date ou description n'est déduite du titre.
"""
import asyncio
import json
import logging
import re
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit, parse_qs

LOGGER = logging.getLogger(__name__)


class CatalogUnavailable(RuntimeError):
    pass


class CatalogSession:
    def __init__(self, http, reader):
        self.http, self.catalog_reader = http, reader

    def __getattr__(self, name):
        return getattr(self.http, name)


# Catégories Vinted relevées le 18/12/2026 (vinted.be).
CATEGORY_CONSOLES = 3025


def search_url(base_url, query, price_to=None, page=1, catalog_ids=()):
    parts = urlsplit(base_url)
    if parts.scheme != 'https' or parts.netloc != 'www.vinted.be' or parts.path not in ('', '/'):
        raise ValueError('Le lecteur web attend https://www.vinted.be')
    params = [('search_text', query), ('order', 'newest_first'), ('page', max(1, int(page)))]
    if price_to is not None:
        params.append(('price_to', float(price_to)))
    for catalog_id in catalog_ids or ():
        params.append(('catalog[]', int(catalog_id)))
    return 'https://www.vinted.be/catalog?' + urlencode(params)


def catalog_payload(data, trusted_search_response=False):
    """None = schéma absent/invalide ; [] = catalogue explicitement vide."""
    def walk(node, catalog=False, depth=0):
        if depth > 12 or not isinstance(node, dict):
            return None
        if 'items' in node and catalog:
            values = node['items']
            if not isinstance(values, list):
                return None
            if all(isinstance(v, dict) and v.get('id') is not None
                   and isinstance(v.get('title'), str) and v.get('price') is not None
                   for v in values):
                return values
            return None
        for key, value in node.items():
            if isinstance(value, dict):
                found = walk(value, catalog or key.lower() in (
                    'catalog', 'catalogitems', 'catalog_items', 'searchresults', 'search_results'
                ), depth + 1)
                if found is not None:
                    return found
        return None
    return walk(data, trusted_search_response)


class JSONScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.chunks = []
        self.payloads = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script':
            self.active = attrs.get('type') == 'application/json'
            self.chunks = []

    def handle_data(self, data):
        if self.active:
            self.chunks.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self.active:
            try:
                self.payloads.append(json.loads(''.join(self.chunks)))
            except (ValueError, TypeError):
                pass
            self.active = False


def embedded_catalog(html):
    parser = JSONScripts()
    parser.feed(html)
    for data in parser.payloads:
        items = catalog_payload(data)
        if items is not None:
            return items
    return flight_catalog(html)


# Depuis fin 2026 : rendu serveur Next.js. Les annonces sont dans les chaînes
# passées à self.__next_f.push([1, "..."]) sous la forme
# "items":{"items":[{"id":…,"productItem":{"title":…,"price":{"amount":…}}}]}.
FLIGHT_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', re.S)
FLIGHT_ITEMS_MARKER = '"items":{"items":['


def _json_array_at(text, start):
    """Extrait le tableau JSON qui commence à ``start`` (crochets équilibrés)."""
    depth, in_string, escaped = 0, False, False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in '[{':
            depth += 1
        elif char in ']}':
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return None


def _flight_item(entry):
    """Ramène une annonce du nouveau format au format catalogue historique."""
    product = entry.get('productItem') if isinstance(entry, dict) else None
    if not isinstance(product, dict) or product.get('id') is None:
        return None
    title, price = product.get('title'), product.get('price')
    if not isinstance(title, str) or price is None:
        return None
    user = product.get('user') if isinstance(product.get('user'), dict) else {}
    photos = [p for p in product.get('photos') or [] if isinstance(p, dict)]
    main = next((p for p in photos if p.get('isMain')), photos[0] if photos else None)
    return {
        'id': product['id'],
        'title': title,
        'price': price,
        'total_item_price': product.get('totalItemPrice'),
        'service_fee': product.get('serviceFee'),
        'favourite_count': product.get('favouriteCount'),
        'url': product.get('url', ''),
        'is_promoted': bool(product.get('isPromoted')),
        'user': {'id': user.get('id'), 'is_business': bool(user.get('isBusiness'))},
        'photo': {'url': (main or {}).get('url') or product.get('thumbnailUrl') or '',
                  'is_main': True},
        'status_message': ((product.get('itemBox') or {}).get('secondLine') or ''),
    }


def flight_catalog(html):
    """Annonces du rendu Next.js, ou None si le format n'est pas reconnu."""
    chunks = []
    for literal in FLIGHT_PUSH_RE.findall(html or ''):
        try:
            chunks.append(json.loads(literal))
        except ValueError:
            continue
    flight = ''.join(chunks)
    position = flight.find(FLIGHT_ITEMS_MARKER)
    while position >= 0:
        raw = _json_array_at(flight, position + len(FLIGHT_ITEMS_MARKER) - 1)
        try:
            entries = json.loads(raw) if raw else None
        except ValueError:
            entries = None
        if isinstance(entries, list):
            items = [item for item in map(_flight_item, entries) if item]
            if items or not entries:
                return items
        position = flight.find(FLIGHT_ITEMS_MARKER, position + 1)
    return None


def matches_search(url, query, page):
    parts = urlsplit(url)
    params = parse_qs(parts.query)
    return (parts.hostname == 'www.vinted.be'
            and params.get('search_text') == [query]
            and params.get('page', ['1']) == [str(page)])


def stamp_estimated_ages(items, clock, now=None):
    """Le nouveau catalogue n'a plus de date : on l'estime d'après le numéro
    de l'annonce (voir id_clock.py). Une date réelle n'est jamais écrasée."""
    if clock is None or not items:
        return
    clock.observe([item.get('id') for item in items], now=now)
    for item in items:
        if any(item.get(key) is not None for key in ('created_at_ts', 'created_at')):
            continue
        photo = item.get('photo') or {}
        if (photo.get('high_resolution') or {}).get('timestamp') is not None:
            continue
        created = clock.created_at(item.get('id'), now=now)
        if created is not None:
            item['created_at_ts'] = int(created)
            item['created_estimated'] = True


class WebCatalog:
    def __init__(self, base_url, cfg, clock=None):
        search_url(base_url, 'nintendo')
        self.base_url = base_url
        self.cfg = cfg
        self.clock = clock
        self.stopped = None
        self.manager = self.browser = self.context = None
        self.limit = asyncio.Semaphore(max(1, min(int(cfg.get('web_max_concurrency', 2)), 3)))

    async def __aenter__(self):
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise CatalogUnavailable('Lecteur web absent : installer les dépendances et Chromium avec le nouveau workflow.') from exc
        try:
            self.manager = await async_playwright().start()
            self.browser = await self.manager.chromium.launch(headless=True)
            self.context = await self.browser.new_context(locale='fr-BE')
        except Exception as exc:
            await self.__aexit__(None, None, None)
            detail = str(exc).casefold()
            if "executable doesn't exist" in detail or "executable does not exist" in detail:
                raise CatalogUnavailable(
                    "Chromium Playwright absent : exécuter python -m playwright install chromium "
                    "avec le Python du bot."
                ) from exc
            raise CatalogUnavailable("Chromium Playwright ne démarre pas ; lance le test local du navigateur.") from exc
        return self

    async def __aexit__(self, *args):
        if self.clock is not None:
            try:
                self.clock.save()
            except OSError as exc:
                LOGGER.warning('Horloge des annonces non sauvegardée : %s', exc)
        try:
            if self.browser:
                await self.browser.close()
        finally:
            if self.manager:
                await self.manager.stop()

    async def item_page(self, item_id, limiter):
        """(statut HTTP, HTML) de la page d'une annonce, ou (0, '') si illisible."""
        from item_status import item_url
        async with self.limit:
            if self.stopped:
                return 0, ''
            await limiter.wait('item', cost=1.0)
            page = await self.context.new_page()
            try:
                response = await page.goto(item_url(item_id, self.base_url),
                                           wait_until='domcontentloaded', timeout=20000)
                status = response.status if response else 0
                await limiter.register_response(status, response.headers if response else {}, 'item')
                if status in (401, 403, 429):
                    self.stopped = f'Accès web refusé (HTTP {status}). Aucun contournement tenté.'
                    return status, ''
                return status, await page.content()
            except Exception as exc:
                LOGGER.warning('Page annonce %s illisible : %s', item_id, type(exc).__name__)
                return 0, ''
            finally:
                await page.close()

    async def item_status(self, item_id, limiter):
        """Vendue / réservée / retirée / en ligne (voir item_status.py), ou None."""
        from item_status import parse_item_status
        status, html = await self.item_page(item_id, limiter)
        if not status or status in (401, 403, 429):
            return None
        return parse_item_status(html, status)

    async def read(self, query, price_to, page, per_page, limiter, stats, catalog_ids=()):
        async with self.limit:
            if self.stopped:
                raise CatalogUnavailable(self.stopped)
            return await self._read(query, price_to, page, per_page, limiter, stats,
                                    catalog_ids)

    async def _read(self, query, price_to, page_number, per_page, limiter, stats,
                    catalog_ids=()):
        page = await self.context.new_page()
        pending, payloads = set(), []
        url = search_url(self.base_url, query, price_to, page_number, catalog_ids)

        async def response_data(response):
            if not matches_search(response.url, query, page_number):
                return
            if response.request.resource_type not in ('xhr', 'fetch'):
                return
            await limiter.register_response(response.status, response.headers, 'catalog')
            if response.status in (401, 403, 429):
                self.stopped = f'Accès web refusé (HTTP {response.status}). Aucun contournement tenté.'
                return
            if response.status != 200 or 'json' not in response.headers.get('content-type', ''):
                return
            try:
                data = await response.json()
            except Exception:
                return  # Réponse interrompue/non JSON ; la page reste à contrôler.
            found = catalog_payload(data, trusted_search_response=True)
            if found is not None:
                payloads.append(found)

        def on_response(response):
            task = asyncio.create_task(response_data(response))
            pending.add(task)
            task.add_done_callback(pending.discard)
            # Récupérer les exceptions même si la réponse finit avant gather.
            task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

        page.on('response', on_response)
        try:
            timeout = max(5000, min(int(self.cfg.get('web_timeout_ms', 20000)), 40000))
            response = await page.goto(url, wait_until='domcontentloaded', timeout=timeout)
            status = response.status if response else 0
            stats['catalog_last_status'] = status
            statuses = stats.setdefault('catalog_http_statuses', {})
            statuses[str(status)] = statuses.get(str(status), 0) + 1
            await limiter.register_response(status, response.headers if response else {}, 'catalog')
            if status in (401, 403, 429):
                self.stopped = f'Accès web refusé (HTTP {status}). Aucun contournement tenté.'
            if self.stopped:
                raise CatalogUnavailable(self.stopped)
            if status != 200:
                raise CatalogUnavailable(f'Recherche web indisponible (HTTP {status}) sur /catalog.')
            # Attente bornée du rendu et des réponses déclenchées par le site.
            try:
                await page.wait_for_load_state('networkidle', timeout=5000)
            except Exception:
                pass
            if pending:
                await asyncio.wait(tuple(pending), timeout=5)
            html = await page.content()
            body = (await page.locator('body').inner_text())[:20000].lower()
            if any(marker in body for marker in (
                'verify you are human', 'vérifiez que vous êtes humain',
                'access denied', 'unusual traffic', 'confirmez que vous êtes humain',
            )):
                self.stopped = 'Vérification humaine demandée. Lecture arrêtée.'
            if self.stopped:
                raise CatalogUnavailable(self.stopped)
            items = payloads[0] if payloads else embedded_catalog(html)
            if items is None:
                raise CatalogUnavailable(
                    'Page /catalog ouverte, mais aucune liste structurée compatible trouvée. '
                    'Le lecteur doit être adapté aux données réelles du site ; ce résultat ne signifie pas zéro annonce.'
                )
            stamp_estimated_ages(items, self.clock)
            LOGGER.info('Source WEB | page %s | %s articles structurés | notes et dates non inventées', page_number, len(items))
            return items[:max(1, min(int(per_page), 50))]
        except CatalogUnavailable:
            raise
        except Exception as exc:
            raise CatalogUnavailable('Lecture web interrompue : ' + type(exc).__name__) from exc
        finally:
            page.remove_listener('response', on_response)
            for task in tuple(pending):
                task.cancel()
            if pending:
                await asyncio.gather(*tuple(pending), return_exceptions=True)
            await page.close()
