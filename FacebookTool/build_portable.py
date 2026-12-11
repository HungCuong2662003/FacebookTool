"""Build clean Windows bundle from verified PAB public release; no personal data."""
import hashlib
import json
from importlib.metadata import distribution
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
PAB = HERE.parent / 'PortableAccountBrowser-main'


def main():
    subprocess.run([sys.executable, 'test_facebook_crawler.py'], cwd=HERE, check=True)
    public_zip = PAB / 'release/PortableAccountBrowser_Windows_x64_v1.3.1_Public.zip'
    expected = Path(str(public_zip) + '.sha256').read_text().split()[0].lower()
    with public_zip.open('rb') as stream:
        assert hashlib.file_digest(stream, 'sha256').hexdigest() == expected, 'PAB checksum mismatch'
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    release = HERE / 'release' / stamp
    bundle = release / 'FacebookSuite_Windows_x64'
    bundle.mkdir(parents=True, exist_ok=False)
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onedir', '--windowed', '--name', 'FacebookTool', '--noupx', '--collect-all', 'playwright', '--distpath', str(release / 'dist'), '--workpath', str(release / 'build'), '--specpath', str(release), str(HERE / 'app.py')], cwd=HERE, check=True)
    shutil.copytree(release / 'dist/FacebookTool', bundle / 'FacebookTool')
    pab_target = bundle / 'PortableAccountBrowser-main'
    with ZipFile(public_zip) as archive:
        entries = archive.infolist()
        roots = {PurePosixPath(item.filename).parts[0] for item in entries if item.filename}
        wrapper = 'PortableAccountBrowser_Windows_x64_v1.3.1' if 'PortableAccountBrowser_Windows_x64_v1.3.1' in roots else ''
        assert not wrapper or roots <= {wrapper}, 'Unexpected PAB ZIP layout'
        for item in entries:
            parts = PurePosixPath(item.filename).parts
            assert parts and (not wrapper or parts[0] == wrapper)
            assert not any(p in ('..', '.') or ':' in p or '\\' in p for p in parts)
            relative = Path(*(parts[1:] if wrapper else parts))
            if '_internal' in parts or relative.name == 'PortableAccountBrowser.exe':
                continue
            if 'data' in parts:
                assert item.is_dir() or relative.name == '.keep', 'Unexpected PAB personal data'
            destination = pab_target / relative
            if item.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(item) as source, destination.open('wb') as output:
                    shutil.copyfileobj(source, output)
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--distpath', str(release / 'pab-dist'), '--workpath', str(release / 'pab-build'), str(PAB / 'EmailPortableBrowser.spec')], cwd=PAB, check=True)
    shutil.copytree(release / 'pab-dist/PortableAccountBrowser', pab_target, dirs_exist_ok=True)
    (bundle / 'CHAY_TOOL.bat').write_text('@echo off\ncd /d "%~dp0"\nstart "" "FacebookTool\\FacebookTool.exe"\n', encoding='ascii')
    (bundle / 'DANG_NHAP_FB.bat').write_text('@echo off\ncd /d "%~dp0"\nstart "" "PortableAccountBrowser-main\\PortableAccountBrowser.exe"\n', encoding='ascii')
    (bundle / 'HUONG_DAN.txt').write_text('FacebookSuite - Windows 10/11 x64\n\n1. Giai nen TOAN BO ZIP vao thu muc co quyen ghi. Khong chay trong ZIP.\n2. Mo CHAY_TOOL.bat (hoac FacebookTool/FacebookTool.exe). Khong can cai Python.\n3. Bam Mo PAB / dang nhap. Tao profile voi provider Facebook va dang nhap.\n4. Dong cua so profile trong PAB; quay lai tool, bam Tai lai tai khoan.\n5. Chon tai khoan, nhap URL group ID so va so member, bam Crawl.\n6. Tab Du lieu crawl: mo JSON/Crawl; bang co phan trang 50/100/200. O Chon tat ca nguoi (User) · moi trang tick toan bo User; tick luu rieng theo nick. Bam Kiem tra ban be neu can xem quan he.\n7. Nhap khoang So luong tu/den, chon Bat nick chay, bam Luu cau hinh nick. Lap lai cho nick khac.\n8. Tab Auto ket ban: tick nick, nhap so luong, bam Auto ket ban · Xem phan cong va xac nhan gui; kiem tra Preview, roi moi Xac nhan gui.\n9. Neu muon chia pool: Bam checkbox Chon tat ca nick hoac tick tung nick, tick pool nguoi, nhap Nick/phiên, Mở cùng lúc va khoang tu/den, bam Auto ket ban · Xem phan cong va xac nhan gui. So nick/lượt gioi han so nick chay trong lan bam nay; Mo cung luc = 1 chay lan luot, it RAM. Moi UID chi vao mot nick; UID da co lich su bi loai.\n10. Du lieu crawl, quan he va lich su luu canh FacebookTool.exe trong data.\n\nBan gui khong kem tai khoan, cookie hay du lieu crawl cua may build.\nCan Internet de dung Facebook. Dang nhap/xac minh tren may nhan.\nGiu nguyen hai thu muc FacebookTool va PortableAccountBrowser-main canh nhau.\nNeu dung PAB khac, bam Chon thu muc trong tool.\nDa kiem tra offline, GUI va Chromium; chua kiem chung thao tac that tren Facebook.\n', encoding='utf-8-sig')
    shutil.copy2(HERE / 'README.md', bundle / 'HUONG_DAN_CHI_TIET.md')
    guide = bundle / 'HUONG_DAN.txt'
    guide.write_text(guide.read_text(encoding='utf-8-sig').replace('Bam checkbox Chon tat ca nick hoac tick tung nick', 'Bam checkbox Chon chay hoac Chon tat ca nick').replace('Auto ket ban · Xem phan cong va xac nhan gui', 'Xem phan cong nguoi cho nick'), encoding='utf-8-sig')
    notices = bundle / 'LICENSES'
    notices.mkdir()
    for module in ('playwright', 'psutil', 'openpyxl'):
        package = Path(__import__(module).__file__).parent
        for file in package.rglob('*LICENSE*'):
            if file.is_file():
                target = notices / module / file.relative_to(package)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file, target)
    for module in ('playwright', 'psutil', 'openpyxl', 'pyinstaller'):
        package = distribution(module)
        for file in package.files or []:
            if '.dist-info' in str(file) and any(word in str(file).lower() for word in ('license', 'copying')):
                target = notices / module / Path(file).name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(package.locate_file(file), target)
    (notices / 'SOURCES.txt').write_text('PAB: https://github.com/vibtools/PortableAccountBrowser (MIT)\nPlaywright: https://github.com/microsoft/playwright-python (Apache-2.0)\npsutil: https://github.com/giampaolo/psutil (BSD-3-Clause)\nopenpyxl: https://openpyxl.readthedocs.io/ (MIT)\nGraphQL member fields reference: https://github.com/floriandiud/facebook-group-members-scraper (MIT)\n', encoding='utf-8')
    tool = bundle / 'FacebookTool/FacebookTool.exe'
    report = release / 'SELF_CHECK.json'
    subprocess.run([str(tool), '--self-check', '--report', str(report)], cwd=bundle, check=True, timeout=120)
    result = json.loads(report.read_text(encoding='utf-8'))
    assert result['ok'] and Path(result['appRoot']) == tool.parent
    assert Path(result['pabRoot']) == pab_target
    diagnosed = subprocess.run([str(pab_target / 'PortableAccountBrowser.exe'), '--diagnose', '--json'], cwd=bundle, capture_output=True, text=True, check=True, timeout=60)
    (release / 'PAB_CHECK.txt').write_text(diagnosed.stdout or diagnosed.stderr, encoding='utf-8')
    for folder in (bundle / 'FacebookTool/data', pab_target / 'data'):
        assert not any(p.is_file() and p.name != '.keep' for p in folder.rglob('*')), 'Unexpected release data'
    output_zip = release / 'FacebookSuite_Windows_x64.zip'
    with ZipFile(output_zip, 'w', ZIP_DEFLATED, compresslevel=6) as archive:
        for file in sorted(bundle.rglob('*')):
            if file.is_file():
                archive.write(file, file.relative_to(release))
    with ZipFile(output_zip) as archive:
        assert archive.testzip() is None, 'ZIP CRC failed'
    with output_zip.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    Path(str(output_zip) + '.sha256').write_text(f'{digest}  {output_zip.name}\n', encoding='ascii')
    print(f'BUILT: {output_zip}\nSIZE: {output_zip.stat().st_size}\nSHA256: {digest}')


if __name__ == '__main__':
    main()



