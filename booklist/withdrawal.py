"""Check the actual final recommendation within the idempotent write transaction."""
from django.core import signing
from . import services

SALT = 'booklist.withdrawal.v1'


def require_confirmation(work, client, activity_id=None, token=None):
    from django.db import connection
    if not connection.in_atomic_block:
        raise RuntimeError('Withdrawal confirmation must share the write transaction')
    from . import activities, public_booklist as books
    from .models import Recommendation
    from .lifecycle import manual_can_retire
    query = activities.recs(activity_id) if activity_id is not None else books.recommendations()
    query = query.filter(work=work)
    own = query.filter(anonymous_client=client).first()
    if own is None:
        return
    # Mirror retirement rules while excluding only the relation being withdrawn.
    public = books.recommendations().filter(work=work)
    current = Recommendation.objects.filter(work=work, scope='activity', withdrawn_at__isnull=True,
        archived_at__isnull=True, invalidated_at__isnull=True, activity__status__in=['active', 'paused'],
        activity_work__archived_at__isnull=True, activity_work__merged_into__isnull=True)
    last_in_scope = not query.exclude(pk=own.pk).exists()
    public_row = own if activity_id is None else public.filter(pk=own.public_source_id).first()
    activity_sources = public_row is not None and books.active_activity_sources(public_row).exists()
    drops_public = public_row is not None and (activity_id is None or (
        not public_row.standalone and not books.active_activity_sources(public_row).exclude(pk=own.pk).exists()))
    if drops_public:
        public = public.exclude(pk=public_row.pk)
    if activity_id is not None:
        current = current.exclude(pk=own.pk)
    last_public = drops_public and not public.exists()
    if not last_in_scope and not last_public and not (activity_id is None and activity_sources):
        return
    retires = manual_can_retire(work) and not public.exists() and not current.exists()
    expected = {'actor':client.pk, 'work':work.pk, 'activity':activity_id, 'relation':own.pk,
        'retires':retires, 'last_in_scope':last_in_scope, 'last_public':last_public,
        'drops_public':drops_public, 'activity_sources':activity_sources, 'public_relation':public_row.pk if public_row else None}
    if token:
        try:
            if signing.loads(token, salt=SALT, max_age=300) == expected:
                return
        except signing.BadSignature:
            pass
    notes = []
    if activity_id is not None:
        if last_in_scope:
            notes.append('撤回后，这本书将退出本主题书单，本轮活动理由与点赞将归档。')
        if drops_public:
            notes.append('该活动是你推荐这本书的唯一公共来源，撤回后公共推荐人数也会减少。')
        elif public.filter(anonymous_client=client).exists():
            notes.append('公共书架中的推荐不会撤回。')
    elif activity_sources:
        notes.append('将取消你对这本书的全部公共推荐来源。活动内的推荐仍会保留。')
    if last_public:
        notes.append('这是最后一份公共推荐，撤回后作品将退出公共书架，本轮理由与点赞将归档。')
    if retires:
        notes.append('这本手动添加的作品也将退出候选，再次推荐需重新填写资料。')
    message = ''.join(notes)
    error = services.DomainError('withdrawal_confirmation_required', message, 409)
    error.confirmation = {'token':signing.dumps(expected,salt=SALT), 'message':message}
    raise error
