"""Task20 native-gate readback and narrowly scoped, approved object delivery."""
import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.parse
import urllib.request

REPOSITORY = 'shrekmaxi/cloudboot'
BUCKET = 'devops-task20-940185739929-4771dbbf'
PREFIX = 'delivery/task20'
OBJECT = 'releases/task20/release.json'
ENVIRONMENT = 'task20-apply'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def github(path):
    # Local public reads can be anonymous. CI uses its automatic read-only token
    # to avoid the shared runner IP's anonymous API rate limit.
    headers = {'User-Agent': 'task20-gate-review', 'Accept': 'application/vnd.github+json'}
    token = os.environ.get('TASK20_GITHUB_TOKEN')
    if token:
        headers['Authorization'] = 'Bearer ' + token
    request = urllib.request.Request('https://api.github.com/repos/' + REPOSITORY + path,
                                    headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def audit_gate(environment, branches):
    require(environment.get('name') == ENVIRONMENT, 'Wrong approval environment.')
    rules = [r for r in environment.get('protection_rules', []) if r['type'] == 'required_reviewers']
    require(len(rules) == 1, 'Native required-reviewer rule is missing.')
    rule = rules[0]
    require(rule.get('prevent_self_review') is False, 'Solo exercise requires deliberate self-approval.')
    reviewers = rule.get('reviewers', [])
    require(len(reviewers) == 1 and reviewers[0]['type'] == 'User' and reviewers[0]['reviewer']['login'] == 'shrekmaxi', 'Unexpected required reviewer.')
    require(environment.get('can_admins_bypass') is False, 'Administrator bypass must be disabled.')
    require(environment.get('deployment_branch_policy') == {'protected_branches': False, 'custom_branch_policies': True}, 'Select explicit deployment branches.')
    rows = branches.get('branch_policies', [])
    require(branches.get('total_count') == len(rows) == 1 and rows[0]['name'] == 'master' and rows[0]['type'] == 'branch', 'Allow only the master branch, with no tag rule.')
    return {'environment': ENVIRONMENT, 'required_reviewer': 'shrekmaxi', 'prevent_self_review': False,
            'can_admins_bypass': False, 'allowed_branch': 'master', 'independent_two_person_review': False}


def gate():
    environment = github('/environments/' + ENVIRONMENT)
    branches = github('/environments/' + ENVIRONMENT + '/deployment-branch-policies?per_page=100')
    return audit_gate(environment, branches)


def context(environ):
    require(environ.get('GITHUB_REPOSITORY') == REPOSITORY, 'Wrong repository.')
    require(environ.get('GITHUB_REF') == 'refs/heads/master' and environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch', 'Manual master dispatch required.')
    commit = environ.get('GITHUB_SHA', '')
    import re
    require(re.fullmatch('[a-f0-9]{40}', commit), 'Full source SHA required.')
    return commit


def apply(source, output):
    commit = context(os.environ)
    require(subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() == commit, 'Checkout/dispatch SHA mismatch.')
    require(github('/git/ref/heads/master')['object']['sha'] == commit, 'Master moved; review and dispatch a fresh run.')
    gate_result = gate()
    token = os.environ.get('GOOGLE_OAUTH_ACCESS_TOKEN', '')
    require(bool(token), 'Approved federated access token missing.')
    source = Path(source).resolve()
    spec = importlib.util.spec_from_file_location('task20_plan', Path(__file__).with_name('task20_plan.py'))
    preview = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preview)
    env = os.environ.copy()
    for key in list(env):
        if key.startswith(('TF_CLI_ARGS', 'CLOUDSDK_', 'GOOGLE_')) or key in ('TF_DATA_DIR', 'TF_WORKSPACE', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_URL', 'TASK20_GITHUB_TOKEN', 'GITHUB_TOKEN'):
            env.pop(key)
    env.update(GOOGLE_OAUTH_ACCESS_TOKEN=token, TF_IN_AUTOMATION='true', TF_LOG='OFF', TF_LOG_CORE='OFF', TF_LOG_PROVIDER='OFF')
    with tempfile.TemporaryDirectory(prefix='task20-approved-') as temporary:
        import shutil
        work = Path(temporary)
        for name in ('main.tf', 'versions.tf', 'backend.tf', '.terraform.lock.hcl'):
            shutil.copy2(source / name, work / name)
        (work / 'approved.auto.tfvars.json').write_text(json.dumps({'bucket_name': BUCKET, 'source_commit': commit, 'plan_only': False}), encoding='utf-8')

        def tf(args, filename=None, allowed=(0,)):
            process = subprocess.run(['terraform', '-chdir=' + str(work), *args], capture_output=True, text=True, encoding='utf-8', env=env)
            if filename:
                (output / filename).write_text(process.stdout + process.stderr, encoding='utf-8')
            require(process.returncode in allowed, 'Terraform ' + args[0] + ' failed; inspect the saved task log.')
            return process.returncode, process.stdout

        tf(['init', '-input=false', '-no-color', '-lockfile=readonly', '-backend-config=bucket=' + BUCKET, '-backend-config=prefix=' + PREFIX], 'init.txt')
        backend = json.loads((work / '.terraform/terraform.tfstate').read_text())['backend']
        require(backend['type'] == 'gcs' and backend['config']['bucket'] == BUCKET and backend['config']['prefix'] == PREFIX, 'Wrong real backend.')
        require(tf(['workspace', 'show'])[1].strip() == 'default', 'Unexpected workspace.')
        tf(['validate', '-no-color'], 'validate.txt')
        binary = work / 'approved.tfplan'
        code, _ = tf(['plan', '-input=false', '-no-color', '-lock-timeout=30s', '-detailed-exitcode', '-out=' + str(binary)], 'approved-plan.txt', (0, 2))
        require(code == 2, 'First delivery must have one pending object create; review existing state before repeating.')
        plan = json.loads(tf(['show', '-json', str(binary)])[1])
        bounded = preview.audit(plan, BUCKET, commit)
        require(plan['variables']['plan_only']['value'] is False, 'Real delivery cannot use placeholder preview credentials.')
        print(json.dumps({'fresh_plan_review': bounded, 'backend_bucket': BUCKET, 'backend_prefix': PREFIX}, indent=2))
        tf(['apply', '-input=false', '-no-color', '-lock-timeout=30s', str(binary)], 'apply.txt')
        require(tf(['state', 'list'])[1].split() == ['google_storage_bucket_object.release'], 'Unexpected managed state ownership.')
        url = 'https://storage.googleapis.com/storage/v1/b/' + BUCKET + '/o/' + urllib.parse.quote(OBJECT, safe='') + '?alt=media'
        request = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token})
        with urllib.request.urlopen(request, timeout=30) as response:
            actual = json.load(response)
        require(actual == bounded['payload'], 'Actual release payload differs from reviewed source.')
        code, _ = tf(['plan', '-input=false', '-no-color', '-lock-timeout=30s', '-detailed-exitcode'], 'unchanged-plan.txt', (0, 2))
        require(code == 0, 'Post-apply plan still has changes.')
    return {'observed_at': datetime.now(timezone.utc).isoformat(), 'source_commit': commit, 'gate': gate_result,
            'bucket': BUCKET, 'state_prefix': PREFIX, 'object_name': OBJECT, 'object_payload': actual,
            'applied_saved_plan': True, 'post_apply_plan_exit_code': 0, 'managed_resources': 1,
            'tokens_saved': False, 'raw_plan_or_state_published': False, 'tracker_advanced': False,
            'note': 'CI observations require Codex review, approval-history checks and independent application-state isolation review.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('gate', 'apply'))
    parser.add_argument('--source', default='infra/task20-release')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    result = gate() if args.phase == 'gate' else apply(args.source, output)
    (output / (args.phase + '-result.json')).write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, indent=2))
