"""Exact product/language publication decisions, separate from stock gates."""
from urllib.parse import unquote, urlsplit

G = '{http://base.google.com/ns/1.0}'
STEAMREACH_ID = '15560469676328'
STEAMREACH_HANDLES = frozenset({'steamreach', 'the-almighty-pro-cleaner'})
STEAM_CLEANER_ID = '10180583522600'
STEAM_VARIANTS = {
    **dict.fromkeys(('US', 'CA', 'MX', 'CO'), '51523663364392'),
    **dict.fromkeys(('AU', 'NZ'), '68258444476712'),
    **dict.fromkeys(('AT', 'BE', 'DE', 'ES', 'FI', 'FR', 'GR', 'NL', 'NO', 'PT', 'SE'), '68258444509480'),
}


def regional_steam_item_allowed(item, country):
    """Match the owner-approved storefront plug/market routing for Steam Cleaner."""
    if item.findtext(G+'item_group_id') != STEAM_CLEANER_ID:
        return True
    variant = STEAM_VARIANTS.get(country)
    return bool(variant and item.findtext(G+'id') == f'Shopify_{STEAM_CLEANER_ID}_{variant}')


def localized_product_allowed(product_id, handle, language):
    # Storefront PR 965 deliberately launched only English. Never generalize
    # this exception to products with accidentally missing translations.
    # Keep both verified handles during transition of cached English files.
    product_id = str(product_id).split('/')[-1]
    matched = product_id == STEAMREACH_ID or handle in STEAMREACH_HANDLES
    if matched and (product_id != STEAMREACH_ID or handle not in STEAMREACH_HANDLES):
        raise ValueError('English-only product identity mismatch')
    return not matched or language == 'en'


def localized_item_allowed(item, language):
    path = unquote(urlsplit(item.findtext('link') or '').path)
    handle = path.split('/products/')[-1]
    return localized_product_allowed(item.findtext(G+'item_group_id'), handle, language)
