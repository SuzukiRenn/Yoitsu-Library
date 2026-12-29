"""Public reader profile showing only display name, public recommendations, and opt-in public shelf."""
from urllib.parse import urlencode

from django.core.exceptions import ValidationError

from . import account_home, catalog, favorites, services
from .catalog_views import page, parameters, read_limit
from .list_pagination import navigation
from .models import Account, ActivityWork
from .protocol import pagination
from .views import endpoint


def _unavailable_page(request, kind, status):
    response = page(request, 'booklist/reader_profile.html', {'unavailable': kind})
    response.status_code = status
    return response


@endpoint('GET')
def profile(request, data, account_id):
    parameters(request, ('tab', 'status', 'page'))
    read_limit(request)
    account = Account.objects.filter(pk=account_id, is_active=True).only(
        'id', 'display_name', 'principal_id', 'public_profile', 'public_shelf',
    ).first()
    if account is None:
        return _unavailable_page(request, 'not_found', 404)
    is_owner = bool(request.account and request.account.pk == account.pk)
    if not account.public_profile and not is_owner:
        return _unavailable_page(request, 'hidden', 403)

    tab = request.GET.get('tab', 'recommendations')
    if tab not in ('recommendations', 'shelf'):
        raise ValidationError('读者主页分类无效')
    if 'status' in request.GET and tab != 'shelf':
        raise ValidationError('状态筛选仅用于书架页面')

    # Never expose username, email, recent views, or private custom entries.
    reader = {
        'id': account.pk,
        'display_name': account.display_name,
        'public_profile': account.public_profile,
        'public_shelf': account.public_shelf,
    }

    recs_query = account_home.contributions(account.principal, 'recommendations')
    recommended_total = recs_query.count()
    shelf_total = len(favorites.collection(account, include_custom=False)) if account.public_shelf else None

    context = {
        'reader': reader,
        'is_owner': is_owner,
        'tab': tab,
        'recommended_total': recommended_total,
        'shelf_total': shelf_total,
    }

    if tab == 'shelf':
        if not account.public_shelf:
            context.update({'shelf_private': True, 'entries': [], 'paging': None})
            return page(request, 'booklist/reader_profile.html', context)
        status_filter = request.GET.get('status', 'all')
        page_raw = request.GET.get('page', '1')
        def shelf_page_link(number):
            query = {'tab': 'shelf', 'page': number}
            if status_filter != 'all':
                query['status'] = status_filter
            return '?' + urlencode(query)
        shelf_ctx = favorites.build_shelf_page(
            account, status_filter=status_filter, page_raw=page_raw,
            return_url=request.get_full_path(), page_url_builder=shelf_page_link, include_custom=False,
        )
        context.update(shelf_ctx)
        context['shelf_private'] = False
        return page(request, 'booklist/reader_profile.html', context)

    offset, size = pagination(request.GET.get('page', '1'), 12)
    rows = list(recs_query[offset:offset + size])
    works = {work['id']: work for work in catalog.serialize_works(rows)}
    snapshots = {snap.pk: snap for snap in ActivityWork.objects.filter(
        pk__in=[row.last_snapshot_id for row in rows if row.last_snapshot_id]).select_related('activity')}
    return_source = request.get_full_path()
    contributions = []
    for row in rows:
        work = works[row.pk]
        activity_latest = row.activity_at is not None and (row.public_at is None or row.activity_at >= row.public_at)
        snap = snapshots.get(row.last_snapshot_id) if activity_latest else None
        if snap:
            work.update(title=snap.snapshot_title, author=snap.snapshot_author,
                        cover_url=catalog.cover_url(snap.snapshot_cover_url))
        params = {'from': return_source}
        if snap:
            params['activity'] = snap.activity_id
        contributions.append({
            'work': work,
            'at': row.contribution_at,
            'scope': snap.activity.title if snap else '公共书架',
            'url': f'/works/{row.pk}/?' + urlencode(params),
        })
    paging_state = {'page': offset // size + 1, 'page_size': size, 'total': recommended_total}
    context.update({
        'contributions': contributions,
        'total': recommended_total,
        'paging': navigation(paging_state, lambda number: '?' + urlencode({'tab': 'recommendations', 'page': number})),
    })
    return page(request, 'booklist/reader_profile.html', context)
