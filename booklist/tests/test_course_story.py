import json
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from booklist import accounts, course_story, public_booklist
from booklist.course_find import ranked_matches
from booklist.models import Recommendation, Work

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
