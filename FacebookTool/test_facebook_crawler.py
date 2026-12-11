"""Offline integration check: fake browser only; never contacts Facebook."""
import asyncio
import csv
import json
import sqlite3
import tempfile
import threading
import os
from contextlib import asynccontextmanager, closing
from pathlib import Path
from unittest.mock import patch

import facebook_crawler as fc
from app import App, read_members
from portable_profiles import chromium_path, list_profiles, profile_path, window_bounds, open_profile


async def chromium_check(root):
    from playwright.async_api import async_playwright
    with tempfile.TemporaryDirectory() as profile:
        async with async_playwright() as pw:
            context = await pw.chromium.launch_persistent_context(profile, executable_path=str(chromium_path(root)), headless=True)
            try:
                page = await context.new_page()
                await page.set_content('<title>Portable runtime check</title>')
                assert await page.title() == 'Portable runtime check'
                # Real selectors: suggested people must never affect this profile's relation.
                await page.set_content('''<main><div><div role="button" aria-label="Hủy lời mời Trà My">Hủy lời mời</div>
                    <div role="button" aria-label="Xem đề xuất">Suggestions</div></div>
                    <div><div role="button" aria-label="Kết bạn với Someone else">Thêm bạn bè</div></div></main>''')
                assert await fc.detect_relation(page) == 'pending'
                await fc.profile_controls(page).get_by_role('button', name=fc.CANCEL).wait_for(timeout=1000)
                await page.set_content('''<main><div><div role="button" aria-label="Kết bạn với Alice">Thêm bạn bè</div>
                    <div role="button" aria-label="Xem đề xuất">Suggestions</div></div>
                    <div role="button" aria-label="Kết bạn với Bob">Thêm bạn bè</div></main>''')
                assert await fc.detect_relation(page) == 'not_friend'
                assert await fc.profile_controls(page).get_by_role('button', name=fc.ADD).count() == 1
            finally:
                await context.close()
            browser = await pw.chromium.launch(executable_path=str(chromium_path(root)), headless=True)
            try:
                await browser_batch_check(browser)
            finally:
                await browser.close()
    with patch('portable_profiles.chromium_path', return_value=chromium_path(root)), tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        accounts = ['a' * 32, 'b' * 32]
        for account in accounts:
            (base / 'data/profiles' / account).mkdir(parents=True)
        bounds = [window_bounds({'width': 850, 'height': 650, 'screen': (0, 0, 1920, 1000)}, slot, 2) for slot in range(2)]
        async with open_profile(base, accounts[0], bounds[0]) as first, open_profile(base, accounts[1], bounds[1]) as second:
            for context, expected in zip((first, second), bounds):
                session = await context.new_cdp_session(context.pages[0])
                actual = await session.send('Browser.getWindowForTarget')
                assert all(actual['bounds'][key] == value for key, value in expected.items()), (actual, expected)
                assert actual['bounds']['windowState'] == 'normal'
            # Reopening a maximized profile must still obey configured dimensions.
            await session.send('Browser.setWindowBounds', {'windowId': actual['windowId'], 'bounds': {'windowState': 'maximized'}})
        async with open_profile(base, accounts[1], bounds[1]) as context:
            session = await context.new_cdp_session(context.pages[0])
            actual = (await session.send('Browser.getWindowForTarget'))['bounds']
            assert actual['windowState'] == 'normal' and actual['width'] == 850 and actual['height'] == 650, actual


async def browser_batch_check(browser):
    """20 local pages, two accounts: actual DOM clicks/overlays, zero Facebook network."""
    from playwright.async_api import Page as BrowserPage
    clicked, delays = [], []
    real_sleep = asyncio.sleep
    async def no_wait(*args):
        await real_sleep(0)
    @asynccontextmanager
    async def context(root, account, window=None):
        ctx = await browser.new_context(viewport={'width': 600, 'height': 450})
        await ctx.expose_binding('recordInvite', lambda source, uid: clicked.append((account, str(uid))))
        async def render(route):
            uid = route.request.url.split('id=')[1]
            kind = int(uid) % 10
            name = f'Test {uid}'
            label = f'Hủy lời mời {name}' if kind == 2 else f'Bạn bè với {name}' if kind == 3 else f'Kết bạn với {name}'
            button = '' if kind == 9 else f'''<button aria-label="{label}" onclick="recordInvite('{uid}');this.setAttribute('aria-label','Hủy lời mời {name}');this.textContent='Hủy lời mời'">Action</button>'''
            overlay = '<div style="position:fixed;inset:0;background:white;z-index:20">Blocked</div>' if kind == 4 else ''
            chat = '''<div style="position:fixed;bottom:0;right:0;width:400px;height:200px;z-index:10;background:white"><button aria-label="Đóng đoạn chat" onclick="this.parentNode.remove()">Close</button></div>''' if kind == 5 else ''
            await route.fulfill(content_type='text/html; charset=utf-8', body=f'''<style>body{{height:2500px}}header{{position:fixed;top:0;height:90px;background:white;width:100%;z-index:5}}</style>
                <header>Banner</header><main><div style="margin-top:1000px">{button}<button aria-label="Xem đề xuất">Suggestions</button></div>
                <button aria-label="Kết bạn với Other" onclick="recordInvite('WRONG')">Suggested person</button></main>{chat}{overlay}''')
        await ctx.route('**/*', render)
        try:
            yield ctx
        finally:
            await ctx.close()
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        plans = []
        for i, account in enumerate(('d' * 32, 'e' * 32)):
            (base / 'data/profiles' / account).mkdir(parents=True)
            targets = [dict(profileId=str(1100 + i * 100 + j), fullName=f'Test {j}', profileType='User',
                profileLink=f'https://www.facebook.com/profile.php?id={1100 + i * 100 + j}') for j in range(10)]
            plans.append(dict(account=account, targets=targets))
            with closing(fc.journal(base / 'batch.sqlite3')) as db:
                fc.save_assignment(db, account, f'Nick {i}', targets, 10, 10, True)
        with patch.object(fc, 'open_profile', context), patch.object(fc, 'profile_open', return_value=False), \
                patch.object(BrowserPage, 'wait_for_timeout', no_wait), patch.object(fc.asyncio, 'sleep', no_wait), \
                patch.object(fc.random.SystemRandom, 'randint', return_value=2):
            result = await fc.send_campaigns(base, plans, base / 'batch.sqlite3', threading.Event(), delays.append,
                parallel=2, shared=True, delay=(2, 4))
        assert not result['stopped'] and all(row['sent'] == 6 and row['skipped'] == 4 and row['unknown'] == 0 for row in result['campaigns']), (result, delays)
        assert len(clicked) == 12 and len({uid for _, uid in clicked}) == 12 and not any(uid == 'WRONG' for _, uid in clicked), clicked
        assert any(uid == '1108' for _, uid in clicked) and any(uid == '1208' for _, uid in clicked)
        assert sum('Nghỉ 2 giây' in log for log in delays) == 18
        with closing(fc.journal(base / 'batch.sqlite3')) as db:
            assert fc.relation_status(db, plans[0]['account'], '1104') == 'blocked_ui'
            assert fc.attempt_status(db, plans[0]['account'], '1104') == 'Chưa gửi'
            history = fc.friend_history(db)
            assert len(history) == 16 and sum(row['status'] == 'sent' for row in history) == 12
            assert all(row['name'].startswith('Test ') for row in history)

def rejected(fn):
    try:
        fn()
    except (ValueError, RuntimeError):
        return
    raise AssertionError('invalid input accepted')

class Locator:
    def __init__(self, page, kind):
        self.page, self.kind = page, kind
    def filter(self, **kwargs):
        return self
    def locator(self, selector):
        return self
    def get_by_role(self, role, name=None):
        if role == 'main':
            return self
        if name is fc.PROFILE_MENU:
            return Locator(self.page, 'main')
        if name is fc.CHAT_CLOSE:
            return Locator(self.page, 'chat_close')
        return Locator(self.page, 'cancel' if name is fc.CANCEL else 'friends' if name is fc.FRIENDS else 'add')
    async def count(self):
        if self.kind in ('password', 'captcha', 'block', 'chat_close'):
            return 0
        if self.kind == 'cancel':
            return int(self.page.clicked)
        if self.kind == 'friends':
            return 0
        return 1
    async def click(self, **kwargs):
        if kwargs.get('trial'):
            return
        self.page.clicked = True
        self.page.clicks.append(self.page.url)
    async def wait_for(self, **kwargs):
        if self.kind == 'cancel' and not self.page.clicked:
            raise RuntimeError('not sent')
        if self.page.fail:
            raise RuntimeError('unknown response')
    async def evaluate(self, expression):
        pass
    @property
    def first(self):
        return self

class Page:
    def __init__(self, fail=False):
        self.url, self.clicked, self.clicks, self.fail = '', False, [], fail
    async def goto(self, url, **kwargs):
        self.url, self.clicked = url, False
    async def wait_for_timeout(self, time):
        pass
    def locator(self, selector):
        return Locator(self, 'password' if 'password' in selector else 'captcha')
    def get_by_text(self, *args, **kwargs):
        return Locator(self, 'block')
    def get_by_role(self, role, **kwargs):
        locator = Locator(self, role)
        return locator.get_by_role(role, **kwargs) if kwargs else locator


async def network_check(base):
    class RetryPage(Page):
        def __init__(self, failures, message='net::ERR_NAME_NOT_RESOLVED'):
            super().__init__()
            self.failures, self.visits, self.message = failures, 0, message
        async def goto(self, url, **kwargs):
            self.visits += 1
            if self.failures:
                self.failures -= 1
                raise fc.BrowserError(self.message)
            await super().goto(url, **kwargs)
    page = RetryPage(2)
    @asynccontextmanager
    async def context(*args):
        class Context:
            async def new_page(self):
                return page
        yield Context()
    async def no_wait(*args):
        pass
    target = 'https://www.facebook.com/profile.php?id=86'
    member = dict(profileId='86', fullName='DNS test', profileType='User', profileLink=target)
    path = base / 'network.sqlite3'
    with patch.object(fc, 'open_profile', context), patch.object(fc.asyncio, 'sleep', no_wait):
        logs = []
        result = await fc.send_friends(base, 'retry', [member], path, threading.Event(), logs.append)
        assert result['sent'] == 1 and page.visits == 3 and page.clicks == [target]
        assert sum('thử lại' in message for message in logs) == 2
        with closing(fc.journal(path)) as db:
            previous = db.execute('SELECT * FROM friend_status WHERE account=?', ('retry',)).fetchone()
        page = RetryPage(10)
        try:
            await fc.check_friend_status(base, 'retry', [member], path, threading.Event(), lambda _: None)
        except fc.BrowserError:
            pass
        else:
            raise AssertionError('permanent DNS failure hidden')
        assert page.visits == 3 and page.clicks == []
        with closing(fc.journal(path)) as db:
            assert db.execute('SELECT * FROM friend_status WHERE account=?', ('retry',)).fetchone() == previous
            assert fc.account_stats(db)['retry']['pending'] == 1
        page = RetryPage(10, 'net::ERR_CERT_AUTHORITY_INVALID')
        try:
            await fc.navigate(page, target, threading.Event(), lambda _: None)
        except fc.BrowserError:
            pass
        else:
            raise AssertionError('certificate error hidden')
        assert page.visits == 1
        page = RetryPage(0)
        with patch.object(Locator, 'wait_for', side_effect=fc.BrowserError('net::ERR_CONNECTION_RESET')):
            try:
                await fc.send_friends(base, 'after-click', [member], path, threading.Event(), lambda _: None)
            except fc.BrowserError:
                pass
            else:
                raise AssertionError('uncertain submission hidden')
        assert page.visits == 1 and page.clicks == [target]
        with closing(fc.journal(path)) as db:
            assert fc.attempt_status(db, 'after-click', '86') == 'unknown'
        page = RetryPage(10)
        stop = threading.Event()
        async def interrupt_wait(*args):
            stop.set()
        with patch.object(fc.asyncio, 'sleep', interrupt_wait):
            result = await fc.send_friends(base, 'stop-retry', [member], path, stop, lambda _: None)
        assert result['stopped'] and page.visits == 1 and page.clicks == []
        with closing(fc.journal(path)) as db:
            assert fc.attempt_status(db, 'stop-retry', '86') == 'Chưa gửi'


async def campaign_check(base):
    member = dict(profileId='70', fullName='Test', profileType='User',
        profileLink='https://www.facebook.com/profile.php?id=70')
    accounts = ['d' * 32, 'e' * 32]
    plans = [dict(account=account, name=account, targets=[dict(member,
        profileId=str(70 + i), profileLink=f'https://www.facebook.com/profile.php?id={70 + i}')])
        for i, account in enumerate(accounts)]
    for account in accounts:
        (base / 'data/profiles' / account).mkdir(parents=True)
    calls = []
    stop = threading.Event()
    async def fake_send(root, account, targets, *args, **kwargs):
        calls.append((account, targets[0]['profileId']))
        return dict(sent=1, skipped=0, unknown=0, stopped=False)
    async def no_wait(*args):
        return
    with patch.object(fc, 'profile_open', return_value=False), patch.object(fc, 'send_friends', fake_send), patch.object(fc.asyncio, 'sleep', no_wait):
        result = await fc.send_campaigns(base, plans, base / 'campaign.sqlite3', stop, lambda _: None)
        assert len(result['campaigns']) == 2 and calls == [(accounts[0], '70'), (accounts[1], '71')]
        calls.clear()
        bad = [plans[0], dict(plans[1], targets=[dict(member, profileLink='https://evil.com')])]
        try:
            await fc.send_campaigns(base, bad, base / 'campaign.sqlite3', stop, lambda _: None)
        except ValueError:
            pass
        else:
            raise AssertionError('invalid later target not rejected upfront')
        assert calls == []
        stop.set()
        result = await fc.send_campaigns(base, plans, base / 'campaign.sqlite3', stop, lambda _: None)
        assert result['stopped'] and calls == []


async def relation_check(base):
    page = Page()
    @asynccontextmanager
    async def context(*args):
        class Context:
            async def new_page(self):
                return page
        yield Context()
    async def no_wait(*args):
        return
    member = dict(profileId='80', fullName='Quan hệ', profileType='User')
    with patch.object(fc, 'open_profile', context), patch.object(fc.asyncio, 'sleep', no_wait):
        result = await fc.check_friend_status(base, 'relation', [member], base / 'relation.sqlite3',
            threading.Event(), lambda _: None)
        assert result['not_friend'] == 1 and page.clicks == []
        with closing(fc.journal(base / 'relation.sqlite3')) as db:
            assert fc.relation_status(db, 'relation', '80') == 'not_friend'
            assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0] == 0
        async def counts(self):
            if self.kind == 'friends':
                return 1
            if self.kind == 'add':
                return 0
            return 0
        with patch.object(Locator, 'count', counts):
            assert await fc.detect_relation(page) == 'already_friend'
        async def pending(self):
            return int(self.kind == 'cancel')
        with patch.object(Locator, 'count', pending):
            assert await fc.detect_relation(page) == 'pending'
            with closing(fc.journal(base / 'relation.sqlite3')) as db:
                db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', ('relation', 'https://www.facebook.com/profile.php?id=80', 'friend', 'unknown', 'TimeoutError'))
                db.commit()
            await fc.check_friend_status(base, 'relation', [member], base / 'relation.sqlite3', threading.Event(), lambda _: None)
            with closing(fc.journal(base / 'relation.sqlite3')) as db:
                assert fc.attempt_status(db, 'relation', '80') == 'pending'
                assert fc.account_stats(db)['relation']['sent'] == 1
            assert page.clicks == []
        with patch.object(Locator, 'count', counts):
            await fc.check_friend_status(base, 'relation', [member], base / 'relation.sqlite3', threading.Event(), lambda _: None)
            with closing(fc.journal(base / 'relation.sqlite3')) as db:
                stats = fc.account_stats(db)['relation']
                assert stats['sent'] == stats['accepted'] == 1 and stats['pending'] == 0
                target = 'https://www.facebook.com/profile.php?id=81'
                db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', ('relation', target, 'friend', 'unknown', 'TimeoutError'))
                db.commit()
            await fc.check_friend_status(base, 'relation', [dict(member, profileId='81')], base / 'relation.sqlite3', threading.Event(), lambda _: None)
            with closing(fc.journal(base / 'relation.sqlite3')) as db:
                stats = fc.account_stats(db)['relation']
                assert stats['sent'] == stats['accepted'] == 1 and stats['preexisting'] == 1
            assert page.clicks == []
        async def ambiguous(self):
            return int(self.kind in ('add', 'friends'))
        with patch.object(Locator, 'count', ambiguous):
            assert await fc.detect_relation(page) == 'unknown'
        @asynccontextmanager
        async def failed_context(root, account, *args):
            if account == 'failed':
                raise RuntimeError('profile already open')
            async with context() as opened:
                yield opened
        with closing(fc.journal(base / 'relation.sqlite3')) as db:
            db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', ('failed', 'https://www.facebook.com/profile.php?id=82', 'friend', 'unknown', ''))
            db.commit()
        stop = threading.Event()
        with patch.object(fc, 'open_profile', failed_context), patch.object(Locator, 'count', counts):
            result = await fc.refresh_invitations(base, ['failed', 'relation'], base / 'relation.sqlite3', stop, lambda _: None)
        assert 'profile already open' in result['accounts'][0]['error'] and result['accounts'][1]['checked'] == 2
        assert not stop.is_set() and page.clicks == []
        with closing(fc.journal(base / 'relation.sqlite3')) as db:
            assert fc.account_stats(db)['failed']['errors'] == 1


async def parallel_check(base):
    accounts = [str(i) * 32 for i in range(1, 6)]
    plans = []
    for i, account in enumerate(accounts):
        (base / 'data/profiles' / account).mkdir(parents=True)
        plans.append(dict(account=account, targets=[dict(profileId=str(900 + i), fullName='Pool',
            profileType='User', profileLink=f'https://www.facebook.com/profile.php?id={900 + i}')]))
    active, peak, done = 0, 0, []
    real_sleep = asyncio.sleep
    async def send(root, account, *args, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await real_sleep(0)
        active -= 1
        done.append(account)
        return dict(sent=1, skipped=0, unknown=0, stopped=False)
    async def no_wait(*args):
        await real_sleep(0)
    with patch.object(fc, 'profile_open', return_value=False), patch.object(fc, 'send_friends', send), patch.object(fc.asyncio, 'sleep', no_wait):
        result = await fc.send_campaigns(base, plans, base / 'parallel.sqlite3', threading.Event(),
            lambda _: None, parallel=2, shared=True)
        assert peak == 2 and active == 0 and len(done) == 5 and len(result['campaigns']) == 5
        done.clear()
        bad = [plans[0], dict(plans[1], targets=plans[0]['targets'])]
        try:
            await fc.send_campaigns(base, bad, base / 'parallel.sqlite3', threading.Event(),
                lambda _: None, parallel=2, shared=True)
        except ValueError:
            pass
        else:
            raise AssertionError('duplicate allocation accepted')
        assert done == []
        async def failing(root, account, *args, **kwargs):
            nonlocal active
            active += 1
            try:
                if account == accounts[0]:
                    await real_sleep(0)
                    raise RuntimeError('checkpoint')
                await real_sleep(0)
                await real_sleep(0)
                done.append(account)
                return dict(sent=0, skipped=0, unknown=0, stopped=True)
            finally:
                active -= 1
        stop = threading.Event()
        with patch.object(fc, 'send_friends', failing):
            result = await fc.send_campaigns(base, plans, base / 'parallel.sqlite3', stop,
                lambda _: None, parallel=2, shared=True)
        assert not stop.is_set() and active == 0 and set(done) == set(accounts[1:])
        assert 'checkpoint' in result['campaigns'][0]['error'] and len(result['campaigns']) == 5
        done.clear()
        async def uncertain(root, account, *args, **kwargs):
            done.append(account)
            return dict(sent=0, skipped=0, unknown=int(account == accounts[0]), stopped=False)
        with patch.object(fc, 'send_friends', uncertain):
            result = await fc.send_campaigns(base, plans, base / 'parallel.sqlite3', stop, lambda _: None, parallel=2)
        assert len(done) == 5 and not stop.is_set()
        async def database_failure(*args, **kwargs):
            raise sqlite3.OperationalError('disk full')
        with patch.object(fc, 'send_friends', database_failure):
            try:
                await fc.send_campaigns(base, plans, base / 'parallel.sqlite3', stop, lambda _: None)
            except sqlite3.OperationalError:
                pass
            else:
                raise AssertionError('journal failure swallowed')
        assert stop.is_set()

async def send_check(base):
    page = Page()
    @asynccontextmanager
    async def context(*args):
        class Context:
            async def new_page(self):
                return page
        yield Context()
    db_path = base / 'actions.sqlite3'
    member = dict(profileId='42', fullName='Alice', profileType='User', profileLink='https://www.facebook.com/profile.php?id=42')
    with patch.object(fc, 'open_profile', context):
        result = await fc.send_friends(base, 'account', [member], db_path, threading.Event(), lambda _: None)
        assert result['sent'] == 1 and len(page.clicks) == 1
        with closing(fc.journal(db_path)) as db:
            stats = fc.account_stats(db)['account']
            assert stats['sent'] == stats['pending'] == 1 and stats['accepted'] == 0
        result = await fc.send_friends(base, 'account', [member], db_path, threading.Event(), lambda _: None)
        assert result['skipped'] == 1 and len(page.clicks) == 1
        result = await fc.send_friends(base, 'different', [member], db_path, threading.Event(), lambda _: None, shared=True)
        assert result['skipped'] == 1 and len(page.clicks) == 1
        page.fail = True
        member = dict(member, profileId='43', profileLink='https://www.facebook.com/profile.php?id=43')
        try:
            await fc.send_friends(base, 'account', [member], db_path, threading.Event(), lambda _: None)
        except RuntimeError:
            pass
        else:
            raise AssertionError('unknown outcome not stopped')
        db = fc.journal(db_path)
        assert db.execute("SELECT status FROM attempts WHERE target LIKE '%id=43'").fetchone()[0] == 'unknown'
        assert fc.friend_targets([member], 1, db, 'account') == []
        db.close()
        result = await fc.send_friends(base, 'different', [member], db_path, threading.Event(), lambda _: None, shared=True)
        assert result['skipped'] == 1 and len(page.clicks) == 2
        stop = threading.Event()
        stop.set()
        result = await fc.send_friends(base, 'other', [member], db_path, stop, lambda _: None)
        assert result['stopped'] and len(page.clicks) == 2

        page.fail = False
        original_count = Locator.count
        async def missing_controls(self):
            if self.page.url.endswith('id=44') and self.kind in ('friends', 'cancel', 'add'):
                return 0
            return await original_count(self)
        targets = [dict(member, profileId=str(uid), profileLink=f'https://www.facebook.com/profile.php?id={uid}') for uid in (44, 45)]
        async def no_wait(*args):
            pass
        with patch.object(Locator, 'count', missing_controls), patch.object(fc.asyncio, 'sleep', no_wait):
            result = await fc.send_friends(base, 'skip-test', targets, db_path, threading.Event(), lambda _: None, shared=True)
        assert result['sent'] == 1 and result['skipped'] == 1 and result['unknown'] == 0
        assert not any(url.endswith('id=44') for url in page.clicks) and page.clicks[-1].endswith('id=45')
        with closing(fc.journal(db_path)) as db:
            assert fc.attempt_status(db, 'skip-test', '44') == 'Chưa gửi'
            assert fc.relation_status(db, 'skip-test', '44') == 'unavailable'
        async def ambiguous(self):
            if self.kind in ('friends', 'add'):
                return 1
            return 0
        with patch.object(Locator, 'count', ambiguous):
            result = await fc.send_friends(base, 'ambiguous-test', targets[:1], db_path, threading.Event(), lambda _: None)
        assert result['skipped'] == 1 and result['unknown'] == 0 and not any(url.endswith('id=44') for url in page.clicks)
        with patch.object(fc, 'guard', side_effect=RuntimeError('checkpoint')):
            try:
                await fc.send_friends(base, 'blocked-test', targets[:1], db_path, threading.Event(), lambda _: None)
            except RuntimeError as error:
                assert str(error) == 'checkpoint'
            else:
                raise AssertionError('checkpoint did not stop sending')
        with closing(fc.journal(db_path)) as db:
            assert fc.attempt_status(db, 'blocked-test', '44') == 'Chưa gửi'
            detail = db.execute("SELECT detail FROM attempts WHERE target LIKE '%id=43'").fetchone()[0]
            assert detail == 'RuntimeError: unknown response'
            stats = fc.account_stats(db)
            assert stats['account']['sent'] == 1 and stats['account']['unknown'] == 1
            assert stats['account']['errors'] == 1
            assert stats['blocked-test']['state'] == 'error' and stats['blocked-test']['errors'] == 1


def stats_check(base):
    path = base / 'statistics.sqlite3'
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE attempts (account TEXT,target TEXT,action TEXT,status TEXT,detail TEXT,PRIMARY KEY(account,target,action))')
        db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', ('legacy', 'https://www.facebook.com/profile.php?id=1', 'friend', 'sent', ''))
        db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', ('legacy', 'https://www.facebook.com/profile.php?id=2', 'friend', 'pending', ''))
        db.commit()
    with closing(fc.journal(path)) as db:
        assert fc.account_stats(db)['legacy']['sent'] == 1  # Pre-existing pending is not a tool send.
        assert db.execute('SELECT confirmed_at FROM send_receipts').fetchone()[0] is None
        for uid, relation in ((1, 'pending'), (2, 'already_friend'), (3, 'not_friend'), (4, 'unknown'), (5, 'already_friend')):
            target = f'https://www.facebook.com/profile.php?id={uid}'
            db.execute('INSERT INTO send_receipts VALUES (?,?,?,?)', ('stats', target, '2026-10-01', 'sent'))
            db.execute('INSERT INTO friend_status VALUES (?,?,?,?,?)', ('stats', target, relation, '', '2026-10-02'))
        db.execute('INSERT INTO friend_status VALUES (?,?,?,?,?)', ('stats', 'https://www.facebook.com/profile.php?id=99', 'already_friend', '', '2026-10-02'))
        for uid in range(1000, 2105):
            target = f'https://www.facebook.com/profile.php?id={uid}'
            db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', ('large', target, 'friend', 'sent', ''))
            db.execute('INSERT INTO send_receipts VALUES (?,?,?,?)', ('large', target, '2026-10-01', 'sent'))
        db.commit()
        stats = fc.account_stats(db)
        assert stats['stats']['sent'] == 5
        assert [stats['stats'][key] for key in ('pending','accepted','other','unverified','preexisting')] == [1, 2, 1, 1, 1]
        assert stats['large']['sent'] == 1105 and len(fc.friend_history(db)) == 1000
        assert len(fc.invitation_targets(db, 'large')) == 100
        db.execute("UPDATE friend_status SET status='already_friend',checked_at='2026-10-03' WHERE account='stats' AND target LIKE '%id=1'")
        db.commit()
        stats = fc.account_stats(db)['stats']
        assert stats['sent'] == 5 and stats['pending'] == 0 and stats['accepted'] == 3
    with closing(fc.journal(path)) as db:
        assert fc.account_stats(db)['legacy']['sent'] == 1  # Reopening cannot inflate totals.

def main():
    assert fc.validate_delay((3, 7)) == (3, 7)
    for delay in ((0, 5), (5, 4), (1, 3601), (True, 5), (1.5, 5)):
        rejected(lambda: fc.validate_delay(delay))
    assert fc.ADD.fullmatch('Kết bạn với Duyen Nguyen') and fc.ADD.fullmatch('Thêm bạn bè')
    assert fc.ADD.fullmatch('Add Duyen Nguyen as a friend') and not fc.ADD.fullmatch('Xem bạn bè của Duyen Nguyen')
    assert fc.ADD.fullmatch('Añadir a Duyen Nguyen como amigo') and fc.ADD.fullmatch('添加好友')
    assert fc.CANCEL.fullmatch('Hủy lời mời kết bạn với Duyen Nguyen')
    assert fc.CANCEL.fullmatch('Hủy lời mời Trà My')
    assert fc.CANCEL.fullmatch('Cancel request Alice')
    assert fc.CANCEL.fullmatch('Cancelar solicitud de amistad Alice')
    assert fc.FRIENDS.fullmatch('Bạn bè với Duyen Nguyen')
    assert fc.FRIENDS.fullmatch('Amigos con Duyen Nguyen') and fc.FRIENDS.fullmatch('朋友')
    settings = {'width': 900, 'height': 700, 'screen': (0, 0, 1600, 900)}
    windows = [window_bounds(settings, slot, 2) for slot in range(2)]
    assert windows == [dict(left=0, top=0, width=800, height=700), dict(left=800, top=0, width=800, height=700)]
    assert window_bounds(dict(settings, tile=False), 1, 2) == dict(left=0, top=0, width=900, height=700)
    rejected(lambda: window_bounds(dict(settings, width=1)))
    rejected(lambda: window_bounds(settings, 2, 2))
    rejected(lambda: window_bounds(settings, 0, 10))
    payload = {'data': {'group': {'id': '7', 'new_members': {'edges': [
        {'node': {'id': '42', 'name': 'Alice', '__isProfile': 'User'}, 'join_status_text': {'text': 'Member since 2025'}},
        {'node': {'id': '42', 'name': 'Alice', '__isProfile': 'User'}},
        {'node': {'id': 'bad', 'name': 'Invalid'}},
        {'node': {'id': '43', 'name': 'Invited', '__isEntity': 'GroupUserInvite'}}
    ]}}}}
    members = fc.extract_members(payload, '7')
    assert len(members) == 1 and members[0]['profileId'] == '42'
    assert fc.extract_members(payload, '8') == []
    assert fc.validate_group_url('https://www.facebook.com/groups/7') == 'https://www.facebook.com/groups/7/members/'
    for url in ('https://evil.com/groups/7', 'https://facebook.com.evil.com/groups/7', 'https://facebook.com:444/groups/7', 'https://u:p@facebook.com/groups/7', 'https://facebook.com/search/people'):
        rejected(lambda: fc.validate_group_url(url))
    assert len(fc.response_payloads('for (;;);{"data":1}\n{"data":2}')) == 2
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        root = base / 'pab'
        pid = 'a' * 32
        path = root / 'data/profiles' / pid
        path.mkdir(parents=True)
        assert profile_path(root, pid) == path.resolve()
        rejected(lambda: profile_path(root, '../' + pid))
        with closing(sqlite3.connect(root / 'data/profiles.sqlite3')) as db:
            db.execute('CREATE TABLE profiles(id TEXT, display_name TEXT, provider TEXT)')
            db.execute('INSERT INTO profiles VALUES(?,?,?)', (pid, 'fb-test', 'Facebook'))
            db.commit()
        assert list_profiles(root)[0]['displayName'] == 'fb-test'
        runtime = root / 'runtime/chromium'
        runtime.mkdir(parents=True)
        (runtime / 'chrome.exe').write_bytes(b'MZ' + b'0' * 100001)
        (runtime / 'chrome.dll').write_bytes(b'0')
        installed = base / 'installed/Google/Chrome/Application/chrome.exe'
        installed.parent.mkdir(parents=True)
        installed.write_bytes(b'MZ')
        with patch.dict(os.environ, {'PROGRAMFILES': str(base / 'installed'), 'PROGRAMFILES(X86)': '', 'LOCALAPPDATA': ''}):
            assert chromium_path(root) == installed.resolve()
        with patch.dict(os.environ, {'PROGRAMFILES': '', 'PROGRAMFILES(X86)': '', 'LOCALAPPDATA': ''}):
            assert chromium_path(root) == (runtime / 'chrome.exe').resolve()
        db = fc.journal(base / 'test.sqlite3')
        candidates = members + members + [dict(members[0], profileId='43', profileType='Page')]
        assert len(fc.friend_targets(candidates, 10, db, 'account')) == 1
        rejected(lambda: fc.friend_targets(candidates, True, db, 'account'))
        db.close()
        file = base / 'run.json'
        file.write_text(json.dumps({'members': members}), encoding='utf-8')
        assert read_members(file) == members
        fc.csv_export(base / 'run.csv', [dict(members[0], fullName='=HYPERLINK("evil")')])
        with (base / 'run.csv').open(encoding='utf-8-sig', newline='') as handle:
            assert next(csv.DictReader(handle))['fullName'].startswith("'=")
        fc.excel_export(base / 'run.xlsx', [dict(members[0], profileId='123456789012345678', fullName='=Tiếng Việt, thử')])
        from openpyxl import load_workbook
        workbook = load_workbook(base / 'run.xlsx')
        sheet = workbook.active
        assert sheet.max_column == 7 and sheet['A2'].value == '123456789012345678'
        assert sheet['A2'].data_type == 's' and sheet['B2'].data_type == 's'
        assert sheet.freeze_panes == 'A2' and sheet.auto_filter.ref == 'A1:G2'
        workbook.close()
        with closing(fc.journal(base / 'plans.sqlite3')) as db:
            fc.save_assignment(db, 'a', 'Nick A', members + members, 5, 10, True)
            fc.save_assignment(db, 'b', 'Nick B', [dict(members[0], profileId='99')], 2, 4, False)
            assert len(fc.assigned_members(db, 'a')) == 1
            assert fc.assigned_members(db, 'b')[0]['profileId'] == '99'
            assert {row[0]: row[4] for row in fc.load_campaigns(db)} == {'a': 1, 'b': 0}
            assert fc.campaign_count(5, 5) == 5
            rejected(lambda: fc.campaign_count(10, 5))
            rejected(lambda: fc.campaign_targets(db, 'a', True))
            target = 'https://www.facebook.com/profile.php?id=42'
            db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', ('a', target, 'friend', 'unknown', ''))
            db.commit()
            assert fc.campaign_targets(db, 'a', 5) == []
            assert len(fc.campaign_targets(db, 'b', 5)) == 1
            pool = [dict(members[0], profileId=str(100 + i), fullName=f'P{i}') for i in range(8)]
            plans, remaining = fc.allocate_campaigns(db, ['a', 'b'], pool, 2, 2)
            assert [len(plan['targets']) for plan in plans] == [2, 2]
            assert len({m['profileId'] for plan in plans for m in plan['targets']}) == 4
            assert len(remaining) == 4
            rejected(lambda: fc.allocate_campaigns(db, [], pool, 1, 1))
            one_plan, leftover = fc.allocate_campaigns(db, ['a', 'b'], pool, 2, 2, 1)
            assert len(one_plan) == 1 and one_plan[0]['account'] == 'a' and len(leftover) == 6
            rejected(lambda: fc.allocate_campaigns(db, ['a', 'b'], pool, 2, 2, 3))
            used = plans[0]['targets'][0]['profileLink']
            db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', ('different', used, 'friend', 'unknown', ''))
            db.commit()
            next_plans, rest = fc.allocate_campaigns(db, ['a', 'b'], pool + pool, 10, 10)
            all_uids = [m['profileId'] for plan in next_plans for m in plan['targets']]
            assert len(all_uids) == len(set(all_uids)) == 7 and rest == []
            assert plans[0]['targets'][0]['profileId'] not in all_uids
        asyncio.run(send_check(base))
        asyncio.run(campaign_check(base))
        asyncio.run(relation_check(base))
        asyncio.run(parallel_check(base))
        asyncio.run(network_check(base))
        stats_check(base)
    # Instantiate and inspect our own Tk application without opening Facebook.
    import tkinter as tk
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        pid = 'b' * 32
        other = 'c' * 32
        (base / 'data/profiles' / pid).mkdir(parents=True)
        (base / 'data/profiles' / other).mkdir(parents=True)
        with closing(sqlite3.connect(base / 'data/profiles.sqlite3')) as db:
            db.execute('CREATE TABLE profiles(id TEXT, display_name TEXT, provider TEXT)')
            db.execute('INSERT INTO profiles VALUES(?,?,?)', (pid, 'UI test', 'Facebook'))
            db.execute('INSERT INTO profiles VALUES(?,?,?)', (other, 'UI test 2', 'Facebook'))
            db.commit()
        root = tk.Tk()
        root.withdraw()
        import app
        with patch.object(app, 'DB', base / 'ui.sqlite3'), patch.object(app, 'DATA', base / 'tool-data'):
            ui = App(root, base)
            assert ui.member_filter.get() == app.MEMBER_FILTERS[0]
            ui.member_filter.set(app.MEMBER_FILTERS[-1])
            ui.browser_width.set('850')
            ui.browser_height.set('650')
            ui.delay_minimum.set('15')
            ui.delay_maximum.set('35')
            saved = ui.browser_settings()
            assert saved['width'] == 850 and saved['height'] == 650 and saved['tile'] is True
            assert json.loads((base / 'tool-data/browser.json').read_text())['width'] == 850
            assert saved['delay_min'] == 15 and saved['delay_max'] == 35
            ui.browser_width.set('bad')
            rejected(ui.browser_settings)
            ui.browser_width.set('850')
            ui.show_members(members)
            ui.table.selection_set('42')
            ui.mark_rows(True)
            ui.minimum.set('2')
            ui.maximum.set('4')
            ui.enabled.set(True)
            ui.save_current()
            ui.accounts.current(1)
            ui.account_changed()
            assert ui.checked == set() and not ui.enabled.get()
            ui.accounts.current(0)
            ui.account_changed()
            assert ui.checked == {'42'} and ui.minimum.get() == '2' and ui.enabled.get()
            assert ui.table.set('42', 'tick') == '✓'
            ui.minimum.set('')
            ui.maximum.set('')
            ui.save_current()
            assert ui.minimum.get() == '' and ui.maximum.get() == ''
            assert ui.closing is False
            assert len(ui.table.get_children()) == 1
            assert ui.selected()[1] == pid
            ui.mark_accounts(True)
            assert ui.chosen_accounts == {pid, other} and ui.session_accounts.get() == '2'
            ui.campaign_table.selection_set([pid, other])
            ui.mark_rows(False, True)
            assert ui.chosen_accounts == {pid, other}
            assert set(ui.campaign_table.selection()) == {pid, other}
            ui.mark_rows(True, True)
            assert ui.checked == {'42'}
            ui.mark_accounts(False, [pid])
            assert ui.chosen_accounts == {other}
            ui.refresh_campaigns()
            assert ui.campaign_table.set(other, 'chosen') == '✓'
            assert ui.campaign_table.set(pid, 'chosen') == '☐'
            ui.mark_accounts(False)
            assert ui.chosen_accounts == set()
            ui.mark_accounts(True)
            second_member = dict(members[0], profileId='44', fullName='Second')
            ui.show_members(members + [second_member])
            ui.mark_rows(True, True)
            ui.pool_minimum.set('1')
            ui.pool_maximum.set('1')
            captured = []
            with patch.object(ui, 'preview', lambda title, body, operation: captured.append((body, operation))):
                ui.preview_allocation()
            assert 'UI test' in captured[0][0] and 'UI test 2' in captured[0][0]
            target = dict(members[0], profileLink='https://www.facebook.com/profile.php?id=42')
            with patch.object(app, 'DATA', base / 'tool-data'):
                ui.start_allocation(base, [dict(account=pid, name='UI test', targets=[target])], 1).close()
            plan_file = next((base / 'tool-data/plans').glob('*.json'))
            plan_data = json.loads(plan_file.read_text(encoding='utf-8'))
            assert plan_data['parallel'] == 1 and plan_data['campaigns'][0]['targets'][0]['profileId'] == '42'
            jobs = []
            def record_job(coroutine):
                assert asyncio.iscoroutine(coroutine)
                jobs.append(coroutine)
                coroutine.close()
            with patch.object(app, 'DATA', base / 'preview-data'), patch.object(ui, 'job', record_job), patch.object(app.messagebox, 'askyesno', return_value=True):
                ui.preview_allocation()
                window = next(widget for widget in root.winfo_children() if isinstance(widget, tk.Toplevel))
                confirm = next(widget for widget in window.winfo_children() if isinstance(widget, app.ttk.Button))
                confirm.invoke()
            assert len(jobs) == 1 and len(list((base / 'preview-data/plans').glob('*.json'))) == 1
            # Pagination changes display only; ticks and account choices span all pages.
            ui.mark_rows(False, True)
            pool = [dict(members[0], profileId=str(1000 + i)) for i in range(205)]
            ui.show_members(pool + [dict(members[0], profileId='2000', profileType='Page')])
            assert len(ui.table.get_children()) == 100 and ui.page_count() == 3
            ui.member_select_all.invoke()
            assert len(ui.checked) == 205 and '2000' not in ui.checked and ui.all_members.get()
            with closing(fc.journal(base / 'ui.sqlite3')) as db:
                assert len(fc.assigned_members(db, pid)) == 205
            ui.change_page(2)
            assert len(ui.table.get_children()) == 6 and ui.member_page == 2
            assert ui.table.set('1204', 'tick') == '✓'
            ui.table.selection_set('1204')
            ui.mark_rows(False)
            assert not ui.all_members.get() and len(ui.checked) == 204
            ui.change_page(-2)
            assert len(ui.checked) == 204 and ui.table.set('1000', 'tick') == '✓'
            ui.show_members(ui.members)
            assert ui.member_page == 0 and ui.chosen_accounts == {pid, other}
            ui.member_select_all.invoke()
            ui.member_select_all.invoke()
            assert not ui.checked and not ui.all_members.get()
            ui.page_size.set('50')
            ui.change_page(0, reset=True)
            ui.mark_rows(True, page_only=True)
            assert len(ui.checked) == 50 and len(ui.table.get_children()) == 50
            ui.change_page(999)
            assert ui.member_page == 4 and len(ui.table.get_children()) == 6
            ui.mark_accounts(False, [pid])
            assert not ui.all_accounts.get()
            ui.account_select_all.invoke()
            assert ui.all_accounts.get() and ui.chosen_accounts == {pid, other}
            with closing(fc.journal(base / 'ui.sqlite3')) as db:
                target = 'https://www.facebook.com/profile.php?id=1000'
                db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', (pid, target, 'friend', 'sent', ''))
                db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', (other, target, 'friend', 'unknown', 'TimeoutError'))
                db.commit()
            ui.refresh_history()
            assert len(ui.history_table.get_children()) == 2
            assert ui.history_table.set(pid + ':1000', 'sender') == 'UI test'
            assert ui.history_table.set(other + ':1000', 'status') == app.LABELS['unknown']
            ui.history_accounts.current(2)
            ui.refresh_history()
            assert ui.history_table.get_children() == (other + ':1000',)
            ui.refresh_stats()
            assert set(ui.stats_table.get_children()) == {pid, other}
            # Saved selections survive filters/account switches; hidden recipients never send.
            with closing(fc.journal(base / 'ui.sqlite3')) as db:
                db.execute('INSERT INTO send_receipts VALUES (?,?,?,?)', (pid, target, None, 'legacy_sent'))
                db.execute('INSERT INTO friend_status VALUES (?,?,?,?,?)', (pid, target, 'pending', '', '2026-10-10'))
                db.execute('INSERT INTO friend_status VALUES (?,?,?,?,?)', (other,
                    'https://www.facebook.com/profile.php?id=1001', 'already_friend', '', '2026-10-10'))
                db.commit()
            ui.member_filter.set(app.MEMBER_FILTERS[0])
            ui.change_page(0, reset=True)
            assert len(ui.filtered) == 203 and '1000' not in ui.table.get_children() and '1001' not in ui.table.get_children()
            assert ui.checked == {str(i) for i in range(1000, 1050)}
            assert len(ui.selected_members()) == 48 and '2 tick ẩn' in ui.selection_summary.get()
            ui.mark_rows(True, all_rows=True)
            assert len(ui.checked) == 205 and len(ui.selected_members()) == 203 and ui.all_members.get()
            ui.mark_rows(False, all_rows=True)
            assert ui.checked == {'1000', '1001'} and not ui.selected_members()
            # Single-account sender view differs from global exclusion.
            ui.member_filter.set(app.MEMBER_FILTERS[1])
            ui.render_members()
            assert len(ui.filtered) == 204 and [m['profileId'] for m in ui.selected_members()] == ['1001']
            ui.member_filter.set(app.MEMBER_FILTERS[2])
            ui.render_members()
            assert ui.table.get_children() == ('1000',)
            assert ui.table.set('1000', 'sent') == app.LABELS['sent']
            assert 'UI test' in ui.table.set('1000', 'senders') and 'UI test 2' in ui.table.set('1000', 'senders')
            ui.member_filter.set(app.MEMBER_FILTERS[3])
            ui.render_members()
            assert ui.table.get_children() == ('1000',)
            # Old recipients cannot be sent by quick/own plans, even in history views.
            rejected(ui.friends)
            rejected(ui.preview_campaigns)
            ui.accounts.current(1)
            ui.account_changed()
            assert not ui.checked and not ui.filtered
            ui.member_filter.set(app.MEMBER_FILTERS[5])
            ui.render_members()
            assert ui.table.get_children() == ('1000',)
            assert ui.table.set('1000', 'sent') == app.LABELS['unknown']
            ui.member_filter.set(app.MEMBER_FILTERS[4])
            ui.render_members()
            assert ui.table.get_children() == ('1001',)
            ui.member_filter.set(app.MEMBER_FILTERS[6])
            ui.render_members()
            assert ui.table.get_children() == ('1000',)
            ui.accounts.current(0)
            ui.account_changed()
            assert ui.checked == {'1000', '1001'}
            # Shared allocation uses filtered ticks, never hidden old assignments.
            ui.member_filter.set(app.MEMBER_FILTERS[0])
            ui.render_members()
            rejected(ui.preview_allocation)
            ui.table.selection_set('1002')
            ui.mark_rows(True)
            captured.clear()
            with patch.object(ui, 'preview', lambda title, body, operation: captured.append((body, operation))):
                ui.preview_allocation()
                ui.friends()
            assert len(captured) == 2 and all('id=1002' in body and 'id=1000' not in body and 'id=1001' not in body for body, _ in captured)
            # Overlapping private selections also remain unique in default new-person mode.
            with closing(fc.journal(base / 'ui.sqlite3')) as db:
                fc.save_assignment(db, other, 'UI test 2', [pool[2], pool[3]], 1, 1, True)
            ui.minimum.set('1')
            ui.maximum.set('1')
            captured.clear()
            with patch.object(ui, 'preview', lambda title, body, operation: captured.append((body, operation))):
                ui.preview_campaigns()
            with patch.object(app, 'send_campaigns', return_value=None) as send:
                asyncio.run(captured[0][1]())
                plans = send.call_args.args[1]
                assert send.call_args.kwargs['shared'] is True
                assert [m['profileId'] for plan in plans for m in plan['targets']] == ['1002', '1003']
            details = []
            ui.member_filter.set(app.MEMBER_FILTERS[-1])
            ui.render_members()
            ui.table.selection_set('1000')
            with patch.object(app.messagebox, 'showinfo', lambda title, body, **kwargs: details.append(body)):
                ui.member_detail()
            assert 'Tool xác nhận đã gửi: Có' in details[0] and 'Tool xác nhận đã gửi: Chưa có bằng chứng' in details[0]
            ui.stats_select_all.invoke()
            assert ui.stats_chosen == {pid, other} and ui.stats_all.get()
            ui.stats_select_all.invoke()
            assert not ui.stats_chosen
            ui.events.put(('error', 'RuntimeError: test account error'))
            with patch.object(app.messagebox, 'showerror', side_effect=AssertionError('blocking error popup')):
                ui.poll()
            assert 'RuntimeError: test account error' in (base / 'tool-data/run.log').read_text(encoding='utf-8')
        root.destroy()
        root = tk.Tk()
        root.withdraw()
        with patch.object(app, 'DB', base / 'ui.sqlite3'), patch.object(app, 'DATA', base / 'tool-data'):
            ui = App(root, base / 'missing-pab')
            assert ui.browser_width.get() == '850'
            assert ui.delay_minimum.get() == '15' and ui.delay_maximum.get() == '35'
        assert ui.profiles == [] and 'Mở PAB' in ui.status.get()
        root.destroy()
    print('OK: group scoping, validation, CSV, PAB metadata, queue, send verification, duplicate prevention, unknown-stop, Tk UI.')

if __name__ == '__main__':
    main()
