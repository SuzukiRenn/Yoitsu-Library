"""Merge Novelia wenku directory exports and filter out works already present in the catalog.

Outputs a clean pending queue JSON that can be imported directly into the
Novelia Chrome extension's detail-metadata mode.
"""
import argparse
import json
from pathlib import Path
import re
import sqlite3
import unicodedata

OBJECT_ID = re.compile(r'^[a-f0-9]{24}$')
DIRTY_KEYWORDS = ('重复，待删除', '重复,待删除', '待删除', '测试条目')


def normalize_title(text):
    normalized = unicodedata.normalize('NFKC', text or '').lower()
    return ''.join(ch for ch in normalized if ch.isalnum())


def load_existing_titles(db_path):
    db = Path(db_path)
    if not db.is_file():
        raise SystemExit(f'找不到参考书库文件：{db}')
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    titles = set()
    try:
        work_count = con.execute('SELECT COUNT(*) FROM booklist_work').fetchone()[0]
        for row in con.execute(
            'SELECT original_submitted_title, wenku8_title, title_override FROM booklist_work'
        ):
            for value in row:
                key = normalize_title(value)
                if key:
                    titles.add(key)
        for (alias,) in con.execute('SELECT alias FROM booklist_workalias WHERE archived_at IS NULL'):
            key = normalize_title(alias)
            if key:
                titles.add(key)
    finally:
        con.close()
    return work_count, titles


def load_fetched_ids(paths):
    done = set()
    for path in paths:
        doc = json.loads(Path(path).read_text(encoding='utf-8'))
        for row in doc.get('items', []):
            item_id = row.get('id')
            if isinstance(item_id, str) and OBJECT_ID.fullmatch(item_id):
                done.add(item_id)
    return done


def prepare_queue(directory_files, db_path, output_path, detail_files=()):
    work_count, existing_titles = load_existing_titles(db_path)
    fetched_ids = load_fetched_ids(detail_files)

    merged = {}
    raw_total = 0
    pages_by_file = []
    for path in sorted(Path(p) for p in directory_files):
        doc = json.loads(path.read_text(encoding='utf-8'))
        items = doc.get('items', [])
        raw_total += len(items)
        page_nums = [p.get('page') for p in doc.get('pages', []) if isinstance(p.get('page'), int)]
        pages_by_file.append({
            'file': path.name,
            'level': doc.get('level'),
            'page_range': [min(page_nums), max(page_nums)] if page_nums else None,
            'items': len(items),
        })
        for item in items:
            item_id = item.get('id')
            if not isinstance(item_id, str) or not OBJECT_ID.fullmatch(item_id):
                continue
            if item_id not in merged:
                merged[item_id] = {
                    'id': item_id,
                    'url': f'https://n.novelia.cc/wenku/{item_id}',
                    'title': (item.get('title') or '').strip(),
                    'cover_url': item.get('cover_url') or None,
                    'level': item.get('level') or doc.get('level') or None,
                }

    pending = []
    skipped_existing = []
    skipped_dirty = []
    skipped_fetched = []
    for item_id, item in merged.items():
        title = item['title']
        if item_id in fetched_ids:
            skipped_fetched.append(item_id)
            continue
        if not title or any(k in title for k in DIRTY_KEYWORDS):
            skipped_dirty.append({'id': item_id, 'title': title})
            continue
        if normalize_title(title) in existing_titles:
            skipped_existing.append({'id': item_id, 'title': title})
            continue
        pending.append(item)

    result = {
        'schema_version': 1,
        'source': 'novelia-wenku-pending-queue',
        'catalog_reference_works': work_count,
        'summary': {
            'directory_files': len(pages_by_file),
            'raw_entries': raw_total,
            'unique_entries': len(merged),
            'skipped_existing_title': len(skipped_existing),
            'skipped_dirty': len(skipped_dirty),
            'skipped_already_fetched': len(skipped_fetched),
            'pending_count': len(pending),
        },
        'files': pages_by_file,
        'items': pending,
    }
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--downloads-dir', type=Path, default=Path(r'f:\Files\Download'))
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()

    dir_files = sorted(args.downloads_dir.glob('novelia-wenku-directory-*.json'))
    if not dir_files:
        raise SystemExit(f'在 {args.downloads_dir} 未找到 novelia-wenku-directory-*.json')
    detail_files = sorted(args.downloads_dir.glob('novelia-wenku-details-*.json'))
    result = prepare_queue(dir_files, args.db, args.output, detail_files)
    print(json.dumps({
        'output': str(args.output),
        'summary': result['summary'],
        'files': result['files'],
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
