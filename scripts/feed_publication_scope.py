"""Exact product/language publication decisions, separate from stock gates."""
from urllib.parse import unquote, urlsplit

G = '{http://base.google.com/ns/1.0}'
STEAMREACH_ID = '15560469676328'
STEAMREACH_HANDLE = 'steamreach'


def localized_product_allowed(product_id, handle, language):
    # Storefront PR 965 deliberately launched only English. Never generalize
    # this exception to products with accidentally missing translations.
    product_id = str(product_id).split('/')[-1]
    matched = product_id == STEAMREACH_ID or handle == STEAMREACH_HANDLE
    if matched and (product_id != STEAMREACH_ID or handle != STEAMREACH_HANDLE):
        raise ValueError('English-only product identity mismatch')
    return not matched or language == 'en'


def localized_item_allowed(item, language):
    path = unquote(urlsplit(item.findtext('link') or '').path)
    handle = path.split('/products/')[-1]
    return localized_product_allowed(item.findtext(G+'item_group_id'), handle, language)
