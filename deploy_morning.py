"""Windows launcher. Never send dotenv values in command line arguments or Git."""
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
ENV = ROOT / '.env'
BASE_COMMIT = '93c400e791d70cade2d1be46f4f9aace9e6efac2'
PREVIOUS_COMMIT = '402ffe663027230415ced9e1e286634f1cd41ebb'
UP = 'sansan0/TrendRadar'
FIELDS = ['FEISHU_WEBHOOK_URL', 'AI_API_BASE', 'AI_API_KEY', 'AI_MODEL']


class Stop(Exception):
    pass


def call(*cmd, stdin=None, optional=False):
    job = subprocess.run(cmd, cwd=ROOT, input=stdin, capture_output=True, encoding='utf-8', errors='replace')
    if job.returncode:
        if optional:
            return None
        raise Stop(f'{Path(cmd[0]).name} {cmd[1]} 执行失败，退出码 {job.returncode}。请检查登录、网络与仓库权限。')
    return job.stdout.strip()


def credentials():
    env = {}
    if ENV.exists():
        for line in ENV.read_text(encoding='utf-8-sig').splitlines():
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            k, _, v = line.partition('=')
            if k not in FIELDS:
                raise Stop('本地 .env 包含其他字段，不自动覆盖。')
            env[k] = v.strip()
    for k in FIELDS[:3]:
        if not env.get(k):
            env[k] = getpass.getpass('请输入 ' + k + '（隐藏输入，回车确认）: ').strip()
    if not env.get('AI_MODEL'):
        env['AI_MODEL'] = 'openai/gpt-5.6-sol'
    if not all(re.fullmatch(r'''[^\s'"#]+''', env[k]) for k in FIELDS):
        raise Stop('字段为空或含不支持的字符，请检查。')
    u = urlsplit(env['AI_API_BASE'])
    if u.scheme != 'https' or not u.hostname or u.username or u.query or u.fragment or 'xxx.com' in u.hostname or u.path.rstrip('/').endswith('/chat/completions') or env['AI_API_KEY'] == 'sk-xxxx':
        raise Stop('请填写真实 HTTPS 中转站根地址（通常以 /v1 结尾）及有效密钥。')
    if not re.fullmatch(r'https://open\.feishu\.cn/open-apis/bot/v2/hook/[A-Za-z0-9-]{20,100}', env['FEISHU_WEBHOOK_URL']):
        raise Stop('飞书地址格式不正确。')
    ENV.write_text(''.join(f'{k}={env[k]}\n' for k in FIELDS), encoding='utf-8')
    return env


def local(env):
    print('未检测到可用的 GitHub 登录，执行本地正式晨报测试，不会开通定时任务。')
    if shutil.which('uv'):
        cmd = ['uv', 'run', '--no-project', '--python', '3.12', '--with-requirements', 'morning-requirements.txt', 'python']
    else:
        if sys.version_info < (3, 12):
            raise Stop('本地运行需要 Python 3.12+ 或 uv。')
        py = ROOT / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if not py.exists():
            call(sys.executable, '-I', '-m', 'venv', '.venv')
        call(str(py), '-I', '-m', 'pip', 'install', '-r', 'morning-requirements.txt')
        cmd = [str(py)]
    code = subprocess.call(cmd + ['morning.py', 'daily'], cwd=ROOT, env={**os.environ, **env, 'PYTHONUTF8': '1'})
    if code:
        raise Stop('本地晨报测试未通过，请查看上面的脱敏提示。')
    print('本地测试完成。请按《晨报启用.md》配置 GitHub，或运行 gh auth login 后再双击。')


def api(path, optional=False, *extra):
    s = call('gh', 'api', '--hostname', 'github.com', path, *extra, optional=optional)
    return json.loads(s) if s else None


def deploy(user, values):
    repo = user + '/TrendRadar'
    target = 'repos/' + repo
    if call('git', 'status', '--porcelain') or call('git', 'rev-parse', 'HEAD^') != PREVIOUS_COMMIT:
        raise Stop('工作树或提交与交付版本不一致，已停止自动发布。请手动审查改动。')
    if call('git', 'ls-files', '--', '.env') or call('git', 'check-ignore', '.env') != '.env':
        raise Stop('根目录 .env 未被安全忽略，禁止推送。')
    changed = call('git', 'diff', '--name-only', BASE_COMMIT, 'HEAD').splitlines()
    for f in changed:
        if any(v.encode() in (ROOT / f).read_bytes() for v in (values['AI_API_KEY'], values['FEISHU_WEBHOOK_URL'])):
            raise Stop('待推送文件含密钥，停止。')
    info = api(target, True)
    if not info:
        print('正在创建 Fork：' + repo)
        call('gh', 'repo', 'fork', UP, '--clone=false', '--remote=false')
        for _ in range(15):
            time.sleep(2)
            info = api(target, True)
            if info:
                break
    if not info or info.get('parent', {}).get('full_name', '').lower() != UP.lower() or info['owner']['login'].lower() != user.lower() or info['default_branch'] != 'master':
        raise Stop('目标不是本人名下的 TrendRadar 原项目 Fork，或默认分支不是 master。未写入 Secrets。')
    head = call('git', 'rev-parse', 'HEAD')
    ref = target + '/git/ref/heads/master'
    remote = api(ref)['object']['sha']
    if remote not in (BASE_COMMIT, PREVIOUS_COMMIT, head):
        raise Stop('Fork 与本地版本已分叉或上游已更新。为保留已有改动，不强推；请先人工合并。')
    print('即将向 ' + repo + ' 提交晨报配置，设置同名 Secrets 并触发一次正式推送。')
    if input('核对账号后输入 YES 继续：').strip() != 'YES':
        raise Stop('已取消，未写入任何 Secrets。')
    url = 'https://github.com/' + repo + '.git'
    if remote != head:
        git = ['git', '-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential']
        if call(*git, 'remote', 'get-url', '--push', 'origin', optional=True) is None:
            call('git', 'remote', 'add', 'origin', url)
        if call('git', 'remote', 'get-url', '--push', 'origin') != url:
            raise Stop('origin 并非当前用户的 Fork，已停止。')
        call(*git, 'push', '--set-upstream', 'origin', 'HEAD:refs/heads/master')
    if api(ref)['object']['sha'] != head:
        raise Stop('远端提交未确认，不写入 Secrets。')
    for k in FIELDS:
        call('gh', 'secret', 'set', k, '--repo', repo, stdin=values[k])
    link = 'https://github.com/' + repo + '/actions'
    flow = target + '/actions/workflows/crawler.yml'
    for _ in range(5):
        wf = api(flow, True)
        if wf and wf.get('name') == 'AI Morning Brief':
            break
        time.sleep(3)
    else:
        raise Stop('请打开 ' + link + ' 启用 Fork 的 Actions，再手动运行 AI Morning Brief → daily。')
    if wf['state'] != 'active':
        if call('gh', 'workflow', 'enable', 'crawler.yml', '-R', repo, optional=True) is None:
            raise Stop('请在 ' + link + ' 手动启用 Actions，然后运行 AI Morning Brief → daily。')
    runs = flow + '/runs?event=workflow_dispatch&branch=master&per_page=10'
    previous = {r['id'] for r in api(runs)['workflow_runs']}
    call('gh', 'workflow', 'run', 'crawler.yml', '-R', repo, '--ref', 'master', '-f', 'mode=daily')
    print('已触发，等待运行结果：' + link, flush=True)
    for _ in range(40):
        time.sleep(3)
        run = next((r for r in api(runs)['workflow_runs'] if r['id'] not in previous and r['head_sha'] == head), None)
        if run:
            print(run['html_url'], flush=True)
            call('gh', 'run', 'watch', str(run['id']), '-R', repo, '--exit-status', '--interval', '8')
            result = api(target + '/actions/runs/' + str(run['id']))
            if result['conclusion'] != 'success':
                raise Stop('运行没有成功，请查看上述链接。')
            print('工作流成功，飞书接口已确认受理。请检查群内晨报。')
            return
    raise Stop('已提交触发请求，暂未找到对应运行。请先查 Actions，勿重复发送。')


def main():
    os.environ.update(GH_HOST='github.com', GH_PROMPT_DISABLED='1', GIT_TERMINAL_PROMPT='0')
    authenticated = shutil.which('gh') and call('gh', 'auth', 'status', '--hostname', 'github.com', optional=True) is not None
    user = api('user')['login'] if authenticated else None
    print('GitHub：' + (user or '未登录，将仅在本机测试'))
    if '.env' not in (ROOT / '.gitignore').read_text(encoding='utf-8').splitlines():
        raise Stop('缺少 .env 忽略规则，停止。')
    values = credentials()
    if user and shutil.which('git'):
        deploy(user, values)
    else:
        local(values)


if __name__ == '__main__':
    try:
        main()
    except Stop as e:
        sys.exit(str(e))
    except (KeyboardInterrupt, EOFError):
        sys.exit('已中止。')
    except Exception as e:
        sys.exit('未完成；为保护密钥，已隐藏请求详情：' + type(e).__name__)
