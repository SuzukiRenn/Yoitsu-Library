"""Personal bookshelf with reading status, private custom entries, and opt-in public visibility."""
import re
import secrets
import unicodedata
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, HttpResponse, HttpResponseRedirect, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache

from . import accounts, catalog, cover_cache, rankings, services
from .catalog_views import page, parameters
from .list_pagination import navigation
from .models import Account, Favorite
from .navigation import login_url
from .protocol import pagination
from .recent_views import require_owner
from .views import endpoint, error as json_error

STATUSES = ('want', 'reading', 'done')
STATUS_LABELS = {'want': '待读', 'reading': '在读', 'done': '读完'}
STATUS_RANK = {'want': 0, 'reading': 1, 'done': 2}
CUSTOM_TARGET = re.compile(r'^c:([1-9][0-9]{0,18})$')
PRIVATE_COVER_NAME = re.compile(r'^[0-9a-f]{32}\.(?:jpg|png)$')
PRIVATE_COVER_MAX_BYTES = 28 * 1024
PRIVATE_COVER_MIN_DIM = 40
PRIVATE_COVER_MAX_DIM = 800
SPACE_RUN = re.compile(r'\s+')


def private_cover_root():
    return Path(settings.DATA_DIR) / 'private_covers'


def private_cover_url(name):
    if name and PRIVATE_COVER_NAME.fullmatch(name):
        return f'/api/v1/account/favorites/covers/{name}'
    return None


def cleanup_private_cover(name):
    if not name or not PRIVATE_COVER_NAME.fullmatch(name):
        return
    if Favorite.objects.filter(custom_cover=name).exists():
        return
    path = private_cover_root() / name
    try:
        if not path.is_symlink() and path.is_file():
            path.unlink()
    except OSError:
        pass


def store_private_cover(raw, content_type):
    if not 0 < len(raw) <= PRIVATE_COVER_MAX_BYTES:
        raise services.DomainError('cover_too_large', '封面大小须在 28 KB 以内', 400)
    if content_type in ('image/jpeg', 'image/jpg'):
        ext, media_type = 'jpg', 'image/jpeg'
    elif content_type == 'image/png':
        ext, media_type = 'png', 'image/png'
    else:
        raise services.DomainError('invalid_cover_type', '仅支持 JPG 或 PNG 封面图片', 400)
    try:
        dims = cover_cache.validate_image(raw, ext, media_type)
    except ValueError:
        raise services.DomainError('invalid_cover_file', '图片格式无效或已损坏，请换一张 JPG/PNG 图片', 400)
    if not (PRIVATE_COVER_MIN_DIM <= dims['width'] <= PRIVATE_COVER_MAX_DIM
            and PRIVATE_COVER_MIN_DIM <= dims['height'] <= PRIVATE_COVER_MAX_DIM):
        raise services.DomainError(
            'invalid_cover_dimensions',
            f'封面尺寸须在 {PRIVATE_COVER_MIN_DIM}–{PRIVATE_COVER_MAX_DIM} 像素之间',
            400,
        )
    root = private_cover_root()
    root.mkdir(parents=True, exist_ok=True)
    if root.is_symlink():
        raise services.DomainError('storage_error', '封面目录不可用', 500)
    name = f'{secrets.token_hex(16)}.{ext}'
    cover_cache.atomic_file(root / name, raw)
    return name


def clean_status(value, default=None):
    if value is None and default is not None:
        return default
    if value not in STATUSES:
        raise services.DomainError('invalid_status', '阅读状态无效')
    return value


def clean_custom_text(value, label, limit, required=False):
    normalized = SPACE_RUN.sub(' ', unicodedata.normalize('NFC', value.strip()))
    if any(unicodedata.category(ch).startswith('C') for ch in normalized):
        raise services.DomainError('invalid_text', f'{label}不能包含控制字符')
    if required and not normalized:
        raise services.DomainError('missing_text', f'请填写{label}')
    if len(normalized) > limit:
        raise services.DomainError('text_too_long', f'{label}最多 {limit} 字')
    return normalized


def rank_target(key, bindings):
    if key not in rankings.dataset()['works']:
        return None
    if key not in bindings:
        return 'r:' + key
    work = rankings.visible_binding(bindings[key])
    return 'w:' + str(work.pk) if work else None


def collection(account, bindings=None, include_custom=True):
    """Group visible shelf items for an account, honoring manual order then newest-first."""
    saved = list(Favorite.objects.filter(account=account).select_related('work').order_by('position', '-id'))
    groups = {}
    for entry in saved:
        if entry.work_id:
            work = rankings.visible_binding(entry.work)
            key = f'w:{work.pk}' if work else None
        elif entry.ranking_key:
            if bindings is None:
                bindings = rankings.catalog_bindings()
            key = rank_target(entry.ranking_key, bindings)
        elif include_custom and entry.custom_title:
            key = f'c:{entry.pk}'
        else:
            key = None
        if not key:
            continue
        group = groups.get(key)
        if group is None:
            groups[key] = {'pks': [entry.pk], 'status': entry.status, 'entry': entry}
        else:
            group['pks'].append(entry.pk)
            if STATUS_RANK.get(entry.status, 0) > STATUS_RANK.get(group['status'], 0):
                group['status'] = entry.status
    return groups


def resolve_catalog_or_ranking_target(raw_target):
    bindings = None
    if raw_target.startswith('r:') and len(raw_target) == 26:
        bindings = rankings.catalog_bindings()
        return rank_target(raw_target[2:], bindings), bindings
    if raw_target.startswith('w:') and raw_target[2:].isascii() and raw_target[2:].isdecimal() and len(raw_target) <= 20:
        work = catalog.visible_works().filter(pk=int(raw_target[2:])).first()
        return (f'w:{work.pk}' if work else None), bindings
    return None, bindings


def resolve_any_target(owner, raw_target):
    match = CUSTOM_TARGET.fullmatch(raw_target)
    if match:
        pk = int(match.group(1))
        entry = Favorite.objects.filter(pk=pk, account=owner, work__isnull=True, ranking_key='').exclude(custom_title='').first()
        if entry is None:
            raise services.DomainError('not_found', '书架条目不存在', 404)
        return f'c:{entry.pk}', [entry.pk]
    target, bindings = resolve_catalog_or_ranking_target(raw_target)
    if not target:
        raise services.DomainError('not_found', '作品暂不可操作', 404)
    group = collection(owner, bindings, include_custom=False).get(target)
    if not group:
        raise services.DomainError('not_found', '该作品不在你的书架中', 404)
    return target, group['pks']


def build_shelf_page(account, status_filter='all', page_raw='1', return_url='/account/shelf/', page_url_builder=None, include_custom=True):
    if status_filter not in ('all', 'want', 'reading', 'done'):
        raise ValidationError('书架筛选状态无效')
    offset, size = pagination(page_raw, 20)
    groups = collection(account, include_custom=include_custom)
    all_keys = list(groups)
    want_keys = [k for k in all_keys if groups[k]['status'] == 'want']
    reading_keys = [k for k in all_keys if groups[k]['status'] == 'reading']
    done_keys = [k for k in all_keys if groups[k]['status'] == 'done']
    buckets = {'all': all_keys, 'want': want_keys, 'reading': reading_keys, 'done': done_keys}
    filtered_keys = buckets[status_filter]
    total = len(filtered_keys)
    page_keys = filtered_keys[offset:offset + size]

    works = catalog.visible_works().in_bulk([int(k[2:]) for k in page_keys if k.startswith('w:')])
    manuals = catalog.manual_display_metadata(list(works.values()))
    entries = []
    for target in page_keys:
        group = groups[target]
        status = group['status']
        if target.startswith('w:'):
            work = works.get(int(target[2:]))
            if not work:
                continue
            title, author, _ = catalog.display_text(work, manuals.get(work.pk))
            cover = catalog.display_cover(work)
            edition = catalog.edition_info(work.source_metadata)
            url = f'/works/{work.pk}/?' + urlencode({'from': return_url})
            entries.append({
                'target': target, 'kind': 'work', 'title': title, 'author': author,
                'cover_url': cover, 'url': url, 'status': status, 'status_label': STATUS_LABELS[status],
                'is_web': edition.get('is_web', False), 'edition_label': edition.get('edition_label', ''),
            })
        elif target.startswith('r:'):
            key = target[2:]
            record = rankings.dataset()['works'][key]
            entries.append({
                'target': target, 'kind': 'ranking', 'title': record['title'], 'author': record['author'],
                'cover_url': record['cover'], 'url': '/rankings/#book-' + key,
                'status': status, 'status_label': STATUS_LABELS[status], 'is_web': False, 'edition_label': '',
            })
        else:
            row = group['entry']
            entries.append({
                'target': target, 'kind': 'custom', 'title': row.custom_title, 'author': row.custom_author,
                'cover_url': private_cover_url(row.custom_cover), 'has_custom_cover': bool(row.custom_cover),
                'url': None, 'status': status, 'status_label': STATUS_LABELS[status],
                'is_web': False, 'edition_label': '',
            })

    builder = page_url_builder or (lambda number: '?' + urlencode({'status': status_filter, 'page': number}))
    paging_state = {'page': offset // size + 1, 'page_size': size, 'total': total}
    return {
        'entries': entries,
        'status_filter': status_filter,
        'total_count': len(all_keys),
        'want_count': len(want_keys),
        'reading_count': len(reading_keys),
        'done_count': len(done_keys),
        'total': total,
        'paging': navigation(paging_state, builder),
    }


@never_cache
@endpoint('GET')
def state(request, data):
    owner = accounts.require(request)
    groups = collection(owner, include_custom=False)
    return JsonResponse({
        'account': owner.pk,
        'targets': list(groups),
        'statuses': {key: group['status'] for key, group in groups.items()},
    })


@never_cache
@endpoint('POST', fields={'account_id': int, 'target': str, 'saved': bool}, optional_fields={'status': str})
@transaction.atomic
def save(request, data):
    owner = require_owner(request, data)
    services.rate_limit('private_favorites', str(owner.pk), 120, 60)
    target, bindings = resolve_catalog_or_ranking_target(data['target'])
    if not target:
        raise services.DomainError('not_found', '作品暂不可收藏', 404)
    requested_status = clean_status(data.get('status'), default='want') if 'status' in data else None
    existing = collection(owner, bindings, include_custom=False).get(target)
    now = timezone.now()
    if data['saved']:
        if not existing:
            fields = {'work_id': int(target[2:])} if target.startswith('w:') else {'ranking_key': target[2:]}
            status_value = requested_status or 'want'
            Favorite.objects.get_or_create(account=owner, **fields, defaults={'status': status_value, 'status_updated_at': now})
            current_status = status_value
        else:
            current_status = existing['status']
            if requested_status and requested_status != current_status:
                Favorite.objects.filter(account=owner, pk__in=existing['pks']).update(
                    status=requested_status, status_updated_at=now)
                current_status = requested_status
        return JsonResponse({'target': target, 'saved': True, 'status': current_status})
    if existing:
        Favorite.objects.filter(account=owner, pk__in=existing['pks']).delete()
    return JsonResponse({'target': target, 'saved': False, 'status': None})


@never_cache
@endpoint('POST', fields={'account_id': int, 'target': str, 'status': str})
@transaction.atomic
def update_status(request, data):
    owner = require_owner(request, data)
    services.rate_limit('private_favorites', str(owner.pk), 120, 60)
    new_status = clean_status(data['status'])
    target, pks = resolve_any_target(owner, data['target'])
    Favorite.objects.filter(account=owner, pk__in=pks).update(status=new_status, status_updated_at=timezone.now())
    return JsonResponse({'target': target, 'status': new_status, 'status_label': STATUS_LABELS[new_status]})


@never_cache
@endpoint('POST', fields={'account_id': int, 'title': str}, optional_fields={'author': str, 'status': str})
@transaction.atomic
def add_custom(request, data):
    owner = require_owner(request, data)
    services.rate_limit('private_favorites_custom', str(owner.pk), 60, 300)
    title = clean_custom_text(data['title'], '书名', 120, required=True)
    author = clean_custom_text(data.get('author', ''), '作者', 80, required=False)
    status = clean_status(data.get('status'), default='want')
    # Prevent accidental duplicate custom titles within the same account.
    normalized_key = title.casefold()
    existing_titles = Favorite.objects.filter(
        account=owner, work__isnull=True, ranking_key=''
    ).exclude(custom_title='').values_list('custom_title', flat=True)
    if any(item.casefold() == normalized_key for item in existing_titles):
        raise services.DomainError('duplicate_custom_entry', '你的书架里已经有这本私人登记的书了', 409)
    entry = Favorite.objects.create(
        account=owner, custom_title=title, custom_author=author, status=status, status_updated_at=timezone.now()
    )
    return JsonResponse({
        'target': f'c:{entry.pk}',
        'title': entry.custom_title,
        'author': entry.custom_author,
        'status': entry.status,
        'status_label': STATUS_LABELS[entry.status],
    })


@never_cache
@endpoint('POST', fields={'account_id': int, 'target': str})
@transaction.atomic
def remove(request, data):
    owner = require_owner(request, data)
    services.rate_limit('private_favorites', str(owner.pk), 120, 60)
    target, pks = resolve_any_target(owner, data['target'])
    covers = list(Favorite.objects.filter(account=owner, pk__in=pks).exclude(custom_cover='').values_list('custom_cover', flat=True))
    Favorite.objects.filter(account=owner, pk__in=pks).delete()
    for name in covers:
        cleanup_private_cover(name)
    return JsonResponse({'target': target, 'removed': True})


@never_cache
def upload_cover(request):
    if request.method != 'POST':
        response = json_error('method_not_allowed', '请求方法不支持', 405)
        response['Allow'] = 'POST'
        return response
    try:
        owner = accounts.require(request)
        raw_account = request.POST.get('account_id', '')
        if not raw_account.isascii() or not raw_account.isdecimal() or int(raw_account) != owner.pk:
            raise services.DomainError('account_mismatch', '账户状态已变化，请刷新页面后重试', 409)
        services.rate_limit('private_favorites_cover', str(owner.pk), 30, 300)
        raw_target = request.POST.get('target', '')
        match = CUSTOM_TARGET.fullmatch(raw_target)
        if not match:
            raise services.DomainError('invalid_target', '仅支持为私人登记条目设置封面', 400)
        pk = int(match.group(1))
        clear = request.POST.get('clear') == '1'
        with transaction.atomic():
            entry = Favorite.objects.filter(
                pk=pk, account=owner, work__isnull=True, ranking_key='',
            ).exclude(custom_title='').first()
            if entry is None:
                raise services.DomainError('not_found', '书架条目不存在', 404)
            old_cover = entry.custom_cover
            if clear:
                entry.custom_cover = ''
                entry.save(update_fields=['custom_cover'])
                cleanup_private_cover(old_cover)
                return JsonResponse({'target': f'c:{entry.pk}', 'cover_url': None})
            uploaded = request.FILES.get('cover')
            if uploaded is None:
                raise services.DomainError('missing_cover', '请选择要上传的封面图片', 400)
            if uploaded.size > PRIVATE_COVER_MAX_BYTES:
                raise services.DomainError('cover_too_large', '封面大小须在 28 KB 以内', 400)
            raw = uploaded.read(PRIVATE_COVER_MAX_BYTES + 1)
            new_cover = store_private_cover(raw, (uploaded.content_type or '').lower())
            entry.custom_cover = new_cover
            entry.save(update_fields=['custom_cover'])
            if old_cover and old_cover != new_cover:
                cleanup_private_cover(old_cover)
            return JsonResponse({'target': f'c:{entry.pk}', 'cover_url': private_cover_url(new_cover)})
    except services.DomainError as exc:
        return json_error(exc.code, exc.message, exc.status)


@never_cache
def serve_cover(request, name):
    if request.method not in ('GET', 'HEAD'):
        response = HttpResponse(status=405)
        response['Allow'] = 'GET, HEAD'
        return response
    if not PRIVATE_COVER_NAME.fullmatch(name):
        return HttpResponse(status=404)
    try:
        owner = accounts.require(request)
    except services.DomainError as exc:
        return HttpResponse(status=exc.status)
    if not Favorite.objects.filter(account=owner, custom_cover=name).exists():
        return HttpResponse(status=404)
    path = private_cover_root() / name
    if path.is_symlink() or not path.is_file():
        return HttpResponse(status=404)
    try:
        payload = path.read_bytes()
    except OSError:
        return HttpResponse(status=404)
    response = HttpResponse(payload, content_type='image/png' if name.endswith('.png') else 'image/jpeg')
    response['Cache-Control'] = 'private, max-age=86400'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@never_cache
@endpoint('POST', fields={'account_id': int, 'public_shelf': bool})
@transaction.atomic
def visibility(request, data):
    owner = require_owner(request, data)
    services.rate_limit('private_favorites_visibility', str(owner.pk), 30, 300)
    public_shelf = data['public_shelf']
    Account.objects.filter(pk=owner.pk).update(public_shelf=public_shelf, updated_at=timezone.now())
    return JsonResponse({
        'public_shelf': public_shelf,
        'public_profile': owner.public_profile,
        'reader_url': f'/readers/{owner.pk}/',
    })


@never_cache
@endpoint('POST', fields={'account_id': int, 'targets': list})
@transaction.atomic
def reorder(request, data):
    owner = require_owner(request, data)
    services.rate_limit('private_favorites_reorder', str(owner.pk), 60, 60)
    raw_targets = data['targets']
    if not raw_targets or len(raw_targets) > 200 or any(not isinstance(item, str) or len(item) > 40 for item in raw_targets):
        raise services.DomainError('invalid_order', '排序参数无效')
    if len(set(raw_targets)) != len(raw_targets):
        raise services.DomainError('duplicate_order', '排序条目不能重复')

    groups = collection(owner, include_custom=True)
    full_order = list(groups)
    # Every submitted target must belong to the current owner's shelf.
    if any(target not in groups for target in raw_targets):
        raise services.DomainError('not_found', '包含不在书架中的条目，请刷新后重试', 404)

    # Reorder submitted subset in-place within the global order so other filters/pages stay intact.
    subset = set(raw_targets)
    slots = [index for index, key in enumerate(full_order) if key in subset]
    updated_order = list(full_order)
    for slot, target in zip(slots, raw_targets):
        updated_order[slot] = target

    # Assign 1..N positions so newly added items (default position=0) naturally appear at the top.
    for position, key in enumerate(updated_order, start=1):
        Favorite.objects.filter(account=owner, pk__in=groups[key]['pks']).update(position=position)
    return JsonResponse({'status': 'saved', 'count': len(raw_targets)})


@never_cache
@endpoint('GET')
def shelf(request, data):
    if not request.account:
        return HttpResponseRedirect(login_url(request.get_full_path()))
    parameters(request, ('status', 'page'))
    owner = accounts.require(request)
    status_filter = request.GET.get('status', 'all')
    page_raw = request.GET.get('page', '1')
    def page_link(number):
        query = {'page': number}
        if status_filter != 'all':
            query['status'] = status_filter
        return '?' + urlencode(query)
    context = build_shelf_page(
        owner, status_filter=status_filter, page_raw=page_raw,
        return_url=request.get_full_path(), page_url_builder=page_link, include_custom=True,
    )
    context.update({
        'public_shelf': owner.public_shelf,
        'public_profile': owner.public_profile,
        'reader_url': f'/readers/{owner.pk}/',
    })
    response = page(request, 'booklist/favorites.html', context)
    response['Content-Security-Policy'] = response['Content-Security-Policy'].replace(
        "img-src 'self' https:", "img-src 'self' https: blob:",
    )
    return response
