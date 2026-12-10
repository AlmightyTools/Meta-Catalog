"""Fast, local mirror of validated canonical commercial fields; no network reads."""
from pathlib import Path
import xml.etree.ElementTree as ET
from refresh_german_feeds import COMMERCIAL_FIELDS, canonical_google_fields

G = '{http://base.google.com/ns/1.0}'
MARKETS = ('DE', 'AT', 'CH')


def commercial_index(blob):
    return {item.findtext(G + 'id'): tuple(item.findtext(G + field) for field in COMMERCIAL_FIELDS)
            for item in ET.fromstring(blob).findall('./channel/item')}


def sync(root):
    candidates = []
    for country in MARKETS:
        canonical = root / f'almighty-tools-gmc-{country.lower()}.xml'
        localized = root / f'almighty-tools-gmc-{country.lower()}-de.xml'
        before = localized.read_bytes()
        after = canonical_google_fields(canonical.read_bytes(), before, country)
        if commercial_index(before) != commercial_index(after):
            candidates.append((localized, after))
    # All three inputs validated before writing any changes to disposable snapshot.
    for path, data in candidates:
        path.write_bytes(data)
    return len(candidates)


if __name__ == '__main__':
    print(f'Updated {sync(Path(__file__).resolve().parents[1])} German commercial XML files')
