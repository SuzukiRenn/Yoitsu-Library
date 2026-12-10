from unittest.mock import patch
from django.conf import settings
from django.test import TestCase, Client
from django.utils import timezone

from booklist import accounts, public_booklist, rankings, services
from booklist.models import Favorite, Work


class FavoritesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.token, session = accounts.register('shelf_reader', '读者', 'IdentityDemo!owner92')
        cls.owner = session.account
        cls.other_token, _ = accounts.register('shelf_other', '他人', 'IdentityDemo!other92')
        cls.work = Work.objects.create(original_submitted_title='私藏的游记')

    def setUp(self):
        self.client.cookies[settings.ACCOUNT_COOKIE] = self.token
        self.key = f'w:{self.work.pk}'

    def save(self, target, saved=True):
        return self.client.post('/api/v1/account/favorites/save/',
            {'target': target, 'saved': saved, 'account_id': self.owner.pk}, content_type='application/json')

    def test_private_idempotent_favorites_and_page(self):
        self.assertContains(self.client.get('/'), 'href="/account/shelf/"')
        for _ in range(2):
            self.assertEqual(self.save(self.key).status_code, 200)
        self.assertEqual(Favorite.objects.count(), 1)
        self.assertFalse(public_booklist.recommendations().exists())
        self.assertContains(self.client.get('/account/shelf/'), self.work.display_title)
        self.assertEqual(self.client.get('/api/v1/account/favorites/').json()['targets'], [self.key])
        self.client.cookies[settings.ACCOUNT_COOKIE] = self.other_token
        self.assertNotContains(self.client.get('/account/shelf/'), self.work.display_title)
        self.assertEqual(self.save(self.key, False).status_code, 409)
        self.client.cookies[settings.ACCOUNT_COOKIE] = self.token
        self.assertEqual(self.save(self.key, False).status_code, 200)
        self.assertContains(self.client.get('/account/shelf/'), '书架还是空的')

    def test_visibility_authentication_and_csrf(self):
        guest = Client()
        self.assertEqual(guest.get('/account/shelf/').status_code, 302)
        self.assertEqual(guest.get('/api/v1/account/favorites/').status_code, 401)
        strict = Client(enforce_csrf_checks=True)
        strict.cookies[settings.ACCOUNT_COOKIE] = self.token
        self.assertEqual(strict.post('/api/v1/account/favorites/save/', {}, content_type='application/json').status_code, 403)
        self.save(self.key)
        self.work.hidden_at = timezone.now()
        self.work.save()
        self.assertEqual(self.save(self.key).status_code, 404)
        self.assertNotContains(self.client.get('/account/shelf/'), self.work.display_title)

    def test_ranking_only_then_bound_work(self):
        key = next(iter(rankings.dataset()['works']))
        with patch('booklist.rankings.catalog_bindings', return_value={}):
            self.assertEqual(self.save('r:' + key).status_code, 200)
            self.assertContains(self.client.get('/account/shelf/'), '/rankings/#book-' + key)
        with patch('booklist.rankings.catalog_bindings', return_value={key: self.work}):
            self.assertEqual(self.save(self.key).status_code, 200)
            self.assertEqual(Favorite.objects.count(), 1)
            self.assertContains(self.client.get('/account/shelf/'), self.work.display_title)
            self.assertEqual(self.save('r:' + key, False).status_code, 200)
            self.assertFalse(Favorite.objects.exists())

    def test_detail_shows_favorite_star_and_shelf_return(self):
        public_booklist.set_relation(self.work, self.owner.principal, 'recommend', True)
        detail = f'/works/{self.work.pk}/'
        response = self.client.get(detail)
        self.assertContains(response, f'data-target="{self.key}"')
        self.assertContains(response, 'data-action="recommend"')
        shelf = self.client.get(detail, {'from': '/account/shelf/?page=2'})
        self.assertContains(shelf, 'href="/account/shelf/?page=2"')

    def test_admin_readers_show_reader_number_and_support_number_search(self):
        services.initialize_admin('readers-admin', 'AdminPass!202699')
        admin_token, _ = services.login('readers-admin', 'AdminPass!202699')
        admin_client = Client()
        admin_client.cookies[settings.ADMIN_COOKIE] = admin_token
        self.owner.email_verified_at = timezone.now()
        self.owner.save(update_fields=['email_verified_at'])
        page = admin_client.get('/manage/readers/', {'q': f'#{self.owner.pk}'})
        self.assertContains(page, f'读者 #{self.owner.pk}')
        self.assertNotContains(page, f'@{self.owner.username}')
        self.assertNotContains(page, '他人')
