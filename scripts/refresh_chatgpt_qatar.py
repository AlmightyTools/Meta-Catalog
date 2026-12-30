"""Get Qatar contextual prices from the storefront's verified market revision.

No API keys or admin credentials. Refresh only the Qatar source for OpenAI.
Unpublished market products are omitted; truncated responses fail before replacement.
"""
import time
import urllib.request
from feed_public_json import read_json
from feed_publication_scope import regional_steam_item_allowed
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, urlencode, urlunsplit, unquote

ROOT = Path(__file__).resolve().parents[1]
G = '{http://base.google.com/ns/1.0}'
ET.register_namespace('g','http://base.google.com/ns/1.0')
PRO_TRIAL_IDS = frozenset({'69000030814504', '69000030847272', '69000030880040',
                           '69000030945576', '69000030978344', '69000031011112'})


def read_market(endpoint, **params):
    request = urllib.request.Request('https://almighty.tools/api/market/'+endpoint+'?'+urlencode({'country':'QA', **params}),
                                     headers={'Accept':'application/json','User-Agent':'AlmightyTools-FeedSync/1.0'})
    return read_json(request, timeout=45)


def read_revision():
    result = read_market('updates')
    updates = result.get('updates')
    # The updates endpoint is scoped by its country parameter and returns
    # revision + updates only; each subsequent quote batch echoes QA.
    if not result.get('revision') or not isinstance(updates, list) or not updates:
        raise ValueError('Invalid Qatar market revision')
    revisions = {row['handle']:row['quotedAt'] for row in updates}
    if len(revisions) != len(updates) or not all(isinstance(at, int) and at > 0 for at in revisions.values()):
        raise ValueError('Invalid Qatar quote timestamps')
    return result['revision'], revisions


def fetch(handles, revisions):
    result = read_market('products', handles=','.join(handles))
    quotes = result.get('quotes')
    if result.get('country') != 'QA' or not isinstance(quotes, list) or len(quotes) != len(handles):
        raise ValueError('Incomplete Qatar market batch')
    if {q.get('handle') for q in quotes} != set(handles):
        raise ValueError('Unexpected Qatar product identity')
    variants = {}
    now = int(time.time()*1000)
    for quote in quotes:
        handle = quote['handle']
        at, expires = quote.get('quotedAt'), quote.get('expiresAt')
        if (quote.get('status') != 200 or quote.get('state') not in ('stored','fresh','live') or
                not isinstance(at, int) or not isinstance(expires, int) or at != revisions.get(handle) or
                not 0 < at <= now < expires <= at+86400000):
            raise ValueError('Unverified Qatar market quote: '+handle)
        data = quote['data']
        product = data['product']
        if data.get('country') != 'QA' or product.get('handle') != handle or product['variants']['pageInfo']['hasNextPage'] is not False:
            raise ValueError('Truncated Qatar product')
        for v in product['variants']['nodes']:
            if (v['price']['currencyCode'] != 'QAR' or
                    (v.get('compareAtPrice') and v['compareAtPrice']['currencyCode'] != 'QAR')):
                raise ValueError('Qatar currency mismatch')
            if not isinstance(v.get('availableForSale'), bool) or not v['id'].startswith('gid://shopify/ProductVariant/'):
                raise ValueError('Invalid Qatar variant')
            key = v['id'].split('/')[-1]
            if key in variants: raise ValueError('Duplicate Qatar variant')
            variants[key] = (handle, v)
    return variants


def refresh():
    root = ET.parse(ROOT/'almighty-tools-gmc-us.xml')
    channel = root.getroot().find('channel')
    # Shopify contextual listings may include a plug version that the live
    # storefront will not sell in Qatar. Reuse the same regional gate as CSV.
    for item in list(channel.findall('item')):
        if not regional_steam_item_allowed(item, 'QA'):
            channel.remove(item)
    items = channel.findall('item')
    handles = sorted({unquote(urlsplit(i.findtext('link')).path.split('/')[-1]) for i in items})
    batches = [handles[i:i+3] for i in range(0,len(handles),3)]
    prices = {}
    revision, revisions = read_revision()
    for batch in batches:
        values = fetch(batch, revisions)
        if prices.keys() & values.keys(): raise ValueError('Duplicate Qatar variant across batches')
        prices.update(values)
    if read_revision() != (revision, revisions):
        raise ValueError('Qatar market revision changed during generation')
    if len(prices) < 100: raise ValueError('Incomplete Qatar catalog')
    included = 0
    for item in items:
        vid = item.findtext(G+'id').split('_')[-1]
        handle = unquote(urlsplit(item.findtext('link')).path.split('/')[-1])
        if vid not in prices:
            if not (vid in PRO_TRIAL_IDS and handle == 'the-almighty-pro-cleaner' and item.findtext(G+'item_group_id') == '15560469676328'):
                raise ValueError('Unexpected missing Qatar offer: '+vid)
            root.getroot().find('channel').remove(item)
            continue
        actual_handle, v = prices[vid]
        if actual_handle != handle:
            raise ValueError('Qatar variant product mismatch: '+vid)
        included += 1
        price, compare = v['price'],v.get('compareAtPrice')
        actual = Decimal(price['amount'])
        if not actual.is_finite() or actual <= 0: raise ValueError('Invalid Qatar price')
        if compare and (not Decimal(compare['amount']).is_finite() or Decimal(compare['amount']) <= 0):
            raise ValueError('Invalid Qatar compare-at price')
        discounted = compare and compare['currencyCode']=='QAR' and Decimal(compare['amount']) > actual
        item.find(G+'price').text = (compare['amount'] if discounted else price['amount'])+' QAR'
        sale = item.find(G+'sale_price')
        if discounted:
            if sale is None: sale = ET.SubElement(item,G+'sale_price')
            sale.text = price['amount']+' QAR'
        elif sale is not None: item.remove(sale)
        item.find(G+'availability').text = 'in stock' if v['availableForSale'] else 'out of stock'
        link = item.find('link')
        parsed = urlsplit(link.text)
        params = parse_qs(parsed.query)
        params['country'] = ['QA']
        params['currency'] = ['QAR']
        link.text = urlunsplit(parsed._replace(query=urlencode(params,doseq=True)))
    target = ROOT/'scripts/chatgpt-qatar.xml'
    temp = target.with_suffix('.xml.tmp')
    root.write(temp,encoding='utf-8',xml_declaration=True)
    temp.replace(target)
    print('Verified storefront Qatar variants:',included,'revision:',revision)


if __name__ == '__main__': refresh()
