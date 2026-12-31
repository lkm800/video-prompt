#!/usr/bin/env python3
"""仓库自动同步（2026-12-30 用户定：全部板块实时打通仓库、不用确认）。

在 GitHub Actions 里定时运行（.github/workflows/repo-autosync.yml，
每5分钟+手动触发），用仓库自带 GITHUB_TOKEN 提交，不经 Muse、
不弹批准卡。逻辑与本地合并推送 push_all.py 的数据同步部分逐字
一致：云端 custom-prompts/删除标记/抖音示范/图片示范/语录合并进
仓库数据文件，删除墓碑清掉不复活，原图/原视频/帧率图从云端分片
还原到 media/。只同步数据，不动页面文件（index.html 等仍走统一
推送）。访问记录/留言含个人记录，绝不写进公开仓库。
用法: python3 scripts/repo-autosync.py [--cleanup]
  --cleanup: 推送成功后按 .autosync-cleanup.json 清云端媒体分片。
"""
import base64, hashlib, json, os, re, subprocess, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor

PAGES = '.'
YULU_QUOTES_URL = 'https://mantledb.sh/v2/yulu-8c0f6d7c228f/quotes'
CUSTOM_PROMPTS_URL = 'https://mantledb.sh/v2/vp-cp01-9c227b9d/custom-prompts'
SYNC_DELETED_URL = 'https://mantledb.sh/v2/vp-visits-211686c5f9b3/sync-deleted'
VP_DELETED_URL = 'https://mantledb.sh/v2/vp-deleted-768261837e22/ids'
DOUYIN_EXAMPLES_URL = 'https://mantledb.sh/v2/vp-visits-211686c5f9b3/douyin-examples'
MEDIA_BASE = 'https://mantledb.sh/v2/vp-visits-211686c5f9b3/'
MEDIA_ROUTES = ['vp-n01-175f0ebe', 'vp-n02-e95a3934', 'vp-n03-0a68e907', 'vp-n04-5b9c569c', 'vp-n05-662b749a', 'vp-n06-2a7c6c17', 'vp-n07-7f217ace', 'vp-n08-f42512ea', 'vp-n09-395c2f41', 'vp-n10-c89f3f60', 'vp-n11-960a5ae0', 'vp-n12-d4b0fffc', 'vp-n13-3c8a30c0', 'vp-n14-6152c75a', 'vp-n15-54d2ca6f', 'vp-n16-a642dfcd', 'vp-n17-a60e2131', 'vp-n18-81f21efa', 'vp-n19-fa352167', 'vp-n20-83224b57', 'vp-n21-40f845cf', 'vp-n22-fa19bf37', 'vp-n23-232bba36', 'vp-n24-eb68bc0d', 'vp-n25-17c3b5c6', 'vp-n26-737b63e8', 'vp-n27-601252d1', 'vp-n28-54430a2e', 'vp-n29-97cbf281', 'vp-n30-08331f26', 'vp-n31-418a58a0', 'vp-n32-690f258a'] + ['vp-m01-fac3d6ee','vp-m02-14046735','vp-m03-b025969d','vp-m04-f4755817',
 'vp-m05-e933e469','vp-m06-769d1e89','vp-m07-75e165e7','vp-m08-3d957bda',
 'vp-m09-38f4a28e','vp-m10-c56b4f4c','vp-m11-ff46a5d3','vp-m12-2ebc29ec',
 'vp-m13-2796ac61','vp-m14-c96e80d9','vp-m15-d3c8822b','vp-m16-5c5e94b2']
MEDIA_CLEANUP = []

def media_chunk_bases(desc, i):
    routes = [r for r in (desc.get('routes') or []) if re.fullmatch(r'[A-Za-z0-9_-]{3,64}', str(r))]
    if not routes:
        return [MEDIA_BASE]
    seed = abs(int(desc.get('seed') or 0)); start = (seed + i) % len(routes)
    return [f'https://mantledb.sh/v2/{routes[(start+k) % len(routes)]}/' for k in range(len(routes))] + [MEDIA_BASE]

def media_meta_bases(desc):
    routes = [r for r in (desc.get('routes') or []) if re.fullmatch(r'[A-Za-z0-9_-]{3,64}', str(r))]
    if not routes:
        return [MEDIA_BASE]
    seed = abs(int(desc.get('seed') or 0))
    return [f'https://mantledb.sh/v2/{routes[(seed+k) % len(routes)]}/' for k in range(min(3, len(routes)))]

def cleanup_media_chunks():
    """原文件已进仓库并推送成功后,删云端分片/meta 腾空间(线路免费空间小)。失败只明说不影响仓库原文件。"""
    done = 0
    for desc in MEDIA_CLEANUP:
        keys = [f"{desc['key']}-{i}" for i in range(int(desc.get('chunks') or 0))] + [f"{desc['key']}-meta"]
        bases = []
        for i in range(int(desc.get('chunks') or 0)):
            for b in media_chunk_bases(desc, i):
                if b not in bases: bases.append(b)
        for b in media_meta_bases(desc):
            if b not in bases: bases.append(b)
        for base in bases:
            for key in keys:
                try:
                    req = urllib.request.Request(base + key, method='DELETE', headers={'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req, timeout=15) as r:
                        if r.status == 200: done += 1
                except Exception:
                    pass
    if MEDIA_CLEANUP:
        print(f'云端分片清理: 删除 {done} 个分片/meta 条目,腾出线路空间')
    MEDIA_CLEANUP.clear()
MEDIA_ROLES = ('cover', 'ref', 'video', 'sheet')

def media_clean_id(i):
    return re.sub(r'[^A-Za-z0-9_-]', '', str(i or ''))[:48] or 'item'

def media_ext(desc):
    m = re.search(r'\.([A-Za-z0-9]{1,5})$', str(desc.get('name') or ''))
    if m: return m.group(1).lower()
    return {'image/jpeg':'jpg','image/png':'png','image/webp':'webp','image/gif':'gif',
            'video/mp4':'mp4','video/quicktime':'mov','video/webm':'webm'}.get(str(desc.get('type') or ''), 'bin')

def merge_media(dst, src):
    """条目 media 合并:同 role 优先有 url 的,其次 size 大的。返回是否变化。"""
    sm = src.get('media') if isinstance(src, dict) else None
    if not isinstance(sm, dict): return False
    if not isinstance(dst.get('media'), dict): dst['media'] = {}
    changed = False
    for role in MEDIA_ROLES:
        d = sm.get(role)
        if not isinstance(d, dict) or not d.get('key'): continue
        cur = dst['media'].get(role)
        if not isinstance(cur, dict):
            dst['media'][role] = d; changed = True; continue
        if bool(d.get('url')) != bool(cur.get('url')):
            best = d if d.get('url') else cur
        else:
            best = d if (d.get('size') or 0) > (cur.get('size') or 0) else cur
        if best is not cur:
            dst['media'][role] = best; changed = True
    return changed

def fetch_json_url(url):
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        return json.loads(urllib.request.urlopen(req, timeout=30).read().decode('utf-8'))
    except Exception:
        out = subprocess.run(['curl', '-sS', '-m', '30', url], capture_output=True, text=True, timeout=40)
        return json.loads(out.stdout)

def make_media_thumb(rel, role):
    """封面缩放缩略图(2026-12-30用户定:封面搞缩放的、缩略图自动显示在上面、点进去看原图):
    原图/原视频还原进仓库 media/ 时,同目录生成 <原名>-thumb.jpg 宽480缩放小图
    (视频抽0.5秒帧),卡片多线路竞速先加载小图快出图,详情看原图原视频。
    生成失败只明说不挡原文件推送。返回缩略图相对路径或 None。"""
    if role not in ('cover', 'ref', 'video'):
        return None
    if not str(rel).startswith('media/') or '..' in str(rel) or str(rel).endswith('-thumb.jpg'):
        return None
    src = os.path.join(PAGES, rel)
    if not os.path.exists(src):
        return None
    thumb_rel = re.sub(r'\.[A-Za-z0-9]{1,5}$', '-thumb.jpg', rel)
    thumb_dest = os.path.join(PAGES, thumb_rel)
    if os.path.exists(thumb_dest) and os.path.getsize(thumb_dest) > 0 and os.path.getmtime(thumb_dest) >= os.path.getmtime(src):
        return thumb_rel
    try:
        cmd = ['ffmpeg', '-y', '-v', 'error']
        if role == 'video':
            cmd += ['-ss', '0.5']
        cmd += ['-i', src, '-frames:v', '1', '-vf', "scale='min(480,iw)':-2", '-q:v', '4', thumb_dest]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if r.returncode == 0 and os.path.exists(thumb_dest) and os.path.getsize(thumb_dest) > 0:
            print(f"封面缩放缩略图已生成: {thumb_rel} ({os.path.getsize(thumb_dest)} 字节)")
            return thumb_rel
        print(f"封面缩略图生成失败(不挡原文件): {rel} {r.stderr[-200:]}")
    except Exception as e:
        print(f"封面缩略图生成失败(不挡原文件): {rel} {e}")
    return None

def restore_media(items):
    """原图/原视频还原(2026-12-28原画质同步):条目 media 描述符无 url 时从云端分片
    还原原始文件到仓库 media/<id清洗>-<role>.<扩展名>,核 size/hash 后填 url=media/...;
    拉取/校验失败保留描述符不清空并明说。返回要推送的 media 相对路径列表。"""
    paths = []
    for it in items:
        if not isinstance(it, dict) or it.get('deleted'): continue
        media = it.get('media')
        if not isinstance(media, dict): continue
        for role in MEDIA_ROLES:
            desc = media.get(role)
            if not isinstance(desc, dict) or not desc.get('key'): continue
            rel = desc.get('url') or f"media/{media_clean_id(it.get('id'))}-{role}.{media_ext(desc)}"
            if not str(rel).startswith('media/') or '..' in str(rel):
                print(f"媒体描述符 url 不合规,保留不还原: {it.get('id')} {role} {rel}"); continue
            dest = os.path.join(PAGES, rel)
            size = int(desc.get('size') or 0); want_hash = str(desc.get('hash') or '')
            def local_ok():
                if not os.path.exists(dest) or (size and os.path.getsize(dest) != size): return False
                if want_hash:
                    h = hashlib.sha256(open(dest, 'rb').read()).hexdigest()
                    return h == want_hash
                return True
            if local_ok():
                if not desc.get('url'): desc['url'] = rel
                if rel not in paths: paths.append(rel)
                _th = make_media_thumb(rel, role)
                if _th and _th not in paths: paths.append(_th)
                if desc not in MEDIA_CLEANUP: MEDIA_CLEANUP.append(desc)
                continue
            try:
                chunks = int(desc.get('chunks') or 0)
                assert chunks > 0 and size > 0, '描述符缺 chunks/size'
                def get_chunk(i):
                    cs = int(desc.get('chunkSize') or 30000)
                    want = -(-min(cs, size - i * cs) // 3) * 4
                    last = None
                    for base in media_chunk_bases(desc, i):
                        try:
                            d = fetch_json_url(f"{base}{desc['key']}-{i}")
                            assert isinstance(d, dict) and isinstance(d.get('d'), str) and len(d['d']) == want, f'分片{i}格式不对'
                            return base64.b64decode(d['d'])
                        except Exception as e:
                            last = e
                    raise last or RuntimeError(f'分片{i}多线路都没拉到')
                with ThreadPoolExecutor(max_workers=8) as ex:
                    parts = list(ex.map(get_chunk, range(chunks)))
                data = b''.join(parts)
                assert len(data) == size, f'还原大小 {len(data)} != 描述符 {size}'
                if want_hash:
                    assert hashlib.sha256(data).hexdigest() == want_hash, '还原 hash 对不上'
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, 'wb') as f: f.write(data)
                desc['url'] = rel
                if rel not in paths: paths.append(rel)
                _th = make_media_thumb(rel, role)
                if _th and _th not in paths: paths.append(_th)
                if desc not in MEDIA_CLEANUP: MEDIA_CLEANUP.append(desc)
                print(f"原文件已还原到仓库: {rel} ({size} 字节, {role})")
            except Exception as e:
                print(f"原文件还原失败,保留描述符不清空(下次推送重试): {it.get('id')} {role} {desc.get('key')}: {e}")
    return paths


def _fp(text, board):
    """内容指纹,与公版/空间 JS 算法逐字一致:djb2+sdbm,fp<h1 base36>-<h2 base36>-<UTF16长度>。"""
    import re as _re
    s = (board or '') + '\n' + _re.sub(r'\s+', ' ', str(text or '').strip())
    b = s.encode('utf-16-le')
    units = [b[i] | (b[i + 1] << 8) for i in range(0, len(b), 2)]
    h1, h2 = 5381, 0
    for c in units:
        h1 = ((h1 << 5) + h1 + c) & 0xFFFFFFFF
        h2 = (c + (h2 << 6) + (h2 << 16) - h2) & 0xFFFFFFFF
    def b36(n):
        d = '0123456789abcdefghijklmnopqrstuvwxyz'; o = ''
        if n == 0: return '0'
        while n: o = d[n % 36] + o; n //= 36
        return o
    return f'fp{b36(h1)}-{b36(h2)}-{len(units)}'

def _norm_marker(m, upd=0):
    if isinstance(m, str):
        return {'id': m, 'fp': '', 'fp0': '', 'board': '', 'kind': '', 't': int(upd or 0)}
    if not isinstance(m, dict):
        return None
    try: t = int(float(m.get('t') or m.get('time') or m.get('deletedAt') or upd or 0))
    except Exception: t = int(upd or 0)
    return {'id': str(m.get('id') or ''), 'fp': m.get('fp') or '', 'fp0': m.get('fp0') or '',
            'board': m.get('board') or '', 'kind': m.get('kind') or '', 't': t}

def fetch_deleted_markers(existing=None):
    """删除标记三来源合并:云端 sync-deleted + vp-deleted ids + 本地 deleted-ids.json
    + custom-prompts.json 里已有墓碑。任一来源失败保留其余,不因拉取失败复活已删条目。
    返回 (markers, ok_sources)。"""
    import datetime
    markers = {}
    def add(m):
        if not m or not (m.get('id') or m.get('fp') or m.get('fp0')): return
        key = m.get('id') or m.get('fp') or m.get('fp0')
        cur = markers.get(key)
        merged = dict(cur or {})
        for k, v in m.items():
            if v in ('', None, 0): continue
            if k == 't' and cur and cur.get('t') and not m.get('fp'):
                continue  # ids 通道只有整表 updatedAt,不能覆盖逐条真实删除时间
            merged[k] = v
        markers[key] = merged
    def add_doc(doc):
        if isinstance(doc, list):
            for m in doc: add(_norm_marker(m))
            return
        if not isinstance(doc, dict): return
        upd = doc.get('updatedAt') or 0
        if isinstance(upd, str):
            try: upd = int(datetime.datetime.fromisoformat(upd.replace('Z', '+00:00')).timestamp() * 1000)
            except Exception: upd = 0
        for m in (doc.get('items') or doc.get('deleted') or doc.get('markers') or doc.get('ids') or []):
            add(_norm_marker(m, upd))
    ok = 0
    for url in (SYNC_DELETED_URL, VP_DELETED_URL):
        try:
            add_doc(fetch_json_url(url)); ok += 1
        except Exception as e:
            print(f'删除标记拉取失败({url}),保留其余来源: {e}')
    try:
        add_doc(json.load(open(f'{PAGES}/deleted-ids.json', encoding='utf-8')))
    except Exception:
        pass
    for x in (existing or []):
        if isinstance(x, dict) and x.get('deleted'):
            add(_norm_marker(x))
    return list(markers.values()), ok

def is_deleted_entry(entry, markers):
    """稳定 id 命中即删(不看 time,防旧条目刷新 time 复活);
    指纹命中且条目 time 不晚于标记 t 才删(删除后同文新条目不误删)。"""
    if not isinstance(entry, dict) or entry.get('deleted'):
        return False
    eid = str(entry.get('id') or '')
    try: etime = float(entry.get('time') or entry.get('createdAt') or 0)
    except Exception: etime = 0
    text = entry.get('text') or ''
    fps = set()
    if text:
        for board in ('', entry.get('kind') or '', 'image', 'video'):
            fps.add(_fp(text, board))
    for m in markers:
        if eid and m.get('id') and eid == str(m['id']):
            return True
        mfps = {m.get('fp'), m.get('fp0')} - {'', None}
        if fps & mfps and not (etime and (m.get('t') or 0) and etime > m['t']):
            return True
    return False

def write_deleted_ids(markers):
    path = f'{PAGES}/deleted-ids.json'
    markers = [{'id': str(m.get('id') or ''), 'fp': m.get('fp') or '', 'fp0': m.get('fp0') or '',
                'board': m.get('board') or '', 'kind': m.get('kind') or '', 't': int(m.get('t') or 0)}
               for m in markers]
    items = sorted(markers, key=lambda m: (m.get('t') or 0, str(m.get('id') or '')))
    doc = {'items': items, 'updatedAt': max([m.get('t') or 0 for m in items], default=0)}
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False)
    return path


def cap_tombs(tombs, limit=200):
    """墓碑同包最多 200:留 t 最新的 200 条,保持原顺序。"""
    if len(tombs) <= limit:
        return tombs
    keep = sorted(tombs, key=lambda x: x.get('t') or 0, reverse=True)[:limit]
    keep_ids = {id(x) for x in keep}
    return [x for x in tombs if id(x) in keep_ids]

def apply_deleted(existing, cloud_items, markers, keep_cloud=True):
    """从 existing+cloud 中移除被删条目,返回 (保留条目, 墓碑条目)。
    墓碑只为实际移除/已有墓碑的条目留 {id,deleted:true,fp,fp0,board,t},公版合并时识别。"""
    kept, tombs, seen_tomb = [], [], set()
    def tomb_for(entry):
        eid = str(entry.get('id') or '')
        m = next((x for x in markers if eid and str(x.get('id') or '') == eid), None)
        text = entry.get('text') or ''
        board = (m or {}).get('board') or entry.get('kind') or ''
        return {'id': eid, 'deleted': True,
                'fp': (m or {}).get('fp') or (_fp(text, board) if text else ''),
                'fp0': (m or {}).get('fp0') or (_fp(text, '') if text else ''),
                'board': board, 'kind': (m or {}).get('kind') or board,
                't': (m or {}).get('t') or 0}
    tagged = [(e, False) for e in existing] + [(e, True) for e in cloud_items]
    for entry, from_cloud in tagged:
        if not isinstance(entry, dict):
            continue
        if entry.get('deleted'):
            eid = str(entry.get('id') or '')
            if eid and eid not in seen_tomb:
                seen_tomb.add(eid); tombs.append(tomb_for(entry))
            continue
        if is_deleted_entry(entry, markers):
            eid = str(entry.get('id') or '')
            print(f'同步删除仓库条目: {eid} {entry.get("title") or ""}')
            if eid and eid not in seen_tomb:
                seen_tomb.add(eid); tombs.append(tomb_for(entry))
            continue
        if from_cloud and not keep_cloud:
            continue
        kept.append(entry)
    return kept, tombs

CP_ROUTES = ['vp-cp01-9c227b9d', 'vp-cp02-1fe930b5', 'vp-cp03-48db676f', 'vp-cp04-0d32a842', 'vp-cp05-96e3c761', 'vp-cp06-9f69cce6', 'vp-cp07-c4d53a03', 'vp-cp08-7741fa29', 'vp-cp09-2bc73ebd', 'vp-cp10-013416cd', 'vp-cp11-397034d7', 'vp-cp12-260ea274', 'vp-cp13-291b84cb', 'vp-cp14-dc5ad868', 'vp-cp15-8c5a6a14', 'vp-cp16-1f4abdf3']
CUSTOM_PROMPTS_OLD_URL = 'https://mantledb.sh/v2/vp-visits-211686c5f9b3/custom-prompts'  # 旧包只读合并,永不写

def _fetch_cp_pkg(main_url, base_route):
    """读一个公开提示词包:主包 items + 按 shards 生成的分片(custom-prompts-2..N)。
    分片 bin i 走 routes[i],缺失默认 i%16(旧包无 routes 走旧命名空间);
    兼容 shards 数组(旧格式分片键名)/旧 {items}。主包 404 返回 []。"""
    try:
        data = fetch_json_url(main_url)
    except Exception as e:
        if '404' in str(e):
            return []
        raise
    if isinstance(data, dict) and 'items' not in data and 'not found' in str(data.get('error') or '').lower():
        return []  # 主包还没写出来(curl 回退拿到 404 的 error JSON)
    items = data.get('items') if isinstance(data, dict) else data
    assert isinstance(items, list), '云端公开提示词格式不对'
    items = list(items)
    routes = data.get('routes') if isinstance(data, dict) else None
    shards = data.get('shards') if isinstance(data, dict) else None
    def route_ok(r):
        return bool(re.fullmatch(r'[A-Za-z0-9_-]{3,64}', str(r or '')))
    urls = []
    if isinstance(shards, list):
        for idx, k in enumerate(shards):
            i = idx + 1
            key = str(k)
            if key.startswith('http'):
                urls.append(key); continue
            if not re.fullmatch(r'[A-Za-z0-9_-]+', key):
                key = f'custom-prompts-{i + 1}'
            route = routes[i] if routes and i < len(routes) and route_ok(routes[i]) else base_route
            urls.append(f'https://mantledb.sh/v2/{route}/{key}')
    else:
        try:
            n = int(shards or 1)
        except Exception:
            n = 1
        for i in range(1, n):
            if routes and i < len(routes) and route_ok(routes[i]):
                route = routes[i]
            elif base_route == CP_ROUTES[0]:
                route = CP_ROUTES[i % 16]
            else:
                route = base_route
            urls.append(f'https://mantledb.sh/v2/{route}/custom-prompts-{i + 1}')
    for u in urls:
        try:
            d2 = fetch_json_url(u)
            items += (d2.get('items') or []) if isinstance(d2, dict) else (d2 or [])
        except Exception as e:
            print(f'公开提示词云端分片拉取失败，跳过: {u} {e}')
    return items

def fetch_custom_prompts_cloud():
    """公开提示词新协议读:新包 16 线路(vp-cp01 主包) + 旧包只读合并,永不写旧包。
    旧在前新在后,同 id 合并时新包字段覆盖旧包;两边主包都拉失败才抛。"""
    old_items = new_items = None
    errs = []
    try:
        old_items = _fetch_cp_pkg(CUSTOM_PROMPTS_OLD_URL, 'vp-visits-211686c5f9b3')
    except Exception as e:
        errs.append(e); print(f'公开提示词旧包只读拉取失败，保留新包: {e}')
    try:
        new_items = _fetch_cp_pkg(CUSTOM_PROMPTS_URL, CP_ROUTES[0])
    except Exception as e:
        errs.append(e); print(f'公开提示词新包拉取失败，保留旧包: {e}')
    if old_items is None and new_items is None:
        raise errs[-1]
    print(f'公开提示词云端: 新包 {len(new_items or [])} 条, 旧包只读 {len(old_items or [])} 条')
    return (old_items or []) + (new_items or [])

def sync_custom_prompts():
    """公开提示词三方同步(2026-12-28):空间/公版/APP把公开提示词写云端存档,
    合并推送时把云端条目合并进仓库 custom-prompts.json(按id及>=98%文本相似去重,
    删除墓碑保留),拉取失败保留仓库现有文件不清空。"""
    import difflib
    path = f'{PAGES}/custom-prompts.json'
    try:
        existing = json.load(open(path, encoding='utf-8'))
        if not isinstance(existing, list): existing = []
    except Exception:
        existing = []
    # 删除同步(2026-12-28用户定不用确认):先拉云端删除标记,仓库/云端旧条目命中即移除并留墓碑
    markers, marker_ok = fetch_deleted_markers(existing)
    print(f'删除标记: 共 {len(markers)} 条(云端来源成功 {marker_ok}/2),id={[m.get("id") for m in markers]}')
    try:
        items = fetch_custom_prompts_cloud()
    except Exception as e:
        print(f'公开提示词云端拉取失败，保留仓库现有 {len(existing)} 条: {e}')
        kept, tombs = apply_deleted(existing, [], markers)
        tombs = cap_tombs(tombs)
        media_paths = restore_media(kept)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(kept + tombs, f, ensure_ascii=False)
        write_deleted_ids(markers)
        return media_paths
    kept_existing, _tombs0 = apply_deleted(existing, [], markers)
    merged = list(kept_existing); added = 0; updated = 0
    def _time(x):
        try: return float(x.get('time') or 0)
        except Exception: return 0
    for p in items:
        if not isinstance(p, dict) or not (p.get('text') or p.get('deleted')): continue
        if p.get('deleted') or is_deleted_entry(p, markers): continue
        dup = None; same_id = False
        for x in merged:
            if p.get('id') and x.get('id') == p.get('id'): dup = x; same_id = True; break
            if p.get('text') and x.get('text') and difflib.SequenceMatcher(None, x['text'], p['text']).ratio() >= 0.98:
                dup = x; break
        if dup is None:
            merged.append(p); added += 1
        elif same_id and not p.get('deleted'):
            # 同 id 条目更新云端新字段(含 media/cover),修掉 dup 不更新的缺口;
            # media 合并优先有 url 的,不被无 url 的旧描述符覆盖
            changed = merge_media(dup, p)
            if _time(p) >= _time(dup):
                for k in ('title', 'text', 'textEn', 'kind', 'cover', 'refCover', 'aspect', 'date', 'author', 'ref'):
                    if p.get(k) not in (None, '') and dup.get(k) != p.get(k):
                        dup[k] = p[k]; changed = True
                if _time(p) > _time(dup): dup['time'] = p.get('time'); changed = True
            if changed: updated += 1
        elif not p.get('deleted'):
            if merge_media(dup, p): updated += 1
            for k in ('cover', 'refCover'):
                if not dup.get(k) and p.get(k): dup[k] = p[k]
    # 合并后再应用一次标记(云端合并进来的旧条目/同文条目也不能复活),墓碑随文件一起推送
    merged, tombs = apply_deleted(merged, items, markers, keep_cloud=False)
    _seen = {t['id'] for t in tombs}
    tombs = cap_tombs(tombs + [t for t in _tombs0 if t['id'] not in _seen])
    media_paths = restore_media(merged)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(merged + tombs, f, ensure_ascii=False)
    write_deleted_ids(markers)
    print(f'公开提示词同步仓库: 云端 {len(items)} 条, 新增合并 {added} 条, 更新已有 {updated} 条, 仓库保留 {len(merged)} 条, 墓碑 {len(tombs)} 条, deleted-ids.json {len(markers)} 条标记, 原文件 {len(media_paths)} 个')
    return media_paths

def sync_douyin_examples():
    """示范三方自动同步(2026-12-28用户定不用确认):空间/公版/APP把新示范写云端存档
    douyin-examples键({shards:N,items:[...]},分片键douyin-examples-2..),
    合并推送时把云端示范合并进仓库 reverse-examples.json(samples追加{n,scene,text,id,time,sub}),
    按id及>=98%文本相似去重,重复只保留最新一条(旧条被新条替换删除),拉取失败保留仓库现有文件不清空。"""
    import difflib, re
    path = f'{PAGES}/reverse-examples.json'
    try:
        doc = json.load(open(path, encoding='utf-8'))
        samples = doc.get('samples') or []
    except Exception:
        doc, samples = {}, []
    def fetch(url):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            return json.loads(urllib.request.urlopen(req, timeout=30).read().decode('utf-8'))
        except Exception:
            out = subprocess.run(['curl', '-sS', '-m', '30', url], capture_output=True, text=True, timeout=40)
            return json.loads(out.stdout)
    try:
        data = fetch(DOUYIN_EXAMPLES_URL)
        items = data.get('items') if isinstance(data, dict) else data
        assert isinstance(items, list), '云端示范格式不对'
        shard_names = []
        if isinstance(data, dict) and isinstance(data.get('shards'), list):
            shard_names = [str(k) for k in data['shards']]
        elif isinstance(data, dict):
            shard_names = [f'douyin-examples-{i}' for i in range(2, int(data.get('shards') or 1) + 1)]
        for name in shard_names:
            try:
                d2 = fetch(f'https://mantledb.sh/v2/vp-visits-211686c5f9b3/{name}')
                items += d2.get('items') or []
            except Exception as e:
                print(f'示范云端分片{name}拉取失败，跳过: {e}')
    except Exception as e:
        print(f'示范云端拉取失败，保留仓库现有 {len(samples)} 条: {e}'); return
    def clean(t):
        return re.sub(r'(无水印及多余文字|无多余文字与水印|无水印和多余文字|无多余文字和水印|无多余文字|无水印)[，。；、]?', '', str(t or '')).strip()
    added = replaced = removed = 0
    def sample_time(x):
        try: return int(x.get('time') or 0)
        except Exception: return 0
    # 仓库现有样本内部先清理:>=98%重复组只保留最新一条(time大者,同time取n大者)
    kept = []
    for x in sorted(samples, key=lambda y: (sample_time(y), y.get('n') or 0), reverse=True):
        if any(y.get('text') and x.get('text') and difflib.SequenceMatcher(None, y['text'], x['text']).ratio() >= 0.98 for y in kept):
            removed += 1; continue
        kept.append(x)
    samples = sorted(kept, key=lambda y: y.get('n') or 0)
    items.sort(key=lambda x: x.get('time') or 0)
    for it in items:
        if not isinstance(it, dict) or it.get('deleted'): continue
        text = clean(it.get('text'))
        if len(text) < 30: continue
        it_time = int(it.get('time') or 0)
        dups = [x for x in samples if (it.get('id') and x.get('id') == it.get('id')) or
                (x.get('text') and difflib.SequenceMatcher(None, x['text'], text).ratio() >= 0.98)]
        if dups:
            newest_dup_time = max(sample_time(x) for x in dups)
            if it_time < newest_dup_time or (it_time == newest_dup_time and any(x.get('id') == it.get('id') and clean(x.get('text')) == text for x in dups)):
                continue  # 云端这条比仓库已有重复条旧/为同一条同步副本,保留仓库最新条
            # 最新条替换所有旧重复条:保留最小n占位,其余旧条删除
            keep = min(dups, key=lambda x: x.get('n') or 0)
            for x in dups:
                if x is not keep:
                    samples.remove(x); removed += 1
            keep.update({'scene': it.get('scene') or keep.get('scene') or '自动收录示范',
                         'text': text, 'id': it.get('id') or keep.get('id') or '',
                         'time': it_time, 'sub': it.get('sub') or keep.get('sub') or ''})
            replaced += 1
            continue
        n = max([x.get('n') or 0 for x in samples], default=0) + 1
        samples.append({'n': n, 'scene': '自动收录示范', 'text': text,
                        'id': it.get('id') or '', 'time': it_time, 'sub': it.get('sub') or ''})
        added += 1
    doc['samples'] = samples
    doc['count'] = len(samples)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False)
    print(f'示范同步仓库: 云端 {len(items)} 条, 新增合并 {added} 条, 最新替换旧条 {replaced} 组, 删除旧重复 {removed} 条, 仓库共 {len(samples)} 条')


def sync_image_examples():
    """图片示范合并进仓库 image-examples.json,重复只保留最新。"""
    import difflib
    path=f'{PAGES}/image-examples.json'
    try:
        doc=json.load(open(path,encoding='utf-8')); samples=doc.get('samples') or doc.get('items') or []
    except Exception:
        doc,samples={},[]
    try:
        data=fetch_json_url('https://mantledb.sh/v2/vp-visits-211686c5f9b3/image-examples')
        items=data.get('items') if isinstance(data,dict) else data
        assert isinstance(items,list)
        shards=[]
        if isinstance(data,dict) and isinstance(data.get('shards'),list): shards=[str(k) for k in data['shards']]
        elif isinstance(data,dict): shards=[f'image-examples-{i}' for i in range(2,int(data.get('shards') or 1)+1)]
        for name in shards:
            try: items+=fetch_json_url(f'https://mantledb.sh/v2/vp-visits-211686c5f9b3/{name}').get('items') or []
            except Exception as e: print(f'图片示范分片{name}失败跳过: {e}')
    except Exception as e:
        print(f'图片示范云端拉取失败保留现有{len(samples)}条: {e}'); return
    # base demo in page counts separately; repo file holds cloud-collected
    for it in sorted(items,key=lambda z:z.get('time') or 0):
        if not isinstance(it,dict) or it.get('deleted') or len(str(it.get('text') or ''))<30: continue
        dups=[s for s in samples if (it.get('id') and s.get('id')==it.get('id')) or difflib.SequenceMatcher(None,s.get('text',''),it['text']).ratio()>=0.98]
        if dups:
            if int(it.get('time') or 0) < max(int(s.get('time') or 0) for s in dups): continue
            for s in dups: samples.remove(s)
        samples.append({'id':it.get('id') or '','text':it['text'],'time':int(it.get('time') or 0),'scene':it.get('scene') or '图片反推示范'})
    with open(path,'w',encoding='utf-8') as f: json.dump({'count':len(samples),'samples':samples},f,ensure_ascii=False)
    print(f'图片示范同步仓库: 云端{len(items)}条 仓库{len(samples)}条')


def sync_quotes():
    """语录分享版数据同步仓库 yulu-quotes.json（主库云端为准，删除已在主库生效）。"""
    try:
        req = urllib.request.Request(YULU_QUOTES_URL, headers={'User-Agent': 'Mozilla/5.0'})
        data = json.loads(urllib.request.urlopen(req, timeout=30).read().decode('utf-8'))
        assert data.get('quotes'), '云端语录为空'
        with open(f'{PAGES}/yulu-quotes.json', 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        print(f"语录数据同步仓库: {len(data['quotes'])} 条 updatedAt={data.get('updatedAt')}")
    except Exception as e:
        print(f'语录数据拉取失败，保留仓库现有 yulu-quotes.json: {e}')

def sync_image_data():
    """图片处理数据（滤镜收藏等）云端 image-data 同步仓库 image-data.json。"""
    try:
        data = fetch_json_url('https://mantledb.sh/v2/vp-visits-211686c5f9b3/image-data')
        assert isinstance(data, dict) and isinstance(data.get('filterFavorites'), list)
        with open(f'{PAGES}/image-data.json', 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        print(f"图片处理数据同步仓库: 收藏 {len(data['filterFavorites'])} 个")
    except Exception as e:
        print(f'图片处理数据拉取失败，保留仓库现有 image-data.json: {e}')

def sync_operation_log():
    """操作日志+自动加入接口云端同步仓库 operation-log.json / extra-interfaces.json,不用确认。"""
    for key, fname in [('operation-log','operation-log.json'),('extra-interfaces','extra-interfaces.json')]:
        try:
            data = fetch_json_url(f'https://mantledb.sh/v2/vp-visits-211686c5f9b3/{key}')
            assert isinstance(data, dict)
            with open(f'{PAGES}/{fname}', 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False)
            print(f'{fname} 同步仓库完成')
        except Exception as e:
            print(f'{fname} 拉取失败，保留仓库现有: {e}')

def main():
    if '--cleanup' in sys.argv:
        try:
            descs = json.load(open('.autosync-cleanup.json', encoding='utf-8'))
        except Exception:
            print('无待清理分片清单'); return
        MEDIA_CLEANUP.extend(descs)
        cleanup_media_chunks()
        return
    sync_custom_prompts()
    sync_douyin_examples()
    sync_image_examples()
    sync_quotes()
    sync_image_data()
    sync_operation_log()
    if MEDIA_CLEANUP:
        with open('.autosync-cleanup.json', 'w', encoding='utf-8') as f:
            json.dump(MEDIA_CLEANUP, f, ensure_ascii=False)
        print(f'待清理云端分片描述符 {len(MEDIA_CLEANUP)} 个（推送成功后 --cleanup）')

if __name__ == '__main__':
    main()
