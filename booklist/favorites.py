"""Private account favorites across the catalog and annual rankings."""
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db import transaction
from django.http import JsonResponse, HttpResponseRedirect
from django.views.decorators.cache import never_cache

from . import accounts, catalog, rankings, services
from .catalog_views import page
from .models import Favorite
from .navigation import login_url
from .recent_views import require_owner
from .views import endpoint


def rank_target(key, bindings):
    if key not in rankings.dataset()['works']:
        return None
    if key not in bindings:
        return 'r:' + key
    work = rankings.visible_binding(bindings[key])
    return 'w:' + str(work.pk) if work else None


def collection(account, bindings=None):
    saved = list(Favorite.objects.filter(account=account).select_related('work').order_by('-id'))
    groups = {}
    for entry in saved:
        if entry.work_id:
            work = rankings.visible_binding(entry.work)
            key = f'w:{work.pk}' if work else None
        else:
            if bindings is None:
                bindings = rankings.catalog_bindings()
            key = rank_target(entry.ranking_key, bindings)
        if key:
            groups.setdefault(key, []).append(entry.pk)
    return groups


@never_cache
@endpoint('GET')
def state(request, data):
    owner = accounts.require(request)
    return JsonResponse({'account': owner.pk, 'targets': list(collection(owner))})


@never_cache
@endpoint('POST', fields={'account_id': int, 'target': str, 'saved': bool})
@transaction.atomic
def save(request, data):
    owner = require_owner(request, data)
    services.rate_limit('private_favorites', str(owner.pk), 120, 60)
    target = data['target']
    bindings = None
    if target.startswith('r:') and len(target) == 26:
        bindings = rankings.catalog_bindings()
        target = rank_target(target[2:], bindings)
    elif target.startswith('w:') and target[2:].isascii() and target[2:].isdecimal() and len(target) <= 20:
        work = catalog.visible_works().filter(pk=int(target[2:])).first()
        target = f'w:{work.pk}' if work else None
    else:
        target = None
    if not target:
        raise services.DomainError('not_found', '作品暂不可收藏', 404)
    existing = collection(owner, bindings).get(target, [])
    if data['saved'] and not existing:
        fields = {'work_id': int(target[2:])} if target.startswith('w:') else {'ranking_key': target[2:]}
        Favorite.objects.get_or_create(account=owner, **fields)
    elif not data['saved'] and existing:
        Favorite.objects.filter(account=owner, pk__in=existing).delete()
    return JsonResponse({'target': target, 'saved': data['saved']})


@never_cache
@endpoint('GET')
def shelf(request, data):
    if not request.account:
        return HttpResponseRedirect(login_url(request.get_full_path()))
    owner = accounts.require(request)
    saved = collection(owner)
    current = Paginator(list(saved), 20).get_page(request.GET.get('page'))
    keys = list(current.object_list)
    works = catalog.visible_works().in_bulk([int(k[2:]) for k in keys if k.startswith('w:')])
    manuals = catalog.manual_display_metadata(list(works.values()))
    entries = []
    for target in keys:
        if target.startswith('w:'):
            work = works.get(int(target[2:]))
            if not work:
                continue
            title, author, _ = catalog.display_text(work, manuals.get(work.pk))
            cover = catalog.display_cover(work)
            url = f'/works/{work.pk}/?' + urlencode({'from': request.get_full_path()})
        else:
            key = target[2:]
            record = rankings.dataset()['works'][key]
            title, author, cover = record['title'], record['author'], record['cover']
            url = '/rankings/#book-' + key
        entries.append({'target': target, 'title': title, 'author': author, 'cover_url': cover, 'url': url})
    return page(request, 'booklist/favorites.html', {'entries': entries, 'paging': current})
