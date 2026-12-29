"""Mirror validated canonical commercial fields and reconcile approved offer changes."""
import copy
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
import xml.etree.ElementTree as ET
from feed_publication_scope import localized_item_allowed
from prepare_german_feeds import build_country, STEAM
from refresh_german_feeds import COMMERCIAL_FIELDS, canonical_google_fields, canonical_quotes, read_german_pages

G = '{http://base.google.com/ns/1.0}'
MARKETS = ('DE', 'AT', 'CH')
# Exact owner-approved nonpublic upsell exclusions. The public offer must exist
# in both sources; absent or unrelated products are never silently retired.
RETIRED_HIDDEN = {
    'Shopify_9641879535912_68913707516200': 'Shopify_9641879535912_50120407056680',
    'Shopify_9354055549224_68913710530856': 'Shopify_9354055549224_48898700083496',
}


def commercial_index(blob):
    return {item.findtext(G + 'id'): tuple(item.findtext(G + field) for field in COMMERCIAL_FIELDS)
            for item in ET.fromstring(blob).findall('./channel/item')}


def index(tree):
    items = tree.findall('./channel/item')
    entries = {item.findtext(G + 'id'): item for item in items}
    if not entries or None in entries or len(entries) != len(items):
        raise ValueError('Empty, missing or duplicate feed identity')
    return entries


def validate_retirement(ident, item, source, target, country):
    public = RETIRED_HIDDEN.get(ident)
    if not public or public not in source or public not in target:
        raise ValueError('Unexpected German offer removal; publication withheld')
    _, product, variant = ident.split('_')
    parsed = urlsplit(item.findtext('link') or '')
    query = parse_qs(parsed.query)
    if (item.findtext(G+'item_group_id') != product or parsed.scheme != 'https'
        or parsed.hostname != 'almighty.tools' or not parsed.path.startswith('/de/products/')
        or query.get('variant') != [variant] or query.get('country') != [country]
        or query.get('currency') != ['EUR']):
        raise ValueError('Unexpected retired German offer identity')


def sync(root, page_reader=read_german_pages):
    candidates = []
    plans = []
    new_paths = set()
    for country in MARKETS:
        canonical = root / f'almighty-tools-gmc-{country.lower()}.xml'
        localized = root / f'almighty-tools-gmc-{country.lower()}-de.xml'
        canonical_bytes = canonical.read_bytes()
        before = localized.read_bytes()
        source_tree = ET.fromstring(canonical_bytes)
        target_tree = ET.fromstring(before)
        source = {ident: item for ident, item in index(source_tree).items()
                  if localized_item_allowed(item, 'de') and item.findtext(G+'item_group_id') != STEAM}
        target = index(target_tree)
        if not source:
            raise ValueError('Empty eligible canonical German offer set')
        added = source.keys() - target.keys()
        removed = target.keys() - source.keys()
        for ident in sorted(removed):
            validate_retirement(ident, target[ident], source, target, country)
            target_tree.find('channel').remove(target[ident])
        quotes = canonical_quotes(source_tree, country) if added or removed else None
        for ident in added:
            new_paths.add(unquote(urlsplit(source[ident].findtext('link')).path))
        plans.append((country, localized, before, canonical_bytes, source_tree, target_tree, added, quotes))

    # Validate every market's structural scope before making any network read.
    # Additions require freshly verified German production pages. No new page
    # is required to remove one of the two exact excluded nonpublic variants.
    pages = page_reader(new_paths) if new_paths else {}
    for country, localized, before, canonical_bytes, source_tree, target_tree, added, quotes in plans:
        if added:
            subset = copy.deepcopy(source_tree)
            channel = subset.find('channel')
            for item in channel.findall('item'):
                if item.findtext(G+'id') not in added:
                    channel.remove(item)
            generated, _, _ = build_country(ET.tostring(subset), country, pages, quotes)
            new_items = index(ET.fromstring(generated))
            if new_items.keys() != added:
                raise ValueError('Incomplete verified German additions')
            for item in new_items.values():
                target_tree.find('channel').append(item)
        after = canonical_google_fields(canonical_bytes, ET.tostring(target_tree), country)
        if commercial_index(before) != commercial_index(after):
            candidates.append((localized, after))
    # All three inputs validated before writing any changes to disposable snapshot.
    for path, data in candidates:
        path.write_bytes(data)
    return len(candidates)


if __name__ == '__main__':
    print(f'Updated {sync(Path(__file__).resolve().parents[1])} German commercial XML files')
