"""vaultlib —— secret 命令的公共部分：登录解锁 bw、命名规则、按「网站 + 账号」精确匹配。

命名规则（2026-12-05 用户定，防同一网站多账号互相覆盖）：条目名「项目/网站域名/账号」，
例如 通用/example.com/alice@example.com。uri、username 必填；notes 写谁建的、日期（北京）、用途。
本文件不含任何地址或凭据：服务器地址、AI 账号都从凭据文件读（见 ENV_FILE）。
"""
import base64, json, os, subprocess, sys, time
from urllib.parse import urlsplit

ENV_FILE = os.environ.get('SECRET_ENV_FILE', '/root/keys/vaultwarden-ai.env')
APPDATA = os.environ.get('SECRET_APPDATA', '/root/.config/bw-ai')
COLLECTION = os.environ.get('SECRET_COLLECTION', 'AI 新建')
DEFAULT_PROJECT = '通用'
SYNC_EVERY = 300  # 秒；普通读取最多 5 分钟同步一次，写入前后强制同步

# 退出码：调用方据此判断
EXIT_USAGE, EXIT_NOTFOUND, EXIT_AMBIGUOUS, EXIT_EXISTS, EXIT_NOPLACE, EXIT_VERIFY, EXIT_BW = 1, 2, 3, 4, 5, 6, 7
EXIT_DRIFT = 8  # manifest check：有条目库里没有或与文件不一致


class VaultError(Exception):
    def __init__(self, msg, code=EXIT_BW):
        super().__init__(msg)
        self.code = code


# ---------- 纯函数：命名与匹配（tests/test_vault.py 离线测这些） ----------

def norm_site(s):
    """网址或域名 → 小写主机名，去掉协议、路径、端口和开头的 www.。"""
    s = (s or '').strip().lower()
    if not s:
        return ''
    host = urlsplit(s if '://' in s else '//' + s).hostname or ''
    return host[4:] if host.startswith('www.') else host


def make_name(project, site, account):
    return '%s/%s/%s' % (project, norm_site(site), account.strip())


def parse_name(name):
    """「项目/网站或服务/账号」→ (项目, 网站, 账号)；不符合规则的老条目返回 None。
    中间段是域名（example.com）或服务名（frps，录服务器密钥用，2026-12-05 加）。"""
    parts = (name or '').split('/', 2)
    if len(parts) == 3 and all(p.strip() for p in parts) and ' ' not in parts[1]:
        return parts[0], parts[1].lower(), parts[2]
    return None


def item_user(i):
    return ((i.get('login') or {}).get('username') or '')


def item_hosts(i):
    hosts = set()
    p = parse_name(i.get('name'))
    if p:
        hosts.add(p[1])
    for u in (i.get('login') or {}).get('uris') or []:
        h = norm_site(u.get('uri') or '')
        if h:
            hosts.add(h)
    return hosts


def first_uri(i):
    for u in (i.get('login') or {}).get('uris') or []:
        if u.get('uri'):
            return u['uri']
    return ''


def user_matches(i, user):
    u = user.strip().lower()
    p = parse_name(i.get('name'))
    return item_user(i).lower() == u or (p is not None and p[2].lower() == u)


def resolve(items, key, user=None):
    """按名字或网站找条目。返回 (条目, 候选列表)：恰好一个时条目非空；多个时只给候选，绝不取第一个。"""
    key = (key or '').strip()
    filt = (lambda L: [i for i in L if user_matches(i, user)]) if user else (lambda L: L)
    exact = filt([i for i in items if i.get('name') == key]) or \
        filt([i for i in items if (i.get('name') or '').lower() == key.lower()])
    if exact:
        return (exact[0], []) if len(exact) == 1 else (None, exact)
    site = norm_site(key) if ('://' in key or '/' not in key) else ''
    if site:
        m = filt([i for i in items if site in item_hosts(i)])
        if m:
            return (m[0], []) if len(m) == 1 else (None, m)
    if not user:
        m = [i for i in items if key.lower() in (i.get('name') or '').lower()]
        if m:
            return (m[0], []) if len(m) == 1 else (None, m)
    return None, []


def find_conflicts(items, project, site, account):
    """新建前查重：同名，或同网站同账号（哪怕在别的项目下），都算已存在。"""
    name = make_name(project, site, account).lower()
    s = norm_site(site)
    return [i for i in items if (i.get('name') or '').lower() == name or
            (s in item_hosts(i) and user_matches(i, account))]


def describe(i):
    """列表与候选用的一行：只给名字、账号、网址主机，不给密码。"""
    p = parse_name(i.get('name'))
    extra = ' | 有附件' if i.get('attachments') else ''
    if p:
        return '%s%s' % (i['name'], extra)
    hosts = ','.join(sorted(item_hosts(i)))
    return '%s | %s | %s%s' % (i.get('name'), item_user(i), hosts, extra)


def beijing_now():
    return time.strftime('%Y-%m-%d %H:%M', time.gmtime(time.time() + 8 * 3600)) + ' 北京'


# ---------- bw 会话 ----------

def _read_env_file(path):
    out = {}
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    k, v = line.split('=', 1)
                    out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError as e:
        raise VaultError('读不了凭据文件 %s（%s）' % (path, type(e).__name__))
    return out


class Bw:
    """包一层 bw CLI。凭据只进子进程环境，不进命令行参数，也不打印。"""

    def __init__(self):
        cred = _read_env_file(ENV_FILE)
        self.env = dict(os.environ, BITWARDENCLI_APPDATA_DIR=APPDATA, BW_NOINTERACTION='true',
                        BW_EMAIL=cred.get('BW_EMAIL', ''), BW_PASSWORD=cred.get('BW_PASSWORD', ''))
        self.server = cred.get('BW_SERVER', '')
        os.makedirs(APPDATA, mode=0o700, exist_ok=True)
        self.sessf = os.path.join(APPDATA, 'session')
        self.stamp = os.path.join(APPDATA, 'last-sync')
        self._unlock()

    def run(self, *args, stdin=None, check=True):
        r = subprocess.run(['bw'] + list(args), input=stdin, capture_output=True, text=True, env=self.env)
        if check and r.returncode != 0:
            # bw 的报错只是说明文字，截短后给出；不回显 stdin（里面可能有密码）
            raise VaultError('bw %s 失败：%s' % (args[0], (r.stderr or r.stdout).strip()[:200]))
        return r.stdout

    def _save_session(self, s):
        fd = os.open(self.sessf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(s.strip())
        self.env['BW_SESSION'] = s.strip()

    def _unlock(self):
        st = json.loads(self.run('status', check=False) or '{}').get('status')
        if st == 'unauthenticated':
            if self.server:
                self.run('config', 'server', self.server)
            self._save_session(self.run('login', self.env['BW_EMAIL'], '--passwordenv', 'BW_PASSWORD', '--raw'))
            return
        try:
            with open(self.sessf) as f:
                self.env['BW_SESSION'] = f.read().strip()
        except OSError:
            self.env['BW_SESSION'] = ''
        locked = subprocess.run(['bw', 'unlock', '--check'], capture_output=True, env=self.env).returncode != 0
        if not self.env['BW_SESSION'] or locked:
            self._save_session(self.run('unlock', '--passwordenv', 'BW_PASSWORD', '--raw'))

    def sync(self, force=False):
        try:
            fresh = time.time() - os.stat(self.stamp).st_mtime < SYNC_EVERY
        except OSError:
            fresh = False
        if force or not fresh:
            self.run('sync')
            open(self.stamp, 'a').close()
            os.utime(self.stamp)

    def jlist(self, what, *extra):
        return json.loads(self.run('list', what, *extra) or '[]')

    def items(self):
        return self.jlist('items')

    def get_item(self, item_id):
        return json.loads(self.run('get', 'item', item_id))

    def create(self, kind, obj):
        """bw create/edit 从 stdin 读 base64 的 JSON，密码不出现在进程参数里。"""
        data = base64.b64encode(json.dumps(obj).encode()).decode()
        return json.loads(self.run('create', kind, stdin=data))

    def edit_item(self, item_id, obj):
        data = base64.b64encode(json.dumps(obj).encode()).decode()
        return json.loads(self.run('edit', 'item', item_id, stdin=data))

    def totp(self, item_id):
        return self.run('get', 'totp', item_id).strip()

    def get_attachment(self, item_id, att_id, out):
        self.run('get', 'attachment', att_id, '--itemid', item_id, '--output', out)

    def add_attachment(self, item_id, path):
        self.run('create', 'attachment', '--file', path, '--itemid', item_id)

    def target_collection(self):
        """「AI 新建」集合 → (组织 id, 集合 id)；没有就返回 None。"""
        for c in self.jlist('collections'):
            if c.get('name') == COLLECTION:
                return c['organizationId'], c['id']
        return None


def attachment_id(item, name_or_id):
    """附件名或 id → id；同名多个时报错，不随便取。"""
    atts = item.get('attachments') or []
    ids = [a['id'] for a in atts if a.get('id') == name_or_id]
    if ids:
        return ids[0]
    ids = [a['id'] for a in atts if a.get('fileName') == name_or_id]
    if len(ids) == 1:
        return ids[0]
    raise VaultError('附件「%s」%s' % (name_or_id, '有 %d 个同名' % len(ids) if ids else '不存在'), EXIT_NOTFOUND)


def open_bw():
    """优先用本机常驻 API（aiw-vault-api，快）；连不上或没解锁时退回 bw CLI，并在标准错误提示一次。
    设 SECRET_NO_API=1 强制走 CLI。"""
    if os.environ.get('SECRET_NO_API') != '1':
        import vault_api
        api, why = vault_api.connect()
        if api:
            return api
        print('secret：本机 API 不可用（%s），退回 bw CLI（较慢）' % why, file=sys.stderr)
    return Bw()


def die(msg, code):
    print('secret：' + msg, file=sys.stderr)
    sys.exit(code)
