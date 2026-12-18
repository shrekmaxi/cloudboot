"""GitHub-runner read/rejection proof. Never prints or writes credential values."""
import json
import os
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PROVIDER = 'projects/940185739929/locations/global/workloadIdentityPools/devops-task19/providers/github'
RESOURCE = 'projects/abstract-lane-453912-q1/locations/us-west1/repositories/devops-lab'


class ProbeFailure(RuntimeError):
    """An intentionally credential-free diagnostic message."""


def require(ok, message):
    if not ok:
        raise ProbeFailure(message)


def request_json(request):
    try:
        response = urlopen(request, timeout=25)
    except HTTPError as error:
        response = error
    with response:
        return response.status, json.load(response)


def classify_rejection(status, body):
    return (status == 400 and body.get('error') in ('unauthorized_client', 'invalid_grant')
            and body.get('error_description', '').strip().lower().rstrip('.')
            == 'the given credential is rejected by the attribute condition')


def context():
    require(os.environ.get('GITHUB_ACTIONS') == 'true', 'Run this probe in GitHub Actions.')
    require(os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch', 'Use manual workflow_dispatch.')
    allowed = os.environ.get('TASK19_ALLOWED_REF', '')
    require(allowed.startswith('refs/heads/') and len(allowed) > 11, 'Set repository variable TASK19_ALLOWED_REF first.')
    require(os.environ.get('TASK19_PROVIDER') == PROVIDER, 'Unexpected provider.')
    require(os.environ.get('TASK19_RESOURCE') == RESOURCE, 'Unexpected read target.')
    return allowed


def run(mode):
    allowed = context()
    ref = os.environ['GITHUB_REF']
    evidence = {'repository': os.environ['GITHUB_REPOSITORY'], 'ref': ref,
                'workflow_ref': os.environ['GITHUB_WORKFLOW_REF'], 'commit': os.environ['GITHUB_SHA'],
                'run_id': os.environ['GITHUB_RUN_ID'], 'run_attempt': os.environ['GITHUB_RUN_ATTEMPT'],
                'provider': PROVIDER, 'mode': mode, 'tokens_saved': False}
    if mode == 'context':
        print('Context ready; expected outcome: ' + ('authorized read' if ref == allowed else 'STS condition rejection'))
        return
    if mode == 'read':
        require(ref == allowed, 'Read proof must run on the authorized branch.')
        token = os.environ.pop('TASK19_TOKEN', '')
        require(bool(token), 'Federated token is missing.')
        status, body = request_json(Request('https://artifactregistry.googleapis.com/v1/' + RESOURCE,
                                          headers={'Authorization': 'Bearer ' + token}))
        token = None
        require(status == 200 and body.get('name') == RESOURCE, 'Federated resource GET did not return the exact repository.')
        evidence.update(http_status=status, resource=body['name'], authentication='direct WIF', service_account_key_used=False)
    else:
        require(mode == 'deny' and ref != allowed, 'Denial proof needs a different real branch.')
        url = os.environ['ACTIONS_ID_TOKEN_REQUEST_URL']
        url += ('&' if '?' in url else '?') + urlencode({'audience': PROVIDER})
        status, body = request_json(Request(url, headers={'Authorization': 'Bearer ' + os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']}))
        print(json.dumps({'stage': 'github_oidc', 'http_status': status, 'token_issued': status == 200 and bool(body.get('value'))}))
        require(status == 200 and bool(body.get('value')), 'GitHub OIDC issuance failed; this is not rejection evidence.')
        payload = {'audience': '//iam.googleapis.com/' + PROVIDER,
                   'grant_type': 'urn:ietf:params:oauth:grant-type:token-exchange',
                   'requested_token_type': 'urn:ietf:params:oauth:token-type:access_token',
                   'scope': 'https://www.googleapis.com/auth/cloud-platform',
                   'subject_token_type': 'urn:ietf:params:oauth:token-type:jwt', 'subject_token': body['value']}
        status, denied = request_json(Request('https://sts.googleapis.com/v1/token', data=json.dumps(payload).encode(),
                                            headers={'Content-Type': 'application/json'}))
        body = payload = None
        code = denied.get('error')
        safe_code = code if code in ('unauthorized_client', 'invalid_grant', 'invalid_target', 'invalid_request', 'invalid_scope') else 'other_or_absent'
        print(json.dumps({'stage': 'sts_exchange', 'http_status': status, 'error_code': safe_code,
                          'attribute_condition_rejection': classify_rejection(status, denied)}))
        require(classify_rejection(status, denied), 'No confirmed provider-condition rejection; inspect the run without saving tokens.')
        evidence.update(sts_http_status=status, sts_error=code, rejection='provider attribute condition', github_oidc_issued=True)
    summary = json.dumps(evidence, indent=2)
    print(summary)
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as handle:
        handle.write('\n```json\n' + summary + '\n```\n')


if __name__ == '__main__':
    try:
        run(sys.argv[1])
    except ProbeFailure as error:
        print('Task19 check failed: ' + str(error), file=sys.stderr)
        sys.exit(1)
    except Exception:
        # Avoid exception reprs that can include credential request details.
        print('Task19 probe failed. Only successful read or explicit STS attribute-condition rejection counts.', file=sys.stderr)
        sys.exit(1)
