"""Use PAB profiles directly; never export or log session cookies."""
import re
import sqlite3
import sys
import os
import math
from contextlib import asynccontextmanager, closing
from pathlib import Path
import psutil

APP_ROOT = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
DEFAULT_ROOT = APP_ROOT.parent / 'PortableAccountBrowser-main'


def profile_path(root, profile_id):
    root = Path(root).resolve()
    if not isinstance(profile_id, str) or not re.fullmatch(r'[0-9a-f]{32}', profile_id):
        raise ValueError('Profile ID không hợp lệ.')
    base = (root / 'data/profiles').resolve()
    path = (base / profile_id).resolve()
    if base not in path.parents or not path.is_dir():
        raise ValueError('Không tìm thấy profile trong PAB đã chọn.')
    return path


def profile_open(path):
    expected = str(Path(path).resolve()).casefold()
    for process in psutil.process_iter(['name']):
        if (process.info.get('name') or '').casefold() not in {'chrome.exe', 'chromium.exe', 'chrome', 'chromium'}:
            continue
        try:
            args = process.cmdline()
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            raise RuntimeError('Không kiểm tra được Chromium. Đóng Chromium trước khi dùng tool.')
        for index, arg in enumerate(args):
            value = arg.partition('=')[2] if arg.startswith('--user-data-dir=') else args[index + 1] if arg == '--user-data-dir' and index + 1 < len(args) else ''
            if value and str(Path(value.strip('"')).resolve()).casefold() == expected:
                return True
    return False


def list_profiles(root=DEFAULT_ROOT):
    root = Path(root).resolve()
    db_path = root / 'data/profiles.sqlite3'
    if not db_path.is_file():
        raise ValueError('Thư mục PAB phải chứa data/profiles.sqlite3.')
    with closing(sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute("SELECT id, display_name FROM profiles WHERE lower(provider) = 'facebook' ORDER BY display_name").fetchall()
    return [{'profileId': row[0], 'displayName': row[1]} for row in rows if re.fullmatch(r'[0-9a-f]{32}', row[0]) and (root / 'data/profiles' / row[0]).is_dir()]


def chromium_path(root=DEFAULT_ROOT):
    root = Path(root).resolve()
    for directory in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        base = os.environ.get(directory)
        candidate = Path(base) / 'Google/Chrome/Application/chrome.exe' if base else None
        if candidate and candidate.is_file():
            return candidate.resolve()
    for folder in ('runtime/chromium', 'pab_public/runtime/chromium'):
        path = root / folder / 'chrome.exe'
        if path.is_file() and path.stat().st_size > 100_000 and (path.parent / 'chrome.dll').is_file():
            return path
    raise ValueError('Thiếu Chromium đầy đủ trong runtime/chromium hoặc pab_public/runtime/chromium.')


def window_bounds(settings=None, slot=0, count=1):
    settings = settings or {}
    width, height = settings.get('width', 900), settings.get('height', 700)
    if type(width) is not int or type(height) is not int or not 500 <= width <= 7680 or not 400 <= height <= 4320:
        raise ValueError('Kích thước trình duyệt: rộng 500–7680, cao 400–4320 pixel.')
    if type(count) is not int or not 1 <= count <= 10 or type(slot) is not int or not 0 <= slot < count:
        raise ValueError('Vị trí cửa sổ không hợp lệ.')
    left, top, screen_width, screen_height = settings.get('screen', (0, 0, 1920, 1080))
    width, height = min(width, screen_width), min(height, screen_height)
    columns = 1
    if settings.get('tile', True):
        layouts = []
        for cols in range(1, count + 1):
            rows = math.ceil(count / cols)
            w, h = min(width, screen_width // cols), min(height, screen_height // rows)
            if w >= 500 and h >= 400:
                layouts.append((min(w / width, h / height), w * h, -cols, w, h))
        if not layouts:
            raise ValueError('Màn hình không đủ chỗ xếp cửa sổ. Giảm số nick mở cùng lúc hoặc tắt tự xếp.')
        _, _, negative_columns, width, height = max(layouts)
        columns = -negative_columns
        left += slot % columns * width
        top += slot // columns * height
    return dict(left=left, top=top, width=width, height=height)


@asynccontextmanager
async def open_profile(root, profile_id, window=None):
    from playwright.async_api import async_playwright
    path = profile_path(root, profile_id)
    if profile_open(path):
        raise RuntimeError('Profile đang mở. Đóng profile này trong PAB trước; tool không tự đóng browser.')
    bounds = window or window_bounds()
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(str(path), executable_path=str(chromium_path(root)), headless=False,
            args=['--profile-directory=Default', f"--window-size={bounds['width']},{bounds['height']}",
                f"--window-position={bounds['left']},{bounds['top']}"], no_viewport=True)
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            session = await context.new_cdp_session(page)
            window_id = (await session.send('Browser.getWindowForTarget'))['windowId']
            await session.send('Browser.setWindowBounds', {'windowId': window_id, 'bounds': {'windowState': 'normal'}})
            await session.send('Browser.setWindowBounds', {'windowId': window_id, 'bounds': bounds})
            await session.detach()
            yield context
        finally:
            await context.close()
