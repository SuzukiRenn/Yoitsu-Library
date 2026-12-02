import json
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from booklist import accounts, course_story, public_booklist
from booklist.course_find import ranked_matches
from booklist.models import Recommendation, Work, WorkAlias

QUERY = '我想看一些有关旅行的，同时我很喜欢主角之间有的小互动'
FACETS = [{'label': '旅行', 'terms': ['结伴上路', '踏上旅程']},
          {'label': '主角互动', 'terms': ['拌嘴', '斗嘴', '互相打趣']}]
STORY = {'mode': 'story', 'keywords': [], 'tags': [], 'exclude': [], 'facets': FACETS}


@override_settings(COURSE_DEEPSEEK_KEY='test-only')
class StorySearchTests(TestCase):
    def setUp(self):
        self.title = Work.objects.create(original_submitted_title='天国旅行')
        self.book = Work.objects.create(original_submitted_title='北方的信',
            wenku8_description='商人与少女结伴上路。每次议价，两个人都忍不住拌嘴。')
        self.hidden = Work.objects.create(original_submitted_title='隐去', hidden_at=timezone.now(),
            wenku8_description='结伴上路的人总爱斗嘴。')

    def test_story_ranking_evidence_and_return(self):
        def model(prompt, payload, limit):
            if prompt == course_story.INTENT_PROMPT:
                self.assertEqual(payload, QUERY)
                return STORY
            works = json.loads(payload)['works']
            self.assertEqual([w['id'] for w in works], [self.book.pk])
            return {'matches': [[self.book.pk, 0, 0], [self.book.pk, 1, 1]]}
        with patch('booklist.course_find.ask_model', side_effect=model) as ask:
            response = self.client.post('/find-books/', {'mode': 'ai', 'query': QUERY}, follow=True)
            results = response.context['results']
            self.assertEqual([r['id'] for r in results], [self.book.pk, self.title.pk])
            self.assertIn('简介「每次议价，两个人都忍不住拌嘴。」', results[0]['evidence'])
            self.assertEqual(results[1]['missing'], ['主角互动'])
            url = response.context['search_url']
            self.book.wenku8_description = '商人与少女结伴上路。'
            self.book.save()
            self.assertNotContains(self.client.get(url), '每次议价')
            self.book.hidden_at = timezone.now()
            self.book.save()
            self.assertNotContains(self.client.get(url), '北方的信')
            self.assertEqual(ask.call_count, 2)

    def test_second_request_timeout_and_budget(self):
        for exhausted in (False, True):
            with self.subTest(exhausted=exhausted), patch('booklist.course_find.reserve_model_budget',
                    side_effect=[None, ValueError()] if exhausted else [None, None]), patch(
                    'booklist.course_find.ask_model', side_effect=[STORY, TimeoutError()]) as ask:
                result = self.client.post('/find-books/', {'mode':'ai', 'query':QUERY}, follow=True)
                self.assertEqual(result.context['results'][0]['id'], self.book.pk)
                self.assertEqual(ask.call_count, 1 if exhausted else 2)

    def test_lookup(self):
        Work.objects.create(original_submitted_title='天国旅行外传')
        with patch('booklist.course_find.ask_model', return_value={
                'mode':'lookup', 'keywords':['天国旅行'], 'tags':[], 'exclude':[], 'facets':[]}) as ask:
            result = self.client.post('/find-books/', {'mode':'ai', 'query':'天国旅行'}, follow=True)
            self.assertEqual(result.context['results'][0]['id'], self.title.pk)
            self.assertEqual(ask.call_count, 1)

    def test_five_preferences_and_offline_search(self):
        query = '我想看转生类型，但是世界观要严谨，喜欢女性视角一点，最好能得过奖，主角喜欢看书'
        labels = ['转生', '世界观严谨', '女性视角', '获奖', '看书']
        facets = [dict(label=s, terms=[], optional=s in ('女性视角', '获奖')) for s in labels]
        works = [Work.objects.create(original_submitted_title=f'书房记事{n}',
                 wenku8_description='主角转生后依然喜欢看书。') for n in range(6)]
        bonus = Work.objects.create(original_submitted_title='都市故事', wenku8_description='女性视角的获奖作品。')
        for offline in (False, True):
            replies = [TimeoutError()] if offline else [dict(STORY, facets=facets), TimeoutError()]
            with self.subTest(offline=offline), patch('booklist.course_find.ask_model', side_effect=replies) as ask:
                page = self.client.post('/find-books/', {'mode':'ai','query':query}, follow=True)
                self.assertEqual(page.context['intent']['keywords'], labels)
                self.assertEqual(page.context['intent']['optional'], ['女性视角','获奖'])
                self.assertEqual(page.context['results'][0]['id'], works[0].pk)
                self.assertIn('获奖', page.context['results'][0]['missing'])
                if offline:
                    self.assertContains(page, '智能解析超时')
                second = self.client.get(page.context['next_url'])
                self.assertEqual(second.context['results'][-1]['id'], bonus.pk)
                edited = self.client.post(page.context['search_url'], dict(mode='conditions',query=query,
                    keywords='，'.join(labels),tags='',exclude='都市'), follow=True)
                self.assertEqual(edited.context['intent']['optional'], ['女性视角','获奖'])
                self.assertEqual(ask.call_count, len(replies))

    def test_offline_search_preserves_exclusions(self):
        keep = Work.objects.create(original_submitted_title='王国日记', wenku8_description='转生成为骑士。')
        Work.objects.create(original_submitted_title='城堡夜话', wenku8_description='转生后遭遇恐怖事件。')
        with patch('booklist.course_find.ask_model', side_effect=TimeoutError()) as ask:
            page = self.client.post('/find-books/', {'mode':'ai','query':'我想看转生类型，但不要恐怖'}, follow=True)
            self.assertEqual([r['id'] for r in page.context['results']], [keep.pk])
            ask.assert_called_once()

    def test_public_reasons_and_revocation(self):
        _, session = accounts.register('story_reader', '读者', 'CourseDemo!owner92')
        principal = session.account.principal
        public_booklist.set_relation(self.title, principal, 'recommend', True)
        reason = Recommendation.objects.create(work=self.title, anonymous_client=principal, scope='public',
                                               reason='两个人一路拌嘴。')
        intent = dict(STORY, keywords=['主角互动'], facets={'主角互动':['拌嘴']})
        def title_evidence():
            return [r[4] for r in ranked_matches(intent) if r[1] == self.title]
        self.assertEqual(title_evidence(), [[('读者推荐', reason.reason, '')]])
        for field, value in [('contains_spoilers', True), ('text_hidden_at', timezone.now()),
                             ('reason', '联系 reader@example.org 一路拌嘴。')]:
            original = getattr(reason, field)
            setattr(reason, field, value)
            reason.save()
            self.assertEqual(title_evidence(), [])
            setattr(reason, field, original)
        reason.save()
        public_booklist.set_relation(self.title, principal, 'recommend', False)
        self.assertEqual(title_evidence(), [])

    def test_review_size_and_references(self):
        candidates = [(10, n, [('简介', '同行。')]) for n in range(50)]
        def reject(prompt, payload, limit):
            self.assertEqual(len(json.loads(payload)['works']), course_story.MAX_CANDIDATES)
            return {'matches': [[49, 0, 0]]}
        with self.assertRaises(ValueError):
            course_story.review_candidates({'keywords':['旅行']}, candidates, reject)


    def test_semantic_reference_finds_interaction_without_literal_and_survives_paging(self):
        self.book.wenku8_description = '商人与少女结伴上路。她笑他算错了车钱，他悄悄把算盘推回她面前。'
        self.book.save()
        for n in range(6):
            Work.objects.create(original_submitted_title=f'旅行随笔{n}')
        def model(prompt, payload, limit):
            if prompt == course_story.INTENT_PROMPT:
                return STORY
            works = json.loads(payload)['works']
            ref = next(w for w in works if w['id'] == self.book.pk)
            self.assertIn('她笑他算错了车钱，他悄悄把算盘推回她面前。', ref['passages'])
            return {'matches': [[self.book.pk, 0, 0], [self.book.pk, 1, 1]]}
        with patch('booklist.course_find.ask_model', side_effect=model) as ask:
            first = self.client.post('/find-books/', {'mode':'ai', 'query':QUERY}, follow=True)
            self.assertEqual(first.context['results'][0]['missing'], [])
            self.assertContains(first, '她笑他算错了车钱')
            self.assertEqual(self.client.get(first.context['next_url']).context['paging'].number, 2)
            adjusted = self.client.post(first.context['search_url'], {'mode':'conditions','query':QUERY,
                'keywords':'旅行,主角互动','exclude':'随笔','tags':''}, follow=True)
            self.assertContains(adjusted, '她笑他算错了车钱')
            self.assertEqual(ask.call_count, 2)

    def test_nomination_recovers_unlisted_book_and_labels_uncertainty(self):
        book = Work.objects.create(original_submitted_title='狼与香辛料(狼与辛香料)',
            wenku8_author='支仓冻砂', wenku8_description='北方的麦子成熟了。')
        partial = Work.objects.create(original_submitted_title='教室日记',
            wenku8_description='两个同桌总是斗嘴。')
        names = [{'title': '狼与香辛料', 'author': '支仓冻砂', 'facets': [0, 1]},
                 {'title': '不存在的书名', 'author': '作者', 'facets': [0, 1]}]
        def model(prompt, payload, limit):
            if prompt == course_story.INTENT_PROMPT:
                return dict(STORY, nominations=names)
            self.assertIn(book.pk, [item['id'] for item in json.loads(payload)['works']])
            return {'matches': [[self.book.pk, 0, 0], [self.book.pk, 1, 1], [partial.pk, 1, 0]]}
        with patch('booklist.course_find.ask_model', side_effect=model) as ask:
            page = self.client.post('/find-books/', {'mode': 'ai', 'query': QUERY}, follow=True)
            rows = page.context['results']
            self.assertEqual([r['id'] for r in rows[:3]], [self.book.pk, book.pk, partial.pk])
            self.assertEqual([r['group'] for r in rows[:3]], ['原文有据', 'AI 提名', '部分符合'])
            self.assertEqual(rows[1]['support'], [])
            self.assertEqual(rows[1]['inferred'], ['旅行', '主角互动'])
            self.assertContains(page, 'AI 推测 · 旅行、主角互动')
            self.assertNotContains(page, '不存在的书名')
            book.hidden_at = timezone.now()
            book.save()
            self.assertNotContains(self.client.get(page.context['search_url']), '狼与辛香料')
            self.assertEqual(ask.call_count, 2)

    def test_mixed_evidence_alias_and_exclusions(self):
        book = Work.objects.create(original_submitted_title='行商手记', wenku8_author='某作者',
                                  wenku8_description='商人与少女结伴上路。')
        WorkAlias.objects.create(work=book, alias='北路', normalized_alias='北路')
        name = {'title':'北路', 'author':'某作者', 'facets':[0, 1]}
        with patch('booklist.course_find.ask_model', side_effect=[
                dict(STORY, nominations=[name]), {'matches':[[book.pk, 0, 0]]}]) as ask:
            page = self.client.post('/find-books/', {'mode':'ai','query':QUERY}, follow=True)
            row = next(r for r in page.context['results'] if r['id'] == book.pk)
            self.assertEqual(row['support'][0]['labels'], ['旅行'])
            self.assertEqual(row['inferred'], ['主角互动'])
            self.assertContains(page, '旅行 · 简介「商人与少女结伴上路。」')
            page = self.client.post(page.context['search_url'], {'mode':'conditions','query':QUERY,
                'keywords':'旅行,主角互动','tags':'','exclude':'北路'}, follow=True)
            self.assertNotContains(page, '行商手记')
            self.assertEqual(ask.call_count, 2)

    def test_rejects_ambiguous_wrong_author_and_archived_alias(self):
        name = {'title':'潮声', 'author':'作家甲', 'facets':[0,1]}
        same = Work.objects.create(original_submitted_title='潮声', wenku8_author='作家甲')
        Work.objects.create(original_submitted_title='潮声', wenku8_author='作家甲')
        Work.objects.create(original_submitted_title='暗夜', wenku8_author='作家乙')
        WorkAlias.objects.create(work=same, alias='旧译', normalized_alias='旧译', archived_at=timezone.now())
        names = [name, dict(name,title='暗夜'), dict(name,title='旧译')]
        with patch('booklist.course_find.ask_model', side_effect=[dict(STORY,nominations=names),
                                                                   {'matches':[]}]):
            page = self.client.post('/find-books/', {'mode':'ai','query':QUERY}, follow=True)
            for title in ('潮声','暗夜','旧译'):
                self.assertNotContains(page,title)

    def test_ignore_bad_nominations_and_cap(self):
        valid = {'title':'一册书', 'author':'作者', 'facets':[0]}
        self.assertEqual(len(course_story.nominations([valid] * 20, 2)), 8)
        self.assertEqual(course_story.nominations([None, dict(valid,facets=[True]), dict(valid,facets=[2]),
                         dict(valid,author=''), valid], 2), [valid])
