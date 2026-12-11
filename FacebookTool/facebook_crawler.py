"""Group member data and bounded, user-confirmed Facebook actions."""
import asyncio
import csv
import json
import re
import random
import sqlite3
import traceback
from contextlib import contextmanager, closing
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from playwright.async_api import Error as BrowserError
from portable_profiles import open_profile, profile_open, profile_path, window_bounds

FIELDS = ('profileId', 'fullName', 'profileLink', 'bio', 'groupId', 'groupJoiningText', 'profileType')
BUCKETS = ('new_members', 'new_forum_members', 'group_members', 'search_results')
ADD = re.compile(r'^(?:Add friend|Add .+ as a friend|Thêm bạn bè|Kết bạn(?: với .+)?|Añadir amigo|Añadir a .+ como amigo|Agregar amigo|Agregar a .+ como amigo|Ajouter un ami|Ajouter .+ comme ami|Freund hinzufügen|Freundschaftsanfrage senden|Adicionar amigo|Adicionar .+ como amigo|Tambahkan teman|添加好友|加为好友|友達を追加|友だちを追加|친구 추가|เพิ่มเพื่อน|Добавить в друзья|Добавить друга|إضافة صديق|أضف صديق(?:اً)?|दोस्त जोड़ें)$', re.I)
CANCEL = re.compile(r'^(?:Cancel request|Cancel friend request|Hủy lời mời kết bạn|Hủy lời mời|Hủy yêu cầu|Cancelar solicitud(?: de amistad)?|Annuler la demande(?: d.ami)?|Freundschaftsanfrage stornieren|Cancelar pedido(?: de amizade)?|Cancelar solicitação(?: de amizade)?|Batalkan permintaan pertemanan|取消好友请求|友達リクエストをキャンセル|친구 요청 취소|ยกเลิกคำขอเป็นเพื่อน|Отменить запрос дружбы|إلغاء طلب الصداقة)(?: .+)?$', re.I)
PROFILE_MENU = re.compile(r'^(?:(?:See|View) suggestions|Suggestions|Xem đề xuất|Ver sugerencias|Voir les suggestions|Vorschläge|Sugestões|Saran|(?:查看|查看更多)建议|おすすめ|추천|คำแนะนำ|Рекомендации|اقتراحات)$', re.I)
BLOCK = re.compile(r"temporarily blocked|try again later|tạm thời bị chặn|thử lại sau|không thể gửi lời mời", re.I)
FRIENDS = re.compile(r'^(?:Friends(?: with .+)?|Bạn bè(?: với .+| trên Facebook)?|Amigos(?: con .+)?|Amis(?: avec .+)?|Freunde(?: mit .+)?|Amigos(?: com .+)?|Teman(?: dengan .+)?|朋友|友達|친구|เพื่อน|Друзья|الأصدقاء|दोस्त)(?: .+)?$', re.I)
CHAT_CLOSE = re.compile(r'^(?:Close chat|Close conversation|Đóng đoạn chat|Đóng cuộc trò chuyện|Đóng cửa sổ chat|Cerrar chat|Fermer le chat|Chat schließen|Fechar bate-papo|Tutup obrolan|关闭聊天|チャットを閉じる|채팅 닫기|ปิดแชท|Закрыть чат|إغلاق الدردشة)(?: .+)?$', re.I)


def validate_delay(delay):
    if not isinstance(delay, (tuple, list)) or len(delay) != 2 or any(type(n) is not int for n in delay) or not 1 <= delay[0] <= delay[1] <= 3600:
        raise ValueError('Khoảng nghỉ: 1–3600 giây, từ ≤ đến.')
    return tuple(delay)


async def wait_between(stop, log, delay):
    seconds = random.SystemRandom().randint(*validate_delay(delay))
    log(f'Nghỉ {seconds} giây trước đích tiếp theo.')
    for _ in range(seconds):
        if stop.is_set():
            break
        await asyncio.sleep(1)


async def prepare_friend_button(page, button):
    # Reposition/close local overlays before checking pointer delivery; never force a click.
    chats = page.get_by_role('button', name=CHAT_CLOSE).filter(visible=True)
    for _ in range(min(await chats.count(), 10)):
        await chats.first.click(timeout=3000)
    await button.evaluate('(el) => el.scrollIntoView({block: "center", inline: "nearest", behavior: "instant"})')
    await button.click(trial=True, timeout=8000)


def facebook_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError('URL không hợp lệ.')
    parsed = urlsplit(value)
    if parsed.scheme != 'https' or parsed.hostname not in {'www.facebook.com', 'facebook.com', 'm.facebook.com'} or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError('Chỉ nhận HTTPS URL thuộc facebook.com.')
    return parsed


def validate_group_url(value):
    parsed = facebook_url(value)
    match = re.fullmatch(r'/groups/(\d+)(?:/members)?/?', parsed.path)
    if not match:
        raise ValueError('Dùng URL group với ID số: https://www.facebook.com/groups/<ID>/members/.')
    return f'https://www.facebook.com/groups/{match[1]}/members/'


def text(value):
    return value if isinstance(value, str) else value.get('text', '') if isinstance(value, dict) else ''


def extract_members(payload, group_id):
    members = {}
    def walk(value):
        if isinstance(value, dict):
            # Only accept member buckets of requested group, never arbitrary search results.
            if str(value.get('id', '')) == group_id:
                for bucket in BUCKETS:
                    connection = value.get(bucket)
                    edges = connection.get('edges', []) if isinstance(connection, dict) else []
                    for edge in edges if isinstance(edges, list) else []:
                        if not isinstance(edge, dict) or not isinstance(edge.get('node'), dict):
                            continue
                        node = edge['node']
                        if node.get('__isEntity') == 'GroupUserInvite':
                            continue
                        uid = str(node.get('id', ''))
                        if not uid.isdecimal() or not text(node.get('name')):
                            continue
                        membership = edge.get('membership') if isinstance(edge.get('membership'), dict) else {}
                        members[uid] = dict(profileId=uid, fullName=text(node.get('name')), profileLink=f'https://www.facebook.com/profile.php?id={uid}', bio=text(node.get('bio_text')), groupId=group_id, groupJoiningText=text(edge.get('join_status_text')) or text(membership.get('join_status_text')), profileType=node.get('__isProfile') or node.get('__typename') or 'Unknown')
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(payload)
    return list(members.values())


def response_payloads(raw):
    raw = re.sub(r'^\s*for\s*\([^)]*\);\s*', '', raw)
    try:
        return [json.loads(raw)]
    except json.JSONDecodeError:
        values = []
        for line in raw.splitlines():
            try:
                values.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return values


async def guard(page):
    parsed = facebook_url(page.url)
    if any(part in parsed.path.lower() for part in ('login', 'checkpoint', 'two_step_verification', 'challenge')):
        raise RuntimeError('Facebook yêu cầu đăng nhập/checkpoint. Dừng; xử lý trong PAB.')
    if await page.locator('input[type="password"]').count() or await page.locator('iframe[src*="captcha"]').count():
        raise RuntimeError('Facebook yêu cầu xác minh. Dừng; xử lý trong PAB.')
    if await page.get_by_text(BLOCK).count():
        raise RuntimeError('Facebook báo giới hạn/chặn. Dừng, không tự thử lại.')


async def navigate(page, url, stop, log):
    """Retry only initial page reads; never repeat a submit or click."""
    facebook_url(url)
    for attempt in range(3):
        if stop.is_set():
            return False
        try:
            await page.goto(url, wait_until='domcontentloaded', timeout=60000)
            return True
        except BrowserError as error:
            transient = next((code for code in ('ERR_NAME_NOT_RESOLVED', 'ERR_NETWORK_CHANGED', 'ERR_CONNECTION_RESET')
                if 'net::' + code in str(error)), None)
            if not transient or attempt == 2:
                raise
            log(f'Mở trang lỗi mạng {transient}; thử lại {attempt + 2}/3 sau {2 * (attempt + 1)} giây.')
            for _ in range(2 * (attempt + 1)):
                if stop.is_set():
                    return False
                await asyncio.sleep(1)
    return False


def csv_export(path, members):
    with Path(path).open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows({key: "'" + str(row.get(key, '')) if str(row.get(key, '')).lstrip().startswith(('=', '+', '-', '@')) else row.get(key, '') for key in FIELDS} for row in members)


def excel_export(path, members):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Thành viên'
    sheet.append(['UID', 'Tên', 'Link Facebook', 'Giới thiệu', 'ID nhóm', 'Tham gia nhóm', 'Loại profile'])
    for member in members:
        sheet.append([str(member.get(key, '')) for key in FIELDS])
        for cell in sheet[sheet.max_row]:
            cell.data_type = 's'
        sheet.cell(sheet.max_row, 1).number_format = '@'
        sheet.cell(sheet.max_row, 5).number_format = '@'
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='234E70')
    for index, width in enumerate((23, 30, 62, 45, 23, 45, 18), 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    workbook.save(path)


async def crawl(root, account, group_url, limit, output, stop, log, window=None):
    if type(limit) is not int or not 1 <= limit <= 10000:
        raise ValueError('Số thành viên: 1–10000.')
    target = validate_group_url(group_url)
    group_id = urlsplit(target).path.split('/')[2]
    members, tasks, errors = {}, set(), []
    async with open_profile(root, account, window) as context:
        async def capture(response):
            if urlsplit(response.url).hostname not in {'www.facebook.com', 'facebook.com'} or '/api/graphql/' not in response.url:
                return
            try:
                raw = await response.text()
                if any(key in raw for key in BUCKETS):
                    for payload in response_payloads(raw):
                        for member in extract_members(payload, group_id):
                            if len(members) < limit:
                                members[member['profileId']] = member
            except Exception as error:
                errors.append(type(error).__name__)
        def enqueue(response):
            task = asyncio.create_task(capture(response))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        context.on('response', enqueue)
        page = await context.new_page()
        if not await navigate(page, target, stop, log):
            return {'stopped': True}
        await page.wait_for_timeout(2500)
        await guard(page)
        stale = 0
        for _ in range(min(500, max(20, limit // 5))):
            if stop.is_set() or len(members) >= limit:
                break
            before = len(members)
            await page.mouse.wheel(0, 1800)
            await page.wait_for_timeout(1500)
            await guard(page)
            log(f'Đã lấy {len(members)}/{limit} thành viên')
            stale = stale + 1 if len(members) == before else 0
            if stale >= 8:
                break
        context.remove_listener('response', enqueue)
        if tasks:
            await asyncio.gather(*tasks)
    if not members:
        raise RuntimeError('Không đọc được member. Kiểm tra quyền tab Members; schema Facebook có thể đã đổi.')
    run = {'runId': uuid4().hex, 'profileId': account, 'groupUrl': target, 'createdAt': datetime.now(timezone.utc).isoformat(), 'members': list(members.values()), 'stopped': stop.is_set(), 'partial': len(members) < limit, 'responseErrors': len(errors)}
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    file = output / f"{run['runId']}.json"
    file.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding='utf-8')
    csv_export(file.with_suffix('.csv'), run['members'])
    excel_export(file.with_suffix('.xlsx'), run['members'])
    log(f"Lưu {len(members)} thành viên: {file}")
    return run


def journal(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.execute('CREATE TABLE IF NOT EXISTS attempts (account TEXT, target TEXT, action TEXT, status TEXT, detail TEXT, PRIMARY KEY(account, target, action))')
    db.execute('CREATE TABLE IF NOT EXISTS assignments (account TEXT, uid TEXT, member TEXT, PRIMARY KEY(account, uid))')
    db.execute('CREATE TABLE IF NOT EXISTS campaigns (account TEXT PRIMARY KEY, name TEXT, min_count INTEGER, max_count INTEGER, enabled INTEGER NOT NULL DEFAULT 0)')
    db.execute('CREATE TABLE IF NOT EXISTS friend_status (account TEXT, target TEXT, status TEXT, detail TEXT, checked_at TEXT, PRIMARY KEY(account, target))')
    migrate = not db.execute("SELECT 1 FROM sqlite_master WHERE name='send_receipts'").fetchone()
    db.execute('CREATE TABLE IF NOT EXISTS send_receipts (account TEXT, target TEXT, confirmed_at TEXT, evidence TEXT, PRIMARY KEY(account,target))')
    db.execute('CREATE TABLE IF NOT EXISTS account_state (account TEXT PRIMARY KEY, state TEXT, detail TEXT, updated_at TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS account_errors (account TEXT, operation TEXT, detail TEXT, created_at TEXT)')
    if migrate:
        # Legacy sent timestamps were not saved; migration time is not a send time.
        db.execute("INSERT INTO send_receipts SELECT account,target,NULL,'legacy_sent' FROM attempts WHERE action='friend' AND status='sent'")
        db.execute("INSERT OR IGNORE INTO send_receipts SELECT account,target,NULL,'recovered_pending' FROM attempts WHERE action='friend' AND status='pending' AND detail='Đã xác nhận lại trên trang cá nhân Facebook.'")
    db.commit()
    return db


def account_progress(db, account, state, detail=''):
    db.execute('INSERT OR REPLACE INTO account_state VALUES (?,?,?,?)',
        (account, state, detail, datetime.now(timezone.utc).isoformat()))
    db.commit()


@contextmanager
def account_run(db, account, operation, stop, log):
    try:
        account_progress(db, account, 'running', operation)
        log(f'{account[:8]} · {operation}')
        yield
        account_progress(db, account, 'stopped' if stop.is_set() else 'done', operation)
        log(f'{account[:8]} · ' + ('Đã dừng' if stop.is_set() else 'Hoàn tất'))
    except Exception as error:
        if isinstance(error, sqlite3.Error):
            raise  # A failed journal must not be treated as an ordinary account error.
        detail = traceback.format_exc()
        db.execute('INSERT INTO account_errors VALUES (?,?,?,?)',
            (account, operation, detail, datetime.now(timezone.utc).isoformat()))
        account_progress(db, account, 'error', f'{type(error).__name__}: {error}')
        log(f'{account[:8]} · Lỗi nick, đã lưu nhật ký: {type(error).__name__}: {error}')
        raise
    finally:
        db.close()


def account_stats(db):
    """All records, never the paginated history. Relationship counts are last observed states."""
    rows = {}
    for account, in db.execute('SELECT account FROM attempts UNION SELECT account FROM friend_status UNION SELECT account FROM account_state UNION SELECT account FROM send_receipts UNION SELECT account FROM account_errors'):
        rows[account] = dict(sent=0, pending=0, accepted=0, other=0, unverified=0, unknown=0, errors=0,
            preexisting=0, state='idle', detail='', updated_at='', checked_at='')
    for account, target, confirmed_at, evidence, relation, checked_at in db.execute(
        'SELECT r.account,r.target,r.confirmed_at,r.evidence,s.status,s.checked_at FROM send_receipts r '
        'LEFT JOIN friend_status s ON s.account=r.account AND s.target=r.target'):
        row = rows[account]
        row['sent'] += 1
        if relation == 'pending':
            row['pending'] += 1
        elif relation == 'already_friend' and checked_at and (not confirmed_at or checked_at >= confirmed_at):
            row['accepted'] += 1
        elif relation == 'not_friend':
            row['other'] += 1  # Cannot distinguish rejection, cancellation, or removal.
        else:
            row['unverified'] += 1
    for account, count in db.execute("SELECT account,COUNT(*) FROM attempts WHERE action='friend' AND status IN ('unknown','submitting') GROUP BY account"):
        rows[account]['unknown'] = count
    for account, count in db.execute('SELECT account,COUNT(*) FROM account_errors GROUP BY account'):
        rows[account]['errors'] = count
    for account, count in db.execute("SELECT s.account,COUNT(*) FROM friend_status s LEFT JOIN send_receipts r ON r.account=s.account AND r.target=s.target WHERE r.target IS NULL AND s.status='already_friend' GROUP BY s.account"):
        rows[account]['preexisting'] = count
    for account, checked_at in db.execute("SELECT account,MAX(checked_at) FROM friend_status WHERE status IN ('pending','already_friend','not_friend') GROUP BY account"):
        rows[account]['checked_at'] = checked_at or ''
    for account, state, detail, updated_at in db.execute('SELECT * FROM account_state'):
        rows[account].update(state=state, detail=detail, updated_at=updated_at)
    return rows


def invitation_targets(db, account):
    # ponytail: 100/account per refresh; oldest checked first, repeat for larger histories.
    rows = db.execute("SELECT a.target FROM attempts a LEFT JOIN friend_status s ON s.account=a.account AND s.target=a.target "
        "WHERE a.account=? AND a.action='friend' AND a.status IN ('sent','pending','already_friend','unknown','submitting') "
        "ORDER BY COALESCE(s.checked_at,''),a.rowid LIMIT 100", (account,)).fetchall()
    return [dict(profileId=parse_qs(urlsplit(target).query)['id'][0], profileLink=target,
        fullName=parse_qs(urlsplit(target).query)['id'][0], profileType='User') for target, in rows]


def save_assignment(db, account, name, members, min_count, max_count, enabled):
    if type(min_count) is not int or type(max_count) is not int or not 1 <= min_count <= max_count <= 100:
        raise ValueError('Khoảng số lượng mỗi nick: 1–100, min ≤ max.')
    db.execute('DELETE FROM assignments WHERE account=?', (account,))
    seen = set()
    for member in members:
        uid = str(member.get('profileId', ''))
        if re.fullmatch(r'[0-9]+', uid) and uid not in seen and member.get('profileType') == 'User':
            seen.add(uid)
            db.execute('INSERT INTO assignments VALUES (?, ?, ?)', (account, uid, json.dumps(member, ensure_ascii=False)))
    db.execute('INSERT OR REPLACE INTO campaigns VALUES (?, ?, ?, ?, ?)', (account, name, min_count, max_count, int(bool(enabled))))
    db.commit()


def load_campaigns(db):
    return db.execute('SELECT account, name, min_count, max_count, enabled FROM campaigns ORDER BY name').fetchall()


def assigned_members(db, account):
    return [json.loads(row[0]) for row in db.execute('SELECT member FROM assignments WHERE account=? ORDER BY rowid', (account,))]


def attempt_status(db, account, uid):
    target = f'https://www.facebook.com/profile.php?id={uid}'
    row = db.execute('SELECT status FROM attempts WHERE account=? AND target=? AND action=?', (account, target, 'friend')).fetchone()
    return row[0] if row else 'Chưa gửi'


def recipient_history(db):
    """All accounts, no display limit; saved ticks are preferences, not sent invites."""
    rows = {}
    for target, account, status in db.execute("SELECT target,account,status FROM attempts WHERE action='friend'"):
        rows.setdefault(target, {}).setdefault(account, {})['attempt'] = status
    for target, account, status, checked_at in db.execute('SELECT target,account,status,checked_at FROM friend_status'):
        rows.setdefault(target, {}).setdefault(account, {}).update(relation=status, checked_at=checked_at)
    for target, account, confirmed_at in db.execute('SELECT target,account,confirmed_at FROM send_receipts'):
        rows.setdefault(target, {}).setdefault(account, {}).update(sent=True, confirmed_at=confirmed_at)
    return rows


def campaign_targets(db, account, count, members=None):
    if type(count) is not int or not 1 <= count <= 100:
        raise ValueError('Số lời mời mỗi nick: 1–100.')
    members = list(members) if members is not None else assigned_members(db, account)
    random.SystemRandom().shuffle(members)
    return friend_targets(members, count, db, account)


def allocate_campaigns(db, accounts, members, min_count, max_count, max_accounts=None):
    """Split one selected pool across accounts once; each UID appears at most once."""
    if not isinstance(accounts, (list, tuple)) or not accounts:
        raise ValueError('Chọn ít nhất một nick.')
    accounts = list(dict.fromkeys(accounts))
    if max_accounts is None:
        max_accounts = len(accounts)
    if type(max_accounts) is not int or not 1 <= max_accounts <= len(accounts):
        raise ValueError('Số nick trong một phiên không hợp lệ.')
    if type(min_count) is not int or type(max_count) is not int or not 1 <= min_count <= max_count <= 100:
        raise ValueError('Khoảng số lượng mỗi nick: 1–100, min ≤ max.')
    pool, seen = [], set()
    for member in members:
        if not isinstance(member, dict) or member.get('profileType') != 'User':
            continue
        uid = str(member.get('profileId', ''))
        target = f'https://www.facebook.com/profile.php?id={uid}'
        if not re.fullmatch(r'[0-9]+', uid) or uid in seen:
            continue
        seen.add(uid)
        # An uncertain or successful invite from any account reserves this UID globally.
        used = db.execute("SELECT 1 FROM attempts WHERE target=? AND action='friend' LIMIT 1", (target,)).fetchone()
        used = used or db.execute("SELECT 1 FROM friend_status WHERE target=? AND status IN ('already_friend','pending') LIMIT 1", (target,)).fetchone()
        if used:
            continue
        pool.append(dict(member, profileLink=target))
    random.SystemRandom().shuffle(pool)
    plans, offset = [], 0
    for account in accounts[:max_accounts]:
        count = campaign_count(min_count, max_count)
        chosen = []
        while offset < len(pool) and len(chosen) < count:
            member = pool[offset]
            offset += 1
            uid = str(member['profileId'])
            if attempt_status(db, account, uid) != 'Chưa gửi' or relation_status(db, account, uid) in ('already_friend', 'pending'):
                continue
            chosen.append(member)
        if chosen:
            plans.append({'account': account, 'targets': chosen, 'requested': count})
    return plans, pool[offset:]


def campaign_count(min_count, max_count):
    if type(min_count) is not int or type(max_count) is not int or not 1 <= min_count <= max_count <= 100:
        raise ValueError('Khoảng số lượng mỗi nick: 1–100, min ≤ max.')
    return random.SystemRandom().randint(min_count, max_count)


def friend_targets(members, count, db, account):
    if type(count) is not int or not 1 <= count <= 100:
        raise ValueError('Số lời mời mỗi lượt: 1–100.')
    picked, seen = [], set()
    for member in members:
        if not isinstance(member, dict):
            continue
        uid = str(member.get('profileId', ''))
        if not re.fullmatch(r'[0-9]+', uid) or uid in seen or member.get('profileType') != 'User':
            continue
        seen.add(uid)
        target = f'https://www.facebook.com/profile.php?id={uid}'
        if relation_status(db, account, uid) in ('already_friend', 'pending'):
            continue
        if not db.execute('SELECT 1 FROM attempts WHERE account=? AND target=? AND action=?', (account, target, 'friend')).fetchone():
            picked.append(dict(member, profileLink=target))
        if len(picked) >= count:
            break
    return picked


async def send_friends(root, account, targets, db_path, stop, log, shared=False, window=None, delay=(30, 60)):
    if not 1 <= len(targets) <= 100:
        raise ValueError('Danh sách gửi: 1–100 người.')
    validate_targets(targets)
    delay = validate_delay(delay)
    result = {'sent': 0, 'skipped': 0, 'unknown': 0, 'stopped': False}
    db = journal(db_path)
    with account_run(db, account, 'Gửi lời mời', stop, log):
        async with open_profile(root, account, window) as context:
            page = await context.new_page()
            for index, member in enumerate(targets):
                if stop.is_set():
                    result['stopped'] = True
                    break
                target = member['profileLink']
                account_progress(db, account, 'running', f"{index + 1}/{len(targets)} · {member['fullName']}")
                parsed = facebook_url(target)
                uid = parse_qs(parsed.query).get('id', [''])[0]
                if parsed.path != '/profile.php' or not uid.isdecimal():
                    raise ValueError('Danh sách gửi chỉ nhận ID số đã crawl.')
                try:
                    status = 'checking'
                    if shared:
                        # Claim globally before navigation; SQLite serializes competing workers.
                        db.execute('BEGIN IMMEDIATE')
                        if db.execute("SELECT 1 FROM attempts WHERE target=? AND action='friend' LIMIT 1", (target,)).fetchone() or db.execute("SELECT 1 FROM friend_status WHERE target=? AND status IN ('already_friend','pending') LIMIT 1", (target,)).fetchone():
                            db.rollback()
                            result['skipped'] += 1
                            continue
                    db.execute('INSERT INTO attempts VALUES (?, ?, ?, ?, ?)', (account, target, 'friend', 'checking', ''))
                    db.commit()
                except sqlite3.IntegrityError:
                    db.rollback()
                    result['skipped'] += 1
                    continue
                try:
                    if not await navigate(page, target, stop, log):
                        db.execute("DELETE FROM attempts WHERE account=? AND target=? AND action='friend' AND status='checking'", (account, target))
                        db.commit()
                        result['stopped'] = True
                        break
                    await page.wait_for_timeout(2000)
                    await guard(page)
                    scope = profile_controls(page)
                    buttons = scope.get_by_role('button', name=ADD).filter(visible=True)
                    relation = await detect_relation(page)
                    if relation == 'pending':
                        status = 'pending'
                        result['skipped'] += 1
                    elif relation == 'already_friend':
                        status = 'already_friend'
                        result['skipped'] += 1
                    elif relation != 'not_friend':
                        # No click occurred: skip this target without quarantining the whole run.
                        status = relation
                        result['skipped'] += 1
                        db.execute('DELETE FROM attempts WHERE account=? AND target=? AND action=? AND status=?',
                            (account, target, 'friend', 'checking'))
                        log(f"Bỏ qua {member['fullName']}: " + ('không có nút kết bạn.' if relation == 'unavailable'
                            else 'không nhận diện duy nhất nút kết bạn; chưa bấm gửi.'))
                    else:
                        try:
                            await prepare_friend_button(page, buttons)
                        except Exception as error:
                            await guard(page)
                            status = 'blocked_ui'
                            result['skipped'] += 1
                            db.execute('DELETE FROM attempts WHERE account=? AND target=? AND action=? AND status=?',
                                (account, target, 'friend', 'checking'))
                            db.execute('INSERT OR REPLACE INTO friend_status VALUES (?, ?, ?, ?, ?)',
                                (account, target, status, f'{type(error).__name__}: {error}'[:2000], datetime.now(timezone.utc).isoformat()))
                            db.commit()
                            log(f"Bỏ qua {member['fullName']} | UID {uid}: nút bị che/chưa bấm được; chưa gửi lời mời.")
                            if index + 1 < len(targets):
                                await wait_between(stop, log, delay)
                            continue
                        if stop.is_set():
                            db.execute('DELETE FROM attempts WHERE account=? AND target=? AND action=?', (account, target, 'friend'))
                            db.commit()
                            result['stopped'] = True
                            break
                        # Write before external mutation; unknown outcomes never auto-retry.
                        status = 'submitting'
                        db.execute('UPDATE attempts SET status=? WHERE account=? AND target=? AND action=?', ('submitting', account, target, 'friend'))
                        db.commit()
                        await buttons.click(timeout=8000)
                        await guard(page)
                        await scope.get_by_role('button', name=CANCEL).filter(visible=True).wait_for(timeout=10000)
                        await guard(page)
                        status = 'sent'
                        result['sent'] += 1
                    db.execute('UPDATE attempts SET status=? WHERE account=? AND target=? AND action=?', (status, account, target, 'friend'))
                    if status == 'sent':
                        db.execute('INSERT OR IGNORE INTO send_receipts VALUES (?,?,?,?)',
                            (account, target, datetime.now(timezone.utc).isoformat(), 'sent'))
                    db.execute('INSERT OR REPLACE INTO friend_status VALUES (?, ?, ?, ?, ?)',
                        (account, target, 'pending' if status == 'sent' else status, '', datetime.now(timezone.utc).isoformat()))
                    db.commit()
                    log(f"{index + 1}/{len(targets)} · {member['fullName']} · {status}")
                except Exception as error:
                    if status == 'checking':
                        db.execute('DELETE FROM attempts WHERE account=? AND target=? AND action=? AND status=?',
                            (account, target, 'friend', 'checking'))
                    else:
                        db.execute('UPDATE attempts SET status=?, detail=? WHERE account=? AND target=? AND action=?',
                            ('unknown', f'{type(error).__name__}: {error}'[:2000], account, target, 'friend'))
                    db.commit()
                    result['unknown'] += 1
                    log(f"Dừng tại {member['fullName']} | UID {uid}: {error}. " +
                        ('Chưa bấm gửi; không khóa đích.' if status == 'checking' else 'Kết quả gửi chưa xác định; không gửi lại tự động.'))
                    raise
                if index + 1 < len(targets):
                    await wait_between(stop, log, delay)
    return result


def relation_status(db, account, uid):
    target = f'https://www.facebook.com/profile.php?id={uid}'
    row = db.execute('SELECT status FROM friend_status WHERE account=? AND target=?', (account, target)).fetchone()
    return row[0] if row else 'Chưa kiểm tra'


def friend_history(db):
    names = {}
    for raw, in db.execute('SELECT member FROM assignments'):
        member = json.loads(raw)
        names[str(member['profileId'])] = member.get('fullName', '')
    return [dict(account=account, target=target, uid=parse_qs(urlsplit(target).query).get('id', [''])[0],
        name=names.get(parse_qs(urlsplit(target).query).get('id', [''])[0], ''), status=status,
        detail=detail, relation=relation or 'Chưa kiểm tra', updated_at=updated_at or '')
        for account, target, status, detail, relation, updated_at in db.execute(
            "SELECT a.account,a.target,a.status,a.detail,s.status,s.checked_at FROM attempts a "
            "LEFT JOIN friend_status s ON s.account=a.account AND s.target=a.target "
            "WHERE a.action='friend' ORDER BY a.rowid DESC LIMIT 1000")]


def validate_targets(targets):
    seen = set()
    for member in targets:
        if not isinstance(member, dict) or member.get('profileType') != 'User':
            raise ValueError('Chỉ nhận User đã crawl.')
        uid = str(member.get('profileId', ''))
        target = member.get('profileLink', '')
        if not re.fullmatch(r'[0-9]+', uid) or uid in seen or target != f'https://www.facebook.com/profile.php?id={uid}':
            raise ValueError('Đích phải là UID số duy nhất và link profile chính xác.')
        seen.add(uid)


def profile_controls(page):
    # ponytail: supported Facebook header layout; skip if its suggestions toggle disappears.
    return page.get_by_role('main').get_by_role('button', name=PROFILE_MENU).filter(visible=True).locator(
        'xpath=ancestor::div[count(.//*[@role="button" or self::button]) > 1][1]')


async def detect_relation(page):
    scope = profile_controls(page)
    counts = [await scope.get_by_role('button', name=pattern).filter(visible=True).count()
        for pattern in (FRIENDS, CANCEL, ADD)]
    if not any(counts):
        # Facebook hydrates profile controls after DOMContentLoaded.
        await page.wait_for_timeout(3000)
        await guard(page)
        counts = [await scope.get_by_role('button', name=pattern).filter(visible=True).count()
            for pattern in (FRIENDS, CANCEL, ADD)]
    if not any(counts):
        return 'unavailable'
    if sum(counts) != 1:
        return 'unknown'
    return ('already_friend', 'pending', 'not_friend')[counts.index(1)]


async def check_friend_status(root, account, members, db_path, stop, log, window=None):
    if not 1 <= len(members) <= 100:
        raise ValueError('Số người kiểm tra: 1–100.')
    db = journal(db_path)
    result = {'checked': 0, 'already_friend': 0, 'pending': 0, 'not_friend': 0, 'unavailable': 0, 'unknown': 0, 'stopped': False}
    with account_run(db, account, 'Kiểm tra lời mời / bạn bè', stop, log):
        async with open_profile(root, account, window) as context:
            page = await context.new_page()
            for index, member in enumerate(members):
                if stop.is_set():
                    result['stopped'] = True
                    break
                uid = str(member.get('profileId', ''))
                if not uid.isdecimal():
                    continue
                target = f'https://www.facebook.com/profile.php?id={uid}'
                account_progress(db, account, 'running', f'Kiểm tra {index + 1}/{len(members)} · {uid}')
                status = 'unknown'
                detail = ''
                try:
                    if not await navigate(page, target, stop, log):
                        result['stopped'] = True
                        break
                    await page.wait_for_timeout(1200)
                    await guard(page)
                    status = await detect_relation(page)
                    if status == 'unknown':
                        detail = 'Không xác định control.'
                    elif status == 'unavailable':
                        detail = 'Không có nút kết bạn trên trang này.'
                except Exception as error:
                    log(f'Kiểm tra UID {uid} lỗi; giữ quan hệ lần xác minh trước: {error}')
                    raise
                db.execute('INSERT OR REPLACE INTO friend_status VALUES (?, ?, ?, ?, ?)', (account, target, status, detail, datetime.now(timezone.utc).isoformat()))
                if status == 'pending' and db.execute("SELECT 1 FROM attempts WHERE account=? AND target=? AND action='friend' AND status IN ('unknown','submitting')", (account, target)).fetchone():
                    db.execute('INSERT OR IGNORE INTO send_receipts VALUES (?,?,?,?)',
                        (account, target, datetime.now(timezone.utc).isoformat(), 'recovered_pending'))
                if status in ('pending', 'already_friend'):
                    db.execute("UPDATE attempts SET status=?, detail=? WHERE account=? AND target=? AND action='friend' AND status IN ('unknown','submitting')",
                        (status, 'Đã xác nhận lại trên trang cá nhân Facebook.', account, target))
                db.commit()
                result['checked'] += 1
                result[status] += 1
                log(f'{index + 1}/{len(members)} · {member.get("fullName", uid)} · {status}')
                for _ in range(3):
                    if stop.is_set():
                        break
                    await asyncio.sleep(1)
    return result


async def send_campaigns(root, campaigns, db_path, stop, log, parallel=1, shared=False, browser=None, delay=(30, 60)):
    if not campaigns:
        raise ValueError('Chưa có chiến dịch đã bật.')
    if type(parallel) is not int or not 1 <= parallel <= 10:
        raise ValueError('Số nick đồng thời: 1–10.')
    delay = validate_delay(delay)
    root = Path(root).resolve()
    seen, targets_seen = set(), set()
    for campaign in campaigns:
        account = campaign.get('account')
        targets = campaign.get('targets') or []
        if account in seen or not isinstance(account, str) or not re.fullmatch(r'[0-9a-f]{32}', account) or not 1 <= len(targets) <= 100:
            raise ValueError('Chiến dịch không hợp lệ.')
        seen.add(account)
        validate_targets(targets)
        if shared:
            uids = {str(member['profileId']) for member in targets}
            if targets_seen & uids:
                raise ValueError('Phân công chung chứa UID trùng giữa nick.')
            targets_seen.update(uids)
    pending = deque(campaigns)
    results = {}
    windows = [window_bounds(browser, slot, min(parallel, len(campaigns))) for slot in range(min(parallel, len(campaigns)))]
    with closing(journal(db_path)) as db:
        for campaign in campaigns:
            account_progress(db, campaign['account'], 'queued', f"Chờ gửi {len(campaign['targets'])} người")
    async def worker(slot):
        while not stop.is_set():
            if not pending:
                return
            campaign = pending.popleft()
            account = campaign['account']
            log(f"Mở nick {campaign.get('name', account[:8])} · {len(campaign['targets'])} đích")
            def account_log(message):
                log(f"{campaign.get('name', account[:8])} · {message}")
            try:
                account_result = await send_friends(root, account, campaign['targets'], db_path, stop, account_log,
                    shared=shared, window=windows[slot], delay=delay)
                results[account] = dict(account=account, name=campaign.get('name', ''), **account_result)
            except sqlite3.Error:
                stop.set()
                raise
            except Exception as error:
                results[account] = dict(account=account, name=campaign.get('name', ''), error=f'{type(error).__name__}: {error}')
                account_log(f'Lỗi nick; tiếp tục nick khác: {type(error).__name__}: {error}')
            log(f"Đóng nick {campaign.get('name', account[:8])}")
            if not pending:
                return
            await wait_between(stop, account_log, delay)
    outcomes = await asyncio.gather(*(worker(slot) for slot in range(len(windows))), return_exceptions=True)
    with closing(journal(db_path)) as db:
        for campaign in pending:
            account_progress(db, campaign['account'], 'stopped', 'Chưa mở nick; phiên đã dừng')
    # Wait for all active profiles to close before propagating an error.
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            raise outcome
    return {'campaigns': [results[c['account']] for c in campaigns if c['account'] in results],
        'stopped': stop.is_set()}


async def refresh_invitations(root, accounts, db_path, stop, log, browser=None):
    results = []
    for account in accounts:
        if stop.is_set():
            break
        with closing(journal(db_path)) as db:
            targets = invitation_targets(db, account)
        if not targets:
            log(f'{account[:8]} · Chưa có lời mời cần kiểm tra.')
            continue
        try:
            result = await check_friend_status(root, account, targets, db_path, stop, log, window=window_bounds(browser))
            results.append(dict(account=account, **result))
        except sqlite3.Error:
            raise
        except Exception as error:
            results.append(dict(account=account, error=f'{type(error).__name__}: {error}'))
            log(f'{account[:8]} · Kiểm tra lỗi; tiếp tục nick khác.')
    return dict(accounts=results, stopped=stop.is_set())


async def interact(root, account, url, action, message, db_path, stop, log, window=None):
    parsed = facebook_url(url)
    if not ('/posts/' in parsed.path or '/permalink/' in parsed.path or parsed.path in ('/story.php', '/permalink.php')):
        raise ValueError('Dùng permalink bài viết Facebook.')
    if action not in ('like', 'comment') or action == 'comment' and (not message.strip() or len(message) > 2000):
        raise ValueError('Bình luận cần nội dung 1–2000 ký tự.')
    db = journal(db_path)
    try:
        if db.execute('SELECT 1 FROM attempts WHERE account=? AND target=? AND action=?', (account, url, action)).fetchone():
            raise ValueError('Bài này đã xử lý/đang chờ xác minh. Tool không tự lặp.')
        async with open_profile(root, account, window) as context:
            page = await context.new_page()
            if not await navigate(page, url, stop, log):
                return {'stopped': True}
            await page.wait_for_timeout(2500)
            await guard(page)
            dialogs = page.get_by_role('dialog').filter(visible=True)
            scope = dialogs if await dialogs.count() == 1 else page.get_by_role('main')
            if action == 'like':
                control = scope.get_by_role('button', name=re.compile(r'^(Like|Thích)$', re.I)).filter(visible=True)
            else:
                control = scope.get_by_role('textbox', name=re.compile(r'write a comment|comment as|viết bình luận|bình luận với tư cách', re.I)).filter(visible=True)
            if await control.count() != 1:
                raise RuntimeError('Không xác định duy nhất control; dừng để tránh thao tác sai bài.')
            if stop.is_set():
                return
            db.execute('INSERT INTO attempts VALUES (?, ?, ?, ?, ?)', (account, url, action, 'submitting', ''))
            db.commit()
            try:
                if action == 'like':
                    await control.click()
                    await scope.get_by_role('button', name=re.compile(r'^(Unlike|Bỏ thích)$', re.I)).filter(visible=True).wait_for(timeout=10000)
                else:
                    await control.fill(message)
                    await control.press('Enter')
                    await scope.get_by_text(message, exact=True).filter(visible=True).first.wait_for(timeout=10000)
                await guard(page)
                db.execute('UPDATE attempts SET status=? WHERE account=? AND target=? AND action=?', ('done', account, url, action))
                db.commit()
            except Exception:
                db.execute('UPDATE attempts SET status=? WHERE account=? AND target=? AND action=?', ('unknown', account, url, action))
                db.commit()
                raise
            log(f'{action}: xác nhận trên giao diện Facebook.')
    finally:
        db.close()
