from datetime import timedelta
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from django.conf import settings
from django.test import Client, TestCase, TransactionTestCase
from django.db import connection, connections
from django.utils import timezone
from booklist import activities, activity_admin, services, public_booklist as books
from booklist.models import Activity, ActivityWork, ActivityTransition, Recommendation, Vote, Work, PublicLike, PublicRecommendation, PendingActivitySubmission, AdminAuditLog


class ActivityTests(TestCase):
    def setUp(self):
        self.admin = services.initialize_admin('owner', 'Monthly-Booklist!Testing-Password-49')
        self.now = timezone.now().replace(microsecond=0)
        self.period = Activity.objects.create(title='十月推荐', theme='奇幻', start_at=self.now-timedelta(hours=1),
            scheduled_end_at=self.now+timedelta(days=1), started_at=self.now-timedelta(hours=1), status='active', created_by=self.admin)
        self.work = Work.objects.create(original_submitted_title='群友作品', wenku8_author='原作者')
        token, self.person = services.issue_anonymous()
        self.client.cookies[settings.ANONYMOUS_COOKIE] = token

    def post(self, path, data, browser=None, key=None):
        return (browser or self.client).post(path, json.dumps(data), content_type='application/json', HTTP_IDEMPOTENCY_KEY=key or str(uuid.uuid4()))

    def submit(self, reason='', copy=False, browser=None, key=None, work_id='default', title='群友作品'):
        return self.post(f'/api/v1/activities/{self.period.pk}/recommendations/', {
            'work_id':self.work.pk if work_id=='default' else work_id, 'title':title, 'reason':reason,
            'confirmed_unmatched':False,'copy_public_reason':copy},browser,key)

    def action(self, name, data=None, browser=None):
        path=f'/api/v1/activities/{self.period.pk}/works/{self.work.pk}/{name}/'
        response=self.post(path,data or {},browser)
        # Exercise the explicit confirmation before asserting existing lifecycle behavior.
        prompt=response.json().get('error',{}).get('confirmation')
        if prompt:
            response=self.post(path,{**(data or {}),'confirmation':prompt['token']},browser)
        return response

    def other(self):
        browser=Client(); token, person=services.issue_anonymous();browser.cookies[settings.ANONYMOUS_COOKIE]=token
        return browser,person

    def keep_catalog_work(self):
        self.work.wenku8_book_id = 12345
        self.work.identity_status = 'matched'
        self.work.save(update_fields=['wenku8_book_id','identity_status'])

    def test_navigation_opens_current_and_archive_stays_browsable(self):
        self.assertRedirects(self.client.get('/activities/'), f'/activities/{self.period.pk}/')
        self.assertContains(self.client.get(f'/activities/{self.period.pk}/'),
                            'href="/activities/history/">回顾往期活动</a>')
        history = Activity.objects.create(title='去年的活动', start_at=self.now-timedelta(days=10),
            scheduled_end_at=self.now-timedelta(days=9), started_at=self.now-timedelta(days=10),
            ended_at=self.now-timedelta(days=9), status='ended', created_by=self.admin)
        archive = self.client.get('/activities/history/')
        self.assertContains(archive, '往期活动')
        self.assertContains(archive, f'href="/activities/{history.pk}/"')
        self.assertNotContains(archive, f'href="/activities/{self.period.pk}/"')
        self.assertContains(archive, 'class="primary activity-current-link" href="/activities/"')

    def test_navigation_without_active_shows_list_and_empty_archive(self):
        self.period.status = 'paused'; self.period.save()
        page = self.client.get('/activities/')
        self.assertContains(page, '十月推荐')
        self.assertContains(page, '回顾往期活动')
        self.assertContains(self.client.get('/activities/history/'), '还没有往期活动')
        self.period.status = 'draft'; self.period.started_at = None; self.period.save()
        self.assertContains(self.client.get('/activities/'), '暂无进行中的活动')
        # When past activities are already listed on /activities/, hide the duplicate archive link.
        Activity.objects.create(title='已结束期', start_at=self.now-timedelta(days=10),
            scheduled_end_at=self.now-timedelta(days=9), started_at=self.now-timedelta(days=10),
            ended_at=self.now-timedelta(days=9), status='ended', created_by=self.admin)
        with_history = self.client.get('/activities/')
        self.assertContains(with_history, '已结束期')
        self.assertNotContains(with_history, '回顾往期活动')

    def test_navigation_advances_scheduled_activity_before_selecting_current(self):
        self.period.status = 'scheduled'; self.period.started_at = None; self.period.save()
        self.assertRedirects(self.client.get('/activities/'), f'/activities/{self.period.pk}/')
        self.period.refresh_from_db()
        self.assertEqual(self.period.status, 'active')

    def test_activity_submission_adds_public_recommendation_without_likes(self):
        self.assertEqual(self.submit().status_code,200)
        self.work.refresh_from_db();self.assertIsNotNone(self.work.public_added_at)
        self.assertEqual((PublicRecommendation.objects.count(),PublicLike.objects.count(),Vote.objects.count()),(1,0,0))
        self.assertEqual(activities.recs(self.period.pk).count(),1)
        self.assertEqual(activities.listing(self.period.pk)['results'][0]['recommendation_count'],1)
        self.assertEqual(books.listing()['total'],1)
        self.assertEqual(books.listing()['results'][0]['recommendation_count'],1)

    def test_monthly_cover_and_title_open_details_with_monthly_actions_and_return(self):
        self.work.description_overridden = True; self.work.description_override = '简介内容<script>不执行</script>'; self.work.save()
        self.submit('本期理由独有')
        other, _ = self.other(); self.submit(browser=other)
        self.post('/api/v1/public/recommendations/', {'work_id': self.work.pk, 'title': self.work.display_title,
                  'reason': '公共理由独有', 'confirmed_unmatched': False})
        path = f'/works/{self.work.pk}/?activity={self.period.pk}'
        self.assertContains(self.client.get(f'/activities/{self.period.pk}/'), f'href="{path}"', count=3)
        page = self.client.get(path)
        self.assertContains(page, '简介内容&lt;script&gt;不执行&lt;/script&gt;')
        self.assertNotContains(page, '<script>不执行</script>')
        self.assertContains(page, f'class="back-link" data-shelf-return href="/activities/{self.period.pk}/"')
        self.assertContains(page, f'data-activity="{self.period.pk}"')
        self.assertContains(page, '<span data-action-label>已推荐</span><strong data-action-count>2</strong>', html=True)
        self.assertContains(page, '本期理由独有')
        self.assertNotContains(page, '公共理由独有')
        self.assertContains(self.client.get(f'/works/{self.work.pk}/'), '公共理由独有')

    def test_monthly_detail_preserves_snapshot_and_uses_current_introduction(self):
        self.submit()
        self.work.title_overridden = True; self.work.title_override = '新书名'
        self.work.author_overridden = True; self.work.author_override = '新作者'
        self.work.description_overridden = True; self.work.description_override = '当前作品简介'; self.work.save()
        page = self.client.get(f'/works/{self.work.pk}/?activity={self.period.pk}')
        self.assertContains(page, '<h1>群友作品</h1>')
        self.assertContains(page, '原作者')
        self.assertNotContains(page, '新书名')
        self.assertNotContains(page, '新作者')
        self.assertContains(page, '当前作品简介')

    def test_ended_monthly_detail_can_read_introduction_without_write_buttons(self):
        self.submit('历史理由')
        self.period.status = 'ended'; self.period.ended_at = self.now; self.period.save()
        page = self.client.get(f'/works/{self.work.pk}/?activity={self.period.pk}')
        self.assertContains(page, '已结束')
        self.assertContains(page, '历史理由')
        self.assertContains(page, '<h2>简介</h2>')
        self.assertContains(page, f'class="back-link" data-shelf-return href="/activities/{self.period.pk}/"')
        self.assertNotContains(page, 'data-action=')
        self.assertNotContains(page, '&amp;edit=1')

    def test_monthly_detail_rejects_invalid_context_and_invisible_entries_but_keeps_zero_entry_readable(self):
        self.keep_catalog_work()
        self.submit()
        path = f'/works/{self.work.pk}/'
        for query in ('activity=0', 'activity=01', 'activity=abc', 'activity=1&activity=2', 'unknown=1'):
            self.assertEqual(self.client.get(path+'?'+query).status_code, 400)
        self.assertEqual(self.client.get(path+'?activity=99999').status_code, 404)
        draft = Activity.objects.create(title='草稿', start_at=self.now, scheduled_end_at=self.now+timedelta(days=1), created_by=self.admin)
        self.assertEqual(self.client.get(path+f'?activity={draft.pk}').status_code, 404)
        unrelated = Work.objects.create(original_submitted_title='未参加的作品')
        self.assertEqual(self.client.get(f'/works/{unrelated.pk}/?activity={self.period.pk}').status_code, 404)
        for fields in ({'hidden_at': self.now}, {'review_status': 'pending'}):
            Work.objects.filter(pk=self.work.pk).update(**fields)
            self.assertEqual(self.client.get(path+f'?activity={self.period.pk}').status_code, 404)
            Work.objects.filter(pk=self.work.pk).update(hidden_at=None, review_status='clear')
        self.action('withdraw')
        page = self.client.get(path+f'?activity={self.period.pk}')
        self.assertEqual(page.status_code,404)
        self.assertEqual(self.client.get(path).status_code, 200)

    def test_monthly_detail_more_reasons_keeps_activity_scope(self):
        for index in range(3):
            other, _ = self.other(); self.submit(f'本期理由{index}', browser=other)
        page = self.client.get(f'/works/{self.work.pk}/?activity={self.period.pk}')
        self.assertContains(page, 'class="reason-card"', count=2)
        self.assertContains(page, 'data-reason-total>3 条</span>')
        self.assertContains(page, '加载更多理由')
        self.assertContains(page, f'data-url="/api/v1/activities/{self.period.pk}/works/{self.work.pk}/reasons/"')
        self.assertNotContains(page, f'data-url="/api/v1/public/works/{self.work.pk}/reasons/"')

    def test_scope_statistics_and_cancellation_do_not_cross(self):
        self.submit('活动理由')
        other,_=self.other();self.submit(browser=other)
        self.action('like',{'enabled':True})
        self.post('/api/v1/public/recommendations/',{'work_id':self.work.pk,'title':'群友作品','reason':'公共理由','confirmed_unmatched':False})
        self.post(f'/api/v1/public/works/{self.work.pk}/like/',{'enabled':True})
        monthly=activities.listing(self.period.pk)['results'][0];public=books.listing()['results'][0]
        self.assertEqual((monthly['recommendation_count'],monthly['like_count']),(2,1))
        self.assertEqual((public['recommendation_count'],public['like_count']),(2,1))
        self.action('withdraw')
        self.assertEqual(activities.recs(self.period.pk).count(),1)
        self.assertEqual((books.recommendations().count(),books.likes().count(),activities.votes(self.period.pk).count()),(2,1,1))

    def test_list_plus_one_is_a_button_and_adds_only_one_monthly_recommendation(self):
        self.submit('首位理由')
        other, person = self.other()
        page = other.get(f'/activities/{self.period.pk}/')
        self.assertContains(page, 'data-action="recommend" data-enabled="true" aria-pressed="false"><span data-action-label>推荐</span><strong data-action-count>1</strong></button>')
        self.assertNotContains(page, f'href="/activities/{self.period.pk}/recommend/?work={self.work.pk}"')
        for _ in range(2):
            self.assertEqual(self.action('recommend', {'enabled': True}, browser=other).status_code, 200)
        row = activities.recs(self.period.pk).get(anonymous_client=person)
        self.assertEqual(row.reason, '')
        self.assertEqual((activities.recs(self.period.pk).count(), ActivityWork.objects.count()), (2, 1))
        self.assertEqual((PublicRecommendation.objects.count(), PublicLike.objects.count(), Vote.objects.count()), (2, 0, 0))
        page = other.get(f'/activities/{self.period.pk}/')
        self.assertContains(page, 'data-action="recommend" data-enabled="false" aria-pressed="true"><span data-action-label>已推荐</span><strong data-action-count>2</strong></button>')
        self.assertContains(page, f'href="/activities/{self.period.pk}/recommend/?work={self.work.pk}&amp;edit=1">写理由</a>')
        self.assertEqual(self.action('recommend', {'enabled': False}, browser=other).status_code, 200)
        self.assertEqual(activities.recs(self.period.pk).count(), 1)

    def test_repeat_plus_one_preserves_existing_reason_and_update_time(self):
        self.submit('已有理由', copy=True)
        original = activities.recs(self.period.pk).get()
        self.assertEqual(self.action('recommend', {'enabled': True}).status_code, 200)
        current = activities.recs(self.period.pk).get()
        self.assertEqual((current.pk, current.reason, current.updated_at), (original.pk, '已有理由', original.updated_at))
        self.assertEqual(books.reasons().get().reason, '已有理由')

    def test_plus_one_cannot_create_or_revive_a_missing_entry_or_bypass_hidden_work(self):
        self.keep_catalog_work()
        self.assertEqual(self.action('recommend', {'enabled': True}).status_code, 404)
        self.assertFalse(ActivityWork.objects.exists())
        self.submit(); self.action('withdraw')
        self.assertEqual(self.action('recommend', {'enabled': True}).status_code, 409)
        self.assertEqual(activities.listing(self.period.pk)['total'], 0)
        self.assertEqual(ActivityWork.objects.count(), 1)
        self.submit()
        Work.objects.filter(pk=self.work.pk).update(hidden_at=self.now)
        other, _ = self.other()
        self.assertEqual(self.action('recommend', {'enabled': True}, browser=other).status_code, 404)
        self.assertEqual(activities.recs(self.period.pk).count(), 1)

    def test_plus_one_retries_use_idempotency_and_keep_csrf_and_strict_schema(self):
        self.submit()
        other, _ = self.other()
        key = str(uuid.uuid4())
        first = self.post(f'/api/v1/activities/{self.period.pk}/works/{self.work.pk}/recommend/', {'enabled': True}, browser=other, key=key)
        repeat = self.post(f'/api/v1/activities/{self.period.pk}/works/{self.work.pk}/recommend/', {'enabled': True}, browser=other, key=key)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json(), repeat.json())
        self.assertEqual(self.post(f'/api/v1/activities/{self.period.pk}/works/{self.work.pk}/recommend/', {'enabled': False}, browser=other, key=key).status_code, 409)
        for data in ({'enabled': 1}, {'enabled': True, 'reason': ''}):
            self.assertEqual(self.action('recommend', data, browser=other).status_code, 400)
        secure = Client(enforce_csrf_checks=True)
        secure.cookies[settings.ANONYMOUS_COOKIE] = other.cookies[settings.ANONYMOUS_COOKIE].value
        self.assertEqual(self.action('recommend', {'enabled': True}, browser=secure).status_code, 403)
        self.assertEqual(activities.recs(self.period.pk).count(), 2)

    def test_plus_one_and_cancel_are_readonly_when_paused_or_expired(self):
        self.submit()
        self.period.status = 'paused'; self.period.save()
        for enabled in (True, False):
            self.assertEqual(self.action('recommend', {'enabled': enabled}).status_code, 409)
        self.assertNotContains(self.client.get(f'/activities/{self.period.pk}/'), 'data-action="recommend"')
        self.period.status = 'active'; self.period.scheduled_end_at = self.now + timedelta(seconds=1); self.period.save()
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(seconds=2)):
            self.assertEqual(self.action('recommend', {'enabled': True}).status_code, 409)
            self.assertEqual(self.action('recommend', {'enabled': False}).status_code, 409)
        self.assertEqual(activities.recs(self.period.pk).count(), 1)

    def test_plus_one_preserves_moderation_on_a_new_recommendation(self):
        self.submit('隐藏理由')
        Recommendation.objects.filter(scope='activity', anonymous_client=self.person).update(text_hidden_at=self.now)
        other, _ = self.other(); self.submit(browser=other)
        self.action('withdraw')
        self.assertEqual(self.action('recommend', {'enabled': True}).status_code, 200)
        row = activities.recs(self.period.pk).get(anonymous_client=self.person)
        self.assertEqual((row.reason, row.text_hidden_at), ('', self.now))
        row.invalidated_at = self.now; row.save()
        self.assertEqual(self.action('recommend', {'enabled': True}).status_code, 409)
        self.assertEqual(activities.recs(self.period.pk).count(), 1)

    def test_reason_copy_opt_in_nonempty_no_overwrite(self):
        self.submit('仅活动')
        self.assertFalse(books.reasons().exists())
        self.submit('复制',copy=True)
        self.assertEqual(books.reasons().get().reason,'复制')
        updated=books.reasons().get().updated_at
        self.submit('不覆盖',copy=True)
        self.assertEqual((books.reasons().get().reason,books.reasons().get().updated_at),('复制',updated))
        self.post(f'/api/v1/public/works/{self.work.pk}/reason/',{'reason':''})
        self.submit('未再次勾选')
        self.assertFalse(books.reasons().exists())
        self.submit('',copy=True)
        self.assertFalse(books.reasons().exists())
        self.assertEqual(activities.recs(self.period.pk).count(),1)

    def test_public_recommendation_is_unique_across_periods_and_existing_public_reason_is_retained(self):
        self.post('/api/v1/public/recommendations/', {'work_id': self.work.pk, 'title': self.work.display_title,
            'reason': '已有公共理由', 'confirmed_unmatched': False})
        self.submit('新的活动理由', copy=True)
        self.submit('重复提交', copy=True)
        self.assertEqual(books.recommendations().count(), 1)
        self.assertEqual(books.reasons().get().reason, '已有公共理由')
        self.period.status = 'ended'; self.period.ended_at = self.now; self.period.save()
        second = Activity.objects.create(title='下一场活动', start_at=self.now,
            scheduled_end_at=self.now+timedelta(days=2), started_at=self.now, status='active', created_by=self.admin)
        data = {'work_id': self.work.pk, 'title': self.work.display_title, 'reason': '',
            'confirmed_unmatched': False, 'copy_public_reason': False}
        services.idempotent(self.person, 'activity.test', str(uuid.uuid4()), data, lambda: activities.submit(second.pk, self.person, data))
        self.assertEqual(books.recommendations().count(), 1)
        self.assertEqual(activities.recs(second.pk).count(), 1)

    def test_new_snapshot_after_zero_cycle_uses_current_metadata(self):
        self.keep_catalog_work()
        self.submit();snap=ActivityWork.objects.get()
        self.action('withdraw')
        self.assertEqual(activities.listing(self.period.pk)['total'],0)
        self.assertEqual(self.action('like',{'enabled':True}).status_code,409)
        self.work.title_overridden=True;self.work.title_override='新标题';self.work.author_overridden=True;self.work.author_override='新作者';self.work.save()
        self.submit(title='新标题')
        self.assertEqual(ActivityWork.objects.count(),2)
        snap.refresh_from_db();self.assertIsNotNone(snap.archived_at)
        row=activities.listing(self.period.pk)['results'][0]
        self.assertEqual((row['title'],row['author']),('新标题','新作者'))

    def test_like_cannot_create_snapshot_or_enter_another_period(self):
        self.keep_catalog_work()
        self.work.public_added_at=self.now;self.work.save()
        self.assertEqual(self.action('like',{'enabled':True}).status_code,409)
        self.assertFalse(ActivityWork.objects.exists())
        self.submit();self.action('like',{'enabled':True});self.action('withdraw')
        self.assertEqual(activities.listing(self.period.pk)['total'],0)
        self.assertEqual(activities.votes(self.period.pk).count(),0)
        self.assertEqual(Vote.objects.filter(activity=self.period,archived_at__isnull=False).count(),1)
        other,_=self.other()
        self.assertEqual(self.action('recommend', {'enabled':True}, browser=other).status_code,409)
        self.assertEqual(self.action('like', {'enabled':True}, browser=other).status_code,409)
        candidate=other.get('/api/v1/recommend/candidates/', {'q':self.work.display_title,'activity':self.period.pk}).json()['results'][0]
        self.assertFalse(candidate['in_scope'])
        self.action('like',{'enabled':False})
        self.assertEqual(activities.listing(self.period.pk)['total'],0)

    def test_paused_and_expired_all_writes_readonly(self):
        self.submit('理由');self.action('like',{'enabled':True})
        self.period.status='paused';self.period.save()
        for response in (self.submit(),self.action('withdraw'),self.action('like',{'enabled':False}),self.action('reason',{'reason':'修改'})):
            self.assertEqual(response.status_code,409)
        self.period.status='active';self.period.scheduled_end_at=self.now+timedelta(seconds=1);self.period.save()
        with patch('django.utils.timezone.now',return_value=self.now+timedelta(seconds=2)):
            self.assertEqual(self.submit().status_code,409)
            self.assertEqual(self.action('like',{'enabled':False}).status_code,409)
        self.period.refresh_from_db();self.assertEqual(self.period.status,'ended')
        self.assertEqual(self.period.ended_at,self.now+timedelta(seconds=1))

    def test_offline_whole_window_is_directly_ended_and_idempotent(self):
        self.period.status='ended';self.period.ended_at=self.now;self.period.save()
        row=Activity.objects.create(title='错过时段',start_at=self.now-timedelta(days=2),scheduled_end_at=self.now-timedelta(days=1),status='scheduled',created_by=self.admin)
        activities.advance_due();activities.advance_due();row.refresh_from_db()
        event=ActivityTransition.objects.get(activity=row)
        self.assertEqual((row.status,row.started_at,row.ended_at),('ended',row.start_at,row.scheduled_end_at))
        self.assertEqual((event.from_status,event.to_status,event.effective_at),('scheduled','ended',row.scheduled_end_at))
        self.assertGreater(event.processed_at,event.effective_at)

    def test_auto_adjacent_end_then_start_and_pause_does_not_extend(self):
        edge=self.now+timedelta(seconds=1)
        self.period.status='paused';self.period.scheduled_end_at=edge;self.period.save()
        next_period=Activity.objects.create(title='下一期',start_at=edge,scheduled_end_at=edge+timedelta(days=1),status='scheduled',created_by=self.admin)
        with patch('django.utils.timezone.now',return_value=edge):activities.advance_due()
        self.period.refresh_from_db();next_period.refresh_from_db()
        self.assertEqual((self.period.status,next_period.status),('ended','active'))
        self.assertEqual(next_period.started_at,edge)

    def test_admin_time_conflict_pause_resume_end_cancel_terminal_and_audit(self):
        data={'title':'下一期','theme':'','start_at':(self.now+timedelta(hours=1)).isoformat(),'end_at':(self.now+timedelta(days=2)).isoformat()}
        new=activity_admin.create(self.admin,data)
        with self.assertRaises(services.DomainError):activity_admin.action(self.admin,new['id'],'schedule','安排')
        activity_admin.action(self.admin,self.period.pk,'pause','暂停')
        activity_admin.action(self.admin,self.period.pk,'resume','恢复')
        activity_admin.action(self.admin,self.period.pk,'end','提前结束')
        activity_admin.action(self.admin,new['id'],'schedule','安排')
        activity_admin.action(self.admin,new['id'],'cancel','取消')
        with self.assertRaises(services.DomainError):activity_admin.action(self.admin,self.period.pk,'resume','不可重开')
        self.assertTrue(AdminAuditLog.objects.filter(action='activity.end').exists())

    def test_end_time_update_cannot_overlap_next_or_modify_started_time(self):
        next_period=Activity.objects.create(title='下期',start_at=self.period.scheduled_end_at,scheduled_end_at=self.period.scheduled_end_at+timedelta(days=1),status='scheduled',created_by=self.admin)
        data={'title':self.period.title,'theme':'','start_at':self.period.start_at.isoformat(),'end_at':(next_period.start_at+timedelta(hours=1)).isoformat(),'reason':'延期'}
        with self.assertRaises(services.DomainError):activity_admin.update(self.admin,self.period.pk,data)
        data['end_at']=self.period.scheduled_end_at.isoformat();data['start_at']=(self.period.start_at+timedelta(minutes=1)).isoformat()
        with self.assertRaises(services.DomainError):activity_admin.update(self.admin,self.period.pk,data)

    def test_week_long_theme_activity_uses_admin_times_and_automatic_boundaries(self):
        start = self.now + timedelta(days=2, hours=3)
        end = start + timedelta(days=7)
        result = activity_admin.create(self.admin, {'title': '异世界小说推荐', 'theme': '异世界小说',
            'start_at': start.isoformat(), 'end_at': end.isoformat()})
        activity_admin.action(self.admin, result['id'], 'schedule', '一周主题活动')
        row = Activity.objects.get(pk=result['id'])
        self.assertEqual((row.start_at, row.scheduled_end_at, row.theme), (start, end, '异世界小说'))
        with patch('django.utils.timezone.now', return_value=start-timedelta(seconds=1)):
            activities.advance_due(); row.refresh_from_db()
            self.assertEqual(row.status, 'scheduled')
        with patch('django.utils.timezone.now', return_value=start):
            activities.advance_due(); row.refresh_from_db()
            self.assertTrue(activities.writable(row))
            activities.submit(row.pk, self.person, {'work_id': self.work.pk, 'title': '群友作品',
                'reason': '', 'copy_public_reason': False, 'confirmed_unmatched': False})
        with patch('django.utils.timezone.now', return_value=end):
            activities.advance_due(); row.refresh_from_db()
            self.assertEqual((row.status, row.started_at, row.ended_at), ('ended', start, end))
            self.assertFalse(activities.writable(row))
        self.assertEqual(PublicRecommendation.objects.count(), 1)

    def test_active_or_paused_deadline_can_shorten_or_extend_with_audit(self):
        original_start = self.period.start_at
        for status in ('active', 'paused'):
            self.period.status = status; self.period.save()
            for hours in (2, 30):
                deadline = self.now + timedelta(hours=hours)
                data = {'title': self.period.title, 'theme': self.period.theme,
                    'start_at': original_start.isoformat(), 'end_at': deadline.isoformat(), 'reason': '调整截止时间'}
                with patch('django.utils.timezone.now', return_value=self.now):
                    activity_admin.update(self.admin, self.period.pk, data)
                self.period.refresh_from_db()
                self.assertEqual((self.period.start_at, self.period.scheduled_end_at), (original_start, deadline))
                audit = AdminAuditLog.objects.filter(action='activity.update').latest('id')
                self.assertEqual(audit.reason, '调整截止时间')
                self.assertNotEqual(audit.before_data['end_at'], audit.after_data['end_at'])
            data['end_at'] = self.now.isoformat()
            with patch('django.utils.timezone.now', return_value=self.now), self.assertRaises(services.DomainError):
                activity_admin.update(self.admin, self.period.pk, data)
            self.period.refresh_from_db()
            self.assertEqual(self.period.scheduled_end_at, deadline)

    def test_pending_hidden_same_title_has_request_owner_but_no_participation(self):
        Work.objects.create(original_submitted_title='隐藏同名',hidden_at=self.now)
        response=self.submit(work_id=None,title='隐藏同名',reason='待核查',copy=True)
        self.assertEqual(response.json(),{'status':'pending'})
        pending=PendingActivitySubmission.objects.get()
        self.assertEqual((pending.anonymous_client_id,pending.reason,pending.copy_public_reason),(self.person.pk,'待核查',True))
        self.assertFalse(ActivityWork.objects.exists());self.assertFalse(Recommendation.objects.exists());self.assertFalse(PublicRecommendation.objects.exists())

    def test_governance_and_reason_empty_do_not_reduce_activity_recommenders(self):
        self.keep_catalog_work()
        self.submit('原文');Recommendation.objects.filter(scope='activity').update(text_hidden_at=self.now)
        self.action('reason',{'reason':'新文'})
        row=activities.listing(self.period.pk)['results'][0]
        self.assertEqual((row['recommendation_count'],row['reasons']),(1,[]))
        self.assertTrue(AdminAuditLog.objects.filter(before_data__reason='原文').exists())
        self.action('withdraw');self.submit('重提')
        self.assertIsNotNone(activities.recs(self.period.pk).get().text_hidden_at)

    def test_candidate_statuses_are_scope_specific_and_page_is_independent(self):
        self.post('/api/v1/public/recommendations/',{'work_id':self.work.pk,'title':'群友作品','reason':'公共','confirmed_unmatched':False})
        public=self.client.get('/api/v1/recommend/candidates/',{'q':'群友作品'}).json()['results'][0]
        monthly=self.client.get('/api/v1/recommend/candidates/',{'q':'群友作品','activity':self.period.pk}).json()['results'][0]
        self.assertEqual((public['recommendation_count'],public['recommended'],monthly['recommendation_count'],monthly['recommended']),(1,True,0,False))
        self.assertNotContains(self.client.get('/'),'id="recommend-form"')
        self.assertContains(self.client.get('/recommend/'),'id="recommend-form"')
        self.assertContains(self.client.get(f'/activities/{self.period.pk}/recommend/'),f'data-activity="{self.period.pk}"')
        self.assertContains(self.client.get('/'),'主题推荐')

    def test_activity_reason_pagination_sorting_and_public_count_not_used(self):
        for index in range(3):
            browser,_=self.other();self.submit(reason=f'理由{index}',browser=browser)
        second=Work.objects.create(original_submitted_title='第二本')
        self.submit(work_id=second.pk,title='第二本')
        self.post(f'/api/v1/activities/{self.period.pk}/works/{second.pk}/like/',{'enabled':True})
        rows=activities.listing(self.period.pk, sort='likes')['results'];self.assertEqual(rows[0]['id'],second.pk)
        self.assertEqual((rows[1]['reason_count'],len(rows[1]['reasons'])),(3,2))
        response=self.client.get(f'/api/v1/activities/{self.period.pk}/works/{self.work.pk}/reasons/?page=2&page_size=2')
        self.assertEqual([row['reason'] for row in response.json()['results']],['理由2'])

    def test_drafts_not_exposed_readonly_page_and_admin_auth_required(self):
        draft=Activity.objects.create(title='隐藏草稿',start_at=self.now,scheduled_end_at=self.now+timedelta(days=2),created_by=self.admin)
        self.assertNotContains(self.client.get('/activities/', follow=True),'隐藏草稿')
        self.assertNotContains(self.client.get('/activities/history/'),'隐藏草稿')
        self.assertEqual(self.client.get(f'/activities/{draft.pk}/').status_code,404)
        self.period.status='paused';self.period.save()
        self.assertNotContains(self.client.get(f'/activities/{self.period.pk}/'),'data-action="like"')
        self.assertContains(self.client.get(f'/activities/{self.period.pk}/recommend/'),'该活动不可提交')
        self.assertEqual(self.post('/api/v1/admin/activities/',{}).status_code,401)

    def test_activity_idempotency_and_csrf_strict_copy_flag(self):
        key=str(uuid.uuid4());self.submit(key=key);self.submit(key=key)
        self.assertEqual(activities.recs(self.period.pk).count(),1)
        self.assertEqual(self.submit(reason='不同',key=key).status_code,409)
        self.assertEqual(self.submit(copy=1).status_code,400)
        browser=Client(enforce_csrf_checks=True)
        self.assertEqual(self.submit(browser=browser).status_code,403)

    def test_activity_duplicate_creation_override_is_rejected_without_partial_writes(self):
        response=self.post(f'/api/v1/activities/{self.period.pk}/recommendations/',{
            'work_id':None,'title':self.work.display_title,'reason':'重复申请','confirmed_unmatched':True,'copy_public_reason':True})
        self.assertEqual(response.status_code,409)
        self.assertEqual(Work.objects.count(),1)
        self.assertFalse(ActivityWork.objects.exists());self.assertFalse(Recommendation.objects.exists())
        self.assertFalse(PublicRecommendation.objects.exists());self.assertFalse(PublicLike.objects.exists())

    def test_activity_partial_suggestion_can_be_declined_with_manual_metadata(self):
        data={'work_id':None,'title':'群友','reason':'另一部作品','confirmed_unmatched':False,
            'copy_public_reason':False,'metadata':{'description':'手工简介','tags':['奇幻']}}
        path=f'/api/v1/activities/{self.period.pk}/recommendations/'
        self.assertEqual(self.post(path,data).status_code,409)
        response=self.post(path,{**data,'confirmed_unmatched':True})
        self.assertEqual(response.status_code,200,response.content)
        work_id=response.json()['work_id']
        from booklist import catalog
        self.assertEqual(catalog.work_detail(work_id)['description'],'手工简介')
        self.assertEqual(activities.recs(self.period.pk).filter(work_id=work_id).count(),1)


class MonthlyConcurrentTests(TransactionTestCase):
    def _fixture_teardown(self):
        with connection.cursor() as cursor:
            triggers=cursor.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'").fetchall()
            for name,_ in triggers:cursor.execute('DROP TRIGGER "'+name.replace('"','""')+'"')
        try:super()._fixture_teardown()
        finally:
            with connection.cursor() as cursor:
                for _,sql in triggers:cursor.execute(sql)

    def concurrent(self, values, operation):
        barrier=Barrier(2)
        def run(value):
            connections.close_all();barrier.wait(timeout=10)
            try:return operation(value)
            except services.DomainError as exc:return exc.code
            finally:connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(run,values))

    def test_two_simultaneous_schedules_cannot_overlap(self):
        admin=services.initialize_admin('owner','Monthly-Concurrency!Testing-63')
        now=timezone.now()
        ids=[Activity.objects.create(title=str(index),start_at=now+timedelta(hours=1),scheduled_end_at=now+timedelta(hours=2),created_by=admin).pk for index in range(2)]
        def arrange(pk):activity_admin.action(admin,pk,'schedule','安排');return 'scheduled'
        self.assertEqual(sorted(self.concurrent(ids,arrange)),['activity_conflict','scheduled'])
        self.assertEqual(Activity.objects.filter(status='scheduled').count(),1)

    def test_two_simultaneous_recommenders_share_one_snapshot(self):
        from booklist.models import AnonymousClient
        admin=services.initialize_admin('owner','Monthly-Concurrency!Testing-63');now=timezone.now()
        period=Activity.objects.create(title='并发活动',status='active',start_at=now-timedelta(hours=1),started_at=now-timedelta(hours=1),scheduled_end_at=now+timedelta(hours=1),created_by=admin)
        work=Work.objects.create(original_submitted_title='同一作品')
        ids=[services.issue_anonymous()[1].pk for _ in range(2)]
        data={'work_id':work.pk,'title':'同一作品','reason':'','confirmed_unmatched':False,'copy_public_reason':False}
        def recommend(pk):
            person=AnonymousClient.objects.get(pk=pk)
            return services.idempotent(person,'monthly.concurrent',str(uuid.uuid4()),data,lambda:activities.submit(period.pk,person,data))['status']
        self.assertEqual(self.concurrent(ids,recommend),['saved','saved'])
        self.assertEqual((ActivityWork.objects.count(),Recommendation.objects.count(),PublicRecommendation.objects.count()),(1,2,2))
