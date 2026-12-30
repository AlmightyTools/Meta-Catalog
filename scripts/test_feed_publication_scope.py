import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET
from feed_publication_scope import localized_product_allowed, localized_item_allowed, regional_steam_item_allowed
from prepare_german_feeds import build_country
from build_chatgpt_feed import localized_source
from refresh_chatgpt_qatar import refresh as refresh_qatar, fetch as fetch_qatar


class PublicationScopeTests(unittest.TestCase):
    def item(self, pid='15560469676328', handle='steamreach', vid='68573546283304'):
        return ET.fromstring(f'<item xmlns:g="http://base.google.com/ns/1.0"><g:id>Shopify_{pid}_{vid}</g:id><g:item_group_id>{pid}</g:item_group_id><link>https://almighty.tools/products/{handle}?variant={vid}&amp;country=DE</link></item>')

    def test_exact_english_only_decision_does_not_filter_other_products(self):
        for language in ('en', 'es', 'fr', 'de'):
            for handle in ('steamreach', 'the-almighty-pro-cleaner'):
                self.assertEqual(localized_product_allowed('15560469676328', handle, language), language == 'en')
            self.assertTrue(localized_product_allowed('9700229054760', 'the-almighty-airbuddy', language))
            self.assertTrue(localized_product_allowed('42', 'untranslated-other-product', language))

    def test_identity_mismatch_fails_closed(self):
        for pid, handle in [('42', 'steamreach'), ('42', 'the-almighty-pro-cleaner'), ('15560469676328', 'another-product')]:
            with self.assertRaisesRegex(ValueError, 'identity mismatch'):
                localized_product_allowed(pid, handle, 'de')

    def test_qatar_source_omits_only_regionally_unavailable_steam(self):
        steam = self.item('10180583522600', 'the-almighty-steam-cleaner', '51523663364392')
        self.assertFalse(regional_steam_item_allowed(steam, 'QA'))
        self.assertTrue(regional_steam_item_allowed(steam, 'US'))
        self.assertTrue(regional_steam_item_allowed(steam, 'MX'))
        g = '{http://base.google.com/ns/1.0}'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'scripts').mkdir()
            tree = ET.fromstring('<rss><channel/></rss>')
            channel = tree.find('channel')
            channel.append(steam)
            prices = {}
            for index in range(100):
                vid = str(10000000000000 + index)
                item = self.item('12345678901234', 'ordinary-product', vid)
                ET.SubElement(item, g+'price').text = '12.00 USD'
                ET.SubElement(item, g+'availability').text = 'in stock'
                channel.append(item)
                prices[vid] = ('ordinary-product', {'price':{'amount':'42.00','currencyCode':'QAR'}, 'availableForSale':index != 0})
            (root/'almighty-tools-gmc-us.xml').write_bytes(ET.tostring(tree))
            revision = ('current', {'ordinary-product':1000})
            with patch('refresh_chatgpt_qatar.ROOT',root), patch('refresh_chatgpt_qatar.read_revision',return_value=revision), patch('refresh_chatgpt_qatar.fetch',return_value=prices) as fetch:
                refresh_qatar()
            fetch.assert_called_once_with(['ordinary-product'], revision[1])
            result = ET.parse(root/'scripts/chatgpt-qatar.xml').findall('./channel/item')
            self.assertEqual(len(result),100)
            self.assertEqual(result[0].findtext(g+'availability'),'out of stock')
            self.assertEqual(result[1].findtext(g+'price'),'42.00 QAR')
            self.assertTrue(all(item.findtext(g+'item_group_id')=='12345678901234' for item in result))
            # A changed revision must leave the prior file byte-for-byte intact.
            target = root/'scripts/chatgpt-qatar.xml'
            before = target.read_bytes()
            with patch('refresh_chatgpt_qatar.ROOT',root), patch('refresh_chatgpt_qatar.read_revision',side_effect=[revision, ('new',revision[1])]), patch('refresh_chatgpt_qatar.fetch',return_value=prices):
                with self.assertRaisesRegex(ValueError, 'revision changed'):
                    refresh_qatar()
            self.assertEqual(target.read_bytes(), before)

    def test_qatar_market_batch_rejects_stale_fallback_and_wrong_currency(self):
        import copy
        good = {'country':'QA','quotes':[{'handle':'ordinary-product','status':200,'state':'stored',
            'quotedAt':1000,'expiresAt':86401000,'data':{'country':'QA','product':{'handle':'ordinary-product',
            'variants':{'pageInfo':{'hasNextPage':False},'nodes':[{'id':'gid://shopify/ProductVariant/123',
            'availableForSale':True,'price':{'amount':'42.00','currencyCode':'QAR'}}]}}}}]}
        with patch('refresh_chatgpt_qatar.time.time',return_value=2), patch('refresh_chatgpt_qatar.read_market',return_value=good):
            self.assertEqual(fetch_qatar(['ordinary-product'], {'ordinary-product':1000})['123'][1]['price']['amount'],'42.00')
        invalid = [lambda q:q.update(state='fallback'), lambda q:q.update(quotedAt=999),
                   lambda q:q.update(expiresAt=1999), lambda q:q['data'].update(country='US'),
                   lambda q:q['data']['product']['variants']['nodes'][0]['price'].update(currencyCode='USD'),
                   lambda q:q['data']['product']['variants']['pageInfo'].update(hasNextPage=True)]
        for alter in invalid:
            fixture = copy.deepcopy(good)
            alter(fixture['quotes'][0])
            with patch('refresh_chatgpt_qatar.time.time',return_value=2), patch('refresh_chatgpt_qatar.read_market',return_value=fixture):
                with self.assertRaises(ValueError):
                    fetch_qatar(['ordinary-product'], {'ordinary-product':1000})

    def test_german_build_excludes_steamreach_without_requesting_missing_copy(self):
        raw=b'<rss><channel><title>English</title><description>English</description></channel></rss>'
        tree=ET.fromstring(raw); tree.find('channel').append(self.item(handle='the-almighty-pro-cleaner'))
        out, excluded, _ = build_country(ET.tostring(tree), 'DE', {}, {})
        self.assertEqual(ET.fromstring(out).findall('./channel/item'), [])
        self.assertIn('English-only', excluded[0]['reason'])

    def test_german_chatgpt_filters_only_approved_product_before_copy_lookup(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); (root/'scripts').mkdir()
            tree=ET.fromstring('<rss><channel/></rss>'); channel=tree.find('channel')
            channel.append(self.item(handle='the-almighty-pro-cleaner')); channel.append(self.item('9700229054760', 'the-almighty-airbuddy', '50362357154088'))
            (root/'almighty-tools-gmc-de.xml').write_bytes(ET.tostring(tree))
            (root/'scripts/chatgpt-german-copy.json').write_text('{"/products/the-almighty-airbuddy":{"title":"AirBuddy","description":"Deutsch"}}')
            with patch('build_chatgpt_feed.ROOT', root):
                out=ET.fromstring(localized_source('DE', 'de'))
                self.assertEqual(len(out.findall('./channel/item')), 1)
                self.assertIn('airbuddy', out.findtext('./channel/item/link'))
                english=ET.fromstring(localized_source('DE', 'en'))
                self.assertEqual(len(english.findall('./channel/item')), 2)
                default_english=ET.fromstring(localized_source('DE', None))
                self.assertEqual(len(default_english.findall('./channel/item')), 2)
                (root/'scripts/chatgpt-german-copy.json').write_text('{}')
                with self.assertRaises(KeyError):
                    localized_source('DE', 'de')


if __name__ == '__main__':
    unittest.main()
