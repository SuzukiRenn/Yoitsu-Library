"""Build a SHA256-verified catalog increment manifest from verified Novelia details."""
import argparse
import hashlib
import json
from pathlib import Path
import unicodedata

SKIP_TAGS = {'男主视角', '女主视角', 'TS视角', '漫画化', '动画化', '衍生作',
             'kakuyomu', 'syosetu', 'other', 'novelpia', '游戏剧本', 'seednovel',
             'webnovel', 'pixiv', '日本轻小说', '病矫'}

IMPRINT_MAP = [
    ('電撃', '电击文库'),
    ('MF文庫J', 'MF文库J'),
    ('GA文庫', 'GA文库'),
    ('GAノベル', 'GA文库'),
    ('HJ文庫', 'HJ文库'),
    ('ＨＪノベルス', 'HJ文库'),
    ('HJノベルス', 'HJ文库'),
    ('ファミ通文庫', 'Fami通文库'),
    ('ファンタジア文庫', '富士见文库'),
    ('角川スニーカー文庫', '角川文库'),
    ('カドカワBOOKS', '角川文库'),
    ('角川ビーンズ文庫', '角川文库'),
    ('角川文庫', '角川文库'),
    ('講談社', '讲谈社'),
    ('小学館', '小学馆'),
    ('ガガガ文庫', '小学馆'),
    ('集英社', '集英社'),
    ('ダッシュエックス文庫', '集英社'),
    ('一迅社', '一迅社'),
]


def clean_display(text):
    # Preserve native Chinese punctuation (，。！？～) via NFC while collapsing whitespace.
    return ' '.join(unicodedata.normalize('NFC', str(text or '')).split())


def search_key(value):
    return ''.join(
        c for c in unicodedata.normalize('NFKC', value).casefold()
        if not c.isspace() and not unicodedata.category(c).startswith(('P', 'Z'))
    )


def map_publisher_category(publishers):
    joined = ' / '.join(str(p or '') for p in (publishers or []))
    for token, cat in IMPRINT_MAP:
        if token in joined:
            return cat
    return '其他文库'


def build_manifest(items):
    works = []
    seen = set()
    for it in items:
        nid = str(it.get('id') or '').strip()
        if not nid or nid in seen:
            continue
        title = clean_display(it.get('title', ''))[:300]
        if not title:
            continue
        seen.add(nid)
        authors = [clean_display(a) for a in (it.get('authors') or []) if clean_display(a)]
        author_str = ' / '.join(authors)[:300]
        desc = unicodedata.normalize('NFC', str(it.get('description') or '')).strip()[:10000]
        cover = str(it.get('cover_url') or '').strip()
        publishers = [clean_display(p) for p in (it.get('publishers') or []) if clean_display(p) and p != '未知文库']
        illustrators = [clean_display(p) for p in (it.get('illustrators') or []) if clean_display(p)]
        pub_cat = map_publisher_category(publishers)
        tags = []
        for raw_tag in (it.get('tags') or []):
            t = clean_display(raw_tag)
            if t and t not in SKIP_TAGS and t not in tags:
                tags.append(t)
        orig = clean_display(it.get('original_title', ''))[:300]
        aliases = []
        if orig and orig != title:
            aliases.append({'alias': orig, 'normalized_alias': search_key(orig)[:300]})
        works.append({
            'fields': {
                'original_submitted_title': title,
                'title_override': title,
                'title_overridden': True,
                'author_override': author_str,
                'author_overridden': bool(author_str),
                'description_override': desc,
                'description_overridden': bool(desc),
                'cover_url_override': cover,
                'cover_url_overridden': bool(cover),
            },
            'source_metadata': {
                'source_provider': 'novelia',
                'novelia_id': nid,
                'novelia_url': str(it.get('url') or f'https://n.novelia.cc/wenku/{nid}').strip(),
                'edition': 'book',
                'publisher_category': pub_cat,
                'publishers': publishers,
                'illustrators': illustrators,
                'last_updated': str(it.get('latest_published_at') or '').strip(),
                'approved_tags': tags,
            },
            'aliases': aliases,
            'tags': tags,
        })
    return {'format': 1, 'count': len(works), 'works': works}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    raw = json.loads(args.input.read_text(encoding='utf-8'))
    items = raw['items'] if isinstance(raw, dict) else raw
    doc = build_manifest(items)
    payload = (json.dumps(doc, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    print(json.dumps({'output': str(args.output), 'count': doc['count'], 'sha256': digest}, ensure_ascii=False))


if __name__ == '__main__':
    main()
