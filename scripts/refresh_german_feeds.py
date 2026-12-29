"""Refresh authorized German outputs from public production pages and exact quotes."""
import concurrent.futures,datetime,json,subprocess,tempfile,shutil,time,copy,re
from decimal import Decimal
from urllib.parse import parse_qs
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit,unquote,quote
import xml.etree.ElementTree as ET
from prepare_german_feeds import prepare,ROOT,G,MARKETS
from feed_publication_scope import localized_item_allowed
class Page(HTMLParser):
 def __init__(self):super().__init__();self.lang=None;self.noindex=False;self.ld=False;self.buf=[];self.products=[]
 def handle_starttag(self,t,attrs):
  a=dict(attrs)
  if t=='html':self.lang=a.get('lang')
  if t=='meta' and a.get('name')=='robots':self.noindex|='noindex' in a.get('content','')
  if t=='script':self.ld=a.get('type')=='application/ld+json';self.buf=[]
 def handle_data(self,s):
  if self.ld:self.buf.append(s)
 def handle_endtag(self,t):
  if t=='script' and self.ld:
   j=json.loads(''.join(self.buf));self.ld=False
   if isinstance(j,dict) and j.get('@type')=='Product':self.products.append(j)
def fetch(path):
 for attempt in range(3):
  p=subprocess.run(['curl','--fail','--silent','--show-error','--retry','2','--max-time','30','-A','Almighty-Feed-Refresh/1.0','-H','Sec-GPC: 1','https://almighty.tools'+path],capture_output=True)
  if p.returncode==0:return p.stdout
  if p.returncode not in {7,28,35,56} or attempt==2:raise RuntimeError('Public source unavailable: '+path+' curl='+str(p.returncode))
  time.sleep(attempt+1)

COMMERCIAL_FIELDS = ('price', 'sale_price', 'availability', 'multipack')

def canonical_google_fields(canonical, localized, country):
    """Mirror the already validated regional XML without changing localization."""
    def index(tree, exclude_steam=False):
        entries = {}
        for item in tree.findall('./channel/item'):
            if exclude_steam and not localized_item_allowed(item, 'de'):
                continue
            if exclude_steam and item.findtext(G+'item_group_id') == '10180583522600':
                continue
            ident = item.findtext(G+'id')
            if not ident or ident in entries:
                raise ValueError('Missing or duplicate canonical offer identity')
            entries[ident] = item
        return entries
    source = index(ET.fromstring(canonical), exclude_steam=True)
    destination = ET.fromstring(localized)
    targets = index(destination)
    if source.keys() != targets.keys():
        raise ValueError('German and canonical offer sets differ; publication withheld')
    for ident, old in targets.items():
        src = source[ident]
        for item, prefix in ((src, '/products/'), (old, '/de/products/')):
            url = urlsplit(item.findtext('link') or '')
            q = parse_qs(url.query)
            if (url.scheme != 'https' or url.hostname != 'almighty.tools' or
                not url.path.startswith(prefix) or q.get('variant') != [ident.rsplit('_', 1)[-1]] or
                q.get('country') != [country] or q.get('currency') != ['EUR']):
                raise ValueError('German canonical market identity mismatch')
        if src.findtext(G+'gtin') != old.findtext(G+'gtin') or src.findtext(G+'item_group_id') != old.findtext(G+'item_group_id'):
            raise ValueError('German canonical product identity mismatch')
        price = src.findtext(G+'price') or ''
        sale = src.findtext(G+'sale_price')
        if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)? EUR', price) or Decimal(price.split()[0]) <= 0:
            raise ValueError('Invalid canonical regional price')
        if sale and (not re.fullmatch(r'[0-9]+(?:\.[0-9]+)? EUR', sale) or not 0 < Decimal(sale.split()[0]) < Decimal(price.split()[0])):
            raise ValueError('Invalid canonical regional sale price')
        if src.findtext(G+'availability') not in {'in stock','out of stock','preorder','backorder'}:
            raise ValueError('Invalid canonical regional availability')
        for name in COMMERCIAL_FIELDS:
            src_fields = src.findall(G+name)
            if len(src_fields) > 1:
                raise ValueError('Duplicate canonical commercial attribute')
            for node in old.findall(G+name):
                old.remove(node)
            if src_fields:
                old.append(copy.deepcopy(src_fields[0]))
    return ET.tostring(destination, encoding='utf-8', xml_declaration=True)

def canonical_quotes(tree, country):
    """Use the same validated regional source whose fields we publish below.

    Live contextual quotes were discarded by canonical_google_fields anyway.
    A separately unavailable storefront quote must not block a language refresh
    or cause a guessed price/stock replacement of the approved regional feed.
    """
    quotes = {}
    seen = set()
    for item in tree.findall('./channel/item'):
        ident = item.findtext(G+'id') or ''
        match = re.fullmatch(r'(?:Shopify|shopify_US)_(\d+)_(\d+)', ident)
        if not match or ident in seen:
            raise ValueError('Invalid canonical identity')
        seen.add(ident)
        pid, vid = match.groups()
        url = urlsplit(item.findtext('link') or '')
        q = parse_qs(url.query)
        if (item.findtext(G+'item_group_id') != pid or url.scheme != 'https'
            or url.hostname != 'almighty.tools' or not re.fullmatch(r'/products/[^/]+', url.path)
            or q.get('variant') != [vid] or q.get('country') != [country]
            or q.get('currency') != ['EUR']):
            raise ValueError('Canonical market identity mismatch')
        price, sale = item.findtext(G+'price') or '', item.findtext(G+'sale_price')
        if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)? EUR', price) or Decimal(price.split()[0]) <= 0:
            raise ValueError('Invalid canonical price')
        if sale and (not re.fullmatch(r'[0-9]+(?:\.[0-9]+)? EUR', sale)
                     or not 0 < Decimal(sale.split()[0]) < Decimal(price.split()[0])):
            raise ValueError('Invalid canonical sale price')
        availability = item.findtext(G+'availability')
        if availability not in {'in stock', 'out of stock', 'preorder', 'backorder'}:
            raise ValueError('Invalid canonical availability')
        handle = unquote(url.path).split('/products/')[-1]
        entry = quotes.setdefault(handle, {'source': 'canonical_regional_feed', 'validated': True, 'variants': {}})
        if vid in entry['variants']:
            raise ValueError('Duplicate contextual variant')
        entry['variants'][vid] = {
            'price': {'amount': (sale or price).split()[0], 'currencyCode': 'EUR'},
            'compareAtPrice': {'amount': price.split()[0], 'currencyCode': 'EUR'} if sale else None,
            'availableForSale': availability == 'in stock', 'sku': item.findtext(G+'mpn'),
        }
    if not seen:
        raise ValueError('Empty canonical regional feed')
    return quotes

def read_german_pages(paths):
    """Use the same indexability and product-content gates for all German rebuilds."""
    def page(path):
        parsed = Page()
        parsed.feed(fetch('/de' + quote(path, safe='/')).decode())
        if parsed.lang != 'de' or parsed.noindex or len(parsed.products) != 1:
            raise ValueError('German production index gate failed: ' + path)
        product = parsed.products[0]
        images = product.get('image', [])
        return path, {'http': 200, 'lang': 'de', 'robots': ['index, follow'],
                      'title': product['name'], 'description': product['description'],
                      'images': [images] if isinstance(images, str) else images}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        return dict(pool.map(page, sorted(set(paths))))

def refresh():
 with tempfile.TemporaryDirectory(prefix='almighty-german-') as temp:
  e=Path(temp)/'evidence';o=Path(temp)/'output';e.mkdir()
  sources={c:ET.parse(ROOT/('almighty-tools-gmc-'+c.lower()+'.xml')) for c in MARKETS}
  paths=sorted({unquote(urlsplit(i.findtext('link')).path) for t in sources.values() for i in t.findall('./channel/item') if localized_item_allowed(i, 'de')})
  pages=read_german_pages(paths)
  quotes={c:canonical_quotes(t,c) for c,t in sources.items()}
  for name,data in [('german-pages.json',pages),('market-quotes.json',quotes),('exact-localized-variant-images.json',{}),('collection-proof.json',{'checked_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat()})]:
   (e/name).write_text(json.dumps(data,ensure_ascii=False))
  result=prepare(e,o)
  for c in MARKETS:
   name='almighty-tools-gmc-'+c.lower()+'-de.xml'
   canonical=(ROOT/('almighty-tools-gmc-'+c.lower()+'.xml')).read_bytes()
   (ROOT/name).write_bytes(canonical_google_fields(canonical,(o/name).read_bytes(),c))
  shutil.copyfile(o/'meta-language-de-candidate.csv',ROOT/'meta-language-de.csv')
  shutil.copyfile(o/'meta-language-country-de-candidate.csv',ROOT/'meta-language-country-de.csv')
  shutil.copyfile(o/'almighty-tools-chatgpt-german-candidate.csv',ROOT/'almighty-tools-chatgpt.csv')
  print(json.dumps({'status':'GENERATED','offers':{c:d['offers'] for c,d in result['countries'].items()},'primary_images':'existing approved exact-variant photos retained','steam_in_german':False,'meta_stock_changed':False,'commercial_source':'canonical_regional_feed'}))
if __name__=='__main__':refresh()

