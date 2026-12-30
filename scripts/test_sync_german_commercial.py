import tempfile
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET
from sync_german_commercial import sync, MARKETS, G, COMMERCIAL_FIELDS, RETIRED_HIDDEN


def feed(country, de=False, price='29.95', sale='24.95', availability='in stock', variant='123', image='source.png'):
    prefix = '/de/products/' if de else '/products/'
    text = f"""<rss xmlns:g='http://base.google.com/ns/1.0'><channel><title>Feed</title><description>Catalog</description><item><g:id>Shopify_456_{variant}</g:id><g:item_group_id>456</g:item_group_id><g:gtin>1234567890123</g:gtin><title>{'Deutsch' if de else 'English'}</title><link>https://almighty.tools{prefix}test?country={country}&amp;currency=EUR&amp;variant={variant}</link><g:price>{price} EUR</g:price><g:sale_price>{sale} EUR</g:sale_price><g:availability>{availability}</g:availability><g:multipack>2</g:multipack><g:image_link>{image}</g:image_link></item></channel></rss>"""
    return text.encode()


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for c in MARKETS:
            (self.root / f'almighty-tools-gmc-{c.lower()}.xml').write_bytes(feed(c))
            (self.root / f'almighty-tools-gmc-{c.lower()}-de.xml').write_bytes(feed(c, True, price='39.95', sale='34.95', availability='out of stock', image='approved.png'))

    def localized(self, country):
        return self.root / f'almighty-tools-gmc-{country.lower()}-de.xml'

    def append_offer(self, country, ident, de=False):
        path = self.localized(country) if de else self.root / f'almighty-tools-gmc-{country.lower()}.xml'
        tree = ET.fromstring(path.read_bytes())
        _, product, variant = ident.split('_')
        item = ET.fromstring(feed(country, de, variant=variant)).find('./channel/item')
        item.find(G+'id').text = ident
        item.find(G+'item_group_id').text = product
        tree.find('channel').append(item)
        path.write_bytes(ET.tostring(tree))

    def test_mirror_only_commercial_fields_and_noop(self):
        def other(blob):
            n = ET.fromstring(blob).find('./channel/item')
            return {x.tag: x.text for x in n if x.tag not in {G + f for f in COMMERCIAL_FIELDS}}
        before = {c: other(self.localized(c).read_bytes()) for c in MARKETS}
        self.assertEqual(sync(self.root), 3)
        for c in MARKETS:
            blob = self.localized(c).read_bytes()
            self.assertEqual(other(blob), before[c])
            n = ET.fromstring(blob).find('./channel/item')
            self.assertEqual(n.findtext(G+'price'), '29.95 EUR')
            self.assertEqual(n.findtext(G+'sale_price'), '24.95 EUR')
            self.assertEqual(n.findtext(G+'availability'), 'in stock')
        saved = {c: self.localized(c).read_bytes() for c in MARKETS}
        self.assertEqual(sync(self.root), 0)
        self.assertEqual(saved, {c: self.localized(c).read_bytes() for c in MARKETS})

    def test_exact_english_only_offers_do_not_block_commercial_sync(self):
        for c in MARKETS:
            path = self.root / f"almighty-tools-gmc-{c.lower()}.xml"
            tree = ET.fromstring(path.read_bytes())
            for variant in ("68573546283304", "68800813662504"):
                item = ET.fromstring(feed(c, variant=variant)).find("./channel/item")
                item.find(G + "id").text = f"Shopify_15560469676328_{variant}"
                item.find(G + "item_group_id").text = "15560469676328"
                item.find("link").text = item.findtext("link").replace("/products/test?", "/products/steamreach?")
                tree.find("channel").append(item)
            path.write_bytes(ET.tostring(tree))
        sources = {c: (self.root / f"almighty-tools-gmc-{c.lower()}.xml").read_bytes() for c in MARKETS}
        self.assertEqual(sync(self.root), 3)
        for c in MARKETS:
            self.assertEqual(len(ET.fromstring(self.localized(c).read_bytes()).findall("./channel/item")), 1)
            self.assertEqual((self.root / f"almighty-tools-gmc-{c.lower()}.xml").read_bytes(), sources[c])
        self.assertEqual(sync(self.root), 0)

    def test_mismatch_rejects_entire_batch(self):
        (self.root / 'almighty-tools-gmc-ch.xml').write_bytes(feed('CH', variant='999'))
        before = {c: self.localized(c).read_bytes() for c in MARKETS}
        with self.assertRaises(ValueError):
            sync(self.root)
        self.assertEqual(before, {c: self.localized(c).read_bytes() for c in MARKETS})

    def test_approved_hidden_retirement_preserves_public_siblings_and_handles_partial_publish(self):
        for country in MARKETS:
            for hidden, public in RETIRED_HIDDEN.items():
                self.append_offer(country, public)
                self.append_offer(country, public, de=True)
                self.append_offer(country, hidden, de=True)
                if country != 'DE':  # canonical sources are published one market at a time
                    self.append_offer(country, hidden)
        def unexpected_network(_):
            self.fail('Approved exact removals must not fetch localized pages')
        self.assertEqual(sync(self.root, unexpected_network), 3)
        for country in MARKETS:
            ids = {item.findtext(G+'id') for item in ET.fromstring(self.localized(country).read_bytes()).findall('./channel/item')}
            self.assertTrue(set(RETIRED_HIDDEN.values()) <= ids)
            self.assertEqual(set(RETIRED_HIDDEN) & ids, set() if country == 'DE' else set(RETIRED_HIDDEN))
            self.assertIn('Shopify_456_123', ids)
        self.assertEqual(sync(self.root, unexpected_network), 0)

    def test_retirement_requires_pinned_public_sibling(self):
        hidden = next(iter(RETIRED_HIDDEN))
        self.append_offer('DE', hidden, de=True)
        before = {c: self.localized(c).read_bytes() for c in MARKETS}
        with self.assertRaisesRegex(ValueError, 'Unexpected German offer removal'):
            sync(self.root)
        self.assertEqual(before, {c: self.localized(c).read_bytes() for c in MARKETS})

    def test_whole_product_retirement_requires_fresh_market_unavailability(self):
        ids = ('Shopify_9793270153512_50625292828968', 'Shopify_9793270153512_50625292861736')
        for country in MARKETS:
            for ident in ids:
                self.append_offer(country, ident, de=True)
            tree = ET.fromstring(self.localized(country).read_bytes())
            for item in tree.findall('./channel/item'):
                if item.findtext(G+'id') in ids:
                    item.find('link').text = item.findtext('link').replace('/products/test?', '/products/the-almighty-carabiner?')
            self.localized(country).write_bytes(ET.tostring(tree))
        now = 1000000
        def snapshot(country):
            return {'country': country, 'revision': 'a'*64, 'quotes': {'the-almighty-carabiner': {
                'status': 404, 'quotedAt': now-1000, 'expiresAt': now+1000,
                'data': {'error': 'Product unavailable in this country'}}}}
        before = {c: self.localized(c).read_bytes() for c in MARKETS}
        for change in ({'status': 503}, {'expiresAt': now}, {'data': {'error': 'timeout'}}, {'status': 200}):
            def invalid(country):
                row = snapshot(country)
                if country == 'CH': row['quotes']['the-almighty-carabiner'].update(change)
                return row
            with self.assertRaisesRegex(ValueError, 'Unexpected German offer removal'):
                sync(self.root, snapshot_reader=invalid, now_ms=now)
            self.assertEqual(before, {c: self.localized(c).read_bytes() for c in MARKETS})
        requested = []
        def verified(country):
            requested.append(country)
            return snapshot(country)
        self.assertEqual(sync(self.root, snapshot_reader=verified, now_ms=now), 3)
        self.assertEqual(requested, list(MARKETS))
        for country in MARKETS:
            self.assertEqual([i.findtext(G+'id') for i in ET.fromstring(self.localized(country).read_bytes()).findall('./channel/item')], ['Shopify_456_123'])
        self.assertEqual(sync(self.root, snapshot_reader=lambda _: self.fail('Already reconciled'), now_ms=now), 0)

    def test_verified_new_offer_preserves_existing_localization(self):
        self.append_offer('DE', 'Shopify_456_999')
        calls = []
        def pages(paths):
            calls.append(paths)
            return {'/products/test': {'http': 200, 'lang': 'de', 'title': 'Neuer Artikel',
                                       'description': 'Verifizierter Text', 'images': ['approved.png']}}
        self.assertEqual(sync(self.root, pages), 3)
        self.assertEqual(calls, [{'/products/test'}])
        items = {i.findtext(G+'id'): i for i in ET.fromstring(self.localized('DE').read_bytes()).findall('./channel/item')}
        self.assertEqual(items['Shopify_456_123'].findtext('title'), 'Deutsch')
        self.assertEqual(items['Shopify_456_123'].findtext(G+'image_link'), 'approved.png')
        self.assertEqual(items['Shopify_456_999'].findtext('title'), 'Neuer Artikel')
        self.assertEqual(items['Shopify_456_999'].findtext(G+'price'), '29.95 EUR')
        self.assertEqual(items['Shopify_456_999'].findtext(G+'availability'), 'in stock')
        self.assertEqual(sync(self.root, lambda _: self.fail('Confirmed offer must not require another page read')), 0)

    def test_unverified_new_offer_keeps_all_three_prior_files(self):
        self.append_offer('CH', 'Shopify_456_999')
        before = {c: self.localized(c).read_bytes() for c in MARKETS}
        def unverified(_):
            return {'/products/test': {'http': 200, 'lang': 'en', 'title': 'Not German', 'description': 'English', 'images': ['a.png']}}
        with self.assertRaisesRegex(ValueError, 'Unverified German product content'):
            sync(self.root, unverified)
        self.assertEqual(before, {c: self.localized(c).read_bytes() for c in MARKETS})


if __name__ == '__main__':
    unittest.main()
