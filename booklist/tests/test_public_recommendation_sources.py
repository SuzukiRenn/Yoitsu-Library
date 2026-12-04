from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.test import TestCase
from django.utils import timezone

from booklist import activities, activity_admin, merging, moderation, public_booklist as books, services
from booklist.models import Activity, Recommendation, Work


class PublicRecommendationSourceTests(TestCase):
    def setUp(self):
        self.admin = services.initialize_admin('sources-admin', 'Testing-Sources!49')
        token, self.reader = services.issue_anonymous()
        self.client.cookies[settings.ANONYMOUS_COOKIE] = token
        _, self.other = services.issue_anonymous()
        self.a = Work.objects.create(wenku8_book_id=101010, identity_status='matched', wenku8_title='来源作品甲')
        self.b = Work.objects.create(wenku8_book_id=101011, identity_status='matched', wenku8_title='来源作品乙')

    def period(self, sync=True):
        now = timezone.now()
        return Activity.objects.create(title='来源测试', start_at=now-timedelta(hours=1),
            started_at=now-timedelta(hours=1), scheduled_end_at=now+timedelta(days=1),
            status='active', sync_public=sync, created_by=self.admin)

    def join(self, period, work, reader=None):
        data = {'work_id':work.pk, 'title':work.display_title, 'reason':'', 'confirmed_unmatched':False,
                'copy_public_reason':False}
        return activities.submit(period.pk, reader or self.reader, data)

    def count(self, work):
        return books.recommendations().filter(work=work).count()

    def test_direct_and_activity_sources_count_distinct_readers(self):
        period = self.period()
        books.set_relation(self.a,self.reader,'recommend',True)
        self.join(period,self.a)
        self.join(period,self.b)
        self.join(period,self.b)
        self.assertEqual((self.count(self.a),self.count(self.b)),(1,1))
        books.set_relation(self.b,self.other,'recommend',True)
        activities.withdraw(period.pk,self.a.pk,self.reader)
        activities.withdraw(period.pk,self.b.pk,self.reader)
        self.assertEqual((self.count(self.a),self.count(self.b)),(1,1))
        self.assertTrue(books.recommendations().filter(work=self.b,anonymous_client=self.other).exists())
        self.assertFalse(books.recommendations().filter(work=self.b,anonymous_client=self.reader).exists())

    def test_ended_sync_source_keeps_public_count_only_period_does_not(self):
        previous = self.period()
        self.join(previous,self.b)
        activity_admin.action(self.admin,previous.pk,'end','结束旧活动')
        current = self.period()
        self.join(current,self.b)
        activities.withdraw(current.pk,self.b.pk,self.reader)
        self.assertEqual(self.count(self.b),1)
        with self.assertRaises(services.DomainError):
            activities.withdraw(previous.pk,self.b.pk,self.reader)
        activity_admin.action(self.admin,current.pk,'end','结束当前活动')
        only = self.period(sync=False)
        self.join(only,self.a)
        self.assertEqual(self.count(self.a),0)

    def test_activity_only_last_reader_retires_public_and_saves_history(self):
        period = self.period()
        self.join(period,self.a)
        books.set_relation(self.a,self.reader,'like',True)
        activities.withdraw(period.pk,self.a.pk,self.reader)
        self.assertEqual(self.count(self.a),0)
        self.assertFalse(books.likes().filter(work=self.a).exists())
        self.assertTrue(Recommendation.objects.filter(activity=period,withdrawn_at__isnull=False).exists())

    def test_public_cancel_keeps_activity_and_direct_rerecommend_is_independent(self):
        period = self.period()
        self.join(period,self.a)
        books.set_relation(self.a,self.other,'recommend',True)
        path = f'/api/v1/public/works/{self.a.pk}/recommend/'
        def send(data):
            return self.client.post(path,data,content_type='application/json',HTTP_IDEMPOTENCY_KEY=str(uuid4()))
        prompt = send({'enabled':False})
        self.assertEqual(prompt.status_code,409,prompt.content)
        confirmation = prompt.json()['error']['confirmation']
        self.assertIn('全部公共推荐来源',confirmation['message'])
        self.assertEqual(send({'enabled':False,'confirmation':confirmation['token']}).status_code,200)
        self.assertTrue(activities.recs(period.pk).exists())
        self.join(period,self.a)
        self.assertEqual(self.count(self.a),1)
        self.assertEqual(send({'enabled':True}).status_code,200)
        activities.withdraw(period.pk,self.a.pk,self.reader)
        self.assertEqual(self.count(self.a),2)

    def test_approved_pending_source_survives_merge_and_undo(self):
        period = self.period()
        pending = Work.objects.create(original_submitted_title='待核查测试', review_status='pending')
        from booklist.models import PendingActivitySubmission
        PendingActivitySubmission.objects.create(work=pending, activity=period, anonymous_client=self.reader,
                                                  reason='', sync_public=True)
        books.set_relation(self.a,self.reader,'recommend',True)
        proposal = merging.plan(self.a.pk,pending.pk)
        operation = merging.merge(self.admin,self.a.pk,pending.pk,{},proposal['version'],'同一作品核对')
        source = activities.recs(period.pk).get(work=self.a)
        self.assertEqual(source.public_source,books.recommendations().get(work=self.a))
        merging.undo(self.admin,operation.pk,'撤销合并测试')
        self.assertFalse(activities.recs(period.pk).exists())
        self.assertEqual(self.count(self.a),1)
        self.assertEqual(self.count(pending),0)

    def test_activity_moderation_removes_only_its_public_source(self):
        period = self.period()
        self.join(period,self.a)
        row = activities.recs(period.pk).get(work=self.a)
        moderation.moderate_reason(self.admin,row.pk,'invalidate','活动推荐失效')
        self.assertEqual(self.count(self.a),0)
