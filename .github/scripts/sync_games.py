"""Unified daily auto-sync script for Steam + Nintendo Switch / Switch 2 game libraries.

Designed to run identically on:
  - GitHub Actions (ubuntu-latest, daily cron + manual workflow_dispatch)
  - Local Windows PC (testing / manual sync)

Environment variables (NEVER hardcode secrets!):
  STEAM_API_KEY           Steam Web API key (optional; preserves existing Steam games if omitted)
  STEAM_ID                64-bit Steam ID (default: 76561199024059089)
  NINTENDO_SESSION_TOKEN  Long-lived Nintendo Store OAuth session_token (optional; preserves existing Switch games if omitted)

Outputs (relative to Website repo root):
  assets/data/games.js            Window payload consumed dynamically by index.html (no HTML rebuild needed!)
  assets/img/artg-steam-*.webp    550x780 crisp WebP covers for Steam games
  assets/img/artg-switch-*.webp   550x780 bespoke Switch 2 cartridge label covers for Nintendo games
"""
import concurrent.futures, io, json, os, re, socket, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageOps

REPO_ROOT = Path(__file__).resolve().parents[2]
GAMES_JS = REPO_ROOT / 'assets' / 'data' / 'games.js'
IMG_DIR = REPO_ROOT / 'assets' / 'img'
IMG_DIR.mkdir(parents=True, exist_ok=True)

NINTENDO_CLIENT_ID = '5c38e31cd085304b'
NINTENDO_UA = 'com.nintendo.znej/1.6.0 (Android)'
DEFAULT_STEAM_ID = '76561199024059089'


def make_opener():
    proxy = os.environ.get('HTTPS_PROXY') or os.environ.get('HTTP_PROXY')
    if not proxy and os.name == 'nt':
        for port in (7890, 7897, 10809):
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.35):
                    proxy = f'http://127.0.0.1:{port}'
                    break
            except OSError:
                pass
    return urllib.request.build_opener(
        *([urllib.request.ProxyHandler({'http': proxy, 'https': proxy})] if proxy else [])
    )


OPENER = make_opener()


def http_get_bytes(url, headers=None, timeout=16):
    hdrs = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36',
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs, method='GET')
    try:
        with OPENER.open(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:
        return None


def http_get_json(url, headers=None, timeout=16):
    raw = http_get_bytes(url, headers=headers, timeout=timeout)
    if not raw:
        return None
    try:
        return json.loads(raw.decode('utf-8'))
    except Exception:
        return None


def http_post_json(url, payload, headers=None, timeout=20):
    hdrs = {
        'User-Agent': NINTENDO_UA,
        'Accept': 'application/json',
        'Content-Type': 'application/json',
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=json.dumps(payload).encode('utf-8'), headers=hdrs, method='POST')
    with OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def load_existing_games():
    if not GAMES_JS.exists():
        return [], {}
    text = GAMES_JS.read_text('utf-8').strip()
    m = re.search(r'window\.__LAB_GAMES\s*=\s*(\{[\s\S]*\})\s*;?\s*$', text)
    if not m:
        return [], {}
    try:
        obj = json.loads(m.group(1))
        return list(obj.get('games') or []), dict(obj.get('covers') or {})
    except Exception:
        return [], {}


def save_steam_cover(appid):
    gid = f'g-steam-{appid}'
    out_path = IMG_DIR / f'art{gid}.webp'
    if out_path.exists() and out_path.stat().st_size > 1000:
        return True
    urls = [
        f'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/library_600x900_2x.jpg',
        f'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/library_600x900.jpg',
        f'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/library_capsule.jpg',
        f'https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_600x900_2x.jpg',
        f'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/header.jpg',
    ]
    for u in urls:
        blob = http_get_bytes(u, timeout=14)
        if not blob or len(blob) < 1500:
            continue
        try:
            im = Image.open(io.BytesIO(blob)).convert('RGB')
            w, h = im.size
            if w < 100 or h < 100:
                continue
            if h >= w * 1.1:
                out = ImageOps.fit(im, (550, 780), method=Image.Resampling.LANCZOS)
            else:
                out = compose_vertical_card(im, accent=(34, 62, 79))
            out.save(out_path, 'WEBP', quality=82, method=5)
            return True
        except Exception:
            continue
    return False


def compose_vertical_card(im: Image.Image, accent=(158, 27, 36)) -> Image.Image:
    """Turn a square (Switch icon) or wide banner into a balanced, uncropped 550x780 cartridge label."""
    W, H = 550, 780
    bg = ImageOps.fit(im, (W, H), method=Image.Resampling.LANCZOS)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=22))
    # Subtle dark studio vignette so the crisp uncropped key art pops cleanly in the center
    shade = Image.new('RGBA', (W, H), (14, 12, 12, 138))
    canvas = Image.alpha_composite(bg.convert('RGBA'), shade)

    # Top Nintendo Switch 2 / platform accent bar
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, W, 18), fill=(*accent, 235))
    draw.rectangle((0, 18, W, 21), fill=(242, 224, 186, 130))

    # Fit key art cleanly without cropping important artwork/logos
    pad_x = 24
    max_w, max_h = W - pad_x * 2, H - 150
    art = im.copy()
    art.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
    aw, ah = art.size
    ax = (W - aw) // 2
    ay = 22 + (H - 44 - ah) // 2

    # Soft cast shadow behind the art tile
    shadow = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    sdraw.rounded_rectangle((ax - 4, ay + 8, ax + aw + 4, ay + ah + 14), radius=18, fill=(0, 0, 0, 165))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=14))
    canvas = Image.alpha_composite(canvas, shadow)

    # Rounded key art mask
    mask = Image.new('L', (aw, ah), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, aw - 1, ah - 1), radius=16, fill=255)
    canvas.paste(art.convert('RGBA'), (ax, ay), mask)

    # Fine hairline rim around the art tile
    ImageDraw.Draw(canvas).rounded_rectangle((ax, ay, ax + aw - 1, ay + ah - 1), radius=16, outline=(255, 244, 220, 95), width=2)
    return canvas.convert('RGB')


def save_switch_cover(title_id, image_url):
    gid = f'g-switch-{title_id}'
    out_path = IMG_DIR / f'art{gid}.webp'
    if out_path.exists() and out_path.stat().st_size > 1000:
        return True
    if not image_url:
        return False
    blob = http_get_bytes(image_url, timeout=16)
    if not blob or len(blob) < 1000:
        return False
    try:
        im = Image.open(io.BytesIO(blob)).convert('RGB')
        w, h = im.size
        if w < 64 or h < 64:
            return False
        if h >= w * 1.15:
            out = ImageOps.fit(im, (550, 780), method=Image.Resampling.LANCZOS)
        else:
            out = compose_vertical_card(im, accent=(168, 26, 36))
        out.save(out_path, 'WEBP', quality=83, method=5)
        return True
    except Exception:
        return False


def fetch_steam_store_cn_title(appid, fallback=''):
    data = http_get_json(f'https://store.steampowered.com/api/appdetails?appids={appid}&l=schinese&filters=basic', timeout=10)
    if isinstance(data, dict):
        info = data.get(str(appid), {})
        if info.get('success') and isinstance(info.get('data'), dict):
            nm = (info['data'].get('name') or '').strip()
            if nm:
                return nm
    return fallback


def fetch_steam_achievements(key, sid, appid):
    data = http_get_json(
        f'https://api.steampowered.com/ISteamUserStats/GetPlayerAchievements/v1/?appid={appid}&key={key}&steamid={sid}',
        timeout=10,
    )
    if not isinstance(data, dict):
        return None
    ps = data.get('playerstats') or {}
    if not ps.get('success'):
        return None
    achs = ps.get('achievements')
    if not isinstance(achs, list) or not achs:
        return None
    return (sum(1 for a in achs if int(a.get('achieved', 0)) == 1), len(achs))


def sync_steam(existing_steam_map):
    key = (os.environ.get('STEAM_API_KEY') or '').strip()
    sid = (os.environ.get('STEAM_ID') or DEFAULT_STEAM_ID).strip()
    if not key:
        print('[Steam] STEAM_API_KEY not set — preserving existing Steam records.')
        return list(existing_steam_map.values()), False

    owned_resp = http_get_json(
        f'https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/?key={key}&steamid={sid}&include_appinfo=true&include_played_free_games=true&format=json',
        timeout=20,
    )
    if not isinstance(owned_resp, dict) or 'response' not in owned_resp:
        print('[Steam] Warning: GetOwnedGames failed — preserving existing Steam records.')
        return list(existing_steam_map.values()), False

    raw_played = [
        g for g in (owned_resp.get('response', {}).get('games') or [])
        if g.get('name') and int(g.get('playtime_forever', 0)) > 0
    ]
    raw_played.sort(key=lambda g: (-int(g.get('playtime_forever', 0)), g['name']))

    wl_resp = http_get_json(
        f'https://api.steampowered.com/IWishlistService/GetWishlist/v1/?steamid={sid}',
        timeout=16,
    )
    raw_wl = (wl_resp.get('response', {}).get('items') or []) if isinstance(wl_resp, dict) else []
    raw_wl.sort(key=lambda it: (it.get('priority') or 999999, -int(it.get('date_added', 0))))

    played_ids = {str(g['appid']) for g in raw_played}

    def process_played(g):
        appid = str(g['appid'])
        gid = f'g-steam-{appid}'
        prev = existing_steam_map.get(gid) or {}
        en_name = (g.get('name') or '').strip()
        title = prev.get('title') or fetch_steam_store_cn_title(appid, en_name)
        alias = prev.get('alias') if prev.get('title') else (en_name if en_name and en_name != title else '')
        mins = int(g.get('playtime_forever', 0) or 0)
        lp = int(g.get('rtime_last_played', 0) or 0)
        date_str = datetime.fromtimestamp(lp, tz=timezone.utc).strftime('%Y-%m-%d') if lp > 0 else prev.get('date', '')

        # Refresh achievements whenever playtime changed or never fetched yet
        prev_mins = prev.get('minutes')
        if prev_mins == mins and 'achTotal' in prev:
            ach_u, ach_t = prev.get('achUnlocked'), prev.get('achTotal')
        else:
            ach = fetch_steam_achievements(key, sid, appid)
            if ach is not None:
                ach_u, ach_t = ach
            else:
                ach_u, ach_t = prev.get('achUnlocked'), prev.get('achTotal')

        save_steam_cover(appid)
        return {
            'face': 2, 'id': gid, 'platform': 'steam', 'gameId': appid,
            'title': title, 'alias': alias or '', 'minutes': mins,
            'achUnlocked': ach_u, 'achTotal': ach_t,
            'date': date_str, 'link': f'https://store.steampowered.com/app/{appid}/',
            'logs': [{'state': '已玩', 'progress': '', 'date': date_str, 'review': '', 'stars': 0}],
        }

    def process_wl(it):
        appid = str(it.get('appid', '')).strip()
        if not appid or appid in played_ids:
            return None
        gid = f'g-steam-{appid}'
        prev = existing_steam_map.get(gid) or {}
        title = prev.get('title') or fetch_steam_store_cn_title(appid, '')
        if not title:
            return None
        da = int(it.get('date_added', 0) or 0)
        date_str = datetime.fromtimestamp(da, tz=timezone.utc).strftime('%Y-%m-%d') if da > 0 else prev.get('date', '')
        save_steam_cover(appid)
        return {
            'face': 2, 'id': gid, 'platform': 'steam', 'gameId': appid,
            'title': title, 'alias': prev.get('alias', ''), 'minutes': None,
            'achUnlocked': None, 'achTotal': None,
            'date': date_str, 'link': f'https://store.steampowered.com/app/{appid}/',
            'logs': [{'state': '想玩', 'progress': '', 'date': date_str, 'review': '', 'stars': 0}],
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        played_out = list(ex.map(process_played, raw_played))
        wl_out = [x for x in ex.map(process_wl, raw_wl) if x]

    print(f'[Steam] Synced {len(played_out)} played + {len(wl_out)} wishlist games.')
    return played_out + wl_out, True


def parse_iso_date(ts):
    if not ts or not isinstance(ts, str):
        return ''
    m = re.match(r'^(\d{4}-\d{2}-\d{2})', ts.strip())
    return m.group(1) if m else ''


def sync_nintendo(existing_switch_map):
    session_token = (os.environ.get('NINTENDO_SESSION_TOKEN') or '').strip()
    if not session_token:
        print('[Nintendo] NINTENDO_SESSION_TOKEN not set — preserving existing Switch 2 records.')
        return list(existing_switch_map.values()), False

    try:
        tok_resp = http_post_json(
            'https://accounts.nintendo.com/connect/1.0.0/api/token',
            {
                'client_id': NINTENDO_CLIENT_ID,
                'session_token': session_token,
                'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer-session-token',
            },
        )
        access_token = tok_resp.get('access_token', '')
        if not access_token:
            raise RuntimeError('Missing access_token in Nintendo token response')
    except Exception as e:
        print(f'[Nintendo] Warning: token exchange failed ({e}) — preserving existing Switch 2 records.')
        return list(existing_switch_map.values()), False

    hdrs = {
        'User-Agent': NINTENDO_UA,
        'Accept': 'application/json',
        'Accept-Language': 'zh-CN,zh;q=0.9,ja;q=0.8,en;q=0.7',
        'Authorization': f'Bearer {access_token}',
    }
    payload = None
    for ep in (
        'https://app-api.znej.nintendo.com/api/v2.0/users/me/play_histories',
        'https://mypage-api.entry.nintendo.co.jp/api/v1/users/me/play_histories',
    ):
        payload = http_get_json(ep, headers=hdrs, timeout=20)
        if isinstance(payload, dict) and (
            'playHistories' in payload or 'play_histories' in payload or 'recentPlayHistories' in payload
        ):
            print(f'[Nintendo] Fetched play histories from {ep}')
            break
    if not isinstance(payload, dict):
        print('[Nintendo] Warning: play_histories unavailable — preserving existing Switch 2 records.')
        return list(existing_switch_map.values()), False

    raw_rows = []
    for k in ('playHistories', 'play_histories', 'recentPlayHistories', 'recent_play_histories'):
        arr = payload.get(k)
        if isinstance(arr, list):
            raw_rows.extend(arr)

    merged = {}
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        tid = str(row.get('titleId') or row.get('title_id') or row.get('applicationId') or row.get('application_id') or '').strip()
        name = str(row.get('titleName') or row.get('title_name') or row.get('name') or '').strip()
        if not tid or not name:
            continue
        mins = int(row.get('totalPlayedMinutes') or row.get('total_played_minutes') or 0)
        last_at = parse_iso_date(row.get('lastPlayedAt') or row.get('last_played_at') or '')
        first_at = parse_iso_date(row.get('firstPlayedAt') or row.get('first_played_at') or '')
        img_url = str(row.get('imageUrl') or row.get('image_url') or row.get('iconUrl') or row.get('icon_url') or '').strip()
        dev = str(row.get('deviceType') or row.get('device_type') or row.get('platform') or '').strip()

        cur = merged.get(tid)
        if cur:
            cur['minutes'] = max(cur['minutes'], mins)
            if last_at and last_at > cur['date']:
                cur['date'] = last_at
            if not cur['imageUrl'] and img_url:
                cur['imageUrl'] = img_url
        else:
            merged[tid] = {
                'titleId': tid, 'title': name, 'minutes': mins,
                'date': last_at or first_at, 'imageUrl': img_url, 'device': dev,
            }

    # Keep any previously recorded Switch games that aged out of Nintendo's recent window, updating matched ones
    out_map = dict(existing_switch_map)

    def build_switch_entry(item):
        tid = item['titleId']
        gid = f'g-switch-{tid}'
        prev = existing_switch_map.get(gid) or {}
        save_switch_cover(tid, item['imageUrl'])
        mins = max(int(item['minutes'] or 0), int(prev.get('minutes') or 0))
        date_str = item['date'] or prev.get('date', '')
        return {
            'face': 2, 'id': gid, 'platform': 'switch',
            'device': 'Nintendo Switch 2',
            'gameId': tid, 'title': item['title'],
            'alias': 'Nintendo Switch 2 NS2 Switch',
            'minutes': mins,
            'achUnlocked': None, 'achTotal': None,
            'date': date_str, 'link': '',
            'logs': [{'state': '已玩', 'progress': '', 'date': date_str, 'review': '', 'stars': 0}],
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for entry in ex.map(build_switch_entry, merged.values()):
            out_map[entry['id']] = entry

    out_list = list(out_map.values())
    print(f'[Nintendo] Synced {len(merged)} live titles -> {len(out_list)} total Switch 2 games.')
    return out_list, True


def build_covers_map(games):
    covers = {}
    for g in games:
        art_key = 'art' + g['id']
        p = IMG_DIR / f'{art_key}.webp'
        if p.exists() and p.stat().st_size > 500:
            covers[art_key] = f'./assets/img/{art_key}.webp'
    return covers


def main():
    prev_games, prev_covers = load_existing_games()
    existing_steam = {g['id']: g for g in prev_games if g.get('platform') == 'steam'}
    existing_switch = {g['id']: g for g in prev_games if g.get('platform') == 'switch'}

    steam_games, steam_ok = sync_steam(existing_steam)
    switch_games, switch_ok = sync_nintendo(existing_switch)

    played = []
    wishlist = []
    for g in steam_games + switch_games:
        st = (g.get('logs') or [{}])[0].get('state', '已玩')
        if st == '想玩' or g.get('minutes') is None:
            wishlist.append(g)
        else:
            played.append(g)

    played.sort(key=lambda g: (-(int(g.get('minutes') or 0)), -(1 if g.get('platform') == 'switch' else 0), g.get('title', '')))
    all_games = played + wishlist
    covers = build_covers_map(all_games)

    # Avoid noisy commits when nothing actually changed
    if prev_games == all_games and prev_covers == covers and GAMES_JS.exists():
        print('[Sync] No changes in game libraries or covers — skipping write.')
        return

    payload = {
        'updatedAt': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'counts': {
            'steam': sum(1 for g in all_games if g.get('platform') == 'steam'),
            'switch': sum(1 for g in all_games if g.get('platform') == 'switch'),
            'total': len(all_games),
        },
        'games': all_games,
        'covers': covers,
    }
    GAMES_JS.parent.mkdir(parents=True, exist_ok=True)
    GAMES_JS.write_text(
        'window.__LAB_GAMES=' + json.dumps(payload, ensure_ascii=False, separators=(',', ':')) + ';\n',
        encoding='utf-8',
    )
    print(f'[Sync] Wrote {GAMES_JS} ({GAMES_JS.stat().st_size / 1024:.1f} KB) — Steam: {payload["counts"]["steam"]}, Switch 2: {payload["counts"]["switch"]}')


if __name__ == '__main__':
    main()
