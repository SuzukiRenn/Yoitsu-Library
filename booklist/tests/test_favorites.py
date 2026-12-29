import struct
import zlib
from unittest.mock import patch
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client
from django.utils import timezone

from booklist import accounts, favorites, public_booklist, rankings, services
from booklist.models import Favorite, Work


def make_png(width, height):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    raw = b''.join(b'\x00' + b'\xd8\xd8\xc8' * width for _ in range(height))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')


class FavoritesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.token, session = accounts.register('shelf_reader', '青岚', 'IdentityDemo!owner92')
        cls.owner = session.account
        cls.other_token, other_session = accounts.register('shelf_other', '林川', 'IdentityDemo!other92')
        cls.other = other_session.account
        cls.work = Work.objects.create(original_submitted_title='私藏的游记')
        cls.second_work = Work.objects.create(original_submitted_title='冬夜的灯塔')

    def setUp(self):
        self.client.cookies[settings.ACCOUNT_COOKIE] = self.token
        self.key = f'w:{self.work.pk}'
        self.second_key = f'w:{self.second_work.pk}'

    def save(self, target, saved=True, status=None):
        payload = {'target': target, 'saved': saved, 'account_id': self.owner.pk}
        if status is not None:
            payload['status'] = status
        return self.client.post('/api/v1/account/favorites/save/', payload, content_type='application/json')

    def test_private_idempotent_favorites_and_page(self):
        self.assertContains(self.client.get('/'), 'href="/account/shelf/"')
        for _ in range(2):
            self.assertEqual(self.save(self.key).status_code, 200)
        self.assertEqual(Favorite.objects.count(), 1)
        self.assertFalse(public_booklist.recommendations().exists())
        self.assertContains(self.client.get('/account/shelf/'), self.work.display_title)
        state = self.client.get('/api/v1/account/favorites/').json()
        self.assertEqual(state['targets'], [self.key])
        self.assertEqual(state['statuses'], {self.key: 'want'})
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
        self.assertEqual(strict.post('/api/v1/account/favorites/custom/', {}, content_type='application/json').status_code, 403)
        self.assertEqual(strict.post('/api/v1/account/favorites/visibility/', {}, content_type='application/json').status_code, 403)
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
        # Active reader name links to /readers/<id>/ even when profile is hidden (visitors see the 403 hidden page).
        self.assertContains(response, f'href="/readers/{self.owner.pk}/"')
        # Disabled account name does not link to a reader profile.
        self.owner.is_active = False
        self.owner.save(update_fields=['is_active'])
        self.assertNotContains(Client().get(detail), f'href="/readers/{self.owner.pk}/"')
        self.owner.is_active = True
        self.owner.save(update_fields=['is_active'])
        shelf = self.client.get(detail, {'from': '/account/shelf/?page=2'})
        self.assertContains(shelf, 'href="/account/shelf/?page=2"')

    def test_reading_status_toggle_and_filtering(self):
        self.assertEqual(self.save(self.key).status_code, 200)
        self.assertEqual(self.save(self.second_key, True, status='done').status_code, 200)
        # Switch first work from want -> reading -> done.
        resp = self.client.post('/api/v1/account/favorites/status/', {
            'account_id': self.owner.pk, 'target': self.key, 'status': 'reading',
        }, content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'reading')
        self.assertEqual(resp.json()['status_label'], '在读')
        reading_page = self.client.get('/account/shelf/', {'status': 'reading'})
        self.assertContains(reading_page, self.work.display_title)
        self.assertNotContains(reading_page, self.second_work.display_title)
        resp = self.client.post('/api/v1/account/favorites/status/', {
            'account_id': self.owner.pk, 'target': self.key, 'status': 'done',
        }, content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'done')
        # Switch second work back to want.
        resp = self.client.post('/api/v1/account/favorites/status/', {
            'account_id': self.owner.pk, 'target': self.second_key, 'status': 'want',
        }, content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        # Invalid status rejected.
        bad = self.client.post('/api/v1/account/favorites/status/', {
            'account_id': self.owner.pk, 'target': self.key, 'status': 'dropped',
        }, content_type='application/json')
        self.assertEqual(bad.status_code, 400)
        # Filter pages match exact status buckets.
        want_page = self.client.get('/account/shelf/', {'status': 'want'})
        self.assertContains(want_page, self.second_work.display_title)
        self.assertNotContains(want_page, self.work.display_title)
        done_page = self.client.get('/account/shelf/', {'status': 'done'})
        self.assertContains(done_page, self.work.display_title)
        self.assertNotContains(done_page, self.second_work.display_title)
        # State endpoint exposes updated statuses.
        statuses = self.client.get('/api/v1/account/favorites/').json()['statuses']
        self.assertEqual(statuses, {self.key: 'done', self.second_key: 'want'})

    def test_private_custom_entry_isolated_from_catalog_and_removable(self):
        works_before = Work.objects.count()
        created = self.client.post('/api/v1/account/favorites/custom/', {
            'account_id': self.owner.pk, 'title': '未收录的私人想看', 'author': '匿名作者', 'status': 'want',
        }, content_type='application/json')
        self.assertEqual(created.status_code, 200, created.content)
        target = created.json()['target']
        self.assertTrue(target.startswith('c:'))
        # Must never insert into public Work table.
        self.assertEqual(Work.objects.count(), works_before)
        # Duplicate custom title rejected (case-insensitive).
        dup = self.client.post('/api/v1/account/favorites/custom/', {
            'account_id': self.owner.pk, 'title': '  未收录的私人想看  ',
        }, content_type='application/json')
        self.assertEqual(dup.status_code, 409)
        # Control characters and empty title rejected.
        for bad_title in ('', '   ', '含控制\x07字符'):
            res = self.client.post('/api/v1/account/favorites/custom/', {
                'account_id': self.owner.pk, 'title': bad_title,
            }, content_type='application/json')
            self.assertEqual(res.status_code, 400)
        # Visible on owner's shelf, hidden from other user.
        shelf_page = self.client.get('/account/shelf/')
        self.assertContains(shelf_page, '未收录的私人想看')
        self.assertContains(shelf_page, '私人登记 · 仅自己可见')
        # Toggle status on custom entry.
        toggled = self.client.post('/api/v1/account/favorites/status/', {
            'account_id': self.owner.pk, 'target': target, 'status': 'done',
        }, content_type='application/json')
        self.assertEqual(toggled.status_code, 200)
        self.assertEqual(toggled.json()['status'], 'done')
        # Another account cannot modify or remove owner's custom entry.
        other_client = Client()
        other_client.cookies[settings.ACCOUNT_COOKIE] = self.other_token
        self.assertEqual(other_client.post('/api/v1/account/favorites/remove/', {
            'account_id': self.other.pk, 'target': target,
        }, content_type='application/json').status_code, 404)
        # Owner removes custom entry cleanly.
        removed = self.client.post('/api/v1/account/favorites/remove/', {
            'account_id': self.owner.pk, 'target': target,
        }, content_type='application/json')
        self.assertEqual(removed.status_code, 200)
        self.assertNotContains(self.client.get('/account/shelf/'), '未收录的私人想看')

    def test_public_reader_profile_visibility_and_custom_entry_privacy(self):
        self.owner.qq_email = '123456789@qq.com'
        self.owner.save(update_fields=['qq_email'])
        public_booklist.set_relation(self.work, self.owner.principal, 'recommend', True)
        self.save(self.work and self.key, True, status='want')
        self.save(self.second_key, True, status='done')
        self.client.post('/api/v1/account/favorites/custom/', {
            'account_id': self.owner.pk, 'title': '绝对保密的手写书名', 'author': '私密作者', 'status': 'want',
        }, content_type='application/json')

        guest = Client()
        # Active reader's name is clickable on work cards/details even when profile is hidden; visiting shows 403 hidden page.
        work_page_html = guest.get(f'/works/{self.work.pk}/')
        self.assertContains(work_page_html, f'href="/readers/{self.owner.pk}/"')
        hidden_page = guest.get(f'/readers/{self.owner.pk}/')
        self.assertEqual(hidden_page.status_code, 403)
        self.assertContains(hidden_page, '该读者已隐藏个人主页', status_code=403)
        self.assertNotContains(hidden_page, '青岚', status_code=403)
        self.assertNotContains(hidden_page, 'shelf_reader', status_code=403)
        self.assertNotContains(hidden_page, '123456789@qq.com', status_code=403)
        self.assertNotContains(hidden_page, self.work.display_title, status_code=403)
        missing_page = guest.get('/readers/999999/')
        self.assertEqual(missing_page.status_code, 404)
        self.assertContains(missing_page, '未找到该读者主页', status_code=404)
        owner_preview = self.client.get(f'/readers/{self.owner.pk}/')
        self.assertEqual(owner_preview.status_code, 200)
        self.assertContains(owner_preview, '预览模式（尚未公开，仅自己可见）')

        # Enable public profile visibility via API.
        prof_vis = self.client.post('/api/v1/account/profile/visibility/', {
            'account_id': self.owner.pk, 'public_profile': True,
        }, content_type='application/json')
        self.assertEqual(prof_vis.status_code, 200)
        self.assertTrue(prof_vis.json()['public_profile'])

        # Public profile enabled, public_shelf still False.
        profile_home = guest.get(f'/readers/{self.owner.pk}/')
        self.assertEqual(profile_home.status_code, 200)
        self.assertContains(profile_home, '青岚')
        self.assertContains(profile_home, self.work.display_title)
        self.assertNotContains(profile_home, 'TA 的书架')
        self.assertNotContains(profile_home, 'shelf_reader')
        self.assertNotContains(profile_home, '123456789@qq.com')
        # Direct ?tab=shelf while private must not leak items or counts.
        private_tab = guest.get(f'/readers/{self.owner.pk}/', {'tab': 'shelf'})
        self.assertContains(private_tab, '该读者暂未公开书架')
        self.assertNotContains(private_tab, self.second_work.display_title)
        self.assertNotContains(private_tab, '绝对保密的手写书名')

        # Enable public shelf visibility.
        vis = self.client.post('/api/v1/account/favorites/visibility/', {
            'account_id': self.owner.pk, 'public_shelf': True,
        }, content_type='application/json')
        self.assertEqual(vis.status_code, 200)
        self.assertTrue(vis.json()['public_shelf'])

        # Public shelf shows catalog items & status filter, NEVER private custom entry or interactive star buttons.
        public_tab = guest.get(f'/readers/{self.owner.pk}/', {'tab': 'shelf'})
        self.assertContains(public_tab, 'TA 的书架')
        self.assertContains(public_tab, self.work.display_title)
        self.assertContains(public_tab, self.second_work.display_title)
        self.assertNotContains(public_tab, '<shelf-star')
        self.assertNotContains(public_tab, '绝对保密的手写书名')
        self.assertNotContains(public_tab, '私密作者')
        # Owner previewing their own public profile sees a subtle preview note.
        owner_public_preview = self.client.get(f'/readers/{self.owner.pk}/', {'tab': 'shelf'})
        self.assertContains(owner_public_preview, '正在预览他人看到的公开主页')
        self.assertNotContains(owner_public_preview, '<shelf-star')
        # Done filter on public profile works and excludes want items.
        done_public = guest.get(f'/readers/{self.owner.pk}/', {'tab': 'shelf', 'status': 'done'})
        self.assertContains(done_public, self.second_work.display_title)
        self.assertNotContains(done_public, self.work.display_title)
        # Return URL from public reader profile into work detail works safely.
        detail_from_reader = guest.get(f'/works/{self.work.pk}/', {'from': f'/readers/{self.owner.pk}/?tab=shelf'})
        self.assertContains(detail_from_reader, f'href="/readers/{self.owner.pk}/?tab=shelf"')

        # Disabled account profile returns styled not-found page (404).
        self.owner.is_active = False
        self.owner.save(update_fields=['is_active'])
        disabled_page = guest.get(f'/readers/{self.owner.pk}/')
        self.assertEqual(disabled_page.status_code, 404)
        self.assertContains(disabled_page, '未找到该读者主页', status_code=404)
        self.owner.is_active = True
        self.owner.save(update_fields=['is_active'])

    def test_shelf_drag_reorder_subset_preservation_and_public_sync(self):
        third = Work.objects.create(original_submitted_title='春天的航路')
        third_key = f'w:{third.pk}'
        self.save(self.key, True, status='want')
        self.save(self.second_key, True, status='reading')
        self.save(third_key, True, status='want')
        custom = self.client.post('/api/v1/account/favorites/custom/', {
            'account_id': self.owner.pk, 'title': '手写置顶参考', 'status': 'want',
        }, content_type='application/json').json()['target']
        # Initial order is newest-first: [custom, third, second, first].
        full_order = [self.key, third_key, custom, self.second_key]
        res = self.client.post('/api/v1/account/favorites/reorder/', {
            'account_id': self.owner.pk, 'targets': full_order,
        }, content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        html = self.client.get('/account/shelf/').content.decode('utf-8')
        positions = [html.index(f'data-shelf-entry="{k}"') for k in full_order]
        self.assertEqual(positions, sorted(positions))

        # Reordering only the 'want' subset preserves the relative slot of 'reading' (second_key).
        want_new = [custom, self.key, third_key]
        res = self.client.post('/api/v1/account/favorites/reorder/', {
            'account_id': self.owner.pk, 'targets': want_new,
        }, content_type='application/json')
        self.assertEqual(res.status_code, 200)
        expected_global = [custom, self.key, third_key, self.second_key]
        html = self.client.get('/account/shelf/').content.decode('utf-8')
        self.assertEqual([html.index(f'data-shelf-entry="{k}"') for k in expected_global],
                         sorted(html.index(f'data-shelf-entry="{k}"') for k in expected_global))

        # Public reader profile honors the exact same order (excluding custom entry).
        self.client.post('/api/v1/account/profile/visibility/', {
            'account_id': self.owner.pk, 'public_profile': True,
        }, content_type='application/json')
        self.client.post('/api/v1/account/favorites/visibility/', {
            'account_id': self.owner.pk, 'public_shelf': True,
        }, content_type='application/json')
        pub_html = Client().get(f'/readers/{self.owner.pk}/', {'tab': 'shelf'}).content.decode('utf-8')
        expected_public = [self.key, third_key, self.second_key]
        self.assertEqual([pub_html.index(f'data-reader-entry="{k}"') for k in expected_public],
                         sorted(pub_html.index(f'data-reader-entry="{k}"') for k in expected_public))

        # Newly added book (default position=0) appears at the top without breaking existing order.
        fourth = Work.objects.create(original_submitted_title='最新想读')
        fourth_key = f'w:{fourth.pk}'
        self.save(fourth_key, True, status='want')
        html = self.client.get('/account/shelf/').content.decode('utf-8')
        self.assertLess(html.index(f'data-shelf-entry="{fourth_key}"'), html.index(f'data-shelf-entry="{custom}"'))

        # Validation & ownership guards.
        self.assertEqual(self.client.post('/api/v1/account/favorites/reorder/', {
            'account_id': self.owner.pk, 'targets': [self.key, self.key],
        }, content_type='application/json').status_code, 400)
        self.assertEqual(self.client.post('/api/v1/account/favorites/reorder/', {
            'account_id': self.owner.pk, 'targets': ['w:999999'],
        }, content_type='application/json').status_code, 404)
        other_client = Client()
        other_client.cookies[settings.ACCOUNT_COOKIE] = self.other_token
        self.assertEqual(other_client.post('/api/v1/account/favorites/reorder/', {
            'account_id': self.owner.pk, 'targets': [self.key],
        }, content_type='application/json').status_code, 409)

    def test_private_custom_cover_upload_validation_isolation_and_cleanup(self):
        created = self.client.post('/api/v1/account/favorites/custom/', {
            'account_id': self.owner.pk, 'title': '自带封面的私书', 'status': 'want',
        }, content_type='application/json').json()
        target = created['target']

        # Reject fake file, oversized file, tiny dimensions, and non-custom target.
        for bad_name, bad_bytes, bad_type in [
            ('fake.png', b'<svg></svg>', 'image/png'),
            ('huge.png', make_png(100, 140) + b'0' * (30 * 1024), 'image/png'),
            ('tiny.png', make_png(20, 20), 'image/png'),
        ]:
            res = self.client.post('/api/v1/account/favorites/cover/', {
                'account_id': str(self.owner.pk), 'target': target,
                'cover': SimpleUploadedFile(bad_name, bad_bytes, content_type=bad_type),
            })
            self.assertEqual(res.status_code, 400, (bad_name, res.content))
        self.assertEqual(self.client.post('/api/v1/account/favorites/cover/', {
            'account_id': str(self.owner.pk), 'target': self.key,
            'cover': SimpleUploadedFile('ok.png', make_png(100, 140), content_type='image/png'),
        }).status_code, 400)

        # Valid upload succeeds and is strictly private to owner.
        valid = make_png(100, 140)
        uploaded = self.client.post('/api/v1/account/favorites/cover/', {
            'account_id': str(self.owner.pk), 'target': target,
            'cover': SimpleUploadedFile('cover.png', valid, content_type='image/png'),
        })
        self.assertEqual(uploaded.status_code, 200, uploaded.content)
        cover_url = uploaded.json()['cover_url']
        cover_name = cover_url.rsplit('/', 1)[-1]
        cover_path = favorites.private_cover_root() / cover_name
        self.assertTrue(cover_path.is_file())
        shelf_page = self.client.get('/account/shelf/')
        self.assertIn("img-src 'self' https: blob:", shelf_page['Content-Security-Policy'])
        self.assertContains(shelf_page, cover_url)

        owner_get = self.client.get(cover_url)
        self.assertEqual(owner_get.status_code, 200)
        self.assertEqual(owner_get.content, valid)

        # Guest gets 401; another logged-in user gets 404.
        self.assertEqual(Client().get(cover_url).status_code, 401)
        other_client = Client()
        other_client.cookies[settings.ACCOUNT_COOKIE] = self.other_token
        self.assertEqual(other_client.get(cover_url).status_code, 404)

        # Clearing cover removes the file from disk.
        cleared = self.client.post('/api/v1/account/favorites/cover/', {
            'account_id': str(self.owner.pk), 'target': target, 'clear': '1',
        })
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(cleared.json()['cover_url'])
        self.assertFalse(cover_path.exists())

        # Re-upload and verify deleting the custom entry also cleans up its cover file.
        reup = self.client.post('/api/v1/account/favorites/cover/', {
            'account_id': str(self.owner.pk), 'target': target,
            'cover': SimpleUploadedFile('cover2.png', valid, content_type='image/png'),
        })
        second_path = favorites.private_cover_root() / reup.json()['cover_url'].rsplit('/', 1)[-1]
        self.assertTrue(second_path.is_file())
        self.assertEqual(self.client.post('/api/v1/account/favorites/remove/', {
            'account_id': self.owner.pk, 'target': target,
        }, content_type='application/json').status_code, 200)
        self.assertFalse(second_path.exists())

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
        self.assertNotContains(page, '林川')
