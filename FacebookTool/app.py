"""Local desktop UI; PAB owns login, tool keeps per-account plans."""
import argparse
import asyncio
import json
import os
import queue
import sqlite3
import threading
import traceback
import tkinter as tk
from contextlib import closing
from pathlib import Path
from uuid import uuid4
from tkinter import filedialog, messagebox, ttk
from facebook_crawler import (allocate_campaigns, assigned_members, campaign_count, campaign_targets,
    check_friend_status, crawl, excel_export, friend_targets, friend_history, interact, journal, load_campaigns,
    save_assignment, send_campaigns, send_friends, validate_group_url, validate_delay,
    account_stats, refresh_invitations, recipient_history)
from portable_profiles import APP_ROOT, DEFAULT_ROOT, chromium_path, list_profiles, window_bounds

HERE = APP_ROOT
DATA = HERE / 'data'
DB = DATA / 'actions.sqlite3'
LABELS = {'Chưa gửi': 'Chưa gửi', 'Chưa kiểm tra': 'Chưa kiểm tra', 'checking': 'Đang kiểm tra',
    'submitting': 'Đang gửi / cần kiểm tra', 'sent': 'Đã gửi lời mời', 'pending': 'Đang chờ',
    'already_friend': 'Đã là bạn', 'not_friend': 'Chưa là bạn', 'unavailable': 'Không có nút kết bạn',
    'blocked_ui': 'Nút bị che · chưa gửi', 'unknown': 'Chưa xác định · cần kiểm tra'}

MEMBER_FILTERS = ('Có thể gửi · chưa nick nào xử lý', 'Chưa gửi bởi nick này · nick khác có thể đã xử lý',
    'Tool đã gửi · nick hiện tại', 'Đang chờ · nick hiện tại', 'Đã là bạn · nick hiện tại',
    'Gửi chưa rõ · nick hiện tại', 'Đã xử lý · nick khác', 'Tất cả dữ liệu')


def processed(row):
    return bool(row.get('attempt') or row.get('sent') or row.get('relation') in ('pending', 'already_friend'))


def filter_members(members, history, account, mode):
    result = []
    for member in members:
        accounts = history.get(f"https://www.facebook.com/profile.php?id={member['profileId']}", {})
        own = accounts.get(account, {})
        matches = {
            MEMBER_FILTERS[0]: member.get('profileType') == 'User' and not any(processed(row) for row in accounts.values()),
            MEMBER_FILTERS[1]: member.get('profileType') == 'User' and not processed(own),
            MEMBER_FILTERS[2]: bool(own.get('sent')),
            MEMBER_FILTERS[3]: own.get('relation') == 'pending',
            MEMBER_FILTERS[4]: own.get('relation') == 'already_friend',
            MEMBER_FILTERS[5]: own.get('attempt') in ('unknown', 'submitting', 'checking'),
            MEMBER_FILTERS[6]: any(other != account and processed(row) for other, row in accounts.items()),
            MEMBER_FILTERS[7]: True,
        }
        if matches[mode]:
            result.append(member)
    return result


def read_members(file):
    file = Path(file)
    if file.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('JSON lớn hơn 8 MB.')
    payload = json.loads(file.read_text(encoding='utf-8-sig'))
    members = payload.get('members') if isinstance(payload, dict) else None
    if not isinstance(members, list) or len(members) > 10000:
        raise ValueError('JSON cần members[] tối đa 10000 bản ghi.')
    for member in members:
        if not isinstance(member, dict) or not isinstance(member.get('fullName'), str) or not str(member.get('profileId', '')).isdecimal():
            raise ValueError('Member cần fullName và profileId số hợp lệ.')
        if member.get('profileType') not in ('User', 'Page', 'Unknown'):
            member['profileType'] = 'Unknown'
    return members


class App:
    def __init__(self, root, pab_root):
        self.root, self.busy, self.members = root, False, []
        self.events, self.stop = queue.Queue(), threading.Event()
        self.closing = False
        self.controls, self.profiles = [], []
        self.checked, self.current_account = set(), None
        self.chosen_accounts = set()
        self.member_page = 0
        self.page_size = tk.StringVar(value='100')
        self.member_filter = tk.StringVar(value=MEMBER_FILTERS[0])
        self.selection_summary = tk.StringVar()
        self.page_label = tk.StringVar()
        self.all_members = tk.BooleanVar(value=False)
        self.all_accounts = tk.BooleanVar(value=False)
        self.root.title('FacebookTool · Nhiều tài khoản')
        self.root.geometry(f'{min(1280, self.root.winfo_screenwidth() - 60)}x{min(900, self.root.winfo_screenheight() - 80)}')
        style = ttk.Style(root)
        style.configure('.', font=('Segoe UI', 10))
        style.configure('Treeview', rowheight=28)
        style.configure('Treeview.Heading', font=('Segoe UI', 10, 'bold'))
        style.configure('Auto.TButton', font=('Segoe UI', 11, 'bold'), padding=(12, 8))
        self.pab = tk.StringVar(value=str(pab_root))
        self.account, self.group = tk.StringVar(), tk.StringVar()
        self.amount, self.friend_count = tk.StringVar(value='100'), tk.StringVar(value='5')
        self.minimum, self.maximum = tk.StringVar(value='5'), tk.StringVar(value='10')
        self.pool_minimum, self.pool_maximum = tk.StringVar(value='5'), tk.StringVar(value='10')
        self.session_accounts = tk.StringVar(value='1')
        self.parallel_accounts = tk.StringVar(value='1')
        self.enabled = tk.BooleanVar(value=False)
        self.post, self.message = tk.StringVar(), tk.StringVar()
        self.action = tk.StringVar(value='like')
        self.status = tk.StringVar(value='Chọn tài khoản. Đóng profile trong PAB trước khi chạy.')
        self.account_count = tk.StringVar(value='Đã chọn 0 nick')
        browser = {}
        try:
            browser = json.loads((DATA / 'browser.json').read_text(encoding='utf-8'))
            window_bounds(browser)
            validate_delay((browser.get('delay_min', 30), browser.get('delay_max', 60)))
        except FileNotFoundError:
            pass
        except (ValueError, TypeError, AttributeError, OSError) as error:
            browser = {}
            self.status.set(f'Cấu hình trình duyệt lỗi; dùng 900 × 700: {error}')
        self.browser_width = tk.StringVar(value=str(browser.get('width', 900)))
        self.browser_height = tk.StringVar(value=str(browser.get('height', 700)))
        self.browser_tile = tk.BooleanVar(value=browser.get('tile', True))
        self.delay_minimum = tk.StringVar(value=str(browser.get('delay_min', 30)))
        self.delay_maximum = tk.StringVar(value=str(browser.get('delay_max', 60)))
        self.history_filter = tk.StringVar(value='Tất cả nick')
        self.history_rows = {}
        self.stats_chosen = set()
        self.stats_all = tk.BooleanVar(value=False)
        guide = ttk.LabelFrame(root, text='Cách dùng', padding=8)
        guide.pack(side='top', fill='x', padx=10, pady=5)
        ttk.Label(guide, text=(
            'Đăng nhập trong PAB, đóng cửa sổ profile rồi Tải lại tài khoản.\n'
            '1. Dữ liệu crawl: mở JSON / Crawl, tick người.   2. Auto kết bạn: tick nick, nhập số lượng, xem trước rồi xác nhận gửi.'
        ), justify='left', wraplength=1180).pack(anchor='w')
        frame = ttk.Frame(root, padding=10)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(2, weight=1)

        def entry(parent, variable, **kwargs):
            control = ttk.Entry(parent, textvariable=variable, **kwargs)
            self.controls.append(control)
            return control

        def field(row, label, variable, parent=frame):
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky='w')
            entry(parent, variable).grid(row=row, column=1, sticky='ew', padx=8, pady=3)

        field(0, 'Thư mục PAB', self.pab)
        self.button(frame, 'Chọn thư mục', self.choose_root).grid(row=0, column=2)
        ttk.Label(frame, text='Nick hiện tại').grid(row=1, column=0, sticky='w')
        self.accounts = ttk.Combobox(frame, textvariable=self.account, state='readonly')
        self.accounts.grid(row=1, column=1, sticky='ew', padx=8)
        self.accounts.bind('<<ComboboxSelected>>', self.account_changed)
        self.controls.append(self.accounts)
        self.button(frame, 'Tải lại tài khoản', self.reload).grid(row=1, column=2)
        self.button(frame, 'Mở PAB / đăng nhập', self.open_pab).grid(row=1, column=3, padx=4)
        browser_row = ttk.LabelFrame(frame, text='Cửa sổ trình duyệt · áp dụng khi tool mở nick', padding=6)
        browser_row.grid(row=2, column=0, columnspan=4, sticky='ew', pady=4)
        ttk.Label(browser_row, text='Rộng (px)').pack(side='left')
        entry(browser_row, self.browser_width, width=6).pack(side='left', padx=5)
        ttk.Label(browser_row, text='Cao (px)').pack(side='left')
        entry(browser_row, self.browser_height, width=6).pack(side='left', padx=5)
        control = ttk.Checkbutton(browser_row, text='Tự xếp cạnh nhau', variable=self.browser_tile)
        control.pack(side='left', padx=8)
        self.controls.append(control)
        self.button(browser_row, 'Lưu kích thước', self.browser_settings).pack(side='left', padx=5)
        ttk.Label(browser_row, text='Tự thu nhỏ để vừa màn hình; giữ vị trí mỗi nick khi chạy song song.').pack(side='left', padx=6)
        delay_row = ttk.Frame(frame)
        delay_row.grid(row=3, column=0, columnspan=4, sticky='w')
        ttk.Label(delay_row, text='Nghỉ giữa các đích · mỗi nick: từ').pack(side='left')
        entry(delay_row, self.delay_minimum, width=6).pack(side='left', padx=5)
        ttk.Label(delay_row, text='đến').pack(side='left')
        entry(delay_row, self.delay_maximum, width=6).pack(side='left', padx=5)
        ttk.Label(delay_row, text='giây · chọn ngẫu nhiên trong khoảng; 1–3600.').pack(side='left')
        self.button(delay_row, 'Lưu cấu hình', self.browser_settings).pack(side='left', padx=8)
        def scrollable_tab(parent):
            outer = ttk.Frame(parent)
            outer.rowconfigure(0, weight=1)
            outer.columnconfigure(0, weight=1)
            canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0)
            inner = ttk.Frame(canvas, padding=10)
            window = canvas.create_window((0, 0), window=inner, anchor='nw')
            vertical = ttk.Scrollbar(outer, orient='vertical', command=canvas.yview)
            horizontal = ttk.Scrollbar(outer, orient='horizontal', command=canvas.xview)
            canvas.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
            canvas.grid(row=0, column=0, sticky='nsew')
            vertical.grid(row=0, column=1, sticky='ns')
            horizontal.grid(row=1, column=0, sticky='ew')
            inner.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
            canvas.bind('<Configure>', lambda event: canvas.itemconfigure(window, width=max(event.width, inner.winfo_reqwidth())))
            return outer, inner

        self.tabs = ttk.Notebook(frame)
        frame.rowconfigure(2, weight=0)
        frame.rowconfigure(4, weight=1)
        self.tabs.grid(row=4, column=0, columnspan=4, sticky='nsew', pady=8)
        data_page, data_tab = scrollable_tab(self.tabs)
        auto_page, auto_tab = scrollable_tab(self.tabs)
        interaction_tab = ttk.Frame(self.tabs, padding=10)
        for tab, title in [(data_page, '1. Dữ liệu crawl'), (auto_page, '2. Auto kết bạn'), (interaction_tab, '3. Tương tác')]:
            self.tabs.add(tab, text=title)
            tab.columnconfigure(1, weight=1)
        data_tab.rowconfigure(4, weight=1)
        field(0, 'URL group (ID số)', self.group, data_tab)
        row = ttk.Frame(data_tab)
        row.grid(row=1, column=0, columnspan=4, sticky='w', pady=6)
        ttk.Label(row, text='Member cần lấy:').pack(side='left')
        entry(row, self.amount, width=7).pack(side='left', padx=6)
        for title, command in [('Crawl', self.start_crawl), ('Mở JSON đã crawl', self.load),
            ('Xuất Excel .xlsx', self.export_excel), ('Mở dữ liệu', self.open_data)]:
            self.button(row, title, command).pack(side='left', padx=3)
        ttk.Label(frame, textvariable=self.status, wraplength=1000).grid(row=5, column=0, columnspan=3, sticky='w', pady=4)
        row = ttk.Frame(data_tab)
        row.grid(row=2, column=0, columnspan=4, sticky='ew', pady=6)
        self.member_select_all = ttk.Checkbutton(row, text='Chọn tất cả nhóm đang lọc · mọi trang', variable=self.all_members,
            command=self.toggle_all_members)
        self.member_select_all.pack(side='left')
        self.controls.append(self.member_select_all)
        self.button(row, 'Chọn người trên trang này', lambda: self.mark_rows(True, page_only=True)).pack(side='left', padx=8)
        ttk.Label(row, text='Tick lưu riêng từng nick; người ẩn không vào lượt gửi.').pack(side='left', padx=8)
        row = ttk.Frame(data_tab)
        row.grid(row=3, column=0, columnspan=4, sticky='ew', pady=4)
        ttk.Label(row, text='Lọc người:').pack(side='left')
        self.member_filters = ttk.Combobox(row, textvariable=self.member_filter, values=MEMBER_FILTERS,
            state='readonly', width=37)
        self.member_filters.pack(side='left', padx=6)
        self.member_filters.bind('<<ComboboxSelected>>', lambda _: self.change_page(0, reset=True))
        self.controls.append(self.member_filters)
        ttk.Label(row, textvariable=self.selection_summary).pack(side='left', padx=6)
        box = ttk.Frame(data_tab)
        box.grid(row=4, column=0, columnspan=4, sticky='nsew')
        self.table = ttk.Treeview(box, columns=('tick', 'name', 'uid', 'type', 'relation', 'sent', 'senders'),
            show='headings', selectmode='extended', height=10)
        for key, label, width in [('tick', 'Chọn', 50), ('name', 'Tên', 165), ('uid', 'UID', 150),
            ('type', 'Loại', 65), ('relation', 'Quan hệ · nick hiện tại', 155), ('sent', 'Xử lý · nick hiện tại', 170),
            ('senders', 'Nick đã xử lý (đúp dòng xem rõ)', 280)]:
            self.table.heading(key, text=label)
            self.table.column(key, width=width, stretch=key != 'tick')
        scroll = ttk.Scrollbar(box, command=self.table.yview)
        horizontal = ttk.Scrollbar(box, orient='horizontal', command=self.table.xview)
        self.table.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        self.table.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        horizontal.pack(side='bottom', fill='x')
        self.table.bind('<Button-1>', self.tick_click)
        self.table.bind('<space>', self.toggle_rows)
        self.table.bind('<Double-1>', self.member_detail)
        row = ttk.Frame(data_tab)
        row.grid(row=5, column=0, columnspan=4, sticky='ew', pady=6)
        ttk.Label(row, text='Người/trang:').pack(side='left')
        size = ttk.Combobox(row, textvariable=self.page_size, values=['50', '100', '200'], state='readonly', width=5)
        size.pack(side='left', padx=6)
        size.bind('<<ComboboxSelected>>', lambda _: self.change_page(0, reset=True))
        self.controls.append(size)
        self.previous_page = self.button(row, 'Trang trước', lambda: self.change_page(-1))
        self.previous_page.pack(side='left', padx=4)
        ttk.Label(row, textvariable=self.page_label).pack(side='left', padx=8)
        self.next_page = self.button(row, 'Trang sau', lambda: self.change_page(1))
        self.next_page.pack(side='left', padx=4)
        row = ttk.Frame(data_tab)
        row.grid(row=6, column=0, columnspan=4, sticky='w', pady=5)
        for title, command in [('Tick dòng chọn', lambda: self.mark_rows(True)),
            ('Bỏ tick dòng chọn', lambda: self.mark_rows(False)), ('Kiểm tra bạn bè (dòng chọn / tick)', self.check_status),
            ('Tiếp: Auto kết bạn', lambda: self.tabs.select(auto_tab))]:
            self.button(row, title, command).pack(side='left', padx=3)
        plan = ttk.LabelFrame(auto_tab, text='Danh sách riêng · dành cho nick có người và số lượng riêng', padding=6)
        plan.grid(row=2, column=0, columnspan=4, sticky='ew', pady=6)
        ttk.Label(plan, text='Số lượng từ').pack(side='left')
        entry(plan, self.minimum, width=6).pack(side='left', padx=4)
        ttk.Label(plan, text='đến').pack(side='left')
        entry(plan, self.maximum, width=6).pack(side='left', padx=4)
        control = ttk.Checkbutton(plan, text='Bật nick chạy', variable=self.enabled)
        control.pack(side='left', padx=10)
        self.controls.append(control)
        self.button(plan, 'Lưu cấu hình nick', self.save_current).pack(side='left', padx=5)
        ttk.Label(plan, text='1–100; ngẫu nhiên trong khoảng; thiếu đích thì gửi ít hơn.').pack(side='left', padx=8)
        campaign_box = ttk.LabelFrame(auto_tab, text='Bước 1 · Chọn nick để chạy', padding=8)
        auto_tab.rowconfigure(0, weight=1)
        campaign_box.grid(row=0, column=0, columnspan=4, sticky='nsew', pady=4)
        row = ttk.Frame(campaign_box)
        row.pack(fill='x', pady=(0, 6))
        self.account_select_all = ttk.Checkbutton(row, text='Chọn tất cả nick', variable=self.all_accounts,
            command=lambda: self.mark_accounts(self.all_accounts.get()))
        self.account_select_all.pack(side='left')
        self.controls.append(self.account_select_all)
        ttk.Label(row, textvariable=self.account_count).pack(side='left', padx=15)
        self.button(row, 'Cấu hình nick ở dòng chọn', self.select_campaign).pack(side='left', padx=3)
        self.button(row, 'Bật/tắt danh sách riêng', self.toggle_campaign).pack(side='left', padx=3)
        self.button(row, 'Auto kết bạn · danh sách riêng đã bật', self.preview_campaigns).pack(side='left', padx=3)
        self.campaign_table = ttk.Treeview(campaign_box, columns=('chosen', 'enabled', 'name', 'range', 'assigned'),
            show='headings', selectmode='extended', height=3)
        for key, label, width in [('chosen', 'Chọn chạy', 85), ('enabled', 'Bật danh sách riêng', 160), ('name', 'Nick', 320),
            ('range', 'Khoảng số lượng', 180), ('assigned', 'Số đích tick', 140)]:
            self.campaign_table.heading(key, text=label)
            self.campaign_table.column(key, width=width)
        nick_scroll = ttk.Scrollbar(campaign_box, command=self.campaign_table.yview)
        nick_horizontal = ttk.Scrollbar(campaign_box, orient='horizontal', command=self.campaign_table.xview)
        self.campaign_table.configure(yscrollcommand=nick_scroll.set, xscrollcommand=nick_horizontal.set)
        nick_scroll.pack(side='right', fill='y')
        self.campaign_table.pack(fill='both', expand=True)
        nick_horizontal.pack(side='bottom', fill='x')
        self.campaign_table.bind('<Button-1>', self.campaign_click)
        self.campaign_table.bind('<space>', self.toggle_account_rows)
        allocation = ttk.LabelFrame(auto_tab, text='Bước 2 · Auto kết bạn: tự chia người đã tick cho các nick, tránh trùng', padding=8)
        allocation.grid(row=1, column=0, columnspan=4, sticky='ew', pady=6)
        row = ttk.Frame(allocation)
        row.pack(anchor='w')
        ttk.Label(row, text='Số nick chạy / lượt:').pack(side='left')
        self.entry(row, self.session_accounts, width=5).pack(side='left', padx=4)
        ttk.Label(row, text='Mở cùng lúc:').pack(side='left', padx=(12, 0))
        self.entry(row, self.parallel_accounts, width=5).pack(side='left', padx=4)
        ttk.Label(row, text='Mỗi nick kết bạn từ').pack(side='left', padx=(12, 0))
        self.entry(row, self.pool_minimum, width=5).pack(side='left', padx=4)
        ttk.Label(row, text='đến').pack(side='left')
        self.entry(row, self.pool_maximum, width=5).pack(side='left', padx=4)
        ttk.Label(row, text='người (1–100)').pack(side='left')
        ttk.Label(allocation, text=(
            'Số nick/lượt giới hạn tổng nick chạy; Mở cùng lúc = 1 chạy lần lượt, = 2 chạy hai nick song song.\n'
            'Lấy người tick trong nhóm đang lọc của nick hiện tại; loại người đã xử lý ở bất kỳ nick nào.\n'
            'Mỗi người chỉ phân một nick; số người ngẫu nhiên trong khoảng. Nghỉ theo cấu hình phía trên.\n'
            'UID Đã gửi / Đang chờ / Đã là bạn / Gửi chưa rõ bị loại. UID đã là bạn nhưng chưa kiểm tra sẽ bị phát hiện và bỏ qua khi mở trang.'
        ), justify='left', wraplength=1100).pack(anchor='w', pady=6)
        control = self.button(allocation, 'Auto kết bạn · Xem phân công và xác nhận gửi', self.preview_allocation)
        control.configure(style='Auto.TButton')
        control.pack(anchor='w')
        quick = ttk.Frame(auto_tab)
        quick.grid(row=3, column=0, columnspan=4, sticky='w', pady=4)
        ttk.Label(quick, text='Gửi nhanh nick hiện tại · chỉ đích tick · số lượng:').pack(side='left')
        entry(quick, self.friend_count, width=6).pack(side='left', padx=6)
        self.button(quick, 'Auto kết bạn · nick hiện tại', self.friends).pack(side='left', padx=4)
        ttk.Label(auto_tab, textvariable=self.selection_summary).grid(row=4, column=0, columnspan=4, sticky='w')
        field(0, 'Permalink bài tương tác', self.post, interaction_tab)
        field(1, 'Nội dung bình luận', self.message, interaction_tab)
        row = ttk.Frame(interaction_tab)
        row.grid(row=2, column=0, columnspan=4, sticky='w', pady=8)
        combo = ttk.Combobox(row, textvariable=self.action, values=['like', 'comment'], state='readonly', width=10)
        combo.pack(side='left', padx=4)
        self.controls.append(combo)
        self.button(row, 'Xem trước tương tác', self.interaction).pack(side='left', padx=4)
        self.history_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(self.history_tab, text='4. Lịch sử kết bạn')
        row = ttk.Frame(self.history_tab)
        row.pack(fill='x', pady=4)
        ttk.Label(row, text='Nick gửi:').pack(side='left')
        self.history_accounts = ttk.Combobox(row, textvariable=self.history_filter, state='readonly', width=30)
        self.history_accounts.pack(side='left', padx=6)
        self.history_accounts.bind('<<ComboboxSelected>>', lambda _: self.refresh_history())
        ttk.Button(row, text='Tải lại lịch sử', command=self.refresh_history).pack(side='left', padx=4)
        ttk.Button(row, text='Chi tiết dòng chọn', command=self.history_detail).pack(side='left', padx=4)
        ttk.Label(self.history_tab, text='1.000 bản ghi gần nhất · Đã gửi = tool xác nhận lời mời; Đang chờ = thấy lời mời trên Facebook.\n'
            'Chưa xác định: kiểm tra lại đúng nick gửi, không tự gửi lại. Danh sách cập nhật khi tool chạy.', wraplength=1100).pack(anchor='w', pady=4)
        box = ttk.Frame(self.history_tab)
        box.pack(fill='both', expand=True)
        self.history_table = ttk.Treeview(box, columns=('sender', 'recipient', 'uid', 'status', 'relation', 'time'), show='headings', height=8)
        for key, title, width in [('sender', 'Nick gửi', 160), ('recipient', 'Người nhận', 220), ('uid', 'UID người nhận', 180),
            ('status', 'Kết quả gửi', 230), ('relation', 'Quan hệ gần nhất', 180), ('time', 'Cập nhật (UTC)', 170)]:
            self.history_table.heading(key, text=title)
            self.history_table.column(key, width=width)
        scroll = ttk.Scrollbar(box, command=self.history_table.yview)
        self.history_table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.history_table.pack(fill='both', expand=True)
        self.history_table.bind('<Double-1>', lambda _: self.history_detail())
        stats_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(stats_tab, text='5. Theo dõi nick')
        row = ttk.Frame(stats_tab)
        row.pack(fill='x', pady=4)
        self.stats_select_all = ttk.Checkbutton(row, text='Chọn tất cả nick', variable=self.stats_all,
            command=self.select_stats_all)
        self.stats_select_all.pack(side='left', padx=4)
        self.controls.append(self.stats_select_all)
        self.button(row, 'Kiểm tra lại lời mời · nick đã tick', self.refresh_sent).pack(side='left', padx=4)
        ttk.Button(row, text='Chi tiết / lỗi nick', command=self.stats_detail).pack(side='left', padx=4)
        ttk.Button(row, text='Tải lại số liệu', command=self.refresh_stats).pack(side='left', padx=4)
        ttk.Label(stats_tab, text='Tick nick rồi kiểm tra lại: chỉ đọc Facebook, tối đa 100 người/nick/lượt, ưu tiên người lâu chưa kiểm tra.\n'
            'Đã gửi = lời mời đã xác nhận (kể cả xác minh lại sau lỗi). Đã thành bạn = lời mời của tool, không cộng bạn bè có sẵn.\n'
            'Đang chờ / đã thành bạn là trạng thái lần kiểm tra gần nhất; không cập nhật tự động từ Facebook.',
            wraplength=1180).pack(anchor='w', pady=6)
        box = ttk.Frame(stats_tab)
        box.pack(fill='both', expand=True)
        self.stats_table = ttk.Treeview(box, columns=('chosen', 'name', 'state', 'sent', 'pending', 'accepted', 'other', 'unverified', 'unknown', 'errors', 'time'),
            show='headings', selectmode='extended', height=8)
        for key, title, width in [('chosen', 'Chọn', 50), ('name', 'Nick', 130), ('state', 'Tiến trình', 130),
            ('sent', 'Đã gửi', 75), ('pending', 'Đang chờ', 85), ('accepted', 'Đã thành bạn', 115),
            ('other', 'Không còn lời mời', 140), ('unverified', 'Gửi · chưa rõ quan hệ', 155),
            ('unknown', 'Gửi chưa xác định', 140), ('errors', 'Lỗi nick (lần)', 110), ('time', 'Kiểm tra cuối (UTC)', 165)]:
            self.stats_table.heading(key, text=title)
            self.stats_table.column(key, width=width, minwidth=width, stretch=False)
        scroll = ttk.Scrollbar(box, command=self.stats_table.yview)
        scroll.pack(side='right', fill='y')
        horizontal = ttk.Scrollbar(stats_tab, orient='horizontal', command=self.stats_table.xview)
        horizontal.pack(fill='x')
        self.stats_table.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        self.stats_table.pack(fill='both', expand=True)
        self.stats_table.bind('<Button-1>', self.stats_click)
        self.stats_table.bind('<Double-1>', lambda _: self.stats_detail())
        self.tabs.bind('<<NotebookTabChanged>>', lambda _: (self.refresh_history(), self.refresh_stats()))
        ttk.Button(frame, text='Dừng sau thao tác hiện tại', command=self.stop.set).grid(row=5, column=3, padx=4)
        self.logs = tk.Text(frame, height=3, state='disabled', wrap='word', font=('Consolas', 9))
        self.logs.grid(row=6, column=0, columnspan=4, sticky='ew', pady=6)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        with closing(journal(DB)) as db:
            db.execute("UPDATE account_state SET state='interrupted' WHERE state IN ('running','queued')")
            db.commit()
        self.reload()
        self.refresh_history()
        self.refresh_stats()
        self.root.after(100, self.poll)

    def browser_settings(self, count=1):
        settings = dict(width=int(self.browser_width.get()), height=int(self.browser_height.get()), tile=self.browser_tile.get())
        settings['delay_min'], settings['delay_max'] = self.delay_range()
        screen = (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight() - 48)
        if os.name == 'nt':
            import ctypes
            from ctypes.wintypes import RECT
            rect = RECT()
            if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):
                screen = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
        settings['screen'] = screen
        window_bounds(settings, 0, count)
        DATA.mkdir(parents=True, exist_ok=True)
        file = DATA / 'browser.json'
        file.with_suffix('.tmp').write_text(json.dumps({key: settings[key] for key in ('width', 'height', 'tile', 'delay_min', 'delay_max')}), encoding='utf-8')
        file.with_suffix('.tmp').replace(file)
        self.status.set(f"Đã lưu cửa sổ {settings['width']} × {settings['height']} px; nghỉ {settings['delay_min']}–{settings['delay_max']} giây mỗi nick.")
        return settings

    def delay_range(self):
        return validate_delay((int(self.delay_minimum.get()), int(self.delay_maximum.get())))

    def refresh_history(self):
        options = ['Tất cả nick'] + [f"{p['displayName']} · {p['profileId'][:8]}" for p in self.profiles]
        self.history_accounts.configure(values=options)
        if self.history_filter.get() not in options:
            self.history_filter.set(options[0])
        index = options.index(self.history_filter.get())
        account = self.profiles[index - 1]['profileId'] if index else None
        names = {p['profileId']: p['displayName'] for p in self.profiles}
        selected = self.history_table.selection()
        with closing(journal(DB)) as db:
            rows = friend_history(db)
        self.history_table.delete(*self.history_table.get_children())
        self.history_rows = {}
        for row in rows:
            if account and row['account'] != account:
                continue
            key = row['account'] + ':' + row['uid']
            self.history_rows[key] = row
            self.history_table.insert('', 'end', iid=key, values=(names.get(row['account'], row['account'][:8]),
                row['name'] or row['uid'], row['uid'], LABELS.get(row['status'], row['status']),
                LABELS.get(row['relation'], row['relation']), row['updated_at'][:19].replace('T', ' ')))
        for key in selected:
            if key in self.history_rows:
                self.history_table.selection_add(key)

    def history_detail(self):
        selected = self.history_table.selection()
        if not selected:
            return
        row = self.history_rows[selected[0]]
        window = tk.Toplevel(self.root)
        window.title('Chi tiết lời mời kết bạn')
        details = tk.Text(window, width=95, height=18, wrap='word')
        details.pack(fill='both', expand=True)
        details.insert('end', f"Nick gửi: {self.history_table.set(selected[0], 'sender')} | {row['account']}\n"
            f"Người nhận: {row['name']} | {row['uid']}\n{row['target']}\n"
            f"Kết quả: {LABELS.get(row['status'], row['status'])}\nQuan hệ: {LABELS.get(row['relation'], row['relation'])}\n"
            f"Cập nhật: {row['updated_at']}\n\n{row['detail'] or 'Không có lỗi được ghi nhận.'}")
        details.configure(state='disabled')

    def refresh_stats(self):
        if not hasattr(self, 'stats_table'):
            return
        selected = self.stats_table.selection()
        top = self.stats_table.yview()[0]
        with closing(journal(DB)) as db:
            self.stats_rows = account_stats(db)
        names = {p['profileId']: p['displayName'] for p in self.profiles}
        states = {'idle': 'Chưa chạy', 'queued': 'Chờ đến lượt', 'running': 'Đang chạy', 'done': 'Hoàn tất',
            'error': 'Lỗi · xem log', 'stopped': 'Đã dừng', 'interrupted': 'Phiên trước bị ngắt'}
        self.stats_table.delete(*self.stats_table.get_children())
        for account in dict.fromkeys([*names, *self.stats_rows]):
            row = self.stats_rows.get(account, {})
            state = row.get('state', 'idle')
            label = states.get(state, state)
            self.stats_table.insert('', 'end', iid=account, values=('✓' if account in self.stats_chosen else '☐',
                names.get(account, account[:8]), label, *(row.get(key, 0) for key in ('sent', 'pending', 'accepted', 'other', 'unverified', 'unknown', 'errors')),
                row.get('checked_at', '')[:19].replace('T', ' ')))
        children = set(self.stats_table.get_children())
        self.stats_table.selection_set([account for account in selected if account in children])
        self.stats_table.yview_moveto(top)
        self.stats_chosen.intersection_update(names)
        self.stats_all.set(bool(names and self.stats_chosen >= names.keys()))

    def select_stats_all(self):
        self.stats_chosen = {p['profileId'] for p in self.profiles} if self.stats_all.get() else set()
        self.refresh_stats()

    def stats_click(self, event):
        if self.busy or self.stats_table.identify_column(event.x) != '#1':
            return
        account = self.stats_table.identify_row(event.y)
        if account not in {p['profileId'] for p in self.profiles}:
            return
        self.stats_chosen.symmetric_difference_update({account})
        self.stats_table.selection_set(account)
        self.refresh_stats()
        return 'break'

    def refresh_sent(self):
        accounts = [p['profileId'] for p in self.profiles if p['profileId'] in self.stats_chosen]
        if not accounts:
            raise ValueError('Tick ít nhất một nick ở bảng theo dõi.')
        self.job(refresh_invitations(Path(self.pab.get()), accounts, DB, self.stop, self.log, browser=self.browser_settings()))

    def stats_detail(self):
        selected = self.stats_table.selection()
        if not selected:
            return
        account = selected[0]
        row = self.stats_rows.get(account, {})
        with closing(journal(DB)) as db:
            errors = db.execute('SELECT created_at,operation,detail FROM account_errors WHERE account=? ORDER BY rowid DESC LIMIT 100', (account,)).fetchall()
        window = tk.Toplevel(self.root)
        window.title('Theo dõi nick · ' + self.stats_table.set(account, 'name'))
        details = tk.Text(window, width=105, height=24, wrap='word')
        scroll = ttk.Scrollbar(window, command=details.yview)
        scroll.pack(side='right', fill='y')
        details.configure(yscrollcommand=scroll.set)
        details.pack(fill='both', expand=True)
        details.insert('end', f"Nick: {account}\nTiến trình: {row.get('detail', '')}\n"
            f"Bạn bè chưa có bằng chứng tool gửi: {row.get('preexisting', 0)} (không cộng vào đã thành bạn).\n"
            'Không còn lời mời: thấy nút Kết bạn; không suy đoán người nhận từ chối hay lời mời bị hủy.\n'
            'Lỗi nick: số sự kiện lỗi đã lưu, không phải số lời mời thất bại.\n'
            'Nhật ký dưới đây: 100 lỗi gần nhất; toàn bộ lỗi giữ trong data/actions.sqlite3.\n\n')
        for timestamp, operation, detail in errors:
            details.insert('end', f'{timestamp} · {operation}\n{detail}\n\n')
        details.configure(state='disabled')

    def button(self, frame, title, command):
        def wrapped():
            try:
                if not self.busy:
                    command()
            except Exception as error:
                messagebox.showerror('FacebookTool', str(error), parent=self.root)
        button = ttk.Button(frame, text=title, command=wrapped)
        self.controls.append(button)
        return button

    def entry(self, frame, variable, **kwargs):
        control = ttk.Entry(frame, textvariable=variable, **kwargs)
        self.controls.append(control)
        return control

    def choose_root(self):
        path = filedialog.askdirectory(parent=self.root)
        if path:
            self.save_current()
            self.pab.set(path)
            self.current_account = None
            self.chosen_accounts.clear()
            self.reload()

    def reload(self):
        if self.current_account:
            self.save_current()
        try:
            self.profiles = list_profiles(Path(self.pab.get()))
        except (ValueError, OSError, sqlite3.Error) as error:
            self.profiles = []
            self.accounts.configure(values=[])
            self.account.set('')
            self.current_account = None
            self.status.set(f'{error} Bấm Mở PAB / đăng nhập, tạo tài khoản Facebook rồi Tải lại tài khoản.')
            self.refresh_campaigns()
            return
        names = [f"{p['displayName']} · {p['profileId'][:8]}" for p in self.profiles]
        self.accounts.configure(values=names)
        index = next((i for i, p in enumerate(self.profiles) if p['profileId'] == self.current_account), 0)
        self.account.set(names[index] if names else '')
        self.current_account = None
        if names:
            self.load_account()
        self.refresh_campaigns()
        self.status.set(f'{len(names)} tài khoản Facebook. Đóng profile trong PAB trước khi chạy.')

    def account_changed(self, event=None):
        if self.busy:
            return
        previous = self.current_account
        try:
            self.save_current()
            self.load_account()
        except Exception as error:
            index = next((i for i, p in enumerate(self.profiles) if p['profileId'] == previous), -1)
            if index >= 0:
                self.accounts.current(index)
            messagebox.showerror('FacebookTool', str(error), parent=self.root)

    def selected(self):
        index = self.accounts.current()
        if index < 0:
            raise ValueError('Chọn tài khoản Facebook.')
        return Path(self.pab.get()).resolve(), self.profiles[index]['profileId']

    def load_account(self):
        _, account = self.selected()
        with closing(journal(DB)) as db:
            settings = db.execute('SELECT min_count,max_count,enabled FROM campaigns WHERE account=?', (account,)).fetchone()
            assignments = assigned_members(db, account)
        self.current_account = account
        self.minimum.set(str(settings[0]) if settings else '5')
        self.maximum.set(str(settings[1]) if settings else '10')
        self.enabled.set(bool(settings[2]) if settings else False)
        self.checked = {str(m['profileId']) for m in assignments}
        self.show_members(self.members + assignments)

    def save_current(self):
        if not self.current_account:
            return
        minimum = int(self.minimum.get().strip() or '5')
        maximum = int(self.maximum.get().strip() or '10')
        name = next(p['displayName'] for p in self.profiles if p['profileId'] == self.current_account)
        members = [m for m in self.members if str(m['profileId']) in self.checked]
        with closing(journal(DB)) as db:
            save_assignment(db, self.current_account, name, members, minimum, maximum, self.enabled.get())
        self.refresh_campaigns()

    def persist_ticks(self):
        # Keep settings editing independent of durable member ticks.
        if not self.current_account:
            raise ValueError('Chọn tài khoản Facebook.')
        with closing(journal(DB)) as db:
            settings = db.execute('SELECT min_count,max_count,enabled FROM campaigns WHERE account=?', (self.current_account,)).fetchone()
            name = next(p['displayName'] for p in self.profiles if p['profileId'] == self.current_account)
            save_assignment(db, self.current_account, name,
                [m for m in self.members if str(m['profileId']) in self.checked], *(settings or (5, 10, False)))
        self.refresh_campaigns()

    def show_members(self, members):
        values = {str(m['profileId']): m for m in members}
        if self.current_account:
            with closing(journal(DB)) as db:
                for member in assigned_members(db, self.current_account):
                    values.setdefault(str(member['profileId']), member)
        self.members = list(values.values())
        self.render_members()

    def selected_members(self, account=None, members=None):
        with closing(journal(DB)) as db:
            history = recipient_history(db)
        candidates = members if members is not None else [m for m in self.members if str(m['profileId']) in self.checked]
        return filter_members(candidates, history, account or self.current_account, self.member_filter.get())

    def page_count(self):
        size = max(1, int(self.page_size.get() or '100'))
        return max(1, (len(self.filtered) + size - 1) // size)

    def render_members(self):
        with closing(journal(DB)) as db:
            self.recipient_rows = recipient_history(db)
        self.filtered = filter_members(self.members, self.recipient_rows, self.current_account, self.member_filter.get())
        size = max(1, int(self.page_size.get() or '100'))
        self.member_page = max(0, min(self.member_page, self.page_count() - 1))
        start = self.member_page * size
        visible = self.filtered[start:start + size]
        selected = set(self.table.selection())
        self.table.delete(*self.table.get_children())
        names = {p['profileId']: p['displayName'] for p in self.profiles}
        for member in visible:
            uid = str(member['profileId'])
            accounts = self.recipient_rows.get(f'https://www.facebook.com/profile.php?id={uid}', {})
            own = accounts.get(self.current_account, {})
            relation = own.get('relation', 'Chưa kiểm tra')
            attempt = 'sent' if own.get('sent') else own.get('attempt', 'Chưa gửi')
            senders = '; '.join(f"{names.get(account, account[:8])} · {LABELS.get('sent' if row.get('sent') else row.get('attempt', row.get('relation')), row.get('attempt'))}"
                for account, row in accounts.items() if processed(row))
            self.table.insert('', 'end', iid=uid, values=('✓' if uid in self.checked else '☐',
                member['fullName'], uid, member.get('profileType', 'Unknown'),
                LABELS.get(relation, relation), LABELS.get(attempt, attempt), senders or 'Chưa nick nào xử lý'))
        self.table.selection_set(list(selected & set(self.table.get_children())))
        total = len(self.filtered)
        self.page_label.set(f'Trang {self.member_page + 1}/{self.page_count()} · {start + 1 if total else 0}–{min(start + size, total)} / {total}')
        self.previous_page.configure(state='normal' if self.member_page else 'disabled')
        self.next_page.configure(state='normal' if self.member_page + 1 < self.page_count() else 'disabled')
        valid = {str(m['profileId']) for m in self.filtered if m.get('profileType') == 'User'}
        selected_count = len(valid & self.checked)
        self.all_members.set(bool(valid and valid <= self.checked))
        self.selection_summary.set(f'{self.member_filter.get()} · {len(self.members)} tổng · {total} đang lọc · {selected_count} tick · {len(self.checked - valid)} tick ẩn')
        self.status.set(f'Nick {self.account.get()} · {self.member_filter.get()}. Đúp dòng xem lịch sử từng nick; kiểm tra quan hệ không gửi lời mời.')

    def member_detail(self, event=None):
        if event is not None and self.table.identify_column(event.x) == '#1':
            return
        selected = self.table.selection()
        if not selected:
            return
        uid = selected[0]
        with closing(journal(DB)) as db:
            accounts = recipient_history(db).get(f'https://www.facebook.com/profile.php?id={uid}', {})
        names = {p['profileId']: p['displayName'] for p in self.profiles}
        lines = [f"{self.table.set(uid, 'name')} · UID {uid}",
            'Lịch sử riêng từng nick. Quan hệ phản ánh lần kiểm tra gần nhất, không phải thời gian thực.']
        for account, row in accounts.items():
            lines.append(f"\nNick: {names.get(account, account)} · {account}\n"
                f"Tool xác nhận đã gửi: {'Có' if row.get('sent') else 'Chưa có bằng chứng'}\n"
                f"Lần gửi (UTC): {row.get('confirmed_at') or 'Không có thời gian gửi đã xác nhận'}\n"
                f"Xử lý: {LABELS.get(row.get('attempt'), row.get('attempt', 'Chưa gửi'))}\n"
                f"Quan hệ: {LABELS.get(row.get('relation'), row.get('relation', 'Chưa kiểm tra'))}\n"
                f"Kiểm tra (UTC): {row.get('checked_at') or 'Chưa kiểm tra'}")
        if not accounts:
            lines.append('Chưa nick nào có lịch sử với người này.')
        messagebox.showinfo('Lịch sử người nhận · từng nick', '\n'.join(lines), parent=self.root)

    def change_page(self, delta, reset=False):
        self.member_page = 0 if reset else self.member_page + delta
        self.render_members()

    def toggle_all_members(self):
        self.mark_rows(self.all_members.get(), all_rows=True)

    def mark_rows(self, value, all_rows=False, page_only=False):
        if self.busy:
            return
        old = self.checked.copy()
        valid = {str(m['profileId']) for m in self.filtered if m.get('profileType') == 'User'}
        if all_rows:
            rows = {str(m['profileId']) for m in self.filtered}
        elif page_only:
            rows = set(self.table.get_children())
        else:
            rows = set(self.table.selection())
        if value:
            self.checked.update(rows & valid)
        else:
            self.checked.difference_update(rows)
        try:
            self.persist_ticks()
        except Exception:
            self.checked = old
            raise
        self.render_members()

    def tick_click(self, event):
        if self.busy or self.table.identify_column(event.x) != '#1':
            return
        uid = self.table.identify_row(event.y)
        if uid:
            self.table.selection_set(uid)
            try:
                self.mark_rows(uid not in self.checked)
            except Exception as error:
                messagebox.showerror('FacebookTool', str(error), parent=self.root)
            return 'break'

    def toggle_rows(self, event=None):
        if not self.busy:
            try:
                self.mark_rows(not all(uid in self.checked for uid in self.table.selection()))
            except Exception as error:
                messagebox.showerror('FacebookTool', str(error), parent=self.root)
        return 'break'

    def refresh_campaigns(self):
        if not hasattr(self, 'campaign_table'):
            return
        selected = self.campaign_table.selection()
        top = self.campaign_table.yview()[0]
        present = {profile['profileId'] for profile in self.profiles}
        self.chosen_accounts.intersection_update(present)
        self.campaign_table.delete(*self.campaign_table.get_children())
        with closing(journal(DB)) as db:
            settings = {row[0]: row for row in load_campaigns(db)}
            for profile in self.profiles:
                account, name = profile['profileId'], profile['displayName']
                row = settings.get(account, (account, name, 5, 10, False))
                self.campaign_table.insert('', 'end', iid=account, values=('✓' if account in self.chosen_accounts else '☐',
                    '✓' if row[4] else '☐',
                    f'{name} · {account[:8]}', f'{row[2]}–{row[3]}', len(assigned_members(db, account))))
        self.campaign_table.selection_set([account for account in selected if account in present])
        self.campaign_table.yview_moveto(top)
        self.account_count.set(f'Đã chọn {len(self.chosen_accounts)}/{len(present)} nick')
        self.all_accounts.set(bool(present and self.chosen_accounts >= present))

    def mark_accounts(self, value, rows=None):
        if self.busy:
            return
        rows = set(self.campaign_table.get_children() if rows is None else rows)
        if value:
            self.chosen_accounts.update(rows)
        else:
            self.chosen_accounts.difference_update(rows)
        for account in rows:
            self.campaign_table.set(account, 'chosen', '✓' if account in self.chosen_accounts else '☐')
        self.account_count.set(f'Đã chọn {len(self.chosen_accounts)}/{len(self.profiles)} nick')
        self.all_accounts.set(bool(self.profiles and self.chosen_accounts >= {p['profileId'] for p in self.profiles}))
        self.session_accounts.set(str(max(1, len(self.chosen_accounts))))

    def campaign_click(self, event):
        if self.busy or self.campaign_table.identify_column(event.x) != '#1':
            return
        account = self.campaign_table.identify_row(event.y)
        if account:
            self.campaign_table.selection_set(account)
            self.campaign_table.focus(account)
            self.mark_accounts(account not in self.chosen_accounts, [account])
            return 'break'

    def toggle_account_rows(self, event=None):
        rows = self.campaign_table.selection()
        self.mark_accounts(not all(account in self.chosen_accounts for account in rows), rows)
        return 'break'

    def toggle_campaign(self):
        selected = self.chosen_accounts or set(self.campaign_table.selection())
        if not selected:
            raise ValueError('Chọn nick trong bảng chiến dịch.')
        self.save_current()
        with closing(journal(DB)) as db:
            settings = {row[0]: row for row in load_campaigns(db)}
            for account in selected:
                name = next(p['displayName'] for p in self.profiles if p['profileId'] == account)
                row = settings.get(account, (account, name, 5, 10, False))
                save_assignment(db, account, name, assigned_members(db, account), row[2], row[3], not row[4])
                if account == self.current_account:
                    self.enabled.set(not row[4])
        self.refresh_campaigns()

    def select_campaign(self, event=None):
        if self.busy:
            return
        rows = self.campaign_table.selection()
        if rows:
            index = next(i for i, p in enumerate(self.profiles) if p['profileId'] == rows[0])
            self.accounts.current(index)
            self.account_changed()

    def preview_campaigns(self):
        self.save_current()
        root, _ = self.selected()
        present = {p['profileId'] for p in self.profiles}
        campaigns, lines = [], []
        shared = self.member_filter.get() == MEMBER_FILTERS[0]
        reserved = set()
        with closing(journal(DB)) as db:
            for account, name, minimum, maximum, enabled in load_campaigns(db):
                if not enabled or account not in present:
                    continue
                count = campaign_count(minimum, maximum)
                candidates = self.selected_members(account, assigned_members(db, account))
                if shared:
                    candidates = [m for m in candidates if str(m['profileId']) not in reserved]
                targets = campaign_targets(db, account, count, candidates)
                if not targets:
                    lines.append(f'{name} · {account[:8]}: bỏ qua, không còn đích hợp lệ chưa xử lý.')
                    continue
                campaigns.append(dict(account=account, name=name, targets=targets))
                reserved.update(str(m['profileId']) for m in targets)
                lines.append(f'{name} · {account[:8]}: chọn {count}, có {len(targets)} đích\n' +
                    '\n'.join(f"  {m['fullName']} | {m['profileLink']}" for m in targets))
        if not campaigns:
            raise ValueError('Bật nick và tick đích chưa xử lý trước khi chạy.')
        browser = self.browser_settings()
        delay = self.delay_range()
        lines.append(f'Bộ lọc: {self.member_filter.get()} · áp dụng riêng từng nick; tick ẩn không gửi.\n'
            f'Nghỉ {delay[0]}–{delay[1]} giây giữa các đích của mỗi nick.')
        self.preview('Preview nhiều nick', '\n\n'.join(lines),
            lambda: send_campaigns(root, campaigns, DB, self.stop, self.log, shared=shared, browser=browser, delay=delay))

    def preview_allocation(self):
        selected = [profile['profileId'] for profile in self.profiles if profile['profileId'] in self.chosen_accounts]
        if not selected:
            raise ValueError('Bấm ô Chọn chạy hoặc Chọn tất cả nick trước.')
        candidates = self.selected_members()
        if not candidates:
            raise ValueError('Tick người trong nhóm đang lọc trước khi phân công. Tick ẩn không dùng để gửi.')
        batch = int(self.session_accounts.get().strip() or '1')
        if not 1 <= batch <= len(selected):
            raise ValueError(f'Số nick trong phiên: 1–{len(selected)}.')
        parallel = int(self.parallel_accounts.get().strip() or '1')
        if not 1 <= parallel <= 10:
            raise ValueError('Số nick mở cùng lúc: 1–10. Chọn 1 để chạy tuần tự.')
        with closing(journal(DB)) as db:
            campaigns, remaining = allocate_campaigns(db, selected, candidates,
                int(self.pool_minimum.get().strip() or '5'), int(self.pool_maximum.get().strip() or '10'), batch)
        if not campaigns:
            raise ValueError('Không còn người chưa xử lý để phân công.')
        names = {p['profileId']: p['displayName'] for p in self.profiles}
        lines = [f'Bộ lọc: {self.member_filter.get()} · lấy người tick của {self.account.get()}; tick ẩn không gửi.\n'
            f'Phiên này chạy {len(campaigns)}/{batch} nick; mở tối đa {min(parallel, len(campaigns))} nick cùng lúc.']
        for campaign in campaigns:
            campaign['name'] = names[campaign['account']]
            lines.append(f"{campaign['name']} · {campaign['account'][:8]}: {len(campaign['targets'])}/{campaign['requested']} người\n" +
                '\n'.join(f"  {m['fullName']} | {m['profileLink']}" for m in campaign['targets']))
        lines.append(f'Đích hợp lệ chưa phân công: {len(remaining)} người. Mỗi UID chỉ nằm trong một nick.')
        root = Path(self.pab.get()).resolve()
        browser = self.browser_settings(min(parallel, len(campaigns)))
        delay = self.delay_range()
        lines.append(f"Cửa sổ: {browser['width']} × {browser['height']} px; tự xếp: {'bật' if browser['tile'] else 'tắt'}.")
        lines.append(f'Nghỉ {delay[0]}–{delay[1]} giây giữa các đích của mỗi nick.')
        self.preview('Preview phân công không trùng', '\n\n'.join(lines),
            lambda: self.start_allocation(root, campaigns, parallel, browser, delay))

    def start_allocation(self, root, campaigns, parallel=1, browser=None, delay=(30, 60)):
        plans = DATA / 'plans'
        plans.mkdir(parents=True, exist_ok=True)
        path = plans / f'{uuid4().hex}.json'
        path.write_text(json.dumps({'pabRoot': str(root), 'parallel': parallel, 'delay': delay, 'campaigns': campaigns},
            ensure_ascii=False, indent=2), encoding='utf-8')
        self.log(f'Đã lưu phân công phiên: {path}')
        return send_campaigns(root, campaigns, DB, self.stop, self.log, parallel=parallel, shared=True, browser=browser, delay=delay)

    def preview(self, title, body, operation):
        window = tk.Toplevel(self.root)
        window.title(title)
        ttk.Label(window, text='Danh sách cố định cho lượt này; gửi tối đa số đích hiển thị.', padding=10).pack()
        text = tk.Text(window, width=105, height=22)
        text.pack(fill='both', expand=True, padx=10)
        text.insert('end', body)
        text.configure(state='disabled')
        def submit():
            if messagebox.askyesno('Xác nhận gửi lời mời', 'Gửi lời mời theo danh sách hiển thị?', parent=window):
                try:
                    coroutine = operation()
                except Exception as error:
                    messagebox.showerror('FacebookTool', str(error), parent=window)
                    return
                window.destroy()
                self.job(coroutine)
        ttk.Button(window, text='Xác nhận gửi', command=submit).pack(pady=10)
        window.transient(self.root)
        window.grab_set()

    def check_status(self):
        root, account = self.selected()
        uids = set(self.table.selection()) or {str(m['profileId']) for m in self.selected_members()}
        targets = [m for m in self.members if str(m['profileId']) in uids and m.get('profileType') == 'User']
        if not 1 <= len(targets) <= 100:
            raise ValueError('Chọn 1–100 User cần kiểm tra. Nút này không gửi lời mời.')
        self.job(check_friend_status(root, account, targets, DB, self.stop, self.log, window=window_bounds(self.browser_settings())))

    def friends(self):
        root, account = self.selected()
        with closing(journal(DB)) as db:
            targets = friend_targets(self.selected_members(),
                int(self.friend_count.get()), db, account)
        if not targets:
            raise ValueError('Nhóm đang lọc không có User đã tick đủ điều kiện gửi mới. Người đã xử lý chỉ kiểm tra lại, không tự gửi lại.')
        window = window_bounds(self.browser_settings())
        delay = self.delay_range()
        shared = self.member_filter.get() == MEMBER_FILTERS[0]
        self.preview('Preview gửi nhanh', self.account.get() + '\n\n' +
            '\n'.join(f"{m['fullName']} | {m['profileLink']}" for m in targets) +
            f'\n\nBộ lọc: {self.member_filter.get()} · tick ẩn không gửi.\nNghỉ {delay[0]}–{delay[1]} giây giữa các đích.',
            lambda: send_friends(root, account, targets, DB, self.stop, self.log, shared=shared, window=window, delay=delay))

    def open_pab(self):
        executable = Path(self.pab.get()).resolve() / 'PortableAccountBrowser.exe'
        if not executable.is_file():
            raise ValueError('Chọn thư mục PAB chứa PortableAccountBrowser.exe.')
        os.startfile(executable)

    def job(self, coroutine):
        if self.busy:
            coroutine.close()
            return
        self.busy = True
        self.stop.clear()
        for control in self.controls:
            control.configure(state='disabled')
        def work():
            try:
                self.events.put(('result', asyncio.run(coroutine)))
            except Exception as error:
                detail = DATA / 'last-error.txt'
                try:
                    DATA.mkdir(parents=True, exist_ok=True)
                    detail.write_text(traceback.format_exc(), encoding='utf-8')
                    location = f'\nChi tiết: {detail}'
                except OSError:
                    location = '\nKhông lưu được file lỗi; xem nhật ký phía dưới.'
                self.events.put(('log', str(error)))
                self.events.put(('error', f'{type(error).__name__}: {str(error).split("Call log:")[0][:350].strip()}{location}'))
            finally:
                self.events.put(('done', None))
        threading.Thread(target=work, name='facebook-job').start()

    def log(self, value):
        self.events.put(('log', str(value)))

    def start_crawl(self):
        root, account = self.selected()
        self.job(crawl(root, account, validate_group_url(self.group.get().strip()),
            int(self.amount.get()), DATA / 'runs', self.stop, self.log, window=window_bounds(self.browser_settings())))

    def load(self):
        name = filedialog.askopenfilename(parent=self.root, filetypes=[('Crawl JSON', '*.json')])
        if name:
            self.show_members(read_members(name))

    def export_excel(self):
        if not self.members:
            raise ValueError('Crawl hoặc mở JSON trước khi xuất.')
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension='.xlsx', filetypes=[('Excel', '*.xlsx')])
        if path:
            excel_export(path, self.members)
            self.status.set(f'Đã xuất Excel: {path}')

    def interaction(self):
        root, account = self.selected()
        url, action, message = self.post.get().strip(), self.action.get(), self.message.get().strip()
        if messagebox.askyesno('Xác nhận tương tác',
            f'Tài khoản: {self.account.get()}\nHành động: {action}\nBài viết: {url}\nNội dung: {message}', parent=self.root):
            self.job(interact(root, account, url, action, message, DB, self.stop, self.log, window=window_bounds(self.browser_settings())))

    def open_data(self):
        DATA.mkdir(exist_ok=True)
        os.startfile(DATA)

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'log':
                    try:
                        DATA.mkdir(parents=True, exist_ok=True)
                        with (DATA / 'run.log').open('a', encoding='utf-8') as output:
                            from datetime import datetime
                            output.write(f'{datetime.now().isoformat(timespec="seconds")} · {value}\n')
                    except OSError as error:
                        self.status.set(f'Không lưu được run.log: {error}')
                    self.logs.configure(state='normal')
                    self.logs.insert('end', value + '\n')
                    self.logs.see('end')
                    self.logs.configure(state='disabled')
                    if self.busy and not self.closing:
                        self.status.set(value.split('Call log:')[0][:250])
                    self.refresh_history()
                    self.refresh_stats()
                elif kind == 'result':
                    if isinstance(value, dict) and 'members' in value:
                        self.show_members(value['members'])
                    elif isinstance(value, dict) and ('campaigns' in value or 'accounts' in value):
                        rows = value.get('campaigns', value.get('accounts', []))
                        errors = sum(bool(row.get('error')) for row in rows)
                        self.status.set(f"{'Đã dừng' if value.get('stopped') else 'Xong'} {len(rows)} nick · {errors} nick lỗi. Xem tab Theo dõi nick / nhật ký.")
                    else:
                        self.status.set(json.dumps(value, ensure_ascii=False))
                elif kind == 'error':
                    self.status.set('Lỗi: ' + value)
                    self.log('Lỗi: ' + value)
                elif kind == 'done':
                    self.busy = False
                    for control in self.controls:
                        control.configure(state='readonly' if isinstance(control, ttk.Combobox) else 'normal')
                    status = self.status.get()
                    self.show_members(self.members)
                    self.refresh_campaigns()
                    self.refresh_history()
                    self.refresh_stats()
                    self.status.set(status)
        except queue.Empty:
            pass
        if self.closing and not self.busy:
            self.root.destroy()
        else:
            self.root.after(100, self.poll)

    def close(self):
        if self.busy:
            self.stop.set()
            self.closing = True
            self.status.set('Đang dừng; chờ thao tác hiện tại kết thúc và Chromium đóng.')
        else:
            try:
                self.save_current()
                self.browser_settings()
            except Exception as error:
                self.status.set(f'Đóng app; cấu hình chưa lưu: {error}')
            self.root.destroy()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--pab-root', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--diagnose', action='store_true')
    parser.add_argument('--self-check', action='store_true')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.diagnose or args.self_check:
        try:
            if args.self_check:
                from test_facebook_crawler import main as check, chromium_check
                check()
                asyncio.run(chromium_check(args.pab_root))
            result = {'ok': True, 'appRoot': str(HERE), 'dataRoot': str(DATA), 'pabRoot': str(args.pab_root),
                'chromium': str(chromium_path(args.pab_root))}
            if args.diagnose:
                result['profiles'] = list_profiles(args.pab_root)
        except Exception as error:
            result = {'ok': False, 'error': str(error)}
        output = json.dumps(result, ensure_ascii=False, indent=2)
        if args.report:
            args.report.write_text(output, encoding='utf-8')
        print(output)
        if not result['ok']:
            raise SystemExit(1)
        return
    root = tk.Tk()
    App(root, args.pab_root)
    root.mainloop()


if __name__ == '__main__':
    main()
